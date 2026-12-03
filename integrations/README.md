# Universal IDE Control

This directory contains first-party IDE adapters for the CodeAgent local control plane.

## Security model

- Adapters bind only to loopback (127.0.0.1); they must never listen on 0.0.0.0.
- Every request uses a bearer token generated per workspace. Do not commit tokens.
- Adapters expose a fixed command allowlist. They do not accept shell strings, arbitrary reflection, arbitrary file paths, or executable names.
- Mutating/destructive operations are separately gated by an explicit approval flag and surfaced to the operator.
- Requests and results carry correlation IDs. Adapters must report observed state, not inferred success.
- IDE plugins execute editor APIs on their required UI/main thread; network I/O must remain off that thread.
- A disconnected IDE is reported as unavailable. CodeAgent must not silently fall back to filesystem-only behavior while claiming editor control.

## Adapter contract (v1)

Each adapter exposes:
- `GET /v1/health` — adapter name, version, capabilities, editor state.
- `POST /v1/command` — `{ "id": "...", "command": "...", "arguments": {}, "approval": null }`.
- `GET /v1/status` — current editor/project state.

Responses use `{ "id": "...", "ok": true|false, "result": {}, "error": null }`.
Commands are namespaced (for example `unity.hierarchy.list`, `vscode.debug.status`); command schemas and supported capabilities are documented by each adapter. The server rejects unknown commands and oversized payloads.

## Adapters

- `unity/`: Unity Editor C# extension. Scene/Hierarchy/Inspector/Play Mode/Test Runner/BuildPipeline operations are performed through Unity Editor APIs.
- `vscode/`: VS Code extension. Uses the Extension API for workspace, tasks, terminals, debug sessions and diagnostics.
- `jetbrains/`: IntelliJ Platform plugin shared by IntelliJ IDEA and Android Studio. Uses platform run configurations, execution/debug APIs, PSI/project services and Android SDK/ADB integration where available.

## Runtime

The adapter is a local companion process embedded in each IDE plugin. CodeAgent connects to its loopback endpoint through the IDE-control MCP tools. Configure the per-workspace URL and token using environment variables; never put secrets in project settings or source control.

## Delivery status

The protocol and Unity adapter are the first implementation slice. VS Code and JetBrains/Android Studio adapter modules are scaffolded independently so they can be built and tested against their respective IDE SDKs. An adapter is considered available only when its health endpoint advertises the required capability.
