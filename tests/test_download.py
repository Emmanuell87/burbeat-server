# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

import tempfile
import unittest
from pathlib import Path

from routers.download import (
    DOWNLOAD_FORMAT,
    DOWNLOAD_FORMATS,
    KEEP_AUDIO,
    audio_file_of,
    media_type,
)


class DownloadFileTest(unittest.TestCase):
    def test_keeps_the_original_audio(self):
        # Opus first, and taken out of its container without encoding again.
        self.assertTrue(DOWNLOAD_FORMAT.startswith("bestaudio[acodec=opus]"))
        self.assertEqual(KEEP_AUDIO["preferredcodec"], "best")

    def test_three_qualities_all_opus_first(self):
        self.assertEqual(list(DOWNLOAD_FORMATS), ["high", "normal", "low"])
        for fmt in DOWNLOAD_FORMATS.values():
            self.assertTrue(fmt.startswith("bestaudio[acodec=opus]"))
        self.assertIn("abr<=80", DOWNLOAD_FORMATS["normal"])
        self.assertIn("abr<=56", DOWNLOAD_FORMATS["low"])

    def test_finds_the_extracted_audio(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("abc.webm", "abc.opus", "abc.jpg", "other.opus"):
                Path(d, name).write_bytes(b"x")
            self.assertEqual(audio_file_of(d, "abc").name, "abc.opus")

    def test_an_m4a_song_stays_m4a(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "abc.m4a").write_bytes(b"x")
            self.assertEqual(audio_file_of(d, "abc").name, "abc.m4a")
            with self.assertRaises(FileNotFoundError):
                audio_file_of(d, "zzz")

    def test_media_types(self):
        self.assertEqual(media_type(Path("a.opus")), "audio/ogg")
        self.assertEqual(media_type(Path("a.M4A")), "audio/mp4")


if __name__ == "__main__":
    unittest.main()
