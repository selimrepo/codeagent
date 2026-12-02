import json
from pathlib import Path
import pytest
from codeagent.safety import PolicyError
from codeagent.tools import Tool, ToolRegistry, build_registry

def test_duplicate_tool_rejected() -> None:
    registry = ToolRegistry()
    tool = Tool("x", "x", {"type": "object", "properties": {}}, lambda: "ok")
    registry.register(tool)
    with pytest.raises(ValueError):
        registry.register(tool)

def test_unknown_arguments_rejected() -> None:
    registry = ToolRegistry()
    registry.register(Tool("echo", "echo", {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}, lambda value: value))
    with pytest.raises(PolicyError):
        registry.execute("echo", json.dumps({"value": "ok", "extra": "bad"}))

def test_write_requires_opt_in(tmp_path: Path) -> None:
    registry = build_registry(tmp_path)
    with pytest.raises(PolicyError):
        registry.execute("write_file", json.dumps({"path": "a.txt", "content": "a"}))

def test_write_and_read(tmp_path: Path) -> None:
    registry = build_registry(tmp_path, allow_write=True)
    registry.execute("write_file", json.dumps({"path": "nested/a.txt", "content": "hello"}))
    assert registry.execute("read_file", json.dumps({"path": "nested/a.txt"})) == "hello"
