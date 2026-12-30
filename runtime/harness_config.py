"""Merge and unmerge harness configuration snippets (the permission layer).

Skills only teach the model the workflow. The permission boundary lives in each
harness's own configuration files: Claude settings JSON, Codex config TOML,
Cursor rule MDC, Gemini memory Markdown, OpenHands microagent. This module
applies those snippets idempotently and records enough information in
`.amps/harness-config.json` to undo exactly what it changed, leaving
pre-existing user settings untouched.

Applied targets (project-scoped unless noted):

- claude-code: <project>/.claude/settings.json
- codex:       ~/.codex/config.toml (Codex only honours the skill-description
               feature flag in the user-level config)
- cursor:      <project>/.cursor/rules/amps.mdc
- gemini:      <project>/GEMINI.md (managed marker block)
- openhands:   <project>/.openhands/microagents/amps.md
- opencode:    <project>/opencode.json (v2 permissions)
"""

import copy
import hashlib
import json
import os
import re
from pathlib import Path

from . import util
from .errors import AmpsError, ConflictError, StateError, UsageError
from .store import Workspace

HARNESSES = ("claude-code", "codex", "cursor", "gemini", "openhands", "opencode")
# Harness rules alone never provide OS-level isolation under the same UID: shell
# commands can still read .amps/trust/ or inherit human credentials. Every harness is
# therefore `restricted`; strong identity always requires the trusted launcher
# (`amps-agent`) with a signed AMPS_IDENTITY_TOKEN and OS-level trust hosting.
IDENTITY_MODE = {
    "claude-code": "restricted",
    "codex": "restricted",
    "cursor": "restricted",
    "gemini": "restricted",
    "openhands": "restricted",
    "opencode": "restricted",
}
RESTRICTED_WARNING = (
    "restricted mode: harness rules cannot enforce OS-level trust isolation; "
    "strong agent identity requires `amps-agent` and separate-OS-user trust hosting."
)
MANIFEST_REL = Path(".amps") / "harness-config.json"
BEGIN_MARKER = "<!-- AMPS:BEGIN (managed by amps harness apply; do not edit this block) -->"
END_MARKER = "<!-- AMPS:END -->"
_MISSING = object()


# -- paths and manifest ----------------------------------------------------


def repo_root():
    return Path(__file__).resolve().parent.parent


def adapter_path(*parts):
    return repo_root() / "adapters" / Path(*parts)


def normalize_harnesses(harnesses):
    if harnesses is None:
        return list(HARNESSES)
    if isinstance(harnesses, str):
        names = [part.strip() for part in harnesses.split(",") if part.strip()]
    else:
        names = [str(part).strip() for part in harnesses]
    if not names:
        raise UsageError("at least one harness is required", allowed=list(HARNESSES) + ["all"])
    if any(name in ("all", "*") for name in names):
        return list(HARNESSES)
    selected = []
    for name in names:
        if name not in HARNESSES:
            raise UsageError("unknown harness", harness=name, allowed=list(HARNESSES) + ["all"])
        if name not in selected:
            selected.append(name)
    return selected


def target_path(harness, project_root, home=None):
    project = Path(project_root).resolve()
    home = Path(home).resolve() if home is not None else Path.home()
    if harness == "claude-code":
        return project / ".claude" / "settings.json"
    if harness == "codex":
        codex_home = os.environ.get("CODEX_HOME", "").strip()
        return (Path(codex_home) if codex_home else home / ".codex") / "config.toml"
    if harness == "cursor":
        return project / ".cursor" / "rules" / "amps.mdc"
    if harness == "gemini":
        return project / "GEMINI.md"
    if harness == "openhands":
        return project / ".openhands" / "microagents" / "amps.md"
    if harness == "opencode":
        return project / "opencode.json"
    raise UsageError("unknown harness", harness=harness, allowed=list(HARNESSES))


def kind_for(harness):
    return {
        "claude-code": "json",
        "codex": "toml",
        "cursor": "copy",
        "gemini": "markdown",
        "openhands": "copy",
        "opencode": "json",
    }[harness]


def manifest_path(project_root):
    return Path(project_root).resolve() / MANIFEST_REL


def _load_manifest(project):
    path = manifest_path(project)
    data = util.read_json_file(path, None)
    if data is None:
        return {"schema_version": "1.0", "entries": []}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise StateError("invalid harness-config manifest", path=str(path))
    return data


