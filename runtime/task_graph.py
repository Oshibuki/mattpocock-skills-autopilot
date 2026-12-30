"""Task graph: tickets, dependencies, atomic claim with leases, submit and status operations."""

from . import agents, budget, evidence, human_queue, scheduler, util, version
from .errors import BudgetError, ConflictError, GateError, NotFoundError, UsageError
from .state_machine import TERMINAL_TICKET_STATUSES

DEFAULT_LEASE_SECONDS = 1800


def _find(tickets_data, ticket_id):
    ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)
    return ticket


def find_ticket(ws, ticket_id):
    return _find(ws.load("tickets"), ticket_id)


def _next_ticket_number(tickets_data):
    highest = 0
    for ticket in tickets_data["tickets"]:
        try:
            highest = max(highest, int(ticket["id"].split("-")[1]))
        except (IndexError, ValueError):
            continue
    return highest + 1


def graph_issues(tickets_data):
    """Validate ids, dependencies and detect cycles. Returns a list of issue strings."""
    issues = []
    tickets = tickets_data.get("tickets", [])
    seen = set()
    by_id = {}
    for ticket in tickets:
        if ticket["id"] in seen:
            issues.append(f"duplicate ticket id {ticket['id']}")
        seen.add(ticket["id"])
        by_id[ticket["id"]] = ticket
    for ticket in tickets:
        for dep in ticket.get("blocked_by", []):
            if dep not in by_id:
                issues.append(f"ticket {ticket['id']} is blocked by unknown ticket {dep}")
            if dep == ticket["id"]:
                issues.append(f"ticket {ticket['id']} is blocked by itself")

    visiting = set()
    visited = set()

    def visit(node, stack):
        if node in visited:
            return False
        if node in visiting:
            issues.append("ticket graph has a cycle: " + " -> ".join(stack + [node]))
            return True
        visiting.add(node)
        for dep in by_id.get(node, {}).get("blocked_by", []):
            if dep in by_id and visit(dep, stack + [node]):
                visiting.discard(node)
                return True
        visiting.discard(node)
        visited.add(node)
        return False

    for node in by_id:
        visit(node, [])
    return issues


def render_ticket_card(ticket):
    lines = [
        f"# {ticket['id']}: {ticket['title']}",
        "",
        f"- Status: `{ticket['status']}`",
        f"- Priority: {ticket['priority']}",
        f"- Blocked by: {', '.join(ticket['blocked_by']) or 'nothing'}",
        f"- Claimed by: {ticket['claimed_by'] or '-'}",
        f"- Attempts: {ticket['attempts']} / failures: {ticket['failures']}",
        "",
        "## Description",
        "",
        ticket.get("description") or "(none)",
        "",
        "## Acceptance criteria",
        "",
    ]
    lines.extend(f"- [ ] {item}" for item in ticket["acceptance"])
    lines.append("")
    return "\n".join(lines)


def write_task_graph(ws, tickets_data):
    graph = {
        "schema_version": "1.0",
        "generated_at": util.to_iso(),
        "tickets": [
            {
                "id": ticket["id"],
                "title": ticket["title"],
                "status": ticket["status"],
                "priority": ticket["priority"],
                "blocked_by": ticket["blocked_by"],
                "claimed_by": ticket["claimed_by"],
                "attempts": ticket["attempts"],
                "failures": ticket["failures"],
            }
            for ticket in tickets_data.get("tickets", [])
        ],
    }
    ws.save("task_graph", graph)
    cards_dir = ws.tickets_dir
    cards_dir.mkdir(parents=True, exist_ok=True)
    for ticket in tickets_data.get("tickets", []):
        util.atomic_write_text(cards_dir / f"{ticket['id']}.md", render_ticket_card(ticket))


def _save(ws, tickets_data):
    ws.save("tickets", tickets_data)
    write_task_graph(ws, tickets_data)


