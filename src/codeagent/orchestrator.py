"""Role-isolated multi-agent task state machine and dependency scheduler."""
from __future__ import annotations
import json, sqlite3, time, uuid
from pathlib import Path
from typing import Callable, Any

ROLES=("architect","developer","tester","reviewer","debugger")
TRANSITIONS={"queued":{"running","blocked","cancelled"},"running":{"succeeded","failed","blocked","cancelled"},
 "failed":{"queued","cancelled"},"blocked":{"queued","cancelled"},"succeeded":set(),"cancelled":set()}

class MultiAgentOrchestrator:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(state_dir/"orchestrator.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, role TEXT, title TEXT,
          payload TEXT, status TEXT, dependencies TEXT, result TEXT, attempts INTEGER DEFAULT 0,
          created REAL, updated REAL)"""); self.db.commit()

    def close(self): self.db.close()

    def create(self, role: str, title: str, payload: dict | None=None, dependencies: list[str] | None=None) -> dict:
        if role not in ROLES: raise ValueError(f"Unknown role: {role}")
        tid=uuid.uuid4().hex
        deps=dependencies or []
        for dep in deps:
            if not self.db.execute("SELECT 1 FROM tasks WHERE id=?",(dep,)).fetchone(): raise ValueError(f"Missing dependency: {dep}")
        if tid in deps: raise ValueError("Task cannot depend on itself")
        now=time.time()
        self.db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)",
            (tid,role,title[:300],json.dumps(payload or {}),"queued",json.dumps(deps),None,0,now,now))
        self.db.commit()
        return self.get(tid)

    def get(self, tid: str) -> dict:
        row=self.db.execute("SELECT id,role,title,payload,status,dependencies,result,attempts,created,updated FROM tasks WHERE id=?",(tid,)).fetchone()
        if not row: raise KeyError(tid)
        keys=("id","role","title","payload","status","dependencies","result","attempts","created","updated")
        out=dict(zip(keys,row)); out["payload"]=json.loads(out["payload"]); out["dependencies"]=json.loads(out["dependencies"])
        if out["result"]: out["result"]=json.loads(out["result"])
        return out

    def ready(self) -> list[dict]:
        rows=self.db.execute("SELECT id FROM tasks WHERE status='queued' ORDER BY created").fetchall()
        ready=[]
        for (tid,) in rows:
            item=self.get(tid); deps=[self.get(x) for x in item["dependencies"]]
            if all(d["status"]=="succeeded" for d in deps): ready.append(item)
            elif any(d["status"] in {"failed","cancelled","blocked"} for d in deps):
                self.transition(tid,"blocked",{"reason":"dependency did not succeed"})
        return ready

    def transition(self, tid: str, status: str, result: Any=None) -> dict:
        item=self.get(tid)
        if status not in TRANSITIONS[item["status"]]: raise ValueError(f"Illegal transition {item['status']} -> {status}")
        attempts=item["attempts"]+(1 if status=="running" else 0)
        self.db.execute("UPDATE tasks SET status=?,result=?,attempts=?,updated=? WHERE id=?",
            (status,json.dumps(result) if result is not None else None,attempts,time.time(),tid))
        self.db.commit(); return self.get(tid)

    def execute_ready(self, handlers: dict[str,Callable[[dict],Any]], max_tasks: int=20) -> list[dict]:
        results=[]
        for item in self.ready()[:max(1,min(max_tasks,100))]:
            if item["role"] not in handlers: continue
            self.transition(item["id"],"running")
            try: results.append(self.transition(item["id"],"succeeded",handlers[item["role"]](item)))
            except Exception as exc: results.append(self.transition(item["id"],"failed",{"error":type(exc).__name__,"message":str(exc)[:2000]}))
        return results

    def list(self) -> list[dict]:
        return [self.get(r[0]) for r in self.db.execute("SELECT id FROM tasks ORDER BY created")]
