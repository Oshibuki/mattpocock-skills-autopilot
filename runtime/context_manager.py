"""Context management: strategy choices, handoff documents and resume bundles."""

from . import util
from .errors import UsageError

STRATEGIES = ("continue", "fresh", "handoff", "subagent", "compact")
RESET_STRATEGIES = ("fresh", "handoff", "compact")
CONTEXT_SOFT_LIMIT = 12


def choose(ws, strategy, after_phase=None, note=None, actor="agent"):
    if strategy not in STRATEGIES:
        raise UsageError(
            "unknown context strategy",
            strategy=strategy,
            allowed=list(STRATEGIES),
        )
    state = ws.state()
    stamp = util.to_iso()
    choice = {
        "strategy": strategy,
        "after_phase": after_phase,
        "note": note,
        "actor": actor,
        "at": stamp,
    }
    state["context"]["strategy"] = strategy
    state["context"].setdefault("choices", []).append(choice)
    if strategy in RESET_STRATEGIES:
        state["context"]["since_reset"] = 0
    if strategy == "handoff":
        state["context"]["handoff_count"] = int(state["context"].get("handoff_count", 0)) + 1
    ws.save_state(state)
    ws.event("context_choice", strategy=strategy, after_phase=after_phase, note=note)
    return choice


def context_advice(state):
    since = int(state.get("context", {}).get("since_reset", 0))
    if since >= CONTEXT_SOFT_LIMIT:
        return {
            "level": "high",
            "since_reset": since,
            "recommendation": "start a fresh context or write a handoff before continuing",
        }
    return {"level": "ok", "since_reset": since, "recommendation": "continue in the current context"}


def build_handoff(ws, note=None, suggested_skills=None, actor="agent"):
    state = ws.state()
    tickets_data = ws.load("tickets")
    tickets = tickets_data.get("tickets", [])
    queue_items = ws.load("queue").get("items", [])
    open_items = [item for item in queue_items if item["status"] == "OPEN"]
    decisions = ws.load("decisions").get("decisions", [])[-5:]
    evidence_tests = ws.load("tests").get("items", [])
    evidence_reviews = ws.load("reviews").get("items", [])
    passed = len([item for item in evidence_tests if item["status"] == "pass"])
    failed = len([item for item in evidence_tests if item["status"] != "pass"])

    lines = [
        "# Handoff",
        "",
        f"Written at {util.to_iso()} by {actor}. Every claim was true at that moment; "
        "re-read `.amps/state.json` and the tickets before acting on it.",
        "",
        "## Run",
        "",
        f"- Run id: {state['run_id']}",
        f"- Goal: {state['goal']}",
        f"- Kind: {state.get('kind') or 'unclassified'}",
        f"- Phase: {state['phase']} (next: {state_machine_next(state) or 'none'})",
        f"- Status: {state['status']}",
        f"- Autonomy: {state['autonomy']}",
        "",
        "## Tickets",
        "",
        "| Id | Status | Title | Blocked by | Attempts | Failures |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for ticket in tickets:
        lines.append(
            f"| {ticket['id']} | {ticket['status']} | {util.trim(ticket['title'], 60)} | "
            f"{', '.join(ticket['blocked_by']) or '-'} | {ticket['attempts']} | {ticket['failures']} |"
        )
    if not tickets:
        lines.append("| - | - | no tickets yet | - | - | - |")
    lines += ["", "## Open human queue", ""]
    if open_items:
        for item in open_items:
            lines.append(f"- **{item['id']}** {item['title']} (ticket: {item.get('ticket_id') or '-'})")
            if item.get("recommendation"):
                lines.append(f"  - recommendation: {item['recommendation']}")
    else:
        lines.append("None.")
    lines += ["", "## Recent decisions", ""]
    if decisions:
        for decision in decisions:
            lines.append(f"- {decision['id']} [{decision['type']}] {decision['title']}")
    else:
        lines.append("None recorded.")
    lines += [
        "",
        "## Evidence summary",
        "",
        f"- Test evidence: {passed} passing, {failed} failing",
        f"- Review evidence: {len(evidence_reviews)} recorded",
        "",
        "## Suggested skills",
        "",
    ]
    if suggested_skills:
        for skill in suggested_skills:
            lines.append(f"- {skill}")
    else:
        lines.append("- Use the skills routed for the current phase (see `amps route`).")
    if note:
        lines += ["", "## Note from the previous context", "", note]
    lines.append("")
    text = "\n".join(lines)
    ws.save_text("handoff", text)
    if ws.load("state").get("context") is not None:
        state = ws.state()
        state["context"]["handoff_count"] = int(state["context"].get("handoff_count", 0)) + 1
        ws.save_state(state)
    ws.event("handoff_written", actor=actor, note=bool(note))
    return text


def state_machine_next(state):
    from .state_machine import next_phase

    return next_phase(state)


def resume_bundle(ws):
    from . import scheduler
    from .state_machine import next_phase

    state = ws.state()
    tickets_data = ws.load("tickets")
    queue_data = ws.load("queue")
    summary = scheduler.summarize(state, tickets_data, queue_data)
    return {
        "run_id": state["run_id"],
        "goal": state["goal"],
        "kind": state.get("kind"),
        "phase": state["phase"],
        "next_phase": next_phase(state),
        "status": state["status"],
        "effective_status": summary["effective_status"],
        "autonomy": state["autonomy"],
        "next_ticket": summary["next_ticket"],
        "ready_tickets": summary["ready_tickets"],
        "open_human_items": [
            {
                "id": item["id"],
                "title": item["title"],
                "ticket_id": item.get("ticket_id"),
                "recommendation": item.get("recommendation"),
            }
            for item in queue_data.get("items", [])
            if item["status"] == "OPEN"
        ],
        "recent_decisions": ws.load("decisions").get("decisions", [])[-5:],
        "context": context_advice(state),
        "handoff": ws.load_text("handoff") or None,
        "next_action": state.get("next_action"),
        "counters": state.get("counters"),
        "budget": state.get("budget"),
    }


def render_resume(bundle):
    lines = [
        f"# Resume: {bundle['run_id']}",
        "",
        f"- Goal: {bundle['goal']}",
        f"- Kind: {bundle['kind']} | Phase: {bundle['phase']} -> {bundle['next_phase']}",
        f"- Status: {bundle['effective_status']} (stored: {bundle['status']}) | Autonomy: {bundle['autonomy']}",
        f"- Next ticket: {bundle['next_ticket'] or 'none'} | Ready: {', '.join(bundle['ready_tickets']) or 'none'}",
        f"- Context: {bundle['context']['recommendation']} (since reset: {bundle['context']['since_reset']})",
        f"- Next action: {bundle['next_action'] or 'see phase guidance'}",
    ]
    if bundle["open_human_items"]:
        lines += ["", "## Open human decisions", ""]
        for item in bundle["open_human_items"]:
            lines.append(
                f"- {item['id']} {item['title']} (ticket: {item['ticket_id'] or '-'}; "
                f"recommendation: {item['recommendation'] or '-'})"
            )
    if bundle["handoff"]:
        lines += ["", "## Handoff", "", bundle["handoff"],
                  "Note: handoff documents can go stale; run `amps status` to confirm."]
    lines.append("")
    return "\n".join(lines)
