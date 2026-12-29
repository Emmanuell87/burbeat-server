# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The QuickJS that stays open, with a stand-in for QuickJS."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from shared import js_solver, ytdlp_js
from shared.js_solver import Solver, SolverError

# Answers as the real one: "die" closes it, "bad" is a kept player that
# doesn't serve.
FAKE = """
import json, sys
players = {}
for line in sys.stdin:
    d = json.loads(line)
    if d["requests"] and d["requests"][0].get("die"):
        break
    if "preprocessed" in d:
        players[d["key"]] = d["preprocessed"]
    known = players.get(d["key"])
    if known == "bad":
        print(json.dumps({"type": "error", "error": "no"}), flush=True)
        continue
    a = {"type": "result", "responses": [[known or "new", r] for r in d["requests"]]}
    if not known:
        if not d.get("player"):
            a = {"type": "unknown"}
        else:
            players[d["key"]] = a["preprocessed_player"] = "pre-" + d["player"]
    print(json.dumps(a), flush=True)
"""
CODE = ("lib", "core")


class _WithFake(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "fake.py").write_text(FAKE)
        self.fetched = []

    def solver(self) -> Solver:
        s = Solver([sys.executable, str(self.root / "fake.py")], self.root / "kept")
        self.addCleanup(s.close)
        return s

    def ask(self, s, key="a", request=None):
        def player():
            self.fetched.append(key)
            return f"player-{key}"

        return s.solve(CODE, key, [request or {"n": 1}], player)


class SolverTest(_WithFake):
    def test_a_player_is_read_once(self):
        s = self.solver()
        self.assertEqual(self.ask(s), [["new", {"n": 1}]])
        first = s._process.pid
        self.assertEqual(self.ask(s), [["pre-player-a", {"n": 1}]])
        self.assertEqual((s._process.pid, self.fetched), (first, ["a"]))

    def test_the_next_start_has_it(self):
        self.ask(self.solver())
        s = self.solver()
        self.assertEqual(s.last(), "a")
        self.assertEqual(self.ask(s), [["pre-player-a", {"n": 1}]])
        self.assertEqual(self.fetched, ["a"])

    def test_one_that_died_is_opened_again(self):
        s = self.solver()
        self.ask(s)
        s._process.kill()
        s._process.wait()
        self.assertEqual(self.ask(s), [["pre-player-a", {"n": 1}]])
        with self.assertRaises(SolverError):
            self.ask(s, request={"die": 1})
        self.assertEqual(self.ask(s), [["pre-player-a", {"n": 1}]])

    def test_a_kept_player_that_doesnt_serve_is_read_again(self):
        s = self.solver()
        s._save("a", "bad")
        self.assertEqual(self.ask(s), [["new", {"n": 1}]])
        self.assertEqual((self.fetched, s._saved("a")), (["a"], "pre-player-a"))

    def test_few_are_kept(self):
        s = self.solver()
        for key in "abcde":
            self.ask(s, key)
        self.assertEqual(len(list(s.folder.glob("*"))), js_solver.KEPT)
        self.assertEqual(s.last(), "e")

    def test_it_closes_when_nobody_uses_it(self):
        with mock.patch.object(js_solver, "IDLE", 0.2):
            s = self.solver()
            self.ask(s)
            process = s._process
            process.wait(5)
        self.assertEqual(self.ask(s), [["pre-player-a", {"n": 1}]])


class ReadyTest(_WithFake):
    def ready(self, s, today: str):
        def get(url):
            if url.endswith("/iframe_api"):
                return rf"x='https:\/\/www.youtube.com\/s\/player\/{today}\/www'"
            self.fetched.append(url)
            return "js"

        ytdlp_js.get_ready(s, get)

    def test_todays_player_is_ready_before_any_song(self):
        s = self.solver()
        self.ready(s, "0000aaaa")
        self.assertRegex(s.last(), r"^https://www\.youtube\.com/s/player/0000aaaa/.+\.js$")
        self.ready(s, "0000aaaa")
        self.assertEqual(len(self.fetched), 1)
        self.ready(s, "0000bbbb")
        self.assertIn("/0000bbbb/", s.last())
        self.assertEqual(len(self.fetched), 2)


class YtdlpTest(unittest.TestCase):
    """This yt-dlp still takes it (what it uses of it is private)."""

    def test_ytdlp_solves_with_it(self):
        from yt_dlp import YoutubeDL
        from yt_dlp.extractor.youtube.jsc import _director, _registry
        from yt_dlp.extractor.youtube.jsc.provider import (
            JsChallengeRequest,
            JsChallengeType,
            NChallengeInput,
        )

        solver = mock.Mock()
        solver.solve.return_value = [{"type": "result", "data": {"abc": "xyz"}}]
        with (
            mock.patch.dict(_registry._jsc_providers.value),
            mock.patch.object(
                _registry._jsc_preferences, "value", set(_registry._jsc_preferences.value)
            ),
        ):
            ytdlp_js._register(solver)
            name = next(k for k in _registry._jsc_providers.value if k == "Burbeat")
            with YoutubeDL({"quiet": True, "js_runtimes": ytdlp_js.js_runtimes()}) as y:
                ie = y.get_info_extractor("Youtube")
                ie.initialize()
                with mock.patch.object(
                    _registry._jsc_providers.value[name], "is_available", lambda _: True
                ):
                    director = _director.initialize_jsc_director(ie)
                    url = "https://www.youtube.com/s/player/0000aaaa/x.js"
                    asked = JsChallengeRequest(
                        JsChallengeType.N, NChallengeInput(url, ["abc"]), "aBcDeFgHiJ2"
                    )
                    ((_, answer),) = director.bulk_solve([asked])
        self.assertEqual(answer.output.results, {"abc": "xyz"})
        (_, key, requests, _), _ = solver.solve.call_args
        self.assertEqual((key, requests), (url, [{"type": "n", "challenges": ["abc"]}]))
