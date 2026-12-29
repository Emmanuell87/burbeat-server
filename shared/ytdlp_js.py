# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Gives yt-dlp the QuickJS that stays open (see js_solver)."""

from __future__ import annotations

import logging
import re
import shutil
import threading
import time
import urllib.request
from pathlib import Path

from shared.js_solver import Solver

logger = logging.getLogger(__name__)

CHECK_EVERY = 6 * 60 * 60
_YOUTUBE = "https://www.youtube.com"
_ID = re.compile(r"(/s/player/)([0-9a-f]{8})(/)")


def js_runtimes() -> dict[str, dict]:
    """For yt-dlp's options: the JavaScript runtimes it may use. Only Deno is
    on by default; the server that goes in the app brings QuickJS (2 MB, not
    97)."""
    return {"deno": {}, "quickjs": {}}


def install(folder: Path, program: str | None = None) -> Solver | None:
    """From now on yt-dlp uses it, if QuickJS is here. If this yt-dlp can't
    take it, it goes on with what it has: slower, but it works."""
    program = program or shutil.which("qjs")
    if program is None:
        return None
    solver = Solver([program, "--std", "--script"], folder)
    try:
        _register(solver)
    except Exception as exc:
        logger.warning("yt-dlp doesn't take the QuickJS that stays open: %r", exc)
        return None
    return solver


def _register(solver: Solver) -> None:
    from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
    from yt_dlp.extractor.youtube.jsc.provider import (
        JsChallengeProviderError,
        JsChallengeProviderResponse,
        JsChallengeResponse,
        JsChallengeType,
        NChallengeOutput,
        SigChallengeOutput,
        register_preference,
        register_provider,
    )

    @register_provider
    class BurbeatJCP(EJSBaseJCP):
        PROVIDER_NAME = "burbeat"
        PROVIDER_VERSION = "1"
        JS_RUNTIME_NAME = "quickjs"
        BUG_REPORT_LOCATION = "this app"

        def _real_bulk_solve(self, requests):
            by_player: dict[str, list] = {}
            for request in requests:
                by_player.setdefault(request.input.player_url, []).append(request)
            for url, asked in by_player.items():
                try:
                    answers = solver.solve(
                        (self._lib_script.code, self._core_script.code),
                        url,
                        [
                            {"type": r.type.value, "challenges": r.input.challenges}
                            for r in asked
                        ],
                        lambda: self._get_player(asked[0].video_id, url),
                    )
                except JsChallengeProviderError:
                    raise
                except Exception as exc:
                    raise JsChallengeProviderError(f"QuickJS: {exc}") from exc
                for request, answer in zip(asked, answers, strict=True):
                    if answer["type"] == "error":
                        yield JsChallengeProviderResponse(request, None, answer["error"])
                        continue
                    n = request.type is JsChallengeType.N
                    output = (NChallengeOutput if n else SigChallengeOutput)(answer["data"])
                    yield JsChallengeProviderResponse(
                        request, JsChallengeResponse(request.type, output)
                    )

    @register_preference(BurbeatJCP)
    def first(provider, requests) -> int:
        return 5000


def _get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def _usual_player() -> str:
    """The kind of player yt-dlp asks for, before any was used here."""
    from yt_dlp.extractor.youtube import YoutubeIE

    kind = YoutubeIE._DEFAULT_PLAYER_JS_VARIANT_BY_STS_SUFFIX["001"]
    return f"{_YOUTUBE}/s/player/00000000/{YoutubeIE._PLAYER_JS_VARIANT_MAP[kind]}"


def get_ready(solver: Solver, get=_get) -> None:
    """Reads today's script before any song needs it: a new one (every few
    days) takes several seconds."""
    from yt_dlp_ejs.yt import solver as scripts

    code = (scripts.lib(), scripts.core())
    last = solver.last()
    t = time.monotonic()
    if last:
        solver.solve(code, last, [], lambda: get(last))
    found = re.search(r"player\\?/([0-9a-f]{8})\\?/", get(f"{_YOUTUBE}/iframe_api"))
    if found is None:
        return
    today = _ID.sub(rf"\g<1>{found[1]}\g<3>", last or _usual_player())
    if today != last:
        solver.solve(code, today, [], lambda: get(today))
    logger.info("YouTube's player is ready in %.1f s", time.monotonic() - t)


def keep_ready(solver: Solver) -> None:
    """[get_ready], now and every few hours, in the background."""

    def watch() -> None:
        while True:
            try:
                get_ready(solver)
            except Exception as exc:  # no internet…: the first song does it
                logger.info("YouTube's player isn't ready: %s", exc)
            time.sleep(CHECK_EVERY)

    threading.Thread(target=watch, daemon=True).start()
