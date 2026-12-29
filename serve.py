# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The server inside the app's installer: started and stopped by the app.

    python serve.py --data <folder> [--port N] [--with-parent]

Unlike main.py (development, or a server left on by itself) it only answers
this PC, until the app shares the library with a phone (shared/sharing.py),
keeps everything it writes in --data, and with --with-parent goes
away with the app: the app holds its standard input open, and however the
app ends, it closes.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--port", type=int, default=43817)
    parser.add_argument("--with-parent", action="store_true")
    return parser.parse_args()


def _prepare(data: Path, port: int) -> None:
    """Where things are, before anything of the server is imported (it reads
    its settings then)."""
    data.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        BURBEAT_HOST="127.0.0.1",
        BURBEAT_PORT=str(port),
        BURBEAT_DATA_DIR=str(data / "library"),
        BURBEAT_COOKIES_FILE=str(data / "cookies.txt"),
        BURBEAT_STREAM_CACHE_DIR=str(data / "stream"),
        XDG_CACHE_HOME=str(data / "cache"),  # yt-dlp's
    )
    if sys.platform == "android":
        # A phone has less room than a PC (Settings changes it).
        os.environ.setdefault("BURBEAT_STREAM_CACHE_MAX_MB", "512")
        # Python doesn't know where Android keeps the internet's certificates.
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()
    # ffmpeg and the JavaScript runtime yt-dlp needs come with the server.
    tools = HERE.parent / "tools"
    if installed := os.environ.get("BURBEAT_ANDROID_LIBS"):
        tools = _named_tools(Path(installed), data / "tools")
    if tools.is_dir():
        os.environ["PATH"] = f"{tools}{os.pathsep}{os.environ.get('PATH', '')}"


def _named_tools(installed: Path, links: Path) -> Path:
    """Android only runs what it installed with the app, and only installs
    names like libffmpeg.so: links with the names they're looked for by. Made
    at every start: each update of the app moves them."""
    links.mkdir(parents=True, exist_ok=True)
    for name in ("ffmpeg", "qjs"):
        link = links / name
        link.unlink(missing_ok=True)
        link.symlink_to(installed / f"lib{name}.so")
    return links


def _log_to(file: Path) -> None:
    handler = logging.handlers.RotatingFileHandler(
        file, maxBytes=512 * 1024, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


def _take_streams() -> int:
    """The app's end of standard input, for this process only: ffmpeg and
    the others it opens would wait on it too, and never finish. They get an
    empty one. What yt-dlp prints goes nowhere: with nobody reading it, it
    would fill up and stop the server."""
    app = os.dup(0)  # not inherited
    nothing = os.open(os.devnull, os.O_RDWR)
    os.dup2(nothing, 0)
    os.dup2(nothing, 1)
    os.dup2(nothing, 2)
    os.close(nothing)
    return app


def _leave_with_parent(server, app: int) -> None:
    def wait() -> None:
        try:
            while os.read(app, 1):
                pass
        except OSError:
            pass
        server.leave()
        # A song being sent would hold it: not for long.
        threading.Timer(3, os._exit, (0,)).start()

    threading.Thread(target=wait, daemon=True).start()


def quiet_server(config):
    """uvicorn's server, but asleep until there's something to do: its own
    looks ten times a second whether it has to stop. On a phone, with the
    app paused and out of sight, that adds up until Android closes the app."""
    import asyncio

    import uvicorn

    class Quiet(uvicorn.Server):
        _asleep: tuple[asyncio.AbstractEventLoop, asyncio.Event] | None = None

        async def main_loop(self) -> None:
            self._asleep = asyncio.get_running_loop(), asyncio.Event()
            await self.on_tick(0)  # the headers of every answer
            while not self.should_exit:
                await self._asleep[1].wait()

        def leave(self) -> None:
            """From any thread."""
            self.should_exit = True
            if self._asleep is not None:
                loop, left = self._asleep
                try:
                    loop.call_soon_threadsafe(left.set)
                except RuntimeError:  # it has already ended
                    pass

        def handle_exit(self, sig, frame) -> None:
            super().handle_exit(sig, frame)
            self.leave()

    # The date in the headers was what the ticks kept right.
    config.date_header = False
    return Quiet(config)


async def serve_also(server, listening):
    """[server], a uvicorn one that's on, answers here too."""
    import asyncio

    config = server.config

    def connection():
        return config.http_protocol_class(
            config=config,
            server_state=server.server_state,
            app_state=server.lifespan.state,
        )

    return await asyncio.get_running_loop().create_server(
        connection, sock=listening, backlog=config.backlog
    )


def main() -> None:
    args = _arguments()
    app_end = _take_streams() if args.with_parent else None
    _prepare(args.data, args.port)
    _log_to(args.data / "server.log")

    try:
        _serve(args, app_end)
    except BaseException:
        logging.exception("the server stopped")
        raise


def _serve(args: argparse.Namespace, app_end: int | None) -> None:
    import engine

    engine.use_newest(args.data / "engine")

    import uvicorn

    from shared import ytdlp_js

    solver = ytdlp_js.install(args.data / "player")

    from config import settings
    from main import app, sharing

    server = quiet_server(
        uvicorn.Config(
            app,
            host=settings.host,
            port=settings.port,
            log_config=None,
            timeout_graceful_shutdown=2,
        )
    )
    sharing.serve = lambda listening: serve_also(server, listening)
    if app_end is not None:
        _leave_with_parent(server, app_end)
    if solver is not None:
        ytdlp_js.keep_ready(solver)
    engine.keep_updated(args.data / "engine")
    server.run()


if __name__ == "__main__":
    main()
