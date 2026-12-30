import subprocess
import unittest

from runtime.api import Runtime
from runtime.errors import ConflictError, StateError, UsageError
from runtime.validators.state_validator import validate_workspace
from tests.helpers import RuntimeTestCase


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd)] + list(args), capture_output=True, text=True, check=True)


class WorktreeTest(RuntimeTestCase):
    def setUp(self):
        super().setUp()
        git(self.tmp, "init", "-q")
        git(self.tmp, "config", "user.email", "test@example.com")
        git(self.tmp, "config", "user.name", "Test User")
        (self.tmp / "README.md").write_text("# Demo\n", encoding="utf-8")
        git(self.tmp, "add", "README.md")
        git(self.tmp, "commit", "-q", "-m", "initial commit")
        self.tickets = self.reach_build(
            kind="feature",
            tickets=[
                {"title": "One", "acceptance": ["a"]},
                {"title": "Two", "acceptance": ["b"]},
            ],
        )

    def test_add_worktree_creates_dir_and_branch(self):
        ticket = self.rt.worktree_add("T-001")
        worktree = ticket["worktree"]
        self.assertEqual(worktree["branch"], "amps/T-001")
        self.assertEqual(worktree["path"], ".amps/worktrees/T-001")
        worktree_dir = self.tmp / worktree["path"]
        self.assertTrue(worktree_dir.is_dir())
        self.assertTrue((worktree_dir / "README.md").exists())
        branches = git(self.tmp, "branch", "--list", "amps/T-001").stdout
        self.assertIn("amps/T-001", branches)
        # The main worktree is untouched and still on its original branch.
        self.assertEqual(git(self.tmp, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "master")

    def test_two_tickets_get_isolated_worktrees(self):
        self.rt.worktree_add("T-001")
        self.rt.worktree_add("T-002")
        first = self.tmp / ".amps" / "worktrees" / "T-001"
        second = self.tmp / ".amps" / "worktrees" / "T-002"
        (first / "only-in-one.txt").write_text("one\n", encoding="utf-8")
        self.assertFalse((second / "only-in-one.txt").exists())
        self.assertFalse((self.tmp / "only-in-one.txt").exists())

    def test_duplicate_worktree_is_rejected(self):
        self.rt.worktree_add("T-001")
        with self.assertRaises(ConflictError):
            self.rt.worktree_add("T-001")

    def test_remove_worktree_cleans_up(self):
        ticket = self.rt.worktree_add("T-001")
        path = self.tmp / ticket["worktree"]["path"]
        self.assertTrue(path.exists())
        removed = self.rt.worktree_remove("T-001")
        self.assertIsNone(removed["worktree"])
        self.assertFalse(path.exists())
        with self.assertRaises(UsageError):
            self.rt.worktree_remove("T-001")

    def test_remove_with_uncommitted_changes_requires_force(self):
        self.rt.worktree_add("T-001")
        (self.tmp / ".amps" / "worktrees" / "T-001" / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        with self.assertRaises(StateError):
            self.rt.worktree_remove("T-001")
        removed = self.rt.worktree_remove("T-001", force=True)
        self.assertIsNone(removed["worktree"])
        self.assertFalse((self.tmp / ".amps" / "worktrees" / "T-001").exists())

    def test_worktree_on_non_git_project_fails_cleanly(self):
        import tempfile
        from pathlib import Path

        plain = Path(tempfile.mkdtemp(prefix="amps-nogit-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(plain, ignore_errors=True))
        rt = Runtime(plain, role="human")
        rt.init(goal="No git", name="demo")
        rt.advance()
        rt.classify("feature")
        rt.register_agent("builder-1", "builder")
        rt.advance()
        rt.decide(type="fact", title="F", body="b", actor="builder-1", source="path:x")
        rt.set_spec("# Spec\n")
        rt.advance()
        rt.advance()
        rt.add_ticket(title="One", acceptance=["a"], actor="builder-1")
        rt.advance()
        with self.assertRaises(StateError) as ctx:
            rt.worktree_add("T-001")
        self.assertIn("not a git repository", ctx.exception.message)

    def test_worktree_state_validates(self):
        self.rt.worktree_add("T-001")
        report = validate_workspace(self.rt.ws)
        self.assertTrue(report["ok"], report["errors"])


if __name__ == "__main__":
    unittest.main()
