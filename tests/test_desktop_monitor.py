from __future__ import annotations

import json
import sqlite3

from codeagent.desktop_monitor import latest_engineering_run, parse_prometheus_metrics, token_totals


def test_parse_prometheus_metrics_and_token_totals():
    metrics = parse_prometheus_metrics(
        "# HELP prompt_tokens_total Prompt tokens\n"
        "llamacpp:tokens_prompt_total{model=\"local\"} 1200\n"
        "llamacpp:tokens_predicted_total 340\n"
        "requests_processing 1\n"
    )
    assert metrics["llamacpp:tokens_prompt_total"] == 1200
    assert metrics["requests_processing"] == 1
    assert token_totals(metrics) == {"prompt_tokens": 1200, "generated_tokens": 340}


def test_token_totals_are_unknown_when_not_exported():
    assert token_totals({}) == {"prompt_tokens": None, "generated_tokens": None}


def test_latest_engineering_run_reads_role_states(tmp_path):
    state_dir = tmp_path / ".codeagent"
    run_dir = state_dir / "engineering"
    run_dir.mkdir(parents=True)
    role_ids = {role: role + "-id" for role in ("architect", "developer", "tester", "reviewer", "debugger")}
    (run_dir / "run.json").write_text(json.dumps({
        "id": "run-1", "task": "Implement telemetry", "phase": "planning",
        "role_tasks": role_ids,
    }), encoding="utf-8")
    db = sqlite3.connect(state_dir / "orchestrator.sqlite3")
    db.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, status TEXT, updated REAL)")
    db.executemany("INSERT INTO tasks VALUES(?,?,?)", [
        (task_id, "running" if role == "developer" else "queued", 1.0)
        for role, task_id in role_ids.items()
    ])
    db.commit()
    db.close()

    run = latest_engineering_run(tmp_path)
    assert run is not None
    assert run["id"] == "run-1"
    assert run["role_states"]["developer"]["status"] == "running"
    assert run["role_states"]["reviewer"]["status"] == "queued"
