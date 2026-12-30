"""Acceptance tests: multi-process concurrency, recovery and end-to-end consistency."""

import os
import subprocess
import sys
import time
import unittest

from runtime import identity
from runtime.api import Runtime
from runtime.errors import ConflictError, GateError, PermissionError_
from tests.helpers import REPO_ROOT, RuntimeTestCase, run_executed_evidence, run_verification


def _child_env(project):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["AMPS_HUMAN_TOKEN"] = (project / ".amps" / "trust" / "human.token").read_text(
        encoding="utf-8"
    ).strip()
    env.pop("AMPS_IDENTITY_TOKEN", None)
    env.pop("AMPS_AGENT_ID", None)
    return env


class AcceptanceTest(RuntimeTestCase):
    def _wait_for_signals(self, paths, children, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(path.exists() for path in paths):
                return
            if any(child.poll() is not None for child in children):
                self.fail("child exited before reaching the synchronization barrier")
            time.sleep(0.01)
        self.fail("children did not reach the synchronization barrier")

    def test_concurrent_claim_is_atomic_across_processes(self):
        self.reach_build(kind="feature")
        child_code = (
            "import os, sys, time; from pathlib import Path\n"
            "from runtime.api import Runtime\n"
            "from runtime.errors import ConflictError\n"
            "rt = Runtime(sys.argv[1])\n"
            "signals = Path(sys.argv[1]) / '.amps'\n"
            "(signals / ('claim-ready-' + str(os.getpid()))).touch()\n"
            "deadline = time.monotonic() + 20\n"
            "while not (signals / 'claim-release').exists():\n"
            "    if time.monotonic() >= deadline:\n"
            "        raise TimeoutError('claim barrier was not released')\n"
            "    time.sleep(0.01)\n"
            "try:\n"
            "    rt.claim(sys.argv[2], 'T-001')\n"
            "    print('CLAIMED')\n"
            "except ConflictError as exc:\n"
            "    print(type(exc).__name__)\n"
        )
        children = [
            subprocess.Popen(
                [sys.executable, "-c", child_code, str(self.tmp), agent],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=_child_env(self.tmp),
            )
            for agent in ("builder-1", "builder-2", "coord-1")
        ]
        try:
            self._wait_for_signals(
                [self.tmp / ".amps" / ("claim-ready-" + str(child.pid)) for child in children],
                children,
            )
            self.assertTrue(all(child.poll() is None for child in children))
            (self.tmp / ".amps" / "claim-release").touch()
            results = [child.communicate(timeout=30) for child in children]
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
                child.communicate(timeout=30)
        self.assertTrue(all(child.returncode == 0 for child in children), results)
        self.assertCountEqual(
            [stdout.strip() for stdout, _ in results],
            ["CLAIMED", "ConflictError", "ConflictError"],
        )
        ticket = self.rt.tickets()[0]
        self.assertEqual(ticket["attempts"], 1)
        self.assertIn(ticket["claimed_by"], ("builder-1", "builder-2", "coord-1"))

    def test_run_lock_is_free_while_evidence_command_runs(self):
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        slow_dir = self.tmp / "slow_tests"
        slow_dir.mkdir()
        (slow_dir / "test_wait.py").write_text(
            "import time\nimport unittest\nfrom pathlib import Path\n\n"
            "class EvidenceWaitTest(unittest.TestCase):\n"
            "    def test_wait(self):\n"
            "        Path('.amps/evidence-command-started').touch()\n"
            "        deadline = time.monotonic() + 10\n"
            "        while not Path('.amps/evidence-command-release').exists():\n"
            "            if time.monotonic() >= deadline:\n"
            "                self.fail('evidence barrier was not released')\n"
            "            time.sleep(0.01)\n",
            encoding="utf-8",
        )
        child_code = (
            "import sys; from runtime.api import Runtime\n"
            "rt = Runtime(sys.argv[1])\n"
            "item = rt.evidence_run('builder-1', 'T-001', "
            "[sys.executable, '-m', 'unittest', 'discover', '-s', 'slow_tests', '-p', 'test_*.py'])\n"
            "print(item['status'])\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", child_code, str(self.tmp)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_child_env(self.tmp),
        )
        try:
            self._wait_for_signals([self.tmp / ".amps" / "evidence-command-started"], [child])
            with self.rt.ws.lock(timeout=0.5):
                self.assertIsNone(child.poll(), "evidence command finished before the lock check")
                (self.tmp / ".amps" / "evidence-command-release").touch()
        finally:
            (self.tmp / ".amps" / "evidence-command-release").touch()
            try:
                stdout, stderr = child.communicate(timeout=30)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.communicate(timeout=30)
        self.assertEqual(child.returncode, 0, stderr)
        self.assertEqual(stdout.strip(), "pass", stderr)
        item = self.rt.evidence_list()["tests"][-1]
        self.assertTrue(item["submission_eligible"])
        output = (self.tmp / item["output_path"]).read_text(encoding="utf-8")
        self.assertIn("Ran 1 test", output)

    def test_end_to_end_consistency_from_init_to_done(self):
        self.reach_integrate(kind="feature")
        run_verification(self.rt, "reviewer-1", summary="full suite green")
        self.rt.advance()  # RETRO
        result = self.rt.finish()
        self.assertEqual(result["phase"], "DONE")
        self.assertEqual(self.rt.ws.state()["status"], "DONE")
        report = self.rt.doctor()
        self.assertTrue(report["ok"], report)
        self.assertTrue((self.tmp / ".amps" / "digest.md").exists())
        event_types = {e["type"] for e in self.rt.events()}
        for expected in (
            "run_initialized",
            "evidence_executed",
            "ticket_done",
            "verification_executed",
            "run_finished",
        ):
            self.assertIn(expected, event_types, expected)

    def test_same_uid_identity_attack_matrix(self):
        self.reach_build(kind="feature")
        self.rt.claim("builder-1", "T-001")
        run_executed_evidence(self.rt, "builder-1", "T-001")
        self.rt.submit("builder-1", "T-001")
        builder_token = identity.issue_agent_token(self.rt.ws, "builder-1", "builder")["token"]
        builder = Runtime(
            self.tmp,
            identity=identity.Identity("builder-1", "agent", "agent", "signed_token", "jti"),
        )
        with self.assertRaises(PermissionError_):
            builder.review("reviewer-1", "T-001", "pass", "impersonation")
        with self.assertRaises(PermissionError_):
            builder.register_agent("fake-reviewer", "reviewer")
        with self.assertRaises(PermissionError_):
            builder.authorize("git_push", branch_pattern="*")
        with self.assertRaises(PermissionError_):
            builder.decide(type="fact", title="T", body="B", actor="runtime")
        self.assertTrue(builder_token.startswith("v1."))
        with self.assertRaises((ConflictError, GateError)):
            self.rt.evidence_add("builder-1", "T-001", command="pytest", exit_code=0)


if __name__ == "__main__":
    unittest.main()
