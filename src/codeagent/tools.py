"""Typed model-callable tool registry."""
import json
from pathlib import Path
from typing import Any, Callable
from .safety import PolicyError, resolve_workspace_path, run_command

class Tool:
    def __init__(self, name: str, description: str, schema: dict[str, Any], handler: Callable[..., str]):
        self.name, self.description, self.schema, self.handler = name, description, schema, handler
    def openai_spec(self) -> dict[str, Any]:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.schema}}

class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self._tools[tool.name] = tool
    def specs(self) -> list[dict[str, Any]]:
        return [tool.openai_spec() for tool in self._tools.values()]
    def execute(self, name: str, raw_arguments: str) -> str:
        tool = self._tools.get(name)
        if tool is None:
            raise PolicyError(f"Unknown tool: {name}")
        try:
            args = json.loads(raw_arguments or "{}")
        except json.JSONDecodeError as exc:
            raise PolicyError(f"Invalid JSON arguments: {exc}") from exc
        if not isinstance(args, dict):
            raise PolicyError("Arguments must be a JSON object")
        props = tool.schema.get("properties", {})
        if set(args) - set(props):
            raise PolicyError("Unexpected tool argument")
        missing = set(tool.schema.get("required", [])) - set(args)
        if missing:
            raise PolicyError(f"Missing arguments: {sorted(missing)}")
        return tool.handler(**args)

def build_registry(workspace: Path, *, allow_write: bool = False, allow_shell: bool = False, max_file_bytes: int = 200_000) -> ToolRegistry:
    registry = ToolRegistry()
    obj = {"type": "object", "additionalProperties": False}
    def list_files(path: str = ".") -> str:
        target = resolve_workspace_path(workspace, path)
        if not target.is_dir():
            raise ValueError(f"Not a directory: {path}")
        return "\n".join(("/" if p.is_dir() else "") + p.name for p in sorted(target.iterdir()) if p.name not in {".git", ".venv", "node_modules", "__pycache__"})[:12000]
    def read_file(path: str) -> str:
        target = resolve_workspace_path(workspace, path)
        if not target.is_file():
            raise ValueError(f"Not a file: {path}")
        if target.stat().st_size > max_file_bytes:
            raise ValueError(f"File exceeds {max_file_bytes} byte limit")
        return target.read_text(encoding="utf-8", errors="replace")
    def search_text(query: str, path: str = ".") -> str:
        root = resolve_workspace_path(workspace, path)
        candidates = [root] if root.is_file() else root.rglob("*")
        hits = []
        for file in candidates:
            if not file.is_file() or any(p in {".git", ".venv", "node_modules"} for p in file.parts):
                continue
            try:
                if file.stat().st_size > max_file_bytes:
                    continue
                for n, line in enumerate(file.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if query.casefold() in line.casefold():
                        hits.append(f"{file.relative_to(workspace)}:{n}: {line[:300]}")
                        if len(hits) >= 100:
                            return "\n".join(hits)
            except OSError:
                continue
        return "\n".join(hits) or "No matches."
    def write_file(path: str, content: str) -> str:
        if not allow_write:
            raise PolicyError("Writes disabled; opt in with --allow-write.")
        target = resolve_workspace_path(workspace, path)
        if len(content.encode("utf-8")) > max_file_bytes:
            raise ValueError(f"Content exceeds {max_file_bytes} byte limit")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Wrote {target.relative_to(workspace)} ({target.stat().st_size} bytes)"
    def command(command: str) -> str:
        return run_command(workspace, command, allow_shell=allow_shell)
    registry.register(Tool("list_files", "List workspace entries.", {**obj, "properties": {"path": {"type": "string", "default": "."}}}, list_files))
    registry.register(Tool("read_file", "Read a UTF-8 workspace file.", {**obj, "properties": {"path": {"type": "string"}}, "required": ["path"]}, read_file))
    registry.register(Tool("search_text", "Search workspace text.", {**obj, "properties": {"query": {"type": "string"}, "path": {"type": "string", "default": "."}}, "required": ["query"]}, search_text))
    registry.register(Tool("write_file", "Write a workspace file; requires --allow-write.", {**obj, "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}, write_file))
    registry.register(Tool("run_command", "Run allowlisted command; requires --allow-shell.", {**obj, "properties": {"command": {"type": "string"}}, "required": ["command"]}, command))
    return registry
