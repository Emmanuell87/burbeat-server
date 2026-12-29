# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Who may talk to the server at all (every route, before it runs).

Only the user's own devices: the PC itself, or a device paired with it
(its key), over Tailscale or, once the PC shares its library with a phone
(shared/sharing.py), from the home network. Refused:
- anything from other networks, and the home one while that's off;
- web browsers (a web page must never reach the server, not even one open
  on the PC): they send Origin or Sec-Fetch-* headers, and a page that
  rebinds its name to this PC still names itself in Host;
- a wrong key too often (the address waits a while).
- on a phone, its other apps: they reach this address too, so there the app
  gives the server a key as it starts it, and nothing goes in without it.
Pairing (POST /pair) is the one route without a key: it needs a code the
PC shows, and is limited to a few tries a minute.
"""

from __future__ import annotations

import hmac
import ipaddress
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from shared.pairing import Devices, is_local

# Tailscale's addresses: the IPv4 shared range (RFC 6598, /10, written as
# a number) and Tailscale's IPv6 prefix.
TAILSCALE = (
    ipaddress.IPv4Network((0x64400000, 10)),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)

MAX_FAILURES = 10
FAILURE_WINDOW = 10 * 60
LOCKOUT = 15 * 60
MAX_PAIR_TRIES_PER_MINUTE = 10


def _ip(host: str | None):
    if not host:
        return None
    host = host.split("%")[0]
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def on_tailscale(host: str | None) -> bool:
    ip = _ip(host)
    return ip is not None and any(ip in net for net in TAILSCALE)


def host_header_ok(host_header: str | None) -> bool:
    """The name the client used for the server: an address, localhost, this
    PC's name or its Tailscale name. A web page that rebinds its own name
    to this PC is refused here."""
    if not host_header:
        return False
    name = host_header.strip().lower()
    if name.startswith("["):  # [IPv6]:port
        name = name[1 : name.find("]")] if "]" in name else name
    elif name.count(":") == 1:
        name = name.rsplit(":", 1)[0]
    if _ip(name) is not None or name == "localhost":
        return True
    me = socket.gethostname().lower()
    return name in (me, f"{me}.local") or name.endswith(".ts.net")


def is_browser(headers: dict[str, str]) -> bool:
    return "origin" in headers or any(k.startswith("sec-fetch-") for k in headers)


def _key(headers: dict[str, str], query_key: str | None) -> str:
    auth = headers.get("authorization", "")
    key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    return key or (query_key or "")


@dataclass
class Decision:
    status: int | None  # None: let it through
    reason: str = ""
    caller: str | None = None  # "pc" or a device id


@dataclass
class Gate:
    devices: Devices
    clock: callable = time.monotonic
    own_key: str | None = None  # what this device's requests need, if anything
    # Whether another device's address may ask: (address, is it Tailscale's).
    lets_in: Callable[[str | None, bool], bool] = lambda _, tailscale: tailscale
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _failures: dict[str, deque] = field(default_factory=dict)
    _locked: dict[str, float] = field(default_factory=dict)
    _pairs: deque = field(default_factory=deque)

    def decide(
        self,
        *,
        client: str | None,
        method: str,
        path: str,
        headers: dict[str, str],
        query_key: str | None,
    ) -> Decision:
        local = is_local(client)
        if not (local or self.lets_in(client, on_tailscale(client))):
            return Decision(403, "Only your own devices.")
        if is_browser(headers) or not host_header_ok(headers.get("host")):
            return Decision(403, "Not for web browsers.")
        if self.own_key is not None:
            return self._own(headers, query_key)
        now = self.clock()
        with self._lock:
            until = self._locked.get(client or "")
            if until is not None:
                if now < until:
                    return Decision(429, "Too many wrong keys. Try again later.")
                del self._locked[client or ""]
        if method == "POST" and path == "/pair":
            with self._lock:
                while self._pairs and now - self._pairs[0] > 60:
                    self._pairs.popleft()
                if len(self._pairs) >= MAX_PAIR_TRIES_PER_MINUTE:
                    return Decision(429, "Too many tries. Wait a minute.")
                self._pairs.append(now)
            return Decision(None)
        if local:
            return Decision(None, caller="pc")
        key = _key(headers, query_key)
        device = self.devices.device_for(key) if key else None
        if device is not None:
            return Decision(None, caller=device["id"])
        if key:
            self._failed(client or "", now)
        return Decision(401, "This device isn't paired with the PC.")

    def _own(self, headers: dict[str, str], query_key: str | None) -> Decision:
        given = _key(headers, query_key).encode()
        if hmac.compare_digest(given, self.own_key.encode()):
            return Decision(None, caller="pc")
        return Decision(401, "Only the app this server came with.")

    def _failed(self, client: str, now: float) -> None:
        with self._lock:
            q = self._failures.setdefault(client, deque())
            q.append(now)
            while q and now - q[0] > FAILURE_WINDOW:
                q.popleft()
            if len(q) >= MAX_FAILURES:
                self._locked[client] = now + LOCKOUT
                q.clear()
