import unittest

from runtime import budget
from runtime.api import Runtime
from runtime.errors import BudgetError, ConflictError, PermissionError_, UsageError
from tests.helpers import RuntimeTestCase, run_executed_evidence


class BudgetAndCircuitTest(RuntimeTestCase):
    def test_failure_guidance_for_every_type(self):
        self.assertEqual(set(budget.FAILURE_TYPES), set(budget.FAILURE_GUIDANCE))
        for failure_type in budget.FAILURE_TYPES:
            self.assertTrue(budget.FAILURE_GUIDANCE[failure_type])

    def test_second_failure_requires_a_strategy_switch(self):
        tickets = self.reach_build(kind="feature", max_attempts_per_ticket=3)
        ticket_id = tickets[0]["id"]
        self.rt.claim("builder-1", ticket_id)
        first = self.rt.fail("builder-1", ticket_id, "model", "first approach failed")
        self.assertEqual(first["next_step"], "retry")
        self.assertFalse(first["strategy_switch_required"])
        # second attempt is allowed without a strategy switch
        self.rt.claim("builder-1", ticket_id)
        second = self.rt.fail("builder-1", ticket_id, "model", "second attempt failed")
        self.assertTrue(second["strategy_switch_required"])
        self.assertEqual(second["next_step"], "switch_strategy")
        with self.assertRaises(ConflictError) as ctx:
            self.rt.claim("builder-1", ticket_id)
        self.assertIn("strategy switch", ctx.exception.message)
        self.rt.decide(
            type="reversible",
            title="Try approach C",
            body="Use a different seam instead of patching the parser",
            actor="builder-1",
            ticket_id=ticket_id,
            tag="strategy_switch",
        )
        third = self.rt.claim("builder-1", ticket_id)
        self.assertEqual(third["attempts"], 3)

    def test_exhausted_ticket_is_parked_and_escalated(self):
        tickets = self.reach_build(kind="feature", max_attempts_per_ticket=2)
        ticket_id = tickets[0]["id"]
        self.rt.claim("builder-1", ticket_id)
        self.rt.fail("builder-1", ticket_id, "test_failure", "red")
        self.rt.decide(
            type="reversible", title="Switch", body="another approach", actor="builder-1",
            ticket_id=ticket_id, tag="strategy_switch",
        )
        self.rt.claim("builder-1", ticket_id)
        result = self.rt.fail("builder-1", ticket_id, "test_failure", "still red")
        self.assertTrue(result["parked"])
        self.assertEqual(result["next_step"], "wait_for_human")
        self.assertTrue(result["escalation"].startswith("H-"))
        ticket = self.rt.tickets()[0]
        self.assertEqual(ticket["status"], "PARKED")
        queue = self.rt.queue()
        self.assertEqual(queue["open"][0]["ticket_id"], ticket_id)
        # Parked tickets are not claimable and block integration.
        with self.assertRaises(ConflictError):
            self.rt.claim("builder-1", ticket_id)

    def test_ticket_exhaustion_on_claim_is_auto_parked_and_escalated(self):
        tickets = self.reach_build(kind="feature", max_attempts_per_ticket=1)
        ticket_id = tickets[0]["id"]
        self.rt.claim("builder-1", ticket_id)
        self.rt.fail("builder-1", ticket_id, "environment", "missing dependency")
        # Ticket was parked at the first failure because max attempts is 1.
        self.assertEqual(self.rt.tickets()[0]["status"], "PARKED")

    def test_iteration_budget_opens_the_circuit(self):
        tickets = self.reach_build(
            kind="feature",
            tickets=[{"title": "One", "acceptance": ["a"]}, {"title": "Two", "acceptance": ["b"]}],
            max_iterations=1,
        )
        self.rt.claim("builder-1", tickets[0]["id"])
        run_executed_evidence(self.rt, "builder-1", tickets[0]["id"])
        self.rt.submit("builder-1", tickets[0]["id"])
        self.rt.review("reviewer-1", tickets[0]["id"], "pass", "ok")
        with self.assertRaises(BudgetError) as ctx:
            self.rt.claim("builder-1", tickets[1]["id"])
        self.assertIn("iteration budget", ctx.exception.message)
        status = self.rt.status()
        self.assertTrue(status["circuit"]["open"])
        self.assertEqual(status["status"], "BLOCKED")
        # Other execution commands are blocked while the circuit is open.
        with self.assertRaises(BudgetError):
            self.rt.add_ticket(title="Third", acceptance=["c"])
        agent_rt = Runtime(self.tmp, role="agent")
        with self.assertRaises(PermissionError_):
            agent_rt.breaker_reset()
        human = Runtime(self.tmp, role="human")
        result = human.breaker_reset()
        self.assertEqual(result["status"], "ACTIVE")
        self.assertFalse(result["circuit_open"])

    def test_total_failure_budget_opens_the_circuit_across_tickets(self):
        tickets = self.reach_build(
            kind="feature",
            tickets=[{"title": "One", "acceptance": ["a"]}, {"title": "Two", "acceptance": ["b"]}],
            max_attempts_per_ticket=5,
            max_total_failures=2,
        )
        self.rt.claim("builder-1", tickets[0]["id"])
        self.rt.fail("builder-1", tickets[0]["id"], "external_dependency", "registry down")
        self.assertFalse(self.rt.status()["circuit"]["open"])
        self.rt.decide(
            type="reversible", title="Stub", body="stub the registry", actor="builder-1",
            ticket_id=tickets[0]["id"], tag="strategy_switch",
        )
        self.rt.claim("builder-1", tickets[0]["id"])
        result = self.rt.fail("builder-1", tickets[0]["id"], "external_dependency", "still down")
        self.assertTrue(result["circuit_open"])
        self.assertTrue(self.rt.status()["circuit"]["open"])
        with self.assertRaises(BudgetError):
            self.rt.claim("builder-1", tickets[0]["id"])
        with self.assertRaises(BudgetError):
            self.rt.advance()
        # Human reset clears the failure streak and unblocks the run.
        self.rt.breaker_reset()
        self.assertEqual(self.rt.status()["status"], "ACTIVE")

    def test_unknown_failure_type_is_rejected(self):
        tickets = self.reach_build(kind="feature")
        self.rt.claim("builder-1", tickets[0]["id"])
        with self.assertRaises(UsageError):
            self.rt.fail("builder-1", tickets[0]["id"], "cosmic_ray", "who knows")

    def test_failure_requires_a_reason(self):
        tickets = self.reach_build(kind="feature")
        self.rt.claim("builder-1", tickets[0]["id"])
        with self.assertRaises(UsageError):
            self.rt.fail("builder-1", tickets[0]["id"], "model", "  ")


if __name__ == "__main__":
    unittest.main()