def add_ticket(ws, title, description="", acceptance=None, blocked_by=None, priority=50, actor="agent"):
    title = (title or "").strip()
    if not title:
        raise UsageError("ticket needs a non-empty --title")
    acceptance = [item.strip() for item in (acceptance or []) if item and item.strip()]
    if not acceptance:
        raise UsageError("ticket needs at least one --acceptance criterion")
    if not isinstance(priority, int) or isinstance(priority, bool) or not 0 <= priority <= 100:
        raise UsageError("--priority must be an integer between 0 and 100")
    blocked_by = list(dict.fromkeys(blocked_by or []))

    tickets_data = ws.load("tickets")
    by_id = {ticket["id"]: ticket for ticket in tickets_data["tickets"]}
    for dep in blocked_by:
        if dep not in by_id:
            raise UsageError(
                "blocked_by references an unknown ticket; add dependencies first",
                blocked_by=dep,
            )
    ticket_id = util.make_id("T", _next_ticket_number(tickets_data), width=3)
    stamp = util.to_iso()
    ticket = {
        "id": ticket_id,
        "title": title,
        "description": description or "",
        "acceptance": acceptance,
        "blocked_by": blocked_by,
        "status": "READY",
        "priority": priority,
        "claimed_by": None,
        "lease": None,
        "attempts": 0,
        "failures": 0,
        "last_failure": None,
        "base_commit": version.snapshot(ws.project)["git_commit"],
        "result_commit": None,
        "reviewed_commit": None,
        "evidence_epoch": 0,
        "evidence_frozen": False,
        "strategy_switch_required": False,
        "worktree": None,
        "created_at": stamp,
        "updated_at": stamp,
    }
    tickets_data["tickets"].append(ticket)
    issues = graph_issues(tickets_data)
    if issues:
        raise UsageError("ticket graph would become invalid: " + "; ".join(issues), issues=issues)
    _save(ws, tickets_data)
    ws.event("ticket_added", ticket_id=ticket_id, title=title, blocked_by=blocked_by, actor=actor)
    return ticket


def _reclaim_expired_reviews(ws, tickets_data, now):
    """Recover tickets whose reviewer died holding an expired IN_REVIEW lease."""
    changed = False
    for ticket in tickets_data["tickets"]:
        if ticket["status"] != "IN_REVIEW" or not ticket.get("lease"):
            continue
        try:
            expires = util.parse_iso(ticket["lease"]["expires_at"])
        except Exception:
            expires = now
        if expires > now:
            continue
        previous_actor = ticket.get("claimed_by")
        ticket["status"] = "NEEDS_REPAIR"
        ticket["claimed_by"] = None
        ticket["lease"] = None
        ticket["evidence_frozen"] = False
        ticket["evidence_epoch"] = int(ticket.get("evidence_epoch", 0)) + 1
        ticket["updated_at"] = util.to_iso(now)
        ws.event("ticket_review_lease_expired", ticket_id=ticket["id"], previous_actor=previous_actor)
        changed = True
    if changed:
        _save(ws, tickets_data)


