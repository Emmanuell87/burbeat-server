# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The development server's app (main.py runs it): the same small ffmpeg and
QuickJS that go in the installer, so what others get is what's used here
every day. Without them (packaging/tools isn't in git), the ones installed
in the PC do.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent / "packaging" / "tools"
if _TOOLS.is_dir():  # before anything looks for them
    os.environ["PATH"] = f"{_TOOLS}{os.pathsep}{os.environ.get('PATH', '')}"

from config import settings  # noqa: E402
from main import app  # noqa: E402
from shared import ytdlp_js  # noqa: E402



@asynccontextmanager
async def _open(_):
    """When it starts serving, not when it's imported: with reload, uvicorn
    imports it in two processes."""
    solver = ytdlp_js.install(settings.data_dir / "player")
    if solver is not None:
        ytdlp_js.keep_ready(solver)
    yield
    if solver is not None:
        solver.close()


app.router.lifespan_context = _open
