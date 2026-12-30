"""Git worktree isolation for tickets claimed by different agents."""

import subprocess

from . import util
from .errors import ConflictError, NotFoundError, StateError, UsageError


def _git(ws, args, check=True):
    try:
        result = subprocess.run(
            ["git", "-C", str(ws.project)] + args,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError as exc:
        raise StateError("git executable is not available") from exc
    except subprocess.TimeoutExpired as exc:
        raise StateError("git command timed out", args=args) from exc
    if check and result.returncode != 0:
        raise StateError(
            "git command failed",
            args=args,
            returncode=result.returncode,
            stderr=util.trim(result.stderr, 500),
        )
    return result


def is_git_repo(ws, allow_parent=False):
    if not allow_parent:
        dot_git = ws.project / ".git"
        if not dot_git.exists():
            return False
    result = _git(ws, ["rev-parse", "--is-inside-work-tree"], check=False)
    return result.returncode == 0 and result.stdout.strip() == "true"


def branch_exists(ws, branch):
    result = _git(ws, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], check=False)
    return result.returncode == 0


def add_worktree(ws, ticket_id):
    if not is_git_repo(ws):
        raise StateError(
            "project is not a git repository at its root; worktrees are unavailable",
            project=str(ws.project),
        )
    tickets_data = ws.load("tickets")
    ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)
    if ticket.get("worktree"):
        raise ConflictError(
            "ticket already has a worktree",
            ticket=ticket_id,
            path=ticket["worktree"]["path"],
        )
    if ticket["status"] in ("DONE", "DROPPED"):
        raise UsageError("cannot create a worktree for a finished ticket", ticket=ticket_id)

    branch = f"amps/{ticket_id}"
    relative_path = f".amps/worktrees/{ticket_id}"
    absolute_path = ws.project / relative_path
    if absolute_path.exists():
        raise ConflictError("worktree path already exists", path=relative_path)

    ws.worktrees_dir.mkdir(parents=True, exist_ok=True)
    if branch_exists(ws, branch):
        _git(ws, ["worktree", "add", str(relative_path), branch])
    else:
        _git(ws, ["worktree", "add", "-b", branch, str(relative_path), "HEAD"])

    ticket["worktree"] = {
        "path": relative_path,
        "branch": branch,
        "created_at": util.to_iso(),
    }
    ticket["updated_at"] = util.to_iso()
    ws.save("tickets", tickets_data)
    from . import task_graph

    task_graph.write_task_graph(ws, tickets_data)
    ws.event("worktree_added", ticket_id=ticket_id, branch=branch, path=relative_path)
    return ticket


def remove_worktree(ws, ticket_id, force=False):
    tickets_data = ws.load("tickets")
    ticket = next((t for t in tickets_data["tickets"] if t["id"] == ticket_id), None)
    if ticket is None:
        raise NotFoundError("ticket not found", ticket=ticket_id)
    if not ticket.get("worktree"):
        raise UsageError("ticket has no worktree", ticket=ticket_id)

    path = ws.project / ticket["worktree"]["path"]
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(path))
    result = _git(ws, args, check=False)
    if result.returncode != 0 and path.exists() and not force:
        raise StateError(
            "git worktree remove failed; commit or discard changes, or use --force",
            stderr=util.trim(result.stderr, 500),
        )
    _git(ws, ["worktree", "prune"], check=False)

    ticket["worktree"] = None
    ticket["updated_at"] = util.to_iso()
    ws.save("tickets", tickets_data)
    from . import task_graph

    task_graph.write_task_graph(ws, tickets_data)
    ws.event("worktree_removed", ticket_id=ticket_id, force=force)
    return ticket
