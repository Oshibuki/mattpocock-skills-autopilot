import unittest

from runtime.errors import GateError
from tests.helpers import RuntimeTestCase


class ResearchWorkflowTest(RuntimeTestCase):
    def test_research_route_records_findings_without_tickets(self):
        self.start_run(kind="research")
        self.rt.advance()  # CLARIFY
        self.rt.decide(
            type="fact",
            title="Two candidate libraries",
            body="candidate-a has 4k stars and a sync API; candidate-b has 9k stars and async API.",
            actor="builder-1",
            source="cmd:package research notes (checked docs)",
        )
        self.rt.decide(
            type="reversible",
            title="Recommend candidate-b",
            body="Async API fits the existing worker; smaller migration.",
            actor="builder-1",
        )
        # No spec written yet and no notes: RETRO is blocked by the gate.
        with self.assertRaises(GateError):
            self.rt.advance()
        notes = self.rt.ws.notes_dir / "findings.md"
        notes.write_text("# Findings\n\nRecommendation: candidate-b.\n", encoding="utf-8")
        self.assertEqual(self.rt.advance()["to"], "RETRO")
        self.rt.finish()
        status = self.rt.status()
        self.assertEqual(status["status"], "DONE")
        self.assertEqual(status["phase"], "DONE")
        self.assertIsNone(status["next_ticket"])
        self.assertTrue(self.rt.verify()["ok"])
        digest = self.rt.digest()
        self.assertIn("Kind: research", digest)
        self.assertIn("Recommend candidate-b", digest)


if __name__ == "__main__":
    unittest.main()
