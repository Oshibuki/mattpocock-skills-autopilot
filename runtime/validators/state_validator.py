"""Schema validation for all state files in a workspace."""

import json
from pathlib import Path

from ..store import Workspace
from .jsonschema_lite import validate

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas"

SCHEMA_FOR_FILE = {
    "state": "state.schema.json",
    "ticket": "ticket.schema.json",
    "decision": "decision.schema.json",
    "queue": "human-queue.schema.json",
    "authorization": "authorization.schema.json",
    "agent": "agent.schema.json",
    "policy": "policy.schema.json",
}

ITEM_LISTS = {
    "tests": "evidence.schema.json",
    "reviews": "evidence.schema.json",
    "verification": "evidence.schema.json",
}

_schema_cache = {}


def load_schema(filename):
    if filename not in _schema_cache:
        path = SCHEMA_DIR / filename
        with path.open("r", encoding="utf-8") as handle:
            _schema_cache[filename] = json.load(handle)
    return _schema_cache[filename]


def validate_object(kind, instance):
    """Validate one object against the schema for `kind` (state, ticket, decision, ...)."""
    filename = SCHEMA_FOR_FILE.get(kind)
    if filename is None:
        raise KeyError(kind)
    return validate(instance, load_schema(filename), path="$")


def validate_workspace(ws):
    """Validate every persisted state file. Returns {ok, errors}."""
    errors = []
    if not ws.dir.exists():
        return {"ok": False, "errors": ["workspace is not initialized"]}

    try:
        state = ws.load("state")
        errors.extend("state: " + e for e in validate_object("state", state))

        tickets = ws.load("tickets")
        for index, ticket in enumerate(tickets.get("tickets", [])):
            errors.extend(
                f"tickets[{index}]: " + e for e in validate_object("ticket", ticket)
            )

        decisions = ws.load("decisions")
        for index, decision in enumerate(decisions.get("decisions", [])):
            errors.extend(
                f"decisions[{index}]: " + e for e in validate_object("decision", decision)
            )

        queue = ws.load("queue")
        for index, item in enumerate(queue.get("items", [])):
            errors.extend(
                f"queue[{index}]: " + e for e in validate_object("queue", item)
            )

        authorizations = ws.load("authorizations")
        for index, record in enumerate(authorizations.get("authorizations", [])):
            errors.extend(
                f"authorizations[{index}]: " + e for e in validate_object("authorization", record)
            )

        agents = ws.load("agents")
        for index, agent in enumerate(agents.get("agents", [])):
            errors.extend(
                f"agents[{index}]: " + e for e in validate_object("agent", agent)
            )

        for name, schema_file in ITEM_LISTS.items():
            container = ws.load(name)
            for index, item in enumerate(container.get("items", [])):
                errors.extend(
                    f"{name}[{index}]: " + e for e in validate(item, load_schema(schema_file))
                )

        policy_path = ws.path("policy")
        if policy_path.exists():
            policy = ws.load("policy")
            errors.extend("policy: " + e for e in validate_object("policy", policy))
    except Exception as exc:  # noqa: BLE001 - validation reports, never crashes
        errors.append(f"validation could not complete: {type(exc).__name__}: {exc}")

    return {"ok": not errors, "errors": errors}


def validate_project(project_root):
    return validate_workspace(Workspace(project_root))
