# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""A pasted link shown as a search result: one video's details."""

import unittest

from routers.search import song_item


def _details(**extra) -> dict:
    return {
        "videoId": "aBcDeFgHiJ4",
        "title": "An Opening",
        "author": "A channel",
        "lengthSeconds": "149",
        "thumbnail": {"thumbnails": [
            {"url": "https://i.ytimg.com/vi/x/default.jpg", "width": 120, "height": 90},
            {"url": "https://i.ytimg.com/vi/x/hq720.jpg", "width": 1280, "height": 720},
        ]},
        **extra,
    }


class SongItemTest(unittest.TestCase):
    def test_a_video_has_its_largest_thumbnail(self):
        self.assertEqual(song_item(_details()), {
            "youtube_id": "aBcDeFgHiJ4",
            "title": "An Opening",
            "author": "A channel",
            "duration": 149,
            "thumbnail_url": "https://i.ytimg.com/vi/x/hq720.jpg",
            "view_count": None,
        })

    def test_a_song_has_its_square_cover_and_artist(self):
        item = song_item(_details(
            author="The Singer - Topic",
            musicVideoType="MUSIC_VIDEO_TYPE_ATV",
            thumbnail={"thumbnails": [
                {"url": "https://lh3.googleusercontent.com/a=w60-h60-l90-rj",
                 "width": 60, "height": 60},
                {"url": "https://lh3.googleusercontent.com/a=w544-h544-l90-rj",
                 "width": 544, "height": 544},
            ]},
        ))
        self.assertEqual(item["author"], "The Singer")
        self.assertEqual(
            item["thumbnail_url"],
            "https://lh3.googleusercontent.com/a=w1200-h1200-l90-rj",
        )

    def test_a_live_stream_or_nothing_is_not_a_song(self):
        self.assertIsNone(song_item(_details(isLiveContent=True)))
        self.assertIsNone(song_item({}))


if __name__ == "__main__":
    unittest.main()
