# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Streaming: a song's audio, served while it arrives from YouTube.

The server fetches the audio in bounded ``Range`` pieces into a cache file,
and serves that file while it grows. The player never sees the link it came
from: those carry the PC's public IP and expire after some hours.

Pieces:

* **Links** (:class:`Resolved`): yt-dlp's answer for a song and a quality,
  kept until shortly before the link expires.
* **Cache entries** (:class:`Entry`): one file per song and quality. A file is
  complete once its sidecar ``.json`` exists; files without one are leftovers
  of an interrupted fetch (the server stopped) and are removed.
* **Serving** (:meth:`Streaming.read`): yields the bytes of a range, waiting
  for the fetch where it hasn't arrived yet.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Callable

import yt_dlp

from shared.refusals import BLOCKED, reason_of
from shared.ytdlp_js import js_runtimes

logger = logging.getLogger(__name__)

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

# yt-dlp format choices per quality: YouTube's three Opus streams (~135,
# ~70 and ~50 kbps). Opus first: YouTube serves it at 48 kHz
# (no resampling on the phone's output) and it sounds better than AAC at the
# same bitrate; AAC (m4a) when a song has no Opus.
QUALITIES: dict[str, str] = {
    "high": "bestaudio[acodec=opus]/bestaudio",
    "normal": "bestaudio[acodec=opus][abr<=80]/worstaudio[acodec=opus]/worstaudio",
    "low": "bestaudio[acodec=opus][abr<=56]/worstaudio[acodec=opus]/worstaudio",
}

PIECE = 1 << 20  # 1 MiB per request to googlevideo
_RETRIES = 3  # per piece, for network errors
# Seconds without a word before a request is given up. Short: a phone that
# leaves its Wi-Fi has requests that nobody will ever answer, and yt-dlp
# makes several, one after another.
_TIMEOUT = 8
# Use a link until this long before it expires.
_LINK_MARGIN = 30 * 60
_LINK_MAX_AGE = 5 * 3600
# After YouTube blocks this connection, how long it isn't asked again: each
# song played asks a few times over, and insisting makes it last longer.
_BLOCKED_PAUSE = 30
# The songs whose failure is remembered (see [Streaming.why]).
_MAX_FAILURES = 100


class StreamError(Exception):
    """The song can't be streamed (yt-dlp failed, YouTube refused it)."""


@dataclass
class Resolved:
    """Where to fetch a song's audio, for one quality."""

    format_id: str
    url: str
    headers: dict[str, str]
    size: int
    ext: str
    expires_at: float
    # A new link may not work yet; by this time it surely does.
    ready_at: float = 0

    @property
    def mime(self) -> str:
        return mime_for(self.ext)


def mime_for(ext: str) -> str:
    return {"webm": "audio/webm", "m4a": "audio/mp4", "mp4": "audio/mp4"}.get(
        ext, "application/octet-stream"
    )


def link_expiry(url: str, now: float) -> float:
    """When to stop using a googlevideo link: before its ``expire`` time,
    and never later than :data:`_LINK_MAX_AGE` from now."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    try:
        expire = int(query["expire"][0])
    except (KeyError, ValueError, IndexError):
        return now + _LINK_MAX_AGE
    return min(expire - _LINK_MARGIN, now + _LINK_MAX_AGE)


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The first byte range of a ``Range`` header, as (start, end) inclusive.

    None means "the whole file" (no header, or one this server ignores, like
    several ranges). Raises ValueError for a range outside the file (416).
    """
    if not header:
        return None
    unit, _, spec = header.partition("=")
    if unit.strip().lower() != "bytes" or "," in spec:
        return None
    first, _, last = spec.strip().partition("-")
    try:
        if first == "":  # suffix: the last N bytes
            n = int(last)
            if n <= 0:
                raise ValueError
            return max(0, size - n), size - 1
        start = int(first)
        end = int(last) if last else size - 1
    except ValueError:
        raise ValueError(f"bad range {header!r}") from None
    if start >= size or start > end:
        raise ValueError(f"range {header!r} outside {size} bytes")
    return start, min(end, size - 1)


def resolve_with_ytdlp(video_id: str, quality: str, cookies: Path | None) -> Resolved:
    """Asks yt-dlp for the audio link (blocking: 2–4 s)."""
    opts = {
        "format": QUALITIES[quality],
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "js_runtimes": js_runtimes(),
        "socket_timeout": _TIMEOUT,
    }
    if cookies and cookies.exists():
        opts["cookiefile"] = str(cookies)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}", download=False
            )
    except yt_dlp.utils.DownloadError as exc:
        raise StreamError(str(exc)) from exc
    url = info.get("url")
    if not url or info.get("protocol") not in ("https", "http"):
        raise StreamError(f"no plain audio link for {video_id}")
    return Resolved(
        format_id=str(info["format_id"]),
        url=url,
        headers=dict(info.get("http_headers") or {}),
        size=int(info.get("filesize") or 0),
        ext=info.get("ext") or "webm",
        expires_at=link_expiry(url, time.time()),
        ready_at=float(info.get("available_at") or 0),
    )


