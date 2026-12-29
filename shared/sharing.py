# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Letting the user's phone in from the home network.

Off until the PC's app turns it on. The server inside the app only listens
on the PC itself; on, it also listens on the PC's networks, at a port that's
kept, without starting again. (main.py's listens everywhere already, for
Tailscale; for that one it only changes what the gate lets in.)

A phone finds the PC by asking the whole network (UDP). The PC says where it
is only:
- while it shows a pairing code, to anyone who asks;
- to a paired device, with a proof only the PC it paired with can make: the
  phone never sends its key to a machine that just says it's the PC.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import socket
import sys
import threading
from pathlib import Path
from typing import Awaitable, Callable

from shared.gate import on_tailscale
from shared.pairing import Devices

log = logging.getLogger("sharing")

# Where phones ask, always the same. The songs' port is another one, and it
# can change: the answer says it.
ASK_PORT = 43817
# Not the ones the app's server goes to when its own is taken (43817-43826).
FIRST_PORT = 43827
PORTS = 10

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def at_home(host: str | None) -> bool:
    """Whether [host] is an address of a private network (a router's)."""
    try:
        ip = ipaddress.ip_address((host or "").split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is None:
            return False  # it only listens on IPv4
        ip = ip.ipv4_mapped
    return ip.is_private and not (ip.is_loopback or ip.is_link_local or ip.is_unspecified)


def _toward(host: str) -> str | None:
    """This PC's address in the network that reaches [host] (nothing is
    sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((host, 9))
            return s.getsockname()[0]
        except OSError:
            return None


def own_addresses() -> list[str]:
    """The PC's, the one that goes out to the internet first: the others may
    be virtual machines'."""
    first = _toward("192.0.2.1")  # nobody's (RFC 5737)
    try:
        rest = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        rest = []
    return list(dict.fromkeys([a for a in (first, *rest) if a]))


def who(key_hash: str) -> str:
    """How a paired device names itself without telling its key."""
    return hashlib.sha256(f"burbeat {key_hash}".encode()).hexdigest()[:16]


def proof(key_hash: str, nonce: str, address: str, port: int) -> str:
    told = f"{nonce}|{address}|{port}".encode()
    return hmac.new(key_hash.encode(), told, hashlib.sha256).hexdigest()


def firewall(program: str | None = None) -> str:
    """What Windows' firewall does with this server: "open", "blocked" (the
    user said no when it asked), or "unknown" (it hasn't asked, or it isn't
    Windows)."""
    if sys.platform != "win32":
        return "unknown"
    import winreg

    # In a virtual environment, the one that really runs is another.
    program = program or getattr(sys, "_base_executable", sys.executable)
    program = os.path.normcase(os.path.realpath(program))
    found = "unknown"
    place = (
        r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters"
        r"\FirewallPolicy\FirewallRules"
    )
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, place) as rules:
            for i in range(winreg.QueryInfoKey(rules)[1]):
                text = str(winreg.EnumValue(rules, i)[1])
                rule = dict(x.split("=", 1) for x in text.split("|") if "=" in x)
                app = os.path.expandvars(rule.get("App", ""))
                if (
                    not app
                    or os.path.normcase(app) != program
                    or rule.get("Active") != "TRUE"
                    or rule.get("Dir") != "In"
                ):
                    continue
                if rule.get("Action") == "Block":
                    return "blocked"
                found = "open"
    except OSError as e:
        log.warning("firewall: %s", e)
    return found


