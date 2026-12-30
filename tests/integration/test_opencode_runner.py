"""Exercise the OpenCode harness setup without contacting a model provider."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.test_opencode import OpenCodeWorkflow


class OpenCodeRunnerTest(unittest.TestCase):
    def setUp(self):
        self.output = Path(tempfile.mkdtemp(prefix="amps-opencode-setup-"))
        self.addCleanup(shutil.rmtree, self.output, True)
        self.workflow = OpenCodeWorkflow(self.output, "opencode", 30)

    def test_prepare_uses_official_installer_with_complete_runtime(self):
        self.workflow.prepare()
        project = self.workflow.project
        manifest = json.loads((project / ".amps/harness-config.json").read_text())
        self.assertIn("opencode", [entry["harness"] for entry in manifest["entries"]])
        for skill in ("autopilot", "auto-build", "auto-review", "tdd", "code-review"):
            self.assertTrue((project / ".opencode/skills" / skill / "SKILL.md").is_file(), skill)
        self.assertTrue((project / ".amps/tools/bin/amps-agent").is_file())
        self.assertTrue((project / ".amps/tools/schemas/state.schema.json").is_file())
        bootstrap_home = self.output / "bootstrap-home"
        self.assertFalse((bootstrap_home / ".amps/install.code").exists())
        self.assertEqual(self.workflow.amps("doctor")["ok"], True)
        self.assertEqual(self.workflow.amps("status")["phase"], "INIT")

    def test_installed_launcher_preserves_signed_identity_without_human_token(self):
        self.workflow.prepare()
        launcher = self.workflow.project / ".amps/tools/bin/amps-agent"
        self.assertTrue(launcher.is_file(), "prepare must install the trusted launcher")
        result = self.workflow.command([
            str(launcher), "--project", str(self.workflow.project), "--agent", "builder-1",
            "--role", "builder", "--", "python3", "-c",
            "import json,os; from runtime.api import Runtime; "
            "print(json.dumps({'subject':Runtime('.').identity.subject, "
            "'source':Runtime('.').identity.source, "
            "'human_present':'AMPS_HUMAN_TOKEN' in os.environ}))",
        ])
        self.assertEqual(json.loads(result.stdout), {
            "subject": "builder-1", "source": "signed_token", "human_present": False,
        })

    def test_amps_checks_use_isolated_runtime_without_host_pythonpath(self):
        self.workflow.prepare()
        self.workflow.env["PYTHONPATH"] = "/does-not-exist"
        self.assertTrue(self.workflow.amps("doctor")["ok"])
        path = self.workflow.project / ".amps/tools/schemas/state.schema.json"
        path.unlink()
        self.assertFalse(self.workflow.amps("doctor")["ok"])

    def test_prepare_does_not_reuse_inherited_bootstrap_or_xdg_directory(self):
        outside = self.output / "outside-config"
        with mock.patch.dict(os.environ, {"AMPS_INSTALL_CODE": "unused-placeholder", "XDG_CONFIG_HOME": str(outside)}):
            workflow = OpenCodeWorkflow(self.output, "opencode", 30)
            workflow.prepare()
        self.assertFalse(outside.exists())
