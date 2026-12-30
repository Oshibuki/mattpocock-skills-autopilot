import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO_ROOT


def run_cli(project, *args, env_extra=None, clear_role=False):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    for key in ("AMPS_ROLE", "AMPS_HUMAN_TOKEN", "AMPS_IDENTITY_TOKEN", "AMPS_AGENT_ID", "AMPS_INSTALL_CODE"):
        env.pop(key, None)
    env["AMPS_INSTALL_CODE"] = "amps-test-install-code"
    env["HOME"] = str(project.parent / "amps-test-home")
    if not clear_role and not (env_extra and "AMPS_IDENTITY_TOKEN" in env_extra):
        human_token = project / ".amps" / "trust" / "human.token"
        if human_token.exists():
            env["AMPS_HUMAN_TOKEN"] = human_token.read_text(encoding="utf-8").strip()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "runtime.loop", "--project", str(project), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amps-cli-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_init_advance_classify_status_with_json(self):
        result = run_cli(self.tmp, "--json", "init", "--goal", "Ship a widget", "--name", "demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["phase"], "INIT")
        self.assertEqual(payload["data"]["next_phase"], "CLASSIFY")

        result = run_cli(self.tmp, "--json", "advance")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["to"], "CLASSIFY")

        result = run_cli(self.tmp, "--json", "classify", "--kind", "feature")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["next_phase"], "CLARIFY")

        result = run_cli(self.tmp, "--json", "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)["data"]
        self.assertEqual(data["phase"], "CLASSIFY")
        self.assertEqual(data["kind"], "feature")
        self.assertEqual(data["effective_status"], "RUNNING")
        self.assertEqual(data["next_phase"], "CLARIFY")

    def test_errors_exit_non_zero_with_stable_code(self):
        result = run_cli(self.tmp, "init", "--goal", "x")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = run_cli(self.tmp, "classify", "--kind", "feature")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error [conflict]", result.stderr)
        self.assertEqual(result.stdout.strip(), "")

        result = run_cli(self.tmp, "--json", "classify", "--kind", "feature")
        self.assertEqual(result.returncode, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "conflict")

    def test_agent_role_refuses_human_only_commands(self):
        self.assertEqual(run_cli(self.tmp, "init", "--goal", "x").returncode, 0)
        issued = run_cli(
            self.tmp, "--json", "identity", "issue", "--agent", "builder-1", "--role", "builder"
        )
        self.assertEqual(issued.returncode, 0, issued.stderr)
        agent_env = {
            "AMPS_ROLE": "agent",
            "AMPS_AGENT_ID": "builder-1",
            "AMPS_IDENTITY_TOKEN": json.loads(issued.stdout)["data"]["token"],
        }
        for args in (
            ("resolve", "H-01", "--answer", "mine"),
            ("authorize", "--action", "git_push"),
            ("breaker", "reset"),
            ("autonomy", "--level", "L2"),
            ("ticket", "drop", "T-001", "--reason", "no"),
            ("harness", "apply", "--harness", "cursor"),
            ("harness", "uninstall", "--harness", "cursor"),
            ("harness", "status", "--harness", "cursor"),
            ("init", "--goal", "again"),
        ):
            result = run_cli(self.tmp, *args, env_extra=agent_env)
            self.assertEqual(result.returncode, 2, args)
            self.assertIn("permission_denied", result.stderr, args)
            self.assertIn("human-only", result.stderr, args)
        # Read commands still work for agents.
        result = run_cli(self.tmp, "--json", "status", env_extra=agent_env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_harness_command_applies_and_removes_project_config(self):
        self.assertEqual(run_cli(self.tmp, "init", "--goal", "x").returncode, 0)
        rule = self.tmp / ".cursor" / "rules" / "amps.mdc"
        dry = run_cli(self.tmp, "--json", "harness", "apply", "--harness", "cursor", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        payload = json.loads(dry.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["data"]["dry_run"])
        self.assertFalse(rule.exists())

        applied = run_cli(self.tmp, "--json", "harness", "apply", "--harness", "cursor")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(rule.exists())
        self.assertIn("AMPS rules for this workspace", rule.read_text(encoding="utf-8"))

        status = run_cli(self.tmp, "--json", "harness", "status", "--harness", "cursor")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertTrue(json.loads(status.stdout)["data"]["results"][0]["installed"])

        removed = run_cli(self.tmp, "--json", "harness", "uninstall", "--harness", "cursor")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertEqual(json.loads(removed.stdout)["data"]["results"][0]["status"], "removed")
        self.assertFalse(rule.exists())

    def test_harness_command_rejects_unknown_harness(self):
        self.assertEqual(run_cli(self.tmp, "init", "--goal", "x").returncode, 0)
        result = run_cli(self.tmp, "harness", "apply", "--harness", "bogus")
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage_error", result.stderr)

    def test_cli_ticket_and_queue_views(self):
        self.assertEqual(run_cli(self.tmp, "init", "--goal", "x").returncode, 0)
        run_cli(self.tmp, "advance")
        run_cli(self.tmp, "classify", "--kind", "feature")
        run_cli(self.tmp, "agent", "register", "--id", "builder-1", "--role", "builder")
        run_cli(self.tmp, "advance")  # CLARIFY
        result = run_cli(
            self.tmp,
            "decide",
            "--agent",
            "builder-1",
            "--type",
            "fact",
            "--title",
            "Stack",
            "--body",
            "Flask",
            "--source",
            "path:app.py",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("D-01", result.stdout)
        result = run_cli(
            self.tmp,
            "escalate",
            "--agent",
            "builder-1",
            "--title",
            "Scope",
            "--question",
            "Which rows?",
            "--recommendation",
            "Active only",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("H-01", result.stdout)
        result = run_cli(self.tmp, "queue")
        self.assertIn("H-01", result.stdout)
        self.assertIn("Active only", result.stdout)
        result = run_cli(self.tmp, "--json", "resolve", "H-01", "--answer", "active")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["status"], "RESOLVED")

    def test_version_flag(self):
        result = run_cli(self.tmp, "--version")
        self.assertEqual(result.returncode, 0)
        self.assertIn("amps 1.1.0", result.stdout)


if __name__ == "__main__":
    unittest.main()
