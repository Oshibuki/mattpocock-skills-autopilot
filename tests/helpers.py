"""Shared helpers for the AMPS test suite."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from runtime import version
from runtime.api import Runtime

REPO_ROOT = Path(__file__).resolve().parents[1]
PASSING_TEST_COMMAND = [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "no_such_test_*.py"]
FAILING_TEST_COMMAND = [sys.executable, "-m", "unittest", "nonexistent_red_test_module"]

# A trivial always-passing test file. Python >= 3.4 exits with code 5 ("no tests
# ran") when unittest discovers nothing, so a "passing" command must actually
# collect and run at least one test. Writing this file before execution keeps
# the passing command faithful across Python versions.
DUMMY_PASSING_TEST_NAME = "no_such_test_dummy.py"
DUMMY_PASSING_TEST_SOURCE = (
    "import unittest\n"
    "class DummyPassingTest(unittest.TestCase):\n"
    "    def test_ok(self):\n"
    "        self.assertTrue(True)\n"
)


def ensure_passing_test_file(project_root):
    """Write a guaranteed-passing test file into the project root if absent."""
    root = Path(project_root)
    if not root.is_dir():
        return
    target = root / DUMMY_PASSING_TEST_NAME
    if not target.exists():
        target.write_text(DUMMY_PASSING_TEST_SOURCE, encoding="utf-8")


def _evidence_workdir(rt, ticket_id):
    """Resolve the actual execution workdir for a ticket (worktree if registered)."""
    for ticket in rt.tickets():
        if ticket.get("id") == ticket_id:
            return version.root_for(rt.ws, ticket)
    return rt.ws.project.resolve()


def run_executed_evidence(rt, agent, ticket_id, passing=True, **kwargs):
    """Record real Runtime-executed evidence for a claimed ticket."""
    if passing:
        ensure_passing_test_file(_evidence_workdir(rt, ticket_id))
    command = PASSING_TEST_COMMAND if passing else FAILING_TEST_COMMAND
    return rt.evidence_run(agent, ticket_id, command, **kwargs)


def run_verification(rt, agent, passing=True, **kwargs):
    """Record real Runtime-executed run-level verification evidence."""
    if passing:
        ensure_passing_test_file(rt.ws.project)
    command = PASSING_TEST_COMMAND if passing else FAILING_TEST_COMMAND
    return rt.evidence_verify_run(agent, command, **kwargs)


class RuntimeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amps-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        previous_code = os.environ.get("AMPS_INSTALL_CODE")
        previous_home = os.environ.get("HOME")
        os.environ["AMPS_INSTALL_CODE"] = "amps-test-install-code"
        os.environ["HOME"] = str(self.tmp / "home")
        if previous_code is None:
            self.addCleanup(os.environ.pop, "AMPS_INSTALL_CODE", None)
        else:
            self.addCleanup(os.environ.__setitem__, "AMPS_INSTALL_CODE", previous_code)
        if previous_home is None:
            self.addCleanup(os.environ.pop, "HOME", None)
        else:
            self.addCleanup(os.environ.__setitem__, "HOME", previous_home)
        self.rt = Runtime(self.tmp, role="human")

    def register_default_agents(self, rt=None):
        rt = rt or self.rt
        rt.register_agent("coord-1", "coordinator")
        rt.register_agent("builder-1", "builder")
        rt.register_agent("builder-2", "builder")
        rt.register_agent("reviewer-1", "reviewer")
        rt.register_agent("architect-1", "architect")
        rt.register_agent("researcher-1", "researcher")

    def start_run(self, kind="feature", goal="Deliver the widget", **init_kwargs):
        rt = self.rt
        rt.init(goal=goal, name="demo", **init_kwargs)
        rt.advance()
        rt.classify(kind)
        self.register_default_agents(rt)
        return rt

    def reach_clarify(self, kind="feature", **init_kwargs):
        self.start_run(kind=kind, **init_kwargs)
        self.rt.advance()
        return self.rt

    def add_fact(self, actor="builder-1", title="Existing code", source="path:src/app.py"):
        return self.rt.decide(
            type="fact",
            title=title,
            body="The existing application lives in src/app.py and is tested with pytest.",
            actor=actor,
            source=source,
        )

    def add_tickets(self, specs):
        created = []
        for spec in specs:
            created.append(
                self.rt.add_ticket(
                    title=spec["title"],
                    description=spec.get("description", ""),
                    acceptance=spec.get("acceptance", ["works as described"]),
                    blocked_by=spec.get("blocked_by", []),
                    priority=spec.get("priority", 50),
                    actor=spec.get("actor", "builder-1"),
                )
            )
        return created

    def reach_build(self, kind="feature", tickets=None, **init_kwargs):
        rt = self.rt
        self.start_run(kind=kind, **init_kwargs)
        rt.advance()  # CLARIFY
        self.add_fact()
        default_specs = [
            {"title": "Build widget", "acceptance": ["widget renders"]},
        ]
        specs = tickets if tickets is not None else default_specs
        if kind in ("feature", "refactor", "large_project"):
            rt.set_spec("# Spec\n\nDeliver the widget with tests.\n")
            rt.advance()  # SPEC
            rt.advance()  # SLICE
            created = self.add_tickets(specs)
            rt.advance()  # BUILD
        else:  # bug (CLARIFY -> BUILD)
            created = self.add_tickets(specs) if specs else []
            rt.advance()  # BUILD
        return created

    def complete_ticket(self, ticket_id, agent="builder-1", reviewer="reviewer-1", command="pytest -q"):
        self.rt.claim(agent, ticket_id)
        run_executed_evidence(self.rt, agent, ticket_id, summary="tests pass")
        self.rt.submit(agent, ticket_id)
        return self.rt.review(reviewer, ticket_id, "pass", "matches the spec and tests pass")

    def complete_all_tickets(self, tickets, agent_for=None):
        for ticket in tickets:
            agent = (agent_for or {}).get(ticket["id"], "builder-1")
            reviewer = "architect-1" if agent == "reviewer-1" else "reviewer-1"
            self.complete_ticket(ticket["id"], agent=agent, reviewer=reviewer)

    def reach_integrate(self, kind="feature", tickets=None, **init_kwargs):
        created = self.reach_build(kind=kind, tickets=tickets, **init_kwargs)
        self.complete_all_tickets(created)
        self.rt.advance()  # INTEGRATE
        return created
