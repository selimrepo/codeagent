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


def test_semantic_graph_resolves_cross_file_receiver_type(tmp_path):
    from codeagent.semantic_graph import SemanticCallGraph
    (tmp_path / "widget.py").write_text(
        "class Widget:\n    def run(self):\n        return 1\n", encoding="utf-8")
    (tmp_path / "client.py").write_text(
        "from widget import Widget\ndef invoke():\n    obj = Widget()\n    obj.run()\n", encoding="utf-8")
    graph = SemanticCallGraph(tmp_path)
    stats = graph.index()
    edges = graph.calls("run")
    assert stats["resolved"] >= 1
    assert any(edge["target_path"] == "widget.py" and edge["resolution"] == "resolved" for edge in edges)
    graph.close()


def test_engineering_pipeline_waits_for_approval_and_runs_gates(tmp_path, monkeypatch):
    from codeagent.config import Settings
    import codeagent.engineering as engineering

    root = repo(tmp_path)

    class FakeClient:
        def __init__(self, base_url, api_key, model, timeout, **kwargs):
            self.model = model
            self.inspected = False
        async def complete(self, messages, tools):
            if self.model == "architect" and not self.inspected:
                self.inspected = True
                return {"role": "assistant", "tool_calls": [{"id": "inspect-1",
                    "type": "function", "function": {"name": "list_files", "arguments": "{}"}}]}
            if self.model == "architect":
                return {"content": "Change a.txt while preserving API."}
            if self.model == "developer":
                return {"content": chr(10).join(["diff --git a/a.txt b/a.txt", "--- a/a.txt", "+++ b/a.txt", "@@ -1 +1 @@", "-before", "+after"])}
            if self.model == "tester":
                return {"content": "TEST_VERDICT: PASS\\nObserved test command passed."}
            if self.model == "reviewer":
                return {"content": "VERDICT: APPROVE\\nPatch is minimal and tests passed."}
            return {"content": "No defect."}
        async def close(self):
            return None

    class FakeSandbox:
        def __init__(self, workspace, limits):
            self.workspace = workspace
        def run(self, command):
            assert command == "pytest -q"
            return "exit_code=0\\n2 passed"

    monkeypatch.setattr(engineering, "ChatClient", FakeClient)
    monkeypatch.setattr(engineering, "DockerSandbox", FakeSandbox)
    settings = Settings(workspace=root, allow_write=True, allow_shell=True,
        model="fallback", architect_model="architect", developer_model="developer",
        tester_model="tester", reviewer_model="reviewer", debugger_model="debugger")
    async def scenario():
        pipeline = engineering.EngineeringPipeline(settings)
        try:
            assert len({id(client) for client in pipeline.clients.values()}) == 5
            pending = await pipeline.run("Update a.txt", test_command="pytest -q")
            assert pending["phase"] == "awaiting_approval"
            assert (Path(pending["worktree_path"]) / "a.txt").read_text() == "before" + chr(10)
            result = await pipeline.resume(pending["id"], approve_patch=True)
            assert result["phase"] == "completed"
            assert result["final_status"] == "approved_and_tested"
            assert (Path(result["worktree_path"]) / "a.txt").read_text() == "after" + chr(10)
        finally:
            await pipeline.close()
    import asyncio
    asyncio.run(scenario())


def test_engineering_pipeline_debugger_repair_requires_second_approval(tmp_path, monkeypatch):
    from codeagent.config import Settings
    import codeagent.engineering as engineering
    root = repo(tmp_path)
    class FakeClient:
        counts = {"developer": 0, "tester": 0, "reviewer": 0}
        def __init__(self, base_url, api_key, model, timeout, **kwargs):
            self.model = model
        async def complete(self, messages, tools):
            if self.model == "architect":
                return {"content": "Keep the file contract unchanged."}
            if self.model == "developer":
                self.counts["developer"] += 1
                before, after = ("before", "middle") if self.counts["developer"] == 1 else ("middle", "after")
                return {"content": chr(10).join([
                    "diff --git a/a.txt b/a.txt", "--- a/a.txt", "+++ b/a.txt",
                    "@@ -1 +1 @@", f"-{before}", f"+{after}"])}
            if self.model == "tester":
                self.counts["tester"] += 1
                verdict = "FAIL" if self.counts["tester"] == 1 else "PASS"
                return {"content": f"TEST_VERDICT: {verdict}"}
            if self.model == "reviewer":
                self.counts["reviewer"] += 1
                verdict = "REVISE" if self.counts["reviewer"] == 1 else "APPROVE"
                return {"content": f"VERDICT: {verdict}"}
            return {"content": "Replace the failing behavior."}
        async def close(self):
            return None
    class FakeSandbox:
        runs = 0
        def __init__(self, workspace, limits):
            pass
        def run(self, command):
            type(self).runs += 1
            return "exit_code=1\\nfailed" if type(self).runs == 1 else "exit_code=0\\n1 passed"
    monkeypatch.setattr(engineering, "ChatClient", FakeClient)
    monkeypatch.setattr(engineering, "DockerSandbox", FakeSandbox)
    settings = Settings(workspace=root, allow_write=True, allow_shell=True,
        model="fallback", architect_model="architect", developer_model="developer",
        tester_model="tester", reviewer_model="reviewer", debugger_model="debugger")
    async def scenario():
        pipeline = engineering.EngineeringPipeline(settings)
        try:
            pending = await pipeline.run("Repair a.txt", test_command="pytest -q", max_iterations=2)
            first = await pipeline.resume(pending["id"], approve_patch=True)
            assert first["phase"] == "awaiting_approval"
            assert first["iteration"] == 1
            second = await pipeline.resume(pending["id"], approve_patch=True)
            assert second["phase"] == "completed"
            assert (Path(second["worktree_path"]) / "a.txt").read_text() == "after" + chr(10)
            assert FakeClient.counts["developer"] == 2
        finally:
            await pipeline.close()
    import asyncio
    asyncio.run(scenario())


