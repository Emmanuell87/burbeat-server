# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Each song's loudness, so the app can play every song at the same level.

Measured with ffmpeg's EBU R128 filter: the integrated loudness (LUFS, how
loud the song sounds overall) and the true peak (dBTP, its loudest instant).
The app turns these into a gain: down for loud songs, up for quiet ones only
as far as the peak allows.

Where a song gets measured:

* a download, on the PC before it goes to the device (:meth:`measure_now`);
* a streamed song, once its cache file is complete (:meth:`cached`);
* a file on the PC, which the PC's app names (:meth:`want` with ``files``);
* anything else (a song downloaded only on a phone), by fetching its audio
  once in the lowest quality (``fetch_measure``).

The same pass finds the silence at its ends (ffmpeg's silencedetect): where
the sound starts and where it stops for good, so the app skips a long quiet
intro or the seconds of nothing some files end with. ``start``: seconds to
start at (0: from the top); ``end``: seconds to stop at (None: to the end).
Songs measured before this have no ``start``: they're measured again.

Kept in ``loudness.json``; a song that couldn't be measured is tried again a
day later.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

SONG_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
AUDIO = {".m4a", ".mp3", ".opus", ".webm", ".ogg", ".flac", ".wav", ".aac", ".mp4"}
RETRY_AFTER = 24 * 3600
MAX_IDS = 5000
# Below this the song is silence: no peak to speak of.
_FLOOR = -70.0

# Quieter than this is silence; shorter quiet isn't looked at.
SILENCE_DB = -50
SILENCE_MIN = 1.0

# The true peak (between samples) takes a third of the work and changes some
# tenths of a dB: a phone, where a song takes seconds, goes without it.
PEAK = "sample" if sys.platform == "android" else "true"
# Skipped only if this long: a short breath before the first note stays.
LEAD_MIN = 1.0
TAIL_MIN = 2.0
# Kept of each: the first note's attack, the last one's ring.
LEAD_KEEP = 0.3
TAIL_KEEP = 0.5

_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_SILENCE = re.compile(r"silence_(start|end):\s*(-?[\d.]+)")

_I = re.compile(r"^\s*I:\s*(-?[\d.]+|-inf)\s*LUFS", re.M)
_PEAK = re.compile(r"^\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", re.M)

Measure = Callable[[Path], dict]


def _db(text: str) -> float:
    return _FLOOR if text == "-inf" else max(float(text), _FLOOR)


def parse(output: str) -> dict:
    """The summary of ffmpeg's ebur128 filter: {"i": LUFS, "peak": dBTP}."""
    i, peak = _I.findall(output), _PEAK.findall(output)
    if not i or not peak:
        raise ValueError("no loudness in ffmpeg's output")
    # The summary comes last (earlier lines can be per-frame).
    return {"i": _db(i[-1]), "peak": _db(peak[-1])}


def silence(output: str) -> dict:
    """Where the sound starts and stops, from silencedetect's lines:
    {"start": seconds, "end": seconds or None}."""
    found = _DURATION.search(output)
    if found is None:
        return {"start": 0.0, "end": None}
    h, m, sec = found.groups()
    length = int(h) * 3600 + int(m) * 60 + float(sec)
    quiet: list[list[float]] = []
    for kind, at in _SILENCE.findall(output):
        if kind == "start":
            quiet.append([float(at), length])
        elif quiet:
            quiet[-1][1] = float(at)
    start, end = 0.0, None
    if quiet and quiet[0][0] <= 0.1:
        lead_end = quiet[0][1]
        if lead_end >= length - 0.25:  # all silence: leave it be
            return {"start": 0.0, "end": None}
        if lead_end >= LEAD_MIN:
            start = round(max(0.0, lead_end - LEAD_KEEP), 2)
    if quiet and quiet[-1][1] >= length - 0.25:
        tail_start = quiet[-1][0]
        if length - tail_start >= TAIL_MIN and tail_start > start:
            end = round(tail_start + TAIL_KEEP, 2)
    return {"start": start, "end": end}


def complete(value: dict | None) -> bool:
    """Measured with its silence (songs measured before it have none)."""
    return value is not None and "start" in value


def measure_file(path: Path) -> dict:
    """Measures a file with ffmpeg (about a second for a song; on a phone, several)."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise FileNotFoundError("ffmpeg isn't installed")
    run = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-nostats", "-i", str(path),
            "-map", "0:a:0", "-af",
            f"ebur128=peak={PEAK}:framelog=quiet,"
            f"silencedetect=noise={SILENCE_DB}dB:d={SILENCE_MIN}",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return {**parse(run.stderr), **silence(run.stderr)}


def _value(v: dict) -> dict:
    out = {"i": float(v["i"]), "peak": float(v["peak"])}
    if "start" in v:
        end = v.get("end")
        out["start"] = float(v["start"])
        out["end"] = None if end is None else float(end)
    return out


class Loudness:
    """The measured songs, and a queue of songs to measure (one at a time)."""

    def __init__(
        self,
        path: Path,
        *,
        measure: Measure = measure_file,
        fetch_measure: Callable[[str], Awaitable[dict]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._path = path
        self._measure = measure
        self._fetch_measure = fetch_measure
        self._clock = clock
        self._lock = threading.Lock()
        self._known: dict[str, dict] = {}
        self._failed: dict[str, float] = {}
        self._queue: list[str] = []
        self._files: dict[str, Path] = {}
        self._wake: asyncio.Event | None = None
        self._worker: asyncio.Task | None = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self._known = {k: _value(v) for k, v in data.items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    # ── Known songs ──────────────────────────────────────────────────────

    def get(self, song_id: str) -> dict | None:
        with self._lock:
            return self._known.get(song_id)

    def _save(self, song_id: str, value: dict) -> None:
        with self._lock:
            self._known[song_id] = value
            self._failed.pop(song_id, None)
            data = json.dumps(self._known, separators=(",", ":"))
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        with self._lock:  # one writer at a time
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(self._path)
        logger.info(
            "loudness %s: %.1f LUFS, peak %.1f, sound %s–%s s",
            song_id, value["i"], value["peak"],
            value.get("start"), value.get("end"),
        )

    def measure_now(self, song_id: str, path: Path) -> None:
        """Measures a file right away (a download, from its thread)."""
        if not SONG_ID.match(song_id) or complete(self.get(song_id)):
            return
        try:
            self._save(song_id, self._measure(path))
        except Exception as exc:  # noqa: BLE001 — the download goes on
            logger.warning("couldn't measure %s: %s", song_id, exc)

    # ── To measure ───────────────────────────────────────────────────────

    def cached(self, song_id: str, path: Path) -> None:
        """A streamed song's file is complete (on the event loop)."""
        if not complete(self.get(song_id)):
            self._files.setdefault(song_id, path)
            self._enqueue([song_id])

    async def want(
        self, ids: list[str], files: dict[str, Path] | None = None
    ) -> dict:
        """The songs already measured, and queues the rest. ``files``: songs'
        files on the PC (only the PC's own app may name them)."""
        ids = [i for i in dict.fromkeys(ids) if SONG_ID.match(i)][:MAX_IDS]
        for song_id, path in (files or {}).items():
            if SONG_ID.match(song_id) and path.suffix.lower() in AUDIO:
                self._files[song_id] = path
        now = self._clock()
        songs, missing = {}, []
        with self._lock:
            for i in ids:
                known = self._known.get(i)
                if known is not None:
                    songs[i] = known  # its loudness meanwhile
                if complete(known):
                    continue
                if now - self._failed.get(i, -RETRY_AFTER) >= RETRY_AFTER:
                    missing.append(i)
        self._enqueue(missing)
        return {"songs": songs, "pending": [i for i in missing if i in self._queue]}

    def _enqueue(self, ids: list[str]) -> None:
        for i in ids:
            if i not in self._queue:
                self._queue.append(i)
        if not self._queue:
            return
        if self._worker is None or self._worker.done():
            self._wake = asyncio.Event()
            self._worker = asyncio.get_running_loop().create_task(self._work())
        assert self._wake is not None
        self._wake.set()

    async def idle(self) -> None:
        """Waits until the queue is empty (tests)."""
        while self._queue:
            await asyncio.sleep(0.01)

    async def _work(self) -> None:
        loop = asyncio.get_running_loop()
        while self._queue:
            song_id = self._queue[0]
            try:
                if not complete(self.get(song_id)):
                    await self._measure_one(loop, song_id)
            except Exception as exc:  # noqa: BLE001 — tried again tomorrow
                logger.warning("couldn't measure %s: %s", song_id, exc)
                with self._lock:
                    self._failed[song_id] = self._clock()
            finally:
                self._files.pop(song_id, None)
                if self._queue and self._queue[0] == song_id:
                    self._queue.pop(0)

    async def _measure_one(self, loop: asyncio.AbstractEventLoop, song_id: str) -> None:
        path = self._files.get(song_id)
        if path is not None and path.is_file():
            value = await loop.run_in_executor(None, self._measure, path)
        elif (
            YOUTUBE_ID.match(song_id)
            and not song_id.startswith("lcl")  # the app's local imports
            and self._fetch_measure is not None
        ):
            value = await self._fetch_measure(song_id)
        else:
            raise FileNotFoundError("no file for it")
        self._save(song_id, value)
