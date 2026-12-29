# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""``/radio/{video_id}``: songs like the one given, to play after it.

What YouTube Music lines up after a song (its "Up next" list): the same
request ytmusicapi's ``get_watch_playlist`` makes.
"""

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Query

from routers.search import _best_thumb
from streaming import VIDEO_ID
from ytm_client import ytm as _ytm

logger = logging.getLogger(__name__)
router = APIRouter()


def _seconds(length: str | None) -> int:
    """"3:04" or "1:02:03" in seconds; 0 if it isn't one."""
    try:
        total = 0
        for part in (length or "").split(":"):
            total = total * 60 + int(part)
        return total
    except ValueError:
        return 0


def radio_items(video_id: str, tracks: list[dict], limit: int) -> list[dict]:
    """The watch list's tracks as search results (the same fields), without
    the song itself, repeats or tracks that can't play."""
    out: list[dict] = []
    seen = {video_id}
    for t in tracks:
        vid = t.get("videoId")
        if not vid or vid in seen:
            continue
        seen.add(vid)
        artists = t.get("artists") or []
        out.append({
            "youtube_id": vid,
            "title": t.get("title") or "",
            "author": artists[0].get("name") or "" if artists else "",
            "duration": _seconds(t.get("length")),
            "thumbnail_url": _best_thumb(t.get("thumbnail") or []),
            "view_count": None,
        })
        if len(out) == limit:
            break
    return out


@router.get("/radio/{video_id}")
async def radio(
    video_id: str,
    limit: int = Query(default=25, ge=1, le=50),
) -> list[dict]:
    """Up to [limit] songs like [video_id], in YouTube Music's order."""
    if not VIDEO_ID.match(video_id):
        raise HTTPException(status_code=400, detail="Not a YouTube video id")

    def _do() -> list[dict]:
        watch = _ytm.get_watch_playlist(videoId=video_id, limit=limit + 1)
        return radio_items(video_id, watch.get("tracks") or [], limit)

    try:
        return await asyncio.to_thread(_do)
    except Exception as exc:
        logger.error("No radio for %s: %s", video_id, exc)
        raise HTTPException(status_code=502, detail="YouTube Music gave no radio")