def test_mcp_stdio_initialize_and_semantic_tools(tmp_path, monkeypatch):
    import json
    from io import StringIO
    import codeagent.mcp_server as server
    requests = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]
    output = StringIO()
    monkeypatch.setattr(server.sys, "stdin", StringIO(chr(10).join(requests) + chr(10)))
    monkeypatch.setattr(server.sys, "stdout", output)
    server.serve(tmp_path)
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[0]["result"]["serverInfo"]["name"] == "codeagent"
    names = {item["name"] for item in responses[1]["result"]["tools"]}
    assert {"find_semantic_calls", "create_task_worktree", "stage_patch", "start_engineering_task", "engineering_status"} <= names
    assert "write_file" not in names and "run_command" not in names


def test_evaluation_does_not_report_unmeasured_regressions_as_zero(tmp_path):
    engine = EvaluationEngine(tmp_path)
    engine.record(task="unmeasured", agent="reviewer", success=True, regressions=None)
    report = engine.report("reviewer")
    assert report["regression_rate"] is None
    assert report["measured_regression_runs"] == 0
    engine.close()


def test_lsp_resolver_falls_back_cleanly_without_language_server(tmp_path, monkeypatch):
    from codeagent.lsp import LSPResolver
    monkeypatch.delenv("CODEAGENT_LSP_PYTHON", raising=False)
    resolver = LSPResolver(tmp_path)
    assert resolver.resolve("python", tmp_path / "missing.py", 1, "target()") == []
    resolver.close()


def test_semantic_receiver_inference_supports_kotlin_and_cpp():
    from codeagent.semantic_graph import SemanticCallGraph
    inferred = SemanticCallGraph._receiver_types(chr(10).join([
        "val view: Widget = Widget()", "Widget* nativeView;", "var goView Widget"]))
    assert inferred["view"] == "Widget"
    assert inferred["nativeView"] == "Widget"
    assert inferred["goView"] == "Widget"


def test_role_profiles_route_to_distinct_llama_servers_and_generation_settings():
    from codeagent.config import Settings
    settings = Settings(
        base_url="http://127.0.0.1:8080/v1", model="fallback",
        architect_base_url="http://127.0.0.1:8081/v1", architect_model="qwen-architect",
        developer_base_url="http://127.0.0.1:8082/v1", developer_model="qwen-coder",
        developer_context_size=65536, developer_max_tokens=12000,
        reviewer_temperature=0.0, role_max_concurrency=2,
    )
    architect = settings.role_profile("architect")
    developer = settings.role_profile("developer")
    reviewer = settings.role_profile("reviewer")
    assert architect["base_url"] == "http://127.0.0.1:8081/v1"
    assert architect["model"] == "qwen-architect"
    assert developer["base_url"] == "http://127.0.0.1:8082/v1"
    assert developer["context_size"] == 65536
    assert developer["max_tokens"] == 12000
    assert reviewer["temperature"] == 0.0
    assert reviewer["base_url"] == settings.base_url
    assert all(settings.role_profile(role)["max_concurrency"] == 2
               for role in ("architect", "developer", "tester", "reviewer", "debugger"))


def test_chat_client_sends_role_generation_parameters(monkeypatch):
    import asyncio
    from codeagent.llm import ChatClient
    captured = {}
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    async def post(url, json):
        captured.update({"url": url, "payload": json})
        return Response()
    async def scenario():
        client = ChatClient("http://127.0.0.1:8080/v1", "local", "coder",
                            temperature=0.0, max_tokens=7000, context_size=32768)
        monkeypatch.setattr(client.client, "post", post)
        try:
            result = await client.complete([{"role": "user", "content": "hi"}], [])
            assert result["content"] == "ok"
        finally:
            await client.close()
    asyncio.run(scenario())
    assert captured["url"].endswith("/chat/completions")
    assert captured["payload"]["model"] == "coder"
    assert captured["payload"]["temperature"] == 0.0
    assert captured["payload"]["max_tokens"] == 7000
