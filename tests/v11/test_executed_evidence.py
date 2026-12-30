"""Regression tests for audit finding P0-4: Runtime-executed evidence and version binding."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from runtime.api import Runtime
from runtime.errors import ConflictError, GateError, PermissionError_
from tests.helpers import REPO_ROOT, RuntimeTestCase, ensure_passing_test_file


SAFE_TEST_COMMAND = [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "no_such_test_*.py"]


def git(project, *args):
    return subprocess.run(
        ["git", *args], cwd=str(project), capture_output=True, text=True, check=True
    ).stdout.strip()


class ExecutedEvidenceTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@local")
        (self.repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(self.repo, "add", "app.py")
        git(self.repo, "commit", "-q", "-m", "initial")
        ensure_passing_test_file(self.repo)
        self.rt = Runtime(self.repo, role="human")
        self.reach_build(kind="feature")

    def test_evidence_run_executes_command_binds_git_version_and_passes_gates(self):
        self.rt.claim("builder-1", "T-001")
        item = self.rt.evidence_run("builder-1", "T-001", SAFE_TEST_COMMAND)
        self.assertEqual(item["evidence_type"], "runtime_executed")
        self.assertTrue(item["submission_eligible"])
        self.assertTrue(item["signature"])
        self.assertEqual(item["exit_code"], 0)
        self.assertEqual(item["status"], "pass")
        self.assertEqual(len(item["stdout_hash"]), 64)
        self.assertEqual(len(item["stderr_hash"]), 64)
        self.assertEqual(item["version"]["git_commit"], git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(item["version"]["git_tree"], git(self.repo, "rev-parse", "HEAD^{tree}"))
        self.assertTrue(item["version"]["workspace_tree"])
        self.assertTrue(item["started_at"] and item["finished_at"])
        ticket = self.rt.submit("builder-1", "T-001")
        self.assertEqual(ticket["status"], "IN_REVIEW")
        result = self.rt.review("reviewer-1", "T-001", "pass", "runtime evidence matches HEAD")
        self.assertTrue(result["done"])

    def test_reported_evidence_cannot_submit_or_review(self):
        self.rt.claim("builder-1", "T-001")
        item = self.rt.evidence_add("builder-1", "T-001", command="pytest", exit_code=0)
        self.assertEqual(item["evidence_type"], "reported")
        self.assertFalse(item["submission_eligible"])
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", "T-001")

    def test_evidence_run_rejects_unlisted_and_high_risk_commands(self):
        self.rt.claim("builder-1", "T-001")
        with self.assertRaises(PermissionError_):
            self.rt.evidence_run("builder-1", "T-001", ["sh", "-c", "echo pwned"])
        with self.assertRaises(PermissionError_):
            self.rt.evidence_run("builder-1", "T-001", ["git", "push", "origin", "main"])
        with self.assertRaises(PermissionError_):
            self.rt.evidence_run("builder-1", "T-001", ["rm", "-rf", "."])

    def test_evidence_run_restricts_cwd_and_filters_environment(self):
        self.rt.claim("builder-1", "T-001")
        with self.assertRaises(Exception):
            self.rt.evidence_run("builder-1", "T-001", SAFE_TEST_COMMAND, cwd="/etc")
        from runtime import executor

        child_env = executor.build_child_env(
            self.repo,
            {
                "AMPS_HUMAN_TOKEN": "secret",
                "AMPS_IDENTITY_TOKEN": "secret",
                "PYTHONPATH": "/attacker/controlled",
                "PATH": "/attacker/bin:/usr/bin",
            },
        )
        self.assertNotIn("AMPS_HUMAN_TOKEN", child_env)
        self.assertNotIn("AMPS_IDENTITY_TOKEN", child_env)
        self.assertNotIn("PYTHONPATH", child_env)
        self.assertEqual(child_env["PATH"], executor.SAFE_PATH)

    def test_forged_runtime_evidence_is_rejected(self):
        self.rt.claim("builder-1", "T-001")
        self.rt.evidence_run("builder-1", "T-001", SAFE_TEST_COMMAND)
        tests_path = self.rt.ws.path("tests")
        data = json.loads(tests_path.read_text(encoding="utf-8"))
        data["items"][-1]["signature"] = None
        util = __import__("runtime.util", fromlist=["atomic_write_json"])
        util.atomic_write_json(tests_path, data)
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", "T-001")

    def test_code_version_change_invalidates_evidence(self):
        self.rt.claim("builder-1", "T-001")
        self.rt.evidence_run("builder-1", "T-001", SAFE_TEST_COMMAND)
        (self.repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", "T-001")

    def test_evidence_run_requires_in_progress_claimant(self):
        with self.assertRaises((ConflictError, PermissionError_)):
            self.rt.evidence_run("builder-1", "T-001", SAFE_TEST_COMMAND)
        self.rt.claim("builder-1", "T-001")
        with self.assertRaises((ConflictError, PermissionError_)):
            self.rt.evidence_run("builder-2", "T-001", SAFE_TEST_COMMAND)

    def test_cli_evidence_run_accepts_argv_after_double_dash(self):
        from tests.v11.test_identity_permissions import issue_credential, run_cli

        token = issue_credential(self.repo, "builder-1", "builder")
        env = {"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "builder-1", "AMPS_IDENTITY_TOKEN": token}
        claim = run_cli(self.repo, "--json", "claim", "T-001", "--agent", "builder-1", env_extra=env)
        self.assertEqual(claim.returncode, 0, claim.stdout)
        result = run_cli(
            self.repo, "--json", "evidence", "run", "--ticket", "T-001", "--agent", "builder-1",
            "--", *SAFE_TEST_COMMAND, env_extra=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["data"]["evidence_type"], "runtime_executed")


if __name__ == "__main__":
    unittest.main()
