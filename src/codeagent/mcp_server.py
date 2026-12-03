"""Minimal MCP stdio server exposing guarded workspace tools to IDE clients."""
from __future__ import annotations
import json, sys
from pathlib import Path
from .config import Settings
from .tools import build_registry

PROTOCOL="2024-11-05"

def serve(workspace: Path | None=None, allow_write: bool=False, allow_shell: bool=False) -> None:
    settings=Settings(workspace=workspace or Path.cwd(),allow_write=allow_write,allow_shell=allow_shell)
    registry=build_registry(settings.resolved_workspace(),allow_write=allow_write,allow_shell=allow_shell,
      max_file_bytes=settings.max_file_bytes,sandbox_image=settings.sandbox_image,
      sandbox_memory=settings.sandbox_memory,sandbox_cpus=settings.sandbox_cpus,sandbox_timeout=settings.sandbox_timeout)
    tools=[]
    for spec in registry.specs():
        fn=spec["function"]; tools.append({"name":fn["name"],"description":fn["description"],"inputSchema":fn["parameters"]})
    def send(message: dict) -> None:
        sys.stdout.write(json.dumps(message,separators=(",",":"))+"\n"); sys.stdout.flush()
    try:
        for line in sys.stdin:
            try:
                msg=json.loads(line); method=msg.get("method"); rid=msg.get("id")
                if method=="notifications/initialized": continue
                if method=="initialize":
                    send({"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":PROTOCOL,
                      "capabilities":{"tools":{"listChanged":False}},"serverInfo":{"name":"codeagent","version":"0.3.0"}}})
                elif method=="ping": send({"jsonrpc":"2.0","id":rid,"result":{}})
                elif method=="tools/list": send({"jsonrpc":"2.0","id":rid,"result":{"tools":tools}})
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
    finally: registry.close()
