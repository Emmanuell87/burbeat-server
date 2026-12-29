# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Turns a song's lines into another language.

The engine is [google], the only one for now: its result is literal, as any
automatic one. Another (a model on this PC, say) only has to take the same
lines and answer the same: put it in [ENGINE].
"""

import logging
from collections.abc import Callable

import requests

logger = logging.getLogger(__name__)

# What Google's own page takes at once is about 5000 characters.
_CHUNK = 3000
_URL = "https://translate.googleapis.com/translate_a/single"

# (lines, language to) -> (the same lines translated, language from)
Engine = Callable[[list[str], str], tuple[list[str], str | None]]


def _ask_google(text: str, to: str) -> tuple[str, str | None]:
    answer = requests.post(
        _URL,
        params={"client": "gtx", "sl": "auto", "tl": to, "dt": "t"},
        data={"q": text},
        timeout=15,
    )
    answer.raise_for_status()
    body = answer.json()
    return "".join(part[0] or "" for part in body[0] or []), body[2]


def _chunks(lines: list[str]) -> list[list[str]]:
    out: list[list[str]] = [[]]
    size = 0
    for line in lines:
        if out[-1] and size + len(line) > _CHUNK:
            out.append([])
            size = 0
        out[-1].append(line)
        size += len(line) + 1
    return out


def _google_lines(lines: list[str], to: str) -> tuple[list[str], str | None]:
    """The lines go together, so each is understood with the ones around it.
    If they don't come back one for one, in halves."""
    text, language = _ask_google("\n".join(lines), to)
    got = [line.strip() for line in text.split("\n")]
    if len(got) == len(lines):
        return got, language
    if len(lines) == 1:
        return [" ".join(got)], language
    half = len(lines) // 2
    first, language = _google_lines(lines[:half], to)
    second, _ = _google_lines(lines[half:], to)
    return first + second, language


def google(lines: list[str], to: str) -> tuple[list[str], str | None]:
    out: list[str] = []
    languages: list[str] = []
    for chunk in _chunks(lines):
        got, language = _google_lines(chunk, to)
        out += got
        if language:
            languages.append(language)
    # The language most of it is in.
    return out, max(languages, key=languages.count) if languages else None


ENGINE: Engine = google


def translate(lines: list[str], to: str, engine: Engine | None = None) -> dict:
    """{"from": language or None, "lines": [...]}: a line for each of
    [lines], empty where there's nothing to add (a pause, or a line that
    reads the same). "lines" is None if they are in [to] already."""
    full = [i for i, line in enumerate(lines) if line.strip()]
    if not full:
        return {"from": None, "lines": None}
    got, language = (engine or ENGINE)([lines[i].strip() for i in full], to)
    if language and language.split("-")[0].lower() == to.split("-")[0].lower():
        return {"from": language, "lines": None}
    out = [""] * len(lines)
    for i, text in zip(full, got, strict=True):
        if text.casefold() != lines[i].strip().casefold():
            out[i] = text
    return {"from": language, "lines": out}
