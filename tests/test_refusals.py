# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The sentences are yt-dlp's, as it gives them today."""

import unittest

from shared.refusals import AGE, BLOCKED, OFFLINE, OTHER, UNAVAILABLE, reason_of


class RefusalsTest(unittest.TestCase):
    def test_blocked(self):
        for said in (
            "ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot. Use "
            "--cookies-from-browser or --cookies for the authentication.",
            "ERROR: [youtube] x: Sign in to confirm you're not a bot.",
            "ERROR: [youtube] x: This content isn't available, try again later. "
            "The current session has been rate-limited by YouTube for up to an hour.",
            "ERROR: [youtube] x: Hm. YouTube is requiring a captcha challenge "
            "before playback",
            "ERROR: unable to download video data: HTTP Error 429: Too Many Requests",
        ):
            self.assertEqual(reason_of(said), BLOCKED, said)

    def test_only_this_song(self):
        for said in (
            "ERROR: [youtube] x: Video unavailable",
            "ERROR: [youtube] x: Private video. Sign in if you've been granted "
            "access to this video.",
            "ERROR: [youtube] x: The uploader has not made this video available "
            "in your country",
            "ERROR: [youtube] x: This video has been removed by the uploader",
        ):
            self.assertEqual(reason_of(said), UNAVAILABLE, said)
        self.assertEqual(
            reason_of("Sign in to confirm your age. This video may be "
                      "inappropriate for some users."),
            AGE,
        )

    def test_the_network(self):
        for said in (
            "Unable to download API page: [Errno 11001] getaddrinfo failed",
            "Unable to download API page: The read operation timed out",
        ):
            self.assertEqual(reason_of(said), OFFLINE, said)

    def test_the_rest(self):
        self.assertEqual(reason_of("Requested format is not there"), OTHER)
        self.assertEqual(reason_of(""), OTHER)


if __name__ == "__main__":
    unittest.main()
