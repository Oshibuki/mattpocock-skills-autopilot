"""Evidence store and independent review.

Completion depends on recorded evidence (command, exit code, raw output), never on
an agent's self-report. Reviews require a different agent with a review role.
"""

from . import agents, budget, human_queue, identity, util, version
from .errors import (
    ConflictError,
    GateError,
    NotFoundError,
    PermissionError_,
    UsageError,
)

FILE_FOR_KIND = {"test": "tests", "review": "reviews", "verification": "verification"}
PREFIX_FOR_KIND = {"test": "E", "review": "R", "verification": "V"}


def _items(ws, kind):
    return ws.load(FILE_FOR_KIND[kind]).get("items", [])


def _append(ws, kind, fields):
    name = FILE_FOR_KIND[kind]
    data = ws.load(name)
    item_id = util.next_id(data, "next_id", PREFIX_FOR_KIND[kind], width=2)
    item = {
        "id": item_id,
        "kind": kind,
        "ticket_id": fields.get("ticket_id"),
        "actor": fields["actor"],
        "status": fields["status"],
        "command": fields.get("command"),
        "exit_code": fields.get("exit_code"),
        "output_path": None,
        "summary": fields.get("summary", ""),
        "created_at": util.to_iso(),
        "epoch": fields.get("epoch"),
        "evidence_type": fields.get("evidence_type", "reported"),
        "submission_eligible": bool(fields.get("submission_eligible", False)),
        "signature": fields.get("signature"),
        "version": fields.get("version"),
        "started_at": fields.get("started_at"),
        "finished_at": fields.get("finished_at"),
        "duration_ms": fields.get("duration_ms"),
        "stdout_hash": fields.get("stdout_hash"),
        "stderr_hash": fields.get("stderr_hash"),
        "gate_action": fields.get("gate_action"),
    }
    output = fields.get("output")
    if output:
        outputs_dir = ws.evidence_outputs_dir
        outputs_dir.mkdir(parents=True, exist_ok=True)
        relative = f".amps/evidence/outputs/{item_id}.log"
        util.atomic_write_text(ws.project / relative, output)
        item["output_path"] = relative
    if fields.get("sign"):
        item["signature"] = identity.sign_evidence(ws, item)
    data["items"].append(item)
    ws.save(name, data)
    ws.event(
        "evidence_recorded",
        id=item_id,
        kind=kind,
        ticket_id=item["ticket_id"],
        status=item["status"],
        actor=item["actor"],
    )
    return item


