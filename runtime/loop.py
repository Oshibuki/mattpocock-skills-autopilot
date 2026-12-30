"""`amps` command line interface.

All commands accept global `--project <path>` and `--json` flags before the
subcommand, e.g. `amps --project . --json status`.
"""

import argparse
import contextlib
import io
import json
import os
import shlex
import sys
from pathlib import Path

from . import (
    __version__,
    agents,
    budget,
    executor,
    harness_config,
    identity,
    permissions,
    router,
    state_machine,
)
from .api import AUTONOMY_LEVELS, Runtime
from .errors import AmpsError, PermissionError_
from .state_machine import KINDS, PHASES
from .task_graph import render_ticket_card


def _ticket_line(ticket):
    lease = ticket.get("lease") or {}
    extra = f" by {ticket['claimed_by']}" if ticket.get("claimed_by") else ""
    if lease.get("expires_at"):
        extra += f" (lease until {lease['expires_at']})"
    return (
        f"{ticket['id']} [{ticket['status']}] {ticket['title']} "
        f"(attempts {ticket['attempts']}, failures {ticket['failures']}){extra}"
    )


def _print_tickets(tickets):
    if not tickets:
        print("  (no tickets)")
        return
    for ticket in tickets:
        blocked = f" blocked_by={','.join(ticket['blocked_by'])}" if ticket.get("blocked_by") else ""
        lease = ticket.get("lease") or {}
        claim = f" claimed_by={ticket['claimed_by']}" if ticket.get("claimed_by") else ""
        lease_text = f" lease_until={lease['expires_at']}" if lease.get("expires_at") else ""
        print(
            f"  {ticket['id']} {ticket['status']:<14} prio={ticket['priority']:<3} "
            f"att={ticket['attempts']} fail={ticket['failures']}{blocked}{claim}{lease_text}  {ticket['title']}"
        )


# -- handlers --------------------------------------------------------------


def cmd_init(args, rt):
    result = rt.init(
        goal=args.goal,
        name=args.name,
        autonomy=args.autonomy,
        max_iterations=args.max_iterations,
        max_attempts_per_ticket=args.max_attempts_per_ticket,
        max_total_failures=args.max_total_failures,
    )
    print(f"run initialized: {result['run_id']}")
    print(f"  goal: {result['goal']}")
    print(f"  state dir: {result['path']}")
    print(f"  autonomy: {result['autonomy']} | phase: {result['phase']} -> {result['next_phase']}")
    print(f"  trust: {result['path']}/trust (human credential: run `amps identity env`)")
    print(f"  next: {router.next_action_hint('INIT')}")
    return result


def cmd_status(args, rt):
    data = rt.status()
    print(
        f"{data['run_id']} | {data['effective_status']} | kind={data['kind'] or '-'} | "
        f"phase={data['phase']} -> {data['next_phase'] or '-'} | autonomy={data['autonomy']}"
    )
    print(
        f"  goal: {data['goal']}\n"
        f"  iterations={data['counters'].get('iterations', 0)}/"
        f"{data['budget'].get('max_iterations')} "
        f"failures={data['counters'].get('total_failures', 0)}/"
        f"{data['budget'].get('max_total_failures')} "
        f"context_since_reset={data['context']['since_reset']}"
    )
    if data["circuit"]["open"]:
        print(f"  CIRCUIT OPEN: {data['circuit']['reason']} (human: `amps breaker reset`)")
    print("  tickets:")
    _print_tickets(data["tickets"])
    print(
        f"  ready={','.join(data['ready_tickets']) or 'none'} "
        f"next_ticket={data['next_ticket'] or 'none'} "
        f"open_human={','.join(data['open_human_items']) or 'none'}"
    )
    print(f"  next: {data['next_action']}")
    print(f"  context: {data['context']['recommendation']}")
    return data


def cmd_classify(args, rt):
    result = rt.classify(args.kind)
    print(f"classified as {result['kind']}: {' -> '.join(result['plan'])}")
    print(f"next phase: {result['next_phase']}")
    return result


def cmd_route(args, rt):
    route = rt.route()
    print(f"route for {route['kind']} (now {route['current_phase']} -> {route['next_phase']})")
    print(f"  plan: {' -> '.join(route['plan'])}")
    print(f"  note: {route['notes']}")
    for phase in route["plan"]:
        adapters = route["adapters"].get(phase)
        skills = route["upstream_skills"].get(phase, [])
        output = route["phase_outputs"].get(phase)
        if not adapters and not skills:
            continue
        parts = []
        if adapters:
            parts.append(f"adapter={adapters}")
        if skills:
            parts.append("upstream=" + ",".join(skills))
        if output:
            parts.append(f"output={output}")
        print(f"  {phase:<9} " + " | ".join(parts))
    return route


def cmd_advance(args, rt):
    result = rt.advance(args.to)
    print(f"phase: {result['from']} -> {result['to']}")
    print(f"next phase: {result['next_phase'] or '-'}")
    print(f"hint: {result['hint']}")
    return result


