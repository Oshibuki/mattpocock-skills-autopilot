"""Sandboxed command execution for Runtime-generated test evidence.

The Runtime never runs arbitrary shell commands on behalf of an agent. Commands are
argv lists (shell=False), restricted to an allowlist or gated by the permission layer,
executed inside the project (or a registered worktree) with filtered environment,
timeout, CPU/file-size limits and output caps. Evidence records are signed with the
trust key so agents cannot forge runtime-executed evidence by editing JSON files.
"""

import hashlib
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

from . import evidence, identity, permissions, util, version
from .errors import ConflictError, PermissionError_, UsageError

DEFAULT_TIMEOUT_SECONDS = 300
MAX_TIMEOUT_SECONDS = 1800
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_FILE_SIZE_BYTES = 64 * 1024 * 1024
SAFE_PATH = "/usr/local/bin:/usr/bin:/bin"

ALLOWED_ENV = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TERM",
    "TZ",
    "TMPDIR",
    "SYSTEMROOT",
    "COMSPEC",
    "USER",
    "LOGNAME",
)
SAFE_PYTHON_MODULES = frozenset(
    {"pytest", "unittest", "compileall", "doctest", "flake8", "mypy", "ruff"}
)
SAFE_GIT_SUBCOMMANDS = frozenset({"status", "diff", "log", "rev-parse", "show"})
SAFE_ARGV_PREFIXES = (
    ("pytest",),
    ("py.test",),
    ("go", "test"),
    ("npm", "test"),
    ("npm", "run", "test"),
    ("cargo", "test"),
    ("make", "test"),
    ("ruff", "check"),
    ("mypy",),
    ("flake8",),
    ("eslint",),
    ("tsc",),
)
HIGH_RISK_PREFIXES = (
    (("git", "push"), "git_push"),
    (("git", "force-push"), "git_push"),
    (("rm",), "delete_data"),
    (("rmdir",), "delete_data"),
    (("shred",), "delete_data"),
    (("sudo",), "access_credentials"),
    (("su",), "access_credentials"),
    (("ssh",), "access_credentials"),
    (("scp",), "access_credentials"),
    (("kubectl",), "deploy"),
    (("helm",), "deploy"),
    (("terraform", "apply"), "deploy"),
    (("docker", "deploy"), "deploy"),
)


def build_child_env(root, environ=None):
    """Keep only a safe environment allowlist with a fixed PATH and no PYTHONPATH injection.

    The caller's PATH could point to a trojan binary with the same name as an
    allowlisted test tool; PYTHONPATH could load a sitecustomize.py from an
    attacker-controlled directory. Neither is inherited.
    """
    source = os.environ if environ is None else environ
    child = {key: source[key] for key in ALLOWED_ENV if key in source and key != "PATH"}
    child["PATH"] = SAFE_PATH
    child["PYTHONNOUSERSITE"] = "1"
    child["PYTHONSAFEPATH"] = "1"
    return child


def _trusted_argv0(argv0):
    """Allow only plain command names, trusted system PATH binaries or the Runtime interpreter.

    A relative path such as ./python3 or an absolute path inside the project could
    point at a trojan executable planted by an agent; PATH filtering alone does not
    stop subprocess.run from executing an explicit absolute path.
    """
    if not argv0 or "\\" in argv0:
        return False
    if os.path.basename(argv0) == argv0:
        return True
    candidate = Path(argv0)
    if not candidate.is_absolute():
        return False
    resolved = candidate.resolve()
    if resolved == Path(sys.executable).resolve():
        return True
    safe_roots = [Path(part).resolve() for part in SAFE_PATH.split(":") if Path(part).is_dir()]
    return any(root == resolved or root in resolved.parents for root in safe_roots)


DANGEROUS_INTERPRETER_FLAGS = frozenset({"-c", "-e", "-E", "--eval", "--exec"})
SHELL_PROGRAMS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})


def _unsafe_interpreter_args(argv):
    """Reject inline code execution and arbitrary Python modules in any command path."""
    program = os.path.basename(argv[0])
    args = argv[1:]
    is_python = program in ("python", "python3") or program.startswith("python3.")
    if program in SHELL_PROGRAMS or is_python:
        if any(arg in DANGEROUS_INTERPRETER_FLAGS for arg in args):
            return True
        if is_python and "-m" in args:
            idx = args.index("-m")
            if idx + 1 >= len(args) or args[idx + 1] not in SAFE_PYTHON_MODULES:
                return True
    return False


