import unittest

from runtime.errors import ConflictError, GateError, PermissionError_
from tests.helpers import RuntimeTestCase, run_executed_evidence, run_verification


class EvidenceAndReviewTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.tickets = self.reach_build(kind="feature")
        self.ticket_id = self.tickets[0]["id"]

    def test_test_evidence_records_pass_fail_and_output(self):
        self.rt.claim("builder-1", self.ticket_id)
        item = self.rt.evidence_add(
            "builder-1",
            self.ticket_id,
            command="pytest -q tests/test_widget.py",
            exit_code=1,
            summary="first red run",
            output="FAILED tests/test_widget.py::test_widget - AssertionError\n",
        )
        self.assertEqual(item["status"], "fail")
        self.assertEqual(item["exit_code"], 1)
        self.assertEqual(item["kind"], "test")
        self.assertIsNotNone(item["output_path"])
        output_file = self.rt.ws.project / item["output_path"]
        self.assertTrue(output_file.exists())
        self.assertIn("AssertionError", output_file.read_text())
        passed = self.rt.evidence_add(
            "builder-1", self.ticket_id, command="pytest -q tests/test_widget.py", exit_code=0
        )
        self.assertEqual(passed["status"], "pass")
        self.assertEqual(passed["id"], "E-02")
        # Reported evidence is diagnostic only and never passes submit/review gates.
        self.assertFalse(passed["submission_eligible"])
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", self.ticket_id)

    def test_evidence_requires_command_and_integer_exit_code(self):
        self.rt.claim("builder-1", self.ticket_id)
        with self.assertRaises(Exception):
            self.rt.evidence_add("builder-1", self.ticket_id, command=" ", exit_code=0)
        with self.assertRaises(Exception):
            self.rt.evidence_add("builder-1", self.ticket_id, command="pytest", exit_code="zero")

    def test_only_the_claimant_records_test_evidence_for_in_progress_ticket(self):
        self.rt.claim("builder-1", self.ticket_id)
        with self.assertRaises(PermissionError_):
            self.rt.evidence_add("builder-2", self.ticket_id, command="pytest", exit_code=0)

    def test_submit_requires_latest_passing_test_evidence(self):
        self.rt.claim("builder-1", self.ticket_id)
        with self.assertRaises(GateError):
            self.rt.submit("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id, passing=False)
        with self.assertRaises(GateError) as ctx:
            self.rt.submit("builder-1", self.ticket_id)
        self.assertEqual(ctx.exception.details["latest_status"], "fail")
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        ticket = self.rt.submit("builder-1", self.ticket_id)
        self.assertEqual(ticket["status"], "IN_REVIEW")

    def test_submit_requires_the_claiming_agent(self):
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        with self.assertRaises(ConflictError):
            self.rt.submit("builder-2", self.ticket_id)

    def test_review_requires_a_different_agent_with_a_review_role(self):
        # Reviewer cannot review a ticket that is not in review yet.
        with self.assertRaises(ConflictError):
            self.rt.review("reviewer-1", self.ticket_id, "pass", "too early")
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.rt.submit("builder-1", self.ticket_id)
        # Builder role cannot review, even another builder.
        with self.assertRaises(Exception) as ctx:
            self.rt.review("builder-2", self.ticket_id, "pass", "looks fine to me")
        self.assertEqual(ctx.exception.message, "agent role 'builder' may not review tickets")
        result = self.rt.review("reviewer-1", self.ticket_id, "pass", "spec matched")
        self.assertTrue(result["done"])
        self.assertEqual(result["ticket"]["status"], "DONE")
        self.assertEqual(result["evidence"]["kind"], "review")

    def test_architect_cannot_review_their_own_work(self):
        self.rt.claim("architect-1", self.ticket_id)
        run_executed_evidence(self.rt, "architect-1", self.ticket_id)
        self.rt.submit("architect-1", self.ticket_id)
        with self.assertRaises(PermissionError_) as ctx:
            self.rt.review("architect-1", self.ticket_id, "pass", "self review")
        self.assertIn("independent review", ctx.exception.message)

    def test_review_pass_requires_latest_passing_test_evidence(self):
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.rt.submit("builder-1", self.ticket_id)
        # IN_REVIEW freezes evidence: a red-test injection must not alter the review gate.
        with self.assertRaises(ConflictError):
            self.rt.evidence_add("builder-1", self.ticket_id, command="pytest", exit_code=1)
        result = self.rt.review("reviewer-1", self.ticket_id, "pass", "passing evidence intact")
        self.assertTrue(result["done"])

    def test_review_failure_returns_ticket_to_repair_and_counts_a_failure(self):
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.rt.submit("builder-1", self.ticket_id)
        result = self.rt.review("reviewer-1", self.ticket_id, "fail", "missing empty-input case")
        self.assertFalse(result["done"])
        self.assertEqual(result["ticket"]["status"], "NEEDS_REPAIR")
        self.assertEqual(result["ticket"]["failures"], 1)
        self.assertEqual(result["failure"]["next_step"], "retry")
        self.assertEqual(self.rt.status()["counters"]["total_failures"], 1)
        # The repaired ticket can be claimed again and completed.
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id, summary="added case")
        self.rt.submit("builder-1", self.ticket_id)
        result = self.rt.review("reviewer-1", self.ticket_id, "pass", "case covered")
        self.assertTrue(result["done"])

    def test_review_notes_are_required(self):
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.rt.submit("builder-1", self.ticket_id)
        with self.assertRaises(Exception):
            self.rt.review("reviewer-1", self.ticket_id, "pass", "  ")

    def test_verify_ticket_and_run(self):
        self.rt.claim("builder-1", self.ticket_id)
        run_executed_evidence(self.rt, "builder-1", self.ticket_id)
        self.rt.submit("builder-1", self.ticket_id)
        report = self.rt.verify(self.ticket_id)
        self.assertFalse(report["ok"])
        self.assertTrue(any("review" in problem for problem in report["problems"]))
        self.rt.review("reviewer-1", self.ticket_id, "pass", "ok")
        self.assertTrue(self.rt.verify(self.ticket_id)["ok"])
        run_report = self.rt.verify()
        self.assertFalse(run_report["ok"])
        self.assertTrue(any("verification" in problem for problem in run_report["problems"]))

    def test_evidence_is_final_for_done_tickets(self):
        self.complete_ticket(self.ticket_id)
        with self.assertRaises(ConflictError):
            self.rt.evidence_add("builder-1", self.ticket_id, command="pytest", exit_code=1)

    def test_verification_evidence_requires_integrate_phase(self):
        with self.assertRaises(ConflictError):
            run_verification(self.rt, "coord-1")

    def test_verify_run_flags_dropped_tickets_as_acceptable(self):
        second = self.rt.add_ticket(title="Optional", acceptance=["nice to have"], actor="builder-1")
        self.rt.drop(second["id"], "not needed for this release")
        self.complete_ticket(self.ticket_id)
        self.rt.advance()  # INTEGRATE
        run_verification(self.rt, "coord-1")
        report = self.rt.verify()
        self.assertTrue(report["ok"], report["problems"])


if __name__ == "__main__":
    unittest.main()
