import json
import threading
import unittest

from runtime import task_graph
from runtime.errors import ConflictError, UsageError
from tests.helpers import RuntimeTestCase


class TaskGraphTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.tickets = self.reach_build(
            kind="feature",
            tickets=[
                {"title": "Low priority", "acceptance": ["a"], "priority": 10},
                {"title": "High priority", "acceptance": ["b"], "priority": 90},
                {"title": "Dependent", "acceptance": ["c"], "blocked_by": ["T-001"], "priority": 100},
            ],
        )

    def test_add_ticket_requires_acceptance_criteria(self):
        with self.assertRaises(UsageError) as ctx:
            self.rt.add_ticket(title="No acceptance", acceptance=[], actor="builder-1")
        self.assertIn("--acceptance", ctx.exception.message)

    def test_add_ticket_validates_priority_and_dependencies(self):
        with self.assertRaises(UsageError):
            self.rt.add_ticket(title="Bad priority", acceptance=["a"], priority=101)
        with self.assertRaises(UsageError) as ctx:
            self.rt.add_ticket(title="Orphan", acceptance=["a"], blocked_by=["T-999"])
        self.assertIn("unknown ticket", ctx.exception.message)
        duplicate = self.rt.add_ticket(
            title="Dedup", acceptance=["a"], blocked_by=["T-001", "T-001"], actor="builder-1"
        )
        self.assertEqual(duplicate["blocked_by"], ["T-001"])

    def test_priority_and_dependencies_drive_next_ticket(self):
        summary = self.rt.next()
        # T-003 is highest priority but blocked by T-001; T-002 wins next.
        self.assertEqual(summary["next_ticket"], "T-002")
        self.assertEqual(summary["ready_tickets"], ["T-002", "T-001"])
        blocked = {entry["id"]: entry["why"] for entry in summary["blocked"]}
        self.assertIn("blocked by T-001", blocked["T-003"])

    def test_dependent_ticket_cannot_be_claimed_before_dependency(self):
        with self.assertRaises(ConflictError) as ctx:
            self.rt.claim("builder-1", "T-003")
        self.assertEqual(ctx.exception.details["ticket"], "T-003")
        self.complete_ticket("T-001")
        ticket = self.rt.claim("builder-2", "T-003")
        self.assertEqual(ticket["status"], "IN_PROGRESS")

    def test_cycle_detection_on_hand_edited_graph(self):
        data = self.rt.ws.load("tickets")
        for ticket in data["tickets"]:
            if ticket["id"] == "T-001":
                ticket["blocked_by"] = ["T-003"]
        issues = task_graph.graph_issues(data)
        self.assertTrue(any("cycle" in issue for issue in issues), issues)
        self.rt.ws.save("tickets", data)
        doctor = self.rt.doctor()
        self.assertFalse(doctor["ok"])
        self.assertTrue(any("cycle" in error for error in doctor["errors"]))

    def test_task_graph_file_is_derived_from_tickets(self):
        graph = json.loads((self.rt.ws.dir / "task-graph.json").read_text())
        self.assertEqual([ticket["id"] for ticket in graph["tickets"]], ["T-001", "T-002", "T-003"])
        edges = {ticket["id"]: ticket["blocked_by"] for ticket in graph["tickets"]}
        self.assertEqual(edges["T-003"], ["T-001"])
        card = (self.rt.ws.dir / "tickets" / "T-001.md").read_text()
        self.assertIn("# T-001: Low priority", card)
        self.assertIn("- [ ] a", card)

    def test_agent_cannot_hold_two_tickets(self):
        self.rt.claim("builder-1", "T-001")
        with self.assertRaises(ConflictError) as ctx:
            self.rt.claim("builder-1", "T-002")
        self.assertIn("already holds", ctx.exception.message)

    def test_other_agent_cannot_claim_a_live_lease(self):
        self.rt.claim("builder-1", "T-001")
        with self.assertRaises(ConflictError) as ctx:
            self.rt.claim("builder-2", "T-001")
        self.assertEqual(ctx.exception.details["claimed_by"], "builder-1")

    def test_expired_lease_can_be_reclaimed(self):
        self.rt.claim("builder-1", "T-001", lease_seconds=0)
        reclaimed = self.rt.claim("builder-2", "T-001")
        self.assertEqual(reclaimed["claimed_by"], "builder-2")
        self.assertEqual(reclaimed["attempts"], 2)

    def test_heartbeat_extends_the_lease_and_requires_the_holder(self):
        self.rt.claim("builder-1", "T-001", lease_seconds=60)
        before = self.rt.tickets()[0]["lease"]["expires_at"]
        updated = self.rt.heartbeat("builder-1", "T-001", lease_seconds=600)
        self.assertGreater(updated["lease"]["expires_at"], before)
        with self.assertRaises(ConflictError):
            self.rt.heartbeat("builder-2", "T-001")

    def test_concurrent_claims_have_exactly_one_winner(self):
        results = []
        barrier = threading.Barrier(2)

        def worker(agent):
            from runtime.api import Runtime

            runtime = Runtime(self.tmp, role="agent")
            barrier.wait()
            try:
                ticket = runtime.claim(agent, "T-001")
                results.append((agent, "won", ticket["claimed_by"]))
            except Exception as exc:  # noqa: BLE001
                results.append((agent, "lost", type(exc).__name__))

        threads = [
            threading.Thread(target=worker, args=("builder-1",)),
            threading.Thread(target=worker, args=("builder-2",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [result for result in results if result[1] == "won"]
        losers = [result for result in results if result[1] == "lost"]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), 1, results)
        self.assertEqual(self.rt.tickets()[0]["attempts"], 1)

    def test_unregistered_agent_and_wrong_role_cannot_claim(self):
        with self.assertRaises(Exception) as ctx:
            self.rt.claim("ghost-1", "T-001")
        self.assertEqual(ctx.exception.code, "not_found")
        self.rt.register_agent("research-1", "researcher")
        with self.assertRaises(UsageError) as ctx:
            self.rt.claim("research-1", "T-001")
        self.assertIn("may not claim tickets", ctx.exception.message)

    def test_claim_is_only_allowed_in_build_phase(self):
        for ticket_id in ("T-002", "T-001", "T-003"):
            self.complete_ticket(ticket_id)
        self.rt.advance()  # INTEGRATE
        self.rt.reopen("T-001", "integration found a gap", actor="architect-1")
        with self.assertRaises(ConflictError) as ctx:
            self.rt.claim("builder-1", "T-001")
        self.assertIn("BUILD", ctx.exception.message)
        self.rt.advance("BUILD")
        claimed = self.rt.claim("builder-1", "T-001")
        self.assertEqual(claimed["status"], "IN_PROGRESS")

    def test_reopen_resets_attempts_and_returns_to_ready(self):
        self.complete_ticket("T-001")
        ticket = self.rt.reopen("T-001", "integration found a gap", actor="architect-1")
        self.assertEqual(ticket["status"], "READY")
        self.assertEqual(ticket["attempts"], 0)
        self.assertEqual(ticket["failures"], 0)
        self.assertIsNone(ticket["claimed_by"])
        with self.assertRaises(UsageError):
            self.rt.reopen("T-002", "not done yet", actor="architect-1")


if __name__ == "__main__":
    unittest.main()