def add_test(ws, ticket_id, actor, command, exit_code, summary="", output=None):
    if not (actor or "").strip():
        raise UsageError("test evidence needs an --actor")
    if not (command or "").strip():
        raise UsageError("test evidence needs the exact --command that was run")
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        raise UsageError("--exit-code must be an integer")
    tickets = ws.load("tickets").get("tickets", [])
    ticket = next((t for t in tickets if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)
    status = "pass" if exit_code == 0 else "fail"
    item = _append(
        ws,
        "test",
        {
            "ticket_id": ticket_id,
            "actor": actor,
            "status": status,
            "command": command,
            "exit_code": exit_code,
            "summary": summary,
            "output": output,
            "epoch": int(ticket.get("evidence_epoch", 0)),
            "evidence_type": "reported",
            "submission_eligible": False,
        },
    )
    state = ws.state()
    state["context"]["since_reset"] = int(state["context"].get("since_reset", 0)) + 1
    ws.save_state(state)
    return item


def add_verification(ws, actor, command, exit_code, summary="", output=None):
    if not (actor or "").strip():
        raise UsageError("verification evidence needs an --actor")
    if not (command or "").strip():
        raise UsageError("verification evidence needs the exact --command that was run")
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        raise UsageError("--exit-code must be an integer")
    state = ws.state()
    if state["phase"] == "DONE":
        raise ConflictError("run is already DONE")
    status = "pass" if exit_code == 0 else "fail"
    item = _append(
        ws,
        "verification",
        {
            "ticket_id": None,
            "actor": actor,
            "status": status,
            "command": command,
            "exit_code": exit_code,
            "summary": summary,
            "output": output,
            "evidence_type": "reported",
            "submission_eligible": False,
        },
    )
    return item


def latest_for_ticket(ws, kind, ticket_id, epoch=None, eligible_only=False):
    """Return the latest item for a ticket, optionally scoped to an evidence epoch."""
    latest = None
    for item in _items(ws, kind):
        if item.get("ticket_id") != ticket_id:
            continue
        if epoch is not None and item.get("epoch") != epoch:
            continue
        if eligible_only and not item.get("submission_eligible"):
            continue
        latest = item
    return latest


def latest(ws, kind):
    items = _items(ws, kind)
    return items[-1] if items else None


def _require_submission_evidence(ws, ticket_id, ticket):
    """Require Runtime-executed, signed, version-matching evidence in the current epoch."""
    epoch = int(ticket.get("evidence_epoch", 0))
    latest = latest_for_ticket(ws, "test", ticket_id, epoch=epoch)
    if latest is None:
        raise GateError(
            "no test evidence in the current evidence epoch",
            ticket=ticket_id,
            epoch=epoch,
            latest_evidence=None,
            latest_status=None,
        )
    if latest.get("status") != "pass":
        return latest
    if latest.get("evidence_type") != "runtime_executed" or not latest.get("submission_eligible"):
        raise GateError(
            "test evidence must be executed by the Runtime (use `amps evidence run`)",
            ticket=ticket_id,
            latest_evidence=latest["id"],
            evidence_type=latest.get("evidence_type"),
        )
    if not identity.verify_evidence_signature(ws, latest):
        raise GateError(
            "test evidence signature is invalid",
            ticket=ticket_id,
            latest_evidence=latest["id"],
        )
    stable, reason = version.matches(latest.get("version"), version.snapshot(version.root_for(ws, ticket)))
    if not stable:
        raise GateError(
            "test evidence does not match the current code version",
            ticket=ticket_id,
            latest_evidence=latest["id"],
            reason=reason,
        )
    return latest


def require_submission_evidence(ws, ticket_id, ticket):
    """Public gate helper used by task_graph.submit."""
    return _require_submission_evidence(ws, ticket_id, ticket)


def review(ws, actor, ticket_id, verdict, notes, command=None):
    if verdict not in ("pass", "fail"):
        raise UsageError("--verdict must be pass or fail")
    if not (notes or "").strip():
        raise UsageError("review needs non-empty --notes")
    state = ws.state()
    if state["phase"] != "BUILD":
        raise ConflictError("reviews are recorded during BUILD", phase=state["phase"])
    budget.ensure_not_blocked(state)
    agents.require_role(ws, actor, agents.REVIEW_ROLES, "review tickets")

    tickets_data = ws.load("tickets")
    ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)
    if ticket["status"] != "IN_REVIEW":
        raise ConflictError("ticket is not awaiting review", ticket=ticket_id, status=ticket["status"])
    if actor == ticket.get("claimed_by"):
        raise PermissionError_(
            "independent review required: the builder cannot review their own ticket",
            ticket=ticket_id,
            builder=ticket.get("claimed_by"),
            reviewer=actor,
        )

    if not ticket.get("evidence_frozen"):
        raise ConflictError(
            "ticket evidence is not frozen for review; submit the ticket first",
            ticket=ticket_id,
        )
    epoch = int(ticket.get("evidence_epoch", 0))
    if verdict == "pass":
        latest_test = _require_submission_evidence(ws, ticket_id, ticket)
        if latest_test["status"] != "pass":
            raise GateError(
                "cannot pass review without the latest passing test evidence",
                ticket=ticket_id,
                latest_evidence=latest_test["id"],
                latest_status=latest_test["status"],
            )

    reviewed_commit = version.snapshot(version.root_for(ws, ticket))["git_commit"]
    if verdict == "pass" and reviewed_commit and ticket.get("result_commit") != reviewed_commit:
        raise GateError(
            "reviewed code version differs from the submitted result commit",
            ticket=ticket_id,
            result_commit=ticket.get("result_commit"),
            reviewed_commit=reviewed_commit,
        )

    item = _append(
        ws,
        "review",
        {
            "ticket_id": ticket_id,
            "actor": actor,
            "status": verdict,
            "command": command,
            "exit_code": None,
            "summary": notes,
            "epoch": epoch,
        },
    )

    stamp = util.to_iso()
    if verdict == "pass":
        ticket["reviewed_commit"] = reviewed_commit
        ticket["status"] = "DONE"
        ticket["lease"] = None
        ticket["strategy_switch_required"] = False
        ticket["updated_at"] = stamp
        ticket["claimed_by"] = ticket.get("claimed_by")
        ws.save("tickets", tickets_data)
        from . import task_graph

        task_graph.write_task_graph(ws, tickets_data)
        state["next_action"] = f"ticket {ticket_id} is DONE; claim the next ready ticket or integrate"
        ws.save_state(state)
        ws.event("ticket_done", ticket_id=ticket_id, reviewer=actor, builder=ticket.get("claimed_by"))
        return {"evidence": item, "ticket": ticket, "done": True, "failure": None}

    ticket["status"] = "NEEDS_REPAIR"
    ticket["claimed_by"] = None
    ticket["lease"] = None
    ticket["updated_at"] = stamp
    ws.save("tickets", tickets_data)
    from . import task_graph

    task_graph.write_task_graph(ws, tickets_data)
    failure = budget.record_failure(ws, ticket_id, "review_rejection", notes)
    tickets_data = ws.load("tickets")
    ticket = next(t for t in tickets_data["tickets"] if t["id"] == ticket_id)
    state = ws.state()
    state["next_action"] = (
        f"ticket {ticket_id} needs repair after review rejection; "
        f"next step: {failure['next_step']}"
    )
    ws.save_state(state)
    return {"evidence": item, "ticket": ticket, "done": False, "failure": failure}


