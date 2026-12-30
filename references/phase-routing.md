# Phase routing

Routing has two layers. The **runtime** (`runtime/router.py`, `state_machine.py`)
decides which phases a kind of work passes through and checks the entry gates.
The **agent** follows the adapter and upstream skills for the current phase.
Run `amps route` at any time to see the current plan, adapters and skills.

## Route plans

```
INIT -> CLASSIFY -> ... -> DONE

research       INIT, CLASSIFY, CLARIFY, RETRO, DONE
bug            INIT, CLASSIFY, CLARIFY, BUILD, INTEGRATE, RETRO, DONE
feature        INIT, CLASSIFY, CLARIFY, SPEC, SLICE, BUILD, INTEGRATE, RETRO, DONE
refactor       INIT, CLASSIFY, CLARIFY, SPEC, SLICE, BUILD, INTEGRATE, RETRO, DONE
large_project  INIT, CLASSIFY, CLARIFY, SPEC, SLICE, BUILD, INTEGRATE, RETRO, DONE
```

`INIT` is the phase you create with `amps init`; `amps advance` enters
`CLASSIFY`, then `amps classify --kind <kind>` fixes the plan. Phases must be
entered in plan order, one at a time. The only non-forward edge is the rework
edge `INTEGRATE -> BUILD`.

## Phase gates and outputs

| Target phase | Gate (checked by the runtime) | Producing adapter |
| --- | --- | --- |
| `CLASSIFY` | none | - |
| `CLARIFY` | work kind is classified | - |
| `SPEC` | at least one decision in the ledger; `.amps/spec.md` exists and is non-empty | auto-clarify |
| `SLICE` | `.amps/spec.md` exists and is non-empty | auto-spec |
| `BUILD` | at least one decision; at least one ticket; graph valid (no unknown dependency, no self-dependency, no cycle) | auto-slice (feature/refactor/large_project) or auto-clarify (bug) |
| `INTEGRATE` | every ticket is `DONE` or `DROPPED`, at least one `DONE`, no open human queue items | auto-build |
| `RETRO` | if the plan includes `INTEGRATE`: no unfinished tickets and the latest signed Runtime-executed verification passes for the current integrated version. Otherwise (research): at least one decision and findings in `spec.md` or `notes/`. | auto-review / auto-clarify |
| `DONE` | `finish` runs from `RETRO`, rechecks completion and final verification, and writes the digest. At L0 only the human may finish. | auto-retro |

The gate errors returned by `amps advance` list every unmet requirement; fix
them in the producing phase rather than trying another target phase.

## Upstream skills per phase

| Phase | Adapter | Upstream skills (vendor/mattpocock-skills/skills) |
| --- | --- | --- |
| CLARIFY | auto-clarify | grilling, domain-modeling, grill-with-docs, research |
| SPEC | auto-spec | to-spec, codebase-design |
| SLICE | auto-slice | to-tickets, wayfinder (large_project) |
| BUILD | auto-build | implement, tdd, diagnosing-bugs, codebase-design, prototype, implement-spec |
| INTEGRATE | auto-review | code-review, pr (only when gated) |
| RETRO | auto-retro | retro, handoff, writing-for-agents |

Upstream skills are kept verbatim under `vendor/mattpocock-skills/`. The adapter
skills under `skills/auto-*` only change how the phase starts, where artifacts
are written and how the runtime records the result. Load the upstream
`SKILL.md` before doing the phase's work.

## Rework

- Integration or verification fails: `amps advance --to BUILD`, then
  `amps ticket reopen <T-id> --reason "..." --actor <architect>` (or add a ticket
  for the gap) and rebuild through the normal loop. `amps advance` returns to
  `INTEGRATE` when the tickets are finished; verify again.
- A ticket review fails inside BUILD: the ticket goes to `NEEDS_REPAIR` and is
  claimed again (attempts counted) after any required strategy switch.
- A ticket cannot be finished: it is `PARKED` with an `H-nn` item. Do not
  integrate with parked tickets; resolve, unpark, finish, or drop the ticket.

## Classification guidance

- `research`: the deliverable is knowledge (findings, a recommendation, a spike
  report), not a merged change.
- `bug`: a reproducible defect; reproduction is a recorded fact, the fix is a
  ticket with a regression test, and no spec phase is required.
- `feature`: new behaviour; write a spec and slice it.
- `refactor`: behaviour-preserving restructure; same pipeline, prove the safety
  net with tests first and record the preserved behaviour as acceptance.
- `large_project`: use `wayfinder` to map the work and find the first tracer
  bullet; keep each run's ticket count small and use multiple runs or agents.
