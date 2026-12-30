---
name: auto-review
description: "Agent-native adapter for the INTEGRATE phase: independent full review against the spec and standards, full-suite verification evidence, and controlled rework."
---

# Auto Review (INTEGRATE phase adapter)

Load and follow
`vendor/mattpocock-skills/skills/engineering/code-review/SKILL.md` (two axes:
Standards, Spec; parallel sub-agents with fresh contexts).
`vendor/mattpocock-skills/skills/engineering/pr/SKILL.md` is relevant only if a
pull request is explicitly requested and allowed by the gate.

## What this phase adds

- **Review the integrated whole**, not only single tickets: run upstream
  `code-review` from the base commit or merge-base the human supplied (or the
  run's start commit) to the current state. Check spec conformance,
  cross-ticket interactions, missing tests, and regression risk. Reviewers are
  agents with role `reviewer` or `architect`, in a fresh context, never the
  author of the reviewed tickets.
- **Prove the integrated result.** Run the full verification command (tests,
  typecheck, lint as relevant) and record it:
  `amps evidence verify-run --agent <reviewer> -- pytest -q`.
  The Runtime executes the command and records signed, version-bound
  verification. Passing evidence for the current integrated version allows
  `amps advance` to RETRO. `evidence verify` only records diagnostics.
- **Rework is explicit.** If integration or verification fails:
  1. `amps advance --to BUILD` (the one allowed rework edge).
  2. Reopen affected tickets: `amps ticket reopen <T-id> --reason "..." --actor
     <architect>`, or add a new ticket for the gap with `amps ticket add`.
  3. Fix through the normal build loop: claim, tests, evidence, submit,
     independent review.
  4. `amps advance` back to INTEGRATE and verify again.
- **Do not self-declare success.** Passing verification is an evidence record
  with a real command and exit code, not a sentence in a report.
- **Remote actions are gated.** Before any push, remote comment, PR or issue
  creation, run `amps gate git_push --branch <branch> --repo <repo>` (or
  `remote_issue_create`). If denied, escalate to the human with the exact
  command you want to run. Never bypass the gate.

## Exit

Passing verification evidence is recorded and no open human items remain;
`amps advance` enters RETRO.
