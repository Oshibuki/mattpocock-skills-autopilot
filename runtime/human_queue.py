"""Asynchronous human decision queue (H-xx items).

An escalation never parks the whole run: it only blocks the ticket it points at.
Agents may create items (with a recommendation) but only a human may resolve them.
"""

from . import util
from .errors import ConflictError, NotFoundError, UsageError


def _tickets_by_id(ws):
    return ws.load("tickets")


def escalate(ws, title, question, ticket_id=None, recommendation=None, options=None, created_by="agent"):
    title = (title or "").strip()
    question = (question or "").strip()
    if not title or not question:
        raise UsageError("escalation needs a non-empty --title and --question")
    queue = ws.load("queue")
    item_id = util.next_id(queue, "next_id", "H", width=2)
    tickets_data = None
    if ticket_id is not None:
        tickets_data = _tickets_by_id(ws)
        ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
        if ticket is None:
            raise NotFoundError("ticket not found", ticket=ticket_id)
        if ticket["status"] in ("DONE", "DROPPED"):
            raise UsageError(
                "cannot escalate on a finished ticket",
                ticket=ticket_id,
                status=ticket["status"],
            )
    item = {
        "id": item_id,
        "title": title,
        "question": question,
        "ticket_id": ticket_id,
        "recommendation": recommendation,
        "options": list(options or []),
        "status": "OPEN",
        "created_by": created_by,
        "created_at": util.to_iso(),
        "resolved_at": None,
        "resolution": None,
    }
    queue["items"].append(item)
    ws.save("queue", queue)
    if ticket_id is not None:
        ticket = next(t for t in tickets_data["tickets"] if t["id"] == ticket_id)
        if ticket["status"] != "PARKED":
            ticket["status"] = "BLOCKED_HUMAN"
            ticket["claimed_by"] = None
            ticket["lease"] = None
            ticket["updated_at"] = util.to_iso()
            ws.save("tickets", tickets_data)
    ws.event("human_escalated", item_id=item_id, ticket_id=ticket_id, title=title)
    return item


def list_items(ws, status=None):
    items = ws.load("queue").get("items", [])
    if status:
        return [item for item in items if item["status"] == status]
    return items


def open_items_for_ticket(ws, ticket_id):
    return [
        item
        for item in ws.load("queue").get("items", [])
        if item["status"] == "OPEN" and item.get("ticket_id") == ticket_id
    ]


def resolve(ws, item_id, answer, decided_by="user"):
    answer = (answer or "").strip()
    if not answer:
        raise UsageError("resolution needs a non-empty --answer")
    if decided_by != "user":
        raise UsageError("human queue items can only be resolved by the user", decided_by=decided_by)
    queue = ws.load("queue")
    item = next((entry for entry in queue["items"] if entry["id"] == item_id), None)
    if item is None:
        raise NotFoundError("human queue item not found", item=item_id)
    if item["status"] != "OPEN":
        raise ConflictError("human queue item is already resolved", item=item_id)
    stamp = util.to_iso()
    item["status"] = "RESOLVED"
    item["resolved_at"] = stamp
    item["resolution"] = {"answer": answer, "decided_by": decided_by, "at": stamp}
    ws.save("queue", queue)
    released_ticket = None
    if item.get("ticket_id"):
        tickets_data = ws.load("tickets")
        ticket = next((t for t in tickets_data["tickets"] if t["id"] == item["ticket_id"]), None)
        drop_requested = (
            str(answer).strip().lower() == "drop"
            and "drop" in (item.get("options") or [])
        )
        if ticket is not None and drop_requested and ticket["status"] not in ("DONE", "DROPPED"):
            ticket["status"] = "DROPPED"
            ticket["claimed_by"] = None
            ticket["lease"] = None
            ticket["updated_at"] = stamp
            ws.save("tickets", tickets_data)
        elif ticket is not None and ticket["status"] == "BLOCKED_HUMAN":
            ticket["status"] = "READY"
            ticket["claimed_by"] = None
            ticket["lease"] = None
            ticket["updated_at"] = stamp
            ws.save("tickets", tickets_data)
            released_ticket = ticket["id"]
    ws.event(
        "human_resolved",
        item_id=item_id,
        ticket_id=item.get("ticket_id"),
        released_ticket=released_ticket,
    )
    item["released_ticket"] = released_ticket
    return item
