"""Phase state machine: legal phases, route plans, transitions and entry gates."""

from . import identity, util, version
from .errors import GateError, TransitionError, UsageError

PHASES = (
    "INIT",
    "CLASSIFY",
    "CLARIFY",
    "SPEC",
    "SLICE",
    "BUILD",
    "INTEGRATE",
    "RETRO",
    "DONE",
)

KINDS = ("research", "bug", "feature", "refactor", "large_project")

ROUTE_PLANS = {
    "research": ["INIT", "CLASSIFY", "CLARIFY", "RETRO", "DONE"],
    "bug": ["INIT", "CLASSIFY", "CLARIFY", "BUILD", "INTEGRATE", "RETRO", "DONE"],
    "feature": ["INIT", "CLASSIFY", "CLARIFY", "SPEC", "SLICE", "BUILD", "INTEGRATE", "RETRO", "DONE"],
    "refactor": ["INIT", "CLASSIFY", "CLARIFY", "SPEC", "SLICE", "BUILD", "INTEGRATE", "RETRO", "DONE"],
    "large_project": [
        "INIT",
        "CLASSIFY",
        "CLARIFY",
        "SPEC",
        "SLICE",
        "BUILD",
        "INTEGRATE",
        "RETRO",
        "DONE",
    ],
}

# Forward transitions plus the single rework edge INTEGRATE -> BUILD.
TRANSITIONS = {
    "INIT": {"CLASSIFY"},
    "CLASSIFY": {"CLARIFY"},
    "CLARIFY": {"SPEC", "SLICE", "BUILD", "RETRO"},
    "SPEC": {"SLICE", "BUILD"},
    "SLICE": {"BUILD"},
    "BUILD": {"INTEGRATE", "RETRO"},
    "INTEGRATE": {"RETRO", "BUILD"},
    "RETRO": {"DONE"},
    "DONE": set(),
}

TERMINAL_TICKET_STATUSES = ("DONE", "DROPPED")

REWORK_EDGE = ("INTEGRATE", "BUILD")


def plan_for(kind):
    if kind not in ROUTE_PLANS:
        raise UsageError("unknown work kind", kind=kind, allowed=list(KINDS))
    return list(ROUTE_PLANS[kind])


def next_phase(state):
    plan = state.get("plan", [])
    current = state.get("phase")
    if current not in plan:
        return None
    index = plan.index(current)
    if index + 1 >= len(plan):
        return None
    return plan[index + 1]


def validate_transition(state, target):
    current = state.get("phase")
    plan = state.get("plan", [])
    if current == "DONE":
        raise TransitionError("run is already DONE", phase=current)
    if target not in PHASES:
        raise TransitionError("unknown phase", target=target, allowed=list(PHASES))
    if target not in plan:
        raise TransitionError(
            "target phase is not part of this kind's plan",
            target=target,
            plan=plan,
            kind=state.get("kind"),
        )
    allowed = TRANSITIONS.get(current, set())
    if target not in allowed:
        raise TransitionError(
            "illegal phase transition",
            current=current,
            target=target,
            allowed=sorted(allowed),
        )
    if (current, target) != REWORK_EDGE:
        current_index = plan.index(current) if current in plan else -1
        target_index = plan.index(target)
        if target_index != current_index + 1:
            raise TransitionError(
                "phases must advance one step along the plan (only INTEGRATE -> BUILD may rework)",
                current=current,
                target=target,
                expected=plan[current_index + 1] if current_index + 1 < len(plan) else None,
                plan=plan,
            )


def _ticket_graph_issues(tickets_data):
    issues = []
    tickets = tickets_data.get("tickets", [])
    known = {ticket["id"] for ticket in tickets}
    graph = {ticket["id"]: list(ticket.get("blocked_by", [])) for ticket in tickets}
    for ticket in tickets:
        for dep in ticket.get("blocked_by", []):
            if dep not in known:
                issues.append(f"ticket {ticket['id']} is blocked by unknown ticket {dep}")
            if dep == ticket["id"]:
                issues.append(f"ticket {ticket['id']} is blocked by itself")
    visiting = set()
    visited = set()

    def visit(node, stack):
        if node in visited:
            return False
        if node in visiting:
            cycle = " -> ".join(stack + [node])
            issues.append(f"ticket graph has a cycle: {cycle}")
            return True
        visiting.add(node)
        for dep in graph.get(node, []):
            if dep in graph and visit(dep, stack + [node]):
                visiting.discard(node)
                return True
        visiting.discard(node)
        visited.add(node)
        return False

    for node in graph:
        visit(node, [])
    return issues


