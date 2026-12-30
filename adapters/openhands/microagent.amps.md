---
name: amps
description: AMPS autonomous engineering runtime rules for this repository
triggers:
  - amps
  - autopilot
  - autonomous run
---

This repository runs agent work through the AMPS runtime in `.amps/`.

When asked to work autonomously or to continue a run:

1. Check the run first: `amps --json status` and `amps resume`. No run yet means
   you must ask the human to start it; `amps init` is human-only.
2. Load the `autopilot` skill and the adapter for the current phase reported by
   `amps route`. Follow the upstream Matt Pocock skill named there.
3. Human-only commands (never call them): `amps init`, `amps resolve`,
   `amps authorize`, `amps revoke`, `amps autonomy`, `amps breaker reset`,
   `amps ticket drop`, `amps harness`. Never edit `.amps/authorizations.json`,
   `.amps/policy.json`, `.amps/human-queue.json`, `.amps/events.jsonl`,
   `.amps/state.json`, `.amps/harness-config.json` directly.
4. Work tickets through the runtime: `amps claim --agent <id>` -> implement ->
   `amps evidence add --command ... --exit-code ...` -> `amps submit` ->
   independent `amps review`. Never review your own ticket.
5. Record honest failures with `amps fail --type ... --reason ...` and follow
   the returned guidance. After the second failure record a real strategy
   switch before reclaiming.
6. Escalate one-way doors and unclear acceptance with `amps escalate` and a
   recommendation; keep working on other ready tickets.
7. If `amps` is not on PATH, use `amps-agent` (sets `AMPS_ROLE=agent`).
