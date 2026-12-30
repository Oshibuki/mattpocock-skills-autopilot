"""Permission gate: safe local actions, repo policy, and human-granted authorizations.

Rules enforced here:

- Safe local actions (editing files, local commits, running tests) never need a grant.
- Gated actions (git push, remote issue creation, merge to main, data deletion,
  deploy, credentials) need a matching authorization from authorizations.json or
  a matching rule in the human-owned policy.json.
- Unknown actions fail closed.
- Authorizations are only created by the human-only `amps authorize` command.
  Authorizations never live in state.json; injecting fields into state has no effect.
- An authorization is valid only for its action, branch pattern, repository and
  expiry. `granted_by` must be "user" and `source` must be "explicit_user_instruction".
"""

import fnmatch

from . import util
from .errors import ConflictError, NotFoundError, StateError, UsageError

SAFE_ACTIONS = (
    "local_edit",
    "local_commit",
    "local_issue_create",
    "run_tests",
    "read_files",
    "write_files",
    "local_branch",
    "create_worktree",
)

GATED_ACTIONS = (
    "git_push",
    "remote_issue_create",
    "merge_to_main",
    "delete_data",
    "deploy",
    "access_credentials",
    "run_untrusted_command",
)

ALL_ACTIONS = SAFE_ACTIONS + GATED_ACTIONS


def _matches(rule, action, branch, repo):
    if rule.get("action") != action:
        return False
    pattern = rule.get("branch_pattern")
    if pattern:
        if not branch or not fnmatch.fnmatch(branch, pattern):
            return False
    required_repo = rule.get("repo")
    if required_repo and required_repo != "*":
        if not repo or repo != required_repo:
            return False
    return True


def authorize(ws, action, branch_pattern=None, repo=None, expires="end_of_task", note=None):
    if action not in GATED_ACTIONS:
        raise UsageError(
            "only gated actions can be authorized",
            action=action,
            allowed=list(GATED_ACTIONS),
        )
    if expires != "end_of_task":
        try:
            expiry = util.parse_iso(expires)
        except Exception as exc:  # noqa: BLE001 - re-raised as usage error
            raise UsageError(
                "expires must be 'end_of_task' or an ISO-8601 timestamp",
                expires=expires,
            ) from exc
        if expiry <= util.now_utc():
            raise UsageError("authorization expiry must be in the future", expires=expires)
    data = ws.load("authorizations")
    auth_id = util.next_id(data, "next_id", "A", width=2)
    record = {
        "id": auth_id,
        "action": action,
        "granted_by": "user",
        "source": "explicit_user_instruction",
        "branch_pattern": branch_pattern,
        "repo": repo,
        "expires": expires,
        "note": note,
        "granted_at": util.to_iso(),
        "revoked": False,
        "revoked_at": None,
    }
    data["authorizations"].append(record)
    ws.save("authorizations", data)
    ws.event("authorization_granted", id=auth_id, action=action, branch_pattern=branch_pattern, repo=repo)
    return record


def list_authorizations(ws):
    return ws.load("authorizations").get("authorizations", [])


def revoke_authorization(ws, auth_id):
    data = ws.load("authorizations")
    record = next((item for item in data["authorizations"] if item["id"] == auth_id), None)
    if record is None:
        raise NotFoundError("authorization not found", id=auth_id)
    if record["revoked"]:
        raise ConflictError("authorization is already revoked", id=auth_id)
    record["revoked"] = True
    record["revoked_at"] = util.to_iso()
    ws.save("authorizations", data)
    ws.event("authorization_revoked", id=auth_id, action=record["action"])
    return record


def _expiry_ok(expires, state, now):
    if expires == "end_of_task":
        return state.get("status") not in ("DONE", "ABORTED")
    try:
        return util.parse_iso(expires) > now
    except (StateError, ValueError, TypeError):
        return False


def check_gate(ws, action, branch=None, repo=None, ticket_id=None, audit=True):
    """Return {allowed, reason, action, source, authorization_id}. Never raises on denial."""
    state = ws.state()
    now = util.now_utc()
    result = {
        "action": action,
        "allowed": False,
        "reason": "",
        "source": None,
        "authorization_id": None,
        "branch": branch,
        "repo": repo,
        "ticket_id": ticket_id,
    }

    if action in SAFE_ACTIONS:
        result.update(allowed=True, reason="safe local action", source="policy_builtin")
    elif action not in GATED_ACTIONS:
        result.update(allowed=False, reason="unknown action: fail closed")
    else:
        try:
            records = list_authorizations(ws)
            policy = ws.load("policy") or {}
            if not isinstance(records, list) or not isinstance(policy, dict):
                raise StateError("authorization or policy document is not an object")
        except (StateError, ValueError, TypeError, KeyError) as exc:
            result.update(
                allowed=False,
                reason="malformed authorization or policy configuration; fail closed",
            )
            if audit:
                ws.event("gate_checked", action=action, allowed=False, source="malformed_config",
                         branch=branch, repo=repo, ticket_id=ticket_id)
            return result
        matched = None
        for record in records:
            if not isinstance(record, dict) or record.get("revoked"):
                continue
            if record.get("granted_by") != "user" or record.get("source") != "explicit_user_instruction":
                continue
            if not _matches(record, action, branch, repo):
                continue
            if not _expiry_ok(record.get("expires", ""), state, now):
                continue
            matched = record
            break
        if matched is not None:
            result.update(
                allowed=True,
                reason="explicit user authorization",
                source="explicit_user_instruction",
                authorization_id=matched["id"],
            )
        else:
            rules = policy.get("rules", [])
            if not isinstance(rules, list):
                result.update(allowed=False, reason="malformed policy rules; fail closed")
            else:
                for rule in rules:
                    if isinstance(rule, dict) and _matches(rule, action, branch, repo):
                        result.update(
                            allowed=True,
                            reason="repository policy",
                            source="repo_policy",
                        )
                        break
                else:
                    result.update(
                        allowed=False,
                        reason="no matching authorization or repository policy",
                    )

    if audit:
        ws.event(
            "gate_checked",
            action=action,
            allowed=result["allowed"],
            source=result["source"],
            authorization_id=result["authorization_id"],
            branch=branch,
            repo=repo,
            ticket_id=ticket_id,
        )
    return result
