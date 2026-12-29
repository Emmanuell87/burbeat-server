# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The server for the phone, to go inside an Android app.

    python packaging/build_phone.py <out> --python <folder>
        --quickjs <folder> --ndk <folder> --ffmpeg <folder>

--python holds python.org's Android releases, each unpacked in a folder named
after its processor (aarch64, x86_64); --quickjs, QuickJS-ng's source;
--ffmpeg, what build_ffmpeg.sh made for Android, in a folder per ABI
(arm64-v8a, x86_64).

<out>/jniLibs goes in the app's src/main (with jniLibs.useLegacyPackaging:
only what's installed as a file can be run) and <out>/assets in its assets:
server.zip, and dyn-<abi>.zip with what changes with the processor. The app
unpacks both in one folder, and runs libpy.so app/serve.py with

    PYTHONHOME=<folder>  LD_LIBRARY_PATH=<where the app's libraries are>
    PYTHONPATH=<folder>/app/phone/lite:<folder>/packages:<folder>/app
    BURBEAT_ANDROID_LIBS=<where the app's libraries are>
    BURBEAT_OWN_KEY=<one made then: every request brings it>

The licenses go where the PC's server has them (python/, tools/, packages/).
"""

import argparse
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import yt_dlp  # noqa: E402

import engine  # noqa: E402

ABIS = {"aarch64": "arm64-v8a", "x86_64": "x86_64"}
API = 24
# FastAPI and pydantic aren't here: phone/lite is (see there).
PACKAGES = (
    "yt_dlp", "yt_dlp_ejs", "ytmusicapi", "requests", "urllib3", "idna",
    "certifi", "charset_normalizer", "starlette", "uvicorn", "h11", "anyio",
    "click", "typing_extensions.py", "websockets",
)
UNUSED = {
    "test", "idlelib", "tkinter", "turtledemo", "venv", "pydoc_data",
    "__pycache__", "ensurepip", "lib-dynload", "site-packages", "turtle.py",
    "unittest", "curses", "_pyrepl", "dbm",
}
QUICKJS = (
    "qjs.c", "quickjs-libc.c", "quickjs.c", "libregexp.c", "libunicode.c",
    "dtoa.c", "gen/repl.c", "gen/standalone.c",
)


def _zip(file: Path) -> zipfile.ZipFile:
    return zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, compresslevel=9)


def _common(out: Path, library: Path, licenses: dict[str, Path]) -> None:
    """Python's own code, the packages and the server: the same everywhere."""
    with tempfile.TemporaryDirectory() as tmp, _zip(out) as z:
        site = Path(tmp)
        installed = Path(yt_dlp.__file__).parent.parent
        ignore = shutil.ignore_patterns("__pycache__", "*.pyd", "*.exe", "*.dll")
        for name in PACKAGES:
            if (installed / name).is_dir():
                shutil.copytree(installed / name, site / name, ignore=ignore)
            else:
                shutil.copy2(installed / name, site / name)
            # Its version (engine.py looks at it) and its license.
            info = next(installed.glob(f"{name.removesuffix('.py')}-*.dist-info"))
            shutil.copytree(info, site / info.name)
            for unneeded in ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json"):
                (site / info.name / unneeded).unlink(missing_ok=True)
        engine.trim(site)
        for base, to in ((library, "lib/python3.14"), (site, "packages")):
            skip = UNUSED if base is library else {"__pycache__"}
            for file in sorted(base.rglob("*")):
                parts = file.relative_to(base).parts
                if (
                    file.is_file()
                    and not skip & set(parts)
                    and not parts[0].startswith(("_sysconfig", "config-3"))
                ):
                    z.write(file, "/".join((to, *parts)))
        listed = subprocess.run(
            ["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True
        )
        for name in listed.stdout.splitlines():
            if not name.startswith(("tests/", "packaging/")):
                z.write(REPO / name, f"app/{name}")
        for name, file in licenses.items():
            z.write(file, name)


def _own(out: Path, library: Path) -> None:
    """What of Python changes with the processor."""
    with _zip(out) as z:
        for file in sorted((library / "lib-dynload").glob("*.so")):
            if "_test" not in file.name and not file.name.startswith("xx"):
                z.write(file, f"lib/python3.14/lib-dynload/{file.name}")
        for file in library.glob("_sysconfig*"):
            if file.is_file():
                z.write(file, f"lib/python3.14/{file.name}")


def _programs(out: Path, processor: str, prefix: Path, quickjs: Path, ndk: Path) -> None:
    folder = next((ndk / "toolchains/llvm/prebuilt").iterdir()) / "bin"
    base = [
        str(folder / "clang"), f"--target={processor}-linux-android{API}", "-O2", "-s",
        "-Wl,-z,max-page-size=16384",  # newer phones' memory pages
    ]
    subprocess.run(
        [*base, "-DNDEBUG", "-D_GNU_SOURCE", "-DQUICKJS_NG_BUILD", "-w", f"-I{quickjs}",
         *(str(quickjs / f) for f in QUICKJS), "-lm", "-ldl", "-o", str(out / "libqjs.so")],
        check=True,
    )
    subprocess.run(
        [*base, f"-I{prefix / 'include/python3.14'}", str(REPO / "phone/launch.c"),
         f"-L{prefix / 'lib'}", "-lpython3.14", "-o", str(out / "libpy.so")],
        check=True,
    )


def build(out: Path, python: Path, quickjs: Path, ndk: Path, ffmpeg: Path) -> None:
    assets = out / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for processor, abi in ABIS.items():
        prefix = python / processor / "prefix"
        library = prefix / "lib" / "python3.14"
        if processor == "aarch64":
            _common(assets / "server.zip", library, {
                "python/LICENSE.txt": library / "LICENSE.txt",
                "tools/ffmpeg-LICENSE.txt": ffmpeg / abi / "ffmpeg-LICENSE.txt",
                "tools/qjs-LICENSE.txt": quickjs / "LICENSE",
            })
        _own(assets / f"dyn-{abi}.zip", library)
        libs = out / "jniLibs" / abi
        libs.mkdir(parents=True, exist_ok=True)
        for file in (*(prefix / "lib").glob("*_python.so"), prefix / "lib/libpython3.14.so"):
            shutil.copy2(file, libs / file.name)
        shutil.copy2(ffmpeg / abi / "libffmpeg.so", libs / "libffmpeg.so")
        _programs(libs, processor, prefix, quickjs, ndk)
    for file in sorted(out.rglob("*")):
        if file.is_file():
            print(f"{file.relative_to(out).as_posix():40} {file.stat().st_size >> 10:6} KB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    for name in ("--python", "--quickjs", "--ndk", "--ffmpeg"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args()
    build(*(p.resolve() for p in (args.out, args.python, args.quickjs, args.ndk, args.ffmpeg)))
