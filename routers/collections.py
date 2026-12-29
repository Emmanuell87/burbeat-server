# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""A pasted link to a whole album or playlist: its name and its songs."""

import asyncio
import logging
import re

from fastapi import APIRouter, HTTPException

from artwork import ARTWORK_SIZE
from ytm_client import ytm as _ytm

logger = logging.getLogger(__name__)
router = APIRouter()

_LIST_ID = re.compile(r"^[A-Za-z0-9_-]{10,80}$")
_SIZE = re.compile(r"=w\d+-h\d+")

# The most songs a list brings (a huge playlist would download for hours).
MAX_SONGS = 300


def _largest(thumbnails: list | None) -> str:
    thumbs = [t for t in thumbnails or [] if t.get("url")]
    if not thumbs:
        return ""
    return max(thumbs, key=lambda t: t.get("width") or 0)["url"]


def _cover(thumbnails: list | None) -> str:
    """The largest cover, asked for at the size downloads keep."""
    url = _largest(thumbnails)
    return _SIZE.sub(f"=w{ARTWORK_SIZE}-h{ARTWORK_SIZE}", url, count=1)


def _artists(item: dict) -> str:
    names = [a.get("name") for a in item.get("artists") or [] if a.get("name")]
    return ", ".join(names)


def _song(track: dict, cover: str, author: str) -> dict | None:
    """A track as a search result; None if it can't play."""
    video_id = track.get("videoId")
    if not video_id or track.get("isAvailable") is False:
        return None
    return {
        "youtube_id": video_id,
        "title": track.get("title") or "",
        "author": _artists(track) or author,
        "duration": int(track.get("duration_seconds") or 0),
        # An album's tracks share its cover; a playlist's have their own.
        "thumbnail_url": _largest(track.get("thumbnails")) or cover,
        "view_count": None,
    }


def _key(title: str | None) -> str:
    return (title or "").casefold().strip()


def album_answer(album: dict, audio: list[dict] | None = None) -> dict:
    """An album (ytmusicapi get_album) as the app shows it.

    A track with an official video comes as that video (``OMV``): longer
    intros, skits, its own mix. [audio] is the album's audio list
    (``audioPlaylistId``), the songs as released (``ATV``); a track found
    there by title (or, with the same count, by place) plays that one
    instead.
    """
    author = _artists(album)
    cover = _cover(album.get("thumbnails"))
    released = {}
    for t in audio or []:
        if t.get("videoId") and t.get("isAvailable") is not False:
            released.setdefault(_key(t.get("title")), t)
    tracks = album.get("tracks") or []
    # Same count: a title spelled differently still finds its song by place.
    by_place = audio if audio and len(audio) == len(tracks) else None
    songs = []
    for i, t in enumerate(tracks):
        same = released.get(_key(t.get("title")))
        if same is None and by_place is not None:
            candidate = by_place[i]
            if candidate.get("videoId") and candidate.get("isAvailable") is not False:
                same = candidate
        if same is not None and t.get("videoType") != "MUSIC_VIDEO_TYPE_ATV":
            t = {
                **t,
                "videoId": same["videoId"],
                "duration_seconds": same.get("duration_seconds")
                or t.get("duration_seconds"),
            }
        if s := _song(t, cover, author):
            songs.append(s)
    return {
        "kind": "album",
        "title": album.get("title") or "Album",
        "author": author,
        "thumbnail_url": cover,
        "year": album.get("year"),
        "songs": songs[:MAX_SONGS],
    }


def playlist_answer(playlist: dict) -> dict:
    """A playlist (ytmusicapi get_playlist) as the app shows it."""
    owner = playlist.get("author")
    author = owner.get("name") if isinstance(owner, dict) else (owner or "")
    cover = _cover(playlist.get("thumbnails"))
    songs = [s for t in playlist.get("tracks") or [] if (s := _song(t, "", ""))]
    return {
        "kind": "playlist",
        "title": playlist.get("title") or "Playlist",
        "author": author or "",
        "thumbnail_url": cover,
        "year": None,
        "songs": songs[:MAX_SONGS],
    }


def _fetch(list_id: str) -> dict:
    # An album's own page, or an album's list: its tracks are the album's
    # songs (square covers), not the videos a plain playlist would give.
    browse_id = list_id if list_id.startswith("MPREb_") else None
    if browse_id is None and list_id.startswith("OLAK5uy_"):
        browse_id = _ytm.get_album_browse_id(list_id)
    if browse_id:
        album = _ytm.get_album(browse_id)
        audio = None
        if audio_id := album.get("audioPlaylistId"):
            # No fallback to the videos: if it fails, the album fails (try
            # again later) rather than coming as its music videos.
            audio = _ytm.get_playlist(audio_id, limit=MAX_SONGS)["tracks"]
        return album_answer(album, audio)
    return playlist_answer(_ytm.get_playlist(list_id, limit=MAX_SONGS))


@router.get("/collection/{list_id}")
async def collection(list_id: str) -> dict:
    """The album or playlist a pasted link points to (see
    youtube_links.youtube_list_id): its name, author, cover and songs.
    404 if YouTube doesn't have it (or it's private)."""
    if not _LIST_ID.match(list_id) or list_id.startswith("RD"):
        raise HTTPException(400, "Not a playlist or album")
    try:
        answer = await asyncio.to_thread(_fetch, list_id)
    except Exception as exc:
        logger.warning("Collection lookup failed for %s: %s", list_id, exc)
        raise HTTPException(404, "Not available") from exc
    if not answer["songs"]:
        raise HTTPException(404, "No songs to play")
    return answer
