"""Isolated per-task Git worktrees with durable checkpoints and rollback."""
from __future__ import annotations
import json
import subprocess
import uuid
from pathlib import Path

class WorktreeManager:
    def __init__(self, repository: Path, root: Path | None = None):
        self.repo=repository.resolve()
        self.root=(root or self.repo.parent/".codeagent-worktrees").resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.db=self.root/"worktrees.json"
        if not self.db.exists(): self.db.write_text("{}",encoding="utf-8")

    def _git(self,*args: str,check: bool=True) -> str:
        p=subprocess.run(["git",*args],cwd=self.repo,text=True,capture_output=True,check=False,timeout=60)
        if check and p.returncode: raise RuntimeError(p.stderr[-3000:])
        return p.stdout.strip()

    def _state(self) -> dict: return json.loads(self.db.read_text(encoding="utf-8"))
    def _save(self,state: dict) -> None: self.db.write_text(json.dumps(state,indent=2),encoding="utf-8")

    def create(self,task: str,base: str="HEAD") -> dict:
        task_id=uuid.uuid4().hex[:12]; branch=f"codeagent/task-{task_id}"; path=self.root/task_id
        self._git("worktree","add","-b",branch,str(path),base)
        state=self._state()
        state[task_id]={"id":task_id,"task":task[:500],"branch":branch,"path":str(path),
                        "base":base,"status":"active","checkpoints":[]}
        self._save(state)
        return state[task_id]

    def checkpoint(self,task_id: str,message: str="CodeAgent checkpoint") -> dict:
        state=self._state(); item=state.get(task_id)
        if not item or item["status"]!="active": raise ValueError("Unknown or inactive task worktree")
        p=subprocess.run(["git","-C",item["path"],"add","-A"],text=True,capture_output=True,check=False)
        if p.returncode: raise RuntimeError(p.stderr)
        p=subprocess.run(["git","-C",item["path"],"commit","-m",message[:200]],text=True,capture_output=True,check=False)
        if p.returncode and "nothing to commit" not in p.stdout+p.stderr: raise RuntimeError(p.stderr)
        head=subprocess.run(["git","-C",item["path"],"rev-parse","HEAD"],text=True,capture_output=True,check=True).stdout.strip()
        if not item["checkpoints"] or item["checkpoints"][-1]!=head: item["checkpoints"].append(head)
        self._save(state)
        return {"task_id":task_id,"commit":head,"checkpoint_count":len(item["checkpoints"])}

    def rollback(self,task_id: str,checkpoint: int=-1) -> dict:
        state=self._state(); item=state.get(task_id)
        if not item or item["status"]!="active": raise ValueError("Unknown or inactive task worktree")
        commits=item["checkpoints"]
        if not commits: raise ValueError("No checkpoint exists")
        try: target=commits[checkpoint]
        except IndexError as exc: raise ValueError("Checkpoint index is out of range") from exc
        p=subprocess.run(["git","-C",item["path"],"reset","--hard",target],text=True,capture_output=True,check=False)
        if p.returncode: raise RuntimeError(p.stderr)
        return {"task_id":task_id,"rolled_back_to":target}

    def list(self) -> list[dict]:
        return list(self._state().values())

    def remove(self,task_id: str,*,force: bool=False) -> dict:
        state=self._state(); item=state.get(task_id)
        if not item: raise ValueError("Unknown task id")
        args=["worktree","remove",item["path"]]
        if force: args.append("--force")
        self._git(*args); self._git("branch","-D",item["branch"],check=False)
        item["status"]="removed"; self._save(state)
        return {"task_id":task_id,"status":"removed"}
