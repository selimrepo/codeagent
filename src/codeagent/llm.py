"""Async OpenAI-compatible transport for llama.cpp and compatible servers."""
from typing import Any
import asyncio
import httpx

class ModelError(RuntimeError):
    pass

class ChatClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 120.0,
                 *, temperature: float = 0.1, max_tokens: int = 4096,
                 context_size: int = 16384, max_concurrency: int = 1):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.context_size = context_size
        self._slots = asyncio.Semaphore(max_concurrency)
        self.client = httpx.AsyncClient(timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model, "messages": messages,
            "temperature": self.temperature, "max_tokens": self.max_tokens,
        }
        if tools:
            payload.update({"tools": tools, "tool_choice": "auto"})
        try:
            async with self._slots:
                response = await self.client.post(self.url, json=payload)
                response.raise_for_status()
                data = response.json()
                choices = data.get("choices") or []
                if not choices or not isinstance(choices[0].get("message"), dict):
                    raise ModelError("Model endpoint returned no chat completion message")
                return choices[0]["message"]
        except ModelError:
            raise
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ModelError(f"Model request failed ({self.base_url}, model={self.model}): {exc}") from exc

    async def close(self) -> None:
        await self.client.aclose()