def cmd_spec(args, rt):
    if args.file:
        path = Path(args.file)
        if not path.exists():
            raise AmpsError(f"spec file not found: {args.file}")
        result = rt.set_spec(path.read_text(encoding="utf-8"))
        print(f"spec written: {result['path']} ({result['chars']} chars)")
        return result
    text = rt.spec()
    if not text:
        print("(spec.md is empty)")
    else:
        print(text)
    return {"spec": text}


def cmd_ticket(args, rt):
    action = args.ticket_action
    if action == "add":
        ticket = rt.add_ticket(
            title=args.title,
            description=args.description,
            acceptance=args.acceptance,
            blocked_by=args.blocked_by,
            priority=args.priority,
            actor=args.actor,
        )
        print(f"created {ticket['id']}: {ticket['title']}")
        print(f"  acceptance: {'; '.join(ticket['acceptance'])}")
        if ticket["blocked_by"]:
            print(f"  blocked_by: {', '.join(ticket['blocked_by'])}")
        return ticket
    if action == "list":
        tickets = rt.tickets()
        _print_tickets(tickets)
        return {"tickets": tickets}
    if action == "show":
        ticket = next((t for t in rt.tickets() if t["id"] == args.ticket_id), None)
        if ticket is None:
            raise AmpsError(f"ticket not found: {args.ticket_id}")
        print(render_ticket_card(ticket))
        return ticket
    if action == "drop":
        ticket = rt.drop(args.ticket_id, args.reason)
        print(f"{ticket['id']} dropped: {ticket['status']}")
        return ticket
    if action == "reopen":
        ticket = rt.reopen(args.ticket_id, args.reason, actor=args.actor)
        print(f"{ticket['id']} reopened: {ticket['status']}")
        return ticket
    if action == "park":
        ticket = rt.park(args.ticket_id, args.reason, actor=args.actor)
        print(f"{ticket['id']} parked")
        return ticket
    if action == "unpark":
        ticket = rt.unpark(args.ticket_id, actor=args.actor)
        print(f"{ticket['id']} unparked -> READY (attempts and failures reset)")
        return ticket
    raise AmpsError(f"unknown ticket action: {action}")


def cmd_next(args, rt):
    summary = rt.next()
    print(f"phase: {summary['phase']} -> {summary['next_phase'] or '-'} | {summary['effective_status']}")
    print(
        f"next_ticket: {summary['next_ticket'] or 'none'} | ready: "
        f"{', '.join(summary['ready_tickets']) or 'none'} | open_human: "
        f"{', '.join(summary['open_human_items']) or 'none'}"
    )
    for entry in summary["blocked"]:
        print(f"  waiting: {entry['id']} ({entry['why']})")
    print(f"next_action: {summary['next_action']}")
    return summary


def cmd_claim(args, rt):
    ticket = rt.claim(args.agent, args.ticket_id, lease_seconds=args.lease_seconds)
    print(f"claimed {ticket['id']}: {ticket['title']}")
    print(f"  status={ticket['status']} attempt={ticket['attempts']} lease_until={ticket['lease']['expires_at']}")
    print("  next: implement (TDD), record executed tests with `amps evidence run`, then submit")
    return ticket


def cmd_heartbeat(args, rt):
    ticket = rt.heartbeat(args.agent, args.ticket_id, lease_seconds=args.lease_seconds)
    print(f"heartbeat {ticket['id']}: lease until {ticket['lease']['expires_at']}")
    return ticket


def cmd_submit(args, rt):
    ticket = rt.submit(args.agent, args.ticket_id)
    print(f"submitted {ticket['id']} for independent review")
    print(f"  next: an agent with role reviewer or architect (not {args.agent}) runs `amps review`")
    return ticket


def _print_execution_output(item, project):
    print(f"  output_path={item.get('output_path') or '-'}")
    if item["status"] != "pass":
        if item.get("output_path"):
            path = Path(project) / item["output_path"]
            print("  read the raw output before changing code: `cat " + shlex.quote(str(path)) + "`")
        print(
            "  diagnose the failing command first; compare Runtime and direct-run "
            "environments before changing implementation or assertions"
        )
        print(
            "  for ModuleNotFoundError under PYTHONSAFEPATH=1, use unittest discovery "
            "with an explicit top-level directory: "
            "`python3 -m unittest discover -s tests -t . -v`"
        )


