"""Runtime facade: locked, role-aware operations used by the CLI and by tests."""

import secrets

from . import (
    agents,
    budget,
    context_manager,
    decision_engine,
    digest,
    evidence,
    executor,
    harness_config,
    human_queue,
    identity as identity_mod,
    permissions,
    recovery,
    router,
    scheduler,
    state_machine,
    task_graph,
    util,
    worktree,
)
from .errors import (
    AmpsError,
    ConflictError,
    GateError,
    NotFoundError,
    PermissionError_,
    StateError,
    UsageError,
)
from .state_machine import KINDS
from .store import Workspace
from .validators.state_validator import validate_workspace

AUTONOMY_LEVELS = ("L0", "L1", "L2")


class Runtime:
    """High level controller for one workspace.

    Identity comes from a trusted credential (AMPS_HUMAN_TOKEN or the signed
    AMPS_IDENTITY_TOKEN issued by `amps-agent`). With no identity source the CLI
    fails closed; AMPS_ROLE alone grants no authority. Explicit `role=` or
    `identity=` is reserved for trusted in-process API callers and tests.
    """

    def __init__(self, project_root, role=None, identity=None):
        self.ws = Workspace(project_root)
        if identity is not None:
            self.identity = identity
        elif role is not None:
            if role not in ("human", "agent"):
                raise UsageError("role must be 'human' or 'agent'", role=role)
            kind = "human" if role == "human" else "agent"
            self.identity = identity_mod.Identity(
                subject="human" if role == "human" else "api-agent",
                role=role,
                token_kind=kind,
                source="explicit_api",
            )
        else:
            self.identity = identity_mod.resolve_identity(self.ws)
        self.role = "human" if self.identity.is_human else "agent"

    # -- internal helpers -------------------------------------------------
    def _deny_agent(self, action):
        if self.role == "agent":
            raise PermissionError_(
                f"'{action}' is a human-only command; agents cannot run it",
                action=action,
                role=self.role,
            )

    def _verify_actor(self, actor):
        """Bind caller-supplied actor names to the signed agent identity."""
        if self.identity.source == "signed_token" and actor != self.identity.subject:
            raise PermissionError_(
                "agent identity mismatch: actor must match the signed credential subject",
                actor=actor,
                credential_subject=self.identity.subject,
            )

    def _active_state(self, ws):
        state = ws.state()
        if state.get("status") == "DONE":
            raise ConflictError("run is already DONE", status="DONE")
        if state.get("status") == "ABORTED":
            raise ConflictError("run was aborted", status="ABORTED")
        return state

    # -- lifecycle --------------------------------------------------------
    def init(
        self,
        goal,
        name=None,
        autonomy="L1",
        max_iterations=budget.DEFAULT_MAX_ITERATIONS,
        max_attempts_per_ticket=budget.DEFAULT_MAX_ATTEMPTS_PER_TICKET,
        max_total_failures=budget.DEFAULT_MAX_TOTAL_FAILURES,
    ):
        self._deny_agent("init")
        goal = (goal or "").strip()
        if not goal:
            raise UsageError("init needs a non-empty --goal")
        if autonomy not in AUTONOMY_LEVELS:
            raise UsageError("unknown autonomy level", autonomy=autonomy, allowed=list(AUTONOMY_LEVELS))
        for label, value in (
            ("max_iterations", max_iterations),
            ("max_attempts_per_ticket", max_attempts_per_ticket),
            ("max_total_failures", max_total_failures),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise UsageError(f"--{label.replace('_', '-')} must be a positive integer", value=value)

        with self.ws.lock():
            if self.ws.is_initialized():
                raise ConflictError(
                    "run already initialized in this workspace",
                    path=str(self.ws.dir),
                    hint="use `amps recover`/`amps status`, or remove .amps/ to start over",
                )
            self.ws.create_layout()
            identity_mod.ensure_trust(self.ws)
            util.atomic_write_text(self.ws.dir / ".gitignore", "*\n")
            stamp = util.to_iso()
            project_name = (name or self.ws.project.name or "project").strip()
            state = {
                "schema_version": "1.0",
                "run_id": f"run-{util.now_utc().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}",
                "project": {"name": project_name, "root": str(self.ws.project)},
                "goal": goal,
                "kind": None,
                "phase": "INIT",
                "autonomy": autonomy,
                "status": "ACTIVE",
                "plan": ["INIT", "CLASSIFY"],
                "next_action": router.next_action_hint("INIT"),
                "phase_history": [{"phase": "INIT", "entered_at": stamp, "exited_at": None}],
                "created_at": stamp,
                "updated_at": stamp,
                "counters": {"iterations": 0, "total_failures": 0},
                "budget": {
                    "max_iterations": max_iterations,
                    "max_attempts_per_ticket": max_attempts_per_ticket,
                    "max_total_failures": max_total_failures,
                    "circuit_open": False,
                    "opened_reason": None,
                    "opened_at": None,
                },
                "context": {"strategy": "continue", "since_reset": 0, "choices": []},
            }
            self.ws.save_state(state)
            self.ws.event("run_initialized", run_id=state["run_id"], goal=goal, autonomy=autonomy)
            return self._state_summary(state)

    def status(self):
        with self.ws.lock():
            state = self.ws.state()
            tickets_data = self.ws.load("tickets")
            queue = self.ws.load("queue")
            summary = scheduler.summarize(state, tickets_data, queue)
            summary["next_phase"] = state_machine.next_phase(state)
            return {
                "run_id": state["run_id"],
                "goal": state["goal"],
                "kind": state.get("kind"),
                "phase": state["phase"],
                "next_phase": summary["next_phase"],
                "status": state["status"],
                "effective_status": summary["effective_status"],
                "autonomy": state["autonomy"],
                "circuit": {
                    "open": state["budget"].get("circuit_open", False),
                    "reason": state["budget"].get("opened_reason"),
                },
                "counters": state.get("counters", {}),
                "budget": state.get("budget", {}),
                "context": context_manager.context_advice(state),
                "tickets": [
                    {
                        "id": ticket["id"],
                        "title": ticket["title"],
                        "status": ticket["status"],
                        "priority": ticket["priority"],
                        "blocked_by": ticket["blocked_by"],
                        "attempts": ticket["attempts"],
                        "failures": ticket["failures"],
                        "claimed_by": ticket["claimed_by"],
                        "lease_expires_at": (ticket.get("lease") or {}).get("expires_at"),
                        "strategy_switch_required": ticket.get("strategy_switch_required", False),
                    }
                    for ticket in tickets_data.get("tickets", [])
                ],
                "ready_tickets": summary["ready_tickets"],
                "next_ticket": summary["next_ticket"],
                "open_human_items": summary["open_human_items"],
                "blocked": summary["blocked"],
                "next_action": state.get("next_action") or router.next_action_hint(state["phase"]),
            }

    def _state_summary(self, state):
        return {
            "run_id": state["run_id"],
            "goal": state["goal"],
            "phase": state["phase"],
            "next_phase": state_machine.next_phase(state),
            "autonomy": state["autonomy"],
            "status": state["status"],
            "path": str(self.ws.dir),
        }

    # -- routing and phases ----------------------------------------------
    def classify(self, kind):
        with self.ws.lock():
            state = self._active_state(self.ws)
            if state["phase"] != "CLASSIFY":
                raise ConflictError(
                    "classify is only allowed in the CLASSIFY phase; run `amps advance` first",
                    phase=state["phase"],
                )
            if kind not in KINDS:
                raise UsageError("unknown work kind", kind=kind, allowed=list(KINDS))
            if state.get("kind") and state["kind"] != kind:
                raise ConflictError(
                    "work kind already classified", kind=state["kind"], requested=kind
                )
            state["kind"] = kind
            state["plan"] = state_machine.plan_for(kind)
            state["next_action"] = router.next_action_hint("CLARIFY")
            self.ws.save_state(state)
            self.ws.event("classified", kind=kind)
            return {
                "kind": kind,
                "plan": state["plan"],
                "next_phase": state_machine.next_phase(state),
            }

    def route(self):
        with self.ws.lock():
            state = self.ws.state()
            if not state.get("kind"):
                raise UsageError("work kind is not classified yet: run `amps classify --kind ...`")
            route = router.describe_route(state["kind"])
            route["current_phase"] = state["phase"]
            route["next_phase"] = state_machine.next_phase(state)
            return route

    def advance(self, target=None):
        with self.ws.lock():
            state = self._active_state(self.ws)
            if self.role == "agent" and state["autonomy"] == "L0":
                raise PermissionError_(
                    "autonomy L0 requires a human to advance phases",
                    autonomy=state["autonomy"],
                )
            budget.ensure_not_blocked(state)
            target_phase = target or state_machine.next_phase(state)
            if target_phase == "INTEGRATE":
                consistency = evidence.verify_final_version(self.ws)
                if not consistency["ok"]:
                    raise GateError(
                        "final integrated version does not match reviewed commits",
                        problems=consistency["problems"],
                    )
            previous, new = state_machine.advance_state(self.ws, state, target)
            state["next_action"] = router.next_action_hint(new)
            self.ws.save_state(state)
            self.ws.event("phase_advanced", previous=previous, phase=new)
            return {
                "from": previous,
                "to": new,
                "next_phase": state_machine.next_phase(state),
                "hint": router.next_action_hint(new),
            }

    def set_spec(self, content):
        if not (content or "").strip():
            raise UsageError("spec content is empty")
        with self.ws.lock():
            state = self._active_state(self.ws)
            if state["phase"] == "INIT":
                raise ConflictError("write the spec after the run is classified", phase=state["phase"])
            text = content if content.endswith("\n") else content + "\n"
            self.ws.save_text("spec", text)
            self.ws.event("spec_written", chars=len(text))
            return {"path": ".amps/spec.md", "chars": len(text), "lines": text.count("\n")}

    def spec(self):
        with self.ws.lock():
            return self.ws.load_text("spec")

    # -- tickets ----------------------------------------------------------
    def add_ticket(self, title, acceptance, description="", blocked_by=None, priority=50, actor="agent"):
        with self.ws.lock():
            self._verify_actor(actor)
            state = self._active_state(self.ws)
            if state["phase"] not in ("CLARIFY", "SLICE", "BUILD"):
                raise ConflictError(
                    "tickets are created in CLARIFY, SLICE or BUILD phase",
                    phase=state["phase"],
                    hint="advance to CLARIFY (bug/research) or SLICE (feature/refactor) first",
                )
            budget.ensure_not_blocked(state)
            ticket = task_graph.add_ticket(
                self.ws,
                title=title,
                description=description,
                acceptance=acceptance,
                blocked_by=blocked_by,
                priority=priority,
                actor=actor,
            )
            return ticket

    def tickets(self):
        with self.ws.lock():
            return task_graph.list_tickets(self.ws)

    def next(self):
        with self.ws.lock():
            state = self.ws.state()
            summary = scheduler.summarize(state, self.ws.load("tickets"), self.ws.load("queue"))
            summary["next_phase"] = state_machine.next_phase(state)
            summary["next_action"] = state.get("next_action") or router.next_action_hint(state["phase"])
            return summary

    def claim(self, agent, ticket_id=None, lease_seconds=task_graph.DEFAULT_LEASE_SECONDS):
        with self.ws.lock():
            self._verify_actor(agent)
            return task_graph.claim(
                self.ws, agent_id=agent, ticket_id=ticket_id, lease_seconds=lease_seconds
            )

    def heartbeat(self, agent, ticket_id, lease_seconds=task_graph.DEFAULT_LEASE_SECONDS):
        with self.ws.lock():
            self._verify_actor(agent)
            return task_graph.heartbeat(self.ws, agent, ticket_id, lease_seconds=lease_seconds)

    def submit(self, agent, ticket_id):
        with self.ws.lock():
            self._verify_actor(agent)
            return task_graph.submit(self.ws, agent, ticket_id)

    def fail(self, agent, ticket_id, failure_type, reason):
        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            agents.require_agent(self.ws, agent)
            ticket = task_graph.find_ticket(self.ws, ticket_id)
            if ticket["status"] not in ("IN_PROGRESS", "IN_REVIEW"):
                raise ConflictError(
                    "only an IN_PROGRESS or IN_REVIEW ticket can fail",
                    ticket=ticket_id,
                    status=ticket["status"],
                )
            if ticket.get("claimed_by") and ticket["claimed_by"] != agent:
                actor = agents.require_agent(self.ws, agent)
                if actor["role"] not in ("coordinator", "architect"):
                    raise PermissionError_(
                        "only the claiming agent, a coordinator or an architect may fail this ticket",
                        ticket=ticket_id,
                        claimed_by=ticket.get("claimed_by"),
                        agent=agent,
                    )
            tickets_data = self.ws.load("tickets")
            live = next(t for t in tickets_data["tickets"] if t["id"] == ticket_id)
            live["status"] = "NEEDS_REPAIR"
            live["claimed_by"] = None
            live["lease"] = None
            live["updated_at"] = util.to_iso()
            self.ws.save("tickets", tickets_data)
            task_graph.write_task_graph(self.ws, tickets_data)
            info = budget.record_failure(self.ws, ticket_id, failure_type, reason)
            state = self.ws.state()
            state["next_action"] = f"{ticket_id}: {info['next_step']} - {info['guidance']}"
            self.ws.save_state(state)
            live = task_graph.find_ticket(self.ws, ticket_id)
            return {"ticket": live, **info}

    def park(self, ticket_id, reason, actor="coordinator"):
        with self.ws.lock():
            self._verify_actor(actor)
            self._active_state(self.ws)
            return task_graph.park(self.ws, ticket_id, reason, actor=actor)

    def unpark(self, ticket_id, actor="coordinator"):
        with self.ws.lock():
            self._verify_actor(actor)
            state = self._active_state(self.ws)
            if self.role == "agent" and state["autonomy"] == "L0":
                raise PermissionError_("autonomy L0 requires a human to unpark tickets")
            return task_graph.unpark(self.ws, ticket_id, actor=actor)

    def drop(self, ticket_id, reason):
        self._deny_agent("ticket drop")
        with self.ws.lock():
            self._active_state(self.ws)
            return task_graph.drop(self.ws, ticket_id, reason, actor="human")

    def reopen(self, ticket_id, reason, actor="architect"):
        with self.ws.lock():
            self._verify_actor(actor)
            self._active_state(self.ws)
            agent = agents.require_agent(self.ws, actor)
            if agent["role"] not in agents.REVIEW_ROLES:
                raise PermissionError_(
                    f"agent role '{agent['role']}' may not reopen tickets",
                    agent=actor,
                    role=agent["role"],
                    allowed_roles=list(agents.REVIEW_ROLES),
                )
            return task_graph.reopen(self.ws, ticket_id, reason, actor=actor)

    # -- evidence and review ---------------------------------------------
    def evidence_add(self, agent, ticket_id, command, exit_code, summary="", output=None):
        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            agents.require_agent(self.ws, agent)
            ticket = task_graph.find_ticket(self.ws, ticket_id)
            if ticket["status"] != "IN_PROGRESS":
                raise ConflictError(
                    "test evidence may only be recorded for an IN_PROGRESS ticket",
                    ticket=ticket_id,
                    status=ticket["status"],
                )
            if ticket.get("evidence_frozen"):
                raise ConflictError("evidence is frozen for this ticket", ticket=ticket_id)
            if ticket.get("claimed_by") != agent:
                raise PermissionError_(
                    "only the claiming agent may record test evidence for an in-progress ticket",
                    ticket=ticket_id,
                    claimed_by=ticket.get("claimed_by"),
                    agent=agent,
                )
            return evidence.add_test(
                self.ws,
                ticket_id=ticket_id,
                actor=agent,
                command=command,
                exit_code=exit_code,
                summary=summary,
                output=output,
            )

    def evidence_run(
        self, agent, ticket_id, command, cwd=None, timeout=executor.DEFAULT_TIMEOUT_SECONDS, summary=""
    ):
        """Execute an allowlisted/gated command and record signed Runtime evidence."""
        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            agents.require_agent(self.ws, agent)
            ticket = task_graph.find_ticket(self.ws, ticket_id)
            if ticket["status"] != "IN_PROGRESS":
                raise ConflictError(
                    "test evidence may only be recorded for an IN_PROGRESS ticket",
                    ticket=ticket_id,
                    status=ticket["status"],
                )
            if ticket.get("evidence_frozen"):
                raise ConflictError("evidence is frozen for this ticket", ticket=ticket_id)
            if ticket.get("claimed_by") != agent:
                raise PermissionError_(
                    "only the claiming agent may execute test evidence for this ticket",
                    ticket=ticket_id,
                    claimed_by=ticket.get("claimed_by"),
                    agent=agent,
                )
        fields = executor.prepare_ticket_evidence(
            self.ws, ticket, agent, command, cwd=cwd, timeout=timeout, summary=summary
        )

        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            current = task_graph.find_ticket(self.ws, ticket_id)
            if (
                current["status"] != "IN_PROGRESS"
                or current.get("evidence_frozen")
                or current.get("claimed_by") != agent
                or current.get("evidence_epoch") != ticket.get("evidence_epoch")
                or current.get("updated_at") != ticket.get("updated_at")
            ):
                raise ConflictError(
                    "ticket changed while the evidence command was running",
                    ticket=ticket_id,
                )
            item = executor.record_ticket_evidence(self.ws, current, agent, fields)
            state = self.ws.state()
            state["context"]["since_reset"] = int(state["context"].get("since_reset", 0)) + 1
            self.ws.save_state(state)
            return item

    def evidence_verify_run(
        self, agent, command, timeout=executor.DEFAULT_TIMEOUT_SECONDS, summary=""
    ):
        """Execute a command and record signed, version-bound run-level verification."""
        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            if state["phase"] != "INTEGRATE":
                raise ConflictError(
                    "run-level verification is recorded in the INTEGRATE phase",
                    phase=state["phase"],
                )
            agents.require_agent(self.ws, agent)
        fields = executor.prepare_verification(
            self.ws, agent, command, timeout=timeout, summary=summary
        )

        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            if state["phase"] != "INTEGRATE":
                raise ConflictError(
                    "run-level verification is recorded in the INTEGRATE phase",
                    phase=state["phase"],
                )
            return executor.record_verification(self.ws, agent, fields)

    def evidence_verify(self, agent, command, exit_code, summary="", output=None):
        with self.ws.lock():
            self._verify_actor(agent)
            state = self._active_state(self.ws)
            budget.ensure_not_blocked(state)
            if state["phase"] != "INTEGRATE":
                raise ConflictError(
                    "run-level verification is recorded in the INTEGRATE phase",
                    phase=state["phase"],
                )
            agents.require_agent(self.ws, agent)
            return evidence.add_verification(
                self.ws,
                actor=agent,
                command=command,
                exit_code=exit_code,
                summary=summary,
                output=output,
            )

    def evidence_list(self):
        with self.ws.lock():
            return {
                "tests": self.ws.load("tests").get("items", []),
                "reviews": self.ws.load("reviews").get("items", []),
                "verification": self.ws.load("verification").get("items", []),
            }

    def review(self, agent, ticket_id, verdict, notes, command=None):
        with self.ws.lock():
            self._verify_actor(agent)
            self._active_state(self.ws)
            return evidence.review(
                self.ws, actor=agent, ticket_id=ticket_id, verdict=verdict, notes=notes, command=command
            )

    def verify(self, ticket_id=None):
        with self.ws.lock():
            if ticket_id:
                return evidence.verify_ticket(self.ws, ticket_id)
            return evidence.verify_run(self.ws)

    # -- human queue and decisions ---------------------------------------
    def escalate(self, actor, title, question, ticket_id=None, recommendation=None, options=None):
        with self.ws.lock():
            self._active_state(self.ws)
            if actor != "runtime":
                self._verify_actor(actor)
            if actor != "runtime":
                agents.require_agent(self.ws, actor)
            return human_queue.escalate(
                self.ws,
                title=title,
                question=question,
                ticket_id=ticket_id,
                recommendation=recommendation,
                options=options,
                created_by=actor,
            )

    def queue(self):
        with self.ws.lock():
            items = human_queue.list_items(self.ws)
            return {
                "open": [item for item in items if item["status"] == "OPEN"],
                "resolved": [item for item in items if item["status"] == "RESOLVED"],
            }

    def resolve(self, item_id, answer):
        self._deny_agent("resolve")
        with self.ws.lock():
            self._active_state(self.ws)
            return human_queue.resolve(self.ws, item_id, answer, decided_by="user")

    def decide(
        self,
        type,
        title,
        body,
        actor="agent",
        ticket_id=None,
        source=None,
        basis=None,
        evidence=None,
        tag=None,
    ):
        with self.ws.lock():
            self._active_state(self.ws)
            if actor == "runtime":
                if not (self.identity.source == "explicit_api" and self.identity.is_human):
                    raise PermissionError_("actor 'runtime' is reserved for internal callers")
            else:
                self._verify_actor(actor)
                agents.require_agent(self.ws, actor)
            return decision_engine.add_decision(
                self.ws,
                type=type,
                title=title,
                body=body,
                ticket_id=ticket_id,
                source=source,
                basis=basis,
                evidence=evidence,
                tag=tag,
                actor=actor,
            )

    def decisions(self):
        with self.ws.lock():
            return decision_engine.list_decisions(self.ws)

    # -- permissions ------------------------------------------------------
    def gate(self, action, branch=None, repo=None, ticket_id=None):
        with self.ws.lock():
            return permissions.check_gate(
                self.ws, action, branch=branch, repo=repo, ticket_id=ticket_id
            )

    def authorize(self, action, branch_pattern=None, repo=None, expires="end_of_task", note=None):
        self._deny_agent("authorize")
        with self.ws.lock():
            self._active_state(self.ws)
            return permissions.authorize(
                self.ws,
                action=action,
                branch_pattern=branch_pattern,
                repo=repo,
                expires=expires,
                note=note,
            )

    def revoke(self, auth_id):
        self._deny_agent("revoke")
        with self.ws.lock():
            return permissions.revoke_authorization(self.ws, auth_id)

    def authorizations(self):
        with self.ws.lock():
            return permissions.list_authorizations(self.ws)

    def set_autonomy(self, level):
        self._deny_agent("autonomy")
        if level not in AUTONOMY_LEVELS:
            raise UsageError("unknown autonomy level", level=level, allowed=list(AUTONOMY_LEVELS))
        with self.ws.lock():
            state = self._active_state(self.ws)
            state["autonomy"] = level
            self.ws.save_state(state)
            self.ws.event("autonomy_changed", level=level)
            return {"autonomy": level}

    # -- agents -----------------------------------------------------------
    def register_agent(self, agent_id, role):
        self._deny_agent("agent registration")
        with self.ws.lock():
            agent = agents.register_agent(self.ws, agent_id, role)
            self.ws.event("agent_registered", agent=agent_id, role=role)
            return agent

    def agents(self):
        with self.ws.lock():
            return agents.list_agents(self.ws)

    # -- worktrees --------------------------------------------------------
    def worktree_add(self, ticket_id):
        with self.ws.lock():
            self._active_state(self.ws)
            return worktree.add_worktree(self.ws, ticket_id)

    def worktree_remove(self, ticket_id, force=False):
        with self.ws.lock():
            self._active_state(self.ws)
            return worktree.remove_worktree(self.ws, ticket_id, force=force)

    # -- context ----------------------------------------------------------
    def context_choose(self, strategy, after_phase=None, note=None, actor="agent"):
        with self.ws.lock():
            self._verify_actor(actor)
            return context_manager.choose(
                self.ws, strategy, after_phase=after_phase, note=note, actor=actor
            )

    def handoff(self, note=None, suggested_skills=None, actor="agent"):
        with self.ws.lock():
            self._verify_actor(actor)
            text = context_manager.build_handoff(
                self.ws, note=note, suggested_skills=suggested_skills, actor=actor
            )
            return {"path": ".amps/handoff.md", "text": text}

    def resume(self):
        with self.ws.lock():
            return context_manager.resume_bundle(self.ws)

    # -- harness configuration -------------------------------------------
    def harness_apply(self, harnesses=None, dry_run=False):
        self._deny_agent("harness")
        return harness_config.apply_config(self.ws.project, harnesses, dry_run=dry_run)

    def harness_uninstall(self, harnesses=None, dry_run=False):
        self._deny_agent("harness")
        return harness_config.uninstall_config(self.ws.project, harnesses, dry_run=dry_run)

    def harness_status(self, harnesses=None):
        self._deny_agent("harness")
        return harness_config.status_config(self.ws.project, harnesses)

    # -- recovery and completion -----------------------------------------
    def recover(self):
        with self.ws.lock():
            return recovery.recover(self.ws)

    def doctor(self):
        with self.ws.lock():
            validation = validate_workspace(self.ws)
            graph_issues = []
            if self.ws.is_initialized():
                graph_issues = task_graph.graph_issues(self.ws.load("tickets"))
            errors = list(validation["errors"]) + ["task graph: " + issue for issue in graph_issues]
            return {"ok": not errors, "errors": errors, "schema_ok": validation["ok"]}

    def breaker_reset(self):
        self._deny_agent("breaker reset")
        with self.ws.lock():
            state = budget.reset_breaker(self.ws)
            return {"status": state["status"], "circuit_open": state["budget"]["circuit_open"]}

    def finish(self, actor="coordinator"):
        with self.ws.lock():
            self._verify_actor(actor)
            state = self._active_state(self.ws)
            if self.role == "agent" and state["autonomy"] == "L0":
                raise PermissionError_("autonomy L0 requires a human to finish the run")
            budget.ensure_not_blocked(state)
            if state["phase"] != "RETRO":
                raise GateError(
                    "only the RETRO phase can finish a run",
                    phase=state["phase"],
                    next_phase=state_machine.next_phase(state),
                )
            state_machine.validate_transition(state, "DONE")
            verification = evidence.verify_run(self.ws)
            if not verification["ok"]:
                raise GateError(
                    "run completion checks failed",
                    problems=verification["problems"],
                )
            text = digest.write_digest(self.ws, actor=actor)
            previous, new = state_machine.advance_state(self.ws, state, "DONE")
            state["status"] = "DONE"
            state["next_action"] = router.next_action_hint("DONE")
            self.ws.save_state(state)
            self.ws.event("run_finished", previous=previous, phase=new)
            return {
                "phase": "DONE",
                "status": "DONE",
                "digest_path": ".amps/digest.md",
                "digest": text,
            }

    def digest(self):
        with self.ws.lock():
            return self.ws.load_text("digest")

    def events(self, limit=50):
        with self.ws.lock():
            events = self.ws.read_events()
            return events[-limit:]
