# CodeAgent

Local-first autonomous software engineering agent with Docker isolation, structured planning, repository indexing, and persistent project memory.

## Requirements
- Python 3.12+
- Docker Engine/Desktop with daemon running
- Local OpenAI-compatible model endpoint (llama.cpp supported)

## Install
    python -m venv .venv
    # Linux/WSL: source .venv/bin/activate
    # Windows PowerShell: .venv\Scripts\Activate.ps1
    pip install -e ".[dev]"

Build sandbox:
    codeagent build-sandbox
or:
    docker build -t codeagent-sandbox:py312 -f docker/sandbox.Dockerfile .

Configure:
    # PowerShell
    $env:CODEAGENT_BASE_URL = "http://127.0.0.1:8080/v1"
    $env:CODEAGENT_MODEL = "local-model"
    $env:CODEAGENT_API_KEY = "local"

Run:
    codeagent run --workspace . "Analyze this project, fix a bug, and run tests"
    codeagent run --workspace . --allow-write --allow-shell "Implement the requested feature and validate it"

Index:
    codeagent index --workspace .

## Docker security
- network disabled; read-only container root filesystem
- non-root UID 10001, all Linux capabilities dropped, no-new-privileges
- PID, memory, CPU and wall-clock limits
- size-limited no-exec tmpfs
- only selected workspace mounted at /workspace
- no Docker socket, privileged mode, host PID or host network

Workspace is writable in the container so builds/tests can create files. Use a disposable Git worktree if repository contents must be preserved. Do not store credentials in the workspace. Network is disabled, so dependencies must already exist in the image or cache. Docker is not a VM boundary; for highly hostile code use rootless Docker or a disposable VM.

## Capabilities
Multi-stage plan generation, bounded tool execution, repeated test/fix cycles, SQLite FTS5 code search, Python AST symbol extraction, persistent project notes.

## Current limitations
MCP, Tree-sitter multi-language graphs, patch/diff approval, Git worktree rollback, and independent reviewer agents are not yet implemented. Inspect diffs and test results before merging.
