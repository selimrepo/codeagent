"""Safe, explicit Git source-control operations for the desktop UI."""
from __future__ import annotations

import difflib
import subprocess
from pathlib import Path

from .safety import resolve_workspace_path


def _git(workspace: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args], cwd=workspace, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, check=False,
    )
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or f"git {' '.join(args)} failed with exit code {result.returncode}")
    return result


def list_changes(workspace: Path) -> list[dict[str, str]]:
    """Return changed paths from porcelain-v1 status, preserving spaces in names."""
    root = workspace.expanduser().resolve()
    raw = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    records = raw.split("\0")
    changes: list[dict[str, str]] = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if len(record) < 4:
            continue
        status, relative = record[:2], record[3:]
        if "R" in status or "C" in status:
            index += 1  # porcelain -z emits the original path as a second record
        changes.append({
            "path": relative,
            "status": status,
            "staged": status[0] not in {" ", "?", "."},
            "unstaged": status[1] not in {" ", ".", "?"},
            "untracked": status == "??",
        })
    return changes


def diff_for_path(workspace: Path, relative: str) -> str:
    root = workspace.expanduser().resolve()
    target = resolve_workspace_path(root, relative)
    normalized = target.relative_to(root).as_posix()
    head = _git(root, "rev-parse", "--verify", "HEAD", check=False)
    if head.returncode == 0:
        result = _git(root, "diff", "--no-ext-diff", "--unified=3", "HEAD", "--", normalized, check=False)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout).strip() or "Unable to read Git diff")
        if result.stdout:
            return result.stdout
    if target.exists() and target.is_file():
        content = target.read_text(encoding="utf-8")
        lines = list(difflib.unified_diff([], content.splitlines(keepends=True),
                                         fromfile="/dev/null", tofile=f"b/{normalized}"))
        return "".join(lines) or "(No textual diff.)"
    return "(No diff available for this path.)"


def stage_path(workspace: Path, relative: str) -> None:
    root = workspace.expanduser().resolve()
    target = resolve_workspace_path(root, relative)
    normalized = target.relative_to(root).as_posix()
    _git(root, "add", "--", normalized)


def unstage_path(workspace: Path, relative: str) -> None:
    root = workspace.expanduser().resolve()
    target = resolve_workspace_path(root, relative)
    normalized = target.relative_to(root).as_posix()
    _git(root, "restore", "--staged", "--", normalized)


def commit_staged(workspace: Path, message: str) -> str:
    root = workspace.expanduser().resolve()
    if not message.strip():
        raise ValueError("Commit message cannot be empty")
    staged = _git(root, "diff", "--cached", "--quiet", check=False)
    if staged.returncode == 0:
        raise ValueError("There are no staged changes to commit")
    if staged.returncode != 1:
        raise RuntimeError((staged.stderr or staged.stdout).strip() or "Unable to inspect staged changes")
    result = _git(root, "commit", "-m", message.strip())
    return result.stdout.strip()
