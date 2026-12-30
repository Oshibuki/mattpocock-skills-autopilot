"""Check that CLI guidance leads to executable evidence and readable failure logs."""

import re
import shlex
from pathlib import Path

from runtime import router
from tests.helpers import RuntimeTestCase
from tests.integration.test_cli import run_cli


class EvidenceGuidanceTest(RuntimeTestCase):
    def cli(self, *args):
        result = run_cli(self.tmp, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def assert_failure_log(self, stdout):
        self.assertIn("output_path=", stdout)
        command = re.search(r"`(cat [^`]+)`", stdout).group(1)
        path = Path(shlex.split(command)[1])
        if not path.is_absolute():
            path = self.tmp / path
        self.assertIn("ModuleNotFoundError", path.read_text())
        self.assertIn("before changing", stdout)
        self.assertIn("discover -s tests -t .", stdout)

    def test_claim_recommends_executed_evidence(self):
        self.reach_build()
        stdout = self.cli("claim", "T-001", "--agent", "builder-1")
        self.assertIn("amps evidence run", stdout)
        self.assertNotIn("amps evidence add", stdout)

    def test_failed_test_exposes_log_then_discovery_command_passes(self):
        self.reach_build()
        self.cli("claim", "T-001", "--agent", "builder-1")
        stdout = self.cli("evidence", "run", "--agent", "builder-1", "--ticket", "T-001",
                          "--", "python3", "-m", "unittest", "missing_guidance_test")
        self.assert_failure_log(stdout)
        self.assertIn("output_path=", self.cli("evidence", "list"))
        (self.tmp / "widget.py").write_text("def double(n):\n    return n * 2\n")
        (self.tmp / "tests").mkdir()
        (self.tmp / "tests/__init__.py").write_text("")
        (self.tmp / "tests/test_widget.py").write_text(
            "import unittest\nfrom widget import double\n"
            "class WidgetTest(unittest.TestCase):\n"
            "    def test_double(self):\n        self.assertEqual(double(3), 6)\n")
        self.cli("evidence", "run", "--agent", "builder-1", "--ticket", "T-001", "--",
                 "python3", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v")
        self.cli("submit", "T-001", "--agent", "builder-1")

    def test_integration_hint_executes_verification_and_exposes_failure_log(self):
        self.reach_integrate()
        template = re.search(r"`(amps evidence [^`]+)`", router.next_action_hint("INTEGRATE")).group(1)
        args = shlex.split(template.replace("<id>", "coord-1").replace(
            "<command>", "python3 -m unittest missing_guidance_test"))[1:]
        self.assert_failure_log(self.cli(*args))

    def test_spec_hint_imports_real_file(self):
        self.reach_clarify()
        path = self.tmp / "SPEC.md"
        path.write_text("# Widget\n\nDouble a number.\n")
        template = re.search(r"`(amps spec [^`]+)`", router.next_action_hint("SPEC")).group(1)
        self.cli(*shlex.split(template.replace("<path>", str(path)))[1:])
        self.assertIn("Double a number", (self.tmp / ".amps/spec.md").read_text())
