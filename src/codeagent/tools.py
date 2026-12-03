"""Typed model-callable tool registry with Docker execution and code intelligence."""
import json
from pathlib import Path
from typing import Any, Callable
from .index import CodeIndex
from .memory import ProjectMemory
from .safety import PolicyError, resolve_workspace_path
from .sandbox import DockerSandbox, SandboxLimits

class Tool:
    def __init__(self, name: str, description: str, schema: dict[str, Any], handler: Callable[..., str]):
        self.name, self.description, self.schema, self.handler = name, description, schema, handler
    def openai_spec(self) -> dict[str, Any]:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.schema}}

class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._closers: list[Callable[[], None]] = []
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
    def close(self) -> None:
        for closer in reversed(self._closers):
            closer()
        self._closers.clear()

def build_registry(workspace: Path, *, allow_write: bool = False, allow_shell: bool = False,
                   max_file_bytes: int = 500_000, sandbox_image: str = "codeagent-sandbox:py312",
                   sandbox_memory: str = "2g", sandbox_cpus: str = "2", sandbox_timeout: int = 300) -> ToolRegistry:
    registry = ToolRegistry()
    obj = {"type": "object", "additionalProperties": False}
    sandbox = DockerSandbox(workspace, SandboxLimits(image=sandbox_image, memory=sandbox_memory, cpus=sandbox_cpus, timeout=sandbox_timeout))
    index = CodeIndex(workspace)
    memory = ProjectMemory(workspace)
    registry._closers.extend([index.close, memory.close])

    def list_files(path: str = ".") -> str:
        target = resolve_workspace_path(workspace, path)
        if not target.is_dir():
            raise ValueError(f"Not a directory: {path}")
        rows = [("/" if p.is_dir() else "") + p.name for p in sorted(target.iterdir(), key=lambda p:p.name.lower())
                if p.name not in {".git", ".venv", "venv", "node_modules", "__pycache__", ".codeagent"}]
        return "\n".join(rows[:500]) or "Empty directory."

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
            if not file.is_file() or any(p in {".git", ".venv", "venv", "node_modules", ".codeagent"} for p in file.parts):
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
            raise PolicyError("Writes disabled; operator must pass --allow-write.")
        target = resolve_workspace_path(workspace, path)
        if len(content.encode("utf-8")) > max_file_bytes:
            raise ValueError(f"Content exceeds {max_file_bytes} byte limit")
        if target.exists() and target.is_dir():
            raise ValueError("Cannot overwrite a directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        index.index()
        return f"Wrote {target.relative_to(workspace)}; workspace re-indexed."

    def run_command(command: str) -> str:
        if not allow_shell:
            raise PolicyError("Docker command execution disabled; operator must pass --allow-shell.")
        result = sandbox.run(command)
        memory.add("command", {"command": command, "result": result[:4000]})
        return result

    def index_repository() -> str:
        return json.dumps(index.index(), ensure_ascii=False)
    def search_code(query: str, limit: int = 20) -> str:
        try:
            return json.dumps(index.search(query, limit), ensure_ascii=False)
        except Exception as exc:
            return f"Search query rejected: {type(exc).__name__}: {exc}"
    def list_symbols(limit: int = 200) -> str:
        return json.dumps(index.symbols(limit), ensure_ascii=False)
    def remember(note: str) -> str:
        memory.add("agent_note", {"note": note[:4000]})
        return "Project note saved."
    def recall(limit: int = 20) -> str:
        return json.dumps(memory.recent(limit), ensure_ascii=False)

    registry.register(Tool("list_files", "List workspace entries.", {**obj, "properties": {"path": {"type": "string", "default": "."}}}, list_files))
    registry.register(Tool("read_file", "Read a UTF-8 workspace file.", {**obj, "properties": {"path": {"type": "string"}}, "required": ["path"]}, read_file))
    registry.register(Tool("search_text", "Search workspace text.", {**obj, "properties": {"query": {"type": "string"}, "path": {"type": "string", "default": "."}}, "required": ["query"]}, search_text))
    registry.register(Tool("write_file", "Create or replace a workspace file; requires --allow-write.", {**obj, "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}, write_file))
    registry.register(Tool("run_command", "Run a command in a hardened Docker container; requires --allow-shell.", {**obj, "properties": {"command": {"type": "string"}}, "required": ["command"]}, run_command))
    registry.register(Tool("index_repository", "Incrementally index source files and Python symbols.", {**obj, "properties": {}}, index_repository))
    registry.register(Tool("search_code", "Search indexed code with SQLite FTS5.", {**obj, "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 20}}, "required": ["query"]}, search_code))
    registry.register(Tool("list_symbols", "List indexed Python classes and functions.", {**obj, "properties": {"limit": {"type": "integer", "default": 200}}}, list_symbols))
    registry.register(Tool("remember", "Persist an architectural decision or project fact.", {**obj, "properties": {"note": {"type": "string"}}, "required": ["note"]}, remember))
    registry.register(Tool("recall", "Retrieve recent project memory.", {**obj, "properties": {"limit": {"type": "integer", "default": 20}}}, recall))
    return registry
