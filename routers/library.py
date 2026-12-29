# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The shared library: pairing devices, syncing, and the PC's audio files.

Everything here but pairing needs a paired device's key (Authorization:
Bearer <key>) or a request from the PC itself. Showing a code, listing and
unpairing devices, and saying where the PC's files are: the PC only.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from config import settings
from routers.download import media_type
from shared.library_store import ChangeError, LibraryStore
from shared.pairing import Devices, PairingError, is_local
from shared.sharing import Sharing

router = APIRouter()

devices = Devices(settings.data_dir / "devices.json")
store = LibraryStore(settings.data_dir / "library.db")
sharing = Sharing(
    settings.data_dir / "sharing.json", devices, host=settings.host, port=settings.port
)


def _caller(request: Request) -> str:
    """"pc" for the PC itself, else the paired device's id (401 if neither)."""
    if is_local(request.client.host if request.client else None):
        return "pc"
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    # The player can't send headers: its audio address carries the key.
    token = token or request.query_params.get("key", "")
    device = devices.device_for(token)
    if device is None:
        raise HTTPException(401, "This device isn't paired with the PC.")
    return device["id"]


def _pc_only(request: Request) -> None:
    if not is_local(request.client.host if request.client else None):
        raise HTTPException(403, "Only the PC can do this.")


class PairRequest(BaseModel):
    code: str
    name: str = "Phone"


class SharingRequest(BaseModel):
    on: bool


class SyncRequest(BaseModel):
    since: int = 0
    songs: list[dict] = []
    playlists: list[dict] = []
    entries: list[dict] = []
    # The PC only: every song's audio file there (id -> path).
    files: dict[str, str] | None = None
    # What the device says about itself (model, app version, downloads…),
    # shown on the other side.
    info: dict | None = None


class RenameRequest(BaseModel):
    name: str


def _shareable(request: Request) -> None:
    _pc_only(request)
    if settings.own_key:  # a phone's own server
        raise HTTPException(404, "Only a PC shares its library.")


@router.get("/sharing")
def get_sharing(request: Request) -> dict:
    """Whether phones may come in from the home network, and where the PC
    is for them."""
    _shareable(request)
    return sharing.state()


@router.put("/sharing")
async def set_sharing(req: SharingRequest, request: Request) -> dict:
    _shareable(request)
    try:
        await sharing.set(req.on)
    except OSError as e:
        raise HTTPException(503, f"Couldn't share it: {e}") from e
    return await asyncio.to_thread(sharing.state)


@router.post("/pair/code")
def pair_code(request: Request) -> dict:
    _pc_only(request)
    code, seconds = devices.new_code()
    return {"code": code, "seconds": seconds}


@router.post("/pair")
def pair(req: PairRequest) -> dict:
    try:
        device_id, key = devices.pair(req.code, req.name)
    except PairingError as e:
        raise HTTPException(400, str(e)) from e
    return {"device": device_id, "key": key}


@router.get("/pair/check")
def pair_check(request: Request) -> dict:
    """Who's asking; a paired device also gets its own pairing, what the PC
    said about itself, and every address to look for it at."""
    caller = _caller(request)
    if caller == "pc":
        return {"device": "pc"}
    return {
        "device": caller,
        "me": devices.get(caller),
        "pc": devices.pc(),
        "addresses": sharing.addresses(),
    }


@router.get("/pair/devices")
def pair_devices(request: Request) -> list[dict]:
    _pc_only(request)
    return devices.list()


@router.patch("/pair/devices/{device_id}")
def rename(device_id: str, req: RenameRequest, request: Request) -> dict:
    _pc_only(request)
    if not devices.rename(device_id, req.name):
        raise HTTPException(404, "No such device.")
    return {"ok": True}


@router.delete("/pair/devices/{device_id}")
def unpair(device_id: str, request: Request) -> dict:
    _pc_only(request)
    if not devices.unpair(device_id):
        raise HTTPException(404, "No such device.")
    return {"ok": True}


@router.post("/library/sync")
def sync(req: SyncRequest, request: Request) -> dict:
    caller = _caller(request)
    try:
        store.apply({"songs": req.songs, "playlists": req.playlists, "entries": req.entries})
    except ChangeError as e:
        raise HTTPException(400, f"Bad change: {e}") from e
    if req.files is not None:
        if caller != "pc":
            raise HTTPException(403, "Only the PC can say where its files are.")
        store.set_files(req.files)
    devices.synced(caller, req.info, request.client.host if request.client else None)
    out = store.since(max(0, req.since))
    out["on_pc"] = store.songs_on_pc()
    return out


@router.api_route("/library/audio/{song_id}", methods=["GET", "HEAD"])
def audio(song_id: str, request: Request):
    _caller(request)
    path = store.file_of(song_id)
    if path is None:
        raise HTTPException(404, "That song isn't on the PC.")
    return FileResponse(path, media_type=media_type(path))
