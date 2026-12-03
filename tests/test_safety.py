from pathlib import Path
import pytest
from codeagent.safety import PolicyError, resolve_workspace_path, run_command

def test_rejects_path_escape(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        resolve_workspace_path(tmp_path, "../outside")

def test_allows_child_path(tmp_path: Path) -> None:
    assert resolve_workspace_path(tmp_path, "src/a.py") == tmp_path / "src" / "a.py"

def test_shell_disabled(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        run_command(tmp_path, "pytest", allow_shell=False)

def test_rejects_chaining(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        run_command(tmp_path, "pytest && whoami", allow_shell=True)

def test_rejects_unapproved_executable(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        run_command(tmp_path, "rm -rf .", allow_shell=True)
