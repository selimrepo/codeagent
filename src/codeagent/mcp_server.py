"""MCP stdio server exposing guarded code intelligence, worktrees and patch staging."""
from __future__ import annotations
import asyncio
import json
import sys
from pathlib import Path
from .config import Settings
from .tools import Tool, build_registry
from .tree_index import TreeSitterIndex
from .semantic_graph import SemanticCallGraph
from .worktrees import WorktreeManager
from .patch_engine import PatchEngine

PROTOCOL = "2024-11-05"


def serve(workspace: Path | None = None, allow_write: bool = False, allow_shell: bool = False) -> None:
    settings = Settings(workspace=workspace or Path.cwd(), allow_write=allow_write, allow_shell=allow_shell)
    root = settings.resolved_workspace()
    registry = build_registry(root, allow_write=False, allow_shell=False,
        max_file_bytes=settings.max_file_bytes, sandbox_image=settings.sandbox_image,
        sandbox_memory=settings.sandbox_memory, sandbox_cpus=settings.sandbox_cpus,
        sandbox_timeout=settings.sandbox_timeout)
    graph = TreeSitterIndex(root)
    semantic = SemanticCallGraph(root)
    worktrees = WorktreeManager(root)
    patches = PatchEngine(root)
    registry._closers.extend([graph.close, semantic.close])

    obj = {"type": "object", "additionalProperties": False}
    registry.register(Tool("find_symbols", "Find Tree-sitter declarations across supported languages.",
        {**obj, "properties": {"query": {"type": "string", "default": ""}, "limit": {"type": "integer", "default": 200}}},
        lambda query="", limit=200: json.dumps(graph.symbols(query, limit), ensure_ascii=False)))
    registry.register(Tool("find_calls", "Find syntactic call edges.",
        {**obj, "properties": {"symbol": {"type": "string", "default": ""}, "limit": {"type": "integer", "default": 500}}},
        lambda symbol="", limit=500: json.dumps(graph.calls(symbol, limit), ensure_ascii=False)))
    registry.register(Tool("find_semantic_calls", "Find cross-file resolved, ambiguous and unresolved call edges with confidence.",
        {**obj, "properties": {"symbol": {"type": "string", "default": ""}, "limit": {"type": "integer", "default": 1000}}},
        lambda symbol="", limit=1000: (semantic.index(), json.dumps(semantic.calls(symbol, limit), ensure_ascii=False))[1]))
    registry.register(Tool("find_semantic_symbols", "Find indexed declarations across supported languages.",
        {**obj, "properties": {"query": {"type": "string", "default": ""}, "limit": {"type": "integer", "default": 500}}},
        lambda query="", limit=500: (semantic.index(), json.dumps(semantic.symbols(query, limit), ensure_ascii=False))[1]))
    registry.register(Tool("create_task_worktree", "Create an isolated Git worktree for an engineering task.",
        {**obj, "properties": {"task": {"type": "string"}}, "required": ["task"]},
        lambda task: json.dumps(worktrees.create(task), ensure_ascii=False)))
    registry.register(Tool("list_task_worktrees", "List CodeAgent task worktrees.",
        {**obj, "properties": {}}, lambda: json.dumps(worktrees.list(), ensure_ascii=False)))
    registry.register(Tool("checkpoint_task_worktree", "Commit a checkpoint in a task worktree.",
        {**obj, "properties": {"task_id": {"type": "string"}, "message": {"type": "string", "default": "CodeAgent checkpoint"}}, "required": ["task_id"]},
        lambda task_id, message="CodeAgent checkpoint": json.dumps(worktrees.checkpoint(task_id, message), ensure_ascii=False)))
    registry.register(Tool("rollback_task_worktree", "Reset a task worktree to a recorded checkpoint.",
        {**obj, "properties": {"task_id": {"type": "string"}, "checkpoint": {"type": "integer", "default": -1}}, "required": ["task_id"]},
        lambda task_id, checkpoint=-1: json.dumps(worktrees.rollback(task_id, checkpoint), ensure_ascii=False)))
    registry.register(Tool("stage_patch", "Validate and stage a unified diff for human preview; never applies it.",
        {**obj, "properties": {"diff": {"type": "string"}}, "required": ["diff"]},
        lambda diff: json.dumps(patches.stage(diff), ensure_ascii=False)))
    registry.register(Tool("preview_patch", "Read a staged patch preview.",
        {**obj, "properties": {"patch_id": {"type": "string"}}, "required": ["patch_id"]},
        lambda patch_id: json.dumps(patches.preview(patch_id), ensure_ascii=False)))

    def start_engineering_task(task: str, test_command: str = "") -> str:
        from .engineering import EngineeringPipeline
        async def execute():
            pipeline = EngineeringPipeline(settings)
            try:
                result = await pipeline.run(task, test_command=test_command)
                return json.dumps(result, ensure_ascii=False)
            finally:
                await pipeline.close()
        return asyncio.run(execute())

    def engineering_status(run_id: str) -> str:
        from .engineering import EngineeringPipeline
        async def execute():
            pipeline = EngineeringPipeline(settings)
            try:
                return json.dumps(pipeline.status(run_id), ensure_ascii=False)
            finally:
                await pipeline.close()
        return asyncio.run(execute())

    registry.register(Tool("start_engineering_task",
        "Start the five-role engineering lifecycle. It creates a worktree and stages a patch but never applies it; a human must approve through the CLI.",
        {**obj, "properties": {"task": {"type": "string"}, "test_command": {"type": "string", "default": ""}}, "required": ["task"]},
        start_engineering_task))
    registry.register(Tool("engineering_status", "Inspect a persisted engineering run, staged patch preview and role states.",
        {**obj, "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
        engineering_status))

    from .ide_control import IDEControlClient
    ide_client = IDEControlClient()
    def ide_health(ide: str) -> str:
        return json.dumps(asyncio.run(ide_client.health(ide)), ensure_ascii=False)
    def ide_command(ide: str, command: str, arguments: dict | None = None) -> str:
        return json.dumps(asyncio.run(ide_client.execute(ide, command, arguments or {}, allow_mutations=settings.allow_write)), ensure_ascii=False)
    registry.register(Tool("ide_health", "Check whether a local VS Code, JetBrains/Android Studio or Unity Editor adapter is connected and report its advertised capabilities.",
        {**obj, "properties": {"ide": {"type": "string", "enum": ["unity", "vscode", "jetbrains"]}}, "required": ["ide"]},
        ide_health))
    registry.register(Tool("ide_command", "Execute one allowlisted command through an authenticated loopback IDE adapter. Mutating Unity commands require one-shot approval inside the Unity Editor.",
        {**obj, "properties": {"ide": {"type": "string", "enum": ["unity", "vscode", "jetbrains"]}, "command": {"type": "string"}, "arguments": {"type": "object", "default": {}}}, "required": ["ide", "command"]},
        ide_command))

    tools = []
    for spec in registry.specs():
        fn = spec["function"]
        if fn["name"] in {"write_file", "run_command"}:
            continue
        tools.append({"name": fn["name"], "description": fn["description"], "inputSchema": fn["parameters"]})

    def send(message: dict) -> None:
        sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    try:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
                method, request_id = msg.get("method"), msg.get("id")
                if method == "notifications/initialized":
                    continue
                if method == "initialize":
                    send({"jsonrpc": "2.0", "id": request_id, "result": {
                        "protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "codeagent", "version": "0.4.0"}}})
                elif method == "ping":
                    send({"jsonrpc": "2.0", "id": request_id, "result": {}})
                elif method == "tools/list":
                    send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}})
                elif method == "tools/call":
                    params = msg.get("params", {})
                    try:
                        name = params.get("name", "")
                        if name in {"write_file", "run_command"}:
                            raise PermissionError("MCP source writes and commands are disabled; use the staged patch and explicit CLI approval workflow.")
                        output = registry.execute(name, json.dumps(params.get("arguments", {})))
                        result = {"content": [{"type": "text", "text": output}], "isError": False}
                    except Exception as exc:
                        result = {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}
                    send({"jsonrpc": "2.0", "id": request_id, "result": result})
                elif request_id is not None:
                    send({"jsonrpc": "2.0", "id": request_id,
                          "error": {"code": -32601, "message": "Method not found"}})
            except Exception as exc:
                send({"jsonrpc": "2.0", "id": None,
                      "error": {"code": -32700, "message": str(exc)[:500]}})
    finally:
        registry.close()
