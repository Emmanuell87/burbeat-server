"""Continue on another device what one is playing."""

import unittest

from shared.now_playing import OFFER_SECONDS, STILL_PLAYING_SECONDS, NowPlaying


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def song(i):
    return {"id": f"id{i}", "title": f"Song {i}", "author": "A", "duration": 180}


class NowPlayingTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.now = NowPlaying(clock=self.clock)

    def play(self, device="pc", playing=True, position=87_000):
        return self.now.report(
            device,
            "Desk",
            {
                "song": song(2),
                "position": position,
                "playing": playing,
                "queue": [song(1), song(2), song(3)],
                "index": 1,
                "up_next": [song(9)],
                "repeat": "off",
                "secret": "dropped",
            },
        )

    def test_others_see_it_moving_on_while_it_plays(self):
        self.play()
        self.assertEqual(self.now.others("pc"), [])
        self.clock.now += 10
        [s] = self.now.others("phone")
        self.assertEqual(s["name"], "Desk")
        self.assertEqual(s["song"]["id"], "id2")
        self.assertEqual(s["position"], 97_000)
        self.assertTrue(s["playing"])
        self.assertEqual([x["id"] for x in s["queue"]], ["id1", "id2", "id3"])
        self.assertEqual(s["up_next"][0]["id"], "id9")
        self.assertNotIn("secret", s)

    def test_a_silent_player_counts_as_paused_and_old_ones_go(self):
        self.play()
        self.clock.now += STILL_PLAYING_SECONDS + 100
        [s] = self.now.others("phone")
        self.assertFalse(s["playing"])
        self.assertEqual(s["position"], 87_000 + STILL_PLAYING_SECONDS * 1000)
        self.clock.now += OFFER_SECONDS
        self.assertEqual(self.now.others("phone"), [])

    def test_paused_stays_where_it_was(self):
        self.play(playing=False)
        self.clock.now += 120
        [s] = self.now.others("phone")
        self.assertEqual(s["position"], 87_000)

    def test_taking_it_tells_the_first_device_once(self):
        self.play()
        self.clock.now += 3
        got = self.now.take("pc", "Galaxy")
        self.assertEqual(got["position"], 90_000)
        self.assertEqual(self.now.others("other"), [])  # not offered twice
        self.assertEqual(self.play(), {"taken_by": "Galaxy"})
        self.assertIsNone(self.now.take("nobody", "Galaxy"))

    def test_nothing_playing_clears_it(self):
        self.play()
        self.now.report("pc", "Desk", {"song": None})
        self.assertEqual(self.now.others("phone"), [])

    def test_bad_songs_are_dropped(self):
        self.now.report(
            "pc",
            "Desk",
            {"song": song(1), "queue": [song(1), {"title": "no id"}, "x"],
             "index": 9, "playing": True},
        )
        [s] = self.now.others("phone")
        self.assertEqual(len(s["queue"]), 1)
        self.assertEqual(s["index"], 0)


if __name__ == "__main__":
    unittest.main()
