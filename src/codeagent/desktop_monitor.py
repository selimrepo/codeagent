"""Read-only runtime telemetry helpers for the GTK desktop monitor."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

_METRIC = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\\{[^}]*\\})?\\s+"
    r"([-+]?(?:[0-9]*\\.)?[0-9]+(?:[eE][-+]?[0-9]+)?)"
)


def parse_prometheus_metrics(payload: str) -> dict[str, float]:
    """Parse Prometheus samples; labels are ignored and HELP/TYPE lines skipped."""
    result: dict[str, float] = {}
    for line in payload.splitlines():
        match = _METRIC.match(line.strip())
        if match:
            try:
                result[match.group(1)] = float(match.group(2))
            except ValueError:
                continue
    return result


def token_totals(metrics: dict[str, float]) -> dict[str, float | None]:
    """Return cumulative prompt/generated tokens only when the server exports them."""
    def find(*names: str) -> float | None:
        for name in names:
            if name in metrics:
                return metrics[name]
        return None

    prompt = find("llamacpp:tokens_prompt_total", "llama_prompt_tokens_total",
                  "prompt_tokens_total", "tokens_prompt_total")
    generated = find("llamacpp:tokens_predicted_total", "llama_generation_tokens_total",
                     "generation_tokens_total", "tokens_predicted_total")
    return {"prompt_tokens": prompt, "generated_tokens": generated}


def latest_engineering_run(workspace: Path) -> dict[str, Any] | None:
    """Read newest persisted run and the five orchestrator task states."""
    directory = workspace / ".codeagent" / "engineering"
    candidates = sorted(directory.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    for path in candidates:
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            run_id = state.get("id", path.stem)
            role_ids = state.get("role_tasks", {})
            statuses: dict[str, dict[str, Any]] = {}
            db_path = workspace / ".codeagent" / "orchestrator.sqlite3"
            if db_path.is_file():
                uri = "file:" + quote(db_path.resolve().as_posix(), safe="/:") + "?mode=ro"
                try:
                    with sqlite3.connect(uri, uri=True, timeout=0.2) as db:
                        for role, task_id in role_ids.items():
                            row = db.execute(
                                "SELECT status, updated FROM tasks WHERE id=?", (task_id,)
                            ).fetchone()
                            if row:
                                statuses[role] = {"status": row[0], "updated": row[1]}
                except sqlite3.Error:
                    pass
            return {
                "id": run_id, "task": state.get("task", ""),
                "phase": state.get("phase", "unknown"),
                "created": state.get("created"), "role_tasks": role_ids,
                "role_states": statuses, "worktree_path": state.get("worktree_path", ""),
            }
        except (OSError, ValueError, TypeError):
            continue
    return None
