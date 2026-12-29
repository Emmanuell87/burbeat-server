# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""``/play``: a song's audio for the player, while it arrives from YouTube.

The player opens ``/play/{video_id}?quality=high|low`` like any audio file:
``Range`` requests (seeking) get 206, ``HEAD`` gives the size and type.
``/play/{video_id}/prefetch`` gets a song ready ahead (the next in the
queue), so it starts without waiting for YouTube.
"""

import json
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from config import settings
from streaming import QUALITIES, VIDEO_ID, StreamError, Streaming, parse_range

logger = logging.getLogger(__name__)
router = APIRouter()

# The limit chosen in Settings, kept beside the cache (not inside: every
# file there is a song or its sidecar).
_LIMIT_FILE = settings.stream_cache_dir.with_name(
    settings.stream_cache_dir.name + "_limit.json"
)


def _saved_limit(path: Path, default: int) -> int:
    try:
        return int(json.loads(path.read_text())["max"])
    except (OSError, ValueError, KeyError, TypeError):
        return default


streaming = Streaming(
    settings.stream_cache_dir,
    _saved_limit(_LIMIT_FILE, settings.stream_cache_max_mb << 20),
    cookies=settings.cookies_file,
)


def _check(video_id: str, quality: str) -> None:
    if not VIDEO_ID.match(video_id):
        raise HTTPException(status_code=400, detail="Not a YouTube video id")
    if quality not in QUALITIES:
        raise HTTPException(
            status_code=400, detail=f"Quality is one of: {', '.join(QUALITIES)}"
        )


async def _open(video_id: str, quality: str):
    _check(video_id, quality)
    try:
        return await streaming.open(video_id, quality)
    except StreamError as exc:
        logger.error("Can't stream %s: %s", video_id, exc)
        raise HTTPException(status_code=502, detail="YouTube didn't give the song")


@router.get("/play/cache")
async def cache() -> dict:
    """(Declared before /play/{video_id}, which would take "cache".)
    How much the songs kept for streaming take, and the most they may."""
    return {
        "used": streaming.used_bytes(),
        "max": streaming.max_bytes,
        "min": Streaming.MIN_LIMIT,
        "top": Streaming.MAX_LIMIT,
    }


@router.delete("/play/cache")
async def clear_cache() -> dict:
    """Empties the songs kept for streaming (not those playing)."""
    streaming.clear()
    return {"used": streaming.used_bytes(), "max": streaming.max_bytes}


@router.put("/play/cache")
async def set_cache_limit(max_mb: int) -> dict:
    """Sets the most the songs kept for streaming may take (Settings), and
    keeps it for the next start."""
    streaming.set_limit(max_mb << 20)
    try:
        _LIMIT_FILE.write_text(json.dumps({"max": streaming.max_bytes}))
    except OSError as exc:
        logger.warning("Can't keep the cache limit: %s", exc)
    return {
        "used": streaming.used_bytes(),
        "max": streaming.max_bytes,
        "min": Streaming.MIN_LIMIT,
        "top": Streaming.MAX_LIMIT,
    }


@router.api_route("/play/{video_id}", methods=["GET", "HEAD"])
async def play(video_id: str, request: Request, quality: str = "high") -> Response:
    entry = await _open(video_id, quality)
    try:
        wanted = parse_range(request.headers.get("range"), entry.size)
    except ValueError:
        return Response(
            status_code=416, headers={"Content-Range": f"bytes */{entry.size}"}
        )
    start, end = wanted or (0, entry.size - 1)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Content-Type": entry.mime,
    }
    status = 200
    if wanted is not None:
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{entry.size}"
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers)
    return StreamingResponse(
        streaming.read(entry, start, end),
        status_code=status,
        headers=headers,
        media_type=entry.mime,
    )


@router.get("/play/{video_id}/why")
async def why(video_id: str) -> dict:
    """Why the song didn't play (the player only knows that it didn't):
    "blocked", "age", "unavailable", "offline" or "other"; null if it's fine."""
    return {"why": streaming.why(video_id)}


@router.post("/play/{video_id}/prefetch", status_code=202)
async def prefetch(video_id: str, quality: str = "high") -> dict:
    await _open(video_id, quality)
    return {"queued": True}
