"""Regression tests for audit findings P1: recovery ok semantics and commit consistency."""

import subprocess
from pathlib import Path

from runtime.errors import GateError
from tests.helpers import RuntimeTestCase, run_executed_evidence


def git(project, *args):
    return subprocess.run(
        ["git", *args], cwd=str(project), capture_output=True, text=True, check=True
    ).stdout.strip()


class RecoveryAndConsistencyRegressionTest(RuntimeTestCase):
    def test_missing_tickets_without_backup_is_unhealthy(self):
        """Rebuilding an empty task graph from defaults must never report ok=True."""
        self.reach_build(kind="feature")
        tickets_path = self.rt.ws.path("tickets")
        backup_path = tickets_path.with_name(tickets_path.name + ".bak")
        tickets_path.unlink()
        backup_path.unlink()
        report = self.rt.recover()
        self.assertFalse(report["ok"])
        self.assertTrue(any("tickets.json" in warning for warning in report["warnings"]))

    def test_rebuilding_other_business_files_without_backup_is_unhealthy(self):
        """Missing decisions/queue/agents without backups must also be reported unhealthy."""
        self.reach_build(kind="feature")
        for name in ("decisions", "queue", "agents"):
            path = self.rt.ws.path(name)
            path.unlink()
            path.with_name(path.name + ".bak").unlink()
        report = self.rt.recover()
        self.assertFalse(report["ok"])
        self.assertGreaterEqual(len(report["warnings"]), 3)

    def test_ticket_records_commit_chain(self):
        """A completed ticket must carry base/result/reviewed commit identifiers."""
        created = self.reach_build(kind="feature")
        ticket_id = created[0]["id"]
        self.complete_ticket(ticket_id)
        ticket = next(t for t in self.rt.tickets() if t["id"] == ticket_id)
        for field in ("base_commit", "result_commit", "reviewed_commit"):
            self.assertIn(field, ticket)
        self.assertIsNone(ticket["reviewed_commit"])  # no git repo in this fixture

    def test_git_commit_chain_and_final_version_consistency(self):
        """Integration must reject a HEAD that differs from the reviewed commit."""
        repo = self.tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@local")
        (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "initial")
        from runtime.api import Runtime

        rt = Runtime(repo, role="human")
        rt.init(goal="Deliver widget")
        rt.advance()  # CLASSIFY
        rt.classify("feature")
        for name, role in (
            ("coord-1", "coordinator"), ("builder-1", "builder"), ("reviewer-1", "reviewer"),
        ):
            rt.register_agent(name, role)
        rt.advance()  # CLARIFY
        rt.decide(type="fact", title="Stack", body="Python", actor="builder-1", source="path:app.py")
        rt.set_spec("# Spec\n")
        rt.advance()  # SPEC
        rt.advance()  # SLICE
        rt.add_ticket(title="Implement", acceptance=["works"], actor="builder-1")
        rt.advance()  # BUILD
        rt.claim("builder-1", "T-001")
        run_executed_evidence(rt, "builder-1", "T-001")
        rt.submit("builder-1", "T-001")
        rt.review("reviewer-1", "T-001", "pass", "verified")
        reviewed = next(t for t in rt.tickets() if t["id"] == "T-001")
        self.assertEqual(reviewed["reviewed_commit"], git(repo, "rev-parse", "HEAD"))
        self.assertEqual(reviewed["result_commit"], git(repo, "rev-parse", "HEAD"))
        # A new commit after review changes the integrated version.
        (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "post-review change")
        with self.assertRaises(GateError):
            rt.advance()  # BUILD -> INTEGRATE must be blocked

    def test_dropped_dependency_requires_explicit_human_decision(self):
        """Dropping a dependency must not silently unlock downstream tickets."""
        self.reach_build(
            kind="feature",
            tickets=[
                {"title": "Base", "acceptance": ["base works"]},
                {"title": "Downstream", "acceptance": ["uses base"], "blocked_by": ["T-001"]},
            ],
        )
        self.rt.drop("T-001", "scope removed")
        self.assertEqual(self.rt.next()["next_ticket"], None)
        item = next(
            item for item in self.rt.queue()["open"] if item.get("ticket_id") == "T-002"
        )
        self.assertIn("T-001", item["title"])
        self.rt.resolve(item["id"], "Downstream still valid without base")
        self.assertEqual(self.rt.next()["next_ticket"], "T-002")