def cmd_evidence(args, rt):
    action = args.evidence_action
    output = None
    if getattr(args, "output_file", None):
        path = Path(args.output_file)
        if not path.exists():
            raise AmpsError(f"output file not found: {args.output_file}")
        output = path.read_text(encoding="utf-8", errors="replace")
    if action == "run":
        argv = list(getattr(args, "command_argv", None) or [])
        if argv and argv[0] == "--":
            argv = argv[1:]
        item = rt.evidence_run(
            args.agent,
            args.ticket,
            argv,
            cwd=args.cwd,
            timeout=args.timeout,
        )
        print(
            f"executed evidence {item['id']} [{item['kind']} {item['status']}] "
            f"ticket={item['ticket_id']} exit={item['exit_code']} "
            f"epoch={item['epoch']} git_commit={item['version']['git_commit'] or '-'} "
            f"tree={item['version']['workspace_tree'][:12]}"
        )
        _print_execution_output(item, rt.ws.project)
        return item
    if action == "verify-run":
        argv = list(getattr(args, "command_argv", None) or [])
        if argv and argv[0] == "--":
            argv = argv[1:]
        item = rt.evidence_verify_run(
            args.agent,
            argv,
            timeout=args.timeout,
            summary=args.summary,
        )
        print(
            f"verification {item['id']} [{item['status']}] exit={item['exit_code']} "
            f"git_commit={item['version']['git_commit'] or '-'} "
            f"tree={item['version']['workspace_tree'][:12]}"
        )
        _print_execution_output(item, rt.ws.project)
        return item
    if action == "add":
        item = rt.evidence_add(
            args.agent,
            args.ticket,
            command=args.command,
            exit_code=args.exit_code,
            summary=args.summary,
            output=output,
        )
        print(
            f"evidence {item['id']} [{item['kind']} {item['status']}] ticket={item['ticket_id']} "
            f"exit={item['exit_code']} cmd={item['command']}"
        )
        if item["status"] != "pass":
            print("  the test evidence failed; fix the implementation, or record `amps fail --type test_failure ...`")
        print("  note: reported evidence is diagnostic only; use `amps evidence run` to pass submit/review")
        return item
    if action == "verify":
        item = rt.evidence_verify(
            args.agent, command=args.command, exit_code=args.exit_code, summary=args.summary, output=output
        )
        print(
            f"verification {item['id']} [{item['status']}] exit={item['exit_code']} cmd={item['command']}"
        )
        return item
    if action == "list":
        data = rt.evidence_list()
        for label, items in data.items():
            print(f"{label}:")
            for item in items:
                ticket = f" ticket={item['ticket_id']}" if item.get("ticket_id") else ""
                print(
                    f"  {item['id']} [{item['status']}] actor={item['actor']}{ticket} "
                    f"cmd={item.get('command') or '-'} exit={item.get('exit_code')} {item.get('summary', '')} "
                    f"output_path={item.get('output_path') or '-'}"
                )
            if not items:
                print("  (none)")
        return data
    raise AmpsError(f"unknown evidence action: {action}")


def cmd_fail(args, rt):
    result = rt.fail(args.agent, args.ticket_id, args.type, args.reason)
    ticket = result["ticket"]
    print(f"{ticket['id']} failed ({args.type}): status={ticket['status']} failures={ticket['failures']} attempts={ticket['attempts']}")
    print(f"next_step: {result['next_step']}")
    print(f"guidance: {result['guidance']}")
    if result.get("escalation"):
        print(f"escalation: {result['escalation']} created for the human queue")
    if result.get("circuit_open"):
        print("circuit breaker is now OPEN: a human must run `amps breaker reset`")
    return result


def cmd_review(args, rt):
    result = rt.review(args.agent, args.ticket_id, args.verdict, args.notes, command=args.command)
    ticket = result["ticket"]
    print(f"review {result['evidence']['id']} [{result['evidence']['status']}] {ticket['id']} -> {ticket['status']}")
    if result["done"]:
        print("ticket is DONE: test and independent review evidence are recorded")
    else:
        failure = result["failure"]
        print(f"failures={ticket['failures']} next_step={failure['next_step']}")
        print(f"guidance: {failure['guidance']}")
        if failure.get("escalation"):
            print(f"escalation: {failure['escalation']} created for the human queue")
        if failure.get("circuit_open"):
            print("circuit breaker is now OPEN: a human must run `amps breaker reset`")
    return result


def cmd_verify(args, rt):
    report = rt.verify(args.ticket_id)
    if report["ok"]:
        print("verify: ok")
    else:
        print("verify: NOT ok")
        for problem in report["problems"]:
            print(f"  - {problem}")
    return report


def cmd_escalate(args, rt):
    item = rt.escalate(
        args.agent,
        title=args.title,
        question=args.question,
        ticket_id=args.ticket_id,
        recommendation=args.recommendation,
        options=args.option,
    )
    print(f"escalated {item['id']}: {item['title']}")
    print(f"  question: {item['question']}")
    if item.get("ticket_id"):
        print(f"  ticket {item['ticket_id']} is now BLOCKED_HUMAN; continue with other ready tickets")
    print("  the user resolves it with `amps resolve <id> --answer ...`")
    return item


