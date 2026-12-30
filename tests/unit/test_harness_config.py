import json
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from runtime import harness_config
from runtime.api import Runtime
from runtime.errors import ConflictError, StateError, UsageError
from runtime.validators.state_validator import validate_workspace


class HarnessConfigTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amps-harness-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()

    def apply(self, harnesses="all", **kwargs):
        return harness_config.apply_config(self.project, harnesses, home=self.home, **kwargs)

    def uninstall(self, harnesses="all", **kwargs):
        return harness_config.uninstall_config(self.project, harnesses, home=self.home, **kwargs)

    def status(self, harnesses="all"):
        return harness_config.status_config(self.project, harnesses, home=self.home)

    def read_json(self, path):
        return json.loads(Path(path).read_text(encoding="utf-8"))


class ClaudeConfigTest(HarnessConfigTestCase):
    def test_apply_creates_settings_and_uninstall_removes_them(self):
        result = self.apply("claude-code")
        settings = self.project / ".claude" / "settings.json"
        data = self.read_json(settings)
        self.assertEqual(data["env"]["AMPS_ROLE"], "agent")
        self.assertIn("Bash(amps resolve:*)", data["permissions"]["deny"])
        self.assertIn("Bash(amps harness:*)", data["permissions"]["deny"])
        self.assertEqual(result["results"][0]["status"], "applied")
        self.assertTrue((self.project / ".amps" / "harness-config.json").exists())

        again = self.apply("claude-code")
        self.assertEqual(again["results"][0]["status"], "unchanged")
        self.assertEqual(again["changed"], [])

        removed = self.uninstall("claude-code")
        self.assertEqual(removed["results"][0]["status"], "removed")
        self.assertFalse(settings.exists())
        self.assertFalse((self.project / ".amps" / "harness-config.json").exists())
        self.assertFalse((self.project / ".amps").exists())

    def test_merge_preserves_user_settings_and_uninstall_restores_original_values(self):
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        original = {
            "env": {"AMPS_ROLE": "custom-role", "OTHER": "1"},
            "permissions": {"deny": ["Bash(rm -rf:*)", "Write(.amps/policy.json)"], "allow": ["Bash(ls:*)"]},
            "model": "sonnet",
        }
        settings.write_text(json.dumps(original, indent=4), encoding="utf-8")

        self.apply("claude-code")
        merged = self.read_json(settings)
        self.assertEqual(merged["env"]["AMPS_ROLE"], "agent")
        self.assertEqual(merged["env"]["OTHER"], "1")
        self.assertEqual(merged["permissions"]["allow"], ["Bash(ls:*)"])
        self.assertEqual(merged["model"], "sonnet")
        # Pre-existing deny entries are kept once; our entries are appended.
        deny = merged["permissions"]["deny"]
        self.assertEqual(deny[0], "Bash(rm -rf:*)")
        self.assertEqual(deny.count("Write(.amps/policy.json)"), 1)
        self.assertIn("Bash(amps harness:*)", deny)

        self.uninstall("claude-code")
        restored = self.read_json(settings)
        self.assertEqual(restored["env"]["AMPS_ROLE"], "custom-role")
        self.assertEqual(restored["env"]["OTHER"], "1")
        self.assertEqual(restored["permissions"]["deny"], ["Bash(rm -rf:*)", "Write(.amps/policy.json)"])
        self.assertEqual(restored["permissions"]["allow"], ["Bash(ls:*)"])
        self.assertEqual(restored["model"], "sonnet")

    def test_invalid_json_is_rejected_without_writing(self):
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text("{not json", encoding="utf-8")
        with self.assertRaises(StateError):
            self.apply("claude-code")
        self.assertEqual(settings.read_text(encoding="utf-8"), "{not json")

    def test_uninstall_after_manifest_loss_is_reported_as_not_installed(self):
        self.apply("claude-code")
        (self.project / ".amps" / "harness-config.json").unlink()
        result = self.uninstall("claude-code")
        self.assertEqual(result["results"][0]["status"], "not_installed")
        self.assertTrue((self.project / ".claude" / "settings.json").exists())