def _entry(manifest, harness):
    for entry in manifest["entries"]:
        if entry.get("harness") == harness:
            return entry
    return None


def _set_entry(manifest, entry):
    order = {name: index for index, name in enumerate(HARNESSES)}
    entries = [item for item in manifest["entries"] if item.get("harness") != entry["harness"]]
    entries.append(entry)
    entries.sort(key=lambda item: order.get(item.get("harness"), 99))
    manifest["entries"] = entries


def _drop_entry(manifest, harness):
    manifest["entries"] = [item for item in manifest["entries"] if item.get("harness") != harness]


def _save_manifest(project, manifest, dry_run):
    if dry_run:
        return
    path = manifest_path(project)
    if not manifest["entries"]:
        _unlink_with_backup(path)
        return
    util.atomic_write_json(path, manifest)


def _unlink_with_backup(path):
    """Delete a managed file together with the sidecar backup written by util."""
    for candidate in (Path(path), Path(str(path) + ".bak")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def _prune_empty_parents(path, stop):
    """Remove empty directories between path's parent and stop (exclusive)."""
    parent = Path(path).resolve().parent
    stop = Path(stop).resolve()
    while parent != stop and stop in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            return
        parent = parent.parent


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_text(path):
    return Path(path).read_text(encoding="utf-8")


def _normalize_status(result, warnings, changed, default="restored"):
    result["changed"] = bool(changed)
    result["warnings"] = list(warnings)
    if warnings and not changed:
        result["status"] = "skipped"
    elif changed:
        result["status"] = default
    else:
        result["status"] = "unchanged"
    return result


# -- claude-code: JSON merge ----------------------------------------------


def _apply_claude(project, home, entry, dry_run):
    target = target_path("claude-code", project, home)
    snippet = util.read_json_file(adapter_path("claude-code", "settings.amps.snippet.json"))
    exists = target.exists()
    data = util.read_json_file(target, None) if exists else {}
    if not isinstance(data, dict):
        raise ConflictError("claude settings must be a JSON object", path=str(target))
    before = copy.deepcopy(data)

    if entry is not None and exists and isinstance(entry.get("data"), dict):
        original = copy.deepcopy(entry["data"])
    else:
        env_before = before.get("env", {})
        perms_before = before.get("permissions", {})
        if "env" in before and not isinstance(env_before, dict):
            raise ConflictError("claude settings 'env' must be an object", path=str(target))
        if "permissions" in before and not isinstance(perms_before, dict):
            raise ConflictError("claude settings 'permissions' must be an object", path=str(target))
        if isinstance(perms_before, dict) and "deny" in perms_before and not isinstance(perms_before["deny"], list):
            raise ConflictError("claude settings 'permissions.deny' must be a list", path=str(target))
        original = {
            "created_file": not exists,
            "env_existed": "env" in before,
            "role_existed": isinstance(env_before, dict) and "AMPS_ROLE" in env_before,
            "role_value": env_before.get("AMPS_ROLE") if isinstance(env_before, dict) else None,
            "permissions_existed": "permissions" in before,
            "deny_existed": isinstance(perms_before, dict) and "deny" in perms_before,
            "deny_added": [],
        }

    if "env" in data and not isinstance(data["env"], dict):
        raise ConflictError("claude settings 'env' must be an object", path=str(target))
    env = data.setdefault("env", {})
    env["AMPS_ROLE"] = "agent"

    if "permissions" in data and not isinstance(data["permissions"], dict):
        raise ConflictError("claude settings 'permissions' must be an object", path=str(target))
    permissions = data.setdefault("permissions", {})
    if "deny" in permissions and not isinstance(permissions["deny"], list):
        raise ConflictError("claude settings 'permissions.deny' must be a list", path=str(target))
    deny = permissions.setdefault("deny", [])
    for item in snippet.get("permissions", {}).get("deny", []):
        if item not in deny:
            deny.append(item)
            if item not in original["deny_added"]:
                original["deny_added"].append(item)

    changed = data != before
    if changed and not dry_run:
        util.atomic_write_json(target, data)
    new_entry = {
        "harness": "claude-code",
        "kind": "json",
        "target": str(target),
        "applied_at": util.to_iso(),
        "data": original,
    }
    result = {
        "harness": "claude-code",
        "kind": "json",
        "target": str(target),
        "changed": changed,
        "status": "applied" if changed else "unchanged",
        "warnings": [],
    }
    return result, new_entry


def _uninstall_claude(project, home, entry, dry_run):
    target = target_path("claude-code", project, home)
    original = entry.get("data") or {}
    result = {
        "harness": "claude-code",
        "kind": "json",
        "target": str(target),
        "changed": False,
        "status": "unchanged",
        "warnings": [],
    }
    if not target.exists():
        result["status"] = "absent"
        result["warnings"].append("settings file not found; nothing to restore")
        return result, None
    data = util.read_json_file(target, None)
    if not isinstance(data, dict):
        raise ConflictError("claude settings must be a JSON object", path=str(target))
    before = copy.deepcopy(data)
    warnings = []

    env = data.get("env")
    if isinstance(env, dict):
        current = env.get("AMPS_ROLE", _MISSING)
        if current == "agent":
            if original.get("role_existed"):
                env["AMPS_ROLE"] = original.get("role_value")
            else:
                env.pop("AMPS_ROLE", None)
            if not original.get("env_existed") and not env:
                data.pop("env", None)
        elif current is not _MISSING:
            warnings.append("env.AMPS_ROLE was changed after install; left untouched")

    permissions = data.get("permissions")
    if isinstance(permissions, dict) and isinstance(permissions.get("deny"), list):
        added = set(original.get("deny_added") or [])
        if added:
            permissions["deny"] = [item for item in permissions["deny"] if item not in added]
        if not original.get("deny_existed") and not permissions["deny"]:
            permissions.pop("deny", None)
        if not original.get("permissions_existed") and not permissions:
            data.pop("permissions", None)

    changed = data != before
    if changed and not dry_run:
        if original.get("created_file") and not data:
            _unlink_with_backup(target)
            _prune_empty_parents(target, project)
        else:
            util.atomic_write_json(target, data)
    if changed:
        result["status"] = "removed" if (original.get("created_file") and not data) else "restored"
    result["changed"] = changed
    result["warnings"] = warnings
    if warnings and not changed:
        result["status"] = "skipped"
    return result, None


# -- opencode: v2 permission array merge ---------------------------------


def _opencode_config(target):
    project = target.parent
    for relative in ("opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc"):
        conflict = project / relative
        if conflict.exists():
            raise ConflictError("OpenCode alternate config requires manual merge", path=str(conflict))
    data = util.read_json_file(target) if target.exists() else {}
    if not isinstance(data, dict) or not isinstance(data.get("permissions", []), list):
        raise ConflictError("OpenCode config must be an object with a v2 permissions array", path=str(target))
    if "permission" in data:
        raise ConflictError("OpenCode v1 permission config requires manual migration", path=str(target))
    return data


def _apply_opencode(project, home, entry, dry_run):
    target = target_path("opencode", project, home)
    data = _opencode_config(target)
    before = copy.deepcopy(data)
    original = copy.deepcopy(entry["data"]) if entry else {
        "created_file": not target.exists(),
        "permissions_existed": "permissions" in data,
        "permissions_added": [],
    }
    result = {"harness": "opencode", "kind": "json", "target": str(target),
              "changed": False, "status": "unchanged", "warnings": []}
    permissions = data.setdefault("permissions", [])
    if entry and any(rule not in permissions for rule in original["permissions_added"]):
        result["status"] = "skipped"
        result["warnings"].append("managed permissions changed after install; left untouched; review and merge manually")
        return result, entry
    snippet = util.read_json_file(adapter_path("opencode", "opencode.amps.snippet.json"))
    for rule in snippet["permissions"]:
        if rule not in permissions:
            permissions.append(rule)
            original["permissions_added"].append(rule)
    changed = data != before
    if changed and not dry_run:
        util.atomic_write_json(target, data)
    result.update(changed=changed, status="applied" if changed else "unchanged")
    return result, {"harness": "opencode", "kind": "json", "target": str(target),
                    "applied_at": util.to_iso(), "data": original}


def _uninstall_opencode(project, home, entry, dry_run):
    target = target_path("opencode", project, home)
    result = {"harness": "opencode", "kind": "json", "target": str(target),
              "changed": False, "status": "unchanged", "warnings": []}
    if not target.exists():
        result["status"] = "absent"
        return result, None
    data = _opencode_config(target)
    before = copy.deepcopy(data)
    original = entry["data"]
    permissions = data.get("permissions", [])
    for rule in original["permissions_added"]:
        if rule in permissions:
            permissions.remove(rule)
        else:
            result["warnings"].append("managed permission changed or removed after install; left untouched")
    if not original["permissions_existed"] and not permissions:
        data.pop("permissions", None)
    changed = data != before
    remove = original["created_file"] and not data
    if changed and not dry_run:
        if remove:
            _unlink_with_backup(target)
        else:
            util.atomic_write_json(target, data)
    _normalize_status(result, result["warnings"], changed, "removed" if remove else "restored")
    return result, None


# -- minimal TOML line editor (codex) -------------------------------------


_TABLE_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
_ARRAY_TABLE_RE = re.compile(r"^\s*\[\[")


def _table_name(raw):
    name = raw.strip()
    if len(name) >= 2 and name[0] == name[-1] and name[0] in ('"', "'"):
        name = name[1:-1]
    return name


def _table_range(lines, table):
    start = None
    for index, line in enumerate(lines):
        if _ARRAY_TABLE_RE.match(line):
            if start is not None:
                return start, index
            continue
        match = _TABLE_RE.match(line)
        if not match:
            continue
        if start is not None:
            return start, index
        if _table_name(match.group(1)) == table:
            start = index
    if start is not None:
        return start, len(lines)
    return None


def _find_key_line(lines, start, end, key):
    pattern = re.compile(r"^(\s*)" + re.escape(key) + r"\s*=(.*)$")
    for index in range(start + 1, end):
        if lines[index].lstrip().startswith("#"):
            continue
        match = pattern.match(lines[index])
        if match:
            return index, match
    return None, None


def _insert_line_in_table(lines, table, line_text):
    rng = _table_range(lines, table)
    if rng is None:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.append(f"[{table}]")
        lines.append(line_text)
        return True
    start, end = rng
    insert_at = end
    while insert_at > start + 1 and lines[insert_at - 1].strip() == "":
        insert_at -= 1
    lines.insert(insert_at, line_text)
    return False


def _join_lines(lines):
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def _toml_ensure_scalar(text, table, key, value_repr):
    lines = text.splitlines()
    edit = {"table": table, "key": key, "original_line": None, "table_created": False}
    rng = _table_range(lines, table)
    if rng is not None:
        start, end = rng
        index, match = _find_key_line(lines, start, end, key)
        if index is not None:
            edit["original_line"] = lines[index]
            lines[index] = f"{match.group(1)}{key} = {value_repr}"
            return _join_lines(lines), edit
        created = _insert_line_in_table(lines, table, f"{key} = {value_repr}")
        edit["table_created"] = created
        return _join_lines(lines), edit
    created = _insert_line_in_table(lines, table, f"{key} = {value_repr}")
    edit["table_created"] = created
    return _join_lines(lines), edit


def _split_inline_members(body):
    parts = []
    buffer = []
    quote = None
    escape = False
    for char in body:
        if escape:
            buffer.append(char)
            escape = False
            continue
        if quote:
            if char == "\\" and quote == '"':
                buffer.append(char)
                escape = True
            elif char == quote:
                buffer.append(char)
                quote = None
            else:
                buffer.append(char)
            continue
        if char in ('"', "'"):
            quote = char
            buffer.append(char)
        elif char == ",":
            parts.append("".join(buffer).strip())
            buffer = []
        else:
            buffer.append(char)
    tail = "".join(buffer).strip()
    if tail:
        parts.append(tail)
    return [part for part in parts if part]


def _toml_ensure_inline_member(text, table, key, member, value_repr):
    lines = text.splitlines()
    subtable = f"{table}.{key}"
    if _table_range(lines, subtable) is not None:
        return _toml_ensure_scalar(text, subtable, member, value_repr)

    edit = {"table": table, "key": key, "original_line": None, "table_created": False, "member": member}
    rng = _table_range(lines, table)
    target_line = f"{key} = {{ {member} = {value_repr} }}"
    if rng is not None:
        start, end = rng
        index, _ = _find_key_line(lines, start, end, key)
        if index is not None:
            line = lines[index]
            match = re.match(
                r"^(\s*)" + re.escape(key) + r"\s*=\s*\{(.*)\}\s*(#.*)?$",
                line,
            )
            if not match:
                raise ConflictError(
                    f"existing {table}.{key} is not a single-line inline table; merge it manually",
                    table=table,
                    key=key,
                )
            indent, body, comment = match.group(1), match.group(2), match.group(3)
            parts = _split_inline_members(body)
            replaced = False
            new_parts = []
            for part in parts:
                part_match = re.match(r"^\s*" + re.escape(member) + r"\s*=", part)
                if part_match:
                    new_parts.append(f"{member} = {value_repr}")
                    replaced = True
                else:
                    new_parts.append(part)
            if not replaced:
                new_parts.append(f"{member} = {value_repr}")
            edit["original_line"] = line
            suffix = f" {comment}" if comment else ""
            lines[index] = f"{indent}{key} = {{ {', '.join(new_parts)} }}{suffix}"
            return _join_lines(lines), edit
        created = _insert_line_in_table(lines, table, target_line)
        edit["table_created"] = created
        return _join_lines(lines), edit
    created = _insert_line_in_table(lines, table, target_line)
    edit["table_created"] = created
    return _join_lines(lines), edit


def _validate_toml(text, path):
    try:
        import tomllib
    except ImportError:
        # Older Python versions have no standard-library TOML parser. Check
        # table headers before the line editor can mistake them for root keys.
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("[") and not (
                _TABLE_RE.match(line) or re.match(r"^\s*\[\[.+\]\]\s*(?:#.*)?$", line)
            ):
                raise StateError("refusing to write invalid TOML table header", path=str(path))
        return
    try:
        tomllib.loads(text)
    except Exception as exc:  # noqa: BLE001 - tomllib raises TOMLDecodeError (3.11+) or ValueError
        raise StateError("refusing to write invalid TOML", path=str(path), reason=str(exc)) from exc


# -- codex: TOML merge ----------------------------------------------------


def _apply_codex(project, home, entry, dry_run):
    target = target_path("codex", project, home)
    exists = target.exists()
    existing_text = _read_text(target) if exists else ""
    if entry is not None and exists and isinstance(entry.get("data"), dict):
        data = copy.deepcopy(entry["data"])
        first_apply = False
    else:
        data = {"created_file": not exists, "edits": []}
        first_apply = True

    text, scalar_edit = _toml_ensure_scalar(existing_text, "features", "omit_skill_descriptions", "false")
    text, inline_edit = _toml_ensure_inline_member(
        text, "shell_environment_policy", "set", "AMPS_ROLE", '"agent"'
    )
    if first_apply or not data.get("edits"):
        data["edits"] = [scalar_edit, inline_edit]
    changed = text != existing_text
    _validate_toml(text, target)
    if changed and not dry_run:
        util.atomic_write_text(target, text)
    new_entry = {
        "harness": "codex",
        "kind": "toml",
        "target": str(target),
        "applied_at": util.to_iso(),
        "data": data,
    }
    result = {
        "harness": "codex",
        "kind": "toml",
        "target": str(target),
        "changed": changed,
        "status": "applied" if changed else "unchanged",
        "warnings": [],
    }
    return result, new_entry


def _uninstall_codex(project, home, entry, dry_run):
    target = target_path("codex", project, home)
    data = entry.get("data") or {}
    result = {
        "harness": "codex",
        "kind": "toml",
        "target": str(target),
        "changed": False,
        "status": "unchanged",
        "warnings": [],
    }
    if not target.exists():
        result["status"] = "absent"
        result["warnings"].append("config file not found; nothing to restore")
        return result, None
    original_text = _read_text(target)
    lines = original_text.splitlines()
    warnings = []
    touched = False
    for edit in reversed(data.get("edits") or []):
        table = edit.get("table")
        key = edit.get("key")
        original_line = edit.get("original_line")
        rng = _table_range(lines, table)
        if rng is None:
            warnings.append(f"table [{table}] not found; skipped {key}")
            continue
        start, end = rng
        index, _ = _find_key_line(lines, start, end, key)
        if original_line is not None:
            if index is None:
                warnings.append(f"{table}.{key} is missing; original value not restored")
                continue
            lines[index] = original_line
            touched = True
        else:
            if index is not None:
                del lines[index]
                touched = True
            if edit.get("table_created"):
                rng_after = _table_range(lines, table)
                if rng_after is not None:
                    start_after, end_after = rng_after
                    body = [
                        line
                        for line in lines[start_after + 1:end_after]
                        if line.strip() and not line.lstrip().startswith("#")
                    ]
                    if not body:
                        del lines[start_after]
                        if start_after > 0 and lines[start_after - 1].strip() == "":
                            del lines[start_after - 1]
                        touched = True
    new_text = _join_lines(lines)
    if not new_text.strip():
        new_text = ""
    changed = new_text != original_text
    if changed:
        if data.get("created_file") and not new_text:
            if not dry_run:
                _unlink_with_backup(target)
                _prune_empty_parents(target, home if home is not None else Path.home())
            result["status"] = "removed"
        else:
            if new_text:
                _validate_toml(new_text, target)
            if not dry_run:
                util.atomic_write_text(target, new_text)
            result["status"] = "restored"
    elif touched and not changed:
        result["status"] = "unchanged"
    result["changed"] = changed
    result["warnings"] = warnings
    if warnings and not changed:
        result["status"] = "skipped"
    return result, None


# -- cursor / openhands: whole-file copy ----------------------------------


def _apply_copy(harness, source, project, home, entry, dry_run):
    target = target_path(harness, project, home)
    content = source.read_text(encoding="utf-8")
    exists = target.exists()
    existing_text = _read_text(target) if exists else None
    if entry is not None and exists and isinstance(entry.get("data"), dict):
        data = copy.deepcopy(entry["data"])
    else:
        data = {"created_file": not exists, "original": existing_text}
    data["installed_sha256"] = _sha256(content)
    changed = existing_text != content
    if changed and not dry_run:
        util.atomic_write_text(target, content)
    new_entry = {
        "harness": harness,
        "kind": "copy",
        "target": str(target),
        "applied_at": util.to_iso(),
        "data": data,
    }
    result = {
        "harness": harness,
        "kind": "copy",
        "target": str(target),
        "changed": changed,
        "status": "applied" if changed else "unchanged",
        "warnings": [],
    }
    return result, new_entry


def _uninstall_copy(harness, project, home, entry, dry_run):
    target = target_path(harness, project, home)
    data = entry.get("data") or {}
    result = {
        "harness": harness,
        "kind": "copy",
        "target": str(target),
        "changed": False,
        "status": "unchanged",
        "warnings": [],
    }
    if not target.exists():
        result["status"] = "absent"
        result["warnings"].append("target file not found; nothing to remove")
        return result, None
    current = _read_text(target)
    if _sha256(current) != data.get("installed_sha256"):
        result["status"] = "skipped"
        result["warnings"].append("file was modified after install; left in place")
        return result, entry
    if data.get("created_file"):
        if not dry_run:
            _unlink_with_backup(target)
            _prune_empty_parents(target, project)
        result["changed"] = True
        result["status"] = "removed"
        return result, None
    original = data.get("original")
    if original is not None and original != current:
        if not dry_run:
            util.atomic_write_text(target, original)
        result["changed"] = True
        result["status"] = "restored"
    return result, None


# -- gemini: marker block inside GEMINI.md --------------------------------


def _replace_block(text, block):
    start = text.find(BEGIN_MARKER)
    if start == -1:
        return None
    end = text.find(END_MARKER, start)
    if end == -1:
        return None
    return text[:start] + block + text[end + len(END_MARKER):]


def _apply_gemini(project, home, entry, dry_run):
    target = target_path("gemini", project, home)
    fragment = adapter_path("gemini", "GEMINI.fragment.md").read_text(encoding="utf-8").rstrip("\n")
    block = f"{BEGIN_MARKER}\n{fragment}\n{END_MARKER}"
    exists = target.exists()
    original_text = _read_text(target) if exists else ""
    if entry is not None and exists and isinstance(entry.get("data"), dict):
        data = copy.deepcopy(entry["data"])
    else:
        data = {"created_file": not exists, "original_text": original_text if exists else None}
    replaced = _replace_block(original_text, block) if exists else None
    if replaced is not None:
        new_text = replaced
    elif exists:
        base = original_text.rstrip("\n")
        new_text = (base + "\n\n" + block + "\n") if base.strip() else (block + "\n")
    else:
        new_text = block + "\n"
    changed = new_text != original_text
    if changed and not dry_run:
        util.atomic_write_text(target, new_text)
    new_entry = {
        "harness": "gemini",
        "kind": "markdown",
        "target": str(target),
        "applied_at": util.to_iso(),
        "data": data,
    }
    result = {
        "harness": "gemini",
        "kind": "markdown",
        "target": str(target),
        "changed": changed,
        "status": "applied" if changed else "unchanged",
        "warnings": [],
    }
    return result, new_entry


def _uninstall_gemini(project, home, entry, dry_run):
    target = target_path("gemini", project, home)
    data = entry.get("data") or {}
    result = {
        "harness": "gemini",
        "kind": "markdown",
        "target": str(target),
        "changed": False,
        "status": "unchanged",
        "warnings": [],
    }
    if not target.exists():
        result["status"] = "absent"
        result["warnings"].append("GEMINI.md not found; nothing to remove")
        return result, None
    text = _read_text(target)
    start = text.find(BEGIN_MARKER)
    end = text.find(END_MARKER, start) if start != -1 else -1
    if start == -1 or end == -1:
        result["status"] = "skipped"
        result["warnings"].append("AMPS block not found; left file in place")
        return result, None
    before = text[:start].rstrip("\n")
    after = text[end + len(END_MARKER):].lstrip("\n")
    if before and after:
        remaining = before + "\n\n" + after
    elif before:
        remaining = before + "\n"
    elif after:
        remaining = after
    else:
        remaining = ""
    original = data.get("original_text")
    if original is not None and remaining.strip() == original.strip():
        new_text = original
    else:
        new_text = remaining
    changed = new_text != text
    if data.get("created_file") and not new_text.strip():
        if not dry_run:
            _unlink_with_backup(target)
            _prune_empty_parents(target, project)
        result["status"] = "removed"
    elif changed:
        if not dry_run:
            util.atomic_write_text(target, new_text)
        result["status"] = "restored"
    result["changed"] = changed
    return result, None


# -- dispatch -------------------------------------------------------------


def _apply_one(harness, project, home, entry, dry_run):
    if harness == "opencode":
        return _apply_opencode(project, home, entry, dry_run)
    if harness == "claude-code":
        return _apply_claude(project, home, entry, dry_run)
    if harness == "codex":
        return _apply_codex(project, home, entry, dry_run)
    if harness == "cursor":
        return _apply_copy("cursor", adapter_path("cursor", "amps.mdc"), project, home, entry, dry_run)
    if harness == "gemini":
        return _apply_gemini(project, home, entry, dry_run)
    if harness == "openhands":
        return _apply_copy(
            "openhands", adapter_path("openhands", "microagent.amps.md"), project, home, entry, dry_run
        )
    raise UsageError("unknown harness", harness=harness, allowed=list(HARNESSES))


def _uninstall_one(harness, project, home, entry, dry_run):
    if harness == "opencode":
        return _uninstall_opencode(project, home, entry, dry_run)
    if harness == "claude-code":
        return _uninstall_claude(project, home, entry, dry_run)
    if harness == "codex":
        return _uninstall_codex(project, home, entry, dry_run)
    if harness in ("cursor", "openhands"):
        return _uninstall_copy(harness, project, home, entry, dry_run)
    if harness == "gemini":
        return _uninstall_gemini(project, home, entry, dry_run)
    raise UsageError("unknown harness", harness=harness, allowed=list(HARNESSES))


def _collect(action, project, names, reports, dry_run):
    warnings = []
    for report in reports:
        for warning in report.get("warnings") or []:
            warnings.append(f"{report['harness']}: {warning}")
        if IDENTITY_MODE.get(report["harness"]) == "restricted":
            warnings.append(f"{report['harness']}: {RESTRICTED_WARNING}")
    public_results = []
    for report in reports:
        item = {key: value for key, value in report.items() if key != "warnings"}
        item["warnings"] = list(report.get("warnings") or [])
        mode = IDENTITY_MODE.get(report["harness"], "restricted")
        item["identity_mode"] = mode
        item["restricted"] = mode == "restricted"
        item["strong_identity"] = False
        if item["restricted"] and RESTRICTED_WARNING not in item["warnings"]:
            item["warnings"].append(RESTRICTED_WARNING)
        public_results.append(item)
    return {
        "action": action,
        "project": str(project),
        "dry_run": bool(dry_run),
        "results": public_results,
        "changed": [report["harness"] for report in reports if report.get("changed")],
        "warnings": warnings,
    }


def _apply_all(project, names, home, dry_run):
    manifest = _load_manifest(project)
    reports = []
    for harness in names:
        entry = _entry(manifest, harness)
        report, new_entry = _apply_one(harness, project, home, entry, dry_run)
        reports.append(report)
        if new_entry is not None:
            _set_entry(manifest, new_entry)
            _save_manifest(project, manifest, dry_run)
    return _collect("apply", project, names, reports, dry_run)


def _uninstall_all(project, names, home, dry_run):
    manifest = _load_manifest(project)
    reports = []
    for harness in names:
        entry = _entry(manifest, harness)
        if entry is None:
            reports.append(
                {
                    "harness": harness,
                    "kind": kind_for(harness),
                    "target": str(target_path(harness, project, home)),
                    "changed": False,
                    "status": "not_installed",
                    "warnings": [],
                }
            )
            continue
        report, new_entry = _uninstall_one(harness, project, home, entry, dry_run)
        reports.append(report)
        if new_entry is None:
            _drop_entry(manifest, harness)
            _save_manifest(project, manifest, dry_run)
        elif new_entry is not entry:
            _set_entry(manifest, new_entry)
            _save_manifest(project, manifest, dry_run)
    return _collect("uninstall", project, names, reports, dry_run)


def apply_config(project_root, harnesses=None, home=None, dry_run=False):
    """Merge the permission snippets for the selected harnesses (idempotent)."""
    project = Path(project_root).resolve()
    names = normalize_harnesses(harnesses)
    if dry_run:
        return _apply_all(project, names, home, True)
    with Workspace(project).lock():
        return _apply_all(project, names, home, False)


def _cleanup_empty_state_dir(project):
    """Remove .amps/ after the last harness config is removed, unless a run exists."""
    amps_dir = project / ".amps"
    if not amps_dir.is_dir() or (amps_dir / "state.json").exists():
        return
    try:
        names = {entry.name for entry in amps_dir.iterdir()}
    except OSError:
        return
    if not names:
        try:
            amps_dir.rmdir()
        except OSError:
            pass
        return
    if names <= {"run.lock"}:
        try:
            (amps_dir / "run.lock").unlink()
        except OSError:
            pass
        try:
            amps_dir.rmdir()
        except OSError:
            pass


def uninstall_config(project_root, harnesses=None, home=None, dry_run=False):
    """Undo only the changes recorded by a previous apply_config call."""
    project = Path(project_root).resolve()
    names = normalize_harnesses(harnesses)
    if dry_run:
        return _uninstall_all(project, names, home, True)
    with Workspace(project).lock():
        result = _uninstall_all(project, names, home, False)
    if not manifest_path(project).exists():
        _cleanup_empty_state_dir(project)
    return result


def status_config(project_root, harnesses=None, home=None):
    """Report which harness configs are tracked in the manifest and present on disk."""
    project = Path(project_root).resolve()
    names = normalize_harnesses(harnesses)
    manifest = _load_manifest(project)
    reports = []
    for harness in names:
        entry = _entry(manifest, harness)
        target = target_path(harness, project, home)
        mode = IDENTITY_MODE.get(harness, "restricted")
        reports.append(
            {
                "harness": harness,
                "kind": kind_for(harness),
                "target": str(target),
                "tracked": entry is not None,
                "target_exists": target.exists(),
                "installed": entry is not None and target.exists(),
                "identity_mode": mode,
                "restricted": mode == "restricted",
                "strong_identity": False,
            }
        )
    return {
        "action": "status",
        "project": str(project),
        "dry_run": False,
        "results": reports,
        "changed": [],
        "warnings": [],
    }


# -- module CLI (used by scripts/install.sh and direct execution) ---------


def format_report(report):
    lines = []
    prefix = "[dry-run] " if report.get("dry_run") else ""
    lines.append(f"{prefix}harness config {report['action']}: {report['project']}")
    for item in report["results"]:
        status = item.get("status") or ("installed" if item.get("installed") else "not installed")
        mode = f" [{item.get('identity_mode', 'restricted')}]" if item.get("restricted") else ""
        lines.append(f"  {item['harness']}: {status}{mode} ({item['target']})")
    for warning in report.get("warnings") or []:
        lines.append(f"  warning: {warning}")
    return "\n".join(lines)


def main(argv=None):
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="python3 -m runtime.harness_config",
        description="Merge or unmerge AMPS harness permission configs",
    )
    parser.add_argument("action", choices=["apply", "uninstall", "status"])
    parser.add_argument("--harness", default="all", help="harness name, comma list, or 'all' (default: all)")
    parser.add_argument("--project", default=".", help="project root (default: cwd)")
    parser.add_argument("--dry-run", action="store_true", help="report planned changes without writing")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    try:
        if args.action == "apply":
            result = apply_config(args.project, args.harness, dry_run=args.dry_run)
        elif args.action == "uninstall":
            result = uninstall_config(args.project, args.harness, dry_run=args.dry_run)
        else:
            result = status_config(args.project, args.harness)
    except AmpsError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": exc.to_dict()}, ensure_ascii=False, indent=2))
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
            for key, value in exc.details.items():
                print(f"  {key}: {value}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"ok": True, "data": result}, ensure_ascii=False, indent=2, default=str))
    else:
        print(format_report(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
