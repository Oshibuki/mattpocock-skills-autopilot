import subprocess
import unittest

from runtime.api import Runtime
from tests.helpers import RuntimeTestCase, run_executed_evidence, run_verification


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd)] + list(args), capture_output=True, text=True, check=True)


class MultiAgentScenarioTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        git(self.tmp, "init", "-q")
        git(self.tmp, "config", "user.email", "test@example.com")
        git(self.tmp, "config", "user.name", "Test User")
        (self.tmp / "README.md").write_text("# Product\n", encoding="utf-8")
        git(self.tmp, "add", "README.md")
        git(self.tmp, "commit", "-q", "-m", "init")
        self.tickets = self.reach_build(
            kind="feature",
            tickets=[
                {"title": "CSV writer", "acceptance": ["GET /export.csv returns text/csv"]},
                {"title": "Export button", "acceptance": ["button visible on dashboard"]},
                {"title": "Audit log entry", "acceptance": ["export is logged"], "blocked_by": ["T-001", "T-002"]},
            ],
        )
        self.rt.register_agent("builder-2", "builder")

    def test_parallel_builders_with_worktrees_and_independent_reviews(self):
        self.rt.worktree_add("T-001")
        self.rt.worktree_add("T-002")
        self.rt.claim("builder-1", "T-001")
        self.rt.claim("builder-2", "T-002")
        tickets = {ticket["id"]: ticket for ticket in self.rt.tickets()}
        self.assertEqual(tickets["T-001"]["worktree"]["branch"], "amps/T-001")
        self.assertEqual(tickets["T-002"]["worktree"]["branch"], "amps/T-002")
        self.assertTrue((self.tmp / ".amps" / "worktrees" / "T-001").is_dir())
        self.assertTrue((self.tmp / ".amps" / "worktrees" / "T-002").is_dir())

        # Each builder works in its own worktree and records evidence.
        rt_agent = Runtime(self.tmp, role="agent")
        rt_agent.heartbeat("builder-1", "T-001")
        run_executed_evidence(rt_agent, "builder-1", "T-001")
        rt_agent.submit("builder-1", "T-001")
        run_executed_evidence(rt_agent, "builder-2", "T-002")
        rt_agent.submit("builder-2", "T-002")

        # Reviewer must be independent: builder roles are refused; reviewer-1 reviews both.
        with self.assertRaises(Exception):
            rt_agent.review("builder-2", "T-001", "pass", "looks fine")
        rt_agent.review("reviewer-1", "T-001", "pass", "reviewed 7 files against spec")
        # A rejected first review on T-002 goes back to repair.
        rejected = rt_agent.review("reviewer-1", "T-002", "fail", "missing disabled state test")
        self.assertEqual(rejected["ticket"]["status"], "NEEDS_REPAIR")
        rt_agent.claim("builder-2", "T-002")
        run_executed_evidence(rt_agent, "builder-2", "T-002", summary="added disabled state")
        rt_agent.submit("builder-2", "T-002")
        rt_agent.review("reviewer-1", "T-002", "pass", "disabled state covered")

        # T-003 unblocks once both dependencies are DONE.
        self.assertEqual(rt_agent.next()["next_ticket"], "T-003")
        rt_agent.claim("builder-1", "T-003")
        run_executed_evidence(rt_agent, "builder-1", "T-003")
        rt_agent.submit("builder-1", "T-003")
        rt_agent.review("architect-1", "T-003", "pass", "audit entry matches spec")

        self.assertEqual(rt_agent.advance()["to"], "INTEGRATE")
        run_verification(rt_agent, "reviewer-1", summary="all green")
        self.assertEqual(rt_agent.advance()["to"], "RETRO")
        rt_agent.finish(actor="coord-1")
        status = rt_agent.status()
        self.assertEqual(status["status"], "DONE")
        digest = rt_agent.digest()
        for needle in ("CSV writer", "Export button", "Audit log entry", "T-002 failed 1 times", "Tickets reopened: 0"):
            self.assertIn(needle, digest, needle)
        self.assertTrue(rt_agent.verify()["ok"])

    def test_authorization_flow_for_gated_push(self):
        agent_rt = Runtime(self.tmp, role="agent")
        denied = agent_rt.gate("git_push", branch="feature/amps-export", repo="product")
        self.assertFalse(denied["allowed"])
        # Agent asks the human with a recommendation instead of pushing.
        item = agent_rt.escalate(
            actor="coord-1",
            title="May I push feature/amps-export?",
            question="Integration is verified and ready to push to origin.",
            recommendation="Authorize git_push for feature/* on product.",
        )
        self.assertFalse(agent_rt.gate("git_push", branch="feature/amps-export", repo="product")["allowed"])
        self.rt.resolve(item["id"], "yes, push the feature branch")
        self.assertFalse(agent_rt.gate("git_push", branch="feature/amps-export", repo="product")["allowed"])
        grant = self.rt.authorize(
            "git_push", branch_pattern="feature/*", repo="product", note="agreed in H-01"
        )
        self.assertTrue(agent_rt.gate("git_push", branch="feature/amps-export", repo="product")["allowed"])
        self.assertFalse(agent_rt.gate("git_push", branch="main", repo="product")["allowed"])
        self.rt.revoke(grant["id"])
        self.assertFalse(agent_rt.gate("git_push", branch="feature/amps-export", repo="product")["allowed"])

    def test_human_must_start_and_can_hand_over_phase_control_l0(self):
        # A fresh project in L0: the agent cannot advance any phase by itself.
        import shutil
        import tempfile
        from pathlib import Path

        project = Path(tempfile.mkdtemp(prefix="amps-l0-"))
        self.addCleanup(lambda: shutil.rmtree(project, ignore_errors=True))
        human = Runtime(project, role="human")
        agent = Runtime(project, role="agent")
        human.init(goal="L0 walkthrough", name="demo", autonomy="L0")
        human.advance()
        human.classify("feature")
        with self.assertRaises(Exception):
            agent.advance()
        human.advance()  # CLARIFY by human
        human.register_agent("builder-1", "builder")
        human.register_agent("reviewer-1", "reviewer")
        agent.decide(type="fact", title="Stack", body="Flask", actor="builder-1", source="path:app.py")
        agent.set_spec("# Spec\n")
        with self.assertRaises(Exception):
            agent.advance()  # still L0
        human.set_autonomy("L1")
        self.assertEqual(agent.advance()["to"], "SPEC")
        self.assertEqual(agent.status()["autonomy"], "L1")


if __name__ == "__main__":
    unittest.main()
