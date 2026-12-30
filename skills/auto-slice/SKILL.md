---
name: auto-slice
description: "Agent-native adapter for the SLICE phase: break a local spec into tracer-bullet vertical ticket slices with explicit blocking edges, using the upstream to-tickets and wayfinder methods."
---

# Auto Slice (SLICE phase adapter)

Load and follow
`vendor/mattpocock-skills/skills/engineering/to-tickets/SKILL.md`. For a
`large_project` run, also load
`vendor/mattpocock-skills/skills/engineering/wayfinder/SKILL.md`.

## Upstream method, local task graph

- Upstream `to-tickets` writes tickets with blocking edges to an issue tracker
  or local files. Here the task graph is `.amps/tickets.json`, managed through
  the runtime. Do not post to a remote tracker; `amps gate remote_issue_create`
  governs that and is denied by default.
- Each ticket is a **tracer-bullet vertical slice**: it reaches every layer
  needed to demonstrate the behaviour, and it declares the tickets that block
  it. Use the upstream vocabulary and slicing rules; do not invent tickets that
  are horizontal layers ("update models", "write CSS") with no observable
  acceptance.
- Every ticket needs at least one acceptance criterion copied from the spec.
  Put the dependency direction in `--blocked-by` (the ticket that must finish
  first). The runtime validates unknown references and rejects cycles.

```
amps ticket add --title "Export active rows as CSV" \
  --description "Why this slice exists and where it stops" \
  --acceptance "GET /export.csv returns 200 with text/csv" \
  --acceptance "archived rows are excluded" \
  --priority 60
amps ticket add --title "Add export button" --acceptance "button visible on dashboard" \
  --blocked-by T-001 --priority 40
```

- Prefer a small number of meaningful slices (GLM's guidance: 1-20 for a normal
  task). If the spec is too large for that, the run should have been classified
  `large_project`; use wayfinder to split the map before adding tickets.
- Run `amps next` to confirm the first claimable ticket and the dependency
  order the scheduler will use (priority desc, then id asc).
- `amps advance` enters BUILD. The runtime refuses while the task graph is empty
  or invalid.