def cmd_queue(args, rt):
    data = rt.queue()
    print("open:")
    for item in data["open"]:
        ticket = f" ticket={item['ticket_id']}" if item.get("ticket_id") else ""
        print(f"  {item['id']} {item['title']}{ticket}")
        print(f"     Q: {item['question']}")
        if item.get("recommendation"):
            print(f"     recommendation: {item['recommendation']}")
        if item.get("options"):
            print(f"     options: {', '.join(item['options'])}")
    if not data["open"]:
        print("  (none)")
    print("resolved:")
    for item in data["resolved"]:
        print(f"  {item['id']} {item['title']} -> {item['resolution']['answer']}")
    if not data["resolved"]:
        print("  (none)")
    return data


def cmd_resolve(args, rt):
    item = rt.resolve(args.item_id, args.answer)
    print(f"{item['id']} resolved")
    if item.get("released_ticket"):
        print(f"ticket {item['released_ticket']} returned to READY")
    return item


def cmd_decide(args, rt):
    decision = rt.decide(
        type=args.type,
        title=args.title,
        body=args.body,
        actor=args.agent,
        ticket_id=args.ticket_id,
        source=args.source,
        basis=args.basis,
        evidence=args.evidence,
        tag=args.tag,
    )
    print(f"recorded {decision['id']} [{decision['type']}]: {decision['title']}")
    if decision.get("human_item"):
        print(f"  escalated to {decision['human_item']} (one-way door decisions need a human)")
    if decision.get("tag") == "strategy_switch":
        print("  strategy switch recorded: ticket may be reclaimed with a different approach")
    return decision


def cmd_decisions(args, rt):
    decisions = rt.decisions()
    for decision in decisions:
        ticket = f" ticket={decision['ticket_id']}" if decision.get("ticket_id") else ""
        print(f"{decision['id']} [{decision['type']}]{ticket} {decision['title']} (by {decision['actor']})")
        if decision.get("human_item"):
            print(f"   human queue: {decision['human_item']}")
    if not decisions:
        print("(no decisions recorded)")
    return {"decisions": decisions}


def cmd_gate(args, rt):
    result = rt.gate(args.action, branch=args.branch, repo=args.repo, ticket_id=args.ticket)
    verdict = "ALLOWED" if result["allowed"] else "DENIED"
    print(f"{verdict}: {result['action']} ({result['reason']})")
    if result.get("authorization_id"):
        print(f"  authorization: {result['authorization_id']} source={result['source']}")
    if not result["allowed"]:
        print(f"  to request access, a human runs: amps authorize --action {args.action} [--branch-pattern ...]")
    return result


def cmd_authorize(args, rt):
    record = rt.authorize(
        args.action,
        branch_pattern=args.branch_pattern,
        repo=args.repo,
        expires=args.expires,
        note=args.note,
    )
    print(
        f"authorized {record['id']}: {record['action']} branch={record['branch_pattern'] or '*'} "
        f"repo={record['repo'] or '*'} expires={record['expires']}"
    )
    return record


def cmd_authorizations(args, rt):
    records = rt.authorizations()
    for record in records:
        state = "revoked" if record["revoked"] else "active"
        print(
            f"{record['id']} [{state}] {record['action']} branch={record['branch_pattern'] or '*'} "
            f"repo={record['repo'] or '*'} expires={record['expires']} granted_by={record['granted_by']}"
        )
    if not records:
        print("(no authorizations)")
    return {"authorizations": records}


def cmd_revoke(args, rt):
    record = rt.revoke(args.auth_id)
    print(f"revoked {record['id']} ({record['action']})")
    return record


def cmd_autonomy(args, rt):
    result = rt.set_autonomy(args.level)
    print(f"autonomy set to {result['autonomy']}")
    return result


def cmd_agent(args, rt):
    if args.agent_action == "register":
        agent = rt.register_agent(args.id, args.role)
        print(f"registered {agent['id']} as {agent['role']}")
        return agent
    agents = rt.agents()
    for agent in agents:
        print(f"{agent['id']} ({agent['role']}) since {agent['registered_at']}")
    if not agents:
        print("(no agents registered)")
    return {"agents": agents}


