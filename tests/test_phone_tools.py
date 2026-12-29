# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The phone's programs, under the names they're looked for by."""

import tempfile
import unittest
from pathlib import Path

import serve


class PhoneTools(unittest.TestCase):
    def test_links_follow_each_update_of_the_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            links = Path(tmp) / "tools"
            for version in ("one", "two"):
                libs = Path(tmp) / version
                libs.mkdir()
                for name in ("ffmpeg", "qjs"):
                    (libs / f"lib{name}.so").write_text(version)
                try:
                    serve._named_tools(libs, links)
                except OSError as exc:
                    self.skipTest(f"no links here: {exc}")
                self.assertEqual((links / "ffmpeg").read_text(), version)
                self.assertEqual((links / "qjs").read_text(), version)


if __name__ == "__main__":
    unittest.main()
