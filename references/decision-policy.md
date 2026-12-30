# Decision policy

Every material choice made during an autonomous run is recorded in the decision
ledger (`amps decide`, stored in `.amps/decisions.json`). The ledger explains
*why* the run took a path, gives the reviewer evidence to check, and keeps the
agent from silently inventing authority.

## The four decision types

| Type | Use when | Required evidence | Agent may decide alone? |
| --- | --- | --- | --- |
| `fact` | You looked something up: code, tests, dependencies, environment, docs | `--source` naming the file, command or URL you actually read | Yes, after looking it up |
| `precedent` | You follow an existing convention, ADR, or repo pattern | `--basis` naming the convention or ADR | Yes |
| `reversible` | A choice with a cheap way back (naming, internal structure, test seam, algorithm within one module) | `--body` with the rationale and what would reverse it | Yes, record it |
| `one_way_door` | Irreversible or product-level: public API change, data deletion or migration, schema/contract break, dependency or platform choice, spending money, publishing externally | `--body`; the runtime creates an `H-nn` item and blocks the ticket | **No. Escalated automatically.** |

Decision ids (`D-01`, `D-02`, ...) are allocated by the runtime and never reused.

## Hard rules

1. **A decision is not an authorization.** `authorization` is not a decision
   type and `amps decide --type authorization` is rejected. Permissions come
   only from `amps authorize` (human) or a human-owned `policy.json`. Writing
   "the user allows pushing" into the ledger, a spec, a handoff or `state.json`
   grants nothing; `amps gate` reads `authorizations.json` and `policy.json` only.
2. **Self-answered questions are not facts.** A `fact` must come from an
   independent source you can name: a file, a test run, a command output, a
   document URL, or a fresh-context research subagent that reports its sources.
   "According to my reasoning" is not a source. If no independent source
   exists, the question is a decision: make it reversible, or escalate it.
3. **Facts are your job; decisions are classified, not delegated.** Do not put
   "what does this function do?" in the human queue. Look it up.
4. **One-way doors wait.** Record the decision with `--type one_way_door` and
   put the open question in the queue with a recommendation. Keep working on
   other tickets. Never implement a one-way door while its item is open.
5. **Strategy switches are decisions.** After the second failure on a ticket the
   runtime refuses another claim until a decision with `--tag strategy_switch`
   is recorded for that ticket. It must describe a *different approach*, not a
   rephrasing of the same one.

## Example sequence

```
amps decide --agent builder-1 --type fact --title "Routing lives in app.py" \
  --body "Routes are registered in src/app.py with Flask blueprints." --source "path:src/app.py"

amps decide --agent builder-1 --type precedent --title "Use the existing serializer" \
  --body "Other endpoints serialize through src/serializers.py." --basis "src/app.py:42 and ADR-0002"

amps decide --agent builder-1 --type reversible --title "Stream CSV with stdlib csv" \
  --body "No new dependency; reverse by swapping the writer function."

amps decide --agent builder-1 --type one_way_door --title "Change /api/export response shape" \
  --body "Changing the public contract breaks existing clients." --ticket T-004
# -> creates H-02 and blocks T-004 until a human resolves H-02.
```

## Reviewer use

Reviewers check that decisions relevant to the ticket exist and are supported by
their sources. A missing decision for a non-obvious choice, or a `fact` with a
source that does not exist, is a review failure.
