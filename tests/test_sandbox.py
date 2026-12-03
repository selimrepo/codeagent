from pathlib import Path
import pytest
from codeagent.safety import PolicyError
from codeagent.sandbox import DockerSandbox

def test_sandbox_allows_python_command(tmp_path: Path) -> None:
    sandbox = DockerSandbox(tmp_path)
    assert sandbox._validate_command("python -m pytest -q") == ["python", "-m", "pytest", "-q"]

@pytest.mark.parametrize("command", ["", "bash -c whoami", "sh -c id", "rm -rf ."])
def test_sandbox_rejects_unapproved_executable(tmp_path: Path, command: str) -> None:
    with pytest.raises(PolicyError):
        DockerSandbox(tmp_path)._validate_command(command)

def test_sandbox_rejects_unclosed_quotes(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        DockerSandbox(tmp_path)._validate_command("python 'unterminated")
