# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Updating yt-dlp in the server that comes with the app."""

import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import engine


def wheel(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


class FakePyPI:
    def __init__(self, version="2099.1.2", ejs="9.9.0", python=">=3.10"):
        self.asked = []
        self.files = {
            "dl": wheel({"yt_dlp/__init__.py": f"v = '{version}'"}),
            "ejs": wheel({"yt_dlp_ejs/__init__.py": ""}),
        }
        self.pages = {
            f"{engine.INDEX}/yt-dlp/json": self._page(
                "dl",
                version,
                requires_python=python,
                requires_dist=["brotli; extra == 'default'", f"yt-dlp-ejs=={ejs}; extra == 'default'"],
            ),
            f"{engine.INDEX}/yt-dlp-ejs/{ejs}/json": self._page("ejs", ejs),
        }

    def _page(self, file, version, **info):
        return {
            "info": {"version": version, **info},
            "urls": [
                {"packagetype": "sdist", "url": "no", "digests": {"sha256": ""}},
                {
                    "packagetype": "bdist_wheel",
                    "url": file,
                    "digests": {"sha256": hashlib.sha256(self.files[file]).hexdigest()},
                },
            ],
        }

    def __call__(self, url):
        self.asked.append(url)
        if url in self.pages:
            return json.dumps(self.pages[url]).encode()
        return self.files[url]


class EngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "engine"
        path = mock.patch.object(sys, "path", list(sys.path))
        path.start()
        self.addCleanup(path.stop)

    def update(self, pypi, works=lambda _: True):
        return engine.update(self.folder, get=pypi, works=works)

    def test_a_newer_one_is_used_from_the_next_start(self):
        bundled = engine.use_newest(self.folder)
        self.assertEqual(self.update(FakePyPI()), "2099.1.2")
        self.assertNotEqual(bundled, "2099.1.2")
        self.assertEqual(engine.use_newest(self.folder), "2099.1.2")
        self.assertEqual(sys.path[0], str(self.folder / "2099.1.2"))
        self.assertTrue((self.folder / "2099.1.2" / "yt_dlp_ejs").is_dir())

    def test_the_same_or_an_older_one_isnt_downloaded(self):
        self.update(FakePyPI())
        for version in ("2099.1.2", "2001.1.1"):
            pypi = FakePyPI(version)
            self.assertIsNone(self.update(pypi))
            self.assertEqual(pypi.asked, [f"{engine.INDEX}/yt-dlp/json"])

    def test_versions_go_by_number_not_by_letter(self):
        self.update(FakePyPI("2099.9.30"))
        self.assertEqual(self.update(FakePyPI("2099.10.1")), "2099.10.1")

    def test_a_changed_download_is_refused(self):
        self.update(FakePyPI())
        pypi = FakePyPI("2099.2.2")
        pypi.files["dl"] += b"x"
        with self.assertRaises(ValueError):
            self.update(pypi)
        self.assertEqual(engine.use_newest(self.folder), "2099.1.2")
        self.assertEqual({p.name for p in self.folder.iterdir()}, {"2099.1.2", "current.json"})

    def test_files_outside_its_folder_are_refused(self):
        bad = wheel({"../../out.py": "x"})
        with self.assertRaises(ValueError):
            engine._unpack(bad, hashlib.sha256(bad).hexdigest(), self.folder)

    def test_one_that_doesnt_work_here_isnt_used(self):
        self.assertIsNone(self.update(FakePyPI(), works=lambda _: False))
        self.assertIsNone(self.update(FakePyPI(python=">=9.1")))
        self.assertNotEqual(engine.use_newest(self.folder), "2099.1.2")

    def test_old_ones_go_but_the_one_in_use(self):
        for version in ("2099.1.1", "2099.1.2", "2099.1.3"):
            self.update(FakePyPI(version))
        kept = {p.name for p in self.folder.iterdir() if p.is_dir()}
        self.assertEqual(kept, {"2099.1.2", "2099.1.3"})

    def test_a_missing_or_broken_folder_means_the_apps_own(self):
        self.folder.mkdir()
        for text in ("", "[]", '{"version": 3}', '{"version": "2099.1.1"}'):
            (self.folder / "current.json").write_text(text)
            self.assertEqual(engine.use_newest(self.folder), engine._bundled())

    def test_only_youtube_stays_and_what_it_uses(self):
        files = {
            "__init__.py": "from .extractor import x",
            "utils.py": "",
            "extractor/__init__.py": "",
            "extractor/lazy_extractors.py": "from .common import C",
            "extractor/_extractors.py": "from .other import O",
            "extractor/extractors.py": "from ._extractors import *",
            "extractor/common.py": "def f():\n    from .openload import P",
            "extractor/openload.py": "from ..utils import u",
            "extractor/other.py": "",
            "extractor/big/__init__.py": "from .site import S",
            "extractor/big/site.py": "",
            "extractor/youtube/__init__.py": "from ._video import V",
            "extractor/youtube/_video.py": "from ..common import C",
        }
        for name, text in files.items():
            path = self.folder / "yt_dlp" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        engine.trim(self.folder)
        left = {
            p.relative_to(self.folder / "yt_dlp").as_posix()
            for p in (self.folder / "yt_dlp").rglob("*")
            if p.is_file()
        }
        gone = {"extractor/other.py", "extractor/big/__init__.py", "extractor/big/site.py"}
        self.assertEqual(left, set(files) - gone)
        self.assertFalse((self.folder / "yt_dlp/extractor/big").exists())

    def test_it_is_tried_in_another_process(self):
        folder = self.folder / "x"
        (folder / "yt_dlp").mkdir(parents=True)
        (folder / "yt_dlp" / "__init__.py").write_text("raise ImportError('no')")
        self.assertFalse(engine._works(folder))


if __name__ == "__main__":
    unittest.main()
