# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""YouTube Music search suggestions: the text completions plus the songs
YouTube Music shows next to them.

ytmusicapi's get_search_suggestions only reads the first section of the
response (the texts); the second one holds songs, artists and albums. Both
come from the same request, so the songs cost nothing extra.
"""

from ytmusicapi import YTMusic


def _runs(column: dict) -> list[str]:
    return [
        r.get("text", "")
        for r in column.get("musicResponsiveListItemFlexColumnRenderer", {})
        .get("text", {})
        .get("runs", [])
    ]


def parse_song(item: dict) -> dict | None:
    """A song from a suggestions item, or None for anything else (artists,
    albums, videos)."""
    renderer = item.get("musicResponsiveListItemRenderer")
    if not renderer:
        return None
    video_id = (renderer.get("playlistItemData") or {}).get("videoId") or (
        renderer.get("navigationEndpoint", {}).get("watchEndpoint", {}).get("videoId")
    )
    columns = renderer.get("flexColumns", [])
    if not video_id or len(columns) < 2:
        return None
    title = "".join(_runs(columns[0])).strip()
    # "Song", " • ", artist(s)…, " • ", "1.8B plays"
    details = _runs(columns[1])
    if not title or not details or details[0] != "Song":
        return None
    bullets = [i for i, t in enumerate(details) if t.strip() == "•"]
    if len(bullets) >= 2:
        author = "".join(details[bullets[0] + 1 : bullets[-1]])
        plays = "".join(details[bullets[-1] + 1 :])
    else:
        author = "".join(details[bullets[0] + 1 :]) if bullets else ""
        plays = ""
    thumbs = (
        renderer.get("thumbnail", {})
        .get("musicThumbnailRenderer", {})
        .get("thumbnail", {})
        .get("thumbnails", [])
    )
    return {
        "youtube_id": video_id,
        "title": title,
        "author": author.strip(),
        "thumbnail_url": thumbs[-1]["url"] if thumbs else "",
        "plays": plays.strip(),
    }


def parse_suggestions(response: dict) -> dict:
    """{"texts": [...], "songs": [...]} from a raw
    music/get_search_suggestions response."""
    texts: list[str] = []
    songs: list[dict] = []
    for section in response.get("contents", []):
        for item in section.get("searchSuggestionsSectionRenderer", {}).get(
            "contents", []
        ):
            suggestion = item.get("searchSuggestionRenderer")
            if suggestion:
                text = "".join(
                    r.get("text", "")
                    for r in suggestion.get("suggestion", {}).get("runs", [])
                )
                if text:
                    texts.append(text)
                continue
            song = parse_song(item)
            if song:
                songs.append(song)
    return {"texts": texts, "songs": songs}


def fetch_suggestions(ytm: YTMusic, query: str) -> dict:
    """Texts and songs for [query]. Uses ytmusicapi's request method (not
    public API); if that ever fails, falls back to the public texts-only
    call."""
    try:
        response = ytm._send_request(
            "music/get_search_suggestions", {"input": query}
        )
        return parse_suggestions(response)
    except Exception:
        texts = [s for s in ytm.get_search_suggestions(query) if isinstance(s, str)]
        return {"texts": texts, "songs": []}
