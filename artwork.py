# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Album artwork lookup.

yt-dlp's `thumbnail` is the video thumbnail (16:9). For YouTube Music audio
tracks ("ATV" videos: a still album cover) that thumbnail is the square cover
pillarboxed with bars, which looks wrong and skews colors extracted from it.
YouTube Music exposes the real square cover for those tracks; music videos
("OMV") keep their video thumbnail, which fills the frame.
"""

import logging
import re

from ytmusicapi import YTMusic

logger = logging.getLogger(__name__)

_ATV = "MUSIC_VIDEO_TYPE_ATV"
# googleusercontent size suffix, e.g. "=w544-h544-l90-rj".
_SIZE = re.compile(r"=w\d+-h\d+")

ARTWORK_SIZE = 1200


def square_artwork_url(ytm: YTMusic, video_id: str, size: int = ARTWORK_SIZE) -> str | None:
    """Square cover URL for an audio track, or None (music video, unknown,
    or lookup failure — callers fall back to the video thumbnail)."""
    try:
        details = ytm.get_song(video_id).get("videoDetails") or {}
    except Exception as exc:  # network / parsing: never break a download
        logger.warning("Artwork lookup failed for %s: %s", video_id, exc)
        return None
    return square_from_details(details, size)


def square_from_details(details: dict, size: int = ARTWORK_SIZE) -> str | None:
    """The square cover in a song's videoDetails (see square_artwork_url),
    or None."""
    if details.get("musicVideoType") != _ATV:
        return None

    thumbs = (details.get("thumbnail") or {}).get("thumbnails") or []
    square = [t for t in thumbs if t.get("width") and t.get("width") == t.get("height")]
    if not square:
        return None

    url = max(square, key=lambda t: t["width"])["url"]
    # Ask for a larger render of the same image when the URL supports it.
    return _SIZE.sub(f"=w{size}-h{size}", url, count=1)
