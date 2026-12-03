"""Async OpenAI-compatible model transport."""
from typing import Any
import httpx

class ModelError(RuntimeError):
    pass

class ChatClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 120.0):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.client = httpx.AsyncClient(timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})
    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0.1}
        if tools:
            payload.update({"tools": tools, "tool_choice": "auto"})
        try:
            response = await self.client.post(self.url, json=payload)
            response.raise_for_status()
            return response.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ModelError(f"Model request failed: {exc}") from exc
    async def close(self) -> None:
        await self.client.aclose()
