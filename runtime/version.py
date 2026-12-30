"""Code version fingerprint for evidence binding.

A version snapshot combines the Git commit/tree (when available) with a SHA-256
digest of the working tree. Project runtime state under .amps/ is excluded so that
recording evidence never changes the version it describes.
"""

import hashlib
import os
import subprocess
from pathlib import Path

EXCLUDED_DIRS = frozenset(
    {".git", ".amps", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules"}
)
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".tmp", ".bak"})


def _git(root, *args):
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def _git_lines(root, *args):
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def unreviewed_between(root, ancestor, descendant, reviewed_commits):
    """Return non-merge commits between two refs that are not in the reviewed set."""
    if not ancestor or not descendant:
        return []
    span = f"{ancestor}..{descendant}"
    merges = set(_git_lines(root, "rev-list", "--merges", span))
    reviewed = set(reviewed_commits or ())
    return [
        commit
        for commit in _git_lines(root, "rev-list", span)
        if commit not in merges and commit not in reviewed
    ]


def workspace_digest(root):
    """Hash the sorted relative paths and contents of the working tree."""
    root = Path(root).resolve()
    digest = hashlib.sha256()
    if not root.is_dir():
        return digest.hexdigest()
    files = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        if path.suffix in EXCLUDED_SUFFIXES:
            continue
        files.append((rel.as_posix(), path))
    for name, path in sorted(files, key=lambda item: item[0]):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        try:
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\0")
    return digest.hexdigest()


def has_workspace_changes(root):
    """Detect tracked or untracked changes outside runtime and generated files."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=traditional"],
            cwd=str(root), capture_output=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    if result.returncode != 0:
        return True
    entries = iter(result.stdout.split(b"\0"))
    for entry in entries:
        if not entry:
            continue
        status = entry[:2]
        paths = [entry[3:]]
        if b"R" in status or b"C" in status:
            paths.append(next(entries, b""))
        for raw_path in paths:
            path = Path(os.fsdecode(raw_path))
            if any(part in EXCLUDED_DIRS for part in path.parts):
                continue
            if path.suffix in EXCLUDED_SUFFIXES:
                continue
            return True
    return False


def worktree_root(ws, ticket):
    """Return a registered worktree root for a ticket, or None if invalid.

    Both lexical traversal (..) and symlink redirection are rejected so that a
    tampered worktree record cannot point evidence at .amps/trust or elsewhere.
    """
    if not ticket or not isinstance(ticket.get("worktree"), dict):
        return None
    path = ticket["worktree"].get("path")
    if not isinstance(path, str) or not path:
        return None
    candidate = Path(os.path.normpath(path))
    expected = Path(".amps") / "worktrees" / ticket["id"]
    if candidate.is_absolute() or (candidate != expected and expected not in candidate.parents):
        return None
    worktrees_dir = (ws.project / ".amps" / "worktrees").resolve()
    base = (ws.project / expected).resolve()
    if base != worktrees_dir and worktrees_dir not in base.parents:
        return None
    root = (ws.project / candidate).resolve()
    if root != base and base not in root.parents:
        return None
    if not root.is_dir():
        return None
    return root


def is_ancestor(root, ancestor, descendant):
    """Return True if commit `ancestor` is contained in `descendant`'s Git history."""
    if not ancestor or not descendant:
        return False
    try:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=str(root),
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def root_for(ws, ticket=None):
    """Return the code root that a ticket's evidence must be bound to."""
    return worktree_root(ws, ticket) or ws.project.resolve()


def snapshot(root):
    """Return the current code version {git_commit, git_tree, workspace_tree, version_source}."""
    root = Path(root).resolve()
    commit = _git(root, "rev-parse", "HEAD")
    tree = _git(root, "rev-parse", "HEAD^{tree}") if commit else None
    return {
        "git_commit": commit,
        "git_tree": tree,
        "workspace_tree": workspace_digest(root),
        "version_source": "git+workspace" if commit else "workspace_digest",
    }


def matches(recorded, current):
    """Return (ok, reason) for a recorded evidence version against the current tree."""
    if not isinstance(recorded, dict):
        return False, "evidence has no version fingerprint"
    if recorded.get("version_source") != current.get("version_source"):
        return False, "evidence version source differs from the current project"
    if not recorded.get("workspace_tree") or recorded["workspace_tree"] != current.get("workspace_tree"):
        return False, "working tree changed since the evidence was executed"
    if current.get("git_commit"):
        if not recorded.get("git_commit") or recorded["git_commit"] != current["git_commit"]:
            return False, "git commit changed since the evidence was executed"
        if not recorded.get("git_tree") or recorded["git_tree"] != current["git_tree"]:
            return False, "git tree changed since the evidence was executed"
    return True, ""
