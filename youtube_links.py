# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Which links the API downloads: a single YouTube / YouTube Music video.

Anything else (playlists, albums, channels, other sites) is rejected before
yt-dlp sees it: yt-dlp would happily download every entry of a playlist or a
whole channel, while a download job only ever returns one song.
"""

import re
from urllib.parse import parse_qs, urlparse

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_ID_PATH_PREFIXES = {"shorts", "live", "embed"}


def youtube_video_id(url: str) -> str | None:
    """Video ID of a link to a single video, or None for anything else.

    Accepted: ``…youtube.com/watch?v=ID`` (any subdomain, so also
    music.youtube.com; extra params like ``&list=`` are ignored),
    ``youtu.be/ID`` and ``youtube.com/shorts|live|embed/ID``. The scheme is
    optional.
    """
    text = url.strip()
    if "://" not in text:
        text = "https://" + text
    try:
        parsed = urlparse(text)
    except ValueError:
        return None

    host = (parsed.hostname or "").lower()
    segments = [s for s in parsed.path.split("/") if s]
    video_id: str | None = None
    if host == "youtu.be":
        video_id = segments[0] if segments else None
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if parsed.path == "/watch":
            video_id = (parse_qs(parsed.query).get("v") or [None])[0]
        elif len(segments) >= 2 and segments[0] in _ID_PATH_PREFIXES:
            video_id = segments[1]

    if video_id and _VIDEO_ID.match(video_id):
        return video_id
    return None


def canonical_watch_url(url: str) -> str | None:
    """``https://www.youtube.com/watch?v=ID`` for a single-video link."""
    video_id = youtube_video_id(url)
    return f"https://www.youtube.com/watch?v={video_id}" if video_id else None


_LIST_ID = re.compile(r"^[A-Za-z0-9_-]{10,80}$")


def youtube_list_id(url: str) -> str | None:
    """The playlist or album a link points to, or None: ``…/playlist?list=ID``
    (YouTube or YouTube Music; albums are ``OLAK5uy_…`` lists) or a YouTube
    Music album page ``music.youtube.com/browse/MPREb_…``.

    A ``watch`` link stays a song even with ``&list=`` (it was a song shared
    from a list). Mixes (``RD…``) aren't lists that can be kept.
    """
    text = url.strip()
    if "://" not in text:
        text = "https://" + text
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if not (host == "youtube.com" or host.endswith(".youtube.com")):
        return None
    segments = [s for s in parsed.path.split("/") if s]
    list_id = None
    if parsed.path == "/playlist":
        list_id = (parse_qs(parsed.query).get("list") or [None])[0]
    elif len(segments) == 2 and segments[0] == "browse" and segments[1].startswith("MPREb_"):
        list_id = segments[1]
    if not list_id or not _LIST_ID.match(list_id) or list_id.startswith("RD"):
        return None
    return list_id
