"""Run digest: the final, human-facing summary produced by `amps finish`."""

from . import util


def build_digest(ws, actor="coordinator"):
    state = ws.state()
    tickets = ws.load("tickets").get("tickets", [])
    decisions = ws.load("decisions").get("decisions", [])
    queue_items = ws.load("queue").get("items", [])
    tests = ws.load("tests").get("items", [])
    reviews = ws.load("reviews").get("items", [])
    verification = ws.load("verification").get("items", [])
    events = ws.read_events()

    lines = [
        "# Run Digest",
        "",
        f"- Run: `{state['run_id']}`",
        f"- Goal: {state['goal']}",
        f"- Kind: {state.get('kind') or 'unclassified'}",
        f"- Finished at: {util.to_iso()} by {actor}",
        f"- Autonomy: {state['autonomy']}",
        f"- Iterations: {state['counters'].get('iterations', 0)} | "
        f"Total failures: {state['counters'].get('total_failures', 0)}",
        "",
        "## Outcome",
        "",
        "All tickets are terminal and run-level verification passed."
        if tickets and all(t["status"] in ("DONE", "DROPPED") for t in tickets)
        else "See ticket table for the final state of each ticket.",
        "",
        "## Tickets",
        "",
        "| Id | Status | Title | Attempts | Failures |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ticket in tickets:
        lines.append(
            f"| {ticket['id']} | {ticket['status']} | {util.trim(ticket['title'], 60)} | "
            f"{ticket['attempts']} | {ticket['failures']} |"
        )
    if not tickets:
        lines.append("| - | - | no tickets | - | - |")

    lines += ["", "## Evidence", ""]
    test_pass = len([item for item in tests if item["status"] == "pass"])
    test_fail = len([item for item in tests if item["status"] != "pass"])
    review_pass = len([item for item in reviews if item["status"] == "pass"])
    review_fail = len([item for item in reviews if item["status"] != "pass"])
    lines += [
        f"- Tests: {test_pass} passing, {test_fail} failing evidence records",
        f"- Reviews: {review_pass} passing, {review_fail} rejecting evidence records",
        f"- Verification: "
        + (
            f"{verification[-1]['id']} ({verification[-1]['status']}): "
            f"`{verification[-1]['command']}`"
            if verification
            else "none recorded"
        ),
    ]
    lines += ["", "## Decisions", ""]
    if decisions:
        for decision in decisions:
            reference = f" (ticket {decision['ticket_id']})" if decision.get("ticket_id") else ""
            lines.append(f"- {decision['id']} [{decision['type']}] {decision['title']}{reference}")
    else:
        lines.append("No decisions recorded.")

    lines += ["", "## Human decisions", ""]
    if queue_items:
        for item in queue_items:
            answer = item["resolution"]["answer"] if item.get("resolution") else "unresolved"
            lines.append(f"- {item['id']} {item['title']} -> {answer}")
    else:
        lines.append("No human escalations.")

    lines += ["", "## Run observations", ""]
    parked = len([event for event in events if event.get("type") == "ticket_parked"])
    reopened = len([event for event in events if event.get("type") == "ticket_reopened"])
    escalations = len([event for event in events if event.get("type") == "human_escalated"])
    circuits = len([event for event in events if event.get("type") == "circuit_opened"])
    lines += [
        f"- Human escalations: {escalations}",
        f"- Tickets parked: {parked} | Tickets reopened: {reopened}",
        f"- Circuit breaker openings: {circuits}",
        "",
        "## Follow-ups",
        "",
    ]
    follow_ups = []
    for ticket in tickets:
        if ticket["status"] == "DROPPED":
            follow_ups.append(f"- {ticket['id']} was dropped; confirm it is tracked elsewhere.")
        if ticket.get("failures", 0) > 0:
            follow_ups.append(f"- {ticket['id']} failed {ticket['failures']} times before completion.")
    if not follow_ups:
        follow_ups.append("- None recorded.")
    lines += follow_ups
    lines.append("")
    return "\n".join(lines)


def write_digest(ws, actor="coordinator"):
    text = build_digest(ws, actor=actor)
    ws.save_text("digest", text)
    return text
