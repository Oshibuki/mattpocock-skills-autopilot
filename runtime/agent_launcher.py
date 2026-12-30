"""Trusted launcher for agent processes (`amps-agent`).

Only a human session holding AMPS_HUMAN_TOKEN can issue an agent credential.
The child environment receives AMPS_IDENTITY_TOKEN and never AMPS_HUMAN_TOKEN.
"""

import argparse
import os
import subprocess
import sys

from . import agents, identity
from .errors import AmpsError
from .store import Workspace


def launch(project, agent_id, role, ttl_seconds, command, token_only=False):
    ws = Workspace(project)
    with ws.lock():
        identity.verify_human_token(ws, os.environ.get(identity.ENV_HUMAN_TOKEN))
        existing = agents.find_agent(ws, agent_id)
        if existing is None:
            agents.register_agent(ws, agent_id, role)
            ws.event("agent_registered", agent=agent_id, role=role, registered_by="trusted_launcher")
        elif existing["role"] != role:
            raise AmpsError(
                "agent is registered with a different role",
                agent=agent_id,
                existing_role=existing["role"],
                requested_role=role,
            )
        issued = identity.issue_agent_token(ws, agent_id, role, ttl_seconds=ttl_seconds)
    if token_only:
        print(issued["token"])
        return 0
    if not command:
        raise AmpsError("amps-agent requires a command after --")
    child_env = os.environ.copy()
    child_env.pop(identity.ENV_HUMAN_TOKEN, None)
    child_env[identity.ENV_LEGACY_ROLE] = "agent"
    child_env[identity.ENV_AGENT_ID] = agent_id
    child_env[identity.ENV_AGENT_TOKEN] = issued["token"]
    return subprocess.run(command, env=child_env, check=False).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="amps-agent",
        description="Launch an agent process with a signed AMPS identity credential",
    )
    parser.add_argument("--project", default=".", help="project root containing .amps/")
    parser.add_argument("--agent", required=True, help="registered agent id")
    parser.add_argument("--role", required=True, choices=list(agents.ROLES))
    parser.add_argument("--ttl-seconds", type=int, default=identity.DEFAULT_TTL_SECONDS)
    parser.add_argument("--token-only", action="store_true", help="print the signed token and exit")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command and args.command[0] == "--" else args.command
    try:
        return launch(
            args.project,
            args.agent,
            args.role,
            args.ttl_seconds,
            command,
            token_only=args.token_only,
        )
    except AmpsError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
