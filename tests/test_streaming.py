# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""/play against a fake googlevideo, with the real server running.

The fake behaves like the real one where it matters: it refuses requests
without a bounded Range (403), answers 206 with the asked bytes, and can be
told to refuse a link once (as when it expires) or to be slow.

Run: ``uv run python -m unittest discover tests``
"""

import asyncio
import json
import math
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn
from fastapi import FastAPI

import routers.play as play
from streaming import PIECE, Resolved, StreamError, Streaming, parse_range

SONG = "aBcDeFgHiJ2"
OTHER = "aBcDeFgHiJ5"


class FakeVideo:
    """googlevideo stand-in: one blob per song, bounded ranges only."""

    def __init__(self) -> None:
        self.blobs = {
            SONG: os.urandom(int(3.5 * PIECE)),
            OTHER: os.urandom(2 * PIECE + 123),
        }
        self.requests: list[tuple[str, int, int]] = []
        self.refuse_tokens: set[str] = set()
        self.delay = 0.0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def do_GET(self):
                path, _, query = self.path.partition("?")
                song = path.rsplit("/", 1)[-1]
                token = query.removeprefix("tok=")
                rng = self.headers.get("Range", "")
                if token in fake.refuse_tokens:
                    self.send_error(403)
                    return
                spec = rng.removeprefix("bytes=")
                first, _, last = spec.partition("-")
                if not rng.startswith("bytes=") or not first or not last:
                    self.send_error(403)  # like YouTube: bounded ranges only
                    return
                blob = fake.blobs[song]
                start, end = int(first), min(int(last), len(blob) - 1)
                fake.requests.append((song, start, end))
                if fake.delay:
                    time.sleep(fake.delay)
                body = blob[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(blob)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def pieces_for(self, song: str) -> int:
        return sum(1 for s, _, _ in self.requests if s == song)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class StreamingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = FakeVideo()
        app = FastAPI()
        app.include_router(play.router)
        cls.port = free_port()
        cls.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="warning")
        )
        threading.Thread(target=cls.server.run, daemon=True).start()
        while not cls.server.started:
            time.sleep(0.02)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.fake.server.shutdown()

    def setUp(self):
        self.fake.requests.clear()
        self.fake.refuse_tokens.clear()
        self.fake.delay = 0.0
        self.dir = Path(tempfile.mkdtemp(prefix="burbeat_stream_test_"))
        self.resolves: list[str] = []
        self.ready_in = 0.0
        self.refusal = "Video unavailable"
        self.use(self.new_streaming())

    def new_streaming(self, max_bytes: int = 1 << 30) -> Streaming:
        def resolve(video_id: str, quality: str) -> Resolved:
            self.resolves.append(video_id)
            if video_id not in self.fake.blobs:
                raise StreamError(self.refusal)
            return Resolved(
                format_id="251",
                url=f"{self.fake.base}/{video_id}?tok={len(self.resolves)}",
                headers={},
                size=len(self.fake.blobs[video_id]),
                ext="webm",
                expires_at=time.time() + 3600,
                ready_at=time.time() + self.ready_in if self.ready_in else 0,
            )

        return Streaming(self.dir, max_bytes, resolve=resolve)

    def use(self, s: Streaming) -> None:
        play.streaming = s

    def get(self, song: str, rng: str | None = None, method: str = "GET", q: str = "high"):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/play/{song}?quality={q}", method=method
        )
        if rng:
            req.add_header("Range", rng)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def wait_cached(self, song: str) -> None:
        sidecar = self.dir / f"{song}.high.json"
        for _ in range(200):
            if sidecar.exists():
                return
            time.sleep(0.02)
        self.fail(f"{song} never finished caching")

    # ── Plain plays ──────────────────────────────────────────────────────

    def test_whole_song(self):
        status, headers, body = self.get(SONG)
        blob = self.fake.blobs[SONG]
        self.assertEqual(status, 200)
        self.assertEqual(body, blob)
        self.assertEqual(headers["content-length"], str(len(blob)))
        self.assertEqual(headers["accept-ranges"], "bytes")
        self.assertEqual(headers["content-type"], "audio/webm")
        # Fetched in bounded pieces of at most 1 MiB, once each.
        self.assertEqual(self.fake.pieces_for(SONG), math.ceil(len(blob) / PIECE))
        self.assertTrue(all(e - s + 1 <= PIECE for _, s, e in self.fake.requests))

    def test_ranges(self):
        blob = self.fake.blobs[SONG]
        status, headers, body = self.get(SONG, "bytes=1000-2999")
        self.assertEqual((status, body), (206, blob[1000:3000]))
        self.assertEqual(headers["content-range"], f"bytes 1000-2999/{len(blob)}")
        self.assertEqual(headers["content-length"], "2000")

        status, _, body = self.get(SONG, f"bytes={PIECE * 2 + 5}-")
        self.assertEqual((status, body), (206, blob[PIECE * 2 + 5 :]))

        status, _, body = self.get(SONG, "bytes=-500")
        self.assertEqual((status, body), (206, blob[-500:]))

        status, headers, _ = self.get(SONG, f"bytes={len(blob)}-")
        self.assertEqual(status, 416)
        self.assertEqual(headers["content-range"], f"bytes */{len(blob)}")

    def test_head(self):
        status, headers, body = self.get(SONG, method="HEAD")
        self.assertEqual((status, body), (200, b""))
        self.assertEqual(headers["content-length"], str(len(self.fake.blobs[SONG])))

    def test_bad_requests(self):
        self.assertEqual(self.get("short")[0], 400)
        self.assertEqual(self.get(SONG, q="ultra")[0], 400)
        self.assertEqual(self.get("AAAAAAAAAAA")[0], 502)  # YouTube says no

    # ── While it arrives ─────────────────────────────────────────────────

    def test_first_bytes_before_the_rest_arrives(self):
        self.fake.delay = 0.4  # per piece: the whole song takes ~1.6 s
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/play/{SONG}")
        t = time.perf_counter()
        with urllib.request.urlopen(req, timeout=20) as resp:
            first = resp.read(1000)
            first_at = time.perf_counter() - t
            rest = resp.read()
        total = time.perf_counter() - t
        self.assertEqual(first + rest, self.fake.blobs[SONG])
        self.assertLess(first_at, 1.0)
        self.assertGreater(total, 1.4)

    def test_seek_ahead_of_the_fetch_waits_for_it(self):
        self.fake.delay = 0.2
        blob = self.fake.blobs[SONG]
        status, _, body = self.get(SONG, f"bytes={3 * PIECE}-{3 * PIECE + 99}")
        self.assertEqual((status, body), (206, blob[3 * PIECE : 3 * PIECE + 100]))

    def test_two_players_share_one_fetch(self):
        self.fake.delay = 0.1
        results = []
        threads = [
            threading.Thread(target=lambda: results.append(self.get(SONG)))
            for _ in range(3)
        ]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertTrue(all(r[2] == self.fake.blobs[SONG] for r in results))
        self.assertEqual(self.resolves, [SONG])
        self.assertEqual(self.fake.pieces_for(SONG), 4)

    # ── Links ────────────────────────────────────────────────────────────

    def test_a_refused_link_is_renewed_once(self):
        self.fake.refuse_tokens.add("1")  # the first link "expired"
        status, _, body = self.get(SONG)
        self.assertEqual((status, body), (200, self.fake.blobs[SONG]))
        self.assertEqual(self.resolves, [SONG, SONG])

    def test_refused_twice_fails(self):
        self.fake.refuse_tokens.update({"1", "2"})
        with self.assertRaises(Exception):
            # The headers went out (200); the body breaks off.
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}/play/{SONG}")
            with urllib.request.urlopen(req, timeout=20) as resp:
                resp.read()
        # The next play tries again with a fresh link.
        self.fake.refuse_tokens.clear()
        status, _, body = self.get(SONG)
        self.assertEqual((status, body), (200, self.fake.blobs[SONG]))

    def test_a_link_too_new_is_waited_for_not_renewed(self):
        self.ready_in = 1.0
        self.fake.refuse_tokens.add("1")
        threading.Timer(0.6, self.fake.refuse_tokens.clear).start()
        status, _, body = self.get(SONG)
        self.assertEqual((status, body), (200, self.fake.blobs[SONG]))
        self.assertEqual(self.resolves, [SONG])

    def test_the_wait_ends(self):
        self.ready_in = 0.1
        self.fake.refuse_tokens.add("1")
        status, _, body = self.get(SONG)
        self.assertEqual((status, body), (200, self.fake.blobs[SONG]))
        self.assertEqual(self.resolves, [SONG, SONG])

    # ── Cache ────────────────────────────────────────────────────────────

    def test_played_again_without_youtube(self):
        self.get(SONG)
        self.wait_cached(SONG)
        self.fake.requests.clear()
        self.get(SONG)
        # A restarted server too: the file and its sidecar are enough.
        self.use(self.new_streaming())
        status, _, body = self.get(SONG, "bytes=10-19")
        self.assertEqual((status, body), (206, self.fake.blobs[SONG][10:20]))
        self.assertEqual(self.resolves, [SONG])
        self.assertEqual(self.fake.requests, [])

    def test_an_unfinished_file_is_dropped_on_start(self):
        (self.dir / f"{SONG}.high.webm").write_bytes(b"half a song")
        self.use(self.new_streaming())
        self.assertFalse((self.dir / f"{SONG}.high.webm").exists())

    def test_old_songs_go_when_full(self):
        limit = len(self.fake.blobs[SONG]) + PIECE  # room for one song
        self.use(self.new_streaming(max_bytes=limit))
        self.get(SONG)
        self.wait_cached(SONG)
        time.sleep(0.05)
        self.get(OTHER)
        self.wait_cached(OTHER)
        time.sleep(0.1)
        names = sorted(p.name for p in self.dir.iterdir())
        self.assertEqual(names, [f"{OTHER}.high.json", f"{OTHER}.high.webm"])

    def test_cache_size_and_clear(self):
        self.get(SONG)
        self.wait_cached(SONG)
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}/play/cache", timeout=20
        ) as resp:
            info = json.loads(resp.read())
        self.assertEqual(info["used"], len(self.fake.blobs[SONG]))
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/play/cache", method="DELETE"
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            self.assertEqual(json.loads(resp.read())["used"], 0)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_cache_limit_is_kept_and_applied(self):
        self.get(SONG)
        self.wait_cached(SONG)
        limit_file = self.dir.parent / "limit_test.json"
        old, play._LIMIT_FILE = play._LIMIT_FILE, limit_file
        self.addCleanup(setattr, play, "_LIMIT_FILE", old)
        self.addCleanup(limit_file.unlink, missing_ok=True)
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/play/cache?max_mb=1", method="PUT"
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            info = json.loads(resp.read())
        # Below the least: kept at it.
        self.assertEqual(info["max"], 256 << 20)
        self.assertEqual(info["min"], 256 << 20)
        self.assertEqual(json.loads(limit_file.read_text())["max"], 256 << 20)
        self.assertEqual(play._saved_limit(limit_file, 5), 256 << 20)
        self.assertEqual(play._saved_limit(self.dir / "none.json", 5), 5)

    def why(self, song: str) -> str | None:
        url = f"http://127.0.0.1:{self.port}/play/{song}/why"
        with urllib.request.urlopen(url, timeout=20) as resp:
            return json.loads(resp.read())["why"]

    def test_says_why_a_song_failed(self):
        missing = "aaaaaaaaaaa"
        self.assertIsNone(self.why(missing))
        self.assertEqual(self.get(missing)[0], 502)
        self.assertEqual(self.why(missing), "unavailable")
        # Another song isn't held up by that.
        self.assertEqual(self.get(SONG)[0], 200)
        self.assertIsNone(self.why(SONG))

    def test_a_block_isnt_insisted_on(self):
        self.refusal = "Sign in to confirm you're not a bot"
        missing = "aaaaaaaaaaa"
        for _ in range(3):
            self.assertEqual(self.get(missing)[0], 502)
        self.assertEqual(self.get(SONG)[0], 502)
        self.assertEqual(self.resolves, [missing])  # YouTube asked once
        self.assertEqual(self.why(SONG), "blocked")
        # Later it's asked again, and the song that comes is fine.
        play.streaming._blocked_until = 0
        self.assertEqual(self.get(SONG)[0], 200)
        self.assertIsNone(self.why(SONG))

    def test_who_waits_for_a_song_that_fails_gets_the_same_answer(self):
        """Skipping back and forth with no internet: one wait, not one each."""
        calls = []

        def resolve(video_id, quality):
            calls.append(video_id)
            time.sleep(0.6)
            raise StreamError("The read operation timed out")

        good = play.streaming._resolve
        play.streaming._resolve = resolve
        start = time.monotonic()
        threads = [threading.Thread(target=self.get, args=(SONG,)) for _ in range(5)]
        for t in threads:
            t.start()
            time.sleep(0.05)
        for t in threads:
            t.join()
        self.assertEqual(calls, [SONG])
        self.assertLess(time.monotonic() - start, 1.8)
        self.assertEqual(self.why(SONG), "offline")
        # Asked again later: YouTube is, too.
        play.streaming._resolve = good
        self.assertEqual(self.get(SONG)[0], 200)

    def test_youtube_isnt_waited_for_long(self):
        import streaming

        seen = {}

        class Asked(Exception):
            pass

        def ydl(opts):
            seen.update(opts)
            raise Asked

        real, streaming.yt_dlp.YoutubeDL = streaming.yt_dlp.YoutubeDL, ydl
        try:
            with self.assertRaises(Asked):
                streaming.resolve_with_ytdlp(SONG, "high", None)
        finally:
            streaming.yt_dlp.YoutubeDL = real
        self.assertLessEqual(seen["socket_timeout"], 10)

    def test_three_qualities(self):
        from streaming import QUALITIES

        self.assertEqual(list(QUALITIES), ["high", "normal", "low"])

    def test_prefetch(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/play/{SONG}/prefetch", method="POST"
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            self.assertEqual(resp.status, 202)
        self.wait_cached(SONG)
        meta = json.loads((self.dir / f"{SONG}.high.json").read_text())
        self.assertEqual(meta["size"], len(self.fake.blobs[SONG]))


class ParseRangeTest(unittest.TestCase):
    def test_forms(self):
        self.assertIsNone(parse_range(None, 100))
        self.assertIsNone(parse_range("bytes=0-1,5-9", 100))  # several: whole
        self.assertEqual(parse_range("bytes=0-", 100), (0, 99))
        self.assertEqual(parse_range("bytes=10-20", 100), (10, 20))
        self.assertEqual(parse_range("bytes=10-500", 100), (10, 99))
        self.assertEqual(parse_range("bytes=-30", 100), (70, 99))
        self.assertEqual(parse_range("bytes=-300", 100), (0, 99))
        for bad in ("bytes=100-", "bytes=20-10", "bytes=x-", "bytes=-0"):
            with self.assertRaises(ValueError, msg=bad):
                parse_range(bad, 100)


if __name__ == "__main__":
    unittest.main()
