#!/usr/bin/env python3
"""End-to-end workflow smoke test: drives a feature run through every phase with the Runtime.

Run from anywhere: python3 scripts/test_workflow.py
Exit code 0 means the whole loop (including human queue, evidence, review, digest) works.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime.api import Runtime  # noqa: E402
from runtime.validators.state_validator import validate_workspace  # noqa: E402
from runtime.store import Workspace  # noqa: E402

# A trivial always-passing test file. Python >= 3.4 exits with code 5 when unittest
# discovers nothing, so the "passing" evidence command must actually run a test.
DUMMY_PASSING_TEST_SOURCE = (
    "import unittest\n"
    "class DummyPassingTest(unittest.TestCase):\n"
    "    def test_ok(self):\n"
    "        self.assertTrue(True)\n"
)


def _ensure_passing_test(project: Path):
    (project / "no_such_test_dummy.py").write_text(DUMMY_PASSING_TEST_SOURCE, encoding="utf-8")


def _passing_command():
    return [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "no_such_test_*.py"]


def run_smoke(tmp: Path):
    rt = Runtime(tmp, role="human")
    rt.init(goal="Add a CSV export endpoint", name="smoke")
    rt.advance()
    rt.classify("feature")
    rt.register_agent("coord-1", "coordinator")
    rt.register_agent("builder-1", "builder")
    rt.register_agent("reviewer-1", "reviewer")
    rt.advance()  # CLARIFY

    rt.decide(
        type="fact",
        title="Stack",
        body="The app is a Flask service in src/app.py, tested with pytest.",
        actor="builder-1",
        source="path:src/app.py",
    )
    rt.escalate(
        actor="builder-1",
        title="Export scope",
        question="Should the export include archived rows?",
        recommendation="Active rows only.",
    )
    rt.set_spec("# Spec\n\nAdd GET /export.csv that streams active rows as text/csv.\n")
    rt.advance()  # SPEC
    rt.advance()  # SLICE
    rt.add_ticket(
        title="CSV writer for active rows",
        acceptance=["GET /export.csv returns 200 with text/csv", "archived rows excluded"],
        actor="builder-1",
    )
    rt.add_ticket(
        title="Export button",
        acceptance=["button visible on dashboard"],
        blocked_by=["T-001"],
        priority=40,
        actor="builder-1",
    )
    rt.advance()  # BUILD

    rt.claim("builder-1", "T-001")
    _ensure_passing_test(tmp)
    rt.evidence_run("builder-1", "T-001", _passing_command(), summary="red then green")
    rt.submit("builder-1", "T-001")
    rt.review("reviewer-1", "T-001", "pass", "spec matched, active rows only covered")

    rt.claim("builder-1", "T-002")
    rt.evidence_run("builder-1", "T-002", _passing_command(), summary="ui green")
    rt.submit("builder-1", "T-002")
    rt.review("reviewer-1", "T-002", "pass", "button tested")

    try:
        rt.advance()  # INTEGRATE is blocked by the open human item
        raise AssertionError("expected the open human queue item to block INTEGRATE")
    except Exception as exc:  # noqa: BLE001
        issues = exc.details.get("issues", []) if hasattr(exc, "details") else []
        assert any("human queue" in issue for issue in issues), exc

    rt.resolve("H-01", "Active rows only.")
    rt.advance()  # INTEGRATE
    rt.evidence_verify_run("reviewer-1", _passing_command(), summary="full suite green")
    rt.advance()  # RETRO
    result = rt.finish()
    assert result["status"] == "DONE"
    assert rt.verify()["ok"]
    validation = validate_workspace(Workspace(tmp))
    assert validation["ok"], validation["errors"]
    return rt


def main():
    # Hermetic bootstrap: point HOME at a throwaway dir and provide the single-use
    # installer code so the smoke run neither depends on nor pollutes the real
    # ~/.amps/install.code on the host.
    home = Path(tempfile.mkdtemp(prefix="amps-smoke-home-"))
    os.environ["HOME"] = str(home)
    os.environ["AMPS_INSTALL_CODE"] = "amps-smoke-install-code"
    tmp = Path(tempfile.mkdtemp(prefix="amps-smoke-"))
    try:
        rt = run_smoke(tmp)
        print("workflow smoke test: OK")
        print(f"  run: {rt.status()['run_id']} | status: {rt.status()['status']}")
        print("  digest preview:")
        for line in rt.digest().splitlines()[:12]:
            print("   ", line)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"workflow smoke test: FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