def claim(ws, agent_id, ticket_id=None, lease_seconds=DEFAULT_LEASE_SECONDS, actor=None):
    state = ws.state()
    if state["phase"] != "BUILD":
        raise ConflictError(
            "tickets can only be claimed in the BUILD phase",
            phase=state["phase"],
            next_phase="BUILD",
        )
    if state["status"] in ("DONE", "ABORTED"):
        raise ConflictError("run is not active", status=state["status"])
    budget.ensure_not_blocked(state)
    agents.require_role(ws, agent_id, agents.CLAIM_ROLES, "claim tickets")

    tickets_data = ws.load("tickets")
    _reclaim_expired_reviews(ws, tickets_data, util.now_utc())
    by_id = {ticket["id"]: ticket for ticket in tickets_data["tickets"]}

    held = [
        ticket
        for ticket in tickets_data["tickets"]
        if ticket["status"] in ("IN_PROGRESS", "IN_REVIEW") and ticket.get("claimed_by") == agent_id
    ]
    if held:
        raise ConflictError(
            "agent already holds an unfinished ticket; finish or fail it first",
            agent=agent_id,
            ticket=held[0]["id"],
        )

    now = util.now_utc()
    if ticket_id is None:
        open_ticket_ids = {
            item["ticket_id"]
            for item in ws.load("queue").get("items", [])
            if item["status"] == "OPEN" and item.get("ticket_id")
        }
        chosen = scheduler.pick_next(tickets_data, open_ticket_ids)
        if chosen is None:
            raise ConflictError(
                "no claimable ticket right now",
                blocked=scheduler.blocked_report(tickets_data),
                open_human_items=[
                    item["id"]
                    for item in ws.load("queue").get("items", [])
                    if item["status"] == "OPEN"
                ],
            )
    else:
        chosen = _find(tickets_data, ticket_id)

    # Expired leases can be reclaimed; a live lease belongs to another agent.
    reclaiming = False
    if chosen["status"] == "IN_PROGRESS" and chosen.get("lease"):
        lease_expiry = util.parse_iso(chosen["lease"]["expires_at"])
        if lease_expiry > now:
            raise ConflictError(
                "ticket is claimed by another agent with a live lease",
                ticket=chosen["id"],
                claimed_by=chosen.get("claimed_by"),
                lease_expires_at=chosen["lease"]["expires_at"],
            )
        reclaiming = True
        chosen["lease"] = None
        chosen["claimed_by"] = None
        chosen["status"] = "READY"

    if chosen["status"] not in scheduler.CLAIMABLE_STATUSES:
        raise ConflictError(
            "ticket is not claimable",
            ticket=chosen["id"],
            status=chosen["status"],
        )
    if not scheduler.deps_satisfied(chosen, by_id):
        unsatisfied = [
            dep
            for dep in chosen["blocked_by"]
            if by_id.get(dep, {}).get("status") not in TERMINAL_TICKET_STATUSES
        ]
        raise ConflictError(
            "ticket has unfinished dependencies",
            ticket=chosen["id"],
            unsatisfied=unsatisfied,
        )
    open_items = human_queue.open_items_for_ticket(ws, chosen["id"])
    if open_items:
        raise ConflictError(
            "ticket is waiting on an open human decision",
            ticket=chosen["id"],
            items=[item["id"] for item in open_items],
        )
    if chosen.get("strategy_switch_required"):
        raise ConflictError(
            "strategy switch required before reclaiming this ticket: record a decision with "
            "--tag strategy_switch",
            ticket=chosen["id"],
            ticket_failures=chosen.get("failures"),
        )

    max_attempts = state["budget"]["max_attempts_per_ticket"]
    if chosen["attempts"] >= max_attempts:
        chosen["status"] = "PARKED"
        chosen["lease"] = None
        chosen["claimed_by"] = None
        chosen["updated_at"] = util.to_iso()
        _save(ws, tickets_data)
        existing = human_queue.open_items_for_ticket(ws, chosen["id"])
        item = existing[0] if existing else human_queue.escalate(
            ws,
            title=f"Ticket {chosen['id']} exhausted {max_attempts} attempts",
            question=(
                f"{chosen['id']} reached {chosen['attempts']} claim attempts without completion. "
                "Clarify or split the ticket, then unpark it."
            ),
            ticket_id=chosen["id"],
            recommendation="Clarify acceptance, split the ticket, or drop it.",
            options=["clarify", "split", "drop"],
            created_by="runtime",
        )
        raise BudgetError(
            f"ticket {chosen['id']} exhausted {max_attempts} attempts; parked and escalated",
            ticket=chosen["id"],
            escalation=item["id"],
        )

    state = budget.record_claim(ws)

    stamp = util.to_iso()
    chosen["status"] = "IN_PROGRESS"
    chosen["claimed_by"] = agent_id
    chosen["evidence_epoch"] = int(chosen.get("evidence_epoch", 0)) + 1
    chosen["evidence_frozen"] = False
    chosen["base_commit"] = version.snapshot(version.root_for(ws, chosen))["git_commit"]
    chosen["result_commit"] = None
    chosen["reviewed_commit"] = None
    chosen["attempts"] = int(chosen.get("attempts", 0)) + 1
    chosen["lease"] = {
        "agent": agent_id,
        "acquired_at": stamp,
        "expires_at": util.to_iso(util.plus_seconds(now, lease_seconds)),
        "heartbeat_at": stamp,
    }
    chosen["updated_at"] = stamp
    _save(ws, tickets_data)

    state["next_action"] = f"implement ticket {chosen['id']} and record passing test evidence"
    ws.save_state(state)
    ws.event(
        "ticket_claimed",
        ticket_id=chosen["id"],
        agent=agent_id,
        attempt=chosen["attempts"],
        reclaimed_expired_lease=reclaiming,
    )
    return chosen


