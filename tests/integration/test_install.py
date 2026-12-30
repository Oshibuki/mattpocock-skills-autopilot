import os
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tests.helpers import REPO_ROOT

INSTALL = REPO_ROOT / "scripts" / "install.sh"


class InstallScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amps-install-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.target = self.tmp / "skills"
        self.bin_dir = self.tmp / "bin"
        isolated_env = mock.patch.dict(os.environ, {
            "HOME": str(self.tmp / "home"),
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
        })
        isolated_env.start()
        self.addCleanup(isolated_env.stop)

    def run_install(self, *args):
        return subprocess.run(
            ["bash", str(INSTALL), "--target", str(self.target), "--bin-dir", str(self.bin_dir), *args],
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_install_copies_adapters_upstream_and_wrappers(self):
        result = self.run_install("--harness", "claude-code")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in (
            "autopilot",
            "auto-clarify",
            "auto-spec",
            "auto-slice",
            "auto-build",
            "auto-review",
            "auto-retro",
        ):
            self.assertTrue((self.target / name / "SKILL.md").exists(), name)
        # Upstream skills keep their original names and bodies.
        for name in ("tdd", "grilling", "to-tickets", "code-review"):
            self.assertTrue((self.target / name / "SKILL.md").exists(), name)
        self.assertIn("name: tdd", (self.target / "tdd" / "SKILL.md").read_text())
        # Non-promoted buckets must not be installed.
        self.assertFalse((self.target / "software-factory").exists())

        amps = self.bin_dir / "amps"
        amps_agent = self.bin_dir / "amps-agent"
        self.assertTrue(os.access(amps, os.X_OK))
        self.assertTrue(os.access(amps_agent, os.X_OK))
        self.assertIn("exec python3 -m runtime.loop", amps.read_text())
        self.assertIn("AMPS_ROLE=agent", amps_agent.read_text())

        version = subprocess.run([str(amps), "--version"], capture_output=True, text=True, timeout=30)
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn("amps 1.1.0", version.stdout)

    def test_existing_upstream_skill_is_not_overwritten(self):
        self.assertEqual(self.run_install().returncode, 0)
        marker = self.target / "tdd" / "LOCAL_MARKER"
        marker.write_text("user's custom version\n")
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists(), "install.sh must not overwrite an existing upstream skill")
        self.assertIn("skip upstream tdd", result.stdout)
        # Adapters are always refreshed from this repo.
        self.assertTrue((self.target / "autopilot" / "SKILL.md").exists())

    def test_dry_run_touches_nothing(self):
        result = self.run_install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[dry-run]", result.stdout)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.bin_dir.exists())

    def test_unknown_harness_fails(self):
        result = self.run_install("--harness", "not-a-harness")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown harness", result.stderr)

    def test_all_harnesses_are_wired(self):
        result = subprocess.run(
            ["bash", str(INSTALL), "--harness", "all", "--dry-run"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("claude-code", "codex", "cursor", "gemini", "openhands", "opencode"):
            self.assertIn(f"== {name} ==", result.stdout)
        # The permission layer lives outside the skills directory, so the
        # installer must tell the user what is still required for every harness.
        for fragment in (
            "settings.amps.snippet.json",
            "config.toml.snippet",
            "amps.mdc",
            "GEMINI.fragment.md",
            "microagent.amps.md",
        ):
            self.assertIn(fragment, result.stdout)

    def test_codex_default_target_uses_agents_skills_dir(self):
        home = self.tmp / "home"
        home.mkdir()
        result = subprocess.run(
            ["bash", str(INSTALL), "--harness", "codex", "--bin-dir", str(self.bin_dir)],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "HOME": str(home)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((home / ".agents" / "skills" / "autopilot" / "SKILL.md").exists())
        self.assertTrue((home / ".agents" / "skills" / "tdd" / "SKILL.md").exists())
        self.assertFalse((home / ".codex" / "skills").exists())
        self.assertIn("config.toml.snippet", result.stdout)

    def test_codex_snippet_enables_skill_descriptions(self):
        snippet = (REPO_ROOT / "adapters" / "codex" / "config.toml.snippet").read_text()
        self.assertIn("omit_skill_descriptions = false", snippet)
        self.assertIn('AMPS_ROLE = "agent"', snippet)

    def test_opencode_default_target_respects_xdg_config_home(self):
        home = self.tmp / "home"
        config = self.tmp / "xdg"
        project = self.tmp / "project"
        project.mkdir()
        result = subprocess.run(
            ["bash", str(INSTALL), "--harness", "opencode", "--bin-dir", str(self.bin_dir),
             "--apply-config", "--project", str(project)], capture_output=True, text=True, timeout=120,
            env={**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(config)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((config / "opencode/skills/autopilot/SKILL.md").is_file())
        self.assertTrue((project / "opencode.json").is_file())
        self.assertTrue((self.bin_dir / "amps-agent").is_file())
        self.assertFalse((home / ".config/opencode").exists())

    def test_apply_config_and_uninstall_config_with_all_harnesses(self):
        home = self.tmp / "home"
        home.mkdir()
        project = self.tmp / "project"
        project.mkdir()
        env = {**os.environ, "HOME": str(home)}

        applied = subprocess.run(
            [
                "bash",
                str(INSTALL),
                "--harness",
                "all",
                "--apply-config",
                "--project",
                str(project),
                "--bin-dir",
                str(self.bin_dir),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue((project / ".claude" / "settings.json").exists())
        self.assertTrue((project / ".cursor" / "rules" / "amps.mdc").exists())
        self.assertTrue((project / "GEMINI.md").exists())
        self.assertTrue((project / ".openhands" / "microagents" / "amps.md").exists())
        self.assertTrue((project / "opencode.json").is_file())
        self.assertIn("AMPS_ROLE", (home / ".codex" / "config.toml").read_text(encoding="utf-8"))
        self.assertIn("Harness config applied for all", applied.stdout)

        again = subprocess.run(
            [
                "bash",
                str(INSTALL),
                "--harness",
                "all",
                "--apply-config",
                "--project",
                str(project),
                "--bin-dir",
                str(self.bin_dir),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        self.assertEqual(again.returncode, 0, again.stderr)

        removed = subprocess.run(
            [
                "bash",
                str(INSTALL),
                "--harness",
                "all",
                "--uninstall-config",
                "--project",
                str(project),
                "--bin-dir",
                str(self.bin_dir),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertFalse((project / ".claude" / "settings.json").exists())
        self.assertFalse((project / ".cursor" / "rules" / "amps.mdc").exists())
        self.assertFalse((project / "GEMINI.md").exists())
        self.assertFalse((project / ".openhands" / "microagents" / "amps.md").exists())
        self.assertFalse((home / ".codex" / "config.toml").exists())
        self.assertFalse((project / ".amps" / "harness-config.json").exists())
        self.assertFalse((project / ".amps").exists())
        # Uninstalling config must not remove installed skills or wrappers.
        self.assertTrue((home / ".agents" / "skills" / "autopilot" / "SKILL.md").exists())
        self.assertTrue((self.bin_dir / "amps").exists())

    def test_apply_config_dry_run_touches_nothing(self):
        project = self.tmp / "project"
        project.mkdir()
        result = self.run_install("--harness", "cursor", "--apply-config", "--project", str(project), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[dry-run]", result.stdout)
        self.assertIn("harness config apply", result.stdout)
        self.assertFalse((project / ".cursor").exists())
        self.assertFalse((project / ".amps").exists())
        self.assertFalse(self.target.exists())

    def test_apply_and_uninstall_config_flags_conflict(self):
        result = self.run_install("--apply-config", "--uninstall-config")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot be combined", result.stderr)


if __name__ == "__main__":
    unittest.main()