def cmd_identity(args, rt):
    action = args.identity_action
    if action == "status":
        data = rt.identity.to_dict()
        print(
            f"identity: {data['subject']} ({data['role']}) "
            f"kind={data['token_kind']} source={data['source']} jti={data['jti'] or '-'}"
        )
        return data
    if action == "env":
        rt._deny_agent("human credential export")
        token = identity.human_token(rt.ws)
        if not token:
            raise AmpsError("trust store is not initialized; run `amps init` first")
        print(f"export AMPS_HUMAN_TOKEN={token}")
        return {"export": "AMPS_HUMAN_TOKEN"}
    if action == "issue":
        rt._deny_agent("credential issuance")
        with rt.ws.lock():
            existing = agents.find_agent(rt.ws, args.agent)
            if existing is None:
                agents.register_agent(rt.ws, args.agent, args.role)
                rt.ws.event("agent_registered", agent=args.agent, role=args.role, registered_by="human")
            elif existing["role"] != args.role:
                raise AmpsError(
                    "agent is registered with a different role",
                    agent=args.agent,
                    existing_role=existing["role"],
                    requested_role=args.role,
                )
            issued = identity.issue_agent_token(
                rt.ws,
                args.agent,
                args.role,
                ttl_seconds=args.ttl_seconds,
                issued_by="human",
            )
        print(f"issued {issued['jti']}: {issued['subject']} ({issued['role']}) expires={issued['expires_at']}")
        print(issued["token"])
        return issued
    if action == "list":
        records = identity.list_issued(rt.ws)
        for record in records:
            state = "revoked" if record.get("revoked") else "active"
            print(
                f"{record['jti']} [{state}] {record['subject']} ({record['role']}) "
                f"expires={record['expires_at']} issued_by={record.get('issued_by')}"
            )
        if not records:
            print("(no credentials issued)")
        return {"credentials": records}
    if action == "revoke":
        rt._deny_agent("credential revocation")
        with rt.ws.lock():
            record = identity.revoke_issued(rt.ws, args.jti)
        print(f"revoked {record['jti']} ({record['subject']})")
        return record
    raise AmpsError(f"unknown identity action: {action}")


def cmd_worktree(args, rt):
    if args.worktree_action == "add":
        ticket = rt.worktree_add(args.ticket_id)
        wt = ticket["worktree"]
        print(f"worktree for {ticket['id']}: {wt['path']} on branch {wt['branch']}")
        return ticket
    ticket = rt.worktree_remove(args.ticket_id, force=args.force)
    print(f"worktree removed for {ticket['id']}")
    return ticket


def cmd_context(args, rt):
    choice = rt.context_choose(
        args.strategy, after_phase=args.after_phase, note=args.note, actor=args.actor
    )
    print(f"context strategy: {choice['strategy']} (after phase: {choice['after_phase'] or '-'})")
    return choice


def cmd_handoff(args, rt):
    result = rt.handoff(note=args.note, suggested_skills=args.skill, actor=args.actor)
    print(f"handoff written: {result['path']}")
    print(result["text"])
    return result


def cmd_resume(args, rt):
    from .context_manager import render_resume

    bundle = rt.resume()
    print(render_resume(bundle))
    return bundle


def cmd_recover(args, rt):
    report = rt.recover()
    print(f"recover: {'clean' if report['ok'] else 'needs attention'}")
    for line in report["fixed"]:
        print(f"  fixed: {line}")
    for line in report["warnings"]:
        print(f"  warning: {line}")
    if not report["fixed"] and not report["warnings"]:
        print("  nothing to repair")
    return report


def cmd_doctor(args, rt):
    report = rt.doctor()
    print(f"doctor: {'ok' if report['ok'] else 'problems found'}")
    for error in report["errors"]:
        print(f"  - {error}")
    return report


def cmd_breaker(args, rt):
    if args.breaker_action == "reset":
        result = rt.breaker_reset()
        print(f"circuit breaker reset: status={result['status']} circuit_open={result['circuit_open']}")
        return result
    raise AmpsError("unknown breaker action")


def cmd_finish(args, rt):
    result = rt.finish(actor=args.actor)
    print(f"run finished: phase={result['phase']} status={result['status']}")
    print(f"digest: {result['digest_path']}")
    print("")
    print(result["digest"])
    return result


def cmd_digest(args, rt):
    text = rt.digest()
    print(text if text else "(no digest yet: finish the run with `amps finish`)")
    return {"digest": text}


def cmd_events(args, rt):
    events = rt.events(limit=args.limit)
    for event in events:
        print(f"{event.get('at')} {event.get('type')} {json.dumps(event.get('data', {}), ensure_ascii=False)}")
    return {"events": events}


def cmd_harness(args, rt):
    if args.harness_action == "apply":
        result = rt.harness_apply(args.harness, dry_run=args.dry_run)
    elif args.harness_action == "uninstall":
        result = rt.harness_uninstall(args.harness, dry_run=args.dry_run)
    else:
        result = rt.harness_status(args.harness)
    print(harness_config.format_report(result))
    return result


