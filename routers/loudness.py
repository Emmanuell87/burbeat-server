# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Each song's loudness, for the app to level the volume (shared/loudness)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from config import settings
from routers.library import _caller
from routers.play import streaming
from shared.loudness import Loudness, measure_file
from streaming import StreamError

router = APIRouter()


async def _fetch_measure(video_id: str) -> dict:
    """Measures a song the PC has no file of: from the stream cache (waiting
    for a fetch under way: the song playing), fetching it in the lowest
    quality if it isn't there."""
    entry = (
        streaming.complete(video_id)
        or await streaming.arriving(video_id)
        or await streaming.open(video_id, "low")
    )
    entry.readers += 1  # kept while measured
    try:
        while not entry.done:
            changed = entry.changed()
            if entry.error is not None:
                raise StreamError(entry.error)
            if not entry.fetching and not entry.done:
                raise StreamError("the fetch stopped")
            await changed.wait()
        return await asyncio.get_running_loop().run_in_executor(
            None, measure_file, entry.path
        )
    finally:
        entry.readers -= 1


loudness = Loudness(settings.data_dir / "loudness.json", fetch_measure=_fetch_measure)
streaming.on_cached = loudness.cached


@router.post("/loudness")
async def loudness_of(request: Request) -> dict:
    """{"ids": [...], "files": {id: path}} → the songs measured and those
    still being measured. Only the PC's own app may name files."""
    caller = _caller(request)
    try:
        body = await request.json()
    except ValueError as e:
        raise HTTPException(400, "Bad request.") from e
    ids = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(ids, list):
        raise HTTPException(400, "Bad request.")
    files: dict[str, Path] = {}
    raw = body.get("files")
    if caller == "pc" and isinstance(raw, dict):
        files = {
            k: Path(v)
            for k, v in raw.items()
            if isinstance(k, str) and isinstance(v, str) and v
        }
    return await loudness.want([i for i in ids if isinstance(i, str)], files)
