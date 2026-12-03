"""Evidence-based evaluation metrics for agent runs and regression suites."""
from __future__ import annotations
import json, sqlite3, time, uuid
from pathlib import Path
from typing import Any

class EvaluationEngine:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(state_dir/"evaluations.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, task TEXT, agent TEXT,
          success INTEGER, tests_passed INTEGER, tests_failed INTEGER, coverage REAL,
          regressions INTEGER, duration REAL, metadata TEXT, created REAL)"""); self.db.commit()
    def close(self): self.db.close()

    def record(self, *, task: str, agent: str, success: bool, tests_passed: int=0,
               tests_failed: int=0, coverage: float | None=None, regressions: int=0,
               duration: float=0, metadata: dict[str,Any] | None=None) -> dict:
        if min(tests_passed,tests_failed,regressions,duration)<0: raise ValueError("Metrics cannot be negative")
        if coverage is not None and not 0<=coverage<=100: raise ValueError("Coverage must be between 0 and 100")
        rid=uuid.uuid4().hex
        self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
          (rid,task[:1000],agent[:100],int(success),tests_passed,tests_failed,coverage,regressions,duration,
           json.dumps(metadata or {}),time.time())); self.db.commit()
        return {"id":rid,"success":success,"tests_passed":tests_passed,"tests_failed":tests_failed,
                "coverage":coverage,"regressions":regressions,"duration":duration}

    def report(self, agent: str | None=None, limit: int=500) -> dict:
        where=" WHERE agent=?" if agent else ""
        args=[agent] if agent else []
        rows=self.db.execute("SELECT success,tests_passed,tests_failed,coverage,regressions,duration FROM runs"+where+" ORDER BY created DESC LIMIT ?",args+[max(1,min(limit,5000))]).fetchall()
        n=len(rows)
        if not n: return {"runs":0,"success_rate":None,"test_pass_rate":None,"mean_coverage":None,"regression_rate":None,"mean_duration":None}
        total_tests=sum(r[1]+r[2] for r in rows)
        cov=[r[3] for r in rows if r[3] is not None]
        return {"runs":n,"success_rate":sum(r[0] for r in rows)/n,
          "test_pass_rate":sum(r[1] for r in rows)/total_tests if total_tests else None,
          "mean_coverage":sum(cov)/len(cov) if cov else None,
          "regression_rate":sum(r[4]>0 for r in rows)/n,
          "mean_duration":sum(r[5] for r in rows)/n}
