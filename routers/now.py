# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Continue on another device what one is playing (see shared/now_playing)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from routers.library import _caller, devices
from shared.now_playing import NowPlaying
from shared.remote import Remote

router = APIRouter()
now_playing = NowPlaying()
remote = Remote()


def _name(caller: str) -> str:
    if caller == "pc":
        return devices.pc().get("info", {}).get("model") or "PC"
    d = devices.get(caller)
    return d["name"] if d else "Device"


@router.put("/now")
async def report(request: Request) -> dict:
    caller = _caller(request)
    try:
        state = await request.json()
    except ValueError as e:
        raise HTTPException(400, "Bad state.") from e
    if not isinstance(state, dict):
        raise HTTPException(400, "Bad state.")
    taken = now_playing.report(caller, _name(caller), state)
    if taken["taken_by"]:
        now_playing.forget(caller)
    return taken


@router.get("/now")
def others(request: Request) -> list[dict]:
    caller = _caller(request)
    known = {"pc"} | {d["id"] for d in devices.list()}
    # Unpaired devices' music isn't offered.
    return [s for s in now_playing.others(caller) if s["device"] in known]


@router.post("/now/{device}/take")
def take(device: str, request: Request) -> dict:
    caller = _caller(request)
    if device == caller:
        raise HTTPException(400, "That's this device.")
    state = now_playing.take(device, _name(caller))
    if state is None:
        raise HTTPException(404, "Nothing playing there now.")
    if state["playing"]:
        # Any order makes a device report at once, and so hear it was taken:
        # both would play until its next report otherwise.
        remote.send(device, {"cmd": "report", "by": _name(caller)})
    return state
