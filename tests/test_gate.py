# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Who may talk to the server at all."""

import tempfile
import unittest
from pathlib import Path

from shared.gate import LOCKOUT, MAX_FAILURES, MAX_PAIR_TRIES_PER_MINUTE, Gate, host_header_ok
from shared.pairing import Devices

PHONE = "100.64.0.5"  # a Tailscale address
LAN = "192.168.1.20"  # the home Wi-Fi


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class GateTest(unittest.TestCase):
    def test_tailscale_range(self):
        from shared.gate import TAILSCALE, on_tailscale

        self.assertEqual(TAILSCALE[0].prefixlen, 10)
        self.assertTrue(on_tailscale(PHONE))
        self.assertFalse(on_tailscale(LAN))
        self.assertFalse(on_tailscale("8.8.8.8"))

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.devices = Devices(Path(self.dir.name) / "devices.json")
        self.clock = Clock()
        self.gate = Gate(self.devices, clock=self.clock)
        code, _ = self.devices.new_code()
        _, self.key = self.devices.pair(code, "Phone")

    def tearDown(self):
        self.dir.cleanup()

    def ask(self, client=PHONE, path="/search", method="GET", key=None, query_key=None, **extra):
        headers = {"host": "100.64.0.5:8000", **extra}
        if key:
            headers["authorization"] = f"Bearer {key}"
        return self.gate.decide(
            client=client, method=method, path=path, headers=headers, query_key=query_key
        )

    def test_paired_device_over_tailscale(self):
        self.assertIsNone(self.ask(key=self.key).status)
        self.assertIsNone(self.ask(query_key=self.key, path="/play/x").status)
        self.assertEqual(self.ask().status, 401)
        self.assertEqual(self.ask(key="wrong").status, 401)

    def test_on_a_phone_only_its_own_app(self):
        self.gate.own_key = "secret"
        here = {"client": "127.0.0.1"}
        self.assertIsNone(self.ask(**here, key="secret").status)
        self.assertIsNone(self.ask(**here, query_key="secret", path="/play/x").status)
        for path, method in (("/library/sync", "POST"), ("/pair", "POST"), ("/health", "GET")):
            self.assertEqual(self.ask(**here, path=path, method=method).status, 401)
        self.assertEqual(self.ask(**here, key="other").status, 401)
        # Not even a paired device: nothing pairs with a phone.
        self.assertEqual(self.ask(key=self.key).status, 401)

    def test_the_pc_itself_needs_no_key(self):
        d = self.ask(client="127.0.0.1")
        self.assertIsNone(d.status)
        self.assertEqual(d.caller, "pc")

    def test_other_networks_are_refused_even_with_the_key(self):
        self.assertEqual(self.ask(client=LAN, key=self.key).status, 403)
        self.assertEqual(self.ask(client="203.0.113.9", key=self.key).status, 403)
        self.assertEqual(self.ask(client=LAN, path="/pair", method="POST").status, 403)

    def test_browsers_are_refused_even_on_the_pc(self):
        for extra in ({"origin": "https://evil.example"}, {"sec-fetch-site": "same-origin"}):
            self.assertEqual(self.ask(client="127.0.0.1", **extra).status, 403)
        # A page that rebinds its name to this PC still names itself.
        d = self.gate.decide(
            client="127.0.0.1", method="GET", path="/pair/devices",
            headers={"host": "evil.example:8000"}, query_key=None,
        )
        self.assertEqual(d.status, 403)

    def test_host_names(self):
        for ok in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000", "100.64.0.5", "pc.tail1234.ts.net"):
            self.assertTrue(host_header_ok(ok), ok)
        for bad in ("evil.example", "", None, "100.64.0.5.evil.example"):
            self.assertFalse(host_header_ok(bad), bad)

    def test_wrong_keys_lock_the_address_out(self):
        for _ in range(MAX_FAILURES):
            self.ask(key="wrong")
        self.assertEqual(self.ask(key=self.key).status, 429)
        self.assertIsNone(self.ask(client="fd7a:115c:a1e0::5", key=self.key).status)  # others aren't
        self.clock.now += LOCKOUT + 1
        self.assertIsNone(self.ask(key=self.key).status)

    def test_asking_without_a_key_doesnt_lock_out(self):
        for _ in range(MAX_FAILURES * 2):
            self.assertEqual(self.ask(path="/pair/check").status, 401)
        self.assertIsNone(self.ask(key=self.key).status)

    def test_pairing_is_open_but_limited(self):
        for _ in range(MAX_PAIR_TRIES_PER_MINUTE):
            self.assertIsNone(self.ask(path="/pair", method="POST").status)
        self.assertEqual(self.ask(path="/pair", method="POST").status, 429)
        self.clock.now += 61
        self.assertIsNone(self.ask(path="/pair", method="POST").status)


if __name__ == "__main__":
    unittest.main()
