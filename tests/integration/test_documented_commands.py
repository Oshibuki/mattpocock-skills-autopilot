"""Execute the evidence command templates that agents read in the skills."""

import json
import re
import shlex

from runtime import identity
from tests.helpers import PASSING_TEST_COMMAND, REPO_ROOT, RuntimeTestCase, ensure_passing_test_file
from tests.integration.test_cli import run_cli


class DocumentedEvidenceCommandsTest(RuntimeTestCase):
    def documented_command(self, relative_path, verification=False):
        text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        action = r"(?:verify-run|verify)" if verification else r"(?:run|add)"
        match = re.search(r"(amps evidence " + action + r"\b.*?)(?:`|\n```)", text, re.DOTALL)
        self.assertIsNotNone(match, relative_path)
        command = match.group(1).replace("\\\n", " ")
        actor = "reviewer-1" if verification else "builder-1"
        for placeholder in ("<id>", "<reviewer>"):
            command = command.replace(placeholder, actor)
        command = command.replace("<T-id>", "T-001").replace("<captured output>", "captured-output")
        args = shlex.split(command)[1:]
        if "--" in args:
            args = args[: args.index("--") + 1] + PASSING_TEST_COMMAND
        else:
            index = args.index("--command") + 1
            args[index] = shlex.join(PASSING_TEST_COMMAND)
            if "--output-file" in args:
                output = self.tmp / ".amps" / "documented-test-output.txt"
                output.write_text("passing test output\n", encoding="utf-8")
                args[args.index("--output-file") + 1] = str(output)
        return args

    def run_as_agent(self, actor, role, args):
        token = identity.issue_agent_token(self.rt.ws, actor, role)["token"]
        result = run_cli(
            self.tmp, "--json", *args,
            env_extra={"AMPS_IDENTITY_TOKEN": token, "AMPS_AGENT_ID": actor},
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)["data"]

    def assert_documented_test_allows_submission(self, relative_path):
        self.reach_build()
        self.rt.claim("builder-1", "T-001")
        ensure_passing_test_file(self.tmp)
        self.run_as_agent("builder-1", "builder", self.documented_command(relative_path))
        submitted = self.run_as_agent(
            "builder-1", "builder", ["submit", "T-001", "--agent", "builder-1"]
        )
        self.assertEqual(submitted["status"], "IN_REVIEW")

    def assert_documented_verification_allows_retro(self, relative_path):
        self.reach_integrate()
        self.run_as_agent(
            "reviewer-1", "reviewer", self.documented_command(relative_path, verification=True)
        )
        advanced = self.run_as_agent("reviewer-1", "reviewer", ["advance"])
        self.assertEqual(advanced["to"], "RETRO")

    def test_auto_build_command_allows_submission(self):
        self.assert_documented_test_allows_submission("skills/auto-build/SKILL.md")

    def test_autopilot_command_allows_submission(self):
        self.assert_documented_test_allows_submission("skills/autopilot/SKILL.md")

    def test_auto_review_command_allows_retro(self):
        self.assert_documented_verification_allows_retro("skills/auto-review/SKILL.md")

    def test_autopilot_verification_command_allows_retro(self):
        self.assert_documented_verification_allows_retro("skills/autopilot/SKILL.md")
