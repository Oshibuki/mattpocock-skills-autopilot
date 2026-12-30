"""Small shared helpers: time, atomic file writes, ids."""

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .errors import StateError


def now_utc():
    return datetime.now(timezone.utc)


def to_iso(moment=None):
    """Serialize a datetime as UTC ISO-8601 with a trailing Z."""
    moment = moment or now_utc()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(text):
    """Parse an ISO-8601 timestamp. Accepts a trailing Z or explicit offset."""
    if not isinstance(text, str):
        raise StateError("timestamp must be a string", value=text)
    normalized = text.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise StateError("invalid ISO-8601 timestamp", value=text) from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def plus_seconds(moment, seconds):
    return moment + timedelta(seconds=float(seconds))


def make_id(prefix, number, width=2):
    return f"{prefix}-{int(number):0{width}d}"


def next_id(container, key, prefix, width=2):
    """Allocate the next sequential id and advance the container's counter."""
    number = int(container.get("next_id", 1))
    container["next_id"] = number + 1
    return make_id(prefix, number, width)


def slugify(text, fallback="project"):
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return slug or fallback


def _fsync_dir(directory):
    try:
        fd = os.open(str(directory), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write_raw(path, text):
    """Write one file atomically via temp + fsync + replace; no backup side effect."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        _fsync_dir(path.parent)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _write_backup(path):
    """Atomically mirror the freshly written valid content to <name>.bak."""
    try:
        _atomic_write_raw(path.with_name(path.name + ".bak"), path.read_text(encoding="utf-8"))
    except OSError:
        pass


def atomic_write_text(path, text):
    """Write text atomically, then mirror a consistent .bak without truncation windows."""
    _atomic_write_raw(path, text)
    _write_backup(path)


def atomic_write_json(path, data):
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    atomic_write_text(path, text)


def read_json_file(path, default=None):
    """Read JSON strictly. Missing file returns default; malformed content raises StateError."""
    path = Path(path)
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, TypeError) as exc:
        raise StateError("corrupted JSON file", path=str(path), reason=str(exc)) from exc


def trim(text, limit=120):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
