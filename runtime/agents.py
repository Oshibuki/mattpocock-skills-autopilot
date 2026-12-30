"""Agent registry and role rules for single and multi-agent runs."""

import re

from . import util
from .errors import NotFoundError, UsageError

ROLES = ("coordinator", "builder", "architect", "reviewer", "researcher")
CLAIM_ROLES = ("builder", "architect", "coordinator")
REVIEW_ROLES = ("reviewer", "architect")
AGENT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$")


def list_agents(ws):
    return ws.load("agents").get("agents", [])


def find_agent(ws, agent_id):
    for agent in list_agents(ws):
        if agent["id"] == agent_id:
            return agent
    return None


def register_agent(ws, agent_id, role):
    if role not in ROLES:
        raise UsageError("unknown agent role", role=role, allowed=list(ROLES))
    if not isinstance(agent_id, str) or not AGENT_ID_PATTERN.match(agent_id):
        raise UsageError(
            "invalid agent id: must match [a-zA-Z0-9][a-zA-Z0-9._-]{1,63}", agent=agent_id
        )
    data = ws.load("agents")
    existing = next((agent for agent in data["agents"] if agent["id"] == agent_id), None)
    if existing:
        if existing["role"] != role:
            raise UsageError(
                "agent already registered with a different role",
                agent=agent_id,
                existing_role=existing["role"],
                requested_role=role,
            )
        return existing
    record = {"id": agent_id, "role": role, "registered_at": util.to_iso()}
    data["agents"].append(record)
    ws.save("agents", data)
    return record


def require_agent(ws, agent_id):
    agent = find_agent(ws, agent_id)
    if not agent:
        raise NotFoundError(
            "agent is not registered (run `amps agent register --id ... --role ...`)",
            agent=agent_id,
        )
    return agent


def require_role(ws, agent_id, roles, action):
    agent = require_agent(ws, agent_id)
    if agent["role"] not in roles:
        raise UsageError(
            f"agent role '{agent['role']}' may not {action}",
            agent=agent_id,
            role=agent["role"],
            allowed_roles=list(roles),
        )
    return agent
