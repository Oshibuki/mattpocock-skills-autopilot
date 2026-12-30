# Human gates and the asynchronous human queue

The human owns the goal, the permissions and anything irreversible. The agent
owns investigation, execution and routine decisions. The queue exists so a
single question never freezes the whole run: a human decision becomes an `H-nn`
task, the blocked ticket waits, and other work continues.

## When to escalate

Escalate (create an `H-nn` item) when:

1. **A one-way door is reached.** Irreversible or product-level choices:
   public API/contract changes, data deletion or migration, schema changes,
   security or privacy trade-offs, adding a dependency or platform, spending
   money, publishing externally. Record it with
   `amps decide --type one_way_door` (creates the item automatically) or with
   `amps escalate`.
2. **Acceptance criteria are unclear** and the ambiguity cannot be resolved from
   the spec, the code or the decision ledger.
3. **Permission is missing.** `amps gate` denied `git_push`, `remote_issue_create`,
   `merge_to_main`, `delete_data`, `deploy` or `access_credentials`. Escalate
   with the exact action, branch and repository; do not retry the action.
4. **The same failure repeats and a strategy switch did not help** (the runtime
   parks the ticket and escalates after the attempt budget).
5. **A product trade-off belongs to the human**: user-visible behaviour where
   the spec is silent, conflicting precedents, priority changes.
6. **Data or state is inconsistent in a way recovery cannot fix.**

Do **not** escalate:

- facts you can look up (code, tests, environment, docs) — that is your job;
- routine reversible implementation choices — decide and record them;
- things the runtime already settles (attempt counts, gate checks, status).

## How to write a good queue item

```
amps escalate --agent builder-1 --ticket T-003 \
  --title "Export scope: archived rows?" \
  --question "The spec says 'all rows' but product docs mention archived rows are private. Should /export.csv include archived rows?" \
  --recommendation "Active rows only; archived rows need a separate admin permission." \
  --option "active rows only" --option "all rows"
```

- Title is a short question, not a topic.
- Question states the decision needed and the conflict or missing information.
- Recommendation is your best answer with one line of reasoning. A human should
  be able to accept it by replying "yes".
- Options are alternatives when the decision is a choice.
- With `--ticket T-00n`, that ticket becomes `BLOCKED_HUMAN`; without it the
  item is a run-level question that still blocks `INTEGRATE` until resolved.

## What happens while an item is open

- The blocked ticket is not claimable. Other ready tickets are claimable; the
  scheduler skips blocked ones (`amps next` lists them with reasons).
- If nothing is claimable and the queue has open items, the run is
  `WAITING_HUMAN`: report the open item ids and recommendations, and stop. Do
  not busy-loop, poll, or create shadow tickets to work around the block.
- A resolved item sets its ticket back to `READY` (or leaves a `PARKED` ticket
  parked until someone runs `amps unpark`). The agent re-reads `amps status` and
  continues.
- Resolutions are recorded as decisions of record in the event log and the
  digest; they are *not* authorizations. If the answer requires a gated action,
  a human must still grant it with `amps authorize`.

## Authority boundaries

| Who | May do |
| --- | --- |
| Agent | create queue items with recommendations; resolve nothing; grant nothing |
| Human | resolve items (`amps resolve`), authorize/revoke (`amps authorize` / `amps revoke`), register agents, issue/revoke credentials, change autonomy, reset the breaker, drop tickets, start runs, unpark |

An agent that needs a human decision cannot resolve its own item, cannot call
the resolve command (refused for signed agent identities), and must not edit
`human-queue.json`. If the runtime and harness are misconfigured, that is a
security bug to report, not a shortcut.

The human initializes the run, exports `AMPS_HUMAN_TOKEN` in a human terminal,
registers agents, and launches each process through `amps-agent`. The launcher
passes a signed `AMPS_IDENTITY_TOKEN` and removes the human token. Setting
`AMPS_ROLE=agent` alone grants no identity. Agent arguments must match the
signed subject. At L0, the human also runs `finish` to enter DONE.

## Digest

Open and resolved items appear in `.amps/digest.md`, so the human sees every
question the run asked and every answer it received.
