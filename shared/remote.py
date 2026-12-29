# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""Remote control, like Spotify Connect: one device tells another what to
play. Each open device waits for its orders (a request the PC answers as
soon as one comes, or after a while with none), so it is reached within a
second; a device waiting, or that waited a moment ago, counts as open and
can be picked. Kept in memory: it only matters while the devices are in
use.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from shared.now_playing import _int, _text, clean_list, clean_song, clean_state

# A device that stopped waiting this long ago is no longer offered.
OPEN_SECONDS = 40
# Orders not picked up by then are dropped: a late "pause" would surprise.
ORDER_SECONDS = 15
MAX_ORDERS = 50

COMMANDS = {
    "play",
    "pause",
    "next",
    "previous",
    "seek",  # ms
    "volume",  # 0.0-1.0
    "shuffle",  # on
    "repeat",  # mode
    "jump",  # index (in the queue as reported), id: the song there
    "jump_up_next",  # index, id
    "load",  # songs, index, shuffled, from, from_kind
    "take_over",  # state: what the sender played, to continue there
    "add_up_next",  # song
    "play_next",  # song
    "clear_up_next",
    "remove",  # song: it left the library, off the queue there now
    "queue_move",  # list (base | up_next), from, to, id: a row dragged
    "queue_drop",  # list, index, id: a row taken off the queue
}

QUEUE_LISTS = {"base", "up_next"}


def _float01(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return min(max(float(v), 0.0), 1.0)
    return None


def clean_order(order) -> dict | None:
    """[order] with only what its command uses, checked; None if it isn't
    a known command or lacks what it needs."""
    if not isinstance(order, dict):
        return None
    cmd = order.get("cmd")
    if cmd not in COMMANDS:
        return None
    out: dict = {"cmd": cmd}
    if cmd == "seek":
        out["ms"] = _int(order.get("ms"))
    elif cmd == "volume":
        v = _float01(order.get("value"))
        if v is None:
            return None
        out["value"] = v
    elif cmd == "shuffle":
        out["on"] = bool(order.get("on"))
    elif cmd == "repeat":
        mode = _text(order.get("mode"), 10)
        if mode is None:
            return None
        out["mode"] = mode
    elif cmd in ("jump", "jump_up_next"):
        out["index"] = _int(order.get("index"))
        if (song_id := _text(order.get("id"), 64)) is not None:
            out["id"] = song_id
    elif cmd == "load":
        songs = clean_list(order.get("songs"))
        if not songs:
            return None
        out.update(
            songs=songs,
            index=min(_int(order.get("index")), len(songs) - 1),
            shuffled=bool(order.get("shuffled")),
            **{k: v for k in ("from", "from_kind") if (v := _text(order.get(k), 120))},
        )
    elif cmd == "take_over":
        state = clean_state(order.get("state"))
        if state is None:
            return None
        out["state"] = state
    elif cmd in ("queue_move", "queue_drop"):
        which = order.get("list")
        song_id = _text(order.get("id"), 64)
        if which not in QUEUE_LISTS or song_id is None:
            return None
        out.update(list=which, id=song_id)
        if cmd == "queue_move":
            out.update(**{"from": _int(order.get("from")), "to": _int(order.get("to"))})
        else:
            out["index"] = _int(order.get("index"))
    elif cmd in ("add_up_next", "play_next", "remove"):
        song = clean_song(order.get("song"))
        if song is None:
            return None
        out["song"] = song
    return out


@dataclass
class Remote:
    clock: callable = time.time
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _seen: dict[str, float] = field(default_factory=dict)
    _waiting: dict[str, int] = field(default_factory=dict)
    _orders: dict[str, list[tuple[float, dict]]] = field(default_factory=dict)

    def waiting(self, device: str, on: bool) -> None:
        """[device] starts ([on]) or stops waiting for orders."""
        with self._lock:
            n = self._waiting.get(device, 0) + (1 if on else -1)
            if n > 0:
                self._waiting[device] = n
            else:
                self._waiting.pop(device, None)
            self._seen[device] = self.clock()

    def is_open(self, device: str) -> bool:
        with self._lock:
            return self._open(device, self.clock())

    def _open(self, device: str, now: float) -> bool:
        if device in self._waiting:
            return True
        seen = self._seen.get(device)
        return seen is not None and now - seen <= OPEN_SECONDS

    def open_devices(self) -> list[str]:
        now = self.clock()
        with self._lock:
            return [d for d in set(self._seen) | set(self._waiting) if self._open(d, now)]

    def send(self, device: str, order: dict) -> bool:
        """Leaves [order] for [device]. False if it isn't open."""
        now = self.clock()
        with self._lock:
            if not self._open(device, now):
                return False
            box = [o for o in self._orders.get(device, []) if now - o[0] <= ORDER_SECONDS]
            box.append((now, order))
            self._orders[device] = box[-MAX_ORDERS:]
            return True

    def take(self, device: str) -> list[dict]:
        """[device]'s orders, oldest first, emptying its box."""
        now = self.clock()
        with self._lock:
            box = self._orders.pop(device, [])
            return [o for at, o in box if now - at <= ORDER_SECONDS]

    def has_orders(self, device: str) -> bool:
        with self._lock:
            return bool(self._orders.get(device))
