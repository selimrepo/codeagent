"""Per-role OpenAI-compatible model profiles and endpoint diagnostics."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import Settings


@dataclass(frozen=True)
class ModelProfile:
    role: str
    base_url: str
    model: str
    api_key: str
    timeout: float
    temperature: float
    max_tokens: int
    top_p: float
    max_parallel_requests: int

    @property
    def chat_url(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"

    @property
    def models_url(self) -> str:
        return self.base_url.rstrip("/") + "/models"

    def public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("api_key", None)
        data["api_key_configured"] = bool(self.api_key)
        data["chat_url"] = self.chat_url
        return data

    def validate(self) -> None:
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid base URL for {self.role}: {self.base_url}")
        if not self.model.strip():
            raise ValueError(f"Model name is empty for role {self.role}")
        if not 0 <= self.temperature <= 2:
            raise ValueError(f"Temperature out of range for role {self.role}")
        if not 1 <= self.max_tokens <= 262144:
            raise ValueError(f"max_tokens out of range for role {self.role}")


def profile_for(settings: Settings, role: str) -> ModelProfile:
    if role not in {"architect", "developer", "tester", "reviewer", "debugger"}:
        raise ValueError(f"Unknown agent role: {role}")
    get = lambda suffix, default: getattr(settings, f"{role}_{suffix}", default)
    profile = ModelProfile(
        role=role,
        base_url=get("base_url", "") or settings.base_url,
        model=get("model", "") or settings.model,
        api_key=get("api_key", "") or settings.api_key,
        timeout=get("timeout", 0.0) or settings.request_timeout,
        temperature=get("temperature", -1.0) if get("temperature", -1.0) >= 0 else settings.temperature,
        max_tokens=get("max_tokens", 0) or settings.max_tokens,
        top_p=get("top_p", 0.0) or settings.top_p,
        max_parallel_requests=settings.endpoint_max_parallel_requests,
    )
    profile.validate()
    return profile


async def probe_profile(profile: ModelProfile) -> dict[str, Any]:
    """Probe llama.cpp/OpenAI-compatible /models without exposing credentials."""
    headers = {"Authorization": f"Bearer {profile.api_key}"} if profile.api_key else {}
    started = asyncio.get_running_loop().time()
    try:
        async with httpx.AsyncClient(timeout=min(profile.timeout, 15.0), headers=headers) as client:
            response = await client.get(profile.models_url)
            elapsed = asyncio.get_running_loop().time() - started
            response.raise_for_status()
            payload = response.json()
            models = [
                item.get("id", "") for item in payload.get("data", [])
                if isinstance(item, dict) and item.get("id")
            ]
            return {
                "role": profile.role, "ok": True, "status_code": response.status_code,
                "latency_ms": round(elapsed * 1000, 1), "configured_model": profile.model,
                "available_models": models, "model_visible": not models or profile.model in models,
                "endpoint": profile.models_url,
            }
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        return {
            "role": profile.role, "ok": False, "configured_model": profile.model,
            "endpoint": profile.models_url, "error": f"{type(exc).__name__}: {exc}",
        }


async def probe_all(settings: Settings) -> list[dict[str, Any]]:
    profiles = [profile_for(settings, role) for role in
                ("architect", "developer", "tester", "reviewer", "debugger")]
    return await asyncio.gather(*(probe_profile(profile) for profile in profiles))