# How often a link that isn't ready yet is tried, and how much later than
# [Resolved.ready_at] it's given up.
_READY_EVERY = 0.4
_READY_LATE = 1.0


def _not_ready(r: Resolved) -> bool:
    """Whether a refused link may only be too new."""
    return time.time() < r.ready_at + _READY_LATE


class _Refused(Exception):
    """googlevideo refused the link (expired or not ours anymore)."""


def fetch_piece(r: Resolved, start: int, end: int) -> bytes:
    """Bytes start..end (inclusive) of the audio, in one bounded request."""
    req = urllib.request.Request(
        r.url, headers={**r.headers, "Range": f"bytes={start}-{end}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404, 410):
            raise _Refused(exc.code) from exc
        raise
    if len(data) != end - start + 1:
        raise OSError(f"got {len(data)} bytes for {start}-{end}")
    return data


def probe_size(r: Resolved) -> int:
    """The file's size, from a one-byte request (when yt-dlp didn't know)."""
    req = urllib.request.Request(r.url, headers={**r.headers, "Range": "bytes=0-0"})
    while True:
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                total = resp.headers.get("Content-Range", "").rpartition("/")[2]
            break
        except urllib.error.HTTPError as exc:
            if exc.code != 403 or not _not_ready(r):
                raise StreamError(f"googlevideo answered {exc.code}") from exc
        time.sleep(_READY_EVERY)
    if not total.isdigit():
        raise StreamError("googlevideo didn't give the size")
    return int(total)


@dataclass
class Entry:
    """A song in one quality: its cache file and how much of it has arrived."""

    key: str
    path: Path
    size: int
    mime: str
    format_id: str
    have: int = 0
    done: bool = False
    error: str | None = None
    fetching: bool = False
    readers: int = 0
    last_used: float = field(default_factory=time.time)
    _changed: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def sidecar(self) -> Path:
        return self.path.with_suffix(".json")

    def changed(self) -> asyncio.Event:
        """Set at the next change (more bytes, done, error)."""
        return self._changed

    def bump(self) -> None:
        """Wakes everyone waiting (run on the event loop)."""
        old, self._changed = self._changed, asyncio.Event()
        old.set()


class Streaming:
    """Links, cache entries and their fetches. One per server."""

    def __init__(
        self,
        cache_dir: Path,
        max_bytes: int,
        *,
        cookies: Path | None = None,
        resolve: Callable[[str, str], Resolved] | None = None,
        fetch: Callable[[Resolved, int, int], bytes] = fetch_piece,
        size_of: Callable[[Resolved], int] = probe_size,
    ) -> None:
        self.cache_dir = cache_dir
        self.max_bytes = max_bytes
        self._resolve = resolve or (
            lambda vid, q: resolve_with_ytdlp(vid, q, cookies)
        )
        self._fetch = fetch
        self._size_of = size_of
        # Called on the event loop when a song's file is complete.
        self.on_cached: Callable[[str, Path], None] | None = None
        self._links: dict[str, Resolved] = {}
        self._entries: dict[str, Entry] = {}
        # One resolve/open at a time per song and quality.
        self._opening: dict[str, asyncio.Lock] = {}
        # When each last failed to open, and why: it's also the answer for
        # who was waiting behind (see [open]).
        self._refused: dict[str, tuple[float, str]] = {}
        # Why each song couldn't be had, last ones last.
        self._why: dict[str, str] = {}
        self._blocked_until = 0.0
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._drop_leftovers()

    def _drop_leftovers(self) -> None:
        """Removes files whose fetch never finished (no sidecar)."""
        for p in self.cache_dir.iterdir():
            if p.suffix != ".json" and not (
                self.cache_dir / f"{_key_of(p)}.json"
            ).exists():
                p.unlink(missing_ok=True)

    # ── Links ────────────────────────────────────────────────────────────

    async def link(self, video_id: str, quality: str, *, fresh: bool = False) -> Resolved:
        """The audio link, from memory while it's valid."""
        key = f"{video_id}.{quality}"
        known = self._links.get(key)
        if known and not fresh and known.expires_at > time.time():
            return known
        loop = asyncio.get_running_loop()
        t = time.perf_counter()
        if time.time() < self._blocked_until:
            self._failed(video_id, BLOCKED)
            raise StreamError("YouTube blocked this connection a moment ago")
        try:
            r = await loop.run_in_executor(None, self._resolve, video_id, quality)
            if not r.size:
                r.size = await loop.run_in_executor(None, self._size_of, r)
        except Exception as exc:
            reason = reason_of(exc)
            self._failed(video_id, reason)
            if reason == BLOCKED:
                self._blocked_until = time.time() + _BLOCKED_PAUSE
            raise
        self._why.pop(video_id, None)
        logger.info(
            "resolved %s %s → %s (%d bytes) in %.1fs",
            video_id, quality, r.format_id, r.size, time.perf_counter() - t,
        )
        self._links[key] = r
        return r

    def _failed(self, video_id: str, reason: str) -> None:
        self._why.pop(video_id, None)
        self._why[video_id] = reason
        while len(self._why) > _MAX_FAILURES:
            del self._why[next(iter(self._why))]

    def why(self, video_id: str) -> str | None:
        """Why the song couldn't be had the last time (see shared/refusals),
        or None if it could, or wasn't asked for."""
        return self._why.get(video_id)

    # ── Entries ──────────────────────────────────────────────────────────

    async def open(self, video_id: str, quality: str) -> Entry:
        """The song's entry, starting (or resuming) its fetch if needed."""
        if not VIDEO_ID.match(video_id) or quality not in QUALITIES:
            raise ValueError("bad song or quality")
        key = f"{video_id}.{quality}"
        lock = self._opening.setdefault(key, asyncio.Lock())
        asked = time.monotonic()
        async with lock:
            entry = self._entries.get(key) or self._from_disk(key)
            if entry is None:
                # Asked while another request for it was failing (skipping
                # back and forth with no internet): the same answer, instead
                # of each one waiting for all the ones before.
                at, reason = self._refused.get(key, (0.0, ""))
                if at > asked:
                    raise StreamError(reason)
                try:
                    r = await self.link(video_id, quality)
                except Exception as exc:
                    self._refused[key] = (time.monotonic(), str(exc))
                    while len(self._refused) > _MAX_FAILURES:
                        del self._refused[next(iter(self._refused))]
                    raise
                self._refused.pop(key, None)
                entry = Entry(
                    key=key,
                    path=self.cache_dir / f"{key}.{r.ext}",
                    size=r.size,
                    mime=r.mime,
                    format_id=r.format_id,
                )
                entry.path.write_bytes(b"")
            self._entries[key] = entry
            entry.last_used = time.time()
            if not entry.done and not entry.fetching:
                entry.error = None
                entry.fetching = True
                asyncio.get_running_loop().create_task(self._fill(video_id, quality, entry))
            return entry

    def complete(self, video_id: str) -> Entry | None:
        """A complete cached file of the song, in any quality."""
        for quality in QUALITIES:
            key = f"{video_id}.{quality}"
            entry = self._entries.get(key) or self._from_disk(key)
            if entry is not None and entry.done:
                self._entries[key] = entry
                return entry
        return None

    async def arriving(self, video_id: str) -> Entry | None:
        """The song's file being fetched now (it's playing), in any quality.
        One whose link is still being asked for is waited for: asking YouTube
        again for the same song would only bring a block closer."""
        for quality in QUALITIES:
            key = f"{video_id}.{quality}"
            opening = self._opening.get(key)
            if opening is not None and opening.locked():
                async with opening:
                    pass
            entry = self._entries.get(key)
            if entry is not None and entry.fetching:
                return entry
        return None

    def _from_disk(self, key: str) -> Entry | None:
        """A complete file from an earlier run (its sidecar says so)."""
        sidecar = self.cache_dir / f"{key}.json"
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8"))
            path = self.cache_dir / meta["file"]
            if path.stat().st_size != meta["size"]:
                raise ValueError("size changed")
        except (OSError, ValueError, KeyError):
            return None
        return Entry(
            key=key,
            path=path,
            size=meta["size"],
            mime=meta["mime"],
            format_id=meta["format_id"],
            have=meta["size"],
            done=True,
        )

    async def _fill(self, video_id: str, quality: str, entry: Entry) -> None:
        """Fetches the rest of the file, piece by piece."""
        loop = asyncio.get_running_loop()
        t = time.perf_counter()
        renewed = False
        try:
            r = await self.link(video_id, quality)
            if r.format_id != entry.format_id or r.size != entry.size:
                raise StreamError("the song's format changed; fetch it again")
            with open(entry.path, "r+b") as f:
                while entry.have < entry.size:
                    end = min(entry.have + PIECE, entry.size) - 1
                    try:
                        data = await loop.run_in_executor(
                            None, self._piece_with_retries, r, entry.have, end
                        )
                    except _Refused:
                        if _not_ready(r):
                            await asyncio.sleep(_READY_EVERY)
                            continue
                        if renewed:
                            raise StreamError("YouTube refused the song")
                        renewed = True
                        r = await self.link(video_id, quality, fresh=True)
                        if r.format_id != entry.format_id or r.size != entry.size:
                            raise StreamError("the song's format changed")
                        continue
                    f.seek(entry.have)
                    f.write(data)
                    f.flush()
                    entry.have += len(data)
                    entry.bump()
            entry.sidecar.write_text(
                json.dumps(
                    {
                        "file": entry.path.name,
                        "size": entry.size,
                        "mime": entry.mime,
                        "format_id": entry.format_id,
                    }
                ),
                encoding="utf-8",
            )
            entry.done = True
            logger.info(
                "cached %s (%d bytes) in %.2fs",
                entry.key, entry.size, time.perf_counter() - t,
            )
            if self.on_cached is not None:
                try:
                    self.on_cached(video_id, entry.path)
                except Exception as exc:  # noqa: BLE001 — the song is fine
                    logger.warning("after caching %s: %s", entry.key, exc)
        except Exception as exc:  # noqa: BLE001 — reported to the readers
            entry.error = str(exc) or type(exc).__name__
            if video_id not in self._why:
                self._failed(video_id, reason_of(exc))
            logger.error("fetch of %s failed: %s", entry.key, entry.error)
        finally:
            entry.fetching = False
            entry.bump()
            if entry.done:
                self.evict()

    def _piece_with_retries(self, r: Resolved, start: int, end: int) -> bytes:
        for attempt in range(_RETRIES):
            try:
                return self._fetch(r, start, end)
            except _Refused:
                raise
            except OSError:
                if attempt == _RETRIES - 1:
                    raise
                time.sleep(0.5 * (attempt + 1))
        raise AssertionError("unreachable")

    # ── Serving ──────────────────────────────────────────────────────────

    async def read(self, entry: Entry, start: int, end: int) -> AsyncIterator[bytes]:
        """Bytes start..end (inclusive), as they arrive."""
        entry.readers += 1
        try:
            pos = start
            with open(entry.path, "rb") as f:
                while pos <= end:
                    changed = entry.changed()
                    if entry.have > pos:
                        f.seek(pos)
                        chunk = f.read(min(entry.have, end + 1) - pos)
                        pos += len(chunk)
                        yield chunk
                        continue
                    if entry.error is not None:
                        raise StreamError(entry.error)
                    if entry.done:
                        break
                    await changed.wait()
        finally:
            entry.readers -= 1
            entry.last_used = time.time()

    # ── Space ────────────────────────────────────────────────────────────

    def used_bytes(self) -> int:
        """What the cached songs take."""
        return sum(
            p.stat().st_size for p in self.cache_dir.iterdir() if p.suffix != ".json"
        )

    def clear(self) -> None:
        """Removes every cached song but those being fetched or played."""
        self.evict(limit=0)

    # The limit Settings may choose, in bytes.
    MIN_LIMIT = 256 << 20
    MAX_LIMIT = 20 << 30

    def set_limit(self, max_bytes: int) -> int:
        """Sets the most the cache may take (kept within MIN_LIMIT and
        MAX_LIMIT) and removes what's over it. Returns the limit set."""
        self.max_bytes = max(self.MIN_LIMIT, min(self.MAX_LIMIT, max_bytes))
        self.evict()
        return self.max_bytes

    def evict(self, limit: int | None = None) -> None:
        """Removes the least recently played songs above [limit] (the size
        limit if not given). Songs being fetched or played stay."""
        limit = self.max_bytes if limit is None else limit
        files = [p for p in self.cache_dir.iterdir() if p.suffix != ".json"]
        total = sum(p.stat().st_size for p in files)
        if total <= limit:
            return
        busy = {e.path for e in self._entries.values() if e.fetching or e.readers}

        def used(p: Path) -> float:
            e = self._entries.get(_key_of(p))
            return e.last_used if e else p.stat().st_mtime

        for p in sorted(files, key=used):
            if total <= limit:
                break
            if p in busy:
                continue
            size = p.stat().st_size
            key = _key_of(p)
            try:
                (self.cache_dir / f"{key}.json").unlink(missing_ok=True)
                p.unlink()
            except OSError:
                continue
            self._entries.pop(key, None)
            total -= size


def _key_of(path: Path) -> str:
    """``<video_id>.<quality>`` of a cache file name."""
    return ".".join(path.name.split(".")[:2])