def _non_terminal_tickets(tickets_data):
    return [
        ticket
        for ticket in tickets_data.get("tickets", [])
        if ticket.get("status") not in TERMINAL_TICKET_STATUSES
    ]


def _open_queue_items(queue_data):
    return [item for item in queue_data.get("items", []) if item.get("status") == "OPEN"]


def gate_issues(ws, state, target):
    """Return a list of unmet requirements for entering `target`."""
    issues = []
    kind = state.get("kind")
    decisions = ws.load("decisions").get("decisions", [])
    tickets_data = ws.load("tickets")
    queue = ws.load("queue")
    spec = ws.load_text("spec").strip()
    plan = state.get("plan", [])

    if target == "CLASSIFY":
        pass
    elif target == "CLARIFY":
        if not kind:
            issues.append("work kind is not classified (run `amps classify --kind ...`)")
    elif target == "SPEC":
        if not kind:
            issues.append("work kind is not classified")
        if len(decisions) < 1:
            issues.append(
                "CLARIFY gate: record at least one decision or fact in the ledger before SPEC/implementation"
            )
        if not spec:
            issues.append("spec.md is missing or empty (import it via `amps spec --file ...`)")
    elif target == "SLICE":
        if not spec:
            issues.append("spec.md is missing or empty")
    elif target == "BUILD":
        if not kind:
            issues.append("work kind is not classified")
        if len(decisions) < 1:
            issues.append(
                "CLARIFY gate: record at least one decision or fact in the ledger before BUILD"
            )
        tickets = tickets_data.get("tickets", [])
        if not tickets:
            issues.append("task graph is empty: add at least one ticket via `amps ticket add`")
        issues.extend(_ticket_graph_issues(tickets_data))
    elif target == "INTEGRATE":
        non_terminal = [t["id"] for t in _non_terminal_tickets(tickets_data)]
        if non_terminal:
            issues.append(
                "tickets are not finished yet: " + ", ".join(non_terminal)
            )
        if not any(t.get("status") == "DONE" for t in tickets_data.get("tickets", [])):
            issues.append("at least one DONE ticket is required before INTEGRATE")
        open_items = _open_queue_items(queue)
        if open_items:
            issues.append(
                "human queue still has open items: " + ", ".join(item["id"] for item in open_items)
            )
    elif target == "RETRO":
        if "INTEGRATE" in plan:
            non_terminal = [t["id"] for t in _non_terminal_tickets(tickets_data)]
            if non_terminal:
                issues.append("tickets are not finished yet: " + ", ".join(non_terminal))
            verification = ws.load("verification").get("items", [])
            latest = verification[-1] if verification else None
            if latest is None or latest.get("status") != "pass":
                issues.append(
                    "INTEGRATE gate: a passing Runtime-executed verification is required "
                    "(run `amps evidence verify-run --agent <id> -- <command>`)"
                )
            elif not identity.verify_evidence_signature(ws, latest):
                issues.append(
                    "INTEGRATE gate: verification evidence is not signed Runtime-executed evidence"
                )
            else:
                stable, reason = version.matches(latest.get("version"), version.snapshot(ws.project))
                if not stable:
                    issues.append("INTEGRATE gate: verification version mismatch: " + reason)
        else:
            if len(decisions) < 1:
                issues.append("at least one decision or research note is required before RETRO")
            has_notes = any(
                path.is_file() and path.stat().st_size > 0 for path in ws.notes_dir.glob("*")
            )
            if not spec and not has_notes:
                issues.append("write findings to spec.md or notes/ before RETRO")
    elif target == "DONE":
        if not ws.load_text("digest").strip():
            issues.append("digest.md is missing (run `amps finish`)")

    return issues


def advance_state(ws, state, target=None):
    """Validate and apply a phase transition. Returns (previous_phase, new_phase)."""
    current = state["phase"]
    if target is None:
        target = next_phase(state)
        if target is None:
            raise TransitionError("no next phase in plan", phase=current, plan=state.get("plan"))
    validate_transition(state, target)
    issues = gate_issues(ws, state, target)
    if issues:
        raise GateError("phase gate failed for " + target, issues=issues, target=target)
    stamp = util.to_iso()
    history = state.setdefault("phase_history", [])
    if history and history[-1].get("phase") == current and history[-1].get("exited_at") is None:
        history[-1]["exited_at"] = stamp
    history.append({"phase": target, "entered_at": stamp, "exited_at": None})
    state["phase"] = target
    return current, target