def classify_command(argv, policy=None):
    """Return (gate_action, reason) for an argv list. Never executes anything."""
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(part, str) for part in argv):
        raise UsageError("evidence run requires a non-empty argv command list")
    argv = list(argv)
    program = os.path.basename(argv[0])
    args = argv[1:]

    if not _trusted_argv0(argv[0]):
        raise PermissionError_(
            "executable path is outside the trusted runtime PATH",
            argv0=argv[0],
        )

    for prefix, action in HIGH_RISK_PREFIXES:
        if program == prefix[0] and tuple(args[: len(prefix) - 1]) == prefix[1:]:
            return action, f"high-risk command requires {action} authorization"

    if _unsafe_interpreter_args(argv):
        return "run_untrusted_command", "inline interpreter execution requires authorization"

    policy = policy or {}
    for allowed in policy.get("allowed_commands") or []:
        if isinstance(allowed, list) and allowed and len(argv) >= len(allowed) and argv[: len(allowed)] == allowed:
            return "run_tests", "allowed by repository policy"

    if program in ("python", "python3") or program.startswith("python3."):
        if len(args) >= 2 and args[0] == "-m" and args[1] in SAFE_PYTHON_MODULES:
            return "run_tests", "allowlisted test module"
    else:
        for prefix in SAFE_ARGV_PREFIXES:
            if tuple(argv[: len(prefix)]) == prefix:
                return "run_tests", "allowlisted test command"
        if program == "git" and args and args[0] in SAFE_GIT_SUBCOMMANDS:
            return "read_files", "allowlisted read-only git command"

    return "run_untrusted_command", "command is not on the runtime allowlist"


def check_command_gate(ws, argv, branch=None, repo=None, ticket_id=None):
    """Return the required gate action or raise PermissionError_ on denial."""
    policy = ws.load("policy") or {}
    gate_action, reason = classify_command(argv, policy)
    result = permissions.check_gate(
        ws,
        gate_action,
        branch=branch,
        repo=repo,
        ticket_id=ticket_id,
    )
    if not result["allowed"]:
        raise PermissionError_(
            f"command is not permitted by the runtime gate: {reason}",
            gate_action=gate_action,
            gate_reason=result["reason"],
            command=list(argv),
        )
    return gate_action


def resolve_cwd(ws, cwd=None, ticket=None):
    """Restrict execution to the project root or a registered ticket worktree."""
    allowed = [ws.project.resolve()]
    wt_root = version.worktree_root(ws, ticket)
    if wt_root:
        allowed.append(wt_root)
    if cwd is None:
        return allowed[-1] if len(allowed) > 1 else ws.project.resolve()
    target = Path(cwd).resolve()
    state_dir = ws.dir.resolve()
    if target == state_dir or state_dir in target.parents:
        raise UsageError("command cwd must not be inside the .amps state directory", cwd=str(target))
    if not any(target == root or root in target.parents for root in allowed):
        raise UsageError(
            "command cwd must stay inside the project or a registered worktree",
            cwd=str(target),
            allowed=[str(root) for root in allowed],
        )
    return target


def _set_limits(timeout):
    resource.setrlimit(resource.RLIMIT_CPU, (int(timeout) + 5, int(timeout) + 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE_SIZE_BYTES, MAX_FILE_SIZE_BYTES))


