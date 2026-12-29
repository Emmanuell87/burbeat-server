# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""What each device is playing, so another can continue it ("Continue
here"): the song, where it was, whether it plays, and the queue. Kept in
memory: it only matters while the devices are in use.

Each device sends its state while it plays (and when it changes). Another
device that continues it marks it as taken: the first one, if it was
playing, hears it on its next report and pauses.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

# A paused state is offered this long; a playing one whose device stopped
# reporting counts as paused from its last report.
OFFER_SECONDS = 30 * 60
STILL_PLAYING_SECONDS = 60
MAX_QUEUE = 500


def _text(v, limit=200) -> str | None:
    return v.strip()[:limit] if isinstance(v, str) and v.strip() else None


def _int(v) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 2**53 else 0


def clean_song(s) -> dict | None:
    """A song as devices send it: its YouTube id, title, author, duration
    and a web cover; None if it has no id."""
    if not isinstance(s, dict):
        return None
    song_id = _text(s.get("id"), 64)
    if song_id is None:
        return None
    out = {
        "id": song_id,
        "title": _text(s.get("title")) or "Unknown",
        "author": _text(s.get("author")) or "Unknown",
        "duration": _int(s.get("duration")),
    }
    thumb = _text(s.get("thumbnail"), 500)
    if thumb and thumb.startswith("https://"):
        out["thumbnail"] = thumb
    return out


def clean_list(items) -> list[dict]:
    out = []
    for s in items if isinstance(items, list) else []:
        song = clean_song(s)
        if song is not None:
            out.append(song)
        if len(out) >= MAX_QUEUE:
            break
    return out


def clean_state(state) -> dict | None:
    """What a device plays, as it sends it, checked; None without a song."""
    if not isinstance(state, dict):
        return None
    song = clean_song(state.get("song"))
    if song is None:
        return None
    queue = clean_list(state.get("queue"))
    index = _int(state.get("index"))
    out = {
        "song": song,
        "position": _int(state.get("position")),
        "playing": bool(state.get("playing")),
        "queue": queue,
        "index": min(index, max(len(queue) - 1, 0)),
        "up_next": clean_list(state.get("up_next")),
        "repeat": _text(state.get("repeat"), 10),
        "shuffle": bool(state.get("shuffle")),
        "duration": _int(state.get("duration")),
        "from": _text(state.get("from"), 120),
        "from_kind": _text(state.get("from_kind"), 20),
    }
    volume = state.get("volume")
    if isinstance(volume, (int, float)) and not isinstance(volume, bool):
        out["volume"] = min(max(float(volume), 0.0), 1.0)
    return out


@dataclass
class NowPlaying:
    clock: callable = time.time
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _states: dict[str, dict] = field(default_factory=dict)
    _versions: dict[str, int] = field(default_factory=dict)

    def report(self, device: str, name: str, state: dict) -> dict:
        """Saves what [device] plays. Returns {"taken_by": <name>} once if
        another device continued it since its last report."""
        now = self.clock()
        clean = clean_state(state)
        with self._lock:
            self._versions[device] = self._versions.get(device, 0) + 1
            old = self._states.get(device, {})
            # Heard too late, it would stop music started after it.
            late = now - old.get("taken_at", now) > STILL_PLAYING_SECONDS
            taken = None if late else old.get("taken_by")
            if clean is None:
                self._states.pop(device, None)
                return {"taken_by": taken}
            self._states[device] = {"device": device, "name": name, **clean, "at": now}
            return {"taken_by": taken}

    def _live(self, s: dict, now: float) -> dict | None:
        """[s] as it is now: its position moved on if it plays; None if it
        is too old to offer or was taken."""
        if s.get("taken_by"):
            return None
        age = now - s["at"]
        playing = s["playing"] and age <= STILL_PLAYING_SECONDS
        if not playing and age > OFFER_SECONDS:
            return None
        out = {k: v for k, v in s.items() if k != "taken_by"}
        out["playing"] = playing
        if s["playing"]:
            moved = int(min(age, STILL_PLAYING_SECONDS) * 1000)
            out["position"] = s["position"] + moved
        out["age"] = int(age)
        return out

    def others(self, device: str) -> list[dict]:
        """What the other devices play (or paused not long ago), newest
        first."""
        now = self.clock()
        with self._lock:
            live = [
                x
                for d, s in self._states.items()
                if d != device and (x := self._live(s, now)) is not None
            ]
        return sorted(live, key=lambda s: s["at"], reverse=True)

    def take(self, device: str, by: str) -> dict | None:
        """[by] continues [device]'s music: its state (as it is now), and
        [device] will be told to pause if it plays. None if there's nothing
        to take."""
        now = self.clock()
        with self._lock:
            s = self._states.get(device)
            live = self._live(s, now) if s else None
            if live is None:
                return None
            if live["playing"]:
                s.update(taken_by=by, taken_at=now, playing=False)
            else:
                # Nothing to pause there: told later, it would stop what is
                # played there next.
                del self._states[device]
            self._versions[device] = self._versions.get(device, 0) + 1
            return live

    def forget(self, device: str) -> None:
        with self._lock:
            self._states.pop(device, None)
            self._versions[device] = self._versions.get(device, 0) + 1

    def version(self, device: str) -> int:
        """Goes up each time [device] reports (or is taken, or forgotten)."""
        with self._lock:
            return self._versions.get(device, 0)

    def current(self, device: str) -> dict | None:
        """What [device] plays as it is now (see [_live]), or None."""
        now = self.clock()
        with self._lock:
            s = self._states.get(device)
            return self._live(s, now) if s else None
