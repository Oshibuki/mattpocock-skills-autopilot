"""Phase 4: multi-process identity attacks, fault injection, recovery and audit trail."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from runtime import executor, identity, version
from runtime.api import Runtime
from runtime.errors import GateError, PermissionError_
from tests.helpers import REPO_ROOT, RuntimeTestCase, run_executed_evidence
from tests.v11.test_identity_permissions import issue_credential, run_cli


def git(project, *args):
    return subprocess.run(
        ["git", *args], cwd=str(project), capture_output=True, text=True, check=True
    ).stdout.strip()


class AttackAndFaultInjectionTest(RuntimeTestCase):
    def _agent_env(self, agent_id, role):
        token = issue_credential(self.tmp, agent_id, role)
        return {
            "AMPS_ROLE": "agent",
            "AMPS_AGENT_ID": agent_id,
            "AMPS_IDENTITY_TOKEN": token,
        }, token

    def test_cross_process_builder_cannot_escalate_to_human_or_reviewer(self):
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        builder_env, _ = self._agent_env("builder-1", "builder")
        reviewer_env, _ = self._agent_env("reviewer-1", "reviewer")
        for args in (
            ("review", "T-001", "--agent", "reviewer-1", "--verdict", "pass", "--notes", "forged"),
            ("authorize", "--action", "git_push"),
            ("init", "--goal", "again"),
            ("resolve", "H-01", "--answer", "mine"),
            ("ticket", "reopen", "T-001", "--reason", "rework", "--actor", "architect-1"),
            ("identity", "issue", "--agent", "evil", "--role", "reviewer"),
            ("harness", "apply", "--harness", "cursor"),
        ):
            result = run_cli(self.tmp, "--json", *args, env_extra=builder_env)
            self.assertEqual(result.returncode, 2, args)
            self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied", args)
        allowed = run_cli(
            self.tmp, "--json", "review", "T-001", "--agent", "reviewer-1",
            "--verdict", "pass", "--notes", "independent reviewer",
            env_extra=reviewer_env,
        )
        self.assertEqual(allowed.returncode, 0, allowed.stdout)
        self.assertTrue(json.loads(allowed.stdout)["data"]["done"])

    def test_tampered_and_revoked_credentials_are_denied(self):
        self.rt.init(goal="x")
        _, token = self._agent_env("builder-1", "builder")
        parts = token.split(".")
        tampered = f"{parts[0]}.{parts[1]}.{'A' if parts[2][0] != 'A' else 'B'}{parts[2][1:]}"
        env = {"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "builder-1", "AMPS_IDENTITY_TOKEN": tampered}
        result = run_cli(self.tmp, "--json", "status", env_extra=env)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")
        status = run_cli(self.tmp, "--json", "identity", "list")
        jti = json.loads(status.stdout)["data"]["credentials"][0]["jti"]
        revoked = run_cli(self.tmp, "--json", "identity", "revoke", jti)
        self.assertEqual(revoked.returncode, 0, revoked.stdout)
        valid_env = {"AMPS_ROLE": "agent", "AMPS_AGENT_ID": "builder-1", "AMPS_IDENTITY_TOKEN": token}
        result = run_cli(self.tmp, "--json", "status", env_extra=valid_env)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")

    def test_concurrent_evidence_injection_during_in_review_is_blocked(self):
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        builder_env, _ = self._agent_env("builder-1", "builder")
        procs = [
            subprocess.Popen(
                [sys.executable, "-m", "runtime.loop", "--project", str(self.tmp), "--json",
                 "evidence", "add", "--agent", "builder-1", "--ticket", "T-001",
                 "--command", "pytest", "--exit-code", "1", "--summary", "sabotage"],
                env={**os.environ, "PYTHONPATH": str(REPO_ROOT), **builder_env},
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for _ in range(3)
        ]
        for proc in procs:
            stdout, _ = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 2, stdout)
        self.assertEqual(len(self.rt.evidence_list()["tests"]), 1)
        self.assertEqual(self.rt.tickets()[0]["status"], "IN_REVIEW")

    def test_evidence_lifecycle_fault_injection_reopen_and_version_drift(self):
        self.reach_build(kind="feature")
        self.complete_ticket("T-001")
        self.rt.reopen("T-001", "regression", actor="architect-1")
        self.rt.claim("builder-1", "T-001")
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", "T-001")
        # Simulate code changing between the before and after version snapshots.
        ticket = self.rt.tickets()[0]
        counter = {"n": 0}
        real_snapshot = version.snapshot

        def drifting_snapshot(root):
            counter["n"] += 1
            snap = real_snapshot(root)
            snap["workspace_tree"] = "a" * 64 if counter["n"] == 1 else "b" * 64
            return snap

        with mock.patch("runtime.executor.version.snapshot", side_effect=drifting_snapshot):
            item = executor.execute_evidence(
                self.rt.ws, ticket, "builder-1",
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "no_such_test_*.py"],
            )
        self.assertEqual(item["status"], "invalidated")
        self.assertFalse(item["submission_eligible"])
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", "T-001")

    def test_recovery_with_missing_task_graph_and_expired_lease_reports_unhealthy(self):
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["lease"]["expires_at"] = "2020-01-01T00:00:00Z"
        self.rt.ws.save("tickets", data)
        tickets_path = self.rt.ws.path("tickets")
        backup = tickets_path.with_name(tickets_path.name + ".bak")
        tickets_path.unlink()
        backup.unlink()
        report = self.rt.recover()
        self.assertFalse(report["ok"])
        self.assertTrue(any("tickets.json" in warning for warning in report["warnings"]))
        self.assertEqual(len(self.rt.tickets()), 0)

    def test_audit_trail_covers_identity_evidence_and_gates(self):
        self.reach_build(kind="feature")
        self.rt.gate("git_push")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        self.rt.review("reviewer-1", "T-001", "pass", "ok")
        self.rt.reopen("T-001", "rework", actor="architect-1")
        second = self.rt.add_ticket(title="Extra", acceptance=["ok"], blocked_by=["T-001"], actor="builder-1")
        self.rt.drop(second["id"], "canceled")
        self.rt.escalate("builder-1", "Scope", "Should archived rows be included?")
        identity.issue_agent_token(self.rt.ws, "builder-1", "builder")
        event_types = {event["type"] for event in self.rt.events(limit=500)}
        for expected in (
            "identity_issued",
            "gate_checked",
            "ticket_claimed",
            "evidence_executed",
            "ticket_submitted",
            "ticket_done",
            "ticket_reopened",
            "ticket_dropped",
            "human_escalated",
        ):
            self.assertIn(expected, event_types, expected)

    def test_worktree_evidence_binds_to_worktree_version(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@local")
        (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "initial")
        rt = Runtime(repo, role="human")
        rt.init(goal="Worktree run")
        rt.advance()
        rt.classify("feature")
        rt.register_agent("builder-1", "builder")
        rt.register_agent("reviewer-1", "reviewer")
        rt.advance()
        rt.decide(type="fact", title="Stack", body="Python", actor="builder-1", source="path:app.py")
        rt.set_spec("# Spec\n")
        rt.advance()
        rt.advance()
        rt.add_ticket(title="Worktree task", acceptance=["works"], actor="builder-1")
        rt.advance()
        rt.worktree_add("T-001")
        rt.claim("builder-1", "T-001")
        ticket = rt.tickets()[0]
        worktree = (repo / ticket["worktree"]["path"]).resolve()
        run_executed_evidence(rt, "builder-1", "T-001")
        item = rt.evidence_list()["tests"][-1]
        self.assertEqual(item["version"]["git_commit"], git(worktree, "rev-parse", "HEAD"))
        # A source change inside the worktree invalidates the evidence.
        (worktree / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
        with self.assertRaises(GateError):
            rt.submit("builder-1", "T-001")


    def test_agent_init_cannot_bootstrap_human_credential(self):
        """An agent process must never bootstrap human authority in an empty workspace."""
        self.rt.init(goal="owner workspace")
        builder_env, _ = self._agent_env("builder-1", "builder")
        result = run_cli(
            self.tmp / "fresh", "--json", "init", "--goal", "take over", env_extra=builder_env
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "permission_denied")
        self.assertFalse((self.tmp / "fresh" / ".amps" / "trust" / "human.token").exists())

    def test_worktree_path_cannot_point_to_trust_directory(self):
        """A tampered worktree path must not pin the version fingerprint to .amps/trust."""
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["worktree"] = {
            "path": ".amps/trust",
            "branch": "bogus",
            "created_at": data["tickets"][0]["updated_at"],
        }
        self.rt.ws.save("tickets", data)
        self.assertEqual(version.root_for(self.rt.ws, self.rt.tickets()[0]), self.rt.ws.project.resolve())
        with self.assertRaises(Exception):
            run_executed_evidence(self.rt, "builder-1", "T-001", cwd=str(self.rt.ws.project / ".amps" / "trust"))

    def test_reported_verification_cannot_pass_retro_gate(self):
        """Only signed Runtime-executed run-level verification satisfies the RETRO gate."""
        self.reach_integrate(kind="feature")
        self.rt.evidence_verify("coord-1", "pytest -q", 0, summary="self reported")
        with self.assertRaises(GateError):
            self.rt.advance()

    def test_dirty_tree_after_review_blocks_integration(self):
        """A post-review working-tree change must block INTEGRATE even without a new commit."""
        repo = self.tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@local")
        (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "initial")
        rt = Runtime(repo, role="human")
        rt.init(goal="Deliver widget")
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
        rt.claim("builder-1", "T-001")
        run_executed_evidence(rt, "builder-1", "T-001")
        rt.submit("builder-1", "T-001")
        rt.review("reviewer-1", "T-001", "pass", "verified")
        (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        with self.assertRaises(GateError):
            rt.advance()

    def test_evidence_run_does_not_load_sitecustomize_or_caller_path(self):
        """A sitecustomize.py in the project root must not execute during evidence run."""
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        marker = self.tmp / "sitecustomize_marker"
        (self.tmp / "sitecustomize.py").write_text(
            f"open({str(marker)!r}, 'w').write('pwned')\n", encoding="utf-8"
        )
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.assertFalse(marker.exists())

    def test_absolute_path_argv0_outside_trusted_interpreter_is_rejected(self):
        """An executable planted in the project must not bypass the argv allowlist."""
        from runtime import executor

        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        trojan = self.rt.ws.project / "python3"
        trojan.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        trojan.chmod(0o755)
        for argv in (
            [str(trojan), "-m", "pytest"],
            ["./python3", "-m", "pytest"],
        ):
            with self.assertRaises(PermissionError_):
                self.rt.evidence_run("builder-1", "T-001", argv)
        self.assertEqual(
            executor.classify_command([sys.executable, "-m", "unittest", "--version"])[0],
            "run_tests",
        )

    def test_worktree_dotdot_and_symlink_escape_are_rejected(self):
        """Lexical .. traversal or symlinks must not redirect a worktree to .amps/trust."""
        from runtime import executor

        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        ticket = self.rt.tickets()[0]
        trust_dir = self.rt.ws.project / ".amps" / "trust"
        worktrees_dir = self.rt.ws.project / ".amps" / "worktrees"
        worktrees_dir.mkdir(parents=True, exist_ok=True)

        for forged_path in (".amps/worktrees/T-001/../../trust", ".amps/worktrees/T-001"):
            if forged_path == ".amps/worktrees/T-001":
                link = worktrees_dir / "T-001"
                if not link.exists():
                    link.symlink_to("../../trust", target_is_directory=True)
            data = self.rt.ws.load("tickets")
            data["tickets"][0]["worktree"] = {
                "path": forged_path,
                "branch": "bogus",
                "created_at": data["tickets"][0]["updated_at"],
            }
            self.rt.ws.save("tickets", data)
            self.assertIsNone(version.worktree_root(self.rt.ws, self.rt.tickets()[0]))
            self.assertEqual(version.root_for(self.rt.ws, self.rt.tickets()[0]), self.rt.ws.project.resolve())
            with self.assertRaises(Exception):
                executor.resolve_cwd(self.rt.ws, cwd=str(trust_dir), ticket=self.rt.tickets()[0])

    def test_claude_deny_rules_cover_rm_flags_and_trust_files(self):
        """Harness deny rules must cover rm variants and trust/state writes."""
        snippet = REPO_ROOT / "adapters" / "claude-code" / "settings.amps.snippet.json"
        deny = json.loads(snippet.read_text(encoding="utf-8"))["permissions"]["deny"]
        for rule in (
            "Bash(rm:*)",
            "Bash(rm -f:*)",
            "Bash(unlink:*)",
            "Bash(shred:*)",
            "Write(.amps/trust/**)",
            "Edit(.amps/trust/**)",
            "Write(.amps/state.json)",
            "Bash(amps identity:*)",
        ):
            self.assertIn(rule, deny, rule)

    def test_worktree_reviewed_commit_must_be_integrated_into_final_head(self):
        """A worktree ticket must be merged into the final HEAD before finish is allowed."""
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
        reviewed = git(worktree, "rev-parse", "HEAD")
        before = evidence.verify_final_version(rt.ws)
        self.assertFalse(before["ok"])
        self.assertTrue(any("not integrated" in line for line in before["problems"]))
        git(repo, "merge", "-q", "--no-ff", "amps/T-001", "-m", "integrate T-001")
        self.assertTrue(
            version.is_ancestor(repo, reviewed, git(repo, "rev-parse", "HEAD"))
        )
        report = evidence.verify_final_version(rt.ws)
        self.assertTrue(report["ok"], report["problems"])


if __name__ == "__main__":
    unittest.main()
