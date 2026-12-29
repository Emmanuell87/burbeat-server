# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""One QuickJS that stays open, for yt-dlp.

yt-dlp needs a JavaScript runtime. It opens one for each song and gives it
the same 3 MB script: Deno, 97 MB, takes about a second to read it; QuickJS,
2 MB, twelve or more. Here QuickJS reads it once and stays, and a song takes
milliseconds. What it got from the script is kept on disk too, for the next
start.

The work itself is yt-dlp's own solver (yt-dlp-ejs), untouched. If any of
this stops fitting a newer yt-dlp, yt-dlp goes on with what it has.
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# Reading a new player on a slow PC takes its time.
TIMEOUT = 120
# Players kept (YouTube serves two or three at once while it changes them).
KEPT = 3

# Not used for this long it closes (it takes 90 MB): opening it again, with
# the player kept, is under a second.
IDLE = 10 * 60

# Around the solver: a line in, a line out. The solver builds the player's
# functions again for every request; the same code gives the ones it made.
_LOOP = r"""
if (typeof structuredClone !== "function") {
  globalThis.structuredClone = (x) => JSON.parse(JSON.stringify(x));
}
const _Function = Function;
const _made = new Map();
globalThis.Function = function (...parts) {
  if (parts.length !== 2 || parts[0] !== "_result") return _Function(...parts);
  const code = parts[1];
  return (result) => {
    if (!_made.has(code)) {
      const made = {};
      _Function("_result", code)(made);
      if (_made.size >= KEPT) _made.delete(_made.keys().next().value);
      _made.set(code, made);
    }
    Object.assign(result, _made.get(code));
  };
};
const _players = new Map();
for (;;) {
  const line = std.in.getline();
  if (line === null) break;
  let answer;
  try {
    const { key, player, preprocessed, requests } = JSON.parse(line);
    if (preprocessed) _players.set(key, preprocessed);
    const known = _players.get(key);
    if (!known && !player) {
      answer = { type: "unknown" };
    } else {
      answer = jsc.default(
        known
          ? { type: "preprocessed", preprocessed_player: known, requests }
          : { type: "player", player, requests, output_preprocessed: true },
      );
      if (answer.preprocessed_player) {
        _players.set(key, answer.preprocessed_player);
      }
      while (_players.size > KEPT) _players.delete(_players.keys().next().value);
    }
  } catch (e) {
    answer = { type: "error", error: `${e}` };
  }
  std.out.puts(JSON.stringify(answer) + "\n");
  std.out.flush();
}
"""


class SolverError(Exception):
    pass


class _Closed(SolverError):
    pass


class Solver:
    """The open QuickJS. One request at a time; opened again if it dies."""

    def __init__(self, command: list[str], folder: Path) -> None:
        """[command] runs a script file with QuickJS's `std` in reach."""
        self.command = command
        self.folder = folder
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()
        self._code = ""
        self._has: set[str] = set()  # the players this process has read
        self._used = 0.0

    def solve(self, code: tuple[str, str], key: str, requests: list, player) -> list:
        """The answers to [requests] with the player [key]. [player] fetches
        its text: only called for one never seen. [code]: the solver's two
        scripts."""
        try:
            return self._solve(code, key, requests, player)
        except _Closed:  # it had died, or did now: once more
            return self._solve(code, key, requests, player)

    def _solve(self, code: tuple[str, str], key: str, requests: list, player) -> list:
        with self._lock:
            self._used = time.monotonic()
            self._open(code)
            data = {"key": key, "requests": requests}
            if key not in self._has:
                if saved := self._saved(key):
                    data["preprocessed"] = saved
                else:
                    data["player"] = player()
            answer = self._ask(data)
            if answer.get("type") != "result" and "preprocessed" in data:
                # What was kept doesn't serve: the player itself, then.
                self._file(key).unlink(missing_ok=True)
                self._close()
                self._open(code)
                answer = self._ask({"key": key, "requests": requests, "player": player()})
            if answer.get("type") != "result":
                raise SolverError(str(answer.get("error"))[:300])
            self._has.add(key)
            if made := answer.get("preprocessed_player"):
                logger.info("a new player in %.1f s: %s", time.monotonic() - self._used, key)
                self._save(key, made)
            return answer["responses"]

    def last(self) -> str | None:
        """The player used last, of those kept."""
        try:
            newest = max(self.folder.glob("*.json"), key=lambda f: f.stat().st_mtime)
            return json.loads(newest.read_text("utf-8"))["key"]
        except (ValueError, OSError, KeyError, TypeError):
            return None

    def _close_unused(self, process: subprocess.Popen) -> None:
        while process.poll() is None:
            time.sleep(max(0.05, IDLE / 10))
            with self._lock:
                idle = time.monotonic() - self._used > IDLE
                if idle and self._process is process:
                    self._close()

    def close(self) -> None:
        with self._lock:
            self._close()

    # ── The process ──────────────────────────────────────────────────────

    def _open(self, code: tuple[str, str]) -> None:
        lib, core = code
        script = (
            f"const KEPT = {KEPT};\n{lib}\n"
            "function require(name) { const r = (lib?.lib ?? lib)[name];"
            " if (!r) throw `Missing library: ${name}`; return r; }\n"
            f"{core}\n{_LOOP}"
        )
        alive = self._process is not None and self._process.poll() is None
        if alive and script == self._code:
            return
        self._close()
        file = Path(tempfile.gettempdir()) / f"burbeat-solver-{id(self)}.js"
        file.write_text(script, "utf-8")
        self._process = subprocess.Popen(
            [*self.command, str(file)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._script_file, self._code, self._has = file, script, set()
        self._answers = queue.Queue()
        threading.Thread(
            target=self._listen, args=(self._process, self._answers), daemon=True
        ).start()
        threading.Thread(
            target=self._close_unused, args=(self._process,), daemon=True
        ).start()

    @staticmethod
    def _listen(process: subprocess.Popen, answers: queue.Queue) -> None:
        with process.stdout:
            for line in process.stdout:
                answers.put(line)
        answers.put(None)

    def _ask(self, data: dict) -> dict:
        try:
            self._process.stdin.write(json.dumps(data).encode() + b"\n")
            self._process.stdin.flush()
            line = self._answers.get(timeout=TIMEOUT)
        except queue.Empty as exc:
            self._close()
            raise SolverError("QuickJS didn't answer in time") from exc
        except OSError as exc:
            self._close()
            raise _Closed(f"QuickJS closed: {exc!r}") from exc
        if line is None:
            self._close()
            raise _Closed("QuickJS closed")
        return json.loads(line)

    def _close(self) -> None:
        if self._process is None:
            return
        self._process.kill()
        self._process.wait()
        self._process.stdin.close()
        self._process = None
        self._script_file.unlink(missing_ok=True)

    # ── What it got from each player ─────────────────────────────────────

    def _file(self, key: str) -> Path:
        return self.folder / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"

    def _saved(self, key: str) -> str | None:
        try:
            kept = json.loads(self._file(key).read_text("utf-8"))
            return kept["preprocessed"] if kept["key"] == key else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _save(self, key: str, made: str) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            new = self._file(key).with_suffix(".new")
            new.write_text(json.dumps({"key": key, "preprocessed": made}), "utf-8")
            new.replace(self._file(key))
            files = sorted(self.folder.glob("*.json"), key=lambda f: f.stat().st_mtime)
            for old in files[:-KEPT]:
                old.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("YouTube's player wasn't kept: %s", exc)
