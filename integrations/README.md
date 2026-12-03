# Universal IDE Control

This directory contains first-party IDE adapters for CodeAgent.

## Security model

- Adapters bind only to loopback (127.0.0.1), never 0.0.0.0.
- Every request uses a per-install bearer token. Do not commit tokens.
- Adapters expose fixed command allowlists; they do not accept shell strings, arbitrary reflection, arbitrary command IDs, or arbitrary file paths.
- Mutating operations require explicit approval; commands report observed state and correlation IDs.
- IDE API calls execute on the host IDE's required UI/main thread; network I/O stays off that thread.
- A disconnected IDE is reported as unavailable. There is no silent filesystem-only fallback presented as editor control.

## Adapter contract (v1)

- `GET /v1/health` — adapter name, version and advertised capabilities.
- `POST /v1/command` — `{ "id": "...", "command": "...", "arguments": {} }`.
- Responses: `{ "id": "...", "ok": true|false, "result": {}, "error": null }`.

## Adapters

- `unity/`: Unity Editor C# extension for hierarchy, selection, GameObject, scene, Play Mode, Test Runner and BuildPipeline.
- `vscode/`: VS Code Extension API for workspace, diagnostics, tasks, editor and debug sessions.
- `jetbrains/`: IntelliJ Platform project component shared by IntelliJ IDEA and Android Studio; project/run configurations and Android SDK/ADB discovery.

## Connect to CodeAgent

Install the relevant IDE extension, enable its bridge, copy its token, then configure the matching environment variable before starting the CodeAgent MCP process:

| Adapter | URL | Environment variable |
|---|---|---|
| Unity | `http://127.0.0.1:47831` | `CODEAGENT_UNITY_TOKEN` |
| VS Code | `http://127.0.0.1:47832` | `CODEAGENT_VSCODE_TOKEN` |
| IntelliJ / Android Studio | `http://127.0.0.1:47833` | `CODEAGENT_JETBRAINS_TOKEN` |

Optional URL overrides: `CODEAGENT_UNITY_URL`, `CODEAGENT_VSCODE_URL`, `CODEAGENT_JETBRAINS_URL`. CodeAgent MCP exposes `ide_health` and `ide_command`; the client rejects non-loopback URLs and commands outside its per-IDE allowlist.

## Capability boundaries

These are host-side IDE plugins, not remote desktop automation. Unity Test Runner reports test-start acknowledgement in this first version; final result/event streaming is not yet implemented. IntelliJ/Android Studio currently supports named run configurations and ADB device discovery, not full debugger stepping or Gradle task lifecycle. VS Code supports named configured tasks and launch configurations, not arbitrary terminal commands. Capabilities are intentionally conservative until verified against installed IDE SDK versions.