def _reviewed_commits(ws):
    """Collect the commit ranges covered by completed tickets' reviews."""
    commits = set()
    for ticket in ws.load("tickets").get("tickets", []):
        reviewed = ticket.get("reviewed_commit")
        if ticket.get("status") != "DONE" or not reviewed:
            continue
        commits.add(reviewed)
        base = ticket.get("base_commit")
        if base and version.is_ancestor(ws.project, base, reviewed):
            commits.update(version.unreviewed_between(ws.project, base, reviewed, ()))
    return commits


def _ticket_version_matches(ws, ticket, test, current=None):
    """Keep a completed ticket's reviewed version valid across later reviewed commits."""
    current = current or version.snapshot(version.root_for(ws, ticket))
    recorded = test.get("version") or {}
    reviewed = ticket.get("reviewed_commit")
    if (
        ticket.get("status") == "DONE"
        and not ticket.get("worktree")
        and reviewed
        and reviewed != current.get("git_commit")
    ):
        if recorded.get("git_commit") != reviewed or ticket.get("result_commit") != reviewed:
            return False, "test evidence does not match the reviewed commit"
        if not version.is_ancestor(ws.project, reviewed, current.get("git_commit")):
            return False, "reviewed commit is not integrated into HEAD"
        if version.unreviewed_between(ws.project, reviewed, current["git_commit"], _reviewed_commits(ws)):
            return False, "unreviewed commits follow the reviewed commit"
        return True, ""
    return version.matches(recorded, current)


