# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Asking for timed lyrics leaves the other requests alone."""

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import ytm_client


class TimedLyricsTest(unittest.TestCase):
    def test_many_at_once_never_change_the_shared_client(self):
        def client(ytm):
            return ytm.context["context"]["client"]["clientName"]

        web = client(ytm_client.ytm)
        asked, shared, busy = [], [], threading.Lock()

        def request(endpoint, body, *_):
            alone = busy.acquire(blocking=False)
            asked.append((alone, client(ytm_client._lyrics_ytm)))
            shared.append(client(ytm_client.ytm))
            time.sleep(0.01)
            if alone:
                busy.release()
            return {}

        with (
            mock.patch.object(ytm_client._lyrics_ytm, "_send_request", request),
            ThreadPoolExecutor(8) as pool,
        ):
            list(pool.map(ytm_client.timed_lyrics, [f"MPLYt_{i}" for i in range(16)]))

        self.assertEqual(asked, [(True, "ANDROID_MUSIC")] * 16)
        self.assertEqual(set(shared), {web})
        self.assertEqual(client(ytm_client.ytm), web)
        self.assertEqual(client(ytm_client._lyrics_ytm), web)


if __name__ == "__main__":
    unittest.main()