def heartbeat(ws, agent_id, ticket_id, lease_seconds=DEFAULT_LEASE_SECONDS):
    tickets_data = ws.load("tickets")
    ticket = _find(tickets_data, ticket_id)
    lease = ticket.get("lease")
    if not lease or lease.get("agent") != agent_id:
        raise ConflictError("agent does not hold a lease on this ticket", ticket=ticket_id, agent=agent_id)
    now = util.now_utc()
    if util.parse_iso(lease["expires_at"]) <= now:
        raise ConflictError(
            "lease already expired; recover or reclaim the ticket",
            ticket=ticket_id,
            expires_at=lease["expires_at"],
        )
    lease["heartbeat_at"] = util.to_iso(now)
    lease["expires_at"] = util.to_iso(util.plus_seconds(now, lease_seconds))
    ticket["updated_at"] = lease["heartbeat_at"]
    _save(ws, tickets_data)
    ws.event("ticket_heartbeat", ticket_id=ticket_id, agent=agent_id)
    return ticket


def submit(ws, agent_id, ticket_id):
    state = ws.state()
    budget.ensure_not_blocked(state)
    tickets_data = ws.load("tickets")
    ticket = _find(tickets_data, ticket_id)
    if ticket["status"] != "IN_PROGRESS":
        raise ConflictError("ticket is not in progress", ticket=ticket_id, status=ticket["status"])
    if ticket.get("claimed_by") != agent_id:
        raise ConflictError(
            "only the claiming agent may submit this ticket",
            ticket=ticket_id,
            claimed_by=ticket.get("claimed_by"),
            agent=agent_id,
        )
    lease = ticket.get("lease")
    if lease and util.parse_iso(lease["expires_at"]) <= util.now_utc():
        raise ConflictError("lease expired; recover or reclaim before submitting", ticket=ticket_id)

    epoch = int(ticket.get("evidence_epoch", 0))
    latest = evidence.require_submission_evidence(ws, ticket_id, ticket)
    if latest["status"] != "pass":
        raise GateError(
            "cannot submit without the latest passing test evidence for this ticket",
            ticket=ticket_id,
            epoch=epoch,
            latest_evidence=latest["id"],
            latest_status=latest["status"],
        )

    stamp = util.to_iso()
    now = util.now_utc()
    lease_seconds = DEFAULT_LEASE_SECONDS
    if ticket.get("lease"):
        started = util.parse_iso(ticket["lease"]["acquired_at"])
        lease_seconds = max(1, int((util.parse_iso(ticket["lease"]["expires_at"]) - started).total_seconds()))
    ticket["status"] = "IN_REVIEW"
    ticket["evidence_frozen"] = True
    ticket["result_commit"] = (latest.get("version") or {}).get("git_commit")
    ticket["lease"] = {
        "agent": agent_id,
        "acquired_at": stamp,
        "expires_at": util.to_iso(util.plus_seconds(now, lease_seconds)),
        "heartbeat_at": stamp,
    }
    ticket["updated_at"] = stamp
    _save(ws, tickets_data)

    state["next_action"] = (
        f"independent reviewer (role reviewer/architect, not {agent_id}) reviews {ticket_id}"
    )
    ws.save_state(state)
    ws.event("ticket_submitted", ticket_id=ticket_id, agent=agent_id)
    return ticket


def park(ws, ticket_id, reason, actor="coordinator"):
    if not (reason or "").strip():
        raise UsageError("park needs a non-empty --reason")
    tickets_data = ws.load("tickets")
    ticket = _find(tickets_data, ticket_id)
    if ticket["status"] in terminal_or_parked():
        raise UsageError("ticket cannot be parked from its current status", ticket=ticket_id, status=ticket["status"])
    stamp = util.to_iso()
    ticket["status"] = "PARKED"
    ticket["lease"] = None
    ticket["claimed_by"] = None
    ticket["updated_at"] = stamp
    _save(ws, tickets_data)
    ws.event("ticket_parked", ticket_id=ticket_id, reason=reason, actor=actor)
    return ticket


