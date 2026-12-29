# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Letting phones in from the home network. Nothing here listens outside
this PC."""

import asyncio
import http.client
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import uvicorn

import serve
from shared import sharing as module
from shared.gate import Gate
from shared.pairing import Devices, _hash
from shared.sharing import Sharing, at_home, firewall, proof, who

PHONE = "192.168.1.20"
PC = "192.168.1.20"
TAILSCALE = "100.64.0.5"
NONCE = "0123456789abcdef"
WHO = "37fd7b135e99baba"
PROOF = "9dbd48b21898b0e6d652111cf26ebea4aa82be04fc3f7341d371b5a1741c89ec"


async def _hello(scope, receive, send):
    if scope["type"] != "http":
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"hello"})


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "sharing.json"
        self.devices = Devices(Path(self.dir.name) / "devices.json")
        self.sharing = self.made()

    def made(self, host="127.0.0.1"):
        s = Sharing(self.path, self.devices, host=host, port=43817)
        s.listens_at = "127.0.0.1"
        s.ask_port = 0
        return s

    def paired(self):
        code, _ = self.devices.new_code()
        return self.devices.pair(code, "Phone")[1]


class WhoGetsIn(Base):
    def test_home_networks(self):
        for host in (PHONE, "::ffff:" + PHONE):
            self.assertTrue(at_home(host), host)
        for host in ("8.8.8.8", "127.0.0.1", TAILSCALE, "169.254.1.1", "", None, "pc"):
            self.assertFalse(at_home(host), host)

    def ask(self, gate, client, key=None, path="/library/sync", method="POST"):
        headers = {"host": f"{PC}:43827"}
        if key:
            headers["authorization"] = f"Bearer {key}"
        return gate.decide(
            client=client, method=method, path=path, headers=headers, query_key=None
        ).status

    def test_a_paired_phone_at_home_only_while_its_on(self):
        key = self.paired()
        gate = Gate(self.devices, lets_in=self.sharing.lets_in)
        self.assertEqual(self.ask(gate, PHONE, key), 403)
        self.assertEqual(self.ask(gate, PHONE, path="/pair"), 403)
        self.sharing.on = True
        self.assertIsNone(self.ask(gate, PHONE, key))
        self.assertIsNone(self.ask(gate, TAILSCALE, key))
        self.assertIsNone(self.ask(gate, PHONE, path="/pair"))
        self.assertEqual(self.ask(gate, PHONE), 401)
        self.assertEqual(self.ask(gate, PHONE, "wrong"), 401)
        self.assertEqual(self.ask(gate, "8.8.8.8", key), 403)

    def test_a_server_left_on_by_itself_still_takes_tailscale(self):
        s = self.made(host="0.0.0.0")
        self.assertTrue(s.lets_in(TAILSCALE, True))
        self.assertFalse(s.lets_in(PHONE, False))
        s.on = True
        self.assertTrue(s.lets_in(PHONE, False))
        self.assertEqual(s.port, 43817)


class FindingIt(Base):
    def setUp(self):
        super().setUp()
        self.sharing.on = True
        self.sharing._server = mock.Mock()
        self.sharing._port = 43827
        toward = mock.patch.object(module, "_toward", return_value=PC)
        toward.start()
        self.addCleanup(toward.stop)

    def ask(self, host=PHONE, **more):
        asked = {"burbeat": "where", "nonce": NONCE, **more}
        return self.sharing.answer(json.dumps(asked).encode(), host)

    def test_to_anyone_only_while_it_shows_a_code(self):
        self.assertIsNone(self.ask())
        code, _ = self.devices.new_code()
        told = self.ask()
        self.assertEqual((told["port"], told["name"]), (43827, socket.gethostname()))
        self.devices.pair(code, "Phone")
        self.assertIsNone(self.ask())

    def test_to_a_paired_phone_with_a_proof(self):
        mine = _hash(self.paired())
        self.paired()  # another one's
        told = self.ask(who=who(mine))
        self.assertEqual(told["proof"], proof(mine, NONCE, PC, 43827))
        self.assertNotIn("name", told)
        self.assertNotIn(mine, json.dumps(told))
        self.assertIsNone(self.ask(who="somebody"))
        self.devices.unpair(self.devices.list()[0]["id"])
        self.assertIsNone(self.ask(who=who(mine)))

    def test_the_proof_the_app_checks(self):
        # test/pc_finder_test.dart has the same one.
        key_hash = _hash("key")
        self.assertEqual(who(key_hash), WHO)
        self.assertEqual(proof(key_hash, NONCE, PHONE, 43827), PROOF)

    def test_nothing_to_the_rest(self):
        self.devices.new_code()
        self.assertIsNone(self.ask(host="8.8.8.8"))
        for asked in (b"", b"[]", b"\xff", b'{"burbeat":"where"}', b'{"nonce":"0123456789"}'):
            self.assertIsNone(self.sharing.answer(asked, PHONE), asked)
        self.assertIsNone(self.ask(nonce="x" * 100))
        self.sharing.on = False
        self.assertIsNone(self.ask())


class Listening(Base):
    """The app's server, on and off without starting again."""

    def setUp(self):
        super().setUp()
        self.server = serve.quiet_server(
            uvicorn.Config(_hello, host="127.0.0.1", port=0, log_config=None, lifespan="off")
        )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(
            target=lambda: self.loop.run_until_complete(self.server.serve()), daemon=True
        )
        self.thread.start()
        until = time.monotonic() + 10
        while not self.server.started and time.monotonic() < until:
            time.sleep(0.01)
        self.sharing.serve = lambda s: serve.serve_also(self.server, s)
        self.addCleanup(self.leave)

    def made(self, **more):
        s = super().made(**more)
        self.all = [*getattr(self, "all", []), s]
        return s

    def stop(self, one):
        """Where the server does it: its own thread."""

        async def stop():
            one.stop()

        self.run_there(stop())

    def leave(self):
        for one in self.all:
            self.stop(one)
        self.server.leave()
        self.thread.join(5)
        self.loop.close()

    def run_there(self, waits):
        return asyncio.run_coroutine_threadsafe(waits, self.loop).result(10)

    def get(self, port):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request("GET", "/")
            return c.getresponse().read()
        finally:
            c.close()

    def test_on_off_and_as_it_was_left(self):
        self.assertIsNone(self.sharing.port)
        self.run_there(self.sharing.set(True))
        port = self.sharing.port
        self.assertIn(port, range(module.FIRST_PORT, module.FIRST_PORT + module.PORTS))
        self.assertEqual(self.get(port), b"hello")
        self.run_there(self.sharing.set(True))
        self.assertEqual(self.sharing.port, port)

        self.run_there(self.sharing.set(False))
        self.assertIsNone(self.sharing.port)
        with self.assertRaises(OSError):
            self.get(port)

        self.run_there(self.sharing.set(True))
        self.stop(self.sharing)
        again = self.made()
        again.serve = self.sharing.serve
        self.run_there(again.start())
        self.assertEqual((again.on, again.port), (True, port))
        self.assertEqual(self.get(port), b"hello")

        # Something else took its port: another one, and that's kept.
        self.stop(again)
        with socket.create_server(("127.0.0.1", port)):
            other = self.made()
            other.serve = self.sharing.serve
            self.run_there(other.start())
            self.assertNotEqual(other.port, port)
            self.assertEqual(self.get(other.port), b"hello")

    def test_left_off_it_stays_off(self):
        self.run_there(self.sharing.start())
        self.assertIsNone(self.sharing.port)
        self.assertEqual(self.sharing.addresses(), [])

    def test_it_answers_through_the_network(self):
        self.devices.new_code()
        self.run_there(self.sharing.set(True))
        with (
            mock.patch.object(module, "at_home", return_value=True),
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as phone,
        ):
            phone.settimeout(5)
            # One that leaves before the answer doesn't stop it (Windows).
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as gone:
                gone.sendto(self.asked(), ("127.0.0.1", self.sharing.ask_port))
            phone.sendto(b"noise", ("127.0.0.1", self.sharing.ask_port))
            phone.sendto(self.asked(), ("127.0.0.1", self.sharing.ask_port))
            told = json.loads(phone.recv(1024))
        self.assertEqual(told["port"], self.sharing.port)

    def asked(self):
        return json.dumps({"burbeat": "where", "nonce": NONCE}).encode()


@unittest.skipUnless(sys.platform == "win32", "Windows' firewall")
class Firewall(unittest.TestCase):
    def told(self, *rules):
        import winreg

        values = [(str(i), r, 1) for i, r in enumerate(rules)]
        with (
            mock.patch.object(winreg, "OpenKey"),
            mock.patch.object(winreg, "QueryInfoKey", return_value=(0, len(values), 0)),
            mock.patch.object(winreg, "EnumValue", side_effect=lambda _, i: values[i]),
        ):
            return firewall(r"C:\Apps\python.exe")

    def test_what_it_says(self):
        yes = r"v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol=6|App=C:\apps\Python.exe|Name=x|"
        self.assertEqual(self.told(), "unknown")
        self.assertEqual(self.told(yes), "open")
        self.assertEqual(self.told(yes, yes.replace("Allow", "Block")), "blocked")
        self.assertEqual(self.told(yes.replace("apps", "other")), "unknown")
        self.assertEqual(self.told(yes.replace("TRUE", "FALSE")), "unknown")


if __name__ == "__main__":
    unittest.main()
