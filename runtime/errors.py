"""Error types for the AMPS runtime."""


class AmpsError(Exception):
    """Base error for all runtime failures. `code` is stable and machine readable."""

    code = "amps_error"

    def __init__(self, message, **details):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self):
        payload = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class UsageError(AmpsError):
    """The caller passed invalid arguments or called a command out of order."""

    code = "usage_error"


class StateError(AmpsError):
    """The persisted state is missing, corrupted, or inconsistent."""

    code = "state_error"


class TransitionError(AmpsError):
    """A phase or ticket status transition is not allowed."""

    code = "transition_error"


class GateError(AmpsError):
    """A workflow gate or precondition is not satisfied."""

    code = "gate_error"


class PermissionError_(AmpsError):
    """The caller is not allowed to perform a human-only or gated action."""

    code = "permission_denied"


class NotFoundError(AmpsError):
    """A referenced ticket, queue item, agent, or file does not exist."""

    code = "not_found"


class BudgetError(AmpsError):
    """An iteration, attempt, or failure budget is exhausted."""

    code = "budget_exhausted"


class ConflictError(AmpsError):
    """A concurrent change or lease conflict prevents the operation."""

    code = "conflict"
