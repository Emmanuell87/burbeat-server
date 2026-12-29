# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""A song's lyrics as YouTube Music has them (from LyricFind, Musixmatch...):
the app's second source, after LRCLIB."""

import asyncio
import logging
import re
from collections import OrderedDict

from fastapi import APIRouter, HTTPException

from ytm_client import timed_lyrics
from ytm_client import ytm as _ytm

logger = logging.getLogger(__name__)
router = APIRouter()

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

# Answers kept (none included): a song is asked again each time it plays.
_KEEP = 500
_answers: "OrderedDict[str, dict | None]" = OrderedDict()


def _stamp(ms: int) -> str:
    """[mm:ss.xx], as LRC files write a line's time."""
    ms = max(0, int(ms))
    return f"[{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}]"


def lyrics_answer(found: dict | None) -> dict | None:
    """ytmusicapi get_lyrics(timestamps=True) as the app takes it: timed lines
    as LRC text, and the plain text; None if there's no text."""
    if not found:
        return None
    lyrics = found.get("lyrics")
    synced = None
    if found.get("hasTimestamps") and isinstance(lyrics, list):
        lines = [(getattr(l, "start_time", 0), getattr(l, "text", "")) for l in lyrics]
        synced = "\n".join(f"{_stamp(t)}{text}" for t, text in lines) or None
        plain = "\n".join(text for _, text in lines)
    else:
        plain = lyrics if isinstance(lyrics, str) else ""
    plain = plain.strip() or None
    if not synced and not plain:
        return None
    source = (found.get("source") or "").removeprefix("Source:").strip()
    return {"synced": synced, "plain": plain, "source": source or None}


def _fetch(video_id: str) -> dict | None:
    browse_id = _ytm.get_watch_playlist(videoId=video_id, limit=1).get("lyrics")
    if not browse_id:
        return None
    return lyrics_answer(timed_lyrics(browse_id))


@router.get("/lyrics/{video_id}")
async def lyrics(video_id: str) -> dict:
    """The lyrics of a song: {synced (LRC) or null, plain or null, source}.
    404 if YouTube Music has none."""
    if not _VIDEO_ID.match(video_id):
        raise HTTPException(400, "Not a video id")
    if video_id in _answers:
        answer = _answers[video_id]
        _answers.move_to_end(video_id)
    else:
        try:
            answer = await asyncio.to_thread(_fetch, video_id)
        except Exception as exc:  # YouTube didn't answer: ask again next time
            logger.warning("Lyrics lookup failed for %s: %s", video_id, exc)
            raise HTTPException(502, "YouTube Music didn't answer") from exc
        _answers[video_id] = answer
        while len(_answers) > _KEEP:
            _answers.popitem(last=False)
    if answer is None:
        raise HTTPException(404, "No lyrics")
    return answer
