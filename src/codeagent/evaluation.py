"""Evidence-based evaluation metrics for agent runs and regression suites."""
from __future__ import annotations
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class EvaluationEngine:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(state_dir / "evaluations.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS runs(
            id TEXT PRIMARY KEY, task TEXT, agent TEXT, success INTEGER,
            tests_passed INTEGER, tests_failed INTEGER, coverage REAL,
            regressions INTEGER, duration REAL, metadata TEXT, created REAL)""")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def record(self, *, task: str, agent: str, success: bool, tests_passed: int = 0,
               tests_failed: int = 0, coverage: float | None = None,
               regressions: int | None = None, duration: float = 0,
               metadata: dict[str, Any] | None = None) -> dict:
        metrics = [tests_passed, tests_failed, duration]
        if regressions is not None:
            metrics.append(regressions)
        if min(metrics) < 0:
            raise ValueError("Metrics cannot be negative")
        if coverage is not None and not 0 <= coverage <= 100:
            raise ValueError("Coverage must be between 0 and 100")
        rid = uuid.uuid4().hex
        self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (rid, task[:1000], agent[:100], int(success), tests_passed, tests_failed,
             coverage, regressions, duration, json.dumps(metadata or {}), time.time()))
        self.db.commit()
        return {"id": rid, "success": success, "tests_passed": tests_passed,
                "tests_failed": tests_failed, "coverage": coverage,
                "regressions": regressions, "duration": duration}

    def report(self, agent: str | None = None, limit: int = 500) -> dict:
        where = " WHERE agent=?" if agent else ""
        args = [agent] if agent else []
        rows = self.db.execute(
            "SELECT success,tests_passed,tests_failed,coverage,regressions,duration FROM runs"
            + where + " ORDER BY created DESC LIMIT ?", args + [max(1, min(limit, 5000))]
        ).fetchall()
        count = len(rows)
        if not count:
            return {"runs": 0, "success_rate": None, "test_pass_rate": None,
                    "mean_coverage": None, "regression_rate": None, "mean_duration": None}
        total_tests = sum(row[1] + row[2] for row in rows)
        coverage = [row[3] for row in rows if row[3] is not None]
        measured_regressions = [row[4] for row in rows if row[4] is not None]
        return {
            "runs": count,
            "success_rate": sum(row[0] for row in rows) / count,
            "test_pass_rate": sum(row[1] for row in rows) / total_tests if total_tests else None,
            "mean_coverage": sum(coverage) / len(coverage) if coverage else None,
            "regression_rate": (sum(value > 0 for value in measured_regressions) /
                                len(measured_regressions)) if measured_regressions else None,
            "mean_duration": sum(row[5] for row in rows) / count,
            "measured_regression_runs": len(measured_regressions),
        }
