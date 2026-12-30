"""Crash recovery and consistency repair for a workspace.

`recover` is idempotent. It fixes deterministic, safe-to-repair problems and reports
anything that needs a human or an agent to look at (never silently edits evidence).
"""

import json
from pathlib import Path

from . import task_graph, util
from .errors import StateError
from .store import DEFAULTS, JSON_FILES
from .validators.state_validator import validate_workspace


def _backup_path(path):
    return path.with_name(path.name + ".bak")


def _parse(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle), None
    except (ValueError, TypeError, OSError) as exc:
        return None, str(exc)


def _repair_json_files(ws, fixed, warnings):
    for name, relative in JSON_FILES.items():
        if name == "policy":
            continue
        path = ws.dir / relative
        backup = _backup_path(path)
        if not path.exists():
            if backup.exists():
                data, error = _parse(backup)
                if error is None:
                    util.atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                    fixed.append(f"restored missing {relative} from backup")
                    continue
                warnings.append(f"{relative} is missing and its backup is unreadable")
                if name == "state":
                    raise StateError("state.json is missing and cannot be restored", path=str(path))
                continue
            if name == "state":
                raise StateError("state.json is missing and has no backup", path=str(path))
            if name == "task_graph":
                continue
            if name in DEFAULTS:
                default = json.loads(json.dumps(DEFAULTS[name]))
            else:
                default = {"schema_version": "1.0", "agents": []}
            util.atomic_write_json(path, default)
            fixed.append(f"recreated missing {relative} with defaults")
            warnings.append(
                f"{relative} was missing without a backup and rebuilt with defaults; "
                "previous contents are lost"
            )
            continue
        data, error = _parse(path)
        if error is not None:
            backup_data, backup_error = (None, "missing")
            if backup.exists():
                backup_data, backup_error = _parse(backup)
            if backup_data is not None:
                util.atomic_write_text(path, json.dumps(backup_data, indent=2, ensure_ascii=False) + "\n")
                fixed.append(f"restored corrupted {relative} from backup")
                warnings.append(f"{relative} was corrupted ({error}); backup content may be stale")
            else:
                raise StateError(
                    "state file is corrupted and no valid backup exists",
                    path=str(path),
                    reason=error,
                )

    if not ws.events_path.exists():
        warnings.append("events.jsonl is missing; audit trail is incomplete")
    else:
        bad_lines = 0
        try:
            for line in ws.events_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                except ValueError:
                    bad_lines += 1
        except OSError as exc:
            warnings.append(f"events.jsonl is unreadable ({exc}); audit trail is incomplete")
        if bad_lines:
            warnings.append(
                f"events.jsonl has {bad_lines} corrupted line(s); audit trail is incomplete"
            )

    policy_path = ws.dir / "policy.json"
    if policy_path.exists():
        _, error = _parse(policy_path)
        if error is not None:
            warnings.append(f"policy.json is unreadable ({error}); policy rules are not applied")


def _clean_temp_files(ws, fixed):
    for path in ws.dir.rglob("*.tmp"):
        try:
            path.unlink()
            fixed.append(f"removed leftover temp file {path.relative_to(ws.dir)}")
        except OSError:
            pass


def _load_queue_blocked(ws):
    queue = ws.load("queue").get("items", [])
    open_items = [item for item in queue if item.get("status") == "OPEN"]
    blocked_ids = {item["ticket_id"] for item in open_items if item.get("ticket_id")}
    return open_items, blocked_ids


def recover(ws):
    """Repair deterministic inconsistencies. Returns a report dict."""
    fixed = []
    warnings = []

    if not ws.dir.exists():
        raise StateError("no .amps directory: nothing to recover", project=str(ws.project))

    _clean_temp_files(ws, fixed)
    _repair_json_files(ws, fixed, warnings)

    state = ws.state()
    tickets_data = ws.load("tickets")
    queue_data = ws.load("queue")
    now = util.now_utc()
    changed_tickets = False
    open_items, blocked_ticket_ids = _load_queue_blocked(ws)
    open_by_ticket = {}
    for item in open_items:
        if item.get("ticket_id"):
            open_by_ticket.setdefault(item["ticket_id"], []).append(item["id"])

    for ticket in tickets_data.get("tickets", []):
        tid = ticket["id"]
        status = ticket["status"]
        lease = ticket.get("lease")

        if status in ("IN_PROGRESS", "IN_REVIEW"):
            expired = False
            if lease is None:
                expired = True
            else:
                try:
                    expired = util.parse_iso(lease["expires_at"]) <= now
                except StateError:
                    expired = True
            if expired:
                if status == "IN_PROGRESS":
                    ticket["status"] = "READY"
                else:
                    ticket["status"] = "NEEDS_REPAIR"
                ticket["claimed_by"] = None
                ticket["lease"] = None
                ticket["updated_at"] = util.to_iso()
                changed_tickets = True
                fixed.append(f"expired lease released on {tid} ({status} -> {ticket['status']})")
                ws.event("lease_expired_recovered", ticket_id=tid, previous_status=status)

        if ticket["status"] == "BLOCKED_HUMAN" and tid not in open_by_ticket:
            ticket["status"] = "READY"
            ticket["claimed_by"] = None
            ticket["lease"] = None
            ticket["updated_at"] = util.to_iso()
            changed_tickets = True
            fixed.append(f"{tid} was BLOCKED_HUMAN with no open queue item; returned to READY")

        if tid in open_by_ticket and ticket["status"] not in ("BLOCKED_HUMAN", "PARKED", "DONE", "DROPPED"):
            ticket["status"] = "BLOCKED_HUMAN"
            ticket["claimed_by"] = None
            ticket["lease"] = None
            ticket["updated_at"] = util.to_iso()
            changed_tickets = True
            fixed.append(f"{tid} has an open human queue item but was {status}; marked BLOCKED_HUMAN")

        if ticket["status"] == "DONE":
            evidence_items = ws.load("tests").get("items", [])
            latest = None
            for item in evidence_items:
                if item.get("ticket_id") == tid:
                    latest = item
            reviews = ws.load("reviews").get("items", [])
            latest_review = None
            for item in reviews:
                if item.get("ticket_id") == tid:
                    latest_review = item
            if latest is None or latest.get("status") != "pass" or latest_review is None or latest_review.get("status") != "pass":
                warnings.append(
                    f"{tid} is DONE but its evidence chain is incomplete (missing passing test or review)"
                )

        worktree = ticket.get("worktree")
        if worktree:
            path = ws.project / worktree["path"]
            if not path.exists():
                warnings.append(
                    f"{tid} records a worktree at {worktree['path']} that no longer exists; "
                    "run `amps worktree remove --force` or `git worktree prune`"
                )

    if changed_tickets:
        ws.save("tickets", tickets_data)
    task_graph.write_task_graph(ws, tickets_data)

    graph_issues = task_graph.graph_issues(tickets_data)
    for issue in graph_issues:
        warnings.append("ticket graph: " + issue)

    if state.get("status") == "BLOCKED" and not state.get("budget", {}).get("circuit_open"):
        fixed.append("run status BLOCKED without an open circuit; left unchanged for human review")
        warnings.append("status is BLOCKED but the circuit breaker is closed")

    validation = validate_workspace(ws)
    for error in validation["errors"]:
        warnings.append("schema: " + error)

    if fixed:
        ws.event("recovered", fixed=len(fixed), warnings=len(warnings))
    return {"ok": not warnings, "fixed": fixed, "warnings": warnings}
