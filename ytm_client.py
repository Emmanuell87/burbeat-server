# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The YouTube Music clients the routers share."""

import threading

from ytmusicapi import YTMusic

# Unauthenticated: only public data is needed.
ytm = YTMusic()

# To ask for timed lyrics, ytmusicapi changes the whole client for a moment and
# then puts it back. With [ytm], a search meanwhile would come back empty, and
# two lyrics at once could leave it that way for good. So, a client for this
# alone, one request at a time.
_lyrics_ytm = YTMusic()
_lyrics_turn = threading.Lock()


def timed_lyrics(browse_id: str) -> dict | None:
    """get_lyrics with the lines' times, if it has them."""
    with _lyrics_turn:
        return _lyrics_ytm.get_lyrics(browse_id, timestamps=True)
