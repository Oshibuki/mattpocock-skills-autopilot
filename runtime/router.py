"""Task router: maps a work kind to a phase plan, upstream skills and adapter skills."""

from .errors import UsageError
from .state_machine import KINDS, plan_for

# Adapter layer skills (thin, agent-native wrappers defined under skills/auto-*).
PHASE_ADAPTERS = {
    "CLARIFY": "auto-clarify",
    "SPEC": "auto-spec",
    "SLICE": "auto-slice",
    "BUILD": "auto-build",
    "INTEGRATE": "auto-review",
    "RETRO": "auto-retro",
}

# Upstream Matt Pocock skills recommended per phase. Names must exist under
# vendor/mattpocock-skills/skills (validated by scripts/validate_skills.py).
ROUTE_SKILLS = {
    "research": {
        "CLASSIFY": ["ask-matt"],
        "CLARIFY": ["grilling", "research", "prototype"],
        "RETRO": ["retro", "writing-for-agents"],
    },
    "bug": {
        "CLASSIFY": ["ask-matt", "diagnosing-bugs"],
        "CLARIFY": ["diagnosing-bugs", "grilling", "research"],
        "BUILD": ["diagnosing-bugs", "tdd", "implement"],
        "INTEGRATE": ["code-review"],
        "RETRO": ["retro", "handoff"],
    },
    "feature": {
        "CLASSIFY": ["ask-matt"],
        "CLARIFY": ["grilling", "domain-modeling", "grill-with-docs", "research"],
        "SPEC": ["to-spec", "codebase-design"],
        "SLICE": ["to-tickets"],
        "BUILD": ["implement", "tdd", "diagnosing-bugs", "codebase-design", "prototype"],
        "INTEGRATE": ["code-review", "pr"],
        "RETRO": ["retro", "handoff"],
    },
    "refactor": {
        "CLASSIFY": ["ask-matt"],
        "CLARIFY": ["grilling", "codebase-design", "domain-modeling"],
        "SPEC": ["to-spec", "codebase-design", "improve-codebase-architecture"],
        "SLICE": ["to-tickets"],
        "BUILD": ["implement", "tdd", "codebase-design", "code-review"],
        "INTEGRATE": ["code-review"],
        "RETRO": ["retro", "handoff"],
    },
    "large_project": {
        "CLASSIFY": ["ask-matt", "wayfinder"],
        "CLARIFY": ["wayfinder", "grilling", "domain-modeling"],
        "SPEC": ["to-spec", "wayfinder", "codebase-design"],
        "SLICE": ["to-tickets", "wayfinder"],
        "BUILD": ["implement", "tdd", "diagnosing-bugs", "codebase-design", "prototype"],
        "INTEGRATE": ["code-review", "pr"],
        "RETRO": ["retro", "handoff"],
    },
}

ROUTE_NOTES = {
    "research": "Time-boxed investigation. Produce decisions and notes; no mandatory implementation tickets.",
    "bug": "Reproduce first: record the failing observation as a fact, then fix with a regression test.",
    "feature": "Full pipeline: clarify, spec, vertical-slice tickets, TDD build, independent review, digest.",
    "refactor": "Behaviour-preserving change: prove the safety net with tests before restructuring.",
    "large_project": "Use wayfinder to map the project and slice the first tracer bullet before building.",
}

# Phase -> phase whose entry requires the artifacts produced in this phase.
PHASE_OUTPUTS = {
    "CLARIFY": "decision ledger entries and open human-queue items",
    "SPEC": "spec.md",
    "SLICE": "tickets in task-graph.json",
    "BUILD": "passing tests, review evidence, DONE tickets",
    "INTEGRATE": "verification evidence",
    "RETRO": "digest.md",
}


def describe_route(kind):
    if kind not in KINDS:
        raise UsageError("unknown work kind", kind=kind, allowed=list(KINDS))
    plan = plan_for(kind)
    skills = ROUTE_SKILLS[kind]
    adapters = {phase: name for phase, name in PHASE_ADAPTERS.items() if phase in plan}
    return {
        "kind": kind,
        "plan": plan,
        "notes": ROUTE_NOTES[kind],
        "adapters": adapters,
        "upstream_skills": {phase: list(skills.get(phase, [])) for phase in plan if phase in skills},
        "phase_outputs": {phase: PHASE_OUTPUTS[phase] for phase in plan if phase in PHASE_OUTPUTS},
    }


PHASE_HINTS = {
    "INIT": "advance to CLASSIFY: run `amps advance`, then `amps classify --kind <research|bug|feature|refactor|large_project>`",
    "CLASSIFY": "classify the work with `amps classify --kind ...`, then inspect `amps route`",
    "CLARIFY": (
        "run auto-clarify: invoke the routed upstream skills, record facts and decisions "
        "(`amps decide`), escalate one-way doors to the human queue, then advance"
    ),
    "SPEC": "run auto-spec: import the spec to .amps/spec.md (`amps spec --file <path>`)",
    "SLICE": "run auto-slice: add vertical-slice tickets with `amps ticket add`",
    "BUILD": (
        "run auto-build: `amps claim` a ticket, TDD, record passing test evidence, "
        "`amps submit`, then get an independent `amps review`"
    ),
    "INTEGRATE": (
        "run auto-review and full verification: `amps evidence verify-run --agent <id> -- <command>`, "
        "then `amps advance`"
    ),
    "RETRO": "run auto-retro: record lessons and finish with `amps finish`",
    "DONE": "run is finished: read .amps/digest.md",
}


def next_action_hint(phase):
    return PHASE_HINTS.get(phase, "")


def skills_for(kind, phase):
    if kind not in ROUTE_SKILLS:
        raise UsageError("unknown work kind", kind=kind, allowed=list(KINDS))
    return list(ROUTE_SKILLS[kind].get(phase, []))
