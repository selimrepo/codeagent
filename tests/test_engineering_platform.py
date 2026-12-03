import subprocess
from pathlib import Path
import pytest
from codeagent.orchestrator import MultiAgentOrchestrator
from codeagent.evaluation import EvaluationEngine
from codeagent.patch_engine import PatchEngine
from codeagent.worktrees import WorktreeManager

def git(path: Path,*args: str):
    subprocess.run(["git",*args],cwd=path,check=True,capture_output=True)

def repo(tmp_path: Path) -> Path:
    p=tmp_path/"repo"; p.mkdir()
    git(p,"init"); git(p,"config","user.email","test@example.com"); git(p,"config","user.name","Test")
    (p/"a.txt").write_text("before\n"); git(p,"add","a.txt"); git(p,"commit","-m","init")
    return p

def test_patch_requires_approval_and_applies(tmp_path):
    p=repo(tmp_path); engine=PatchEngine(p)
    diff="--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-before\n+after\n"
    staged=engine.stage(diff)
    with pytest.raises(Exception): engine.apply(staged["id"])
    assert (p/"a.txt").read_text()=="before\n"
    assert engine.apply(staged["id"],approved=True)["status"]=="applied"
    assert (p/"a.txt").read_text()=="after\n"

def test_patch_rejects_path_traversal(tmp_path):
    p=repo(tmp_path)
    with pytest.raises(Exception): PatchEngine(p).stage("--- a/../../x\n+++ b/../../x\n@@ -0,0 +1 @@\n+x\n")

def test_worktree_checkpoint_and_rollback(tmp_path):
    p=repo(tmp_path); manager=WorktreeManager(p,tmp_path/"wt")
    item=manager.create("change")
    w=Path(item["path"]); (w/"a.txt").write_text("checkpoint\n")
    checkpoint=manager.checkpoint(item["id"])
    (w/"a.txt").write_text("uncommitted\n")
    assert manager.rollback(item["id"])["rolled_back_to"]==checkpoint["commit"]
    assert (w/"a.txt").read_text()=="checkpoint\n"
    manager.remove(item["id"])

def test_orchestrator_dependency_and_transitions(tmp_path):
    o=MultiAgentOrchestrator(tmp_path)
    a=o.create("architect","design"); b=o.create("developer","implement",dependencies=[a["id"]])
    assert [x["id"] for x in o.ready()]==[a["id"]]
    o.transition(a["id"],"running"); o.transition(a["id"],"succeeded",{"plan":"ok"})
    assert [x["id"] for x in o.ready()]==[b["id"]]
    with pytest.raises(ValueError): o.transition(a["id"],"running")
    o.close()

def test_evaluation_metrics(tmp_path):
    e=EvaluationEngine(tmp_path)
    e.record(task="t",agent="tester",success=True,tests_passed=8,tests_failed=2,coverage=80,regressions=0,duration=3)
    report=e.report("tester")
    assert report["runs"]==1 and report["success_rate"]==1 and report["test_pass_rate"]==0.8
    e.close()

def test_tree_sitter_handles_empty_repo(tmp_path):
    from codeagent.tree_index import TreeSitterIndex
    idx=TreeSitterIndex(tmp_path)
    assert idx.index()["parsed"]==0
    idx.close()

def test_tree_sitter_indexes_python_symbols_and_calls(tmp_path):
    from codeagent.tree_index import TreeSitterIndex
    (tmp_path/"sample.py").write_text("def alpha():\n    beta()\n\ndef beta():\n    return 1\n",encoding="utf-8")
    idx=TreeSitterIndex(tmp_path)
    stats=idx.index()
    assert stats["parsed"]==1
    names={item["name"] for item in idx.symbols()}
    assert {"alpha","beta"} <= names
    assert any(edge["callee"]=="beta" for edge in idx.calls())
    assert idx.index()["parsed"]==0
    (tmp_path/"sample.py").unlink()
    assert idx.index()["deleted"]==1
    assert idx.symbols()==[]
    idx.close()
