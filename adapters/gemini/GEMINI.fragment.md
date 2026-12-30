## AMPS runtime (autonomous engineering)

This project uses `.amps/` as the source of truth for autonomous runs. The
`autopilot` skill and the phase adapters (`auto-clarify`, `auto-spec`,
`auto-slice`, `auto-build`, `auto-review`, `auto-retro`) define how to run.

- Begin with `amps --json status` and `amps resume`. If no run exists, ask the
  user to start one (`amps init` is human-only).
- Human-only commands must never be run by the agent: `amps init`,
  `amps resolve`, `amps authorize`, `amps revoke`, `amps autonomy`,
  `amps breaker reset`, `amps ticket drop`, `amps harness`.
- Never edit `.amps/authorizations.json`, `.amps/policy.json`,
  `.amps/human-queue.json`, `.amps/events.jsonl`, `.amps/state.json`, `.amps/harness-config.json` directly.
- Record test commands and exit codes via `amps evidence add`; a ticket is DONE
  only through an independent `amps review` pass.
- Put one-way doors and unclear acceptance in the human queue via
  `amps escalate`, with a recommendation, then continue other tickets.
- If `amps` is unavailable, use `amps-agent` (wrapper that sets
  `AMPS_ROLE=agent`).
