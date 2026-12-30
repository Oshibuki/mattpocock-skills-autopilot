"""Workspace persistence: a single run lives under <project>/.amps.

Layout (created by `amps init`):

    .amps/
      state.json             execution state (phase, status, budgets, context)
      tickets.json           task graph tickets
      decisions.json         decision ledger
      human-queue.json       asynchronous human decisions
      authorizations.json    human-granted permissions (never written by agents)
      agents.json            registered agents and roles
      events.jsonl           append-only audit log
      spec.md                spec artifact
      task-graph.json        derived, human readable graph
      tickets/T-001.md       ticket cards
      evidence/tests.json    test evidence
      evidence/reviews.json  review evidence
      evidence/verification.json  run-level verification
      evidence/outputs/      raw command logs
      notes/                 free-form notes
      handoff.md             handoff document for fresh contexts
      digest.md              final run digest
      run.lock               advisory file lock held during mutations
      policy.json            optional human-owned repo policy (never written by agents)
"""

import contextlib
import errno
import fcntl
import json
import os
import time
from pathlib import Path

from . import util
from .errors import StateError

JSON_FILES = {
    "state": "state.json",
    "tickets": "tickets.json",
    "decisions": "decisions.json",
    "queue": "human-queue.json",
    "agents": "agents.json",
    "authorizations": "authorizations.json",
    "policy": "policy.json",
    "tests": "evidence/tests.json",
    "reviews": "evidence/reviews.json",
    "verification": "evidence/verification.json",
    "task_graph": "task-graph.json",
}

TEXT_FILES = {
    "spec": "spec.md",
    "handoff": "handoff.md",
    "digest": "digest.md",
}

DEFAULTS = {
    "tickets": {"schema_version": "1.0", "tickets": []},
    "decisions": {"schema_version": "1.0", "next_id": 1, "decisions": []},
    "queue": {"schema_version": "1.0", "next_id": 1, "items": []},
    "agents": {"schema_version": "1.0", "agents": []},
    "authorizations": {"schema_version": "1.0", "next_id": 1, "authorizations": []},
    "tests": {"schema_version": "1.0", "next_id": 1, "items": []},
    "reviews": {"schema_version": "1.0", "next_id": 1, "items": []},
    "verification": {"schema_version": "1.0", "next_id": 1, "items": []},
}


def _empty_defaults():
    return json.loads(json.dumps(DEFAULTS))


class Workspace:
    """File-backed run store. Mutations are expected to run inside `with ws.lock():`."""

    def __init__(self, project_root):
        self.project = Path(project_root).resolve()
        self.dir = self.project / ".amps"

    # -- paths -----------------------------------------------------------
    def path(self, name):
        if name in JSON_FILES:
            return self.dir / JSON_FILES[name]
        if name in TEXT_FILES:
            return self.dir / TEXT_FILES[name]
        raise KeyError(name)

    @property
    def events_path(self):
        return self.dir / "events.jsonl"

    @property
    def tickets_dir(self):
        return self.dir / "tickets"

    @property
    def notes_dir(self):
        return self.dir / "notes"

    @property
    def evidence_outputs_dir(self):
        return self.dir / "evidence" / "outputs"

    @property
    def worktrees_dir(self):
        return self.dir / "worktrees"

    @property
    def lock_path(self):
        return self.dir / "run.lock"

    # -- lifecycle -------------------------------------------------------
    def is_initialized(self):
        return self.path("state").exists()

    def create_layout(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tickets_dir.mkdir(parents=True, exist_ok=True)
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self.evidence_outputs_dir.mkdir(parents=True, exist_ok=True)
        for name, default in _empty_defaults().items():
            if not self.path(name).exists():
                util.atomic_write_json(self.path(name), default)
        if not self.events_path.exists():
            self.events_path.touch()

    def require_state(self):
        if not self.is_initialized():
            raise StateError(
                "run not initialized: no .amps/state.json",
                project=str(self.project),
                hint="run `amps init --goal \"...\"` first",
            )

    # -- locking ---------------------------------------------------------
    @contextlib.contextmanager
    def lock(self, timeout=15.0):
        """Exclusive advisory lock around a read-modify-write transaction."""
        self.dir.mkdir(parents=True, exist_ok=True)
        handle = open(self.lock_path, "a+", encoding="utf-8")
        deadline = time.monotonic() + timeout
        acquired = False
        try:
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN):
                        raise
                    if time.monotonic() >= deadline:
                        raise StateError("could not acquire run lock", path=str(self.lock_path)) from exc
                    time.sleep(0.02)
            yield
        finally:
            if acquired:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            handle.close()

    # -- JSON access -----------------------------------------------------
    def load(self, name):
        if name == "state":
            data = util.read_json_file(self.path("state"), None)
            if data is None:
                raise StateError("state.json is missing", project=str(self.project))
            return data
        default = _empty_defaults().get(name, {})
        data = util.read_json_file(self.path(name), None)
        if data is None:
            return default
        return data

    def save(self, name, data):
        util.atomic_write_json(self.path(name), data)

    def load_text(self, name):
        path = self.path(name)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def save_text(self, name, text):
        util.atomic_write_text(self.path(name), text)

    def state(self):
        return self.load("state")

    def save_state(self, state):
        state["updated_at"] = util.to_iso()
        self.save("state", state)

    # -- events ----------------------------------------------------------
    def event(self, event_type, **payload):
        record = {"at": util.to_iso(), "type": event_type, "data": payload}
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.events_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def read_events(self):
        if not self.events_path.exists():
            return []
        events = []
        with open(self.events_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except ValueError:
                    events.append({"at": None, "type": "corrupted_event_line", "data": {"raw": line[:200]}})
        return events
