# Architecture

Runtime: CLI -> bounded agent loop -> OpenAI-compatible model endpoint -> typed tool registry -> workspace.

- config.py: validated environment and runtime settings.
- llm.py: asynchronous chat-completions transport; llama.cpp compatible.
- tools.py: JSON-schema-described repository tools.
- safety.py: canonical path containment and no-shell command execution.
- agent.py: bounded orchestration loop.
- cli.py: explicit operator opt-ins.

Safety boundaries:
1. Model receives no direct filesystem or process handles.
2. Paths are canonicalized and constrained to the workspace.
3. Commands run with shell=False and a fixed executable allowlist.
4. Writes require --allow-write.
5. Commands require --allow-shell.

This is not a complete sandbox. Use disposable containers with restricted credentials, filesystem, and network for untrusted repositories.

Roadmap: patch-based editing with diff approval and Git rollback; MCP integration; Tree-sitter indexing and hybrid retrieval; resumable sessions and planner/reviewer roles; IDE adapters for VS Code, Android Studio, and Unity.
