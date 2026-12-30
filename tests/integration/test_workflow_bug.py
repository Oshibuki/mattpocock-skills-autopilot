import unittest

from runtime.errors import GateError
from tests.helpers import RuntimeTestCase, run_executed_evidence, run_verification


class BugWorkflowTest(RuntimeTestCase):
    def test_bug_fix_flow_with_failed_review_and_repair(self):
        tickets = self.reach_build(
            kind="bug",
            tickets=[
                {
                    "title": "Fix crash on empty CSV input",
                    "description": "Exporting when there are zero active rows raises IndexError.",
                    "acceptance": ["GET /export.csv with no rows returns 200 with a header only"],
                }
            ],
        )
        state = self.rt.ws.state()
        self.assertNotIn("SPEC", state["plan"])
        self.assertNotIn("SLICE", state["plan"])
        self.assertEqual(state["phase"], "BUILD")
        ticket_id = tickets[0]["id"]

        # Builder claims, writes a regression test, records the red run and a failure.
        self.rt.claim("builder-1", ticket_id)
        red = run_executed_evidence(self.rt, "builder-1", ticket_id, passing=False, summary="red")
        self.assertEqual(red["status"], "fail")
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", ticket_id)
        failed = self.rt.fail("builder-1", ticket_id, "test_failure", "regression test reproduces the IndexError")
        self.assertEqual(failed["next_step"], "retry")
        self.assertEqual(self.rt.tickets()[0]["status"], "NEEDS_REPAIR")

        # Reclaimed, fixed, red -> green.
        self.rt.claim("builder-1", ticket_id)
        run_executed_evidence(self.rt, "builder-1", ticket_id, summary="green")
        self.rt.submit("builder-1", ticket_id)

        # First review rejects: builder forgot the empty-body edge case.
        rejected = self.rt.review(
            "reviewer-1", ticket_id, "fail", "body is None when there are no rows; add the edge case"
        )
        self.assertFalse(rejected["done"])
        self.assertEqual(rejected["ticket"]["status"], "NEEDS_REPAIR")
        self.assertEqual(rejected["ticket"]["failures"], 2)
        self.assertEqual(rejected["failure"]["next_step"], "switch_strategy")
        self.assertTrue(rejected["ticket"]["strategy_switch_required"])

        # A strategy switch decision is required before the next claim.
        with self.assertRaises(Exception) as ctx:
            self.rt.claim("builder-1", ticket_id)
        self.assertIn("strategy switch", ctx.exception.message)
        self.rt.decide(
            type="reversible",
            title="Return an empty body explicitly",
            body="Handle the zero-row branch before serializing instead of patching the serializer.",
            actor="builder-1",
            ticket_id=ticket_id,
            tag="strategy_switch",
        )
        self.rt.claim("builder-1", ticket_id)
        run_executed_evidence(self.rt, "builder-1", ticket_id, summary="green")
        self.rt.submit("builder-1", ticket_id)
        passed = self.rt.review("reviewer-1", ticket_id, "pass", "edge case covered, regression test present")
        self.assertTrue(passed["done"])
        self.assertEqual(self.rt.tickets()[0]["status"], "DONE")

        self.assertEqual(self.rt.advance()["to"], "INTEGRATE")
        run_verification(self.rt, "reviewer-1", summary="full suite green")
        self.assertEqual(self.rt.advance()["to"], "RETRO")
        self.rt.finish()
        digest = self.rt.digest()
        self.assertIn("Kind: bug", digest)
        self.assertIn("T-001 failed 2 times", digest)
        self.assertIn("Tickets reopened: 0", digest)
        self.assertTrue(self.rt.verify()["ok"])


if __name__ == "__main__":
    unittest.main()
