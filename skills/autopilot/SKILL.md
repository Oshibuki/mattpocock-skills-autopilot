---
name: autopilot
description: "Run an engineering task autonomously with the AMPS runtime and Matt Pocock's skills. Use when the user asks to run in autopilot mode, continue an autonomous run, or resumes a run from .amps state."
---

# Autopilot

You are the agent driving an autonomous engineering run. The human owns the goal,
the permissions and the final review; the deterministic runtime owns phase gates,
ticket state, budgets and the audit log. You own judgment and execution.

This skill is the orchestrator. It does not replace Matt Pocock's skills: every
phase below tells you which upstream skill under
`vendor/mattpocock-skills/skills/` (or the installed copy) to load and follow.
Their methodology is the professional layer. Read the upstream `SKILL.md` before
acting in a phase; do not paraphrase it from memory.

## Non-negotiables

1. **The runtime is the source of truth.** Persisted state lives in `.amps/`. Read
   it through the `amps` CLI. Never hand-edit `.amps/state.json`, `.amps/harness-config.json`, `tickets.json`,
   `decisions.json`, `human-queue.json`, `authorizations.json` or `policy.json`.
2. **No self-authorization.** `amps authorize`, `amps revoke`, `amps resolve`,
   `amps autonomy`, `amps breaker reset`, `amps ticket drop`, `amps harness`,
   `amps agent register`, credential issuance/revocation and `amps init` are
   human-only. Never call them, never edit `authorizations.json` or `policy.json`,
   and never record an authorization as a decision. Need permission? Escalate.
3. **Evidence, not assertion.** A ticket is done only when the runtime has a
   passing test command (with exit code and raw output), a submit, and a passing
   review by an independent agent with a review role. You cannot mark work done
   by saying it is done.
4. **One-way doors wait for a human.** Irreversible or product-level choices go
   to the human queue as `H-nn` items with your recommendation. Keep working on
   other tickets while a decision is pending.
5. **Reviews are independent.** The agent that claimed a ticket never reviews it.
   If you are the only agent, ask the human to register a separate
   reviewer agent (`amps agent register --id reviewer-1 --role reviewer`).
6. **Context hygiene.** At phase boundaries and after long ticket runs, decide
   whether to continue, start a fresh context, write a handoff or delegate. Use
   `amps context` and `amps handoff`; a fresh context starts by running
   `amps resume`.
7. **Stop when the runtime says stop.** Circuit breaker open, no claimable
   ticket with open human items, or a required human decision means stop and
   report. Do not spin.

## Boot or resume

Run `amps status` (add `--json` before the subcommand for machine output:
`amps --json status`).

- **No initialized run**: ask the human to run `amps init --goal "<goal>"`
  from a human terminal and launch the registered agents with `amps-agent`.
  Initialization consumes the installer's one-time code. Resume after the
  human has created the run and provided a signed agent session.
- **Existing run after a crash**: `amps recover`, then `amps resume`.
- **Existing active run**: `amps resume` gives phase, next phase, next ticket,
  open human items, recent decisions and the handoff, if one exists.
- **Finished run**: report `.amps/digest.md` and stop.

The human prepares identities before handing over the run. In a human terminal,
they export their credential with `eval "$(amps identity env)"`, register a
builder, a separate reviewer and a coordinator, and launch each process with
`amps-agent --agent <id> --role <role> -- <harness-command>`.
The launcher supplies `AMPS_IDENTITY_TOKEN` and removes `AMPS_HUMAN_TOKEN` from
the child environment. `AMPS_ROLE=agent` alone grants no identity.
Use `amps agent list` to confirm registration. Roles are coordinator, builder,
architect, reviewer and researcher. Reviewers and architects may review.
Builders, architects and coordinators may claim tickets.

Every `--agent` or `--actor` value must match your signed credential's subject.
Pass your id explicitly to commands whose default actor has another name,
including `amps ticket add --actor <id>`, `amps decide --agent <id>`,
`amps context continue --actor <id>`, `amps handoff --actor <id>` and
`amps finish --actor <id>`. Run each review from the reviewer's signed session.

## The loop

Always ask the runtime what is next: `amps route` shows the phase plan, the
adapter and upstream skills for each phase, and the expected output.
`amps next` shows claimable and waiting tickets.

### 1. CLASSIFY

`amps advance` enters CLASSIFY, then `amps classify --kind <kind>`. Kinds:

