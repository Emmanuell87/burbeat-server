# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Each song's loudness: measured once, from wherever the song is."""

import asyncio
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from shared.loudness import RETRY_AFTER, Loudness, measure_file, parse, silence

SUMMARY = """
[Parsed_ebur128_0 @ 000001] Summary:

  Integrated loudness:
    I:         -28.1 LUFS
    Threshold: -38.5 LUFS

  Loudness range:
    LRA:         3.3 LU

  True peak:
    Peak:      -12.4 dBFS
"""


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ParseTest(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(parse(SUMMARY), {"i": -28.1, "peak": -12.4})

    def test_silence(self):
        out = SUMMARY.replace("-28.1", "-70.0").replace("-12.4", "-inf")
        self.assertEqual(parse(out), {"i": -70.0, "peak": -70.0})

    def test_nothing(self):
        with self.assertRaises(ValueError):
            parse("Invalid data found when processing input")


class SilenceTest(unittest.TestCase):
    HEAD = "  Duration: 00:05:00.00, start: 0.000000, bitrate: 128 kb/s\n"

    def test_quiet_ends_are_skipped_but_a_bit_kept(self):
        out = self.HEAD + (
            "silence_start: 0\nsilence_end: 12.5 | silence_duration: 12.5\n"
            "silence_start: 120\nsilence_end: 121.5 | silence_duration: 1.5\n"
            "silence_start: 285\nsilence_end: 300 | silence_duration: 15\n"
        )
        self.assertEqual(silence(out), {"start": 12.2, "end": 285.5})

    def test_short_quiet_stays(self):
        out = self.HEAD + (
            "silence_start: 0\nsilence_end: 0.8 | silence_duration: 0.8\n"
            "silence_start: 298.5\nsilence_end: 300 | silence_duration: 1.5\n"
        )
        self.assertEqual(silence(out), {"start": 0.0, "end": None})

    def test_a_quiet_middle_isnt_the_end(self):
        # A hidden track after minutes of nothing: all of it plays.
        out = self.HEAD + "silence_start: 200\nsilence_end: 280 | x\n"
        self.assertEqual(silence(out), {"start": 0.0, "end": None})

    def test_silence_to_the_end_without_its_end_line(self):
        out = self.HEAD + "silence_start: 290\n"
        self.assertEqual(silence(out), {"start": 0.0, "end": 290.5})

    def test_all_silence_or_no_length(self):
        self.assertEqual(
            silence(self.HEAD + "silence_start: 0\nsilence_end: 300 | x\n"),
            {"start": 0.0, "end": None},
        )
        self.assertEqual(silence("nothing"), {"start": 0.0, "end": None})


@unittest.skipIf(shutil.which("ffmpeg") is None, "needs ffmpeg")
class MeasureFileTest(unittest.TestCase):
    def test_quiet_ends_of_a_real_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "padded.m4a"
            # 3 s of nothing, 4 s of tone, 5 s of nothing.
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                 "aevalsrc='if(between(t,3,7),0.5*sin(2*PI*440*t),0)':d=12",
                 "-c:a", "aac", str(f)],
                check=True,
            )
            m = measure_file(f)
        self.assertAlmostEqual(m["start"], 2.7, delta=0.15)
        self.assertAlmostEqual(m["end"], 7.5, delta=0.15)

    def test_a_tone(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tone.m4a"
            # A sine at half scale: its peak at -6 dB.
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                 "aevalsrc=0.5*sin(2*PI*1000*t):d=5",
                 "-c:a", "aac", str(f)],
                check=True,
            )
            m = measure_file(f)
        self.assertAlmostEqual(m["peak"], -6.0, delta=2.0)  # AAC moves it a bit
        self.assertLess(m["i"], -5)
        self.assertGreater(m["i"], -15)


class LoudnessTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "loudness.json"
        self.clock = Clock()
        self.measured = []
        self.fetched = []
        self.fail = set()

    def measure(self, path):
        self.measured.append(path.name)
        if path.name in self.fail:
            raise ValueError("bad file")
        return {"i": -20.0, "peak": -3.0, "start": 0.0, "end": None}

    async def fetch_measure(self, song_id):
        self.fetched.append(song_id)
        if song_id in self.fail:
            raise OSError("YouTube said no")
        return {"i": -9.0, "peak": 0.0, "start": 0.0, "end": None}

    def make(self):
        return Loudness(
            self.path,
            measure=self.measure,
            fetch_measure=self.fetch_measure,
            clock=self.clock,
        )

    def run_async(self, coro):
        return asyncio.run(coro)

    def test_a_download_is_measured_and_kept(self):
        f = Path(self.dir.name) / "aaaaaaaaaaa.m4a"
        f.write_bytes(b"x")
        self.make().measure_now("aaaaaaaaaaa", f)
        again = self.make()  # after a restart
        self.assertEqual(again.get("aaaaaaaaaaa"), {"i": -20.0, "peak": -3.0, "start": 0.0, "end": None})

        async def ask():
            return await again.want(["aaaaaaaaaaa"])

        self.assertEqual(
            self.run_async(ask()),
            {"songs": {"aaaaaaaaaaa": {"i": -20.0, "peak": -3.0, "start": 0.0, "end": None}}, "pending": []},
        )
        self.assertEqual(self.measured, ["aaaaaaaaaaa.m4a"])

    def test_files_on_the_pc_first_then_fetching(self):
        f = Path(self.dir.name) / "song.m4a"
        f.write_bytes(b"x")

        async def go():
            l = self.make()
            first = await l.want(
                ["bbbbbbbbbbb", "ccccccccccc", "lclxxxxxxxx", "bad id!"],
                {"bbbbbbbbbbb": f, "ddddddddddd": Path(self.dir.name) / "a.txt"},
            )
            await l.idle()
            return first, await l.want(["bbbbbbbbbbb", "ccccccccccc"])

        first, then = self.run_async(go())
        self.assertEqual(first["songs"], {})
        self.assertEqual(first["pending"], ["bbbbbbbbbbb", "ccccccccccc", "lclxxxxxxxx"])
        self.assertEqual(self.measured, ["song.m4a"])  # from its file
        self.assertEqual(self.fetched, ["ccccccccccc"])  # not the local import
        self.assertEqual(
            then["songs"],
            {
                "bbbbbbbbbbb": {"i": -20.0, "peak": -3.0, "start": 0.0, "end": None},
                "ccccccccccc": {"i": -9.0, "peak": 0.0, "start": 0.0, "end": None},
            },
        )

    def test_measured_before_silence_is_measured_again(self):
        self.path.write_text('{"aaaaaaaaaaa": {"i": -12.0, "peak": -1.0}}')
        f = Path(self.dir.name) / "a.m4a"
        f.write_bytes(b"x")

        async def go():
            l = self.make()
            first = await l.want(["aaaaaaaaaaa"], {"aaaaaaaaaaa": f})
            await l.idle()
            return first, await l.want(["aaaaaaaaaaa"])

        first, then = self.run_async(go())
        # Its loudness meanwhile, and measured again for the silence.
        self.assertEqual(first["songs"], {"aaaaaaaaaaa": {"i": -12.0, "peak": -1.0}})
        self.assertEqual(first["pending"], ["aaaaaaaaaaa"])
        self.assertEqual(self.measured, ["a.m4a"])
        self.assertEqual(then["pending"], [])
        self.assertEqual(then["songs"]["aaaaaaaaaaa"]["start"], 0.0)

    def test_a_failure_waits_a_day(self):
        self.fail.add("eeeeeeeeeee")

        async def go():
            l = self.make()
            await l.want(["eeeeeeeeeee"])
            await l.idle()
            soon = await l.want(["eeeeeeeeeee"])
            self.clock.now += RETRY_AFTER
            later = await l.want(["eeeeeeeeeee"])
            await l.idle()
            return soon, later

        soon, later = self.run_async(go())
        self.assertEqual(soon["pending"], [])
        self.assertEqual(later["pending"], ["eeeeeeeeeee"])
        self.assertEqual(self.fetched, ["eeeeeeeeeee", "eeeeeeeeeee"])

    def test_a_streamed_song_is_measured_from_its_cache(self):
        f = Path(self.dir.name) / "fffffffffff.low.webm"
        f.write_bytes(b"x")

        async def go():
            l = self.make()
            l.cached("fffffffffff", f)
            await l.idle()
            return l.get("fffffffffff")

        self.assertEqual(self.run_async(go()), {"i": -20.0, "peak": -3.0, "start": 0.0, "end": None})
        self.assertEqual(self.fetched, [])


@unittest.skipIf(shutil.which("ffmpeg") is None, "needs ffmpeg")
class StreamedMeasureTest(unittest.TestCase):
    """The route's measuring of a song with no file: through the stream cache."""

    def test_through_the_stream_cache(self):
        import routers.loudness as route
        from streaming import Resolved, Streaming

        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src.m4a"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:duration=3", "-c:a", "aac", str(src)],
                check=True,
            )
            data = src.read_bytes()
            s = Streaming(
                Path(d) / "cache",
                1 << 30,
                resolve=lambda vid, q: Resolved(
                    url="u", headers={}, ext="m4a", size=len(data), format_id="140",
                    expires_at=9e12,
                ),
                fetch=lambda r, a, b: data[a : b + 1],
            )
            old = route.streaming
            route.streaming = s
            try:
                m = asyncio.run(route._fetch_measure("ggggggggggg"))
            finally:
                route.streaming = old
        self.assertLess(m["i"], -5)

    def test_waits_for_the_song_already_arriving(self):
        """The song playing is being fetched: measured from that file, not
        fetched again in another quality."""
        import routers.loudness as route
        from streaming import Resolved, Streaming

        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src.m4a"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:duration=3", "-c:a", "aac", str(src)],
                check=True,
            )
            data = src.read_bytes()
            asked = []

            def resolve(vid, q):
                asked.append(q)
                return Resolved(
                    url="u", headers={}, ext="m4a", size=len(data),
                    format_id="140", expires_at=9e12,
                )

            s = Streaming(
                Path(d) / "cache", 1 << 30, resolve=resolve,
                fetch=lambda r, a, b: data[a : b + 1],
            )

            async def go():
                await s.open("hhhhhhhhhhh", "high")  # the player's fetch
                first = await route._fetch_measure("hhhhhhhhhhh")
                # Asked for while the player still waits for its link.
                opening = asyncio.create_task(s.open("iiiiiiiiiii", "high"))
                await asyncio.sleep(0)
                second = await route._fetch_measure("iiiiiiiiiii")
                await opening
                return first, second

            old = route.streaming
            route.streaming = s
            try:
                measured = asyncio.run(go())
            finally:
                route.streaming = old
        for m in measured:
            self.assertLess(m["i"], -5)
        self.assertEqual(asked, ["high", "high"])


if __name__ == "__main__":
    unittest.main()
