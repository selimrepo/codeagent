"""Docker-backed execution boundary for untrusted repository commands."""
from __future__ import annotations
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from .safety import PolicyError, READ_ONLY_COMMANDS

@dataclass(frozen=True)
class SandboxLimits:
    memory: str = "2g"
    cpus: str = "2"
    pids: int = 128
    timeout: int = 300
    image: str = "codeagent-sandbox:py312"

class DockerSandbox:
    """Run one allowlisted argv in a disposable, constrained Docker container."""
    def __init__(self, workspace: Path, limits: SandboxLimits | None = None):
        self.workspace = workspace.expanduser().resolve()
        if not self.workspace.is_dir():
            raise ValueError(f"Workspace is not a directory: {self.workspace}")
        self.limits = limits or SandboxLimits()

    @staticmethod
    def _validate_command(command: str) -> list[str]:
        try:
            args = shlex.split(command, posix=True)
        except ValueError as exc:
            raise PolicyError(f"Invalid command syntax: {exc}") from exc
        if not args:
            raise PolicyError("Empty command")
        allowed = READ_ONLY_COMMANDS | {"npm", "npx", "node", "cargo", "rustc", "go", "make"}
        executable = Path(args[0]).name
        if executable not in allowed:
            raise PolicyError(f"Executable is not allowlisted: {executable}")
        if any("\x00" in arg for arg in args):
            raise PolicyError("NUL byte in command")
        return args

    def run(self, command: str, *, timeout: int | None = None) -> str:
        args = self._validate_command(command)
        limit = timeout or self.limits.timeout
        if limit < 1 or limit > 1800:
            raise ValueError("Timeout must be between 1 and 1800 seconds")
        uid = os.getuid() if hasattr(os, "getuid") and os.getuid() > 0 else 1000
        gid = os.getgid() if hasattr(os, "getgid") and os.getgid() > 0 else 1000
        docker = [
            "docker", "run", "--rm", "--init",
            "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
            "--pids-limit", str(self.limits.pids),
            "--memory", self.limits.memory, "--cpus", self.limits.cpus,
            "--user", f"{uid}:{gid}", "--env", "HOME=/tmp",
            "--tmpfs", f"/tmp:rw,noexec,nosuid,size=256m,uid={uid},gid={gid}",
            "--mount", f"type=bind,src={self.workspace},dst=/workspace",
            "--workdir", "/workspace", self.limits.image, *args,
        ]
        try:
            result = subprocess.run(docker, cwd=self.workspace, capture_output=True, text=True,
                                    timeout=limit, check=False, shell=False)
        except FileNotFoundError as exc:
            raise RuntimeError("Docker CLI not found. Install Docker Engine/Desktop and ensure it is on PATH.") from exc
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"Sandbox command exceeded {limit} seconds") from exc
        output = (result.stdout + "\n" + result.stderr).strip()
        return f"exit_code={result.returncode}\n{output[-30000:]}"
