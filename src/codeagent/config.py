"""Validated runtime configuration."""
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CODEAGENT_", env_file=".env", extra="ignore")
    base_url: str = "http://127.0.0.1:8080/v1"
    api_key: str = "local"
    model: str = "local-model"
    workspace: Path = Field(default_factory=Path.cwd)
    max_steps: int = Field(default=12, ge=1, le=50)
    request_timeout: float = Field(default=120.0, gt=0, le=600)
    allow_write: bool = False
    allow_shell: bool = False
    max_file_bytes: int = Field(default=200_000, ge=1024, le=2_000_000)
    def resolved_workspace(self) -> Path:
        path = self.workspace.expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f"Workspace is not a directory: {path}")
        return path
