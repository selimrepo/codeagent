# CodeAgent v0.3 architecture

## Engineering pipeline
Each task gets a dedicated Git worktree and a durable role-task graph. Architect produces design and acceptance criteria; Developer implements in the task worktree; Tester executes the project test commands in the Docker sandbox; Reviewer checks the diff and evidence; Debugger receives failed test and stack-trace evidence. Role task state and dependencies persist in SQLite. The scheduler only dispatches tasks whose dependencies succeeded.

## Tree-sitter intelligence
TreeSitterIndex incrementally parses Java, Kotlin, C/C++, Rust, C#, Python, TypeScript/TSX, JavaScript, Go, Ruby, PHP, Swift and Scala where grammars are available in tree-sitter-language-pack. It persists symbol spans and syntactic call edges. Call edges are approximate syntax relationships: they do not resolve overloads, dynamic dispatch, macros, reflection or cross-module types. Python AST/FTS index remains available as a complementary lexical index.

## Patch lifecycle
Unified diffs are size-limited, path-validated, checked with git apply --check, stored with SHA-256 integrity metadata and the base HEAD. Preview is read-only. Apply requires an explicit --approve flag, a still-pending record, an unchanged HEAD and a second applicability check. Approval is a local operator action; do not expose apply as an unattended model tool.

## Worktree lifecycle
Worktrees are isolated Git branches. Checkpoints create commits; rollback hard-resets only the selected task worktree to a recorded checkpoint. Removing a worktree is explicit. Do not use force removal on work containing uncheckpointed work unless the operator intends to discard it.

## MCP
The stdio MCP server exposes existing workspace tools using JSON-RPC and MCP tools/list and tools/call. VS Code, Android Studio and Unity can connect through a local stdio process using the same MCP configuration. File writes and command execution remain separately disabled unless explicitly opted in. For Unity, run the MCP server from the project root; the server does not directly invoke Unity Editor APIs.

## Evaluation
EvaluationEngine records task success, test pass/fail counts, coverage, regressions, duration and agent label. Reports aggregate success rate, test pass rate, mean coverage, regression rate and duration. Metrics are evidence only: coverage must come from a real coverage report and regressions require a baseline comparison; CodeAgent does not fabricate these values.

## Threat model and limitations
Docker shares the host kernel. Use rootless Docker or a disposable VM for hostile code. The worktree protects the primary checkout from task edits but is not a security boundary. MCP stdio inherits the user's local permissions. Tree-sitter call graph resolution is syntactic rather than semantic. Multi-agent roles are separately persisted tasks and role prompts/handlers, not necessarily separate model instances; independent model credentials and concurrency pools are future extensions.
