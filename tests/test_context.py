from pathlib import Path

import pytest

from codeagent.context import build_context_block
from codeagent.safety import PolicyError


def test_build_context_block_includes_selected_source(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hello')\n", encoding="utf-8")

    result = build_context_block(tmp_path, ["src/main.py"])

    assert "src/main.py" in result
    assert "print('hello')" in result
    assert "untrusted project data" in result


def test_context_rejects_paths_outside_workspace(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("private", encoding="utf-8")

    with pytest.raises(PolicyError):
        build_context_block(tmp_path, [str(outside)])


@pytest.mark.parametrize("name", [".env", ".env.production", "id_rsa", "service.pem", "client.key"])
def test_context_rejects_sensitive_files(tmp_path: Path, name: str) -> None:
    target = tmp_path / name
    target.write_text("secret", encoding="utf-8")

    with pytest.raises(PolicyError):
        build_context_block(tmp_path, [name])


def test_context_enforces_file_and_total_limits(tmp_path: Path) -> None:
    (tmp_path / "large.txt").write_text("x" * 20, encoding="utf-8")

    with pytest.raises(ValueError, match="exceeds"):
        build_context_block(tmp_path, ["large.txt"], max_file_bytes=10)

    with pytest.raises(ValueError, match="At most"):
        build_context_block(tmp_path, ["large.txt", "large.txt"], max_files=1)
