# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""The library every device shares, kept on the PC (SQLite).

Each device keeps its own copy (it works without the PC) and syncs: it sends
what it changed and gets back what changed since its last sync ([rev], a
counter the store raises on every change). Merging follows the user's
choice: each song, playlist and playlist entry keeps its latest change
([updated_at], the device's clock in ms), so songs added on two devices both
stay, removed ones go, and a renamed playlist keeps the newest name.

Removing is a mark ([removed]), not a deletion, so the other devices learn
of it. "Remove from library" marks the song; deleting a download on one
device doesn't reach here at all.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS songs (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  author TEXT NOT NULL,
  duration INTEGER NOT NULL DEFAULT 0,
  thumbnail TEXT,
  lyrics TEXT,
  added_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  removed INTEGER NOT NULL DEFAULT 0,
  rev INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS playlists (
  uid TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  removed INTEGER NOT NULL DEFAULT 0,
  rev INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS entries (
  playlist TEXT NOT NULL,
  song TEXT NOT NULL,
  position REAL NOT NULL,
  updated_at INTEGER NOT NULL,
  removed INTEGER NOT NULL DEFAULT 0,
  rev INTEGER NOT NULL,
  PRIMARY KEY (playlist, song)
);
CREATE TABLE IF NOT EXISTS files (song TEXT PRIMARY KEY, path TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS songs_rev ON songs(rev);
CREATE INDEX IF NOT EXISTS playlists_rev ON playlists(rev);
CREATE INDEX IF NOT EXISTS entries_rev ON entries(rev);
"""

_SONG = ("id", "title", "author", "duration", "thumbnail", "lyrics", "added_at", "updated_at", "removed")
_PLAYLIST = ("uid", "name", "description", "created_at", "updated_at", "removed")
_ENTRY = ("playlist", "song", "position", "updated_at", "removed")


class ChangeError(ValueError):
    """A change that's missing something it needs."""


def _text(v, limit: int, *, required: bool = True) -> str | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ChangeError("missing text")
        return None
    if not isinstance(v, str):
        raise ChangeError("text expected")
    return v.strip()[:limit]


def _int(v, *, default: int | None = None) -> int:
    if v is None and default is not None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ChangeError("number expected")
    return int(v)


class LibraryStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        self._db.close()

    @property
    def rev(self) -> int:
        """The counter's value (callers hold the lock, or don't need it exact)."""
        row = self._db.execute("SELECT value FROM meta WHERE key='rev'").fetchone()
        return row[0] if row else 0

    def _next_rev(self) -> int:
        rev = self.rev + 1
        self._db.execute(
            "INSERT INTO meta(key, value) VALUES('rev', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (rev,),
        )
        return rev

    def _newer(self, table: str, where: str, args: tuple, updated_at: int) -> bool:
        row = self._db.execute(f"SELECT updated_at FROM {table} WHERE {where}", args).fetchone()
        return row is None or updated_at > row[0]

    def apply(self, changes: dict) -> None:
        """Applies a device's changes, keeping each item's latest one."""
        songs = [self._song(c) for c in changes.get("songs") or []]
        playlists = [self._playlist(c) for c in changes.get("playlists") or []]
        entries = [self._entry(c) for c in changes.get("entries") or []]
        with self._lock, self._db:
            rev = None
            for s in songs:
                if self._newer("songs", "id=?", (s["id"],), s["updated_at"]):
                    rev = rev or self._next_rev()
                    self._db.execute(
                        f"INSERT OR REPLACE INTO songs({','.join(_SONG)}, rev) "
                        f"VALUES({','.join('?' * len(_SONG))}, ?)",
                        (*(s[k] for k in _SONG), rev),
                    )
            for p in playlists:
                if self._newer("playlists", "uid=?", (p["uid"],), p["updated_at"]):
                    rev = rev or self._next_rev()
                    self._db.execute(
                        f"INSERT OR REPLACE INTO playlists({','.join(_PLAYLIST)}, rev) "
                        f"VALUES({','.join('?' * len(_PLAYLIST))}, ?)",
                        (*(p[k] for k in _PLAYLIST), rev),
                    )
            for e in entries:
                if self._newer(
                    "entries", "playlist=? AND song=?", (e["playlist"], e["song"]), e["updated_at"]
                ):
                    rev = rev or self._next_rev()
                    self._db.execute(
                        f"INSERT OR REPLACE INTO entries({','.join(_ENTRY)}, rev) "
                        f"VALUES({','.join('?' * len(_ENTRY))}, ?)",
                        (*(e[k] for k in _ENTRY), rev),
                    )

    def since(self, rev: int) -> dict:
        """Everything changed after [rev], and the current rev."""
        with self._lock:
            out = {"rev": self.rev}
            for table, cols in (("songs", _SONG), ("playlists", _PLAYLIST), ("entries", _ENTRY)):
                rows = self._db.execute(
                    f"SELECT {','.join(cols)} FROM {table} WHERE rev > ? ORDER BY rev", (rev,)
                ).fetchall()
                out[table] = [{k: (bool(r[k]) if k == "removed" else r[k]) for k in cols} for r in rows]
            return out

    # The PC's audio files.

    def set_files(self, files: dict[str, str]) -> None:
        """Where the PC keeps each song's audio (all of them: replaces)."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM files")
            self._db.executemany(
                "INSERT INTO files(song, path) VALUES(?, ?)",
                [(k, v) for k, v in files.items() if k and v],
            )

    def file_of(self, song: str) -> Path | None:
        with self._lock:
            row = self._db.execute("SELECT path FROM files WHERE song=?", (song,)).fetchone()
        if row is None:
            return None
        p = Path(row[0])
        return p if p.is_file() else None

    def songs_on_pc(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT song FROM files ORDER BY song")]

    # Checking what devices send.

    @staticmethod
    def _song(c: dict) -> dict:
        if not isinstance(c, dict):
            raise ChangeError("song expected")
        sid = _text(c.get("id"), 64)
        updated = _int(c.get("updated_at"))
        return {
            "id": sid,
            "title": _text(c.get("title"), 300) or "Unknown",
            "author": _text(c.get("author"), 300) or "Unknown",
            "duration": max(0, _int(c.get("duration"), default=0)),
            "thumbnail": _text(c.get("thumbnail"), 1000, required=False),
            "lyrics": _text(c.get("lyrics"), 200_000, required=False),
            "added_at": _int(c.get("added_at"), default=updated),
            "updated_at": updated,
            "removed": 1 if c.get("removed") else 0,
        }

    @staticmethod
    def _playlist(c: dict) -> dict:
        if not isinstance(c, dict):
            raise ChangeError("playlist expected")
        updated = _int(c.get("updated_at"))
        return {
            "uid": _text(c.get("uid"), 64),
            "name": _text(c.get("name"), 200),
            "description": _text(c.get("description"), 300, required=False),
            "created_at": _int(c.get("created_at"), default=updated),
            "updated_at": updated,
            "removed": 1 if c.get("removed") else 0,
        }

    @staticmethod
    def _entry(c: dict) -> dict:
        if not isinstance(c, dict):
            raise ChangeError("entry expected")
        pos = c.get("position")
        if isinstance(pos, bool) or not isinstance(pos, (int, float)):
            raise ChangeError("position expected")
        return {
            "playlist": _text(c.get("playlist"), 64),
            "song": _text(c.get("song"), 64),
            "position": float(pos),
            "updated_at": _int(c.get("updated_at")),
            "removed": 1 if c.get("removed") else 0,
        }