def verify_ticket(ws, ticket_id):
    tickets = ws.load("tickets").get("tickets", [])
    ticket = next((t for t in tickets if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)
    if ticket["status"] == "DROPPED":
        return {"ticket_id": ticket_id, "status": "DROPPED", "ok": True, "problems": [], "dropped": True}
    problems = []
    if ticket["status"] != "DONE":
        problems.append(f"status is {ticket['status']}, not DONE")

    epoch = int(ticket.get("evidence_epoch", 0))
    latest_test = latest_for_ticket(ws, "test", ticket_id, epoch=epoch)
    if latest_test is None:
        problems.append("no test evidence recorded in the current evidence epoch")
    elif latest_test["status"] != "pass":
        problems.append(f"latest test evidence {latest_test['id']} failed")
    elif latest_test.get("exit_code") != 0:
        problems.append(
            f"latest test evidence {latest_test['id']} has non-zero exit code {latest_test.get('exit_code')}"
        )
    elif not identity.verify_evidence_signature(ws, latest_test):
        problems.append(f"latest test evidence {latest_test['id']} is not signed Runtime-executed evidence")
    else:
        stable, reason = _ticket_version_matches(ws, ticket, latest_test)
        if not stable:
            problems.append(f"test evidence version mismatch: {reason}")

    latest_review = latest_for_ticket(ws, "review", ticket_id, epoch=epoch)
    if latest_review is None:
        problems.append("no independent review recorded")
    elif latest_review["status"] != "pass":
        problems.append(f"latest review {latest_review['id']} is {latest_review['status']}")

    open_items = human_queue.open_items_for_ticket(ws, ticket_id)
    if open_items:
        problems.append("open human queue items: " + ", ".join(item["id"] for item in open_items))

    by_id = {t["id"]: t for t in tickets}
    unsatisfied = [
        dep
        for dep in ticket.get("blocked_by", [])
        if by_id.get(dep, {}).get("status") not in ("DONE", "DROPPED")
    ]
    if unsatisfied:
        problems.append("unfinished dependencies: " + ", ".join(unsatisfied))

    return {"ticket_id": ticket_id, "status": ticket["status"], "ok": not problems, "problems": problems}


def verify_final_version(ws):
    """Check that the final integrated tree matches every reviewed DONE ticket."""
    current = version.snapshot(ws.project)
    commit = current["git_commit"]
    tickets = ws.load("tickets").get("tickets", [])
    reviewed_commits = _reviewed_commits(ws)
    problems = []
    reviewed_workspace = False
    for ticket in tickets:
        if ticket.get("status") != "DONE":
            continue
        reviewed = ticket.get("reviewed_commit")
        has_worktree = bool(ticket.get("worktree"))
        if has_worktree and not commit:
            problems.append(f"{ticket['id']} has a worktree but the project is not a git repository")
        elif commit and has_worktree:
            if not reviewed:
                problems.append(f"{ticket['id']} has no reviewed_commit")
            elif not version.is_ancestor(ws.project, reviewed, commit):
                problems.append(
                    f"{ticket['id']} reviewed commit {reviewed[:12]} is not integrated into HEAD {commit[:12]}"
                )
            else:
                unreviewed = version.unreviewed_between(
                    ws.project, reviewed, commit, reviewed_commits
                )
                if unreviewed:
                    problems.append(
                        f"{ticket['id']} has unreviewed commits after integration: "
                        + ", ".join(c[:12] for c in unreviewed[:5])
                    )
        elif commit:
            if not reviewed:
                problems.append(f"{ticket['id']} has no reviewed_commit")
            elif not version.is_ancestor(ws.project, reviewed, commit):
                problems.append(
                    f"{ticket['id']} reviewed commit {reviewed[:12]} is not integrated into HEAD {commit[:12]}"
                )
        latest_test = latest_for_ticket(ws, "test", ticket["id"], epoch=int(ticket.get("evidence_epoch", 0)))
        if latest_test is None:
            problems.append(f"{ticket['id']} has no evidence in its current epoch")
        else:
            if version.matches(latest_test.get("version"), current)[0]:
                reviewed_workspace = True
            stable, reason = _ticket_version_matches(ws, ticket, latest_test)
            if not stable:
                problems.append(f"{ticket['id']} evidence version mismatch: {reason}")
    if commit and reviewed_commits and not reviewed_workspace and version.has_workspace_changes(ws.project):
        problems.append("final working tree contains changes absent from reviewed evidence")
    return {"ok": not problems, "problems": problems, "git_commit": commit}


def verify_run(ws):
    state = ws.state()
    tickets = ws.load("tickets").get("tickets", [])
    plan = state.get("plan", [])
    problems = []
    ticket_reports = [verify_ticket(ws, ticket["id"]) for ticket in tickets]
    for report in ticket_reports:
        if not report["ok"]:
            problems.append(f"{report['ticket_id']}: " + "; ".join(report["problems"]))
    open_items = human_queue.list_items(ws, status="OPEN")
    if open_items:
        problems.append("open human queue items: " + ", ".join(item["id"] for item in open_items))
    verification = latest(ws, "verification")
    if "INTEGRATE" in plan:
        if not tickets:
            problems.append("task graph has no tickets")
        if verification is None or verification["status"] != "pass":
            problems.append("no passing run-level verification evidence")
        elif not identity.verify_evidence_signature(ws, verification):
            problems.append("run-level verification is not signed Runtime-executed evidence")
        else:
            stable, reason = version.matches(
                verification.get("version"), version.snapshot(ws.project)
            )
            if not stable:
                problems.append(f"run-level verification version mismatch: {reason}")
    elif len(ws.load("decisions").get("decisions", [])) < 1:
        problems.append("no decisions or research findings recorded")
    consistency = verify_final_version(ws)
    problems.extend(consistency["problems"])
    return {"ok": not problems, "problems": problems, "tickets": ticket_reports, "verification": verification}
