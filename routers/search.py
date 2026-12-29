# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Search: YouTube Music results, suggestions as you type, and square
album covers."""

import asyncio
import logging
import re

from fastapi import APIRouter, HTTPException, Query

from artwork import square_artwork_url, square_from_details
from suggestions import fetch_suggestions
from ytm_client import ytm as _ytm

logger = logging.getLogger(__name__)
router = APIRouter()


def _best_thumb(thumbnails: list) -> str:
    if not thumbnails:
        return ""
    best = max(thumbnails, key=lambda t: t.get("width") or 0)
    return best.get("url", "")


def _search_item(r: dict, default_author: str = "") -> dict:
    artists = r.get("artists") or []
    return {
        "youtube_id": r["videoId"],
        "title": r.get("title") or "",
        "author": artists[0]["name"] if artists else default_author,
        "duration": int(r.get("duration_seconds") or 0),
        "thumbnail_url": _best_thumb(r.get("thumbnails") or []),
        "view_count": None,
    }


def _playable(results: list[dict]) -> list[dict]:
    return [
        r for r in results
        if r.get("resultType") in ("song", "video") and r.get("videoId")
    ]


@router.get("/search")
async def search_youtube(
    q: str,
    limit: int = Query(default=10, ge=1, le=25),
) -> list[dict]:
    """Songs and videos in YouTube Music's own order (an anime opening is
    often only a video), topped up from the songs and videos searches."""
    mixed, songs, videos = await asyncio.gather(
        asyncio.to_thread(_ytm.search, q),
        asyncio.to_thread(_ytm.search, q, filter="songs", limit=limit),
        asyncio.to_thread(_ytm.search, q, filter="videos", limit=limit),
    )
    songs, videos = _playable(songs), _playable(videos)
    extra = [r for pair in zip(songs, videos) for r in pair]
    extra += songs[len(videos):] + videos[len(songs):]
    # The unfiltered search often lacks the duration or the artist; the
    # filtered ones have both, so the same video is taken from there.
    complete = {r["videoId"]: r for r in extra}
    # Under an artist top result, its songs come without the artist's name.
    top = next((r for r in mixed if r.get("category") == "Top result"), {})
    top_artist = ""
    if top.get("resultType") == "artist":
        top_artist = top.get("artist") or ((top.get("artists") or [{}])[0].get("name") or "")

    out: list[dict] = []
    seen: set[str] = set()
    for r in _playable(mixed) + extra:
        if r["videoId"] in seen:
            continue
        seen.add(r["videoId"])
        out.append(_search_item(complete.get(r["videoId"], r), top_artist))
        if len(out) == limit:
            break
    return out


@router.get("/suggest")
async def suggest(q: str = Query(min_length=1, max_length=200)) -> list[str]:
    """YouTube Music search suggestions for a partial query (as you type).
    Empty list on failure: suggestions are a nicety, never an error."""

    def _do() -> list[str]:
        try:
            return [s for s in _ytm.get_search_suggestions(q) if isinstance(s, str)]
        except Exception as exc:
            logger.warning("Suggestions failed for %r: %s", q, exc)
            return []

    return await asyncio.to_thread(_do)


@router.get("/suggestions")
async def suggestions(q: str = Query(min_length=1, max_length=200)) -> dict:
    """As /suggest, plus the songs YouTube Music shows next to the texts
    (same request): {"texts": [...], "songs": [{youtube_id, title, author,
    thumbnail_url, plays}]}. Empty lists on failure."""

    def _do() -> dict:
        try:
            return fetch_suggestions(_ytm, q)
        except Exception as exc:
            logger.warning("Suggestions failed for %r: %s", q, exc)
            return {"texts": [], "songs": []}

    return await asyncio.to_thread(_do)


@router.get("/artwork/{video_id}")
async def artwork(video_id: str) -> dict:
    """Square album cover for an audio track, or null for music videos.
    Lets clients repair artwork of songs downloaded before this existed."""
    url = await asyncio.to_thread(square_artwork_url, _ytm, video_id)
    return {"youtube_id": video_id, "thumbnail_url": url}


_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def song_item(details: dict) -> dict | None:
    """A search result for one video from its videoDetails (a pasted link),
    or None if it can't be played. A song gets its square cover; a video
    its largest thumbnail."""
    video_id = details.get("videoId")
    if not video_id or details.get("isLiveContent"):
        return None
    author = (details.get("author") or "").removesuffix(" - Topic")
    thumbs = (details.get("thumbnail") or {}).get("thumbnails") or []
    return {
        "youtube_id": video_id,
        "title": details.get("title") or "",
        "author": author,
        "duration": int(details.get("lengthSeconds") or 0),
        "thumbnail_url": square_from_details(details) or _best_thumb(thumbs),
        "view_count": None,
    }


@router.get("/song/{video_id}")
async def song(video_id: str) -> dict:
    """One video as a search result (a pasted link): its title, author,
    length and cover. 404 if YouTube doesn't have it, or it can't play."""
    if not _VIDEO_ID.match(video_id):
        raise HTTPException(400, "Not a video id")
    try:
        info = await asyncio.to_thread(_ytm.get_song, video_id)
    except Exception as exc:
        logger.warning("Song lookup failed for %s: %s", video_id, exc)
        raise HTTPException(502, "YouTube didn't answer") from exc
    status = (info.get("playabilityStatus") or {}).get("status")
    item = song_item(info.get("videoDetails") or {}) if status == "OK" else None
    if item is None:
        raise HTTPException(404, "Not available")
    return item
