import json
import unittest

from runtime.validators.state_validator import validate_workspace
from tests.helpers import RuntimeTestCase, run_verification


class FeatureWorkflowTest(RuntimeTestCase):
    def test_full_feature_workflow(self):
        tickets = self.reach_build(
            kind="feature",
            tickets=[
                {
                    "title": "CSV writer for active rows",
                    "description": "Expose GET /export.csv behind the existing auth.",
                    "acceptance": ["GET /export.csv returns 200 text/csv", "archived rows are excluded"],
                    "priority": 60,
                },
                {
                    "title": "Export button on dashboard",
                    "description": "Wire the button to the endpoint.",
                    "acceptance": ["button visible on dashboard", "click downloads the CSV"],
                    "blocked_by": ["T-001"],
                    "priority": 40,
                },
            ],
        )
        self.assertEqual(self.rt.status()["phase"], "BUILD")
        self.assertEqual(len(tickets), 2)

        # Human escalation blocks only its ticket; other work continues.
        item = self.rt.escalate(
            actor="builder-1",
            title="Export scope",
            question="Should archived rows be exported?",
            ticket_id="T-001",
            recommendation="Active rows only.",
            options=["active only", "all rows"],
        )
        self.assertEqual(item["id"], "H-01")
        self.assertEqual(self.rt.tickets()[0]["status"], "BLOCKED_HUMAN")
        self.assertEqual(self.rt.next()["next_ticket"], None)

        # Resolve and finish T-001 through claim -> evidence -> submit -> review.
        self.rt.resolve("H-01", "Active rows only.")
        result = self.complete_ticket("T-001")
        self.assertTrue(result["done"])
        self.assertEqual(self.rt.tickets()[0]["status"], "DONE")

        # T-002 becomes claimable now that its dependency is DONE.
        self.assertEqual(self.rt.next()["next_ticket"], "T-002")
        self.complete_ticket("T-002", agent="builder-2")

        self.assertEqual(self.rt.advance()["to"], "INTEGRATE")
        verification = run_verification(self.rt, "reviewer-1", summary="full suite green")
        self.assertEqual(verification["status"], "pass")
        self.assertEqual(self.rt.advance()["to"], "RETRO")

        finished = self.rt.finish(actor="coord-1")
        self.assertEqual(finished["status"], "DONE")
        status = self.rt.status()
        self.assertEqual(status["effective_status"], "DONE")
        self.assertEqual(status["phase"], "DONE")

        # Digest summarises outcome, tickets, evidence, decisions and human decisions.
        digest = self.rt.digest()
        for needle in (
            "Deliver the widget",
            "T-001",
            "T-002",
            "DONE",
            "H-01",
            "Active rows only.",
            "unittest",
            "Tests: 2 passing",
            "Reviews: 2 passing",
        ):
            self.assertIn(needle, digest, needle)
        self.assertTrue((self.rt.ws.dir / "digest.md").exists())
        self.assertTrue((self.rt.ws.dir / "spec.md").read_text().startswith("# Spec"))

        # Derived artifacts, audit log and schema validation are consistent.
        graph = json.loads((self.rt.ws.dir / "task-graph.json").read_text())
        self.assertEqual({t["id"]: t["status"] for t in graph["tickets"]}, {"T-001": "DONE", "T-002": "DONE"})
        self.assertTrue(self.rt.verify()["ok"])
        self.assertTrue(self.rt.doctor()["ok"])
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])
        event_types = [event["type"] for event in self.rt.events(limit=500)]
        for expected in (
            "run_initialized",
            "classified",
            "decision_recorded",
            "human_escalated",
            "human_resolved",
            "phase_advanced",
            "ticket_claimed",
            "evidence_recorded",
            "ticket_submitted",
            "ticket_done",
            "run_finished",
        ):
            self.assertIn(expected, event_types, expected)

    def test_phase_history_records_full_route(self):
        tickets = self.reach_build(kind="feature")
        self.complete_ticket(tickets[0]["id"])
        self.rt.advance()
        run_verification(self.rt, "coord-1")
        self.rt.advance()
        self.rt.finish()
        state = self.rt.ws.state()
        history = [entry["phase"] for entry in state["phase_history"]]
        self.assertEqual(
            history,
            ["INIT", "CLASSIFY", "CLARIFY", "SPEC", "SLICE", "BUILD", "INTEGRATE", "RETRO", "DONE"],
        )
        for entry in state["phase_history"][:-1]:
            self.assertIsNotNone(entry["exited_at"], entry)
        self.assertIsNone(state["phase_history"][-1]["exited_at"])

    def test_integration_failure_rework_cycle(self):
        tickets = self.reach_build(kind="feature")
        self.complete_ticket(tickets[0]["id"])
        self.rt.advance()  # INTEGRATE
        bad = run_verification(self.rt, "reviewer-1", passing=False, summary="integration regression")
        self.assertEqual(bad["status"], "fail")
        with self.assertRaises(Exception):
            self.rt.advance()  # RETRO needs a passing verification
        # Rework edge.
        self.assertEqual(self.rt.advance("BUILD")["to"], "BUILD")
        self.rt.reopen(tickets[0]["id"], "integration found a regression", actor="architect-1")
        self.complete_ticket(tickets[0]["id"])
        self.assertEqual(self.rt.advance()["to"], "INTEGRATE")
        run_verification(self.rt, "reviewer-1", summary="regression fixed")
        self.assertEqual(self.rt.advance()["to"], "RETRO")
        self.assertEqual(self.rt.finish()["status"], "DONE")
        digest = self.rt.digest()
        self.assertIn("Tickets reopened: 1", digest)
        self.assertIn("T-001", digest)
        events = [event["type"] for event in self.rt.events(limit=200)]
        self.assertIn("ticket_reopened", events)


if __name__ == "__main__":
    unittest.main()
