import unittest

from runtime.api import Runtime
from runtime.errors import ConflictError, NotFoundError, PermissionError_
from tests.helpers import RuntimeTestCase


class HumanQueueTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.tickets = self.reach_build(kind="feature", tickets=[
            {"title": "First slice", "acceptance": ["works"]},
            {"title": "Second slice", "acceptance": ["works"], "blocked_by": ["T-001"]},
        ])

    def test_escalation_blocks_only_its_ticket_and_work_continues(self):
        item = self.rt.escalate(
            actor="builder-1",
            title="Clarify acceptance",
            question="Should archived rows be exported?",
            ticket_id="T-001",
            recommendation="No, active rows only",
            options=["active only", "all rows"],
        )
        self.assertEqual(item["id"], "H-01")
        self.assertEqual(item["status"], "OPEN")
        self.assertEqual(self.rt.tickets()[0]["status"], "BLOCKED_HUMAN")
        # A different, independent ticket stays claimable; here T-002 is blocked by T-001,
        # so add a third independent ticket to prove other work continues.
        third = self.rt.add_ticket(title="Independent slice", acceptance=["works"], actor="builder-1")
        claimable = self.rt.next()
        self.assertEqual(claimable["next_ticket"], third["id"])
        self.rt.claim("builder-1")
        # The escalated ticket cannot be claimed.
        with self.assertRaises(Exception) as ctx:
            self.rt.claim("builder-1", "T-001")
        self.assertEqual(ctx.exception.code, "conflict")

    def test_resolution_returns_the_ticket_to_ready(self):
        item = self.rt.escalate(
            actor="builder-1",
            title="Clarify",
            question="Which database?",
            ticket_id="T-001",
            recommendation="PostgreSQL",
        )
        resolved = self.rt.resolve(item["id"], "Use the existing SQLite database")
        self.assertEqual(resolved["status"], "RESOLVED")
        self.assertEqual(resolved["resolution"]["decided_by"], "user")
        self.assertEqual(resolved["released_ticket"], "T-001")
        ticket = next(t for t in self.rt.tickets() if t["id"] == "T-001")
        self.assertEqual(ticket["status"], "READY")

    def test_double_resolution_is_a_conflict(self):
        item = self.rt.escalate(actor="builder-1", title="Q", question="Body")
        self.rt.resolve(item["id"], "first answer")
        with self.assertRaises(ConflictError):
            self.rt.resolve(item["id"], "second answer")

    def test_agent_role_cannot_resolve(self):
        item = self.rt.escalate(actor="builder-1", title="Q", question="Body")
        agent_rt = Runtime(self.tmp, role="agent")
        with self.assertRaises(PermissionError_):
            agent_rt.resolve(item["id"], "agent decided this")
        self.assertEqual(self.rt.queue()["open"][0]["id"], item["id"])

    def test_resolution_does_not_unpark_a_parked_ticket(self):
        self.rt.park("T-001", "waiting for product decision")
        item = self.rt.escalate(
            actor="coord-1", title="Parked question", question="Proceed?", ticket_id="T-001"
        )
        self.assertEqual(self.rt.tickets()[0]["status"], "PARKED")
        resolved = self.rt.resolve(item["id"], "yes")
        self.assertIsNone(resolved["released_ticket"])
        self.assertEqual(self.rt.tickets()[0]["status"], "PARKED")
        unparked = self.rt.unpark("T-001")
        self.assertEqual(unparked["status"], "READY")
        self.assertEqual(unparked["attempts"], 0)
        self.assertEqual(unparked["failures"], 0)

    def test_unpark_requires_resolved_queue_items(self):
        self.rt.park("T-001", "blocked")
        self.rt.escalate(actor="coord-1", title="Q", question="ok?", ticket_id="T-001")
        with self.assertRaises(ConflictError):
            self.rt.unpark("T-001")
        self.rt.resolve("H-01", "yes")
        self.assertEqual(self.rt.unpark("T-001")["status"], "READY")

    def test_escalation_validation(self):
        with self.assertRaises(NotFoundError):
            self.rt.escalate(actor="builder-1", title="Q", question="Body", ticket_id="T-999")
        with self.assertRaises(Exception):
            self.rt.escalate(actor="builder-1", title="", question="Body")
        with self.assertRaises(Exception):
            self.rt.escalate(actor="unregistered", title="Q", question="Body")

    def test_escalating_a_done_ticket_is_rejected(self):
        self.complete_ticket("T-001")
        with self.assertRaises(Exception) as ctx:
            self.rt.escalate(actor="builder-1", title="Late", question="Too late?", ticket_id="T-001")
        self.assertEqual(ctx.exception.code, "usage_error")

    def test_queue_distinguishes_open_and_resolved(self):
        first = self.rt.escalate(actor="builder-1", title="One", question="Q1")
        second = self.rt.escalate(actor="builder-1", title="Two", question="Q2")
        self.rt.resolve(first["id"], "a1")
        queue = self.rt.queue()
        self.assertEqual([item["id"] for item in queue["open"]], [second["id"]])
        self.assertEqual([item["id"] for item in queue["resolved"]], [first["id"]])


if __name__ == "__main__":
    unittest.main()
