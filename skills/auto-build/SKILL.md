---
name: auto-build
description: "Agent-native adapter for the BUILD phase: claim tickets, implement with TDD and the upstream skills, record command evidence, submit for independent review, and handle failures with strategy switches."
---

# Auto Build (BUILD phase adapter)

The engineering methods are upstream. Load the one that fits the ticket before
editing: `vendor/mattpocock-skills/skills/engineering/tdd/SKILL.md`,
`implement/SKILL.md`, `diagnosing-bugs/SKILL.md`, `codebase-design/SKILL.md`,
`implement-spec/SKILL.md`, `prototype/SKILL.md`. This adapter defines the
runtime contract around them.

## Builder loop (one ticket at a time)

1. **Claim.** `amps claim --agent <id>` (or `amps claim T-00n --agent <id>`).
   Claim is atomic with a lease; a second agent cannot hold the same ticket.
   Long work: `amps heartbeat <T-id> --agent <id>` before the lease expires.
   Parallel agents: `amps worktree add <T-id>` creates `.amps/worktrees/<T-id>`
   on branch `amps/<T-id>`; do the work there so agents do not overwrite each
   other in one working tree.

2. **Implement with the upstream method.** Use `tdd` for behaviour changes:
   write the failing test first, watch it fail, make it pass, refactor. Use
   `diagnosing-bugs` for defects (reproduce first). Use upstream
   `codebase-design` ideas for placement, not new layers of abstraction.
   Keep changes inside the ticket's slice; anything else becomes a new ticket or
   a recorded decision.
   In a Git project, commit the ticket's implementation and tests before
   recording its final passing evidence. Keep the submitted version unchanged
   until the independent review completes.

3. **Record evidence.** Let the Runtime execute the real test command:
   `amps evidence run --agent <id> --ticket <T-id> -- pytest -q ...`.
   The Runtime captures the output, signs the evidence and binds it to the
   current ticket epoch and code version under `.amps/evidence/`.
   `evidence add` records diagnostics and cannot satisfy submission gates.
   Do not edit or delete evidence files. If the test fails, read the raw log at
   `output_path` before changing code. Diagnose the command and environment first,
   then fix the identified cause or record a failure (step 6).
   Runtime preserves `PYTHONSAFEPATH=1`. For a standard-library Python project use
   `python3 -m unittest discover -s tests -t . -v` with `tests/__init__.py` present.
   For `ModuleNotFoundError`, compare Runtime and direct-run import environments.
   Do not change business behavior or weaken assertions to fix an import failure.

4. **Submit.** `amps submit <T-id> --agent <id>` requires the latest test
   evidence for the ticket to pass.

5. **Independent review.** A different agent with role `reviewer` or
   `architect` loads upstream `code-review` (both axes: Standards and Spec) and
   runs `amps review <T-id> --agent <reviewer> --verdict pass|fail --notes
   "..."`. Never review your own ticket, and never ask the builder to review.
   Pass requires passing test evidence and marks the ticket DONE. The reviewer
   must have a fresh context: give them the ticket id, the spec path and the
   diff range, not your conclusions.

6. **Fail honestly.** When an attempt fails, record why:
   `amps fail <T-id> --agent <id> --type <type> --reason "..."` (types: model,
   environment, external_dependency, design, permissions, unclear_acceptance,
   test_failure, review_rejection, timeout). Follow the returned `guidance`.
   - After the second failure the runtime requires a strategy switch: record a
     genuinely different approach with
     `amps decide --agent <id> --type reversible --ticket <T-id> --tag strategy_switch
     --title "..." --body "..."` before reclaiming.
   - When attempts are exhausted the ticket is PARKED and escalated; leave it
     and continue with another ready ticket.
   - Never "fix" a failing test by weakening the assertion without a precedent
     decision that justifies it.

7. **Escalate, do not guess.** Unclear acceptance or a one-way door:
   `amps escalate --agent <id> --ticket <T-id> --title "..." --question "..."
   --recommendation "..." --option a --option b`, then move to another ticket.

## Exit

All tickets DONE (or DROPPED by the human), no open human queue items.
`amps advance` enters INTEGRATE. If nothing is claimable and the queue has open
items, report the open ids and stop.
