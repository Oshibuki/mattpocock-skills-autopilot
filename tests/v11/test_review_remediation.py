"""Behavioral regressions for the project review remediation."""

import subprocess

from runtime.api import Runtime
from runtime.errors import GateError, PermissionError_
from tests.helpers import RuntimeTestCase, ensure_passing_test_file, run_executed_evidence, run_verification


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root)] + list(args), capture_output=True, text=True, check=True
    ).stdout.strip()


class ReviewRemediationTest(RuntimeTestCase):
    def init_repo(self):
        git(self.tmp, "init", "-q")
        git(self.tmp, "config", "user.name", "Test")
        git(self.tmp, "config", "user.email", "test@example.invalid")
        (self.tmp / "app.txt").write_text("initial\n", encoding="utf-8")
        ensure_passing_test_file(self.tmp)
        git(self.tmp, "add", ".")
        git(self.tmp, "commit", "-qm", "initial")

    def review_ticket(self, ticket_id, root, content):
        self.rt.claim("builder-1", ticket_id)
        (root / "app.txt").write_text(content, encoding="utf-8")
        git(root, "add", "app.txt")
        git(root, "commit", "-qm", "implement " + ticket_id)
        run_executed_evidence(self.rt, "builder-1", ticket_id)
        self.rt.submit("builder-1", ticket_id)
        self.rt.review("reviewer-1", ticket_id, "pass", "reviewed implementation and tests")

    def reach_worktree_retro(self):
        self.init_repo()
        self.reach_build()
        self.rt.worktree_add("T-001")
        root = self.tmp / ".amps" / "worktrees" / "T-001"
        self.review_ticket("T-001", root, "reviewed\n")
        git(self.tmp, "merge", "--ff-only", "amps/T-001")
        self.rt.advance()
        run_verification(self.rt, "reviewer-1")
        self.rt.advance()

    def test_sequential_committed_tickets_complete_and_verify(self):
        self.init_repo()
        self.reach_build(tickets=[
            {"title": "First change"},
            {"title": "Second change", "blocked_by": ["T-001"]},
        ])
        self.review_ticket("T-001", self.tmp, "first\n")
        self.review_ticket("T-002", self.tmp, "second\n")
        self.assertTrue(self.rt.verify("T-001")["ok"])
        self.rt.advance()
        run_verification(self.rt, "reviewer-1")
        self.rt.advance()
        self.assertEqual(self.rt.finish()["status"], "DONE")
        self.assertTrue(self.rt.verify()["ok"])

    def test_finish_rejects_changed_final_workspace_after_verification(self):
        self.reach_worktree_retro()
        (self.tmp / "app.txt").write_text("changed after verification\n", encoding="utf-8")
        with self.assertRaises(GateError):
            self.rt.finish()
        self.assertEqual(self.rt.status()["phase"], "RETRO")
        self.assertFalse((self.tmp / ".amps" / "digest.md").exists())

    def test_integration_rejects_unreviewed_dirty_main_workspace(self):
        self.init_repo()
        self.reach_build()
        self.rt.worktree_add("T-001")
        root = self.tmp / ".amps" / "worktrees" / "T-001"
        self.review_ticket("T-001", root, "reviewed\n")
        git(self.tmp, "merge", "--ff-only", "amps/T-001")
        (self.tmp / "app.txt").write_text("unreviewed main edit\n", encoding="utf-8")
        with self.assertRaises(GateError):
            self.rt.advance()

    def test_finish_rechecks_latest_verification(self):
        self.reach_worktree_retro()
        from runtime import evidence

        with self.rt.ws.lock():
            evidence.add_verification(self.rt.ws, "reviewer-1", "full suite", 1)
        with self.assertRaises(GateError):
            self.rt.finish()

    def test_finish_rejects_ticket_reopened_in_retro(self):
        self.reach_integrate()
        run_verification(self.rt, "reviewer-1")
        self.rt.advance()
        self.rt.reopen("T-001", "acceptance gap", actor="reviewer-1")
        with self.assertRaises(GateError):
            self.rt.finish()

    def test_finish_rejects_open_human_question_in_retro(self):
        self.reach_integrate()
        run_verification(self.rt, "reviewer-1")
        self.rt.advance()
        self.rt.escalate("coord-1", "Release scope", "Confirm scope before completion")
        with self.assertRaises(GateError):
            self.rt.finish()

    def test_l0_agent_cannot_finish_but_human_can(self):
        self.reach_clarify(kind="research", autonomy="L0")
        self.add_fact()
        self.rt.set_spec("# Findings\n")
        self.rt.advance()
        agent = Runtime(self.tmp, role="agent")
        with self.assertRaises(PermissionError_):
            agent.finish(actor="coord-1")
        self.assertEqual(self.rt.status()["phase"], "RETRO")
        self.assertEqual(self.rt.finish()["status"], "DONE")

    def test_ticket_review_covers_its_full_commit_range(self):
        self.init_repo()
        self.reach_build(tickets=[{"title": "First"}, {"title": "Second"}])
        self.review_ticket("T-001", self.tmp, "first\n")
        self.rt.claim("builder-1", "T-002")
        (self.tmp / "intermediate.txt").write_text("part of second ticket\n", encoding="utf-8")
        git(self.tmp, "add", "intermediate.txt")
        git(self.tmp, "commit", "-qm", "second ticket intermediate change")
        (self.tmp / "app.txt").write_text("second\n", encoding="utf-8")
        git(self.tmp, "add", "app.txt")
        git(self.tmp, "commit", "-qm", "second ticket completed")
        run_executed_evidence(self.rt, "builder-1", "T-002")
        self.rt.submit("builder-1", "T-002")
        self.rt.review("reviewer-1", "T-002", "pass", "reviewed the full ticket commit range")
        self.rt.advance()
        run_verification(self.rt, "reviewer-1")
        self.rt.advance()
        self.assertEqual(self.rt.finish()["status"], "DONE")

    def test_multiple_worktrees_merge_and_complete(self):
        self.init_repo()
        self.reach_build(tickets=[{"title": "First"}, {"title": "Second"}])
        for ticket_id in ("T-001", "T-002"):
            self.rt.worktree_add(ticket_id)
        first = self.tmp / ".amps" / "worktrees" / "T-001"
        self.review_ticket("T-001", first, "first\n")
        second = self.tmp / ".amps" / "worktrees" / "T-002"
        (second / "other.txt").write_text("second feature\n", encoding="utf-8")
        git(second, "add", "other.txt")
        git(second, "commit", "-qm", "second feature")
        self.complete_ticket("T-002")
        git(self.tmp, "merge", "--no-ff", "amps/T-001", "-m", "integrate first")
        git(self.tmp, "merge", "--no-ff", "amps/T-002", "-m", "integrate second")
        self.rt.advance()
        run_verification(self.rt, "reviewer-1")
        self.rt.advance()
        self.assertEqual(self.rt.finish()["status"], "DONE")
        self.assertTrue(self.rt.verify()["ok"])

    def test_integration_rejects_unreviewed_untracked_file(self):
        self.init_repo()
        self.reach_build()
        self.rt.worktree_add("T-001")
        self.review_ticket("T-001", self.tmp / ".amps/worktrees/T-001", "reviewed\n")
        git(self.tmp, "merge", "--ff-only", "amps/T-001")
        (self.tmp / "unreviewed.txt").write_text("new behavior\n", encoding="utf-8")
        with self.assertRaises(GateError):
            self.rt.advance()

    def test_integration_rejects_ignored_file_absent_from_review(self):
        self.init_repo()
        (self.tmp / ".gitignore").write_text("local_config.py\n", encoding="utf-8")
        git(self.tmp, "add", ".gitignore")
        git(self.tmp, "commit", "-qm", "ignore local configuration")
        self.reach_build()
        self.rt.worktree_add("T-001")
        self.review_ticket("T-001", self.tmp / ".amps/worktrees/T-001", "reviewed\n")
        git(self.tmp, "merge", "--ff-only", "amps/T-001")
        (self.tmp / "local_config.py").write_text("VALUE = 2\n", encoding="utf-8")
        with self.assertRaises(GateError):
            self.rt.advance()
