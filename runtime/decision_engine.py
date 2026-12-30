"""Decision ledger: fact, precedent, reversible and one-way-door decisions.

A decision is not an authorization. Agents may propose authorizations through the
human queue; they cannot record an authorization in the ledger.
"""

from . import human_queue, util
from .errors import NotFoundError, UsageError

DECISION_TYPES = ("fact", "precedent", "reversible", "one_way_door")
TAGS = ("strategy_switch",)


def add_decision(
    ws,
    type,
    title,
    body,
    ticket_id=None,
    source=None,
    basis=None,
    evidence=None,
    tag=None,
    actor="agent",
):
    if type not in DECISION_TYPES:
        raise UsageError(
            "unknown decision type",
            type=type,
            allowed=list(DECISION_TYPES),
            hint="authorization is not a decision type: authorizations come from `amps authorize` only",
        )
    if not (title or "").strip() or not (body or "").strip():
        raise UsageError("decision needs a non-empty --title and --body")
    if tag is not None and tag not in TAGS:
        raise UsageError("unknown decision tag", tag=tag, allowed=list(TAGS))
    if not (actor or "").strip():
        raise UsageError("decision needs an --actor")

    if ticket_id is not None:
        tickets = ws.load("tickets").get("tickets", [])
        if not any(t["id"] == ticket_id for t in tickets):
            raise NotFoundError("ticket not found", ticket=ticket_id)

    if type == "fact":
        if not (source or "").strip():
            raise UsageError(
                "fact decisions need --source (where the fact was looked up: path, command, or URL)"
            )
    elif type == "precedent":
        if not (basis or "").strip():
            raise UsageError("precedent decisions need --basis (the existing convention or ADR followed)")

    human_item = None
    if type == "one_way_door":
        item = human_queue.escalate(
            ws,
            title=f"One-way-door decision: {title}",
            question=body,
            ticket_id=ticket_id,
            recommendation=None,
            options=[],
            created_by=actor,
        )
        human_item = item["id"]

    data = ws.load("decisions")
    decision_id = util.next_id(data, "next_id", "D", width=2)
    decision = {
        "id": decision_id,
        "type": type,
        "title": title.strip(),
        "body": body,
        "ticket_id": ticket_id,
        "source": source,
        "basis": basis,
        "evidence": list(evidence or []),
        "human_item": human_item,
        "tag": tag,
        "actor": actor,
        "created_at": util.to_iso(),
    }
    data["decisions"].append(decision)
    ws.save("decisions", data)

    if tag == "strategy_switch" and ticket_id:
        tickets_data = ws.load("tickets")
        ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
        if ticket is not None and ticket.get("strategy_switch_required"):
            ticket["strategy_switch_required"] = False
            ticket["updated_at"] = util.to_iso()
            ws.save("tickets", tickets_data)

    state = ws.state()
    state["context"]["since_reset"] = int(state["context"].get("since_reset", 0)) + 1
    ws.save_state(state)
    ws.event("decision_recorded", id=decision_id, type=type, ticket_id=ticket_id, tag=tag)
    return decision


def list_decisions(ws):
    return ws.load("decisions").get("decisions", [])
