"""Authenticated client for IDE-local control adapters.

The client never executes shell commands. It only forwards namespaced commands to
an explicitly configured loopback adapter and rejects non-loopback endpoints.
"""
from __future__ import annotations

import json
import os
import uuid
from urllib.parse import urlparse

import httpx

DEFAULT_ENDPOINTS = {
    "unity": "http://127.0.0.1:47831",
    "vscode": "http://127.0.0.1:47832",
    "jetbrains": "http://127.0.0.1:47833",
}
COMMANDS = {
    "unity": {
        "unity.status", "unity.hierarchy.list", "unity.selection.get", "unity.inspector.get",
        "unity.selection.set", "unity.inspector.set", "unity.scene.open",
        "unity.gameobject.create", "unity.gameobject.delete", "unity.scene.save",
        "unity.playmode.set", "unity.tests.run", "unity.build.player",
    },
    "vscode": {
        "vscode.status", "vscode.workspace.info", "vscode.diagnostics",
        "vscode.tasks.list", "vscode.tasks.run", "vscode.debug.status",
        "vscode.debug.start", "vscode.debug.stop", "vscode.debug.breakpoints.list",
        "vscode.debug.breakpoints.add", "vscode.debug.breakpoints.remove", "vscode.editor.active",
    },
    "jetbrains": {
        "jetbrains.status", "jetbrains.run-configurations.list",
        "jetbrains.run-configurations.run", "jetbrains.android.sdk", "android.adb.devices",
        "jetbrains.debugger.status", "jetbrains.debugger.resume", "jetbrains.debugger.pause",
        "jetbrains.debugger.stepOver", "jetbrains.debugger.stepInto",
        "jetbrains.debugger.stepOut", "jetbrains.debugger.stop",
        "android.emulator.list", "android.emulator.start", "android.gradle.run", "android.gradle.status",
    },
}
READ_ONLY_COMMANDS = {
    "unity": {"unity.status", "unity.hierarchy.list", "unity.selection.get", "unity.inspector.get"},
    "vscode": {"vscode.status", "vscode.workspace.info", "vscode.diagnostics", "vscode.tasks.list",
               "vscode.debug.status", "vscode.debug.breakpoints.list", "vscode.editor.active"},
    "jetbrains": {"jetbrains.status", "jetbrains.run-configurations.list", "jetbrains.android.sdk",
                  "android.adb.devices", "android.emulator.list", "android.gradle.status", "jetbrains.debugger.status"},
}


class IDEControlError(RuntimeError):
    """IDE adapter unavailable or rejected the operation."""


class IDEControlClient:
    def __init__(self, timeout: float = 50.0):
        self.timeout = timeout

    @staticmethod
    def _config(ide: str) -> tuple[str, str]:
        if ide not in DEFAULT_ENDPOINTS:
            raise ValueError(f"Unsupported IDE adapter: {ide}")
        endpoint = os.getenv(f"CODEAGENT_{ide.upper()}_URL", DEFAULT_ENDPOINTS[ide]).rstrip("/")
        parsed = urlparse(endpoint)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}:
            raise ValueError("IDE adapter URL must use plain HTTP on loopback only")
        token = os.getenv(f"CODEAGENT_{ide.upper()}_TOKEN", "")
        if not token:
            raise IDEControlError(f"{ide} bridge token is missing; configure CODEAGENT_{ide.upper()}_TOKEN")
        return endpoint, token

    async def health(self, ide: str) -> dict:
        endpoint, token = self._config(ide)
        try:
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                response = await client.get(endpoint + "/v1/health", headers={"Authorization": f"Bearer {token}"})
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise IDEControlError(f"{ide} adapter health check failed: {exc}") from exc
        if not isinstance(payload, dict):
            raise IDEControlError("IDE adapter returned a non-object health response")
        return payload

    async def execute(self, ide: str, command: str, arguments: dict | None = None, *, allow_mutations: bool = False) -> dict:
        if command not in COMMANDS.get(ide, set()):
            raise ValueError(f"Command is not allowlisted for {ide}: {command}")
        if command not in READ_ONLY_COMMANDS.get(ide, set()) and not allow_mutations:
            raise PermissionError("IDE mutation is disabled; start CodeAgent MCP with --allow-write after reviewing the requested action")
        endpoint, token = self._config(ide)
        envelope = {
            "id": uuid.uuid4().hex,
            "command": command,
            "arguments": json.dumps(arguments or {}) if ide == "unity" else (arguments or {}),
        }
        encoded = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 64 * 1024:
            raise ValueError("IDE command payload exceeds 64 KiB")
        try:
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                response = await client.post(endpoint + "/v1/command", json=envelope,
                                             headers={"Authorization": f"Bearer {token}"})
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise IDEControlError(f"{ide} command transport failed: {exc}") from exc
        if not isinstance(payload, dict):
            raise IDEControlError("IDE adapter returned a non-object response")
        if payload.get("id") != envelope["id"]:
            raise IDEControlError("IDE adapter response correlation ID mismatch")
        if payload.get("ok") is not True:
            raise IDEControlError(payload.get("error") or "IDE adapter rejected command")
        return payload.get("result", {})