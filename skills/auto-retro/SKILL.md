---
name: auto-retro
description: "Agent-native adapter for the RETRO phase: run the upstream retrospective, record lessons that change the environment, and finish the run with a digest."
---

# Auto Retro (RETRO phase adapter)

Load and follow
`vendor/mattpocock-skills/skills/engineering/retro/SKILL.md`. Use
`vendor/mattpocock-skills/skills/productivity/handoff/SKILL.md` when the run will
continue in another session, and
`vendor/mattpocock-skills/skills/productivity/writing-for-agents/SKILL.md` when
writing guidance for future agents.

## What this phase adds

- **Record lessons where they change future runs.** A lesson that only says
  "be more careful" is noise. Useful lessons are environment facts, missing
  test seams, confusing modules, flaky commands, or missing checks. Record
  them with `amps decide --type precedent` (or `fact` with the command you
  used), and write longer notes under `.amps/notes/` if needed. Upstream `retro`
  suggests changes to the agent's environment: keep them concrete.
- **Do not edit evidence or state to make the history look better.** The event
  log is the audit trail.
- **Finish the run.** `amps finish` writes `.amps/digest.md` (outcome, ticket
  table, evidence summary, decisions, human decisions, observations, follow-ups)
  and closes the run only from RETRO.
- **Report to the human.** Summarise outcome, what was verified and how, the
  decisions they should know about, unresolved human items, and follow-ups.
  Mention anything you deliberately did not do.

## Exit

`amps finish` succeeds, the state phase is DONE, and the human has the digest
and any open follow-ups.
