# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Why YouTube didn't give a song, in one word the app can explain.

yt-dlp only gives YouTube's own sentence (in English, with yt-dlp's advice
for its command line after it). The app shows its own words for each reason,
in the user's language.
"""

from __future__ import annotations

# YouTube takes this connection for a robot, or says it asked for too much:
# nothing plays or downloads for a while, whatever the song.
BLOCKED = "blocked"
# Only for signed-in adults.
AGE = "age"
# Private, deleted, or not for this country.
UNAVAILABLE = "unavailable"
# The PC has no internet, or YouTube can't be reached.
OFFLINE = "offline"
OTHER = "other"

# In this order: a block's sentence also says "sign in" and "isn't available".
_SAYS = (
    (BLOCKED, (
        "not a bot",
        "rate-limited",
        "captcha",
        "try again later",
        "http error 429",
        "too many requests",
    )),
    (AGE, ("confirm your age", "age-restricted", "inappropriate for some users")),
    (OFFLINE, (
        "getaddrinfo",
        "failed to resolve",
        "name resolution",
        "timed out",
        "connection refused",
        "connection reset",
        "connection aborted",
        "network is unreachable",
        "unreachable host",
        "unreachable network",
    )),
    (UNAVAILABLE, (
        "unavailable",
        "not available",
        "isn't available",
        "private video",
        "available in your country",
        "has been removed",
        "been terminated",
        "members-only",
        "join this channel",
        "drm protected",
    )),
)


def reason_of(error: object) -> str:
    """One of the reasons above, from what yt-dlp (or the network) said."""
    text = str(error).lower().replace("\u2019", "'")
    for reason, says in _SAYS:
        if any(s in text for s in says):
            return reason
    return OTHER
