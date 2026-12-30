"""Budgets, failure accounting, strategy-switch enforcement and the circuit breaker."""

from . import human_queue, util
from .errors import BudgetError, NotFoundError, UsageError

DEFAULT_MAX_ITERATIONS = 60
DEFAULT_MAX_ATTEMPTS_PER_TICKET = 3
DEFAULT_MAX_TOTAL_FAILURES = 8

FAILURE_TYPES = (
    "model",
    "environment",
    "external_dependency",
    "design",
    "permissions",
    "unclear_acceptance",
    "test_failure",
    "review_rejection",
    "timeout",
)

FAILURE_GUIDANCE = {
    "model": "Re-read the exact failing output and narrow the change. Do not repeat the same attempt.",
    "environment": "Fix or isolate the environment and record it as a fact; do not rewrite product code for an environment failure.",
    "external_dependency": "Put the dependency behind a seam or stub, or escalate. Blind retries will not help.",
    "design": "Record a strategy switch decision with a different approach before claiming the ticket again.",
    "permissions": "Stop and escalate to the human queue for authorization. Do not retry.",
    "unclear_acceptance": "Escalate to the human queue to clarify the acceptance criteria.",
    "test_failure": "Inspect the failing assertion; fix the cause in the implementation, not the test.",
    "review_rejection": "Address the review notes. If you disagree, record a precedent decision and escalate.",
    "timeout": "Shrink the claimed scope or check the external service; record what timed out.",
}


def _open_circuit(state, reason):
    state["budget"]["circuit_open"] = True
    state["budget"]["opened_reason"] = reason
    state["budget"]["opened_at"] = util.to_iso()
    state["status"] = "BLOCKED"


def open_circuit(ws, reason):
    state = ws.state()
    _open_circuit(state, reason)
    ws.save_state(state)
    ws.event("circuit_opened", reason=reason)
    return state


def ensure_not_blocked(state):
    if state["budget"].get("circuit_open"):
        raise BudgetError(
            "circuit breaker is open: a human must run `amps breaker reset`",
            reason=state["budget"].get("opened_reason"),
        )


def record_claim(ws):
    """Count one execution iteration and enforce the run iteration budget."""
    state = ws.state()
    ensure_not_blocked(state)
    state["counters"]["iterations"] += 1
    state["context"]["since_reset"] = int(state["context"].get("since_reset", 0)) + 1
    if state["counters"]["iterations"] > state["budget"]["max_iterations"]:
        reason = (
            f"iteration budget exhausted ({state['counters']['iterations']}/"
            f"{state['budget']['max_iterations']})"
        )
        _open_circuit(state, reason)
        ws.save_state(state)
        ws.event("circuit_opened", reason=reason)
        raise BudgetError(reason)
    ws.save_state(state)
    return state


def record_failure(ws, ticket_id, failure_type, reason):
    """Account a failed attempt. May set the strategy-switch flag, park the ticket or open the circuit."""
    if failure_type not in FAILURE_TYPES:
        raise UsageError(
            "unknown failure type",
            failure_type=failure_type,
            allowed=list(FAILURE_TYPES),
        )
    if not (reason or "").strip():
        raise UsageError("failure needs a non-empty --reason")

    state = ws.state()
    tickets_data = ws.load("tickets")
    ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)

    stamp = util.to_iso()
    ticket["failures"] = int(ticket.get("failures", 0)) + 1
    ticket["last_failure"] = {"type": failure_type, "reason": reason, "at": stamp}
    ticket["updated_at"] = stamp
    state["counters"]["total_failures"] = int(state["counters"].get("total_failures", 0)) + 1

    max_attempts = state["budget"]["max_attempts_per_ticket"]
    parked = False
    escalation = None
    strategy_required = False

    if ticket["failures"] >= max_attempts:
        ticket["status"] = "PARKED"
        ticket["claimed_by"] = None
        ticket["lease"] = None
        ticket["strategy_switch_required"] = False
        parked = True
    elif ticket["failures"] == max_attempts - 1:
        ticket["strategy_switch_required"] = True
        strategy_required = True

    ws.save("tickets", tickets_data)

    if parked:
        existing = human_queue.open_items_for_ticket(ws, ticket_id)
        if existing:
            escalation = existing[0]
        else:
            escalation = human_queue.escalate(
                ws,
                title=f"Ticket {ticket_id} exhausted {max_attempts} failed attempts",
                question=(
                    f"{ticket_id} failed {ticket['failures']} times. Last failure "
                    f"({failure_type}): {reason}. Clarify the acceptance criteria, split the ticket, "
                    "or drop it; then unpark the ticket."
                ),
                ticket_id=ticket_id,
                recommendation="Clarify or split the ticket before resuming; do not retry unchanged.",
                options=["clarify", "split", "drop"],
                created_by="runtime",
            )

    circuit_open = False
    if state["counters"]["total_failures"] >= state["budget"]["max_total_failures"]:
        circuit_reason = (
            f"total failure budget exhausted ({state['counters']['total_failures']}/"
            f"{state['budget']['max_total_failures']})"
        )
        _open_circuit(state, circuit_reason)
        circuit_open = True
        ws.event("circuit_opened", reason=circuit_reason)

    ws.save_state(state)
    ws.event(
        "ticket_failed",
        ticket_id=ticket_id,
        failure_type=failure_type,
        reason=reason,
        failures=ticket["failures"],
        parked=parked,
        strategy_switch_required=strategy_required,
    )

    next_step = "retry"
    if parked:
        next_step = "wait_for_human"
    elif strategy_required:
        next_step = "switch_strategy"
    if circuit_open:
        next_step = "circuit_open"

    return {
        "ticket_id": ticket_id,
        "failures": ticket["failures"],
        "last_failure": ticket["last_failure"],
        "parked": parked,
        "escalation": escalation["id"] if escalation else None,
        "strategy_switch_required": strategy_required,
        "circuit_open": circuit_open,
        "next_step": next_step,
        "guidance": FAILURE_GUIDANCE[failure_type],
    }


def reset_breaker(ws):
    state = ws.state()
    reason = str(state["budget"].get("opened_reason") or "")
    if "iteration budget" in reason:
        state["counters"]["iterations"] = 0
        state["context"]["since_reset"] = 0
    if "failure" in reason:
        state["counters"]["total_failures"] = 0
    state["budget"]["circuit_open"] = False
    state["budget"]["opened_reason"] = None
    state["budget"]["opened_at"] = None
    if state["status"] == "BLOCKED":
        state["status"] = "ACTIVE"
    ws.save_state(state)
    ws.event("circuit_reset")
    return state
