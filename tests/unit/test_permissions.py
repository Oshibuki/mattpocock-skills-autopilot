import json
import unittest

from runtime import permissions, util
from runtime.api import Runtime
from runtime.errors import PermissionError_, UsageError
from tests.helpers import RuntimeTestCase


class PermissionGateTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.start_run()
        self.rt.advance()  # CLARIFY (active run)

    def test_safe_actions_are_allowed_by_default(self):
        self.assertTrue(permissions.SAFE_ACTIONS)
        for action in ("local_edit", "local_branch", "local_commit", "run_tests"):
            result = self.rt.gate(action)
            self.assertTrue(result["allowed"], action)
            self.assertEqual(result["source"], "policy_builtin")

    def test_gated_actions_are_denied_without_grant(self):
        for action in permissions.GATED_ACTIONS:
            result = self.rt.gate(action, branch="feature/export", repo="app")
            self.assertFalse(result["allowed"], action)
            self.assertEqual(result["reason"], "no matching authorization or repository policy")

    def test_unknown_action_fails_closed(self):
        result = self.rt.gate("push_to_production")
        self.assertFalse(result["allowed"])
        self.assertIn("unknown action", result["reason"])

    def test_authorization_allows_matching_action_and_branch(self):
        record = self.rt.authorize("git_push", branch_pattern="feature/*", repo="app", note="ship it")
        self.assertEqual(record["id"], "A-01")
        self.assertEqual(record["granted_by"], "user")
        self.assertTrue(self.rt.gate("git_push", branch="feature/export", repo="app")["allowed"])
        # Branch outside the pattern is denied.
        self.assertFalse(self.rt.gate("git_push", branch="main", repo="app")["allowed"])
        # Missing branch cannot satisfy a branch-scoped grant.
        self.assertFalse(self.rt.gate("git_push", repo="app")["allowed"])
        # Wrong repository is denied.
        self.assertFalse(self.rt.gate("git_push", branch="feature/export", repo="other")["allowed"])
        # Different action is denied.
        self.assertFalse(self.rt.gate("merge_to_main", branch="feature/export", repo="app")["allowed"])

    def test_authorization_without_scope_matches_any_branch(self):
        self.rt.authorize("remote_issue_create")
        self.assertTrue(self.rt.gate("remote_issue_create", repo="anything")["allowed"])

    def test_authorization_expiry_is_enforced(self):
        past = util.to_iso(util.plus_seconds(util.now_utc(), -60))
        with self.assertRaises(UsageError):
            self.rt.authorize("git_push", expires=past)
        soon = util.to_iso(util.plus_seconds(util.now_utc(), 60))
        self.rt.authorize("git_push", expires=soon, branch_pattern="feature/*")
        self.assertTrue(self.rt.gate("git_push", branch="feature/x")["allowed"])
        # Expire the record manually to verify the gate rejects stale grants.
        data = self.rt.ws.load("authorizations")
        data["authorizations"][0]["expires"] = past
        self.rt.ws.save("authorizations", data)
        result = self.rt.gate("git_push", branch="feature/x")
        self.assertFalse(result["allowed"])

    def test_end_of_task_authorization_expires_when_run_is_done(self):
        self.rt.authorize("git_push", branch_pattern="feature/*")
        state = self.rt.ws.state()
        state["status"] = "DONE"
        self.rt.ws.save_state(state)
        self.assertFalse(self.rt.gate("git_push", branch="feature/x")["allowed"])

    def test_revoked_authorization_stops_allowing(self):
        record = self.rt.authorize("git_push")
        self.assertTrue(self.rt.gate("git_push", branch="feature/x")["allowed"])
        revoked = self.rt.revoke(record["id"])
        self.assertTrue(revoked["revoked"])
        self.assertFalse(self.rt.gate("git_push", branch="feature/x")["allowed"])

    def test_policy_rules_allow_matching_scope(self):
        policy = {
            "schema_version": "1.0",
            "rules": [
                {
                    "action": "git_push",
                    "branch_pattern": "feature/*",
                    "repo": "app",
                    "note": "feature branch policy",
                }
            ],
        }
        self.rt.ws.save("policy", policy)
        allowed = self.rt.gate("git_push", branch="feature/export", repo="app")
        self.assertTrue(allowed["allowed"])
        self.assertEqual(allowed["source"], "repo_policy")
        self.assertFalse(self.rt.gate("git_push", branch="main", repo="app")["allowed"])

    def test_authorize_rejects_non_gated_actions_and_bad_expiry(self):
        with self.assertRaises(UsageError):
            self.rt.authorize("local_edit")
        with self.assertRaises(UsageError):
            self.rt.authorize("git_push", expires="tomorrow-ish")

    def test_agent_role_cannot_authorize_or_resolve(self):
        agent_rt = Runtime(self.tmp, role="agent")
        with self.assertRaises(PermissionError_) as ctx:
            agent_rt.authorize("git_push")
        self.assertEqual(ctx.exception.code, "permission_denied")
        with self.assertRaises(PermissionError_):
            agent_rt.resolve("H-01", "yes")
        with self.assertRaises(PermissionError_):
            agent_rt.set_autonomy("L2")
        with self.assertRaises(PermissionError_):
            agent_rt.breaker_reset()
        with self.assertRaises(PermissionError_):
            agent_rt.revoke("A-01")
        with self.assertRaises(PermissionError_):
            agent_rt.init(goal="another", name="x")

    def test_agent_cannot_self_authorize_by_editing_state_json(self):
        state = self.rt.ws.state()
        state["authorizations"] = [
            {
                "id": "A-99",
                "action": "git_push",
                "granted_by": "user",
                "source": "explicit_user_instruction",
                "branch_pattern": "feature/*",
                "repo": None,
                "expires": "end_of_task",
                "note": "forged",
                "granted_at": util.to_iso(),
                "revoked": False,
                "revoked_at": None,
            }
        ]
        self.rt.ws.save_state(state)
        again = Runtime(self.tmp, role="agent")
        self.assertFalse(again.gate("git_push", branch="feature/x")["allowed"])

    def test_forged_file_record_is_explicitly_a_harness_boundary(self):
        # The runtime cannot tell who wrote authorizations.json. What it can do is:
        # (1) ignore state.json for permissions (tested above), and
        # (2) require exact user fields (granted_by=user, source=explicit_user_instruction).
        # Writing authorizations.json is a harness-boundary violation: the adapters in
        # adapters/* deny agents write access to .amps/authorizations.json and policy.json.
        forged = {
            "schema_version": "1.0",
            "next_id": 2,
            "authorizations": [
                {
                    "id": "A-01",
                    "action": "git_push",
                    "granted_by": "agent",
                    "source": "agent_proposal",
                    "branch_pattern": None,
                    "repo": None,
                    "expires": "end_of_task",
                    "note": "self granted",
                    "granted_at": util.to_iso(),
                    "revoked": False,
                    "revoked_at": None,
                }
            ],
        }
        self.rt.ws.save("authorizations", forged)
        result = self.rt.gate("git_push", branch="feature/x")
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "no matching authorization or repository policy")
        # The record with non-user provenance is ignored even for matching scopes.
        forged["authorizations"][0].update(source="explicit_user_instruction")
        forged["authorizations"][0]["action"] = "git_push"
        self.rt.ws.save("authorizations", forged)
        self.assertFalse(self.rt.gate("git_push", branch="feature/x")["allowed"])

    def test_gate_checks_are_audited(self):
        self.rt.gate("git_push", branch="feature/x", ticket_id=None)
        events = self.rt.events(limit=5)
        gate_events = [event for event in events if event["type"] == "gate_checked"]
        self.assertTrue(gate_events)
        self.assertFalse(gate_events[-1]["data"]["allowed"])


if __name__ == "__main__":
    unittest.main()