class Sharing:
    """[path]: where it's kept whether it's on, and the port."""

    def __init__(self, path: Path, devices: Devices, host: str, port: int) -> None:
        self._path = path
        self._devices = devices
        # Already at every address of the PC (main.py).
        self.everywhere = host not in LOOPBACK
        self._own_port = port
        # Serves what comes to a socket (serve.py says how).
        self.serve: Callable[[socket.socket], Awaitable[asyncio.Server]] | None = None
        self._server: asyncio.Server | None = None
        self._asks: socket.socket | None = None
        self._changing = asyncio.Lock()
        self.ask_port = ASK_PORT
        self.listens_at = "0.0.0.0"
        kept = self._load()
        self.on: bool = kept.get("on") is True
        port = kept.get("port")
        self._port: int | None = port if isinstance(port, int) else None

    def _load(self) -> dict:
        try:
            kept = json.loads(self._path.read_text(encoding="utf-8"))
            return kept if isinstance(kept, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"on": self.on, "port": self._port}), encoding="utf-8")
        tmp.replace(self._path)

    @property
    def port(self) -> int | None:
        """Where phones reach it; None: nowhere now."""
        if self.everywhere:
            return self._own_port
        return self._port if self._server is not None else None

    def lets_in(self, host: str | None, tailscale: bool) -> bool:
        if tailscale:
            return self.everywhere or self.on
        return self.on and at_home(host)

    def addresses(self) -> list[str]:
        """Where a phone finds this PC, the likeliest first."""
        port = self.port
        if port is None:
            return []
        return [f"{a}:{port}" for a in own_addresses() if self.lets_in(a, on_tailscale(a))]

    def state(self) -> dict:
        return {
            "on": self.on,
            "everywhere": self.everywhere,
            "addresses": self.addresses(),
            "firewall": firewall() if self.on else "unknown",
        }

    async def start(self) -> None:
        """As it was left. It never keeps the server from starting."""
        if not self.on:
            return
        try:
            async with self._changing:
                await self._open()
        except Exception:
            log.exception("not shared")

    async def set(self, on: bool) -> None:
        async with self._changing:
            if on:
                await self._open()  # said only if it could
            else:
                self._close()
            self.on = on
            self._save()

    def stop(self) -> None:
        self._close()

    async def _open(self) -> None:
        if not self.everywhere and self._server is None:
            if self.serve is None:
                raise OSError("this server can't be shared")
            listening = self._place()
            try:
                self._server = await self.serve(listening)
            except BaseException:
                listening.close()
                raise
            self._port = listening.getsockname()[1]
            log.info("shared at port %s", self._port)
        self._answer_asks()

    def _close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._asks is not None:
            self._asks.close()
            self._asks = None

    def _place(self) -> socket.socket:
        """The port it had, or the first one free."""
        for port in dict.fromkeys(
            [self._port, *range(FIRST_PORT, FIRST_PORT + PORTS), 0]
        ):
            if port is None or (port and _somebody_at(port)):
                continue
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if os.name == "posix":
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((self.listens_at, port))
                return s
            except OSError:
                s.close()
        raise OSError("no port is free")

    # -- Phones asking where it is --------------------------------------

    def _answer_asks(self) -> None:
        if self._asks is not None:
            return
        asks = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Two servers on one PC: both hear what's asked to everyone.
            asks.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            asks.bind((self.listens_at, self.ask_port))
        except OSError as e:
            asks.close()  # its address can still be typed
            log.warning("phones won't find it alone: %s", e)
            return
        self.ask_port = asks.getsockname()[1]
        self._asks = asks
        threading.Thread(target=self._hear, args=(asks,), daemon=True).start()

    def _hear(self, asks: socket.socket) -> None:
        while self._asks is asks:
            try:
                asked, (host, port) = asks.recvfrom(1024)
            except OSError:
                # Closed, or (Windows) one it answered had already gone.
                if asks.fileno() == -1:
                    return
                continue
            try:
                answer = self.answer(asked, host)
                if answer is not None:
                    asks.sendto(json.dumps(answer).encode(), (host, port))
            except Exception as e:
                log.warning("asked by a phone: %s", e)

    def answer(self, asked: bytes, host: str) -> dict | None:
        """What's told to who [asked] from [host]; None: nothing."""
        port = self.port
        if port is None or not self.lets_in(host, on_tailscale(host)):
            return None
        try:
            ask = json.loads(asked)
        except ValueError:
            return None
        if not isinstance(ask, dict) or ask.get("burbeat") != "where":
            return None
        nonce, device = ask.get("nonce"), ask.get("who")
        if not isinstance(nonce, str) or not 8 <= len(nonce) <= 64:
            return None
        told = {"burbeat": "here", "nonce": nonce, "port": port}
        if device is None:
            if not self._devices.showing_code():
                return None
            return {**told, "name": socket.gethostname()}
        address = _toward(host)
        for key_hash in self._devices.key_hashes():
            if address and who(key_hash) == device:
                return {**told, "proof": proof(key_hash, nonce, address, port)}
        return None


def _somebody_at(port: int) -> bool:
    """Whether a program answers there on this PC: one that listens only on
    127.0.0.1 doesn't keep Windows from giving the port to another."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0
