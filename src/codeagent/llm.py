"""Async OpenAI-compatible model transport (llama.cpp server supported)."""
from __future__ import annotations

import asyncio
from typing import Any

import httpx


class ModelError(RuntimeError):
    pass


class ChatClient:
    def __init__(
        self, base_url: str, api_key: str, model: str, timeout: float = 120.0,
        *, temperature: float = 0.1, max_tokens: int = 4096, top_p: float = 0.95,
        semaphore: asyncio.Semaphore | None = None,
        global_semaphore: asyncio.Semaphore | None = None,
    ):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.top_p = top_p
        self.semaphore = semaphore
        self.global_semaphore = global_semaphore
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 15.0)),
            headers=headers,
        )

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model, "messages": messages,
            "temperature": self.temperature, "top_p": self.top_p,
            "max_tokens": self.max_tokens,
        }
        if tools:
            payload.update({"tools": tools, "tool_choice": "auto"})
        try:
            async def send() -> httpx.Response:
                if self.semaphore is None:
                    return await self.client.post(self.url, json=payload)
                async with self.semaphore:
                    return await self.client.post(self.url, json=payload)
            if self.global_semaphore is None:
                response = await send()
            else:
                async with self.global_semaphore:
                    response = await send()
            response.raise_for_status()
            data = response.json()
            choices = data.get("choices") or []
            if not choices or not isinstance(choices[0].get("message"), dict):
                raise ModelError("Model endpoint returned no chat completion message")
            return choices[0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ModelError(f"Model request failed for {self.model} at {self.url}: {exc}") from exc

    async def close(self) -> None:
        await self.client.aclose()
