import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from runtime import util
from runtime.api import Runtime
from runtime.errors import BudgetError, PermissionError_, StateError
from runtime.validators.state_validator import validate_workspace
from tests.helpers import REPO_ROOT, run_executed_evidence, RuntimeTestCase


class FaultInjectionTest(RuntimeTestCase):
    def test_failed_replace_leaves_previous_state_intact(self):
        self.start_run(kind="feature")
        before = self.rt.ws.state()
        mutated = dict(before)
        mutated["goal"] = "should never be persisted"
        with mock.patch("runtime.util.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.rt.ws.save_state(mutated)
        after = self.rt.ws.state()
        self.assertEqual(after["goal"], before["goal"])
        self.assertEqual(after["phase"], before["phase"])
        leftovers = list(self.rt.ws.dir.glob("*.tmp"))
        self.assertEqual(leftovers, [])
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])

    def test_two_processes_racing_for_one_ticket_have_one_winner(self):
        self.reach_build(kind="feature")
        script = (
            "import json, sys\n"
            "from runtime.api import Runtime\n"
            "rt = Runtime(sys.argv[1], role='agent')\n"
            "try:\n"
            "    ticket = rt.claim(sys.argv[2], 'T-001')\n"
            "    print(json.dumps({'won': True, 'agent': ticket['claimed_by']}))\n"
            "except Exception as exc:\n"
            "    print(json.dumps({'won': False, 'error': type(exc).__name__}))\n"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", script, str(self.tmp), agent],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            for agent in ("builder-1", "builder-2")
        ]
        outputs = [process.communicate(timeout=60) for process in processes]
        results = [json.loads(stdout.strip()) for stdout, _ in outputs]
        winners = [result for result in results if result["won"]]
        losers = [result for result in results if not result["won"]]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), 1, results)
        ticket = self.rt.tickets()[0]
        self.assertEqual(ticket["status"], "IN_PROGRESS")
        self.assertEqual(ticket["attempts"], 1)

    def test_two_agents_can_claim_two_tickets_concurrently(self):
        self.reach_build(
            kind="feature",
            tickets=[
                {"title": "One", "acceptance": ["a"]},
                {"title": "Two", "acceptance": ["b"]},
            ],
        )
        results = []
        barrier = threading.Barrier(2)

        def worker(agent, ticket_id):
            runtime = Runtime(self.tmp, role="agent")
            barrier.wait()
            try:
                ticket = runtime.claim(agent, ticket_id)
                results.append((agent, ticket["id"], ticket["status"]))
            except Exception as exc:  # noqa: BLE001
                results.append((agent, ticket_id, type(exc).__name__))

        threads = [
            threading.Thread(target=worker, args=("builder-1", "T-001")),
            threading.Thread(target=worker, args=("builder-2", "T-002")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), [("builder-1", "T-001", "IN_PROGRESS"), ("builder-2", "T-002", "IN_PROGRESS")])
        tickets = {ticket["id"]: ticket for ticket in self.rt.tickets()}
        self.assertEqual(tickets["T-001"]["claimed_by"], "builder-1")
        self.assertEqual(tickets["T-002"]["claimed_by"], "builder-2")

    def test_parallel_agents_mutating_different_data_lose_no_updates(self):
        self.reach_build(kind="feature")
        self.rt.register_agent("builder-3", "builder")
        barrier = threading.Barrier(2)

        def worker(agent):
            runtime = Runtime(self.tmp, role="agent")
            barrier.wait()
            runtime.decide(
                type="reversible",
                title=f"Decision by {agent}",
                body="long enough body",
                actor=agent,
            )

        threads = [threading.Thread(target=worker, args=(agent,)) for agent in ("builder-1", "builder-3")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        titles = sorted(decision["title"] for decision in self.rt.decisions())
        self.assertEqual(titles, ["Decision by builder-1", "Decision by builder-3", "Existing code"])
        # No lost update in the audit log either: both events are present.
        events = self.rt.events(limit=100)
        recorded = [event for event in events if event["type"] == "decision_recorded"]
        self.assertGreaterEqual(len(recorded), 2)
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])

    def test_human_queue_block_does_not_stop_other_tickets(self):
        tickets = self.reach_build(
            kind="feature",
            tickets=[
                {"title": "Blocked one", "acceptance": ["a"]},
                {"title": "Independent one", "acceptance": ["b"]},
            ],
        )
        self.rt.escalate(
            actor="builder-1",
            title="Need a product call",
            question="Should we keep legacy format?",
            ticket_id="T-001",
            recommendation="Drop it",
        )
        summary = self.rt.next()
        self.assertEqual(summary["next_ticket"], "T-002")
        self.assertEqual([entry["id"] for entry in summary["blocked"]], ["T-001"])
        self.complete_ticket("T-002")
        self.assertEqual(self.rt.status()["effective_status"], "WAITING_HUMAN")
        # Integration is refused until the human answers.
        with self.assertRaises(Exception):
            self.rt.advance()
        self.rt.resolve("H-01", "Drop it")
        self.complete_ticket("T-001")
        self.assertEqual(self.rt.advance()["to"], "INTEGRATE")

    def test_agent_loop_hits_iteration_budget_and_breaker_requires_human(self):
        tickets = self.reach_build(
            kind="feature",
            tickets=[
                {"title": "One", "acceptance": ["a"]},
                {"title": "Two", "acceptance": ["b"]},
            ],
            max_iterations=1,
        )
        agent = Runtime(self.tmp, role="agent")
        agent.claim("builder-1", "T-001")
        run_executed_evidence(agent, "builder-1", "T-001")
        agent.submit("builder-1", "T-001")
        agent.review("reviewer-1", "T-001", "pass", "ok")
        with self.assertRaises(BudgetError):
            agent.claim("builder-1", "T-002")
        with self.assertRaises(BudgetError):
            run_executed_evidence(agent, "builder-1", "T-002")
        with self.assertRaises(PermissionError_):
            agent.breaker_reset()
        self.assertTrue(self.rt.status()["circuit"]["open"])
        self.rt.breaker_reset()
        self.assertFalse(self.rt.status()["circuit"]["open"])

    def test_corrupted_authorizations_fail_closed(self):
        self.start_run(kind="feature")
        self.rt.advance()  # CLARIFY
        (self.rt.ws.dir / "authorizations.json").write_text("garbage!!!", encoding="utf-8")
        result = self.rt.gate("git_push", branch="feature/x")
        self.assertFalse(result["allowed"])
        self.assertIn("malformed", result["reason"].lower())
        # A sane gate check is still denied by inspect-through-policy, not allowed.
        (self.rt.ws.dir / "authorizations.json").write_text(
            json.dumps({"schema_version": "1.0", "next_id": 1, "authorizations": []}), encoding="utf-8"
        )
        self.assertFalse(self.rt.gate("git_push", branch="feature/x")["allowed"])

    def test_worktree_deleted_externally_is_detected(self):
        project = Path(tempfile.mkdtemp(prefix="amps-git-"))
        self.addCleanup(lambda: shutil.rmtree(project, ignore_errors=True))
        def git(*args):
            return subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True, check=True)
        git("init", "-q")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        (project / "README.md").write_text("# Demo\n")
        git("add", "README.md")
        git("commit", "-q", "-m", "init")
        rt = Runtime(project, role="human")
        rt.init(goal="Git flow", name="demo")
        rt.advance()
        rt.classify("feature")
        rt.register_agent("builder-1", "builder")
        rt.advance()
        rt.decide(type="fact", title="F", body="b", actor="builder-1", source="path:README.md")
        rt.set_spec("# Spec\n")
        rt.advance()
        rt.advance()
        rt.add_ticket(title="One", acceptance=["a"], actor="builder-1")
        rt.advance()
        rt.worktree_add("T-001")
        worktree_dir = project / ".amps" / "worktrees" / "T-001"
        shutil.rmtree(worktree_dir)
        report = rt.recover()
        self.assertTrue(any("worktree" in line for line in report["warnings"]))

    def test_agent_cannot_change_autonomy_or_advance_under_l0(self):
        self.rt.init(goal="Reviewed flow", name="demo", autonomy="L0")
        agent = Runtime(self.tmp, role="agent")
        with self.assertRaises(PermissionError_) as ctx:
            agent.advance()
        self.assertEqual(ctx.exception.code, "permission_denied")
        self.rt.advance()  # human advances
        self.rt.classify("feature")
        with self.assertRaises(PermissionError_):
            agent.advance()
        self.rt.advance()  # human enters CLARIFY
        with self.assertRaises(PermissionError_):
            agent.set_autonomy("L2")
        # Agent still does the work inside the phase.
        self.rt.register_agent("builder-1", "builder")
        decision = agent.decide(
            type="reversible", title="Pick stdlib", body="No dependency", actor="builder-1"
        )
        self.assertEqual(decision["id"], "D-01")
        self.assertEqual(self.rt.status()["phase"], "CLARIFY")


if __name__ == "__main__":
    unittest.main()
