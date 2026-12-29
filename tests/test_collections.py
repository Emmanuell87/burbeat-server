# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""A pasted link to an album or a playlist: which links, and its songs."""

import unittest

from routers.collections import MAX_SONGS, album_answer, playlist_answer
from youtube_links import youtube_list_id, youtube_video_id


class ListLinkTest(unittest.TestCase):
    def test_playlist_and_album_links(self):
        self.assertEqual(
            youtube_list_id("https://music.youtube.com/playlist?list=OLAK5uy_abcdefghijk&si=x"),
            "OLAK5uy_abcdefghijk",
        )
        self.assertEqual(
            youtube_list_id("youtube.com/playlist?list=PLabcdefghijkl"),
            "PLabcdefghijkl",
        )
        self.assertEqual(
            youtube_list_id("https://music.youtube.com/browse/MPREb_abcdefghij"),
            "MPREb_abcdefghij",
        )

    def test_a_song_from_a_list_stays_a_song(self):
        url = "https://www.youtube.com/watch?v=aBcDeFgHiJ4&list=PLabcdefghijkl"
        self.assertIsNone(youtube_list_id(url))
        self.assertEqual(youtube_video_id(url), "aBcDeFgHiJ4")

    def test_not_lists(self):
        for url in [
            "https://www.youtube.com/playlist?list=RDabcdefghijk",  # a mix
            "https://example.com/playlist?list=PLabcdefghijkl",
            "https://music.youtube.com/browse/UCabcdefghijkl",  # an artist
            "https://www.youtube.com/playlist",
        ]:
            self.assertIsNone(youtube_list_id(url), url)


def _track(i, **extra):
    return {
        "videoId": f"video{i:06d}",
        "title": f"Track {i}",
        "artists": [{"name": "The Band"}],
        "duration_seconds": 200 + i,
        "thumbnails": None,
        "isAvailable": True,
        **extra,
    }


class AnswerTest(unittest.TestCase):
    def test_an_album_shares_its_cover_and_skips_what_cant_play(self):
        answer = album_answer({
            "title": "First",
            "year": "1999",
            "artists": [{"name": "The Band"}, {"name": "Guest"}],
            "thumbnails": [
                {"url": "https://lh3.googleusercontent.com/a=w60-h60-l90-rj", "width": 60},
                {"url": "https://lh3.googleusercontent.com/a=w544-h544-l90-rj", "width": 544},
            ],
            "tracks": [_track(1), _track(2, isAvailable=False), _track(3, videoId=None)],
        })
        self.assertEqual(answer["kind"], "album")
        self.assertEqual(answer["author"], "The Band, Guest")
        cover = "https://lh3.googleusercontent.com/a=w1200-h1200-l90-rj"
        self.assertEqual(answer["thumbnail_url"], cover)
        self.assertEqual(answer["songs"], [{
            "youtube_id": "video000001",
            "title": "Track 1",
            "author": "The Band",
            "duration": 201,
            "thumbnail_url": cover,
            "view_count": None,
        }])

    def test_an_album_plays_its_released_songs_not_their_videos(self):
        album = {
            "title": "The Album",
            "artists": [{"name": "the band"}],
            "thumbnails": [{"url": "c", "width": 1}],
            "tracks": [
                {"videoId": "omv_paperbo", "title": "Paper Boat",
                 "duration_seconds": 323,
                 "videoType": "MUSIC_VIDEO_TYPE_OMV"},
                {"videoId": "atv_already", "title": "HARBOR",
                 "duration_seconds": 203,
                 "videoType": "MUSIC_VIDEO_TYPE_ATV"},
                {"videoId": "omv_nomatch", "title": "Bonus",
                 "duration_seconds": 100,
                 "videoType": "MUSIC_VIDEO_TYPE_OMV"},
            ],
        }
        audio = [
            {"videoId": "atv_paperbo", "title": "paper boat",
             "duration_seconds": 323},
            {"videoId": "atv_other__", "title": "HARBOR",
             "duration_seconds": 203},
        ]
        ids = [s["youtube_id"] for s in album_answer(album, audio)["songs"]]
        self.assertEqual(ids, ["atv_paperbo", "atv_already", "omv_nomatch"])
        # Same count, another spelling: found by its place.
        audio.append({"videoId": "atv_bonus__", "title": "Bonus (Live)",
                      "duration_seconds": 101})
        ids = [s["youtube_id"] for s in album_answer(album, audio)["songs"]]
        self.assertEqual(ids, ["atv_paperbo", "atv_already", "atv_bonus__"])
        # An album with no audio list comes as it is.
        ids = [s["youtube_id"] for s in album_answer(album)["songs"]]
        self.assertEqual(ids, ["omv_paperbo", "atv_already", "omv_nomatch"])

    def test_a_playlist_keeps_each_songs_cover_and_a_limit(self):
        tracks = [
            _track(i, thumbnails=[{"url": f"https://i.ytimg.com/{i}.jpg", "width": 120}])
            for i in range(MAX_SONGS + 5)
        ]
        answer = playlist_answer({
            "title": "Gym",
            "author": {"name": "Someone"},
            "thumbnails": [],
            "tracks": tracks,
        })
        self.assertEqual(answer["kind"], "playlist")
        self.assertEqual(answer["author"], "Someone")
        self.assertEqual(len(answer["songs"]), MAX_SONGS)
        self.assertEqual(answer["songs"][2]["thumbnail_url"], "https://i.ytimg.com/2.jpg")


if __name__ == "__main__":
    unittest.main()
