# Autonomy levels

Autonomy is set by the human at `amps init --autonomy <level>` or later with
`amps autonomy --level <level>`. The level changes **who starts and advances
phases and how much the human is interrupted**, not whether safety gates apply.

| Level | Name | Behaviour |
| --- | --- | --- |
| `L0` | Interactive | The human advances every phase (`amps advance` is human-only for the agent). The agent still plans, records decisions, implements, records evidence and escalates; it just cannot move the run to the next phase on its own. Good for exploratory design, teaching, or a first run in an unfamiliar repo. |
| `L1` | Default autonomous | The agent investigates, plans, implements, tests and repairs on its own. Phase gates are enforced by the runtime. Human decisions go to the asynchronous queue (only ticket-level blocking); other work continues. |
| `L2` | Authorized autonomy | Same as L1, plus the agent may perform gated actions **that the human explicitly authorized** (for example `git push` on a named branch pattern, or creating remote issues) while the grant is valid. Grants are scoped, sourced and expiring. |

There is deliberately **no level that bypasses permission gates**. Even at the
highest level an agent cannot:
- push, merge to main, deploy, delete data, access credentials or write to a
  remote tracker without a matching authorization or repository policy;
- resolve a human queue item;
- grant or revoke an authorization;
- change the autonomy level or reset the circuit breaker;
- drop a ticket, unpark a parked ticket when a queue item is still open, or
  start a new run.

## What the agent may do at each level

| Action | L0 | L1 | L2 |
| --- | --- | --- | --- |
| Read state, run tools, edit files locally | yes | yes | yes |
| Record decisions, evidence, failures | yes | yes | yes |
| Claim / submit tickets | yes | yes | yes |
| `amps advance` / `amps finish` | **human only** | yes | yes |
| `amps escalate` (adds to human queue) | yes | yes | yes |
| Actions allowed by safe-action list (`amps gate`) | yes | yes | yes |
| Gated actions without authorization | no | no | no |
| Gated actions with valid human authorization | no | no | yes |
| Human-only commands (`resolve`, `authorize`, `revoke`, `autonomy`, `breaker reset`, `ticket drop`, `harness`, `init`, agent registration, credential issuance/revocation) | no | no | no |

At L1/L2 a valid authorization can be used; L0 pauses at phase boundaries so it
is not meant for unattended runs even if grants exist.

## Enforcement

- **Runtime**: a signed agent credential makes human-only commands fail with
  `permission_denied`. `AMPS_ROLE=agent` alone grants no identity. The human
  registers agents and launches their processes with `amps-agent`, which passes
  `AMPS_IDENTITY_TOKEN` and removes `AMPS_HUMAN_TOKEN` from the child environment.
  Every `--agent` or `--actor` must match the signed subject.
  `L0` blocks agent-initiated `advance`, `finish` and `unpark`.
  `amps gate` denies every gated action unless an authorization or policy rule
  matches action, branch pattern, repository and expiry. Unknown actions fail
  closed. `state.json` is never consulted for permissions.
- **Harness boundary**: protect `.amps/trust/`, `authorizations.json` and
  `policy.json` from agent access. All adapters declare restricted protection
  and `strong_identity=false`. Same-UID file access remains outside the
  Runtime's isolation guarantees. Strong isolation requires OS-level controls.

## Guidance for choosing a level

- Start at `L0` in a repo or domain where mistakes are expensive or the agent is
  new. Move to `L1` once the test suite and review loop are trustworthy.
- Use `L2` only with narrow grants, for example
  `amps authorize --action git_push --branch-pattern "feature/amps-*" --repo my-app --expires end_of_task`.
- A human can drop back to `L0` at any time; the change is recorded in the
  event log.
