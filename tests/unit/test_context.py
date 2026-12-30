import unittest

from runtime.errors import UsageError
from tests.helpers import RuntimeTestCase, run_executed_evidence


class ContextManagerTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.tickets = self.reach_build(kind="feature")

    def test_invalid_strategy_is_rejected(self):
        with self.assertRaises(UsageError):
            self.rt.context_choose("teleport")

    def test_choices_are_recorded_and_reset_the_counter(self):
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.assertGreater(self.rt.status()["context"]["since_reset"], 0)
        self.rt.context_choose("fresh", after_phase="BUILD", note="clean context per ticket", actor="builder-1")
        state = self.rt.ws.state()
        self.assertEqual(state["context"]["strategy"], "fresh")
        self.assertEqual(state["context"]["since_reset"], 0)
        self.assertEqual(state["context"]["choices"][-1]["after_phase"], "BUILD")

    def test_handoff_document_contains_resume_information(self):
        self.rt.escalate(
            actor="builder-1",
            title="Need product call",
            question="Export archived rows?",
            ticket_id="T-001",
            recommendation="Active only",
        )
        self.rt.decide(
            type="reversible", title="Use stdlib csv", body="No new dependency", actor="builder-1"
        )
        result = self.rt.handoff(note="Next session continues with T-001 after the answer.", actor="builder-1")
        text = result["text"]
        self.include_all(
            text,
            [
                "# Handoff",
                "Deliver the widget",
                "feature",
                "BUILD",
                "Need product call",
                "Active only",
                "Use stdlib csv",
                "Next session continues with T-001",
                "true at that moment",
            ],
        )
        self.assertTrue((self.rt.ws.dir / "handoff.md").exists())
        self.assertEqual(self.rt.ws.state()["context"]["handoff_count"] >= 1, True)

    def include_all(self, text, needles):
        for needle in needles:
            self.assertIn(needle, text, f"missing {needle!r} in handoff")

    def test_context_advice_turns_high_after_many_operations(self):
        for index in range(13):
            self.rt.decide(
                type="fact",
                title=f"Fact {index}",
                body="looked up",
                actor="builder-1",
                source="path:src/app.py",
            )
        advice = self.rt.status()["context"]
        self.assertEqual(advice["level"], "high")
        self.assertIn("fresh context", advice["recommendation"])
        self.rt.context_choose("handoff")
        self.assertEqual(self.rt.status()["context"]["level"], "ok")

    def test_resume_bundle_reports_next_ticket_and_open_items(self):
        item = self.rt.escalate(
            actor="builder-1", title="Q", question="Body", ticket_id="T-001", recommendation="A"
        )
        bundle = self.rt.resume()
        self.assertEqual(bundle["phase"], "BUILD")
        # T-001 is blocked by the human queue item and T-002 depends on T-001,
        # so no ticket is claimable until the human answers.
        self.assertIsNone(bundle["next_ticket"])
        self.assertEqual([entry["id"] for entry in bundle["open_human_items"]], [item["id"]])
        self.assertEqual(bundle["open_human_items"][0]["recommendation"], "A")
        self.assertIn("goal", bundle)

    def test_resume_includes_handoff_when_present(self):
        self.rt.handoff(note="handoff note")
        bundle = self.rt.resume()
        self.assertIsNotNone(bundle["handoff"])
        self.assertIn("handoff note", bundle["handoff"])


if __name__ == "__main__":
    unittest.main()
