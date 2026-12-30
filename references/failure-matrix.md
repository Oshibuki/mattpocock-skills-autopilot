# Failure matrix

Use `amps fail <T-id> --agent <id> --type <type> --reason "..."` to record a
failed attempt. The runtime updates counters, enforces the strategy switch and
attempt budget, may park the ticket and escalate, and returns guidance for the
next step. This matrix explains what each type means and how to respond.

| Type | Typical cause | First response | If it repeats |
| --- | --- | --- | --- |
| `model` | Reasoning or implementation error; wrong assumption; sloppy edit | Re-read the exact failing output, narrow the change, rerun the failing check | Second failure triggers the strategy-switch requirement: record a different approach before reclaiming |
| `environment` | Missing tool, wrong version, permissions on the machine, broken fixture runner | Fix or isolate the environment; record the environment fact with `amps decide --type fact` | Do not keep editing product code for an environment problem; escalate the environment gap |
| `external_dependency` | Registry/network/third-party API unavailable or flaky | Put the dependency behind a seam or test double, or skip with an explicit decision; escalate if it blocks acceptance | Do not blind-retry; escalate with what is unavailable |
| `design` | The chosen approach does not fit the architecture or acceptance | Stop; write a different approach and record it with `--tag strategy_switch` | Second design failure parks the ticket and escalates |
| `permissions` | Gate denied push, remote issue, merge, delete, deploy, credentials | Stop and escalate with the exact action, branch and repo; never retry or bypass | Still waiting on human: continue other tickets |
| `unclear_acceptance` | Spec/ticket is ambiguous or contradictory | Escalate to the human queue with your recommendation | Keep working on other tickets while the item is open |
| `test_failure` | A test command failed | Read the raw `output_path` log first; distinguish import/environment errors from assertion failures, then fix the identified cause without weakening assertions | Second failure requires a strategy switch |
| `review_rejection` | Independent review rejected the ticket | Address every review note; if you disagree, record a precedent decision and escalate | Second rejection requires a strategy switch; third parks the ticket |
| `timeout` | Task exceeded the time or lease budget | Shrink the claim scope or split the ticket; heartbeat longer work; check the external service | Escalate if the scope keeps timing out |

## Rules that apply to every failure

For Runtime execution failures, read the raw log at `output_path` before editing
code. Runtime preserves `PYTHONSAFEPATH=1`. For `ModuleNotFoundError`, compare the
Runtime and direct-run import environments. In standard-library Python projects,
use `python3 -m unittest discover -s tests -t . -v` with `tests/__init__.py` present.
Keep the environment guard and the acceptance assertions unchanged.

1. **Change something before retrying.** Retrying the same command after the
   same error is not a new attempt, it is a wasted iteration. The runtime counts
   attempts and refuses a third attempt without a strategy-switch decision.
2. **Do not weaken evidence.** Editing tests to pass without a recorded
   precedent, or editing files under `.amps/evidence/`, invalidates the run.
   A review failure is information, not an obstacle.
3. **Failure types drive recovery, not blame.** Pick the type that determines
   the next strategy. If two seem to fit, choose the one that would change what
   you do next.
4. **One ticket does not stop the run.** A parked or blocked ticket is left
   behind; the scheduler continues with other ready tickets. Only an open
   circuit or an empty queue with open human items stops the run.
5. **The circuit breaker is a human gate.** When total failures or iterations
   exhaust the budget the run becomes `BLOCKED`. Stop, report the reason and the
   last few failures, and wait for a human to run `amps breaker reset`.
