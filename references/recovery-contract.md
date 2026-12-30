# Recovery contract

Autonomous runs are interrupted: contexts end, processes are killed, laptops
sleep, leases expire. This contract says what the runtime guarantees, what the
agent must do after an interruption, and what is never silently repaired.

## Guarantees

1. **Atomic state files.** Every JSON and text file under `.amps/` is written to
   a temporary file in the same directory, fsynced, then renamed over the target.
   A crash leaves either the old complete file or the new complete file, never a
   half-written one. The previous valid JSON content is kept as `<file>.bak`
   (only parseable JSON is promoted to `.bak`, so external corruption cannot
   poison the backup).
2. **One writer at a time.** Mutating commands take an exclusive advisory lock
   on `.amps/run.lock`. Concurrent agents serialize; two agents cannot both
   claim the same ticket or overwrite each other's state updates.
3. **Append-only audit log.** Every command appends a JSON line to
   `.amps/events.jsonl` (fsynced). Human resolutions, grants, gate checks,
   claims, failures, phase changes and recoveries are all visible there.
4. **Leases on claimed work.** A claim records an expiry. If the holder dies, the
   ticket can be reclaimed after expiry (a new attempt is counted) or released by
   `amps recover`.
5. **Ticket claim is atomic.** Exactly one agent wins a contested claim.

## What to do after an interruption

1. Run `amps recover`. It is idempotent and safe to run at any time.
2. Run `amps resume` (or `amps status`) and continue from the reported
   `next_action`. Do not trust a handoff document over the live state.
3. If the run is `BLOCKED` with the circuit open, a human must run
   `amps breaker reset`; report why it opened (shown by `amps status`).

`amps recover` repairs only deterministic, safe-to-repair problems:

| Situation | Repair |
| --- | --- |
| Leftover `*.tmp` files from a killed write | deleted |
| Corrupted or missing JSON state file with a valid `.bak` | restored from backup, with a warning that it may be stale |
| Missing optional state file with no backup | recreated empty with a warning |
| `IN_PROGRESS` ticket whose lease expired or is missing | returned to `READY` (attempts kept) |
| `IN_REVIEW` ticket whose lease expired | returned to `NEEDS_REPAIR` (review abandoned) |
| `BLOCKED_HUMAN` ticket with no open queue item | returned to `READY` |
| Ticket with an open queue item but not blocked | marked `BLOCKED_HUMAN` |
| Derived `task-graph.json` / ticket cards out of date | regenerated |

`amps recover` never edits evidence, never changes `DONE` tickets, never resets
attempts or failures, never closes the circuit breaker and never resolves a
human queue item. Those need a human or a new agent decision. It reports:

- `DONE` tickets with an incomplete evidence chain (warning, not modified);
- recorded worktrees whose directory no longer exists (warning; clean up with
  `amps worktree remove --force` and `git worktree prune`);
- schema violations in persisted files;
- graph problems (cycles, unknown dependencies, duplicate ids);
- run status `BLOCKED` without an open circuit.

## Handoff is not state

`.amps/handoff.md` is a snapshot written at a moment in time. Every handoff
starts with a warning that claims may have moved on. After a fresh context or a
new session, always confirm with `amps status` / `amps resume` before acting.

## Do not

- Do not hand-edit files under `.amps/` to "fix" a problem; use the commands so
  the event log and invariants stay intact.
- Do not delete `.amps/state.json` to restart. A new run is a human decision
  (`amps init` refuses while `.amps/state.json` exists).
- Do not re-run a command that failed with a lock timeout without checking
  `amps status`; the earlier command may have committed.