| Kind | When | Plan |
| --- | --- | --- |
| research | Time-boxed investigation, no code change required | CLARIFY -> RETRO |
| bug | A defect with a reproducible symptom | CLARIFY -> BUILD -> INTEGRATE -> RETRO |
| feature | New behaviour with a spec worth writing | CLARIFY -> SPEC -> SLICE -> BUILD -> INTEGRATE -> RETRO |
| refactor | Behaviour-preserving restructuring | same as feature |
| large_project | Multi-week or multi-area work | same as feature, use wayfinder |

### 2. CLARIFY (adapter: auto-clarify)

Load `skills/auto-clarify/SKILL.md` and the upstream `grilling` and
`domain-modeling` skills. Investigate the codebase yourself (facts are your
job, never the user's). Record every material decision with `amps decide`:

- `fact` needs `--source` (a path, command or URL you actually checked).
- `precedent` needs `--basis` (the convention or ADR you followed).
- `reversible` is yours to make; record it.
- `one_way_door` automatically opens a human queue item and blocks its ticket.

Questions only a human can answer go to `amps escalate --agent <id> --title ...
--question ... [--ticket T-00n] [--recommendation ...] [--option ...]`. Do not
answer your own one-way doors; do not pretend an inference is user authority.

Exit: `amps advance` (SPEC for feature/refactor/large_project; BUILD for bug;
RETRO for research). The runtime refuses to advance until at least one decision
is recorded and the phase artifacts exist.

### 3. SPEC (adapter: auto-spec)

Load `skills/auto-spec/SKILL.md`, then upstream `to-spec` and `codebase-design`.
Write the spec locally to `.amps/spec.md` with `amps spec --file <path>`.
Upstream `to-spec` publishes to an issue tracker; do NOT create remote issues or
comments unless `amps gate remote_issue_create` allows it. The spec must state
acceptance criteria, out-of-scope, and how the result will be verified. Then
`amps advance` to SLICE.

### 4. SLICE (adapter: auto-slice)

Load `skills/auto-slice/SKILL.md`, then upstream `to-tickets` (and `wayfinder`
for large projects). Turn the spec into tracer-bullet vertical slices. Each
ticket needs a title, description, at least one observable acceptance criterion,
dependencies and a priority:

```
amps ticket add --actor <id> --title "..." --description "..." \
  --acceptance "..." [--acceptance "..."] [--blocked-by T-001] [--priority 50]
```

Tickets stay local. Remote issues need `amps gate remote_issue_create` to pass.
Check the graph with `amps next`, then `amps advance` to BUILD.

### 5. BUILD (adapter: auto-build)

Load `skills/auto-build/SKILL.md`. Per ticket:

1. `amps claim --agent <id>` or `amps claim <T-id> --agent <id>` claims atomically
   with a lease. If you will work longer than the lease, `amps heartbeat`.
   Optionally isolate in a git worktree: `amps worktree add <T-id>`.
2. Follow upstream `tdd`, `implement`, `diagnosing-bugs`, `codebase-design`
   (choose per situation; `prototype` for a spike, `implement-spec` when the
   ticket is a spec).
3. Ask the Runtime to execute the real test command:
   `amps evidence run --agent <id> --ticket <T-id> -- pytest -q ...`.
   The Runtime records the result, signs the evidence and binds it to the
   ticket epoch and code version. `evidence add` is diagnostic evidence and
   cannot satisfy submission gates. A failing run is recorded too.
   Read its raw `output_path` log before changing implementation or assertions.
   Runtime preserves `PYTHONSAFEPATH=1`; Python projects can use
   `python3 -m unittest discover -s tests -t . -v` with `tests/__init__.py`.
   For `ModuleNotFoundError`, compare Runtime and direct-run import environments
   before changing code. Keep the environment guard and acceptance assertions.
4. `amps submit <T-id> --agent <id>` requires the latest test evidence for the
   ticket to pass.
5. An independent reviewer (role reviewer or architect, never the builder) loads
   the upstream `code-review` skill and reviews: `amps review <T-id> --agent
   <reviewer> --verdict pass|fail --notes "..."`. Pass marks the ticket DONE only
   if the latest test evidence passed. Fail returns it to NEEDS_REPAIR and counts
   a failure.
6. If work fails, record it honestly: `amps fail <T-id> --agent <id> --type
   <type> --reason "..."`. Read the returned guidance and follow it. Failure
   types: model, environment, external_dependency, design, permissions,
   unclear_acceptance, test_failure, review_rejection, timeout.
7. After the second failure the runtime requires a strategy switch: record a
   different approach with `amps decide --agent <id> --type reversible --ticket <T-id> --tag
   strategy_switch --title ... --body ...` before reclaiming. After the attempt
   budget the ticket is parked and escalated; continue with other tickets.

Parallel work: different agents claim different tickets. Claim prevents two
agents from holding the same ticket and leases make stalls recoverable. Use
`amps worktree add <T-id>` so concurrent edits do not collide in one working tree.

Exit: every ticket is DONE or DROPPED, no human queue item is open, then
`amps advance` enters INTEGRATE.

### 6. INTEGRATE (adapter: auto-review)

Load `skills/auto-review/SKILL.md` and upstream `code-review` (two axes:
Standards and Spec). Integrate the work, run the full suite, and record run-level
verification:

```
amps evidence verify-run --agent <reviewer> -- pytest -q
```

If integration fails: `amps advance --to BUILD` is the one rework edge. Reopen
the affected ticket (`amps ticket reopen <T-id> --reason "..." --actor
<architect>`), fix it through the normal build/review loop, then return to
INTEGRATE and verify again. Only signed Runtime-executed verification for the
current integrated version allows `amps advance` to RETRO.

Upstream `pr` and any push or remote comment are gated: check
`amps gate git_push --branch <branch> --repo <repo>` first. Denied means ask the
human to authorize; do not push anyway.

### 7. RETRO (adapter: auto-retro)

Load `skills/auto-retro/SKILL.md` and upstream `retro`. Record lessons that
change future runs (environment facts, missing tests, confusing areas) in notes
or decisions. Then `amps finish --actor <id>` writes `.amps/digest.md` and
closes the run from RETRO after checking the completion conditions again.
At L0 the human performs this final phase transition.

## Human queue protocol

- Escalate with context, a concrete question, your recommendation and options.
- A ticket-level escalation blocks only that ticket. Other ready tickets stay
  claimable; a waiting ticket can be skipped. If nothing is claimable and the
  queue has open items, the run is WAITING_HUMAN: report the open item ids and
  stop.
- Do not resolve items yourself. When the human resolves one, the ticket returns
  to READY (or stays PARKED until someone unparks it). Re-read `amps status`.
- Never bypass an open item by creating a duplicate ticket or editing files to
  work around it.

## Failure and budget protocol

- `amps fail` returns `next_step` and `guidance`. Retry means change something,
  not repeat the same attempt.
- Same error twice is a signal: switch strategy, ask a fresh diagnostic agent
  (handoff + fresh context), or escalate. Do not loop on prompt tweaks.
- Ticket attempts exhausted -> ticket PARKED + new H item. Continue elsewhere.
- Total failures or iterations exhausted -> circuit breaker OPEN, run BLOCKED.
  Only a human can run `amps breaker reset`. Stop and report the reason from
  `amps status`.

## Context protocol

At every phase boundary choose one of: continue, fresh, handoff, subagent,
compact (`amps context <strategy> --after-phase <PHASE> --note "..."`).

- `fresh` is right when starting a new ticket whose inputs are already on disk;
  a fresh context must begin with `amps resume`.
- `handoff` writes `.amps/handoff.md` (`amps handoff --note "..."`). A handoff is
  a snapshot, not state; verify with `amps status` after resuming.
- `subagent` for a self-contained investigation or review; the subagent must get
  a fresh context and report back evidence.
- `compact` when the context is long but the task is tightly coupled.

If `amps status` reports the context recommendation is `high`, prefer fresh or
handoff before claiming more work.

## Multi-agent roles

- **Coordinator** (`--role coordinator`): owns routing, escalation wording,
  integration and the digest; may claim tickets only when needed.
- **Builder** (`--role builder`): claims and implements tickets; records evidence;
  never reviews.
- **Architect** (`--role architect`): designs, may claim, may review (never their
  own work), owns rework decisions.
- **Reviewer** (`--role reviewer`): only reviews submitted tickets, in a fresh
  context, with `code-review`. Must not be the builder.
- **Researcher** (`--role researcher`): investigates; records facts and research
  notes; does not claim delivery tickets.

## Stop and report

Finish with `amps finish --actor <id>`, then report to the human: outcome, ticket table,
evidence summary (tests, reviews, verification command), decisions the human
should know, human queue items still open, follow-ups from the digest. If the
run stopped early, report the stopping reason, the open human items with your
recommendations, and the next `amps` command to run.
