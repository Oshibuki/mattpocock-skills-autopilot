import json
import tempfile
import unittest
from pathlib import Path

from runtime import util
from runtime.errors import StateError
from runtime.validators import jsonschema_lite, skill_validator
from runtime.validators.state_validator import validate_workspace
from tests.helpers import REPO_ROOT, RuntimeTestCase


class JsonSchemaLiteTest(unittest.TestCase):
    def test_types_required_properties_and_additional_properties(self):
        schema = {
            "type": "object",
            "required": ["name"],
            "additionalProperties": False,
            "properties": {
                "name": {"type": "string", "minLength": 2, "pattern": "^[a-z]+$"},
                "count": {"type": "integer", "minimum": 0, "maximum": 5},
                "tags": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
                "mode": {"type": "string", "enum": ["a", "b"]},
            },
        }
        self.assertEqual(jsonschema_lite.validate({"name": "ab", "count": 2, "tags": ["x", "y"]}, schema), [])
        errors = jsonschema_lite.validate({"name": "A", "count": 9, "tags": ["x", "x"], "extra": 1}, schema)
        joined = " | ".join(errors)
        self.assertIn("pattern", joined)
        self.assertIn("above maximum", joined)
        self.assertIn("unique", joined)
        self.assertIn("unexpected property 'extra'", joined)
        self.assertIn("missing required property 'name'", " | ".join(jsonschema_lite.validate({}, schema)))

    def test_nullable_types_and_boolean_is_not_integer(self):
        schema = {"type": ["integer", "null"]}
        self.assertEqual(jsonschema_lite.validate(None, schema), [])
        self.assertEqual(jsonschema_lite.validate(3, schema), [])
        self.assertTrue(jsonschema_lite.validate(True, schema))
        self.assertTrue(jsonschema_lite.validate("3", schema))


class WorkspaceValidationTest(RuntimeTestCase):
    def test_fresh_run_validates_against_schemas(self):
        self.start_run(kind="feature")
        self.rt.advance()
        self.add_fact()
        self.rt.set_spec("# Spec\n")
        self.rt.advance()
        self.rt.advance()
        self.add_tickets([{"title": "One", "acceptance": ["a"]}])
        self.rt.advance()
        self.complete_ticket("T-001")
        self.rt.escalate(actor="builder-1", title="Q", question="Body", recommendation="A")
        self.rt.authorize("git_push", branch_pattern="feature/*", repo="app")
        report = validate_workspace(self.rt.ws)
        self.assertTrue(report["ok"], report["errors"])
        self.assertTrue(self.rt.doctor()["ok"])

    def test_injected_state_field_is_detected(self):
        self.start_run(kind="feature")
        state = self.rt.ws.state()
        state["authorizations"] = [{"action": "git_push"}]
        self.rt.ws.save_state(state)
        report = validate_workspace(self.rt.ws)
        self.assertFalse(report["ok"])
        self.assertTrue(any("unexpected property 'authorizations'" in error for error in report["errors"]))
        doctor = self.rt.doctor()
        self.assertFalse(doctor["ok"])
        self.assertFalse(doctor["schema_ok"])

    def test_invalid_authorization_record_is_detected(self):
        self.start_run(kind="feature")
        data = self.rt.ws.load("authorizations")
        data["authorizations"].append(
            {
                "id": "A-01",
                "action": "git_push",
                "granted_by": "agent",
                "source": "agent_proposal",
                "branch_pattern": None,
                "repo": None,
                "expires": "end_of_task",
                "note": None,
                "granted_at": util.to_iso(),
                "revoked": False,
                "revoked_at": None,
            }
        )
        self.rt.ws.save("authorizations", data)
        report = validate_workspace(self.rt.ws)
        self.assertFalse(report["ok"])
        self.assertTrue(any("granted_by" in error or "not one of" in error for error in report["errors"]))

    def test_corrupted_state_raises_on_load_but_validator_reports(self):
        self.start_run(kind="feature")
        (self.rt.ws.dir / "state.json").write_text("{ not json", encoding="utf-8")
        with self.assertRaises(StateError):
            self.rt.ws.state()
        report = validate_workspace(self.rt.ws)
        self.assertFalse(report["ok"])
        self.assertTrue(any("validation could not complete" in error for error in report["errors"]))

    def test_all_schema_files_are_valid_json(self):
        schema_dir = REPO_ROOT / "schemas"
        names = sorted(path.name for path in schema_dir.glob("*.schema.json"))
        self.assertGreaterEqual(len(names), 8)
        for name in names:
            data = json.loads((schema_dir / name).read_text(encoding="utf-8"))
            self.assertIn("$schema", data, name)


class SkillValidationTest(unittest.TestCase):
    def test_repository_skill_package_is_valid(self):
        report = skill_validator.validate_repo(REPO_ROOT)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["stats"]["adapters"], 7)
        self.assertGreaterEqual(report["stats"]["upstream_skills"], 28)

    def test_parse_frontmatter_reports_missing_delimiters_and_keys(self):
        mapping, errors = skill_validator.parse_frontmatter("no frontmatter")
        self.assertTrue(errors)
        mapping, errors = skill_validator.parse_frontmatter("---\nname: only-name\n---\nbody")
        self.assertIn("description", " ".join(errors))
        mapping, errors = skill_validator.parse_frontmatter(
            '---\nname: demo\ndescription: "Quoted description that is long enough"\n---\nbody'
        )
        self.assertEqual(errors, [])
        self.assertEqual(mapping["name"], "demo")
        self.assertEqual(mapping["description"], "Quoted description that is long enough")

    def test_validate_adapter_rejects_bad_name_and_missing_upstream_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "auto-demo"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\nname: wrong-name\ndescription: short\nunknownextra: 1\n---\nbody with no ref\n",
                encoding="utf-8",
            )
            errors = skill_validator.validate_adapter(skill_dir)
            joined = " ".join(errors)
            self.assertIn("does not match directory name", joined)
            self.assertIn("unexpected frontmatter key", joined)
            self.assertIn("vendor/mattpocock-skills", joined)

    def test_upstream_vendor_preserves_original_skill_body(self):
        # The adapter layer must not rewrite upstream skills: spot-check a skill name and body.
        upstream = REPO_ROOT / "vendor" / "mattpocock-skills" / "skills" / "engineering" / "tdd" / "SKILL.md"
        text = upstream.read_text(encoding="utf-8")
        self.assertIn("name: tdd", text)
        self.assertGreater(len(text), 500)
        license_file = REPO_ROOT / "vendor" / "mattpocock-skills" / "LICENSE"
        self.assertTrue(license_file.exists())
        self.assertIn("MIT", license_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
