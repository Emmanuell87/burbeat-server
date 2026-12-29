# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Remote control between the PC and its paired devices (shared/remote)."""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Request

from routers.library import _caller, devices
from routers.now import _name, now_playing, remote
from shared.remote import clean_order

router = APIRouter()

# How long a device's request for orders (or for another's state) is held
# when nothing comes: under the app's own time limit for it.
MAX_WAIT_SECONDS = 25
STEP_SECONDS = 0.1


def _known(device: str) -> bool:
    return device == "pc" or devices.get(device) is not None


async def _hold(ready, wait: float) -> None:
    """Waits until [ready]() or [wait] seconds pass."""
    end = time.monotonic() + max(0.0, min(wait, MAX_WAIT_SECONDS))
    while not ready() and time.monotonic() < end:
        await asyncio.sleep(STEP_SECONDS)


@router.get("/remote/devices")
def open_devices(request: Request) -> list[dict]:
    """The open devices this one can play on (itself included, "me")."""
    caller = _caller(request)
    playing = {s["device"]: s for s in now_playing.others(None)}
    out = []
    for d in set(remote.open_devices()) | {caller}:
        if not _known(d):
            continue
        s = playing.get(d)
        out.append(
            {
                "id": d,
                "name": _name(d),
                "kind": "pc" if d == "pc" else "phone",
                "me": d == caller,
                "playing": bool(s and s["playing"]),
                "song": s["song"] if s else None,
            }
        )
    # This device first, then the PC, then by name.
    return sorted(out, key=lambda x: (not x["me"], x["kind"] != "pc", x["name"].lower()))


@router.get("/remote/orders")
async def orders(request: Request, wait: float = MAX_WAIT_SECONDS) -> dict:
    """This device's orders: at once if there are some, else as soon as one
    comes (or none after [wait] seconds)."""
    caller = _caller(request)
    remote.waiting(caller, True)
    try:
        await _hold(lambda: remote.has_orders(caller), wait)
    finally:
        remote.waiting(caller, False)
    return {"orders": remote.take(caller)}


@router.post("/remote/{device}")
async def send(device: str, request: Request) -> dict:
    """Tells [device] what to do (an order from shared.remote.COMMANDS)."""
    caller = _caller(request)
    if device == caller:
        raise HTTPException(400, "That's this device.")
    if not _known(device):
        raise HTTPException(404, "That device isn't paired.")
    try:
        order = clean_order(await request.json())
    except ValueError as e:
        raise HTTPException(400, "Bad order.") from e
    if order is None:
        raise HTTPException(400, "Bad order.")
    if not remote.send(device, {**order, "by": _name(caller)}):
        raise HTTPException(404, f"{_name(device)} isn't open.")
    return {"sent": True}


@router.get("/now/{device}")
async def state_of(device: str, request: Request, after: int = -1, wait: float = 0) -> dict:
    """[device]'s state as it is now, with its version "v". Given the
    version the caller has ([after]), waits up to [wait] seconds for a
    newer one."""
    _caller(request)
    if not _known(device):
        raise HTTPException(404, "That device isn't paired.")
    await _hold(lambda: now_playing.version(device) != after, wait)
    return {
        "v": now_playing.version(device),
        "open": remote.is_open(device),
        "state": now_playing.current(device),
    }
