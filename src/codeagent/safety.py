"""Workspace containment and command execution policy."""
from pathlib import Path
import shlex
import subprocess

READ_ONLY_COMMANDS = {"git", "pytest", "python", "python3", "ruff", "mypy"}
BLOCKED_TOKENS = {";", "&&", "||", "|", ">", ">>", "<", "`", "$("}

class PolicyError(RuntimeError):
    """Raised when an operation violates local safety policy."""

def resolve_workspace_path(workspace: Path, relative: str) -> Path:
    root = workspace.resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise PolicyError(f"Path escapes workspace: {relative}")
    return candidate

def run_command(workspace: Path, command: str, *, allow_shell: bool, timeout: int = 120) -> str:
    if not allow_shell:
        raise PolicyError("Command execution disabled; opt in with --allow-shell.")
    if any(token in command for token in BLOCKED_TOKENS):
        raise PolicyError("Shell operators and command chaining are forbidden.")
    try:
        args = shlex.split(command, posix=True)
    except ValueError as exc:
        raise PolicyError(f"Invalid command syntax: {exc}") from exc
    if not args or Path(args[0]).name not in READ_ONLY_COMMANDS:
        raise PolicyError(f"Executable is not allowlisted: {args[0] if args else ''}")
    result = subprocess.run(args, cwd=workspace, capture_output=True, text=True, timeout=timeout, check=False)
    output = (result.stdout + "\n" + result.stderr).strip()
    return f"exit_code={result.returncode}\n{output[-20000:]}"
