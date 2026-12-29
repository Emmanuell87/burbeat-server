# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""YouTube Music's lyrics as the app takes them."""

import unittest
from types import SimpleNamespace

from routers.lyrics import lyrics_answer


def _line(ms, text):
    return SimpleNamespace(start_time=ms, text=text)


class LyricsAnswerTest(unittest.TestCase):
    def test_timed_lines_become_lrc_and_plain(self):
        answer = lyrics_answer({
            "lyrics": [_line(10, "Hello"), _line(65_430, "Again")],
            "source": "Source: LyricFind",
            "hasTimestamps": True,
        })
        self.assertEqual(answer, {
            "synced": "[00:00.01]Hello\n[01:05.43]Again",
            "plain": "Hello\nAgain",
            "source": "LyricFind",
        })

    def test_plain_only(self):
        answer = lyrics_answer({
            "lyrics": "Line one\nLine two\n",
            "source": "Source: Musixmatch",
            "hasTimestamps": False,
        })
        self.assertIsNone(answer["synced"])
        self.assertEqual(answer["plain"], "Line one\nLine two")

    def test_nothing(self):
        self.assertIsNone(lyrics_answer(None))
        self.assertIsNone(lyrics_answer({"lyrics": "", "hasTimestamps": False}))


if __name__ == "__main__":
    unittest.main()
