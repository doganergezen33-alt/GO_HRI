"""
Wrapper around the KataGo analysis engine.

KataGo is started once as a subprocess:
    katago analysis -config <analysis.cfg> -model <model.bin.gz>
Queries are written to its stdin as JSON lines and answers are read from
its stdout. See:
https://github.com/lightvector/KataGo/blob/master/docs/Analysis_Engine.md
"""

import glob
import itertools
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from collections import deque


class KataGoError(Exception):
    pass


def find_katago(path, katago_dir):
    """The given executable, else katago(.exe) in katago_dir, else the PATH."""
    if path and os.path.isfile(path):
        return path
    for name in ("katago.exe", "katago"):
        candidate = os.path.join(katago_dir, name)
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("katago")


def find_model(path, katago_dir):
    """The given model, else the first *.bin.gz / *.txt.gz in katago_dir."""
    if path and os.path.isfile(path):
        return path
    candidates = sorted(glob.glob(os.path.join(katago_dir, "*.bin.gz")) +
                        glob.glob(os.path.join(katago_dir, "*.txt.gz")))
    return candidates[0] if candidates else None


def _log(message):
    print(f"[KataGo] {message}", file=sys.stderr, flush=True)


class KataGoEngine:
    READY_TEXT = "ready to begin handling requests"

    def __init__(self, katago_path, model_path, config_path, extra_args=None):
        for label, path in (("KataGo executable", katago_path),
                            ("KataGo model", model_path),
                            ("KataGo config", config_path)):
            if not path or not os.path.isfile(path):
                raise KataGoError(f"{label} not found: {path}")

        command = [os.path.abspath(katago_path), "analysis",
                   "-config", os.path.abspath(config_path),
                   "-model", os.path.abspath(model_path)]
        command += list(extra_args or [])
        _log("Starting: " + " ".join(command))

        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                # KataGo writes its log folder next to the config file.
                cwd=os.path.dirname(os.path.abspath(config_path)),
            )
        except OSError as e:
            raise KataGoError(f"Could not start KataGo: {e}")

        self._ids = itertools.count(1)
        self._pending = {}                 # query id -> queue.Queue of responses
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._stderr_tail = deque(maxlen=30)
        self.ready = threading.Event()
        self.dead = threading.Event()

        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    # ------------------------------------------------------------------
    # Background readers
    # ------------------------------------------------------------------
    def _read_stdout(self):
        for line in self._process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                # Some KataGo builds print plain text on stdout; ignore it.
                continue
            if "warning" in data and "error" not in data and "moveInfos" not in data:
                _log(f"Warning: {data.get('warning')} (field: {data.get('field')})")
                continue
            with self._lock:
                target = self._pending.get(data.get("id"))
            if target is not None:
                target.put(data)
            elif "error" in data:
                _log(f"Error: {data['error']}")
        self._on_exit()

    def _read_stderr(self):
        for line in self._process.stderr:
            line = line.rstrip()
            if not line:
                continue
            self._stderr_tail.append(line)
            if not self.ready.is_set():
                _log(line)               # show the start-up log (model loading, GPU tuning...)
                if self.READY_TEXT in line:
                    self.ready.set()
            elif "error" in line.lower() or "what()" in line:
                _log(line)

    def _on_exit(self):
        self.dead.set()
        self.ready.set()                 # wake up anybody waiting for start-up
        message = {"error": "KataGo process exited. Last log lines:\n" +
                            "\n".join(self._stderr_tail)}
        with self._lock:
            for q in self._pending.values():
                q.put(message)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def wait_until_ready(self, timeout=None):
        """Block until KataGo has loaded its model. Returns True if it is
        running. The first start with a GPU build can take a few minutes
        because KataGo tunes itself."""
        self.ready.wait(timeout)
        return self.ready.is_set() and not self.dead.is_set()

    def query(self, request, timeout=600.0):
        """Send one analysis request and return the final response
        (a dict with 'moveInfos' and 'rootInfo')."""
        if self.dead.is_set():
            raise KataGoError("KataGo is not running")
        request = dict(request)
        query_id = f"q{next(self._ids)}"
        request["id"] = query_id
        answer_queue = queue.Queue()
        with self._lock:
            self._pending[query_id] = answer_queue
        try:
            with self._write_lock:
                self._process.stdin.write(json.dumps(request) + "\n")
                self._process.stdin.flush()
            while True:
                try:
                    data = answer_queue.get(timeout=timeout)
                except queue.Empty:
                    raise KataGoError(f"KataGo did not answer within {timeout:.0f} s")
                if "error" in data:
                    raise KataGoError(data["error"])
                if not data.get("isDuringSearch", False):
                    return data
        except (BrokenPipeError, OSError) as e:
            raise KataGoError(f"Lost connection to KataGo: {e}")
        finally:
            with self._lock:
                self._pending.pop(query_id, None)

    def analyze(self, board_size, initial_stones, moves, initial_player,
                rules="japanese", komi=6.5, max_visits=None):
        """Analyse the position reached after `moves`.

        initial_stones: list of ["B"|"W", "D4"]
        moves:          list of ["B"|"W", "D4" or "pass"]
        initial_player: "B" or "W", the player to move before `moves`
        """
        request = {
            "rules": rules,
            "komi": komi,
            "boardXSize": board_size,
            "boardYSize": board_size,
            "initialStones": initial_stones,
            "initialPlayer": initial_player,
            "moves": moves,
            "includePolicy": False,
        }
        if max_visits:
            request["maxVisits"] = int(max_visits)
        return self.query(request)

    def close(self):
        try:
            if self._process.poll() is None:
                self._process.stdin.close()
                self._process.terminate()
                self._process.wait(timeout=5)
        except Exception:
            try:
                self._process.kill()
            except Exception:
                pass
