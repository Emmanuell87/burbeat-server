# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Pairing a device with the PC: the PC shows a 6-digit code for a few
minutes; a device that sends it gets its own key (kept only as a hash), sent
with every library request afterwards. The PC itself needs none: a request
from one of its own addresses is local."""

from __future__ import annotations

import hashlib
import json
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

CODE_SECONDS = 5 * 60
MAX_TRIES = 5

# What a device (or the PC) may say about itself, and how: shown on the
# other side's Settings › Shared library. Anything else is dropped.
_INFO_TEXT = ("model", "os", "app", "name")
_INFO_NUMBERS = ("songs", "downloaded", "downloaded_bytes", "recent", "recent_bytes")


def clean_info(info: dict | None) -> dict:
    """[info] with only the known fields, short texts and whole numbers."""
    out: dict = {}
    for k in _INFO_TEXT:
        v = (info or {}).get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()[:60]
    for k in _INFO_NUMBERS:
        v = (info or {}).get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 2**53:
            out[k] = int(v)
    return out


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class PairingError(Exception):
    """A code that's wrong, expired or used up; the message is for the user."""


@dataclass
class _Code:
    value: str
    expires: float
    tries: int = 0


@dataclass
class Devices:
    """The paired devices, saved in [path] (JSON)."""

    path: Path
    clock: callable = time.time
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _code: _Code | None = None

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"devices": []}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def new_code(self) -> tuple[str, int]:
        """A fresh code (the last one stops working) and its seconds left."""
        with self._lock:
            self._code = _Code(f"{secrets.randbelow(10**6):06d}", self.clock() + CODE_SECONDS)
            return self._code.value, CODE_SECONDS

    def showing_code(self) -> bool:
        """Whether there's a code a device could pair with now."""
        with self._lock:
            return self._code is not None and self.clock() <= self._code.expires

    def key_hashes(self) -> list[str]:
        with self._lock:
            return [d["key"] for d in self._load()["devices"]]

    def pair(self, code: str, name: str) -> tuple[str, str]:
        """Checks [code]; returns the new device's (id, key)."""
        code = "".join(c for c in code if c.isdigit())
        with self._lock:
            c = self._code
            if c is None or self.clock() > c.expires:
                self._code = None
                raise PairingError("That code expired. Show a new one on the PC.")
            if not secrets.compare_digest(code, c.value):
                c.tries += 1
                if c.tries >= MAX_TRIES:
                    self._code = None
                    raise PairingError("Too many tries. Show a new code on the PC.")
                raise PairingError("Wrong code. Check it on the PC.")
            self._code = None
            token = secrets.token_urlsafe(32)
            device_id = secrets.token_hex(4)
            data = self._load()
            data["devices"].append(
                {
                    "id": device_id,
                    "name": (name.strip() or "Device")[:40],
                    "key": _hash(token),
                    "paired_at": int(self.clock() * 1000),
                    "last_seen": int(self.clock() * 1000),
                }
            )
            self._save(data)
            return device_id, token

    def device_for(self, token: str) -> dict | None:
        """The device this key belongs to (and notes it was seen), or None."""
        if not token:
            return None
        h = _hash(token)
        with self._lock:
            data = self._load()
            for d in data["devices"]:
                if secrets.compare_digest(d["key"], h):
                    now = int(self.clock() * 1000)
                    if now - d.get("last_seen", 0) > 60_000:
                        d["last_seen"] = now
                        self._save(data)
                    return d
        return None

    _SHOWN = ("id", "name", "paired_at", "last_seen", "last_sync", "address", "info")

    def list(self) -> list[dict]:
        with self._lock:
            return [
                {k: d[k] for k in self._SHOWN if k in d} for d in self._load()["devices"]
            ]

    def get(self, device_id: str) -> dict | None:
        return next((d for d in self.list() if d["id"] == device_id), None)

    def synced(self, device_id: str, info: dict | None, address: str | None) -> None:
        """Notes a sync: when, from where, and what the device said about
        itself. "pc" is the PC itself."""
        now = int(self.clock() * 1000)
        with self._lock:
            data = self._load()
            if device_id == "pc":
                d = data.setdefault("pc", {})
            else:
                d = next((x for x in data["devices"] if x["id"] == device_id), None)
                if d is None:
                    return
                d["last_seen"] = now
                if address:
                    d["address"] = address[:45]
            d["last_sync"] = now
            if info is not None:
                d["info"] = clean_info(info)
            self._save(data)

    def pc(self) -> dict:
        """What the PC said about itself on its last sync."""
        with self._lock:
            return dict(self._load().get("pc", {}))

    def rename(self, device_id: str, name: str) -> bool:
        name = name.strip()[:40]
        if not name:
            return False
        with self._lock:
            data = self._load()
            for d in data["devices"]:
                if d["id"] == device_id:
                    d["name"] = name
                    self._save(data)
                    return True
            return False

    def unpair(self, device_id: str) -> bool:
        with self._lock:
            data = self._load()
            kept = [d for d in data["devices"] if d["id"] != device_id]
            if len(kept) == len(data["devices"]):
                return False
            data["devices"] = kept
            self._save(data)
            return True


_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_own: set[str] = set()


def _own_addresses() -> set[str]:
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None)
    except OSError:
        return set(_LOOPBACK)
    return _LOOPBACK | {i[4][0].split("%")[0] for i in infos}


def is_local(host: str | None) -> bool:
    """Whether a request came from this PC (any of its addresses, the
    Tailscale one too: the PC's app reaches the API that way)."""
    global _own
    if not host:
        return False
    host = host.split("%")[0]
    if host.startswith("::ffff:"):
        host = host[7:]
    if host in _LOOPBACK or host in _own:
        return True
    _own = _own_addresses()  # addresses change (Wi-Fi, VPN): look again
    return host in _own
