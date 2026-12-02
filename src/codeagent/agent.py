"""Bounded agent orchestration loop."""
from pathlib import Path
from typing import Any
from .config import Settings
from .llm import ChatClient
from .tools import build_registry

SYSTEM_PROMPT = """You are CodeAgent, a careful senior software engineer.
Inspect before changing. Plan briefly, gather evidence, and state uncertainty.
Never claim a test passed unless it was run and returned exit code zero.
Avoid destructive commands and never request secrets. Explain changes clearly."""

class Agent:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.workspace: Path = settings.resolved_workspace()
        self.tools = build_registry(self.workspace, allow_write=settings.allow_write, allow_shell=settings.allow_shell, max_file_bytes=settings.max_file_bytes)
        self.client = ChatClient(settings.base_url, settings.api_key, settings.model, settings.request_timeout)
    async def run(self, task: str) -> str:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT + f"\nWorkspace: {self.workspace}"},
            {"role": "user", "content": task},
        ]
        for _ in range(self.settings.max_steps):
            response = await self.client.complete(messages, self.tools.specs())
            calls = response.get("tool_calls") or []
            if not calls:
                return response.get("content") or "Model returned an empty response."
            messages.append(response)
            for call in calls:
                fn = call.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments", "{}")
                try:
                    output = self.tools.execute(name, args)
                except Exception as exc:
                    output = f"TOOL_ERROR: {type(exc).__name__}: {exc}"
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "name": name, "content": output[:20000]})
        return "Stopped at max_steps; continue with a narrower task after reviewing evidence."
    async def close(self) -> None:
        await self.client.close()
