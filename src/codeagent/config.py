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
    architect_base_url: str = ""
    developer_base_url: str = ""
    tester_base_url: str = ""
    reviewer_base_url: str = ""
    debugger_base_url: str = ""
    architect_api_key: str = ""
    developer_api_key: str = ""
    tester_api_key: str = ""
    reviewer_api_key: str = ""
    debugger_api_key: str = ""
    architect_context_size: int = Field(default=16384, ge=2048, le=262144)
    developer_context_size: int = Field(default=32768, ge=2048, le=262144)
    tester_context_size: int = Field(default=16384, ge=2048, le=262144)
    reviewer_context_size: int = Field(default=16384, ge=2048, le=262144)
    debugger_context_size: int = Field(default=16384, ge=2048, le=262144)
    architect_max_tokens: int = Field(default=4096, ge=128, le=32768)
    developer_max_tokens: int = Field(default=8192, ge=128, le=32768)
    tester_max_tokens: int = Field(default=4096, ge=128, le=32768)
    reviewer_max_tokens: int = Field(default=4096, ge=128, le=32768)
    debugger_max_tokens: int = Field(default=4096, ge=128, le=32768)
    architect_temperature: float = Field(default=0.1, ge=0, le=2)
    developer_temperature: float = Field(default=0.1, ge=0, le=2)
    tester_temperature: float = Field(default=0.0, ge=0, le=2)
    reviewer_temperature: float = Field(default=0.0, ge=0, le=2)
    debugger_temperature: float = Field(default=0.1, ge=0, le=2)
    role_max_concurrency: int = Field(default=1, ge=1, le=8)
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

    def role_profile(self, role: str) -> dict:
        if role not in {"architect", "developer", "tester", "reviewer", "debugger"}:
            raise ValueError(f"Unknown engineering role: {role}")
        return {
            "base_url": getattr(self, f"{role}_base_url") or self.base_url,
            "api_key": getattr(self, f"{role}_api_key") or self.api_key,
            "model": getattr(self, f"{role}_model") or self.model,
            "context_size": getattr(self, f"{role}_context_size"),
            "max_tokens": getattr(self, f"{role}_max_tokens"),
            "temperature": getattr(self, f"{role}_temperature"),
            "max_concurrency": self.role_max_concurrency,
            "timeout": self.request_timeout,
        }

    def resolved_workspace(self) -> Path:
        path = self.workspace.expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f"Workspace is not a directory: {path}")
        return path
