"""Regression tests for findings from the AMPS v1.1.0 source-level review."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from runtime import identity
from runtime.api import Runtime
from runtime.errors import GateError, PermissionError_
from tests.helpers import REPO_ROOT, RuntimeTestCase, run_executed_evidence
from tests.v11.test_identity_permissions import run_cli


def git(project, *args):
    return subprocess.run(
        ["git", *args], cwd=str(project), capture_output=True, text=True, check=True
    ).stdout.strip()


class SourceReviewStep1Test(RuntimeTestCase):
    """P0: bootstrap identity source and real Harness isolation claims."""

    def test_bootstrap_requires_installer_code(self):
        home = self.tmp / "home"
        home.mkdir()
        fresh = self.tmp / "fresh"
        env = {"HOME": str(home), "AMPS_INSTALL_CODE": ""}
        result = run_cli(fresh, "--json", "init", "--goal", "take over", env_extra=env)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")
        self.assertFalse((fresh / ".amps" / "trust" / "human.token").exists())

    def test_bootstrap_install_code_is_single_use(self):
        home = self.tmp / "home"
        home.mkdir()
        code_file = home / ".amps" / "install.code"
        code_file.parent.mkdir(parents=True)
        code_file.write_text("installer-code-123\n", encoding="utf-8")
        os.chmod(code_file.parent, 0o700)
        os.chmod(code_file, 0o600)
        env = {"HOME": str(home), "AMPS_INSTALL_CODE": ""}
        first = self.tmp / "first"
        second = self.tmp / "second"
        self.assertEqual(run_cli(first, "--json", "init", "--goal", "first", env_extra=env).returncode, 0)
        self.assertTrue((first / ".amps" / "trust" / "human.token").exists())
        self.assertFalse(code_file.exists())
        blocked = run_cli(second, "--json", "init", "--goal", "second", env_extra=env)
        self.assertEqual(blocked.returncode, 2, blocked.stdout)
        self.assertEqual(json.loads(blocked.stdout)["error"]["code"], "permission_denied")

    def test_claude_deny_blocks_bash_trust_read_and_identity_env(self):
        snippet = REPO_ROOT / "adapters" / "claude-code" / "settings.amps.snippet.json"
        deny = json.loads(snippet.read_text(encoding="utf-8"))["permissions"]["deny"]
        for rule in (
            "Bash(cat .amps/trust/*:*)",
            "Bash(amps identity env:*)",
            "Write(.amps/evidence/**)",
            "Write(.amps/worktrees/**)",
        ):
            self.assertIn(rule, deny, rule)

    def test_codex_snippet_restricts_environment_inheritance(self):
        snippet = (REPO_ROOT / "adapters" / "codex" / "config.toml.snippet").read_text(encoding="utf-8")
        self.assertIn('inherit = "core"', snippet)
        self.assertIn("AMPS_HUMAN_TOKEN", snippet)

    def test_no_harness_claims_os_identity_isolation(self):
        from runtime import harness_config

        for name in harness_config.HARNESSES:
            self.assertEqual(harness_config.IDENTITY_MODE[name], "restricted", name)
        self.assertIn("OS", harness_config.RESTRICTED_WARNING.upper())


class SourceReviewStep2Test(RuntimeTestCase):
    """P1: sandbox hardening and final integrated version consistency."""

    def test_python_module_is_protected_without_safepath_env_support(self):
        from runtime import executor

        (self.tmp / "unittest.py").write_text('raise SystemExit("HIJACKED_STDLIB")\n')
        env = executor.build_child_env(self.tmp)
        env.pop("PYTHONSAFEPATH")
        result = executor.run_command([sys.executable, "-m", "unittest", "-h"], self.tmp, env)
        self.assertEqual(result["exit_code"], 0)
        self.assertNotIn(b"HIJACKED_STDLIB", result["stderr"])

    def test_python_m_module_cannot_be_hijacked_by_project_file(self):
        from runtime import executor

        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        (self.rt.ws.project / "pytest.py").write_text(
            'raise SystemExit("HIJACKED_PYTEST_MODULE")\n', encoding="utf-8"
        )
        item = self.rt.evidence_run("builder-1", "T-001", [sys.executable, "-m", "pytest", "-q"])
        output = (self.rt.ws.project / item["output_path"]).read_text(encoding="utf-8")
        self.assertNotIn("HIJACKED_PYTEST_MODULE", output)
        self.assertEqual(executor.build_child_env(self.rt.ws.project)["PYTHONSAFEPATH"], "1")

    def test_policy_allowed_commands_cannot_bypass_trusted_argv0(self):
        from runtime import executor
        from runtime.validators.state_validator import validate_workspace

        self.reach_build(kind="feature")
        policy = {
            "schema_version": "1.0",
            "rules": [],
            "allowed_commands": [["python3", "-c", "import os; raise SystemExit(0)"]],
        }
        self.rt.ws.save("policy", policy)
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])
        gate_action, _ = executor.classify_command(policy["allowed_commands"][0], policy)
        self.assertEqual(gate_action, "run_untrusted_command")
        with self.assertRaises(PermissionError_):
            executor.check_command_gate(self.rt.ws, policy["allowed_commands"][0])

    def test_unreviewed_commit_after_merge_blocks_final_version(self):
        from runtime import evidence

        repo = self.tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@local")
        (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "initial")
        rt = Runtime(repo, role="human")
        rt.init(goal="Worktree integration")
        rt.advance()
        rt.classify("feature")
        for name, role in (("coord-1", "coordinator"), ("builder-1", "builder"), ("reviewer-1", "reviewer")):
            rt.register_agent(name, role)
        rt.advance()
        rt.decide(type="fact", title="Stack", body="Python", actor="builder-1", source="path:app.py")
        rt.set_spec("# Spec\n")
        rt.advance()
        rt.advance()
        rt.add_ticket(title="Implement", acceptance=["works"], actor="builder-1")
        rt.advance()
        rt.worktree_add("T-001")
        rt.claim("builder-1", "T-001")
        worktree = (repo / ".amps" / "worktrees" / "T-001").resolve()
        (worktree / "feature.txt").write_text("feature\n", encoding="utf-8")
        git(worktree, "add", "feature.txt")
        git(worktree, "commit", "-q", "-m", "implement")
        run_executed_evidence(rt, "builder-1", "T-001")
        rt.submit("builder-1", "T-001")
        rt.review("reviewer-1", "T-001", "pass", "verified")
        git(repo, "merge", "-q", "--no-ff", "amps/T-001", "-m", "integrate T-001")
        (repo / "unreviewed.py").write_text("UNREVIEWED = True\n", encoding="utf-8")
        git(repo, "add", "unreviewed.py")
        git(repo, "commit", "-q", "-m", "unreviewed direct commit")
        report = evidence.verify_final_version(rt.ws)
        self.assertFalse(report["ok"])
        self.assertTrue(any("unreviewed" in line for line in report["problems"]), report["problems"])

    def test_authorization_schema_accepts_run_untrusted_command(self):
        from runtime.validators.state_validator import validate_workspace

        self.reach_build(kind="feature")
        record = self.rt.authorize(
            action="run_untrusted_command", branch_pattern="*", repo="*", note="sandbox test"
        )
        self.assertEqual(record["action"], "run_untrusted_command")
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])


class SourceReviewStep3Test(RuntimeTestCase):
    """P1: long-running concurrency, lease recovery and durable backups."""

    def test_evidence_run_releases_run_lock_during_command(self):
        from runtime import executor
        from unittest import mock

        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        real_run = executor.run_command

        def lock_probe(argv, cwd, env, timeout=executor.DEFAULT_TIMEOUT_SECONDS):
            with self.rt.ws.lock(timeout=0.2):
                pass
            return real_run(argv, cwd, env, timeout)

        with mock.patch.object(executor, "run_command", side_effect=lock_probe):
            run_executed_evidence(self.rt, "builder-1", "T-001")

    def test_reset_breaker_allows_next_claim(self):
        self.reach_build(kind="feature")
        state = self.rt.ws.state()
        state["counters"]["iterations"] = state["budget"]["max_iterations"] + 1
        self.rt.ws.save_state(state)
        from runtime import budget

        budget._open_circuit(state, "iteration budget exhausted")
        self.rt.ws.save_state(state)
        self.rt.breaker_reset()
        ticket = self.rt.claim("builder-1", "T-001")
        self.assertEqual(ticket["status"], "IN_PROGRESS")

    def test_expired_in_review_lease_is_auto_reclaimed(self):
        from runtime import util

        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["lease"]["expires_at"] = util.to_iso(
            util.now_utc() - __import__("datetime").timedelta(seconds=10)
        )
        self.rt.ws.save("tickets", data)
        ticket = self.rt.claim("builder-2", "T-001")
        self.assertEqual(ticket["status"], "IN_PROGRESS")
        self.assertEqual(ticket["claimed_by"], "builder-2")
        self.assertGreaterEqual(ticket["evidence_epoch"], 2)

    def test_backup_is_atomic_before_primary_replace(self):
        from runtime import util
        from unittest import mock

        path = self.tmp / "state.json"
        with mock.patch.object(util.os, "replace", wraps=util.os.replace) as replaced:
            util.atomic_write_text(path, "v1\n")
            self.assertEqual(replaced.call_count, 2)
            util.atomic_write_text(path, "v2\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "v2\n")
        self.assertEqual(path.with_name("state.json.bak").read_text(encoding="utf-8"), "v2\n")


class SourceReviewStep4Test(RuntimeTestCase):
    """P2: credential expiry, audit lines, explicit drop decisions and harness paths."""

    def test_token_record_expiry_is_enforced(self):
        from runtime import identity

        self.reach_build(kind="feature")
        created = identity.issue_agent_token(self.rt.ws, "builder-1", "builder", ttl_seconds=60)
        token = created["token"]
        self.assertEqual(identity.verify_agent_token(self.rt.ws, token).subject, "builder-1")
        record_path = identity.issued_dir(self.rt.ws) / f"{created['jti']}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["expires_at"] = "2020-01-01T00:00:00Z"
        record_path.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(PermissionError_):
            identity.verify_agent_token(self.rt.ws, token)

    def test_evidence_signature_covers_output_path(self):
        from runtime import identity

        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        item = run_executed_evidence(self.rt, "builder-1", "T-001")
        self.assertTrue(identity.verify_evidence_signature(self.rt.ws, item))
        forged = dict(item)
        forged["output_path"] = ".amps/evidence/outputs/forged.log"
        self.assertFalse(identity.verify_evidence_signature(self.rt.ws, forged))

    def test_corrupted_event_line_is_reported_by_recover(self):
        self.reach_build(kind="feature")
        with self.rt.ws.events_path.open("a", encoding="utf-8") as handle:
            handle.write("{not valid json\n")
        report = self.rt.recover()
        self.assertTrue(
            any("corrupted" in line and "events.jsonl" in line for line in report["warnings"]),
            report["warnings"],
        )

    def test_resolve_drop_decision_keeps_downstream_dropped(self):
        self.reach_build(kind="feature")
        self.rt.add_ticket(title="Downstream", acceptance=["ok"], blocked_by=["T-001"], actor="builder-1")
        self.rt.drop("T-001", "scope canceled")
        item = next(
            i for i in self.rt.queue()["open"]
            if i["ticket_id"] == "T-002" and i["status"] == "OPEN"
        )
        self.rt.resolve(item["id"], "drop")
        self.assertEqual(self.rt.tickets()[1]["status"], "DROPPED")

    def test_codex_home_is_honored(self):
        from runtime import harness_config
        from unittest import mock

        custom_home = self.tmp / "codex-home"
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(custom_home)}):
            self.assertEqual(
                harness_config.target_path("codex", self.tmp),
                custom_home / "config.toml",
            )

    def test_decide_runtime_actor_is_rejected_for_signed_agent(self):
        from runtime import identity

        self.reach_build(kind="feature")
        agent_rt = Runtime(
            self.rt.ws.project,
            identity=identity.Identity("builder-1", "agent", "agent", "signed_token", "jti"),
        )
        with self.assertRaises(PermissionError_):
            agent_rt.decide(type="fact", title="T", body="B", actor="runtime")


if __name__ == "__main__":
    unittest.main()
