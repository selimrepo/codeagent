"""Reviewable unified-diff staging with stale-base and path safety checks."""
from __future__ import annotations
import hashlib, json, re, shlex, subprocess, uuid
from pathlib import Path
from .safety import PolicyError

def _safe_path(value: str) -> None:
    if value == "/dev/null": return
    if value.startswith(("a/","b/")): value=value[2:]
    if value.startswith("/") or "\\" in value or any(part in {"..",".git"} for part in value.split("/")):
        raise PolicyError(f"Unsafe patch path: {value}")

class PatchEngine:
    def __init__(self, workspace: Path, state_dir: Path | None = None):
        self.workspace=workspace.resolve()
        self.state=(state_dir or self.workspace/".codeagent"/"patches").resolve()
        self.state.mkdir(parents=True,exist_ok=True)

    def _validate(self,diff: str) -> None:
        if not diff or len(diff.encode())>2_000_000: raise ValueError("Patch is empty or exceeds 2 MB")
        for line in diff.splitlines():
            if line.startswith("diff --git "):
                try: parts=shlex.split(line)
                except ValueError as exc: raise PolicyError("Malformed diff header") from exc
                if len(parts)!=4: raise PolicyError("Malformed diff --git header")
                _safe_path(parts[2]); _safe_path(parts[3])
            elif line.startswith(("--- ","+++ ")):
                candidate=line[4:].split("\t",1)[0]
                _safe_path(candidate)
        if "\x00" in diff: raise PolicyError("NUL byte in patch")

    def _head(self) -> str:
        p=subprocess.run(["git","rev-parse","HEAD"],cwd=self.workspace,text=True,capture_output=True,check=False)
        return p.stdout.strip() if p.returncode==0 else "NO_GIT_HEAD"

    def stage(self,diff: str) -> dict:
        self._validate(diff)
        check=subprocess.run(["git","apply","--check"],cwd=self.workspace,input=diff,text=True,capture_output=True,timeout=30,check=False)
        if check.returncode: raise ValueError("Patch does not apply cleanly: "+check.stderr[-2000:])
        pid=uuid.uuid4().hex
        payload={"id":pid,"diff":diff,"sha256":hashlib.sha256(diff.encode()).hexdigest(),"base_head":self._head(),"status":"pending"}
        (self.state/f"{pid}.json").write_text(json.dumps(payload,indent=2),encoding="utf-8")
        return {k:v for k,v in payload.items() if k!="diff"}|{"preview":diff[:30000]}

    def _load(self,pid: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}",pid): raise ValueError("Invalid patch id")
        path=self.state/f"{pid}.json"
        if not path.is_file(): raise FileNotFoundError(pid)
        data=json.loads(path.read_text(encoding="utf-8"))
        if hashlib.sha256(data["diff"].encode()).hexdigest()!=data["sha256"]: raise PolicyError("Patch record integrity failure")
        return data

    def preview(self,pid: str) -> dict:
        data=self._load(pid)
        return {k:v for k,v in data.items() if k!="diff"}|{"preview":data["diff"][:30000]}

    def apply(self,pid: str,*,approved: bool=False) -> dict:
        if not approved: raise PolicyError("Explicit approval is required to apply a staged patch")
        data=self._load(pid)
        if data["status"]!="pending": raise PolicyError("Patch is not pending")
        if data["base_head"]!=self._head(): raise PolicyError("Repository HEAD changed; restage against the new base")
        self._validate(data["diff"])
        check=subprocess.run(["git","apply","--check"],cwd=self.workspace,input=data["diff"],text=True,capture_output=True,check=False)
        if check.returncode: raise ValueError("Patch no longer applies: "+check.stderr[-2000:])
        result=subprocess.run(["git","apply"],cwd=self.workspace,input=data["diff"],text=True,capture_output=True,check=False)
        if result.returncode: raise RuntimeError(result.stderr[-2000:])
        data["status"]="applied"
        (self.state/f"{pid}.json").write_text(json.dumps(data,indent=2),encoding="utf-8")
        return {"id":pid,"status":"applied","sha256":data["sha256"]}
