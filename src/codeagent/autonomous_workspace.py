"""Autonomous workspace gates: baseline evidence, regression analysis and approved merge."""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .sandbox import DockerSandbox, SandboxLimits
from .worktrees import WorktreeManager


_FAILURE_PATTERNS = (
    re.compile(r"^(FAILED|ERROR)\\s+(.+?)(?:\\s+-\\s+.*)?$", re.MULTILINE),
    re.compile(r"^\\s*(?:FAIL|ERROR):\\s*(.+)$", re.MULTILINE),
)


def _failure_signatures(output: str) -> set[str]:
    found: set[str] = set()
    for pattern in _FAILURE_PATTERNS:
        found.update(" ".join(value.split()) for value in pattern.findall(output))
    return found


class AutonomousWorkspace:
    """Coordinates immutable baseline evidence and a two-phase, fast-forward-safe merge."""

    def __init__(self, repository: Path):
        self.repository = repository.expanduser().resolve()
        if not self.repository.is_dir():
            raise ValueError("Repository directory does not exist")
        self.state_dir = self.repository / ".codeagent" / "autonomous"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.baseline_file = self.state_dir / "baseline.json"
        self.worktrees = WorktreeManager(self.repository)

    def _git(self, *args: str, cwd: Path | None = None) -> str:
        result = subprocess.run(
            ["git", *args], cwd=cwd or self.repository, text=True,
            capture_output=True, timeout=60, check=False,
        )
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout)[-4000:])
        return result.stdout.strip()

    def _clean_primary(self) -> None:
        status = self._git("status", "--porcelain")
        if status:
            raise RuntimeError("Primary checkout is not clean; commit or stash changes before baseline/merge.")

    def _run_tests(self, workspace: Path, command: str) -> dict[str, Any]:
        result = DockerSandbox(workspace, SandboxLimits()).run(command)
        match = re.search(r"^exit_code=(\\d+)", result)
        exit_code = int(match.group(1)) if match else 255
        output = result.split("\\n", 1)[1] if "\\n" in result else result
        return {
            "command": command,
            "exit_code": exit_code,
            "passed": exit_code == 0,
            "failure_signatures": sorted(_failure_signatures(output)),
            "output_tail": output[-12000:],
            "captured_at": time.time(),
        }

    def capture_baseline(self, command: str) -> dict[str, Any]:
        self._clean_primary()
        if not command.strip():
            raise ValueError("A test command is required to capture a baseline")
        head = self._git("rev-parse", "HEAD")
        evidence = self._run_tests(self.repository, command)
        payload = {
            "schema": 1, "repository": str(self.repository), "base_head": head,
            "test_command": command, "evidence": evidence, "created_at": time.time(),
        }
        self.baseline_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    def regression_report(self, worktree_id: str) -> dict[str, Any]:
        if not self.baseline_file.is_file():
            raise FileNotFoundError("No baseline exists. Run 'codeagent autonomous baseline' first.")
        baseline = json.loads(self.baseline_file.read_text(encoding="utf-8"))
        if baseline.get("schema") != 1 or baseline.get("repository") != str(self.repository):
            raise ValueError("Baseline belongs to a different repository or schema")
        item = next((entry for entry in self.worktrees.list() if entry["id"] == worktree_id), None)
        if not item or item.get("status") != "active":
            raise ValueError("Unknown or inactive worktree")
        candidate = self._run_tests(Path(item["path"]), baseline["test_command"])
        before = set(baseline["evidence"].get("failure_signatures", []))
        after = set(candidate["failure_signatures"])
        new_failures = sorted(after - before)
        # If the test runner fails without recognizable test IDs, treat it as
        # an unknown regression rather than silently accepting an opaque failure.
        opaque_failure = candidate["exit_code"] != 0 and not after
        report = {
            "baseline_head": baseline["base_head"],
            "candidate_head": self._git("rev-parse", "HEAD", cwd=Path(item["path"])),
            "worktree_id": worktree_id,
            "baseline_exit_code": baseline["evidence"]["exit_code"],
            "candidate": candidate,
            "new_failures": new_failures,
            "opaque_failure": opaque_failure,
            "regression_free": not new_failures and not opaque_failure,
            "created_at": time.time(),
        }
        report_path = self.state_dir / f"regression-{worktree_id}.json"
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report

    def merge(self, worktree_id: str, *, approved: bool = False) -> dict[str, Any]:
        if not approved:
            raise PermissionError("Explicit --approve-merge is required")
        report_path = self.state_dir / f"regression-{worktree_id}.json"
        if not report_path.is_file():
            raise RuntimeError("Run regression analysis before merge")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if not report.get("regression_free"):
            raise RuntimeError("Merge blocked: regression report is not clean")
        self._clean_primary()
        current_head = self._git("rev-parse", "HEAD")
        if current_head != report.get("baseline_head"):
            raise RuntimeError("Primary HEAD changed after baseline; recapture baseline and rerun regression analysis")
        item = next((entry for entry in self.worktrees.list() if entry["id"] == worktree_id), None)
        if not item or item.get("status") != "active":
            raise ValueError("Unknown or inactive worktree")
        branch = item["branch"]
        candidate_head = self._git("rev-parse", "HEAD", cwd=Path(item["path"]))
        if candidate_head != report.get("candidate_head"):
            raise RuntimeError("Worktree changed after regression analysis; rerun regression analysis")
        if self._git("merge-base", current_head, candidate_head) != current_head:
            raise RuntimeError("Candidate is not based on the current primary HEAD")
        try:
            merge_output = self._git("merge", "--no-ff", "--no-edit", branch)
        except RuntimeError:
            subprocess.run(["git", "merge", "--abort"], cwd=self.repository,
                           capture_output=True, text=True, timeout=30, check=False)
            raise
        merged_head = self._git("rev-parse", "HEAD")
        result = {
            "status": "merged", "branch": branch, "worktree_id": worktree_id,
            "candidate_head": candidate_head, "merge_commit": merged_head,
            "output": merge_output[-4000:],
        }
        item["status"] = "merged"
        state = {entry["id"]: entry for entry in self.worktrees.list()}
        state[worktree_id] = item
        self.worktrees._save(state)
        return result
