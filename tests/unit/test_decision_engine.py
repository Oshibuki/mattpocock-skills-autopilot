import unittest

from runtime.errors import UsageError
from tests.helpers import RuntimeTestCase


class DecisionLedgerTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.reach_clarify("feature")

    def test_fact_requires_a_source(self):
        with self.assertRaises(UsageError) as ctx:
            self.rt.decide(type="fact", title="Stack", body="It is Flask", actor="builder-1")
        self.assertIn("--source", ctx.exception.message)
        decision = self.add_fact()
        self.assertEqual(decision["id"], "D-01")
        self.assertEqual(decision["source"], "path:src/app.py")

    def test_precedent_requires_a_basis(self):
        with self.assertRaises(UsageError) as ctx:
            self.rt.decide(type="precedent", title="Naming", body="Follow module style", actor="builder-1")
        self.assertIn("--basis", ctx.exception.message)
        decision = self.rt.decide(
            type="precedent",
            title="Naming",
            body="Follow the existing snake_case style",
            actor="builder-1",
            basis="ADR-0003 and src/app.py",
        )
        self.assertEqual(decision["type"], "precedent")

    def test_reversible_decision_is_recorded_without_extra_fields(self):
        decision = self.rt.decide(
            type="reversible",
            title="Use stdlib csv",
            body="No new dependency needed",
            actor="builder-1",
        )
        self.assertEqual(decision["type"], "reversible")
        self.assertIsNone(decision["human_item"])

    def test_one_way_door_creates_a_human_queue_item_and_blocks_the_ticket(self):
        self.add_fact()
        self.rt.set_spec("# Spec\n")
        self.rt.advance()
        self.rt.advance()
        ticket = self.rt.add_ticket(title="Change public API", acceptance=["versioned"], actor="builder-1")
        self.rt.advance()
        decision = self.rt.decide(
            type="one_way_door",
            title="Drop the v1 API",
            body="Removing an endpoint is irreversible for clients",
            actor="builder-1",
            ticket_id=ticket["id"],
        )
        self.assertEqual(decision["human_item"], "H-01")
        queue = self.rt.queue()
        self.assertEqual(queue["open"][0]["id"], "H-01")
        self.assertEqual(queue["open"][0]["ticket_id"], ticket["id"])
        self.assertEqual(self.rt.tickets()[0]["status"], "BLOCKED_HUMAN")

    def test_authorization_is_not_a_decision_type(self):
        with self.assertRaises(UsageError) as ctx:
            self.rt.decide(
                type="authorization",
                title="Push",
                body="The agent may push",
                actor="builder-1",
            )
        self.assertEqual(ctx.exception.message, "unknown decision type")
        self.assertIn("amps authorize", ctx.exception.details["hint"])

    def test_unknown_tag_and_unknown_ticket_are_rejected(self):
        with self.assertRaises(UsageError):
            self.rt.decide(type="reversible", title="X", body="Y", actor="builder-1", tag="other")
        with self.assertRaises(Exception) as ctx:
            self.rt.decide(
                type="reversible", title="X", body="Y", actor="builder-1", ticket_id="T-999"
            )
        self.assertEqual(ctx.exception.code, "not_found")

    def test_ids_are_sequential_and_never_reused(self):
        first = self.add_fact()
        second = self.rt.decide(
            type="reversible", title="Second", body="Also fine", actor="builder-1"
        )
        self.assertEqual((first["id"], second["id"]), ("D-01", "D-02"))
        self.assertEqual(len(self.rt.decisions()), 2)

    def test_strategy_switch_decision_clears_the_ticket_flag(self):
        self.add_fact()
        self.rt.set_spec("# Spec\n")
        self.rt.advance()  # SPEC
        self.rt.advance()  # SLICE
        ticket = self.rt.add_ticket(title="Slice", acceptance=["works"], actor="builder-1")
        self.rt.advance()  # BUILD
        ticket_id = ticket["id"]
        self.rt.claim("builder-1", ticket_id)
        first = self.rt.fail("builder-1", ticket_id, "design", "approach A is wrong")
        self.assertFalse(first["strategy_switch_required"])
        self.rt.claim("builder-1", ticket_id)
        result = self.rt.fail("builder-1", ticket_id, "design", "approach A still wrong")
        self.assertTrue(result["strategy_switch_required"])
        with self.assertRaises(Exception):
            self.rt.claim("builder-1", ticket_id)
        decision = self.rt.decide(
            type="reversible",
            title="Switch to approach B",
            body="Rebuild using the existing serializer",
            actor="builder-1",
            ticket_id=ticket_id,
            tag="strategy_switch",
        )
        self.assertEqual(decision["tag"], "strategy_switch")
        ticket = self.rt.tickets()[0]
        self.assertFalse(ticket["strategy_switch_required"])


if __name__ == "__main__":
    unittest.main()
