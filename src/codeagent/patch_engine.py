"""Reviewable unified-diff staging with stale-base and path safety checks."""
from __future__ import annotations
import hashlib, json, re, subprocess, uuid
from pathlib import Path
from .safety import PolicyError

_ALLOWED = re.compile(r"^(?:diff --git a/(.+) b/(.+)|--- a/(.+)|\+\+\+ b/(.+)|@@ |index |new file mode |deleted file mode |similarity index |rename from |rename to |Binary files )")

class PatchEngine:
    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()
        self.state = self.workspace / ".codeagent" / "patches"
        self.state.mkdir(parents=True, exist_ok=True)

    def _validate(self, diff: str) -> None:
        if not diff or len(diff.encode()) > 2_000_000: raise ValueError("Patch is empty or exceeds 2 MB")
        for line in diff.splitlines():
            if line.startswith(("--- ","+++ ","diff --git ")):
                if not _ALLOWED.match(line): raise PolicyError("Malformed patch header")
                candidate = line.split(" ",1)[1].split("\t",1)[0]
                if candidate.startswith(("a/","b/")): candidate = candidate[2:]
                if candidate.startswith("/") or "\\" in candidate or any(p in {"..",".git"} for p in candidate.split("/")):
                    raise PolicyError(f"Unsafe patch path: {candidate}")
        if "\x00" in diff: raise PolicyError("NUL byte in patch")

    def stage(self, diff: str) -> dict:
        self._validate(diff)
        check = subprocess.run(["git","apply","--check","--","-"], cwd=self.workspace,
                               input=diff,text=True,capture_output=True,timeout=30,check=False)
        # git apply --check reads stdin; '--' is not a patch filename separator here.
        if check.returncode:
            check = subprocess.run(["git","apply","--check"],cwd=self.workspace,input=diff,
                                   text=True,capture_output=True,timeout=30,check=False)
        if check.returncode: raise ValueError("Patch does not apply cleanly: "+check.stderr[-2000:])
        patch_id = uuid.uuid4().hex
        payload = {"id":patch_id,"diff":diff,"sha256":hashlib.sha256(diff.encode()).hexdigest(),
                   "base_head":self._head(),"status":"pending"}
        (self.state/f"{patch_id}.json").write_text(json.dumps(payload,indent=2),encoding="utf-8")
        return {k:v for k,v in payload.items() if k!="diff"} | {"preview":diff[:30000]}

    def _head(self) -> str:
        p = subprocess.run(["git","rev-parse","HEAD"],cwd=self.workspace,text=True,capture_output=True,check=False)
        return p.stdout.strip() if p.returncode == 0 else "NO_GIT_HEAD"

    def preview(self, patch_id: str) -> dict:
        data = self._load(patch_id)
        return {k:v for k,v in data.items() if k!="diff"} | {"preview":data["diff"][:30000]}

    def _load(self, patch_id: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}",patch_id): raise ValueError("Invalid patch id")
        path=self.state/f"{patch_id}.json"
        if not path.is_file(): raise FileNotFoundError(patch_id)
        data=json.loads(path.read_text(encoding="utf-8"))
        if hashlib.sha256(data["diff"].encode()).hexdigest()!=data["sha256"]: raise PolicyError("Patch record integrity failure")
        return data

    def apply(self, patch_id: str, *, approved: bool = False) -> dict:
        if not approved: raise PolicyError("Explicit approval is required to apply a staged patch")
        data=self._load(patch_id)
        if data["status"]!="pending": raise PolicyError("Patch is not pending")
        if data["base_head"] != self._head(): raise PolicyError("Repository HEAD changed; restage against the new base")
        self._validate(data["diff"])
        check=subprocess.run(["git","apply","--check"],cwd=self.workspace,input=data["diff"],text=True,capture_output=True,check=False)
        if check.returncode: raise ValueError("Patch no longer applies: "+check.stderr[-2000:])
        result=subprocess.run(["git","apply"],cwd=self.workspace,input=data["diff"],text=True,capture_output=True,check=False)
        if result.returncode: raise RuntimeError(result.stderr[-2000:])
        data["status"]="applied"; (self.state/f"{patch_id}.json").write_text(json.dumps(data,indent=2),encoding="utf-8")
        return {"id":patch_id,"status":"applied","sha256":data["sha256"]}
