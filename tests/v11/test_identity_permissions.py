"""Regression tests for audit findings P0-2 and P1: identity, roles and permissions."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from runtime import harness_config
from runtime.api import Runtime
from runtime.errors import PermissionError_, UsageError
from tests.helpers import REPO_ROOT, run_executed_evidence, RuntimeTestCase


def run_cli(project, *args, env_extra=None, clear_role=False):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    for key in ("AMPS_ROLE", "AMPS_HUMAN_TOKEN", "AMPS_IDENTITY_TOKEN", "AMPS_AGENT_ID", "AMPS_INSTALL_CODE"):
        env.pop(key, None)
    env["AMPS_INSTALL_CODE"] = "amps-test-install-code"
    agent_mode = env_extra and ("AMPS_IDENTITY_TOKEN" in env_extra or "AMPS_ROLE" in env_extra)
    if not clear_role and not agent_mode:
        human_token = project / ".amps" / "trust" / "human.token"
        if human_token.exists():
            env["AMPS_HUMAN_TOKEN"] = human_token.read_text(encoding="utf-8").strip()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "runtime.loop", "--project", str(project), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def issue_credential(project, agent_id, role):
    result = run_cli(project, "--json", "identity", "issue", "--agent", agent_id, "--role", role)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["data"]["token"]


class IdentityAndPermissionRegressionTest(RuntimeTestCase):
    def test_default_role_is_fail_closed(self):
        """Without a trusted identity source, human-only commands must be denied."""
        result = run_cli(self.tmp, "--json", "init", "--goal", "x")
        self.assertEqual(result.returncode, 0, result.stdout)
        result = run_cli(self.tmp, "--json", "authorize", "--action", "git_push", clear_role=True)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")
        with self.assertRaises(PermissionError_):
            Runtime(self.tmp)

    def test_agent_cannot_register_reviewer(self):
        """An agent process must not be able to create its own reviewer identity."""
        agent = Runtime(self.tmp, role="agent")
        with self.assertRaises(PermissionError_):
            agent.register_agent("fake-reviewer", "reviewer")

    def test_agent_cannot_register_reviewer_via_cli(self):
        """A signed builder credential must not register a reviewer identity."""
        self.rt.init(goal="x")
        token = issue_credential(self.tmp, "builder-1", "builder")
        result = run_cli(
            self.tmp,
            "--json",
            "agent",
            "register",
            "--id",
            "fake-reviewer",
            "--role",
            "reviewer",
            env_extra={"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "builder-1", "AMPS_IDENTITY_TOKEN": token},
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")

    def test_agent_cannot_impersonate_reviewer_via_cli_flag(self):
        """A signed builder must not review a ticket by passing --agent reviewer-1."""
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        token = issue_credential(self.tmp, "builder-1", "builder")
        result = run_cli(
            self.tmp,
            "--json",
            "review",
            "T-001",
            "--agent",
            "reviewer-1",
            "--verdict",
            "pass",
            "--notes",
            "impersonated",
            env_extra={"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "builder-1", "AMPS_IDENTITY_TOKEN": token},
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")

    def test_identity_env_var_alone_cannot_claim_reviewer_role(self):
        """Setting AMPS_AGENT_ID=reviewer-1 without a signed credential must fail."""
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        result = run_cli(
            self.tmp,
            "--json",
            "review",
            "T-001",
            "--agent",
            "reviewer-1",
            "--verdict",
            "pass",
            "--notes",
            "forged env",
            env_extra={"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "reviewer-1"},
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")

    def test_signed_reviewer_credential_can_review_but_not_impersonate_builder(self):
        """A signed reviewer identity is accepted only for its bound subject and role."""
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        reviewer_token = issue_credential(self.tmp, "reviewer-1", "reviewer")
        env = {"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "reviewer-1", "AMPS_IDENTITY_TOKEN": reviewer_token}
        allowed = run_cli(
            self.tmp,
            "--json",
            "review",
            "T-001",
            "--agent",
            "reviewer-1",
            "--verdict",
            "pass",
            "--notes",
            "signed independent review",
            env_extra=env,
        )
        self.assertEqual(allowed.returncode, 0, allowed.stdout)
        self.assertTrue(json.loads(allowed.stdout)["data"]["done"])
        self.assertEqual(
            json.loads(run_cli(self.tmp, "--json", "identity", "status", env_extra=env).stdout)["data"]["subject"],
            "reviewer-1",
        )

    def test_park_rejects_forged_actor(self):
        """A signed builder must not park a ticket as a coordinator."""
        self.reach_build(kind="feature")
        token = issue_credential(self.tmp, "builder-1", "builder")
        result = run_cli(
            self.tmp,
            "--json",
            "ticket",
            "park",
            "T-001",
            "--reason",
            "blocked",
            "--actor",
            "coord-1",
            env_extra={"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "builder-1", "AMPS_IDENTITY_TOKEN": token},
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")

    def test_trusted_launcher_strips_human_credential(self):
        """amps-agent must issue a signed agent token and remove the human token."""
        self.rt.init(goal="x")
        human_token = (self.tmp / ".amps" / "trust" / "human.token").read_text().strip()
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["AMPS_HUMAN_TOKEN"] = human_token
        launcher = REPO_ROOT / "bin" / "amps-agent"
        child = subprocess.run(
            [str(launcher), "--project", str(self.tmp), "--agent", "builder-1", "--role", "builder", "--",
             sys.executable, "-c",
             "import json,os;print(json.dumps({'human':os.environ.get('AMPS_HUMAN_TOKEN'),"
             "'agent':os.environ.get('AMPS_AGENT_ID'),'token':os.environ.get('AMPS_IDENTITY_TOKEN')}))"],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        self.assertEqual(child.returncode, 0, child.stderr)
        payload = json.loads(child.stdout.strip().splitlines()[-1])
        self.assertIsNone(payload["human"])
        self.assertEqual(payload["agent"], "builder-1")
        self.assertTrue(payload["token"].startswith("v1."))

    def test_restricted_harnesses_are_marked_and_warned(self):
        """Harnesses without role isolation must be marked restricted, never strongly authenticated."""
        self.rt.init(goal="x")
        status = harness_config.status_config(self.tmp, "all", home=self.tmp)
        by_name = {item["harness"]: item for item in status["results"]}
        for name in ("cursor", "gemini", "openhands"):
            self.assertTrue(by_name[name]["restricted"], name)
            self.assertEqual(by_name[name]["identity_mode"], "restricted")
            self.assertFalse(by_name[name]["strong_identity"])
        applied = harness_config.apply_config(self.tmp, "cursor", home=self.tmp)
        self.assertTrue(any("restricted mode" in warning for warning in applied["warnings"]))
        snippet = json.loads(
            (REPO_ROOT / "adapters" / "claude-code" / "settings.amps.snippet.json").read_text()
        )
        self.assertIn("Read(.amps/trust/*)", snippet["permissions"]["deny"])
        self.assertIn("Bash(amps identity:*)", snippet["permissions"]["deny"])

    def test_corrupted_authorization_returns_structured_denial(self):
        """A malformed authorizations.json must produce allowed=False, not an exception."""
        self.rt.init(goal="x")
        auth_path = self.rt.ws.path("authorizations")
        auth_path.write_text("{broken json", encoding="utf-8")
        result = self.rt.gate("git_push")
        self.assertFalse(result["allowed"])
        self.assertIn("malformed", result["reason"].lower())


if __name__ == "__main__":
    unittest.main()
