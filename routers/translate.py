# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""``POST /translate``: a song's lyrics in another language, line by line."""

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import translator
from config import settings

logger = logging.getLogger(__name__)
router = APIRouter()

_LANGUAGE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")

# What was translated already, a file each: every device asks for the same.
_KEPT = settings.data_dir / "translations"


class Lyrics(BaseModel):
    lines: list[str] = Field(min_length=1, max_length=1000)
    to: str = "es"


def _file(lines: list[str], to: str) -> Path:
    text = json.dumps([to, lines], ensure_ascii=False)
    return _KEPT / f"{hashlib.sha256(text.encode()).hexdigest()[:32]}.json"


def _do(lines: list[str], to: str) -> dict:
    file = _file(lines, to)
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass  # not yet, or half written
    answer = translator.translate(lines, to)
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.warning("Translation not kept: %s", exc)
    return answer


@router.post("/translate")
async def translate(lyrics: Lyrics) -> dict:
    """{"from": language, "lines": one for each asked, empty where there's
    nothing to add; null if they're in that language already}."""
    if not _LANGUAGE.match(lyrics.to):
        raise HTTPException(400, "Not a language")
    if sum(map(len, lyrics.lines)) > 30_000:
        raise HTTPException(413, "Too long")
    try:
        return await asyncio.to_thread(_do, lyrics.lines, lyrics.to)
    except Exception as exc:
        logger.warning("No translation: %s", exc)
        raise HTTPException(502, "The translator didn't answer") from exc
