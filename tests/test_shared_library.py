# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The shared library: pairing and merging what devices change."""

import tempfile
import unittest
from pathlib import Path

from shared.library_store import ChangeError, LibraryStore
from shared.pairing import CODE_SECONDS, MAX_TRIES, Devices, PairingError, is_local


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class PairingTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.devices = Devices(Path(self.dir.name) / "devices.json", clock=self.clock)

    def tearDown(self):
        self.dir.cleanup()

    def test_pairs_with_the_code_once_and_knows_the_key(self):
        code, seconds = self.devices.new_code()
        self.assertEqual(len(code), 6)
        self.assertEqual(seconds, CODE_SECONDS)
        device_id, key = self.devices.pair(f"{code[:3]} {code[3:]}", "Phone")
        self.assertEqual(self.devices.device_for(key)["id"], device_id)
        self.assertIsNone(self.devices.device_for("other"))
        self.assertNotIn(key, (Path(self.dir.name) / "devices.json").read_text())
        with self.assertRaises(PairingError):
            self.devices.pair(code, "Again")  # used up
        self.assertEqual([d["name"] for d in self.devices.list()], ["Phone"])
        self.assertTrue(self.devices.unpair(device_id))
        self.assertIsNone(self.devices.device_for(key))

    def test_code_expires_and_dies_after_too_many_tries(self):
        code, _ = self.devices.new_code()
        self.clock.now += CODE_SECONDS + 1
        with self.assertRaisesRegex(PairingError, "expired"):
            self.devices.pair(code, "Phone")
        code, _ = self.devices.new_code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(MAX_TRIES - 1):
            with self.assertRaisesRegex(PairingError, "Wrong"):
                self.devices.pair(wrong, "Phone")
        with self.assertRaisesRegex(PairingError, "Too many"):
            self.devices.pair(wrong, "Phone")
        with self.assertRaises(PairingError):
            self.devices.pair(code, "Phone")

    def test_device_info_rename_and_pc(self):
        code, _ = self.devices.new_code()
        device_id, _ = self.devices.pair(code, "Phone")
        self.devices.synced(
            device_id,
            {"model": "Galaxy A54", "os": "Android 14", "downloaded": 38,
             "downloaded_bytes": 2_000_000_000, "secret": "x", "songs": True,
             "app": "y" * 200},
            "100.64.0.5",
        )
        d = self.devices.get(device_id)
        self.assertEqual(d["address"], "100.64.0.5")
        self.assertIn("last_sync", d)
        self.assertNotIn("key", d)
        self.assertEqual(
            d["info"],
            {"model": "Galaxy A54", "os": "Android 14", "app": "y" * 60,
             "downloaded": 38, "downloaded_bytes": 2_000_000_000},
        )
        self.assertTrue(self.devices.rename(device_id, "  Mi cel  "))
        self.assertEqual(self.devices.get(device_id)["name"], "Mi cel")
        self.assertFalse(self.devices.rename(device_id, "   "))
        self.assertFalse(self.devices.rename("nope", "x"))
        self.devices.synced("pc", {"name": "Desk", "songs": 44}, None)
        self.assertEqual(self.devices.pc()["info"], {"name": "Desk", "songs": 44})
        self.devices.synced("gone", {"model": "x"}, None)  # unpaired: ignored

    def test_local_addresses(self):
        self.assertTrue(is_local("127.0.0.1"))
        self.assertTrue(is_local("::1"))
        self.assertFalse(is_local("203.0.113.9"))
        self.assertFalse(is_local(None))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = LibraryStore(Path(self.dir.name) / "library.db")

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def song(self, sid, at, **kw):
        return {"id": sid, "title": kw.pop("title", sid), "author": "A", "updated_at": at, **kw}

    def test_both_devices_additions_stay_and_newest_name_wins(self):
        pl = {"uid": "p1", "name": "Gym", "created_at": 1, "updated_at": 1}
        self.store.apply({"songs": [self.song("aaa", 1), self.song("bbb", 1)], "playlists": [pl]})
        start = self.store.rev
        # The phone (offline) adds aaa and renames; the PC adds bbb, renames earlier.
        self.store.apply(
            {
                "playlists": [{**pl, "name": "Gym 2", "updated_at": 5}],
                "entries": [{"playlist": "p1", "song": "aaa", "position": 0, "updated_at": 5}],
            }
        )
        self.store.apply(
            {
                "playlists": [{**pl, "name": "Old", "updated_at": 3}],
                "entries": [{"playlist": "p1", "song": "bbb", "position": 1, "updated_at": 3}],
            }
        )
        got = self.store.since(0)
        self.assertEqual([p["name"] for p in got["playlists"]], ["Gym 2"])
        self.assertEqual(sorted(e["song"] for e in got["entries"]), ["aaa", "bbb"])
        changed = self.store.since(start)
        self.assertEqual(len(changed["entries"]), 2)
        self.assertGreater(changed["rev"], start)

    def test_removal_is_a_mark_and_a_newer_add_brings_it_back(self):
        self.store.apply({"songs": [self.song("aaa", 1)]})
        rev = self.store.rev
        self.store.apply({"songs": [self.song("aaa", 2, removed=True)]})
        got = self.store.since(rev)["songs"]
        self.assertEqual([(s["id"], s["removed"]) for s in got], [("aaa", True)])
        self.store.apply({"songs": [self.song("aaa", 1)]})  # older: ignored
        self.assertTrue(self.store.since(0)["songs"][0]["removed"])
        self.store.apply({"songs": [self.song("aaa", 9)]})
        self.assertFalse(self.store.since(0)["songs"][0]["removed"])

    def test_nothing_newer_changes_nothing(self):
        self.store.apply({"songs": [self.song("aaa", 5)]})
        rev = self.store.rev
        self.store.apply({"songs": [self.song("aaa", 5, title="Other")]})
        self.assertEqual(self.store.rev, rev)

    def test_bad_changes_are_refused_whole(self):
        with self.assertRaises(ChangeError):
            self.store.apply({"songs": [self.song("aaa", 1), {"id": "bbb"}]})
        self.assertEqual(self.store.since(0)["songs"], [])

    def test_pc_files(self):
        audio = Path(self.dir.name) / "aaa.opus"
        audio.write_bytes(b"x")
        self.store.set_files({"aaa": str(audio), "bbb": str(Path(self.dir.name) / "gone.opus")})
        self.assertEqual(self.store.file_of("aaa"), audio)
        self.assertIsNone(self.store.file_of("bbb"))  # the file isn't there
        self.assertEqual(self.store.songs_on_pc(), ["aaa", "bbb"])
        self.store.set_files({})
        self.assertIsNone(self.store.file_of("aaa"))


