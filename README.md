# CodeAgent

A local-first, tool-using software engineering agent. CodeAgent is designed to inspect repositories, plan bounded changes, edit files, run tests, review diffs, and iterate while keeping the human in control of risky actions.

## Design goals

- **Local-first inference:** OpenAI-compatible chat API; works with llama.cpp server and other local model gateways.
- **Explicit execution policy:** read-only tools by default; shell execution requires an allowlisted command and workspace containment.
- **Auditable changes:** every edit is a unified diff; Git checkpoints make rollback straightforward.
- **Composable tools:** MCP-compatible integration is planned; core tools are exposed through a typed registry.
- **Testable orchestration:** deterministic state machine around model calls, tool execution, validation, and review.

## Status

The initial implementation is being built on the `implementation` branch. This is an early foundation, not a claim of production readiness.

## Quick start

Requires Python 3.12+.

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Configure a local OpenAI-compatible endpoint:

```bash
# llama.cpp example
export CODEAGENT_BASE_URL=http://127.0.0.1:8080/v1
export CODEAGENT_MODEL=local-model
export CODEAGENT_API_KEY=local
```

Run:

```bash
codeagent --workspace . "Explain this repository and identify the highest-risk bug."
```

## Safety model

CodeAgent does not execute arbitrary model-generated shell text. Tool calls are schema-validated, workspace paths are checked, and shell commands are restricted by policy. Review the proposed diff before applying changes in sensitive repositories.

## Roadmap

1. Agent core, typed tool registry, local model client, repository tools, tests.
2. MCP server/client integration and durable session memory.
3. Tree-sitter symbol index, semantic retrieval, multi-agent review.
4. IDE integrations and richer approval UX.
