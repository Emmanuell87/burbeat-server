# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The phone's stand-in for FastAPI and pydantic answers as they do."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# None of these reaches the internet.
_ASK = """
import asyncio, json, os, sys, tempfile
# All of it in a folder of its own: never this PC's library or cache.
folder = tempfile.mkdtemp()
os.environ["BURBEAT_DATA_DIR"] = folder + "/data"
os.environ["BURBEAT_STREAM_CACHE_DIR"] = folder + "/stream"
os.environ["BURBEAT_COOKIES_FILE"] = folder + "/none.txt"
os.environ["BURBEAT_STREAM_CACHE_MAX_MB"] = "300"
from main import app
from config import settings

async def ask(method, target, body=None, headers=()):
    path, _, query = target.partition("?")
    data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
    given, out = [{"type": "http.request", "body": data, "more_body": False}], []
    async def receive():
        return given.pop(0) if given else await asyncio.sleep(3600)
    async def send(m): out.append(m)
    await asyncio.wait_for(app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http",
        "method": method, "path": path, "raw_path": path.encode(), "root_path": "",
        "query_string": query.encode(), "client": ("127.0.0.1", 5000), "server": ("127.0.0.1", 43817),
        "headers": [(b"host", b"localhost:43817"), (b"content-type", b"application/json"), *[(k.encode(), v.encode()) for k, v in headers]],
    }, receive, send), 20)
    status = out[0]["status"]
    text = b"".join(m.get("body", b"") for m in out).decode()
    kind = dict(out[0]["headers"]).get(b"content-type", b"").decode()
    return [method, target, status, kind, "" if status == 422 else text]

async def all():
    r = [[settings.port, settings.stream_cache_max_mb, str(settings.cookies_file.name)]]
    for a in ASKED: r.append(await ask(*a))
    return r
ASKED = json.loads(sys.argv[1])
print(json.dumps(asyncio.run(all())))
"""
_ASKED = [
    ["GET", "/health"], ["HEAD", "/health"], ["POST", "/health"], ["GET", "/nothing"],
    ["GET", "/health", None, [["origin", "http://evil.example"]]],
    ["GET", "/play/cache"], ["PUT", "/play/cache?max_mb=512"], ["PUT", "/play/cache?max_mb=x"],
    ["PUT", "/play/cache"], ["GET", "/play/bad"], ["GET", "/play/aaaaaaaaaaa/why"],
    ["POST", "/play/bad/prefetch"], ["GET", "/search"], ["GET", "/search?q=a&limit=99"],
    ["GET", "/suggest?q="], ["GET", "/radio/bad?limit=3"], ["GET", "/radio/bad?limit=0"],
    ["POST", "/translate", {"lines": [], "to": "es"}], ["POST", "/translate", {"lines": "a"}],
    ["POST", "/translate", {"lines": ["a"], "to": "nope"}], ["POST", "/translate", {}],
    ["POST", "/pair", {"code": "000000"}], ["POST", "/pair", {"code": 5}],
    ["GET", "/pair/check"], ["GET", "/pair/devices"],
    ["PATCH", "/pair/devices/none", {"name": "x"}], ["DELETE", "/pair/devices/none"],
    ["POST", "/library/sync", {"since": 0}], ["POST", "/library/sync", {"since": "0"}],
    ["POST", "/library/sync", {"songs": {}}], ["GET", "/library/audio/none"],
    ["PUT", "/now", {}], ["GET", "/now"], ["POST", "/loudness", {"ids": []}],
    ["POST", "/download", {"url": "https://example.com"}], ["POST", "/download", {"url": None}],
    ["GET", "/progress/none"], ["GET", "/stream/none"], ["DELETE", "/download/none"],
    ["GET", "/remote/devices"], ["GET", "/remote/orders?wait=0"], ["GET", "/now/none?wait=0"],
]


def answers(lite: bool) -> list:
    path = [str(REPO / "phone" / "lite")] if lite else []
    run = subprocess.run(
        [sys.executable, "-c", _ASK, json.dumps(_ASKED)],
        cwd=REPO, capture_output=True, text=True, timeout=120,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([*path, str(REPO)])},
    )
    if run.returncode:
        raise AssertionError(run.stderr[-2000:])
    return json.loads(run.stdout.splitlines()[-1])


class PhoneLite(unittest.TestCase):
    def test_answers_as_the_real_ones(self):
        real, lite = answers(False), answers(True)
        self.assertEqual(len(real), len(_ASKED) + 1)
        for a, b in zip(real, lite, strict=True):
            with self.subTest(a[:2]):
                self.assertEqual(b, a)


if __name__ == "__main__":
    unittest.main()
