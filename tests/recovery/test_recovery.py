import json
import unittest

from runtime import util
from runtime.errors import StateError
from runtime.validators.state_validator import validate_workspace
from tests.helpers import RuntimeTestCase, run_executed_evidence


class RecoveryTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        self.tickets = self.reach_build(kind="feature")

    def test_expired_lease_is_released(self):
        self.rt.claim("builder-1", "T-001", lease_seconds=0)
        report = self.rt.recover()
        ticket = self.rt.tickets()[0]
        self.assertEqual(ticket["status"], "READY")
        self.assertIsNone(ticket["claimed_by"])
        self.assertIsNone(ticket["lease"])
        self.assertEqual(ticket["attempts"], 1)
        self.assertTrue(any("T-001" in line for line in report["fixed"]))
        # The ticket can be claimed again, counting a new attempt.
        again = self.rt.claim("builder-2", "T-001")
        self.assertEqual(again["attempts"], 2)

    def test_expired_review_lease_returns_ticket_to_repair(self):
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["lease"]["expires_at"] = util.to_iso(util.plus_seconds(util.now_utc(), -5))
        self.rt.ws.save("tickets", data)
        report = self.rt.recover()
        ticket = self.rt.tickets()[0]
        self.assertEqual(ticket["status"], "NEEDS_REPAIR")
        self.assertIsNone(ticket["lease"])
        self.assertTrue(any("IN_REVIEW" in line for line in report["fixed"]))

    def test_blocked_human_without_open_item_returns_to_ready(self):
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["status"] = "BLOCKED_HUMAN"
        data["tickets"][0]["claimed_by"] = "builder-1"
        self.rt.ws.save("tickets", data)
        report = self.rt.recover()
        self.assertEqual(self.rt.tickets()[0]["status"], "READY")
        self.assertIsNone(self.rt.tickets()[0]["claimed_by"])
        self.assertTrue(any("BLOCKED_HUMAN" in line for line in report["fixed"]))

    def test_ticket_with_open_queue_item_is_marked_blocked(self):
        item = self.rt.escalate(actor="builder-1", title="Q", question="Body", ticket_id="T-001")
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["status"] = "READY"
        self.rt.ws.save("tickets", data)
        report = self.rt.recover()
        self.assertEqual(self.rt.tickets()[0]["status"], "BLOCKED_HUMAN")
        self.assertTrue(any("T-001" in line and "open human queue item" in line for line in report["fixed"]))

    def test_leftover_tmp_files_are_removed(self):
        junk = self.rt.ws.dir / ".state.json.deadbeef.tmp"
        junk.write_text("{half written", encoding="utf-8")
        report = self.rt.recover()
        self.assertFalse(junk.exists())
        self.assertTrue(any("tmp" in line or "temp" in line for line in report["fixed"]))

    def test_corrupted_state_is_restored_from_backup(self):
        # Several saves happened during bootstrap, so state.json.bak exists.
        self.assertTrue((self.rt.ws.dir / "state.json.bak").exists())
        (self.rt.ws.dir / "state.json").write_text("{ broken json", encoding="utf-8")
        report = self.rt.recover()
        self.assertTrue(any("state.json" in line and "restored" in line for line in report["fixed"]))
        self.assertTrue(any("may be stale" in line for line in report["warnings"]))
        self.assertEqual(self.rt.ws.state()["phase"], "BUILD")
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])

    def test_missing_tickets_file_is_restored_from_backup(self):
        tickets_path = self.rt.ws.dir / "tickets.json"
        self.assertTrue((self.rt.ws.dir / "tickets.json.bak").exists())
        tickets_path.unlink()
        report = self.rt.recover()
        self.assertTrue(tickets_path.exists())
        self.assertTrue(any("tickets.json" in line for line in report["fixed"]))
        self.assertEqual(self.rt.tickets()[0]["id"], "T-001")

    def test_missing_optional_file_without_backup_is_recreated_empty(self):
        notes_evidence = self.rt.ws.dir / "evidence" / "reviews.json"
        reviews_bak = notes_evidence.with_name("reviews.json.bak")
        for path in (notes_evidence, reviews_bak):
            if path.exists():
                path.unlink()
        report = self.rt.recover()
        self.assertTrue(notes_evidence.exists())
        self.assertEqual(json.loads(notes_evidence.read_text())["items"], [])
        self.assertTrue(any("reviews.json" in line for line in report["fixed"]))

    def test_unrecoverable_corruption_raises_state_error(self):
        # A fresh init writes state.json once, so no .bak exists yet.
        import shutil
        import tempfile
        from pathlib import Path
        from runtime.api import Runtime

        tmp = Path(tempfile.mkdtemp(prefix="amps-corrupt-"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        rt = Runtime(tmp, role="human")
        rt.init(goal="x", name="demo")
        # Remove the mirrored backup as well: nothing valid is left to restore from.
        (rt.ws.dir / "state.json.bak").unlink()
        (rt.ws.dir / "state.json").write_text("not json at all", encoding="utf-8")
        with self.assertRaises(StateError):
            rt.recover()

    def test_done_ticket_without_evidence_is_a_warning_not_a_rewrite(self):
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["status"] = "DONE"
        self.rt.ws.save("tickets", data)
        report = self.rt.recover()
        self.assertFalse(report["ok"])
        self.assertEqual(self.rt.tickets()[0]["status"], "DONE")
        self.assertTrue(any("evidence chain is incomplete" in line for line in report["warnings"]))

    def test_worktree_recorded_but_missing_is_a_warning(self):
        self.rt.claim("builder-1", "T-001")
        data = self.rt.ws.load("tickets")
        data["tickets"][0]["worktree"] = {
            "path": ".amps/worktrees/T-001",
            "branch": "amps/T-001",
            "created_at": util.to_iso(),
        }
        self.rt.ws.save("tickets", data)
        report = self.rt.recover()
        self.assertTrue(any("worktree" in line for line in report["warnings"]))
        self.assertTrue(any("T-001" in line for line in report["warnings"]))

    def test_recover_is_idempotent(self):
        self.rt.claim("builder-1", "T-001", lease_seconds=0)
        first = self.rt.recover()
        second = self.rt.recover()
        self.assertFalse(second["fixed"])
        self.assertEqual(self.rt.tickets()[0]["status"], "READY")
        self.assertTrue(validate_workspace(self.rt.ws)["ok"])


if __name__ == "__main__":
    unittest.main()
