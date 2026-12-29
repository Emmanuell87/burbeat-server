# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

import unittest

from routers.radio import _seconds, radio_items


def _track(vid, title="T", artists=("A",), length="3:04", thumbs=None):
    return {
        "videoId": vid,
        "title": title,
        "artists": [{"name": a} for a in artists],
        "length": length,
        "thumbnail": thumbs
        if thumbs is not None
        else [
            {"url": "small", "width": 60},
            {"url": "big", "width": 120},
        ],
    }


class RadioTest(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(_seconds("3:04"), 184)
        self.assertEqual(_seconds("1:02:03"), 3723)
        self.assertEqual(_seconds(None), 0)
        self.assertEqual(_seconds("live"), 0)

    def test_items_like_search_results(self):
        items = radio_items("seed", [_track("a", "Song", ("X", "Y"))], 25)
        self.assertEqual(
            items,
            [{
                "youtube_id": "a",
                "title": "Song",
                "author": "X",
                "duration": 184,
                "thumbnail_url": "big",
                "view_count": None,
            }],
        )

    def test_skips_the_seed_repeats_and_unplayable(self):
        tracks = [_track("seed"), _track("a"), _track("a"), {"title": "x"}, _track("b")]
        self.assertEqual(
            [i["youtube_id"] for i in radio_items("seed", tracks, 25)], ["a", "b"]
        )

    def test_limit_and_missing_fields(self):
        tracks = [_track(str(n), artists=(), length=None, thumbs=[]) for n in range(5)]
        items = radio_items("seed", tracks, 3)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["author"], "")
        self.assertEqual(items[0]["thumbnail_url"], "")
        self.assertEqual(items[0]["duration"], 0)


if __name__ == "__main__":
    unittest.main()
