"""Regression tests for audit finding P0-1: evidence lifecycle and gate bypasses."""

from runtime.errors import ConflictError, GateError, PermissionError_
from tests.helpers import RuntimeTestCase, run_executed_evidence


class EvidenceLifecycleTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.tickets = self.reach_build(kind="feature")
        self.ticket_id = self.tickets[0]["id"]

    def test_ready_ticket_cannot_preset_passing_evidence(self):
        """A READY ticket must not accept evidence before it is claimed."""
        with self.assertRaises((ConflictError, PermissionError_, GateError)):
            self.rt.evidence_add("builder-1", self.ticket_id, command="pytest", exit_code=0)
        self.assertEqual(self.rt.ws.load("tests").get("items", []), [])

    def test_in_review_ticket_freezes_test_evidence(self):
        """No agent may add or replace test evidence while a ticket is IN_REVIEW."""
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.rt.submit("builder-1", self.ticket_id)
        with self.assertRaises((ConflictError, PermissionError_, GateError)):
            self.rt.evidence_add("builder-1", self.ticket_id, command="pytest", exit_code=1)
        with self.assertRaises((ConflictError, PermissionError_, GateError)):
            self.rt.evidence_add("builder-2", self.ticket_id, command="pytest", exit_code=0)
        self.assertEqual(len(self.rt.ws.load("tests").get("items", [])), 1)

    def test_reopen_invalidates_prior_test_and_review_evidence(self):
        """Reopening a DONE ticket must invalidate all evidence from the previous epoch."""
        self.complete_ticket(self.ticket_id)
        self.rt.reopen(self.ticket_id, "regression found", actor="architect-1")
        self.rt.claim("builder-1", self.ticket_id)
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", self.ticket_id)

    def test_reopen_requires_review_role(self):
        """A builder must not reopen a DONE ticket to reset its own budget."""
        self.complete_ticket(self.ticket_id)
        with self.assertRaises((PermissionError_, ConflictError)):
            self.rt.reopen(self.ticket_id, "rework", actor="builder-1")

    def test_evidence_records_epoch(self):
        """Evidence must be bound to the ticket's evidence epoch."""
        self.rt.claim("builder-1", self.ticket_id)
        item = run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.assertIn("epoch", item)
        self.assertEqual(item["epoch"], self.rt.tickets()[0]["evidence_epoch"])


if __name__ == "__main__":
    import unittest

    unittest.main()
