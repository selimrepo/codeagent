"""Validated runtime configuration."""
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CODEAGENT_", env_file=".env", extra="ignore")
    base_url: str = "http://127.0.0.1:8080/v1"
    api_key: str = "local"
    model: str = "local-model"
    architect_model: str = ""
    developer_model: str = ""
    tester_model: str = ""
    reviewer_model: str = ""
    debugger_model: str = ""
    workspace: Path = Field(default_factory=Path.cwd)
    max_steps: int = Field(default=20, ge=1, le=80)
    request_timeout: float = Field(default=180.0, gt=0, le=600)
    allow_write: bool = False
    allow_shell: bool = False
    sandbox_image: str = "codeagent-sandbox:py312"
    sandbox_memory: str = "2g"
    sandbox_cpus: str = "2"
    sandbox_timeout: int = Field(default=300, ge=1, le=1800)
    max_file_bytes: int = Field(default=500_000, ge=1024, le=2_000_000)

    def resolved_workspace(self) -> Path:
        path = self.workspace.expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f"Workspace is not a directory: {path}")
        return path