# -- parser ----------------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(
        prog="amps",
        description="AMPS: autonomous engineering runtime for Matt Pocock's skills",
    )
    parser.add_argument("--project", default=".", help="project root containing .amps/ (default: cwd)")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--version", action="version", version=f"amps {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="start a new autonomous run")
    p.add_argument("--goal", required=True)
    p.add_argument("--name", default=None)
    p.add_argument("--autonomy", default="L1", choices=list(AUTONOMY_LEVELS))
    p.add_argument("--max-iterations", type=int, default=budget.DEFAULT_MAX_ITERATIONS)
    p.add_argument("--max-attempts-per-ticket", type=int, default=budget.DEFAULT_MAX_ATTEMPTS_PER_TICKET)
    p.add_argument("--max-total-failures", type=int, default=budget.DEFAULT_MAX_TOTAL_FAILURES)
    p.set_defaults(handler=cmd_init)

    p = sub.add_parser("status", help="show run, phase, budget and ticket summary")
    p.set_defaults(handler=cmd_status)

    p = sub.add_parser("classify", help="set the work kind and route plan (CLASSIFY phase)")
    p.add_argument("--kind", required=True, choices=list(KINDS))
    p.set_defaults(handler=cmd_classify)

    p = sub.add_parser("route", help="show phases, skills and outputs for the classified kind")
    p.set_defaults(handler=cmd_route)

    p = sub.add_parser("advance", help="move to the next phase (or --to) through the gates")
    p.add_argument("--to", default=None, choices=list(PHASES))
    p.set_defaults(handler=cmd_advance)

    p = sub.add_parser("spec", help="show spec.md, or write it with --file")
    p.add_argument("--file", default=None)
    p.set_defaults(handler=cmd_spec)

    p = sub.add_parser("ticket", help="manage tickets")
    tsub = p.add_subparsers(dest="ticket_action", required=True)
    t = tsub.add_parser("add")
    t.add_argument("--title", required=True)
    t.add_argument("--description", default="")
    t.add_argument("--acceptance", action="append", required=True)
    t.add_argument("--blocked-by", action="append", default=[])
    t.add_argument("--priority", type=int, default=50)
    t.add_argument("--actor", default="agent")
    t.set_defaults(handler=cmd_ticket)
    t = tsub.add_parser("list")
    t.set_defaults(handler=cmd_ticket)
    t = tsub.add_parser("show")
    t.add_argument("ticket_id")
    t.set_defaults(handler=cmd_ticket)
    t = tsub.add_parser("drop", help="human-only: mark a ticket DROPPED")
    t.add_argument("ticket_id")
    t.add_argument("--reason", required=True)
    t.set_defaults(handler=cmd_ticket)
    t = tsub.add_parser("reopen", help="reopen a DONE ticket for rework")
    t.add_argument("ticket_id")
    t.add_argument("--reason", required=True)
    t.add_argument("--actor", default="architect")
    t.set_defaults(handler=cmd_ticket)
    t = tsub.add_parser("park")
    t.add_argument("ticket_id")
    t.add_argument("--reason", required=True)
    t.add_argument("--actor", default="coordinator")
    t.set_defaults(handler=cmd_ticket)
    t = tsub.add_parser("unpark")
    t.add_argument("ticket_id")
    t.add_argument("--actor", default="coordinator")
    t.set_defaults(handler=cmd_ticket)

    p = sub.add_parser("next", help="show the next claimable ticket and waiting tickets")
    p.set_defaults(handler=cmd_next)

    p = sub.add_parser("claim", help="atomically claim a ticket with a lease")
    p.add_argument("ticket_id", nargs="?", default=None)
    p.add_argument("--agent", required=True)
    p.add_argument("--lease-seconds", type=int, default=1800)
    p.set_defaults(handler=cmd_claim)

    p = sub.add_parser("heartbeat", help="extend the lease on a claimed ticket")
    p.add_argument("ticket_id")
    p.add_argument("--agent", required=True)
    p.add_argument("--lease-seconds", type=int, default=1800)
    p.set_defaults(handler=cmd_heartbeat)

    p = sub.add_parser("submit", help="submit a claimed ticket for independent review")
    p.add_argument("ticket_id")
    p.add_argument("--agent", required=True)
    p.set_defaults(handler=cmd_submit)

    p = sub.add_parser("evidence", help="execute or record test, review and verification evidence")
    esub = p.add_subparsers(dest="evidence_action", required=True)
    e = esub.add_parser("run", help="Runtime-executed evidence with version binding and signature")
    e.add_argument("--agent", required=True)
    e.add_argument("--ticket", required=True)
    e.add_argument("--cwd", default=None, help="working directory inside the project or worktree")
    e.add_argument("--timeout", type=int, default=executor.DEFAULT_TIMEOUT_SECONDS)
    e.add_argument("command_argv", nargs=argparse.REMAINDER, help="command argv after --")
    e.set_defaults(handler=cmd_evidence)
    e = esub.add_parser("add", help="record low-assurance reported evidence (diagnostic only)")
    e.add_argument("--agent", required=True)
    e.add_argument("--ticket", required=True)
    e.add_argument("--command", required=True)
    e.add_argument("--exit-code", type=int, required=True)
    e.add_argument("--summary", default="")
    e.add_argument("--output-file", default=None)
    e.set_defaults(handler=cmd_evidence)
    e = esub.add_parser("verify-run", help="Runtime-executed run-level verification")
    e.add_argument("--agent", required=True)
    e.add_argument("--timeout", type=int, default=executor.DEFAULT_TIMEOUT_SECONDS)
    e.add_argument("--summary", default="")
    e.add_argument("command_argv", nargs=argparse.REMAINDER, help="command argv after --")
    e.set_defaults(handler=cmd_evidence)
    e = esub.add_parser("verify", help="record low-assurance reported verification (diagnostic only)")
    e.add_argument("--agent", required=True)
    e.add_argument("--command", required=True)
    e.add_argument("--exit-code", type=int, required=True)
    e.add_argument("--summary", default="")
    e.add_argument("--output-file", default=None)
    e.set_defaults(handler=cmd_evidence)
    e = esub.add_parser("list")
    e.set_defaults(handler=cmd_evidence)

    p = sub.add_parser("fail", help="record a failed ticket attempt and get recovery guidance")
    p.add_argument("ticket_id")
    p.add_argument("--agent", required=True)
    p.add_argument("--type", required=True, choices=list(budget.FAILURE_TYPES))
    p.add_argument("--reason", required=True)
    p.set_defaults(handler=cmd_fail)

    p = sub.add_parser("review", help="independent review of a submitted ticket")
    p.add_argument("ticket_id")
    p.add_argument("--agent", required=True)
    p.add_argument("--verdict", required=True, choices=["pass", "fail"])
    p.add_argument("--notes", required=True)
    p.add_argument("--command", default=None)
    p.set_defaults(handler=cmd_review)

    p = sub.add_parser("verify", help="verify evidence for one ticket or the whole run")
    p.add_argument("ticket_id", nargs="?", default=None)
    p.set_defaults(handler=cmd_verify)

    p = sub.add_parser("escalate", help="ask a human a question without stopping other work")
    p.add_argument("--agent", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--question", required=True)
    p.add_argument("--ticket", dest="ticket_id", default=None)
    p.add_argument("--recommendation", default=None)
    p.add_argument("--option", action="append", default=[])
    p.set_defaults(handler=cmd_escalate)

    p = sub.add_parser("queue", help="show the human decision queue")
    p.set_defaults(handler=cmd_queue)

    p = sub.add_parser("resolve", help="human-only: resolve a human queue item")
    p.add_argument("item_id")
    p.add_argument("--answer", required=True)
    p.set_defaults(handler=cmd_resolve)

    p = sub.add_parser("decide", help="record a decision in the ledger")
    p.add_argument("--agent", required=True)
    p.add_argument("--type", required=True, choices=["fact", "precedent", "reversible", "one_way_door"])
    p.add_argument("--title", required=True)
    p.add_argument("--body", required=True)
    p.add_argument("--ticket", dest="ticket_id", default=None)
    p.add_argument("--source", default=None)
    p.add_argument("--basis", default=None)
    p.add_argument("--evidence", action="append", default=[])
    p.add_argument("--tag", default=None, choices=["strategy_switch"])
    p.set_defaults(handler=cmd_decide)

    p = sub.add_parser("decisions", help="list the decision ledger")
    p.set_defaults(handler=cmd_decisions)

    p = sub.add_parser("gate", help="check whether an action is allowed")
    p.add_argument("action")
    p.add_argument("--branch", default=None)
    p.add_argument("--repo", default=None)
    p.add_argument("--ticket", dest="ticket_id", default=None)
    p.set_defaults(handler=cmd_gate)

    p = sub.add_parser("authorize", help="human-only: grant a scoped authorization")
    p.add_argument("--action", required=True, choices=list(permissions.GATED_ACTIONS))
    p.add_argument("--branch-pattern", default=None)
    p.add_argument("--repo", default=None)
    p.add_argument("--expires", default="end_of_task")
    p.add_argument("--note", default=None)
    p.set_defaults(handler=cmd_authorize)

    p = sub.add_parser("authorizations", help="list authorizations")
    p.set_defaults(handler=cmd_authorizations)

    p = sub.add_parser("revoke", help="human-only: revoke an authorization")
    p.add_argument("auth_id")
    p.set_defaults(handler=cmd_revoke)

    p = sub.add_parser("autonomy", help="human-only: set autonomy level L0, L1 or L2")
    p.add_argument("--level", required=True, choices=list(AUTONOMY_LEVELS))
    p.set_defaults(handler=cmd_autonomy)

    p = sub.add_parser("agent", help="register or list agents")
    asub = p.add_subparsers(dest="agent_action", required=True)
    a = asub.add_parser("register")
    a.add_argument("--id", required=True)
    a.add_argument("--role", required=True, choices=["coordinator", "builder", "architect", "reviewer", "researcher"])
    a.set_defaults(handler=cmd_agent)
    a = asub.add_parser("list")
    a.set_defaults(handler=cmd_agent)

    p = sub.add_parser("identity", help="inspect, issue and revoke trusted credentials")
    isub = p.add_subparsers(dest="identity_action", required=True)
    i = isub.add_parser("status", help="show the current caller identity")
    i.set_defaults(handler=cmd_identity)
    i = isub.add_parser("env", help="print the human session credential export")
    i.set_defaults(handler=cmd_identity)
    i = isub.add_parser("issue", help="human-only: issue a signed agent credential")
    i.add_argument("--agent", required=True)
    i.add_argument("--role", required=True, choices=list(agents.ROLES))
    i.add_argument("--ttl-seconds", type=int, default=identity.DEFAULT_TTL_SECONDS)
    i.set_defaults(handler=cmd_identity)
    i = isub.add_parser("list", help="list issued agent credentials")
    i.set_defaults(handler=cmd_identity)
    i = isub.add_parser("revoke", help="human-only: revoke an agent credential")
    i.add_argument("jti")
    i.set_defaults(handler=cmd_identity)

    p = sub.add_parser("worktree", help="create or remove a git worktree for a ticket")
    wsub = p.add_subparsers(dest="worktree_action", required=True)
    w = wsub.add_parser("add")
    w.add_argument("ticket_id")
    w.set_defaults(handler=cmd_worktree)
    w = wsub.add_parser("remove")
    w.add_argument("ticket_id")
    w.add_argument("--force", action="store_true")
    w.set_defaults(handler=cmd_worktree)

    p = sub.add_parser("context", help="choose a context strategy at a phase boundary")
    p.add_argument("strategy", choices=["continue", "fresh", "handoff", "subagent", "compact"])
    p.add_argument("--after-phase", default=None)
    p.add_argument("--note", default=None)
    p.add_argument("--actor", default="agent")
    p.set_defaults(handler=cmd_context)

    p = sub.add_parser("handoff", help="write a handoff document for a fresh context")
    p.add_argument("--note", default=None)
    p.add_argument("--skill", action="append", default=None)
    p.add_argument("--actor", default="agent")
    p.set_defaults(handler=cmd_handoff)

    p = sub.add_parser("resume", help="print the resume bundle for a new context or session")
    p.set_defaults(handler=cmd_resume)

    p = sub.add_parser("recover", help="repair state after a crash or interruption")
    p.set_defaults(handler=cmd_recover)

    p = sub.add_parser("doctor", help="validate schemas and invariants without changing state")
    p.set_defaults(handler=cmd_doctor)

    p = sub.add_parser("breaker", help="circuit breaker controls (human-only reset)")
    bsub = p.add_subparsers(dest="breaker_action", required=True)
    b = bsub.add_parser("reset")
    b.set_defaults(handler=cmd_breaker)

    p = sub.add_parser("finish", help="write the digest and close the run (RETRO phase only)")
    p.add_argument("--actor", default="coordinator")
    p.set_defaults(handler=cmd_finish)

    p = sub.add_parser("digest", help="print the run digest")
    p.set_defaults(handler=cmd_digest)

    p = sub.add_parser("events", help="show the audit log")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(handler=cmd_events)

    p = sub.add_parser("harness", help="human-only: merge or remove harness permission configs")
    hsub = p.add_subparsers(dest="harness_action", required=True)
    h = hsub.add_parser("apply", help="merge the permission snippets into harness config files")
    h.add_argument("--harness", default="all", help="harness name, comma list, or 'all' (default)")
    h.add_argument("--dry-run", action="store_true", help="print planned changes without writing")
    h.set_defaults(handler=cmd_harness)
    h = hsub.add_parser("uninstall", help="remove only the config changes recorded by apply")
    h.add_argument("--harness", default="all", help="harness name, comma list, or 'all' (default)")
    h.add_argument("--dry-run", action="store_true", help="print planned changes without writing")
    h.set_defaults(handler=cmd_harness)
    h = hsub.add_parser("status", help="show which harness configs are installed")
    h.add_argument("--harness", default="all", help="harness name, comma list, or 'all' (default)")
    h.set_defaults(handler=cmd_harness)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        project = Path(args.project).resolve()
        if args.command == "init" and not (project / ".amps" / "state.json").exists():
            # Credential bootstrap: the first `init` creates the human credential.
            # An agent process must never be able to bootstrap human authority.
            if (
                identity.ENV_AGENT_TOKEN in os.environ
                or identity.ENV_AGENT_ID in os.environ
                or os.environ.get(identity.ENV_LEGACY_ROLE, "").strip().lower() == "agent"
            ):
                raise PermissionError_("agents cannot bootstrap a human credential; run `amps init` from a human terminal")
            runtime = Runtime(project, identity=identity.Identity("human", "human", "human", "bootstrap"))
        else:
            runtime = Runtime(project)
        if args.json:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                result = args.handler(args, runtime)
            print(json.dumps({"ok": True, "data": result}, ensure_ascii=False, indent=2, default=str))
        else:
            result = args.handler(args, runtime)
        return 0
    except AmpsError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": exc.to_dict()}, ensure_ascii=False, indent=2))
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
            if exc.details:
                for key, value in exc.details.items():
                    if isinstance(value, list):
                        if value and isinstance(value[0], str):
                            print(f"  {key}:", file=sys.stderr)
                            for entry in value:
                                print(f"    - {entry}", file=sys.stderr)
                        else:
                            print(f"  {key}: {json.dumps(value, ensure_ascii=False)}", file=sys.stderr)
                    else:
                        print(f"  {key}: {value}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
