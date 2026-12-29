# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Remote control: orders between devices (shared/remote)."""

import unittest

from shared.now_playing import NowPlaying
from shared.remote import OPEN_SECONDS, ORDER_SECONDS, Remote, clean_order


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def song(i):
    return {"id": f"id{i}", "title": f"Song {i}", "author": "A", "duration": 180}


class CleanOrderTest(unittest.TestCase):
    def test_unknown_or_malformed_orders_are_refused(self):
        for bad in [None, "pause", {}, {"cmd": "format_disk"}, {"cmd": "volume"},
                    {"cmd": "volume", "value": True}, {"cmd": "load", "songs": []},
                    {"cmd": "add_up_next", "song": {"title": "no id"}},
                    {"cmd": "take_over", "state": {"song": None}}, {"cmd": "repeat"}]:
            self.assertIsNone(clean_order(bad), bad)

    def test_only_what_a_command_uses_is_kept(self):
        self.assertEqual(clean_order({"cmd": "pause", "extra": "x"}), {"cmd": "pause"})
        self.assertEqual(clean_order({"cmd": "clear_up_next"}), {"cmd": "clear_up_next"})
        self.assertEqual(clean_order({"cmd": "seek", "ms": 61000, "x": 1}), {"cmd": "seek", "ms": 61000})
        self.assertEqual(clean_order({"cmd": "volume", "value": 3}), {"cmd": "volume", "value": 1.0})
        self.assertEqual(clean_order({"cmd": "jump", "index": -4}), {"cmd": "jump", "index": 0})
        self.assertEqual(
            clean_order({"cmd": "jump_up_next", "index": 1, "id": "id2", "x": 1}),
            {"cmd": "jump_up_next", "index": 1, "id": "id2"},
        )
        self.assertEqual(clean_order({"cmd": "remove", "song": song(3), "x": 1})["song"]["id"], "id3")
        self.assertIsNone(clean_order({"cmd": "remove"}))
        moved = clean_order({"cmd": "queue_move", "list": "base", "from": 3, "to": 1, "id": "id3", "x": 1})
        self.assertEqual(moved, {"cmd": "queue_move", "list": "base", "id": "id3", "from": 3, "to": 1})
        dropped = clean_order({"cmd": "queue_drop", "list": "up_next", "index": 2, "id": "id2"})
        self.assertEqual(dropped, {"cmd": "queue_drop", "list": "up_next", "id": "id2", "index": 2})
        self.assertIsNone(clean_order({"cmd": "queue_drop", "list": "other", "index": 2, "id": "id2"}))
        self.assertIsNone(clean_order({"cmd": "queue_move", "list": "base", "from": 1, "to": 2}))

    def test_a_list_to_play_keeps_its_songs_and_where(self):
        order = clean_order({
            "cmd": "load", "songs": [song(1), {"no": "id"}, song(2)], "index": 9,
            "shuffled": 1, "from": "Gym", "from_kind": "playlist",
        })
        self.assertEqual([s["id"] for s in order["songs"]], ["id1", "id2"])
        self.assertEqual(order["index"], 1)
        self.assertTrue(order["shuffled"])
        self.assertEqual((order["from"], order["from_kind"]), ("Gym", "playlist"))

    def test_handing_over_carries_the_state_checked(self):
        order = clean_order({"cmd": "take_over", "state": {
            "song": song(2), "position": 5000, "playing": True,
            "queue": [song(1), song(2)], "index": 1, "shuffle": True,
            "volume": 0.4, "secret": "dropped",
        }})
        state = order["state"]
        self.assertEqual(state["song"]["id"], "id2")
        self.assertEqual((state["position"], state["index"], state["shuffle"]), (5000, 1, True))
        self.assertEqual(state["volume"], 0.4)
        self.assertNotIn("secret", state)


class RemoteTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.remote = Remote(clock=self.clock)

    def test_a_device_is_open_while_it_waits_and_a_moment_after(self):
        self.assertFalse(self.remote.is_open("phone"))
        self.remote.waiting("phone", True)
        self.clock.now += 1000
        self.assertTrue(self.remote.is_open("phone"))  # still waiting
        self.remote.waiting("phone", False)
        self.clock.now += OPEN_SECONDS - 1
        self.assertTrue(self.remote.is_open("phone"))
        self.assertEqual(self.remote.open_devices(), ["phone"])
        self.clock.now += 2
        self.assertFalse(self.remote.is_open("phone"))
        self.assertEqual(self.remote.open_devices(), [])

    def test_orders_reach_only_open_devices_once_in_order(self):
        self.assertFalse(self.remote.send("phone", {"cmd": "pause"}))
        self.remote.waiting("phone", True)
        self.assertTrue(self.remote.send("phone", {"cmd": "pause"}))
        self.assertTrue(self.remote.send("phone", {"cmd": "next"}))
        self.assertTrue(self.remote.has_orders("phone"))
        self.assertEqual(self.remote.take("phone"), [{"cmd": "pause"}, {"cmd": "next"}])
        self.assertEqual(self.remote.take("phone"), [])

    def test_late_orders_are_dropped(self):
        self.remote.waiting("phone", True)
        self.remote.send("phone", {"cmd": "pause"})
        self.clock.now += ORDER_SECONDS + 1
        self.remote.send("phone", {"cmd": "next"})
        self.assertEqual(self.remote.take("phone"), [{"cmd": "next"}])


class StateVersionTest(unittest.TestCase):
    def test_each_report_take_and_forget_moves_the_version(self):
        clock = Clock()
        now = NowPlaying(clock=clock)
        self.assertEqual(now.version("pc"), 0)
        self.assertIsNone(now.current("pc"))
        now.report("pc", "Desk", {"song": song(1), "playing": True, "position": 1000,
                                  "shuffle": True, "volume": 0.5, "duration": 180000})
        self.assertEqual(now.version("pc"), 1)
        clock.now += 2
        cur = now.current("pc")
        self.assertEqual(cur["position"], 3000)  # it moved on while playing
        self.assertEqual((cur["shuffle"], cur["volume"], cur["duration"]), (True, 0.5, 180000))
        now.take("pc", "Phone")
        self.assertEqual(now.version("pc"), 2)
        self.assertIsNone(now.current("pc"))
        now.forget("pc")
        self.assertEqual(now.version("pc"), 3)


if __name__ == "__main__":
    unittest.main()
