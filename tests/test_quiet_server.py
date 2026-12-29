# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The app's server sleeps while nobody asks it anything."""

import asyncio
import threading
import time
import unittest
import urllib.request

import uvicorn

import serve


async def _app(scope, receive, send):
    if scope["type"] != "http":
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"hello"})


class QuietServer(unittest.TestCase):
    def setUp(self):
        self.server = serve.quiet_server(
            uvicorn.Config(_app, host="127.0.0.1", port=0, log_config=None, lifespan="off")
        )
        self.woken = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        until = time.monotonic() + 10
        while not self.server.started and time.monotonic() < until:
            time.sleep(0.01)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/"

    def _run(self):
        loop = asyncio.new_event_loop()
        once = loop._run_once

        def counted():
            self.woken += 1
            once()

        loop._run_once = counted
        loop.run_until_complete(self.server.serve())
        loop.close()

    def _get(self):
        with urllib.request.urlopen(self.url, timeout=5) as r:
            return r.read()

    def test_it_sleeps_answers_and_leaves_at_once(self):
        self.assertEqual(self._get(), b"hello")
        time.sleep(0.3)
        before = self.woken
        time.sleep(1.5)  # uvicorn's own would wake fifteen times
        self.assertLessEqual(self.woken - before, 1)
        self.assertEqual(self._get(), b"hello")

        t = time.monotonic()
        self.server.leave()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        self.assertLess(time.monotonic() - t, 1)
        self.server.leave()  # already gone: nothing happens

    def tearDown(self):
        self.server.leave()
        self.thread.join(5)


if __name__ == "__main__":
    unittest.main()
