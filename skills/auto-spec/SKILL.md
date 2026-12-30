---
name: auto-spec
description: "Agent-native adapter for the SPEC phase: turn recorded decisions and code understanding into a local spec with acceptance criteria, using the upstream to-spec and codebase-design methods."
---

# Auto Spec (SPEC phase adapter)

Load and follow
`vendor/mattpocock-skills/skills/engineering/to-spec/SKILL.md` and
`vendor/mattpocock-skills/skills/engineering/codebase-design/SKILL.md`.
The adapter only redirects the output and the publication step.

## Upstream method, local output

- Upstream `to-spec` synthesises what you already know into a spec and
  publishes it to the configured issue tracker. Here, publish to
  `.amps/spec.md` instead: `amps spec --file <path>`.
- Do not create remote issues, comments or PRs from this phase. Upstream
  publication is gated by `amps gate remote_issue_create --repo <repo>`; only
  use it when the gate allows it and the human asked for it.
- Read `.amps/decisions.json`, `.amps/human-queue.json`, `.amps/state.json` and
  the codebase first. The spec must not contradict a recorded decision or an
  open human item. If it needs an unresolved human decision, escalate instead
  of guessing.

## Required contents

Write a spec a stranger could verify:

1. Problem and goal (from the run goal).
2. Scope and explicit non-goals.
3. Behaviour: user-visible flows and edge cases, stated as testable claims.
4. Acceptance criteria: concrete, observable, one per bullet.
5. Design notes: module boundaries and seams that respect the codebase-design
   vocabulary (deep modules, seams, testability). No file-by-file plan.
6. Verification plan: the exact commands that will prove the criteria, and what
   evidence will be attached to each ticket.
7. Open questions that are already in the human queue (reference their `H-nn`).

## Exit

`amps advance` from SPEC to SLICE. The runtime refuses while `.amps/spec.md` is
missing or empty.
