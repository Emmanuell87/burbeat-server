# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

import logging
import re
from contextlib import asynccontextmanager

import yt_dlp
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from config import settings
from routers.collections import router as collections_router
from routers.download import router as download_router
from routers.library import devices as library_devices
from routers.library import router as library_router
from routers.library import sharing
from routers.loudness import router as loudness_router
from routers.lyrics import router as lyrics_router
from routers.now import router as now_router
from routers.remote import router as remote_router
from routers.play import router as play_router
from routers.radio import router as radio_router
from routers.search import router as search_router
from routers.translate import router as translate_router
from shared.gate import Gate

# The API's own messages (how long a song took to start, failures), in the
# same console as uvicorn's.
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")

class _HideKeys(logging.Filter):
    """Keeps paired devices' keys (in the audio addresses) out of the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"key=[^&\s]+", "key=***", a) if isinstance(a, str) else a
                for a in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(_HideKeys())


@asynccontextmanager
async def _shared(_):
    """While it's on, phones at home come in if they could before (never on
    a phone: its FastAPI leaves this out)."""
    await sharing.start()
    yield
    sharing.stop()


# No documentation pages: nothing about the API is shown to anyone.
app = FastAPI(
    title="Burbeat API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_shared
)

# No CORS either: web pages must never reach the server (see shared/gate.py).
_gate = Gate(library_devices, own_key=settings.own_key or None, lets_in=sharing.lets_in)


@app.middleware("http")
async def only_my_devices(request: Request, call_next):
    """Every request passes the gate first: the PC itself or a paired
    device, never a browser."""
    decision = _gate.decide(
        client=request.client.host if request.client else None,
        method=request.method,
        path=request.url.path,
        headers={k.lower(): v for k, v in request.headers.items()},
        query_key=request.query_params.get("key"),
    )
    if decision.status is not None:
        return JSONResponse({"detail": decision.reason}, status_code=decision.status)
    return await call_next(request)


app.include_router(collections_router)
app.include_router(download_router)
app.include_router(library_router)
app.include_router(loudness_router)
app.include_router(lyrics_router)
app.include_router(now_router)
app.include_router(play_router)
app.include_router(radio_router)
app.include_router(remote_router)
app.include_router(search_router)
app.include_router(translate_router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "yt_dlp_version": yt_dlp.version.__version__}


if __name__ == "__main__":
    uvicorn.run("dev:app", host=settings.host, port=settings.port, reload=True)
