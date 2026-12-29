# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Makes the folder with the whole server that goes inside the app: its own
Python, its packages, the code, and the programs it uses.

    .venv/Scripts/python packaging/build_server.py <out> --tools <folder>

Nothing is downloaded: Python and the packages are this .venv's, and
<folder> has ffmpeg.exe (build_ffmpeg.sh makes a small one) and qjs.exe
(QuickJS: github.com/quickjs-ng/quickjs/releases). <out> is made again from scratch, and
must be empty or made by this script.

    <out>/python/     Python, without what the server doesn't use
    <out>/packages/   fastapi, yt-dlp, ytmusicapi…
    <out>/app/        this repo's code (what git has, without the tests)
    <out>/tools/      ffmpeg.exe, qjs.exe

Python's library goes in one zip and the packages only compiled, not also as
text (as python.org's own embeddable Python does): half the size.
"""

from __future__ import annotations

import argparse
import compileall
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import engine  # noqa: E402 — this repo's, found by the line above

MADE_HERE = ".made-by-build_server"

UNUSED_LIBRARY = {
    "site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip",
    "lib2to3", "venv", "pydoc_data", "__pycache__", "turtle.py",
}  # fmt: skip
UNUSED_DLLS = ("tcl", "tk", "_tkinter", "_test", "_ctypes_test", "xxlimited", "py.ico")
# Only main.py's reload uses it.
UNUSED_PACKAGES = ("_virtualenv", "watchfiles", "__pycache__")
NEEDED_TOOLS = ("ffmpeg.exe", "qjs.exe")
UNUSED_CODE = ("tests/", "packaging/", "phone/", ".gitignore", "uv.lock")

VERSION = f"python{sys.version_info.major}{sys.version_info.minor}"
# Python looks only here: nothing of a Python the PC may have gets in.
SEARCH_PATHS = f"""\
{VERSION}.zip
DLLs
..\\packages
..\\app
"""


def _python(out: Path) -> None:
    base = Path(sys.base_prefix)
    out.mkdir()
    for file in (
        "python.exe", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll",
        f"{VERSION}.dll", "LICENSE.txt",
    ):  # fmt: skip
        shutil.copy2(base / file, out / file)
    with tempfile.TemporaryDirectory() as made:
        library = Path(made) / "Lib"
        shutil.copytree(
            base / "Lib",
            library,
            ignore=lambda _, names: UNUSED_LIBRARY.intersection(names),
        )
        _only_compiled(library, shown_as="Lib")
        with zipfile.ZipFile(
            out / f"{VERSION}.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9
        ) as z:
            for file in sorted(library.rglob("*.pyc")):
                z.write(file, file.relative_to(library))
    (out / "DLLs").mkdir()
    for file in (base / "DLLs").iterdir():
        unused = file.name.lower().startswith(UNUSED_DLLS)
        if file.suffix.lower() in (".dll", ".pyd") and not unused:
            shutil.copy2(file, out / "DLLs" / file.name)
    (out / f"{VERSION}._pth").write_text(SEARCH_PATHS, "utf-8")


def _only_compiled(folder: Path, shown_as: str) -> None:
    """Leaves each .pyc where its .py was. Errors name the files as
    [shown_as]/…, without this PC's folders."""
    compiled = compileall.compile_dir(
        folder, quiet=1, legacy=True, stripdir=str(folder), prependdir=shown_as,
        workers=4,
    )  # fmt: skip
    if not compiled:
        raise SystemExit(f"{shown_as} has files that don't compile")
    for file in folder.rglob("*.py"):
        file.unlink()


def _packages(out: Path) -> None:
    source = Path(sys.prefix) / "Lib" / "site-packages"
    out.mkdir()
    for item in source.iterdir():
        if item.name.startswith(UNUSED_PACKAGES):
            continue
        if item.is_dir():
            shutil.copytree(item, out / item.name, ignore=lambda *_: {"__pycache__"})
        else:
            shutil.copy2(item, out / item.name)
    engine.trim(out)
    for types in out.rglob("*.pyi"):
        types.unlink()
    _only_compiled(out, shown_as="packages")


def _code(out: Path) -> None:
    listed = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    )
    for name in listed.stdout.splitlines():
        if name.startswith(UNUSED_CODE):
            continue
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, out / name)


def build(out: Path, tools: Path) -> None:
    for tool in NEEDED_TOOLS:
        if not (tools / tool).is_file():
            raise SystemExit(f"{tool} isn't in {tools}")
    if out.exists():
        if any(out.iterdir()) and not (out / MADE_HERE).exists():
            raise SystemExit(f"{out} has other things: not touched")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MADE_HERE).touch()
    _python(out / "python")
    _packages(out / "packages")
    _code(out / "app")
    # All that's there goes: the licenses too.
    shutil.copytree(tools, out / "tools")
    # Compiled now, so the first start is as quick as the rest.
    compileall.compile_dir(out / "app", quiet=1, stripdir=str(out))
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"{out}: {size / 1024 / 1024:.0f} MB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--tools", type=Path, required=True)
    args = parser.parse_args()
    build(args.out.resolve(), args.tools.resolve())
