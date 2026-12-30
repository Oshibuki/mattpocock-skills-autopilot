import unittest

from runtime import router
from runtime.errors import UsageError
from runtime.validators.skill_validator import _upstream_index
from tests.helpers import REPO_ROOT, RuntimeTestCase


class RouterTest(RuntimeTestCase):
    def test_every_kind_has_a_description(self):
        for kind in router.ROUTE_SKILLS:
            route = router.describe_route(kind)
            self.assertEqual(route["kind"], kind)
            self.assertGreaterEqual(len(route["plan"]), 4)
            self.assertTrue(route["notes"])
            for phase in route["plan"]:
                self.assertIn(phase, router.PHASE_HINTS)
                self.assertTrue(router.PHASE_HINTS[phase])
            for phase in route["adapters"]:
                self.assertIn(phase, route["plan"])
                self.assertTrue(route["adapters"][phase].startswith("auto-"))

    def test_all_route_skills_exist_in_the_vendored_upstream(self):
        upstream = _upstream_index(REPO_ROOT / "vendor" / "mattpocock-skills")
        self.assertGreaterEqual(len(upstream), 28)
        for kind, phases in router.ROUTE_SKILLS.items():
            for phase, names in phases.items():
                for name in names:
                    self.assertIn(name, upstream, f"{kind}/{phase} references missing skill {name}")

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(UsageError):
            router.describe_route("epic")
        with self.assertRaises(UsageError):
            router.skills_for("epic", "BUILD")

    def test_runtime_route_requires_classification_first(self):
        self.rt.init(goal="Test", name="demo")
        self.rt.advance()
        with self.assertRaises(UsageError):
            self.rt.route()
        self.rt.classify("feature")
        route = self.rt.route()
        self.assertEqual(route["kind"], "feature")
        self.assertEqual(route["current_phase"], "CLASSIFY")
        self.assertEqual(route["next_phase"], "CLARIFY")
        self.assertEqual(route["adapters"]["CLARIFY"], "auto-clarify")

    def test_bug_route_has_no_spec_or_slice(self):
        route = router.describe_route("bug")
        self.assertNotIn("SPEC", route["plan"])
        self.assertNotIn("SLICE", route["plan"])
        self.assertIn("BUILD", route["plan"])
        self.assertEqual(route["upstream_skills"]["CLARIFY"][0], "diagnosing-bugs")

    def test_all_adapters_are_declared_in_the_registry(self):
        for phase, adapter in router.PHASE_ADAPTERS.items():
            self.assertTrue(adapter.startswith("auto-"))
            self.assertIn(phase, router.PHASE_HINTS)


if __name__ == "__main__":
    unittest.main()
