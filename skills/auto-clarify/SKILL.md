---
name: auto-clarify
description: "Agent-native adapter for the CLARIFY phase: interrogate the task, look up facts yourself, record decisions and escalate only real one-way doors."
---

# Auto Clarify (CLARIFY phase adapter)

This is a thin adapter. The methodology lives upstream: load and follow
`vendor/mattpocock-skills/skills/productivity/grilling/SKILL.md`,
`vendor/mattpocock-skills/skills/engineering/domain-modeling/SKILL.md`,
`vendor/mattpocock-skills/skills/engineering/grill-with-docs/SKILL.md` and
`vendor/mattpocock-skills/skills/engineering/research/SKILL.md` before acting.
Do not rewrite that methodology from memory; the only thing added here is how
it runs without a human in the loop.

## What changes when the user is not in the room

- **Facts are yours.** When a question needs a fact from the repository,
  history, tests, dependencies or docs, look it up with your tools. Never put a
  fact question in the human queue. If the vision needs a prototype to answer,
  use upstream `prototype` and record what you learned as a fact.
- **Decisions become ledger entries.** Apply the upstream grilling discipline
  silently, then record every settled branch with `amps decide`:
  - `--type fact --source <path|command|url>` for something you looked up;
  - `--type precedent --basis <convention or ADR>` for following existing practice;
  - `--type reversible --body <rationale>` for a choice you own;
  - `--type one_way_door` for an irreversible or product-level choice. That call
    automatically creates an `H-nn` item and blocks the ticket if `--ticket` is
    given. Do not answer it yourself.
- **Self-questioning needs independent evidence.** Asking yourself a question and
  answering from the same reasoning is a hallucination loop, not clarification.
  A fact must come from code, tests, documentation, the environment, or a
  fresh-context research subagent. If none of these can answer it, it is a
  human decision, not a fact.
- **The human queue is asynchronous.** When a branch needs the human, call
  `amps escalate --agent <id> --title "..." --question "..." --ticket <T-id>
  --recommendation "..." --option a --option b`, then keep going on the rest of
  the tree and other work. Do not wait.
- If the run is in autonomy L0, a human confirms phase exits. In L1/L2 you
  advance yourself once the exit condition holds.

## Exit

- At least one decision recorded in `.amps/decisions.json` via `amps decide`.
- Every open question is either answered by a recorded fact or parked in the
  human queue with a recommendation.
- For feature, refactor and large_project: `amps advance` enters SPEC (refused
  until the SPEC artifacts exist, so advance after auto-spec).
- For bug: add at least one fixing ticket, then `amps advance` enters BUILD.
- For research: `amps advance` enters RETRO once findings are written to
  `.amps/spec.md` or `.amps/notes/`.