class OpenCodeConfigTest(HarnessConfigTestCase):
    def test_merge_is_idempotent_and_uninstall_preserves_existing_rules(self):
        path = self.project / "opencode.json"
        existing = {"action": "read", "resource": ".amps/trust/*", "effect": "deny"}
        original = {"model": "user/model", "providers": {"custom": {"name": "local"}},
                    "permissions": [existing, {"action": "shell", "resource": "*", "effect": "ask"}]}
        path.write_text(json.dumps(original))
        result = self.apply("opencode")
        merged = self.read_json(path)
        self.assertEqual(merged["model"], original["model"])
        self.assertEqual(merged["providers"], original["providers"])
        self.assertEqual(merged["permissions"].count(existing), 1)
        self.assertGreater(len(merged["permissions"]), 2)
        self.assertFalse(result["results"][0]["strong_identity"])
        self.assertEqual(self.apply("opencode")["changed"], [])
        self.uninstall("opencode")
        self.assertEqual(self.read_json(path), original)

    def test_created_config_is_removed_on_uninstall(self):
        self.apply("opencode")
        self.assertTrue((self.project / "opencode.json").is_file())
        self.uninstall("opencode")
        self.assertFalse((self.project / "opencode.json").exists())

    def test_user_edits_survive_reapply_and_uninstall_with_warning(self):
        self.apply("opencode")
        path = self.project / "opencode.json"
        data = self.read_json(path)
        changed = dict(data["permissions"][0], effect="ask")
        data["permissions"][0] = changed
        data["model"] = "user/later"
        path.write_text(json.dumps(data))
        self.assertTrue(self.apply("opencode")["results"][0]["warnings"])
        self.assertEqual(self.read_json(path), data)
        result = self.uninstall("opencode")
        self.assertTrue(result["results"][0]["warnings"])
        self.assertEqual(self.read_json(path), {"model": "user/later", "permissions": [changed]})

    def test_ambiguous_or_invalid_config_is_rejected_without_overwrite(self):
        for relative in ("opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc"):
            with self.subTest(relative=relative):
                path = self.project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("// user configuration\n{}")
                with self.assertRaises(ConflictError):
                    self.apply("opencode")
                self.assertFalse((self.project / "opencode.json").exists())
                self.assertEqual(path.read_text(), "// user configuration\n{}")
                path.unlink()
        path = self.project / "opencode.json"
        for invalid in ([], {"permissions": {}}, {"permission": {"bash": "allow"}}):
            path.write_text(json.dumps(invalid))
            with self.assertRaises(ConflictError):
                self.apply("opencode")
            self.assertEqual(self.read_json(path), invalid)


class CodexConfigTest(HarnessConfigTestCase):
    def codex_path(self):
        return self.home / ".codex" / "config.toml"

    def test_apply_fresh_writes_both_settings_and_uninstall_deletes_file(self):
        result = self.apply("codex")
        self.assertEqual(result["results"][0]["status"], "applied")
        text = self.codex_path().read_text(encoding="utf-8")
        self.assertIn("[features]\nomit_skill_descriptions = false", text)
        self.assertIn('[shell_environment_policy]\nset = { AMPS_ROLE = "agent" }', text)
        self.assertTrue((self.home / ".codex" / "config.toml").exists())

        self.assertEqual(self.apply("codex")["results"][0]["status"], "unchanged")
        result = self.uninstall("codex")
        self.assertEqual(result["results"][0]["status"], "removed")
        self.assertFalse(self.codex_path().exists())
        self.assertFalse((self.home / ".codex" / "config.toml.bak").exists())

    def test_merge_preserves_existing_toml_and_uninstall_restores_it(self):
        config = self.codex_path()
        config.parent.mkdir(parents=True)
        original = (
            '# user config\n'
            'model = "gpt-5"\n'
            '\n'
            '[features]\n'
            'omit_skill_descriptions = true\n'
            'other_flag = true\n'
            '\n'
            '[shell_environment_policy]\n'
            'set = { FOO = "bar", PATH_HINT = "baz" }\n'
            'inherit = "core"\n'
        )
        config.write_text(original, encoding="utf-8")

        result = self.apply("codex")
        self.assertEqual(result["results"][0]["status"], "applied")
        text = config.read_text(encoding="utf-8")
        self.assertIn("omit_skill_descriptions = false", text)
        self.assertIn('FOO = "bar"', text)
        self.assertIn('AMPS_ROLE = "agent"', text)
        self.assertIn('inherit = "core"', text)
        self.assertIn("other_flag = true", text)

        self.uninstall("codex")
        self.assertEqual(config.read_text(encoding="utf-8"), original)
        self.assertTrue(config.exists())

    def test_subtable_form_is_merged_and_restored(self):
        config = self.codex_path()
        config.parent.mkdir(parents=True)
        original = (
            '[shell_environment_policy.set]\n'
            'FOO = "bar"\n'
        )
        config.write_text(original, encoding="utf-8")
        self.apply("codex")
        text = config.read_text(encoding="utf-8")
        self.assertIn("AMPS_ROLE = \"agent\"", text)
        self.assertIn("FOO = \"bar\"", text)
        self.uninstall("codex")
        self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_invalid_toml_is_not_written(self):
        config = self.codex_path()
        config.parent.mkdir(parents=True)
        config.write_text("[features\nbroken", encoding="utf-8")
        with self.assertRaises(StateError):
            self.apply("codex")
        self.assertEqual(config.read_text(encoding="utf-8"), "[features\nbroken")

    def test_invalid_table_is_rejected_without_tomllib(self):
        import builtins

        original_import = builtins.__import__

        def without_tomllib(name, *args, **kwargs):
            if name == "tomllib":
                raise ImportError("Python 3.9 has no tomllib")
            return original_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=without_tomllib):
            self.test_invalid_toml_is_not_written()


