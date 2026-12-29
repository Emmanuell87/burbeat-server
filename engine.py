# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Keeps yt-dlp up to date in the server that comes with the app.

YouTube changes every few weeks and an old yt-dlp stops working, so the
installed app can't stay with the one it came with. Its newest version (and
of yt-dlp-ejs, the exact one it asks for) is taken from PyPI, checked
against PyPI's own SHA-256, tried in another process, and used from the
server's next start. If anything fails, the one before stays.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.metadata
import io
import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

logger = logging.getLogger(__name__)

INDEX = "https://pypi.org/pypi"
FIRST_CHECK = 20  # seconds after starting: the app's own requests go first
CHECK_EVERY = 12 * 60 * 60
_CURRENT = "current.json"


def number(version: str) -> tuple[int, ...]:
    """2026.12.12 -> (2026, 12, 12), to compare versions."""
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _kept(folder: Path) -> str | None:
    """The version downloaded and tried last, if it's still there."""
    try:
        version = json.loads((folder / _CURRENT).read_text("utf-8"))["version"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    ok = isinstance(version, str) and (folder / version / "yt_dlp").is_dir()
    return version if ok else None


def _bundled() -> str:
    try:
        return importlib.metadata.version("yt-dlp")
    except importlib.metadata.PackageNotFoundError:
        return "0"


def use_newest(folder: Path) -> str:
    """Before yt-dlp is imported: the downloaded one, if it's newer than the
    one installed with the app. Returns the version in use."""
    bundled, kept = _bundled(), _kept(folder)
    if kept is None or number(kept) <= number(bundled):
        return bundled
    sys.path.insert(0, str(folder / kept))
    logger.info("yt-dlp %s (updated; the app came with %s)", kept, bundled)
    return kept


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "yt-dlp-updater"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def _wheel(release: dict) -> tuple[str, str]:
    """The address and SHA-256 of a release's wheel."""
    for file in release["urls"]:
        if file["packagetype"] == "bdist_wheel" and not file.get("yanked"):
            return file["url"], file["digests"]["sha256"]
    raise ValueError(f"no wheel for {release['info']['version']}")


def _runs_here(requires: str | None) -> bool:
    """Whether a release works with this Python (">=3.10")."""
    least = re.search(r">=\s*([\d.]+)", requires or "")
    return least is None or sys.version_info[:3] >= number(least[1])


def _ejs_wanted(info: dict) -> str:
    for need in info.get("requires_dist") or []:
        if exact := re.match(r"yt-dlp-ejs\s*==\s*([\w.]+)", need):
            return exact[1]
    raise ValueError("yt-dlp doesn't say which yt-dlp-ejs it needs")


def _unpack(wheel: bytes, sha256: str, into: Path) -> None:
    if hashlib.sha256(wheel).hexdigest() != sha256:
        raise ValueError("the download isn't what PyPI says")
    root = into.resolve()
    with zipfile.ZipFile(io.BytesIO(wheel)) as z:
        for name in z.namelist():
            if not (root / name).resolve().is_relative_to(root):
                raise ValueError(f"a file outside its folder: {name}")
        z.extractall(root)


def _wants(file: Path, package: Path) -> set[Path]:
    """The files of [package] that a file of it imports, at any point."""
    wanted: set[Path] = set()
    here = file.parent
    for node in ast.walk(ast.parse(file.read_bytes())):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        base = here
        for _ in range(node.level - 1):
            base = base.parent
        base = base.joinpath(*(node.module or "").split("."))
        for path in (base, *(base / name.name for name in node.names)):
            wanted.update((path.with_suffix(".py"), path / "__init__.py"))
    return {p for p in wanted if p.is_file() and p.is_relative_to(package)}


def trim(folder: Path) -> None:
    """Leaves yt-dlp with the one site used here: the other 1,800 are most of
    its size. Its own list of sites (lazy_extractors.py) opens a site's code
    only when it's used."""
    package = folder / "yt_dlp"
    sites = package / "extractor"
    if not (sites / "lazy_extractors.py").is_file():
        return
    # What names every site, without needing them.
    lists = {sites / "_extractors.py", sites / "extractors.py"}
    todo = {f for f in package.rglob("*.py") if sites not in f.parents}
    todo |= set((sites / "youtube").rglob("*.py"))
    todo |= {sites / "__init__.py", sites / "lazy_extractors.py"}
    keep = set(lists)
    while todo:
        file = todo.pop()
        if file not in keep:
            keep.add(file)
            todo |= _wants(file, package) - keep
    for file in sites.rglob("*.py"):
        if file not in keep:
            file.unlink()
    for left in sorted(sites.rglob("*"), reverse=True):
        if left.is_dir() and not any(left.iterdir()):
            left.rmdir()


def _works(folder: Path) -> bool:
    """Imports it in another process, as the server will."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import yt_dlp, yt_dlp_ejs;"
        "assert yt_dlp.__file__.startswith(sys.argv[1]);"
        "yt_dlp.YoutubeDL({'quiet': True}).get_info_extractor('Youtube')"
    )
    run = subprocess.run(
        [sys.executable, "-c", code, str(folder)],
        capture_output=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if run.returncode:
        logger.warning("the new yt-dlp fails: %s", run.stderr[-500:])
    return run.returncode == 0


def update(folder: Path, get=_get, works=_works) -> str | None:
    """Downloads yt-dlp's newest version, unless it's here already. Returns
    it, for the next start; None if there's nothing newer."""
    release = json.loads(get(f"{INDEX}/yt-dlp/json"))
    info = release["info"]
    version = info["version"]
    if not re.fullmatch(r"\d[\w.]*", version):
        raise ValueError(f"not a version: {version!r}")
    have = max(_bundled(), _kept(folder) or "0", key=number)
    if number(version) <= number(have) or not _runs_here(info.get("requires_python")):
        return None
    ejs = json.loads(get(f"{INDEX}/yt-dlp-ejs/{_ejs_wanted(info)}/json"))

    new = folder / f"{version}.new"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    try:
        for url, sha256 in (_wheel(release), _wheel(ejs)):
            _unpack(get(url), sha256, new)
        trim(new)
        if not works(new):
            return None
        shutil.rmtree(folder / version, ignore_errors=True)
        new.rename(folder / version)
    finally:
        shutil.rmtree(new, ignore_errors=True)
    before = _kept(folder)
    mark = folder / f"{_CURRENT}.new"
    mark.write_text(json.dumps({"version": version}), "utf-8")
    mark.replace(folder / _CURRENT)
    # The one before may be in use until the next start; older ones, not.
    for old in folder.iterdir():
        if old.is_dir() and old.name not in (version, before):
            shutil.rmtree(old, ignore_errors=True)
    logger.info("yt-dlp %s is ready for the next start", version)
    return version


def keep_updated(folder: Path) -> None:
    """Looks for a new version now and then, in the background."""

    def watch() -> None:
        time.sleep(FIRST_CHECK)
        while True:
            try:
                update(folder)
            except Exception as exc:  # no internet, PyPI down…: later
                logger.info("yt-dlp wasn't updated: %s", exc)
            time.sleep(CHECK_EVERY)

    threading.Thread(target=watch, daemon=True).start()
