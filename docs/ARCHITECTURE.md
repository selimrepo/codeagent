# Architecture and threat model

## Components
- Host control plane: CLI, local model transport, policy, SQLite state.
- Agent: validated task plan, tool orchestration, bounded retries, evidence-based reporting.
- Code intelligence: incremental SHA-256 indexing, SQLite FTS5 retrieval, Python AST symbol extraction.
- Execution plane: disposable Docker containers for build/test commands.
- Memory: append-only project events and notes in .codeagent/.

## Docker isolation
Each command starts a fresh container with network disabled, read-only root filesystem, non-root UID 10001, all capabilities dropped, no-new-privileges, PID/memory/CPU limits and size-limited tmpfs. Only the selected workspace is mounted at /workspace. The Docker socket is never mounted.

The workspace mount is writable for build/test artifacts. Untrusted code can therefore alter files in that repository. Use a disposable Git worktree or copy for hostile projects; never put credentials in the workspace. Docker depends on the host kernel and daemon and is not a VM boundary. Prefer rootless Docker or a disposable VM for highly hostile code.

## Execution policy
File writes and sandbox command execution are independent opt-ins. Commands are parsed to argv and passed to Docker with shell=False. Only fixed executable names are accepted; no host shell is used.

## Planning and validation
The planner emits a Pydantic-validated dependency graph. The execution agent indexes the repository, gathers code evidence, runs tests in Docker when explicitly enabled, and can iterate on failures within a hard step budget. Failed command results are preserved.

## Roadmap
Unified diff preview/approval; Tree-sitter multi-language symbol graph; independent reviewer/tester roles; MCP capability scopes; Git worktree checkpoints and rollback; language-specific images and explicit per-task network approval.