class CopyAndMarkdownConfigTest(HarnessConfigTestCase):
    def test_cursor_rule_is_copied_and_original_content_restored(self):
        rule = self.project / ".cursor" / "rules" / "amps.mdc"
        rule.parent.mkdir(parents=True)
        rule.write_text("# user rules\n", encoding="utf-8")

        self.apply("cursor")
        text = rule.read_text(encoding="utf-8")
        self.assertIn("AMPS rules for this workspace", text)
        self.assertNotIn("# user rules", text)

        self.assertEqual(self.apply("cursor")["results"][0]["status"], "unchanged")
        self.uninstall("cursor")
        self.assertEqual(rule.read_text(encoding="utf-8"), "# user rules\n")

    def test_cursor_rule_fresh_is_deleted_on_uninstall(self):
        self.apply("cursor")
        rule = self.project / ".cursor" / "rules" / "amps.mdc"
        self.assertTrue(rule.exists())
        self.uninstall("cursor")
        self.assertFalse(rule.exists())
        self.assertFalse(Path(str(rule) + ".bak").exists())

    def test_modified_managed_file_is_left_in_place_on_uninstall(self):
        self.apply("cursor")
        rule = self.project / ".cursor" / "rules" / "amps.mdc"
        rule.write_text(rule.read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8")
        result = self.uninstall("cursor")
        self.assertEqual(result["results"][0]["status"], "skipped")
        self.assertTrue(rule.exists())
        self.assertIn("# local edit", rule.read_text(encoding="utf-8"))
        # Still tracked, so a later uninstall after reverting can remove it.
        status = self.status("cursor")
        self.assertTrue(status["results"][0]["tracked"])

    def test_openhands_microagent_is_copied_and_removed(self):
        self.apply("openhands")
        microagent = self.project / ".openhands" / "microagents" / "amps.md"
        self.assertIn("AMPS autonomous engineering runtime", microagent.read_text(encoding="utf-8"))
        self.uninstall("openhands")
        self.assertFalse(microagent.exists())

    def test_gemini_block_is_appended_idempotently_and_removed_cleanly(self):
        gemini = self.project / "GEMINI.md"
        original = "# Project memory\n\nUse pytest.\n"
        gemini.write_text(original, encoding="utf-8")

        self.apply("gemini")
        applied = gemini.read_text(encoding="utf-8")
        self.assertTrue(applied.startswith(original.rstrip("\n")))
        self.assertIn(harness_config.BEGIN_MARKER, applied)
        self.assertIn(harness_config.END_MARKER, applied)
        self.assertIn("AMPS runtime (autonomous engineering)", applied)

        again = self.apply("gemini")
        self.assertEqual(again["results"][0]["status"], "unchanged")
        self.assertEqual(gemini.read_text(encoding="utf-8"), applied)

        self.uninstall("gemini")
        self.assertEqual(gemini.read_text(encoding="utf-8"), original)

    def test_gemini_fresh_file_is_deleted_when_only_managed_block(self):
        self.apply("gemini")
        gemini = self.project / "GEMINI.md"
        self.assertTrue(gemini.exists())
        self.uninstall("gemini")
        self.assertFalse(gemini.exists())

    def test_gemini_keeps_user_content_added_after_install(self):
        gemini = self.project / "GEMINI.md"
        gemini.write_text("# Memory\n", encoding="utf-8")
        self.apply("gemini")
        gemini.write_text(gemini.read_text(encoding="utf-8") + "\n## Later notes\nkeep me\n", encoding="utf-8")
        self.uninstall("gemini")
        text = gemini.read_text(encoding="utf-8")
        self.assertNotIn(harness_config.BEGIN_MARKER, text)
        self.assertIn("# Memory", text)
        self.assertIn("keep me", text)


class ConfigContractTest(HarnessConfigTestCase):
    def test_dry_run_touches_nothing(self):
        result = self.apply("all", dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertTrue(all(item["status"] == "applied" for item in result["results"]))
        self.assertFalse((self.project / ".claude").exists())
        self.assertFalse((self.project / "GEMINI.md").exists())
        self.assertFalse((self.project / "opencode.json").exists())
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.project / ".amps").exists())

    def test_all_applies_all_six_harnesses_and_status_reports_them(self):
        result = self.apply("all")
        self.assertEqual(
            [item["harness"] for item in result["results"]],
            ["claude-code", "codex", "cursor", "gemini", "openhands", "opencode"],
        )
        status = self.status("all")
        self.assertEqual(len(status["results"]), 6)
        self.assertTrue(all(item["installed"] for item in status["results"]))
        self.uninstall("all")
        self.assertFalse((self.project / ".amps" / "harness-config.json").exists())

    def test_unknown_harness_is_rejected(self):
        with self.assertRaises(UsageError):
            self.apply("bogus")
        with self.assertRaises(UsageError):
            self.apply("claude-code,bogus")

    def test_config_apply_does_not_break_amps_init(self):
        self.apply("claude-code")
        rt = Runtime(self.project, role="human")
        with mock.patch.dict(
            os.environ, {"AMPS_INSTALL_CODE": "amps-test-install-code", "HOME": str(self.home)}
        ):
            rt.init(goal="Ship a widget", name="demo")
        rt.advance()  # INIT -> CLASSIFY
        report = validate_workspace(rt.ws)
        self.assertTrue(report["ok"], report)
        # The harness manifest is still there after init; uninstall still works.
        self.uninstall("claude-code")
        self.assertTrue((self.project / ".amps" / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
