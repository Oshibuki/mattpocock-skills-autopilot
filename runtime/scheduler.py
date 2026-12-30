"""Ticket scheduler: picks the next claimable ticket and summarizes run progress."""

from collections import Counter

from .state_machine import TERMINAL_TICKET_STATUSES

CLAIMABLE_STATUSES = ("READY", "NEEDS_REPAIR")


def deps_satisfied(ticket, by_id):
    for dep in ticket.get("blocked_by", []):
        dependency = by_id.get(dep)
        if dependency is None or dependency.get("status") not in TERMINAL_TICKET_STATUSES:
            return False
    return True


def is_ready(ticket, by_id, blocked_ids=()):
    if ticket.get("status") not in CLAIMABLE_STATUSES:
        return False
    if ticket["id"] in blocked_ids:
        return False
    return deps_satisfied(ticket, by_id)


def ready_tickets(tickets_data, blocked_ids=()):
    tickets = tickets_data.get("tickets", [])
    by_id = {ticket["id"]: ticket for ticket in tickets}
    ready = [ticket for ticket in tickets if is_ready(ticket, by_id, blocked_ids)]
    ready.sort(key=lambda ticket: (-int(ticket.get("priority", 50)), ticket["id"]))
    return ready


def pick_next(tickets_data, blocked_ids=()):
    ready = ready_tickets(tickets_data, blocked_ids)
    return ready[0] if ready else None


def blocked_report(tickets_data):
    """Explain why non-terminal tickets are not claimable right now."""
    tickets = tickets_data.get("tickets", [])
    by_id = {ticket["id"]: ticket for ticket in tickets}
    report = []
    for ticket in tickets:
        if ticket["status"] in TERMINAL_TICKET_STATUSES:
            continue
        if ticket["status"] == "IN_PROGRESS":
            report.append({"id": ticket["id"], "why": "in progress"})
        elif ticket["status"] == "IN_REVIEW":
            report.append({"id": ticket["id"], "why": "in review"})
        elif ticket["status"] == "BLOCKED_HUMAN":
            report.append({"id": ticket["id"], "why": "blocked on a human decision"})
        elif ticket["status"] == "PARKED":
            report.append({"id": ticket["id"], "why": "parked"})
        elif not deps_satisfied(ticket, by_id):
            waiting = [
                dep
                for dep in ticket.get("blocked_by", [])
                if by_id.get(dep, {}).get("status") not in TERMINAL_TICKET_STATUSES
            ]
            report.append({"id": ticket["id"], "why": "blocked by " + ", ".join(waiting)})
    return report


def summarize(state, tickets_data, queue_data):
    tickets = tickets_data.get("tickets", [])
    counts = Counter(ticket.get("status") for ticket in tickets)
    open_items = [item for item in queue_data.get("items", []) if item.get("status") == "OPEN"]
    blocked_ids = {item["ticket_id"] for item in open_items if item.get("ticket_id")}
    ready = ready_tickets(tickets_data, blocked_ids)
    claimable = bool(ready)

    if state.get("phase") == "DONE" or state.get("status") == "DONE":
        effective = "DONE"
    elif state.get("status") == "ABORTED":
        effective = "ABORTED"
    elif state.get("status") == "BLOCKED" or state.get("budget", {}).get("circuit_open"):
        effective = "BLOCKED"
    elif state.get("phase") == "BUILD":
        if claimable:
            effective = "RUNNING"
        elif open_items:
            effective = "WAITING_HUMAN"
        elif tickets and all(t.get("status") in TERMINAL_TICKET_STATUSES for t in tickets):
            effective = "READY_TO_INTEGRATE"
        else:
            effective = "IDLE"
    else:
        effective = "RUNNING"

    return {
        "effective_status": effective,
        "phase": state.get("phase"),
        "next_phase": None,
        "ticket_counts": dict(counts),
        "total_tickets": len(tickets),
        "ready_tickets": [ticket["id"] for ticket in ready],
        "next_ticket": ready[0]["id"] if ready else None,
        "open_human_items": [item["id"] for item in open_items],
        "blocked": blocked_report(tickets_data),
    }
