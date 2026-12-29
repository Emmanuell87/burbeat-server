# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Lyrics translated line by line."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

import translator
from routers import translate as route


class TranslateTest(unittest.TestCase):
    def test_a_line_each_and_nothing_for_pauses_or_equal_ones(self):
        asked = []

        def engine(lines, to):
            asked.append((lines, to))
            return ["Hola", "oh, oh", "Adios"], "en"

        got = translator.translate(["Hello", "", " Oh, oh", "Bye"], "es", engine)
        self.assertEqual(asked, [(["Hello", "Oh, oh", "Bye"], "es")])
        self.assertEqual(got, {"from": "en", "lines": ["Hola", "", "", "Adios"]})

    def test_already_in_that_language(self):
        got = translator.translate(["Hola"], "es", lambda l, to: (l, "es"))
        self.assertEqual(got, {"from": "es", "lines": None})

    def test_only_pauses(self):
        got = translator.translate(["", " "], "es", lambda l, to: self.fail())
        self.assertIsNone(got["lines"])


class GoogleTest(unittest.TestCase):
    def test_lines_that_come_back_joined_are_asked_in_halves(self):
        asked = []

        def ask(text, to):
            asked.append(text)
            if text.count("\n") > 1:
                return text.replace("\n", " ", 1).upper(), "en"
            return text.upper(), "en"

        with mock.patch.object(translator, "_ask_google", ask):
            got = translator.google(["a", "b", "c", "d"], "es")
        self.assertEqual(got, (["A", "B", "C", "D"], "en"))
        self.assertEqual(asked, ["a\nb\nc\nd", "a\nb", "c\nd"])

    def test_long_lyrics_go_in_parts(self):
        asked = []

        def ask(text, to):
            asked.append(len(text))
            return text, "en"

        lines = ["x" * 100] * 70
        with mock.patch.object(translator, "_ask_google", ask):
            got, _ = translator.google(lines, "es")
        self.assertEqual(got, lines)
        self.assertGreater(len(asked), 2)
        self.assertLess(max(asked), 3200)


class RouteTest(unittest.TestCase):
    def test_kept_so_its_asked_once(self):
        calls = []

        def fake(lines, to):
            calls.append(to)
            return {"from": "en", "lines": ["Hola"]}

        with (
            tempfile.TemporaryDirectory() as dir,
            mock.patch.object(route, "_KEPT", Path(dir) / "translations"),
            mock.patch.object(translator, "translate", fake),
        ):
            for to in ("es", "es", "fr"):
                got = asyncio.run(route.translate(route.Lyrics(lines=["Hello"], to=to)))
                self.assertEqual(got["lines"], ["Hola"])
        self.assertEqual(calls, ["es", "fr"])

    def test_the_translator_failing_isnt_kept(self):
        def fake(lines, to):
            raise OSError("no network")

        with (
            tempfile.TemporaryDirectory() as dir,
            mock.patch.object(route, "_KEPT", Path(dir)),
            mock.patch.object(translator, "translate", fake),
        ):
            with self.assertRaises(HTTPException) as failed:
                asyncio.run(route.translate(route.Lyrics(lines=["Hello"])))
            self.assertEqual(failed.exception.status_code, 502)
            self.assertEqual(list(Path(dir).iterdir()), [])

    def test_only_languages(self):
        with self.assertRaises(HTTPException):
            asyncio.run(route.translate(route.Lyrics(lines=["a"], to="../x")))


if __name__ == "__main__":
    unittest.main()
