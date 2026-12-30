import unittest

from runtime import state_machine
from runtime.errors import GateError, TransitionError
from tests.helpers import RuntimeTestCase, run_verification


class StateMachineTest(RuntimeTestCase):
    def test_every_route_plan_starts_with_init_and_ends_with_done(self):
        for kind in state_machine.KINDS:
            plan = state_machine.plan_for(kind)
            self.assertEqual(plan[0], "INIT", kind)
            self.assertEqual(plan[-1], "DONE", kind)
            self.assertEqual(plan[1], "CLASSIFY", kind)
            self.assertEqual(plan[2], "CLARIFY", kind)

    def test_transitions_are_plan_specific(self):
        feature = state_machine.ROUTE_PLANS["feature"]
        bug = state_machine.ROUTE_PLANS["bug"]
        self.assertIn("SPEC", feature)
        self.assertNotIn("SPEC", bug)
        self.assertNotIn("SLICE", bug)

    def test_advance_before_classify_is_rejected(self):
        self.rt.init(goal="Test goal", name="demo")
        self.rt.advance()  # INIT -> CLASSIFY
        with self.assertRaises(TransitionError) as ctx:
            self.rt.advance()  # CLARIFY is not in the INIT/CLASSIFY plan yet
        self.assertEqual(ctx.exception.code, "transition_error")

    def test_classify_requires_classify_phase(self):
        self.rt.init(goal="Test goal", name="demo")
        with self.assertRaises(Exception):
            self.rt.classify("feature")

    def test_classify_cannot_change_kind_after_being_set(self):
        self.start_run(kind="feature")
        with self.assertRaises(Exception) as ctx:
            self.rt.classify("bug")
        self.assertEqual(ctx.exception.code, "conflict")

    def test_feature_cannot_skip_spec_and_slice(self):
        self.reach_clarify("feature")
        self.add_fact()
        with self.assertRaises(TransitionError):
            self.rt.advance("BUILD")
        with self.assertRaises(TransitionError):
            self.rt.advance("SLICE")

    def test_bug_route_goes_clarify_to_build(self):
        self.reach_clarify("bug")
        self.add_fact()
        self.add_tickets([{"title": "Fix crash", "acceptance": ["no crash on empty input"]}])
        result = self.rt.advance()
        self.assertEqual(result["to"], "BUILD")

    def test_spec_gate_requires_spec_and_a_decision(self):
        self.start_run("feature")
        self.rt.advance()  # CLARIFY
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()  # SPEC
        joined = " ".join(ctx.exception.details["issues"])
        self.assertIn("spec.md", joined)
        self.assertIn("decision", joined)
        self.rt.set_spec("# Spec\n")
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()
        self.assertIn("decision", " ".join(ctx.exception.details["issues"]))
        self.add_fact()
        self.assertEqual(self.rt.advance()["to"], "SPEC")

    def test_build_gate_requires_tickets(self):
        self.start_run("feature")
        self.rt.advance()
        self.add_fact()
        self.rt.set_spec("# Spec\n")
        self.rt.advance()  # SPEC
        self.rt.advance()  # SLICE
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()  # BUILD
        self.assertIn("task graph is empty", " ".join(ctx.exception.details["issues"]))

    def test_integrate_gate_requires_finished_tickets_and_empty_queue(self):
        tickets = self.reach_build(kind="feature")
        self.rt.claim("builder-1", tickets[0]["id"])
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()
        self.assertIn(tickets[0]["id"], " ".join(ctx.exception.details["issues"]))
        with self.assertRaises(GateError):
            self.rt.advance("INTEGRATE")
        self.rt.fail("builder-1", tickets[0]["id"], "model", "first attempt got stuck")
        self.complete_ticket(tickets[0]["id"])
        self.assertEqual(self.rt.advance()["to"], "INTEGRATE")

    def test_integrate_gate_blocked_by_open_human_items(self):
        tickets = self.reach_build(kind="feature")
        item = self.rt.escalate(
            actor="coord-1",
            title="Question",
            question="Which format?",
            recommendation="CSV",
            options=["CSV", "JSON"],
        )
        self.complete_ticket(tickets[0]["id"])
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()  # INTEGRATE
        self.assertIn("human queue", " ".join(ctx.exception.details["issues"]))
        self.rt.resolve(item["id"], "CSV")
        self.assertEqual(self.rt.advance()["to"], "INTEGRATE")

    def test_retro_gate_requires_passing_verification(self):
        self.reach_integrate(kind="feature")
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()  # RETRO
        self.assertIn("verification", " ".join(ctx.exception.details["issues"]))
        run_verification(self.rt, "coord-1", passing=False, summary="red")
        with self.assertRaises(GateError):
            self.rt.advance()
        run_verification(self.rt, "coord-1", summary="green")
        self.assertEqual(self.rt.advance()["to"], "RETRO")

    def test_rework_edge_integrate_to_build_is_allowed(self):
        tickets = self.reach_integrate(kind="feature")
        run_verification(self.rt, "coord-1", passing=False, summary="integration failed")
        result = self.rt.advance("BUILD")
        self.assertEqual(result["to"], "BUILD")
        self.rt.reopen(tickets[0]["id"], "fix integration", actor="architect-1")
        self.assertEqual(self.rt.tickets()[0]["status"], "READY")
        self.complete_ticket(tickets[0]["id"])
        self.rt.advance()  # INTEGRATE again
        run_verification(self.rt, "coord-1", summary="green")
        self.assertEqual(self.rt.advance()["to"], "RETRO")

    def test_backward_transitions_are_rejected(self):
        self.reach_build(kind="feature")
        with self.assertRaises(TransitionError):
            self.rt.advance("SPEC")
        with self.assertRaises(TransitionError):
            self.rt.advance("CLARIFY")

    def test_finish_requires_retro_phase_and_ends_run(self):
        self.reach_integrate(kind="feature")
        run_verification(self.rt, "coord-1", summary="green")
        with self.assertRaises(GateError):
            self.rt.finish()
        self.rt.advance()  # RETRO
        result = self.rt.finish()
        self.assertEqual(result["phase"], "DONE")
        self.assertEqual(self.rt.status()["status"], "DONE")
        with self.assertRaises(Exception):
            self.rt.advance()

    def test_research_route_goes_straight_to_retro(self):
        self.start_run("research")
        self.rt.advance()  # CLARIFY
        self.add_fact()
        with self.assertRaises(GateError) as ctx:
            self.rt.advance()  # RETRO needs notes or spec
        self.assertIn("notes", " ".join(ctx.exception.details["issues"]))
        self.rt.set_spec("# Findings\n\nOption A is simpler.\n")
        self.assertEqual(self.rt.advance()["to"], "RETRO")
        self.rt.finish()
        self.assertEqual(self.rt.status()["status"], "DONE")


if __name__ == "__main__":
    unittest.main()