class CallerTest(unittest.TestCase):
    """Who may use the library routes."""

    def request(self, host, key=None):
        from starlette.requests import Request

        headers = [(b"authorization", f"Bearer {key}".encode())] if key else []
        return Request(
            {"type": "http", "client": (host, 1), "headers": headers, "query_string": b""}
        )

    def test_pc_or_a_paired_key(self):
        from fastapi import HTTPException

        from routers import library

        with tempfile.TemporaryDirectory() as d:
            saved = library.devices
            library.devices = Devices(Path(d) / "devices.json")
            try:
                self.assertEqual(library._caller(self.request("127.0.0.1")), "pc")
                with self.assertRaises(HTTPException) as e:
                    library._caller(self.request("203.0.113.9"))
                self.assertEqual(e.exception.status_code, 401)
                code, _ = library.devices.new_code()
                device, key = library.devices.pair(code, "Phone")
                self.assertEqual(library._caller(self.request("203.0.113.9", key)), device)
                from starlette.requests import Request

                by_query = Request(
                    {
                        "type": "http",
                        "client": ("203.0.113.9", 1),
                        "headers": [],
                        "query_string": f"key={key}".encode(),
                    }
                )
                self.assertEqual(library._caller(by_query), device)
                with self.assertRaises(HTTPException) as e:
                    library._pc_only(self.request("203.0.113.9", key))
                self.assertEqual(e.exception.status_code, 403)
            finally:
                library.devices = saved


if __name__ == "__main__":
    unittest.main()