def terminal_or_parked():
    return ("PARKED", "DONE", "DROPPED")


def unpark(ws, ticket_id, actor="coordinator"):
    tickets_data = ws.load("tickets")
    ticket = _find(tickets_data, ticket_id)
    if ticket["status"] != "PARKED":
        raise UsageError("only a PARKED ticket can be unparked", ticket=ticket_id, status=ticket["status"])
    open_items = human_queue.open_items_for_ticket(ws, ticket_id)
    if open_items:
        raise ConflictError(
            "ticket still has open human queue items; resolve them first",
            ticket=ticket_id,
            items=[item["id"] for item in open_items],
        )
    ticket["status"] = "READY"
    ticket["claimed_by"] = None
    ticket["lease"] = None
    ticket["evidence_epoch"] = int(ticket.get("evidence_epoch", 0)) + 1
    ticket["evidence_frozen"] = False
    ticket["attempts"] = 0
    ticket["failures"] = 0
    ticket["strategy_switch_required"] = False
    ticket["updated_at"] = util.to_iso()
    _save(ws, tickets_data)
    ws.event("ticket_unparked", ticket_id=ticket_id, actor=actor, evidence_epoch=ticket["evidence_epoch"])
    return ticket


def drop(ws, ticket_id, reason, actor="human"):
    if not (reason or "").strip():
        raise UsageError("drop needs a non-empty --reason")
    tickets_data = ws.load("tickets")
    ticket = _find(tickets_data, ticket_id)
    if ticket["status"] in ("DONE", "DROPPED"):
        raise UsageError("ticket is already terminal", ticket=ticket_id, status=ticket["status"])
    ticket["status"] = "DROPPED"
    ticket["lease"] = None
    ticket["claimed_by"] = None
    ticket["updated_at"] = util.to_iso()
    _save(ws, tickets_data)
    ws.event("ticket_dropped", ticket_id=ticket_id, reason=reason, actor=actor)
    # A dropped dependency must not silently unlock downstream tickets; require a
    # human decision for each ticket that depended on it.
    downstream = [
        item["id"]
        for item in tickets_data["tickets"]
        if ticket_id in item.get("blocked_by", []) and item["status"] not in ("DONE", "DROPPED")
    ]
    for downstream_id in downstream:
        if not human_queue.open_items_for_ticket(ws, downstream_id):
            human_queue.escalate(
                ws,
                title=f"Dependency {ticket_id} was dropped for {downstream_id}",
                question=(
                    f"{ticket_id} was dropped ({reason}). Confirm whether {downstream_id} "
                    "is still valid or should be dropped too."
                ),
                ticket_id=downstream_id,
                recommendation="Review scope, then resolve to unlock this ticket.",
                options=["keep", "drop"],
                created_by="runtime",
            )
    return ticket


def reopen(ws, ticket_id, reason, actor="architect"):
    if not (reason or "").strip():
        raise UsageError("reopen needs a non-empty --reason")
    tickets_data = ws.load("tickets")
    ticket = _find(tickets_data, ticket_id)
    if ticket["status"] != "DONE":
        raise UsageError("only a DONE ticket can be reopened", ticket=ticket_id, status=ticket["status"])
    previous_epoch = int(ticket.get("evidence_epoch", 0))
    ticket["status"] = "READY"
    ticket["claimed_by"] = None
    ticket["lease"] = None
    ticket["evidence_epoch"] = previous_epoch + 1
    ticket["evidence_frozen"] = False
    ticket["attempts"] = 0
    ticket["failures"] = 0
    ticket["strategy_switch_required"] = False
    ticket["updated_at"] = util.to_iso()
    _save(ws, tickets_data)
    ws.event(
        "ticket_reopened",
        ticket_id=ticket_id,
        reason=reason,
        actor=actor,
        evidence_epoch=ticket["evidence_epoch"],
        previous_epoch=previous_epoch,
    )
    return ticket


def list_tickets(ws):
    return ws.load("tickets").get("tickets", [])
