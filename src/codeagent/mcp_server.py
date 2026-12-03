"""MCP stdio server exposing guarded code intelligence, patch staging and worktree tools."""
from __future__ import annotations
import json
import sys
from pathlib import Path
from .config import Settings
from .tools import Tool, build_registry
from .tree_index import TreeSitterIndex\nfrom .semantic_graph import SemanticCallGraph
from .worktrees import WorktreeManager
from .patch_engine import PatchEngine

PROTOCOL="2024-11-05"

def serve(workspace: Path | None=None,allow_write: bool=False,allow_shell: bool=False) -> None:
    settings=Settings(workspace=workspace or Path.cwd(),allow_write=allow_write,allow_shell=allow_shell)
    root=settings.resolved_workspace()
    registry=build_registry(root,allow_write=allow_write,allow_shell=allow_shell,
      max_file_bytes=settings.max_file_bytes,sandbox_image=settings.sandbox_image,
      sandbox_memory=settings.sandbox_memory,sandbox_cpus=settings.sandbox_cpus,sandbox_timeout=settings.sandbox_timeout)
    graph=TreeSitterIndex(root)
    worktrees=WorktreeManager(root)
    patches=PatchEngine(root)
    registry._closers.extend([graph.close, semantic.close])

    obj={"type":"object","additionalProperties":False}
    registry.register(Tool("find_symbols","Find Tree-sitter symbols by name across supported languages.",
      {**obj,"properties":{"query":{"type":"string","default":""},"limit":{"type":"integer","default":200}}}, 
      lambda query="",limit=200: json.dumps(graph.symbols(query,limit),ensure_ascii=False)))
    registry.register(Tool("find_calls","Find syntactic call edges by caller or callee name.",
      {**obj,"properties":{"symbol":{"type":"string","default":""},"limit":{"type":"integer","default":500}}},
      lambda symbol="",limit=500: json.dumps(graph.calls(symbol,limit),ensure_ascii=False)))
    registry.register(Tool("create_task_worktree","Create a separate Git branch and worktree for an engineering task.",
      {**obj,"properties":{"task":{"type":"string"}},"required":["task"]},
      lambda task: json.dumps(worktrees.create(task),ensure_ascii=False)))
    registry.register(Tool("list_task_worktrees","List CodeAgent task worktrees.",
      {**obj,"properties":{}},lambda: json.dumps(worktrees.list(),ensure_ascii=False)))
    registry.register(Tool("checkpoint_task_worktree","Commit a checkpoint in a task worktree.",
      {**obj,"properties":{"task_id":{"type":"string"},"message":{"type":"string","default":"CodeAgent checkpoint"}},"required":["task_id"]},
      lambda task_id,message="CodeAgent checkpoint": json.dumps(worktrees.checkpoint(task_id,message),ensure_ascii=False)))
    registry.register(Tool("rollback_task_worktree","Hard-reset a task worktree to one of its recorded checkpoints.",
      {**obj,"properties":{"task_id":{"type":"string"},"checkpoint":{"type":"integer","default":-1}},"required":["task_id"]},
      lambda task_id,checkpoint=-1: json.dumps(worktrees.rollback(task_id,checkpoint),ensure_ascii=False)))
    registry.register(Tool("stage_patch","Validate and stage a unified diff for human preview; this tool never applies it.",
      {**obj,"properties":{"diff":{"type":"string"}},"required":["diff"]},
      lambda diff: json.dumps(patches.stage(diff),ensure_ascii=False)))
    registry.register(Tool("preview_patch","Read the preview and metadata for a staged patch.",
      {**obj,"properties":{"patch_id":{"type":"string"}},"required":["patch_id"]},
      lambda patch_id: json.dumps(patches.preview(patch_id),ensure_ascii=False)))

    registry.register(Tool("find_semantic_calls","Find cross-file statically resolved, ambiguous and unresolved call edges.",
      {**obj,"properties":{"symbol":{"type":"string","default":""},"limit":{"type":"integer","default":1000}}},
      lambda symbol="",limit=1000: (semantic.index(),json.dumps(semantic.calls(symbol,limit),ensure_ascii=False))[1]))
    registry.register(Tool("find_semantic_symbols","Find declarations indexed across supported languages.",
      {**obj,"properties":{"query":{"type":"string","default":""},"limit":{"type":"integer","default":500}}},
      lambda query="",limit=500: (semantic.index(),json.dumps(semantic.symbols(query,limit),ensure_ascii=False))[1]))

    tools=[]
    for spec in registry.specs():
        fn=spec["function"]
        tools.append({"name":fn["name"],"description":fn["description"],"inputSchema":fn["parameters"]})
    def send(message: dict) -> None:
        sys.stdout.write(json.dumps(message,separators=(",",":"))+"\\n")
        sys.stdout.flush()
    try:
        for line in sys.stdin:
            try:
                msg=json.loads(line); method=msg.get("method"); rid=msg.get("id")
                if method=="notifications/initialized": continue
                if method=="initialize":
                    send({"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":PROTOCOL,
                      "capabilities":{"tools":{"listChanged":False}},"serverInfo":{"name":"codeagent","version":"0.3.0"}}})
                elif method=="ping":
                    send({"jsonrpc":"2.0","id":rid,"result":{}})
                elif method=="tools/list":
                    send({"jsonrpc":"2.0","id":rid,"result":{"tools":tools}})
                elif method=="tools/call":
                    params=msg.get("params",{}); name=params.get("name",""); args=params.get("arguments",{})
                    try:
                        output=registry.execute(name,json.dumps(args))
                        result={"content":[{"type":"text","text":output}],"isError":False}
                    except Exception as exc:
                        result={"content":[{"type":"text","text":f"{type(exc).__name__}: {exc}"}],"isError":True}
                    send({"jsonrpc":"2.0","id":rid,"result":result})
                elif rid is not None:
                    send({"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"Method not found"}})
            except Exception as exc:
                send({"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":str(exc)[:500]}})
    finally:
        registry.close()