def run_command(argv, cwd, env, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Execute an argv list with timeout and resource limits. Returns an execution dict."""
    started = util.now_utc()
    started_wall = time.monotonic()
    command = list(argv)
    program = os.path.basename(command[0])
    if program in ("python", "python3") or program.startswith("python3."):
        # -I also excludes cwd on Python 3.9/3.10, where PYTHONSAFEPATH is ignored.
        command.insert(1, "-I")
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            shell=False,
            capture_output=True,
            timeout=timeout,
            preexec_fn=lambda: _set_limits(timeout),
            check=False,
        )
        exit_code = completed.returncode
        stdout = completed.stdout[:MAX_OUTPUT_BYTES]
        stderr = completed.stderr[:MAX_OUTPUT_BYTES]
    except subprocess.TimeoutExpired as exc:
        exit_code = 124
        stdout = (exc.stdout or b"")[:MAX_OUTPUT_BYTES]
        stderr = ((exc.stderr or b"") + b"\nTIMEOUT: command exceeded runtime limit\n")[:MAX_OUTPUT_BYTES]
    finished = util.now_utc()
    duration_ms = int((time.monotonic() - started_wall) * 1000)
    return {
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "started_at": util.to_iso(started),
        "finished_at": util.to_iso(finished),
        "duration_ms": duration_ms,
    }


def _validate_timeout(timeout):
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= MAX_TIMEOUT_SECONDS:
        raise UsageError(
            f"--timeout must be an integer between 1 and {MAX_TIMEOUT_SECONDS}",
            timeout=timeout,
        )


def _execution_fields(execution, before, stable, drift_reason, gate_action):
    version_record = dict(before)
    version_record["before_git_commit"] = before["git_commit"]
    version_record["before_workspace_tree"] = before["workspace_tree"]
    output = (
        b"--- stdout ---\n" + execution["stdout"] + b"\n--- stderr ---\n" + execution["stderr"]
    ).decode("utf-8", errors="replace")
    return {
        "status": "pass" if execution["exit_code"] == 0 else "fail",
        "stable": stable,
        "drift_reason": drift_reason,
        "command": list(execution["command"]),
        "exit_code": execution["exit_code"],
        "output": output,
        "evidence_type": "runtime_executed",
        "submission_eligible": bool(stable and execution["exit_code"] == 0),
        "sign": True,
        "version": version_record,
        "started_at": execution["started_at"],
        "finished_at": execution["finished_at"],
        "duration_ms": execution["duration_ms"],
        "stdout_hash": hashlib.sha256(execution["stdout"]).hexdigest(),
        "stderr_hash": hashlib.sha256(execution["stderr"]).hexdigest(),
        "gate_action": gate_action,
    }


def prepare_ticket_evidence(ws, ticket, actor, argv, cwd=None, timeout=DEFAULT_TIMEOUT_SECONDS, summary=""):
    """Run the command outside the run lock and return unsigned evidence fields."""
    _validate_timeout(timeout)
    gate_action = check_command_gate(ws, argv, ticket_id=ticket["id"])
    workdir = resolve_cwd(ws, cwd, ticket=ticket)
    child_env = build_child_env(ws.project)
    before = version.snapshot(workdir)
    execution = run_command(argv, workdir, child_env, timeout)
    execution["command"] = list(argv)
    after = version.snapshot(workdir)
    stable, drift_reason = version.matches(before, after)
    fields = _execution_fields(execution, before, stable, drift_reason, gate_action)
    fields.update(
        {
            "ticket_id": ticket["id"],
            "actor": actor,
            "epoch": int(ticket.get("evidence_epoch", 0)),
            "summary": summary or ("runtime-executed test command" if stable else drift_reason),
        }
    )
    fields["status"] = fields["status"] if stable else "invalidated"
    return fields


def record_ticket_evidence(ws, ticket, actor, fields):
    """Sign and persist prepared ticket evidence inside the run lock."""
    item = evidence._append(ws, "test", fields)
    ws.event(
        "evidence_executed",
        id=item["id"],
        ticket_id=ticket["id"],
        actor=actor,
        status=item["status"],
        exit_code=item["exit_code"],
        epoch=item["epoch"],
        git_commit=item["version"]["git_commit"],
        workspace_tree=item["version"]["workspace_tree"],
        gate_action=item["gate_action"],
        version_stable=fields["stable"],
    )
    return item


def execute_evidence(ws, ticket, actor, argv, cwd=None, timeout=DEFAULT_TIMEOUT_SECONDS, summary=""):
    """Compatibility wrapper: prepare and record inside one transaction."""
    fields = prepare_ticket_evidence(ws, ticket, actor, argv, cwd=cwd, timeout=timeout, summary=summary)
    return record_ticket_evidence(ws, ticket, actor, fields)


def prepare_verification(ws, actor, argv, timeout=DEFAULT_TIMEOUT_SECONDS, summary=""):
    """Run a run-level verification command outside the lock and return evidence fields."""
    _validate_timeout(timeout)
    gate_action = check_command_gate(ws, argv)
    workdir = ws.project.resolve()
    child_env = build_child_env(ws.project)
    before = version.snapshot(workdir)
    execution = run_command(argv, workdir, child_env, timeout)
    execution["command"] = list(argv)
    after = version.snapshot(workdir)
    stable, drift_reason = version.matches(before, after)
    fields = _execution_fields(execution, before, stable, drift_reason, gate_action)
    fields.update(
        {
            "ticket_id": None,
            "actor": actor,
            "epoch": None,
            "summary": summary or ("runtime-executed verification" if stable else drift_reason),
        }
    )
    fields["status"] = fields["status"] if stable else "invalidated"
    return fields


def record_verification(ws, actor, fields):
    """Sign and persist prepared run-level verification inside the run lock."""
    item = evidence._append(ws, "verification", fields)
    ws.event(
        "verification_executed",
        id=item["id"],
        actor=actor,
        status=item["status"],
        exit_code=item["exit_code"],
        git_commit=item["version"]["git_commit"],
        workspace_tree=item["version"]["workspace_tree"],
        gate_action=item["gate_action"],
        version_stable=fields["stable"],
    )
    return item


def execute_verification(ws, actor, argv, timeout=DEFAULT_TIMEOUT_SECONDS, summary=""):
    """Compatibility wrapper: prepare and record inside one transaction."""
    fields = prepare_verification(ws, actor, argv, timeout=timeout, summary=summary)
    return record_verification(ws, actor, fields)
