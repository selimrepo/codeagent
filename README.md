# CodeAgent

Local-first autonomous software engineering platform: Docker sandbox, Tree-sitter multi-language code intelligence, Git worktrees, reviewable patches, role-based task orchestration, MCP stdio and evidence-based evaluation.

## Requirements
- Python 3.12+
- Git
- Docker Engine/Desktop for sandboxed builds and tests
- OpenAI-compatible local or remote model endpoint (llama.cpp supported)

## Install
```powershell
git clone https://github.com/selimrepo/codeagent.git
cd codeagent
git checkout engineering-platform-v03
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```
Build sandbox: `codeagent build-sandbox`.

Configure PowerShell:
```powershell
$env:CODEAGENT_BASE_URL="http://127.0.0.1:8080/v1"
$env:CODEAGENT_MODEL="local-model"
$env:CODEAGENT_API_KEY="local"
```

## CLI
```powershell
codeagent index --workspace .
codeagent graph --workspace . --symbol Player
codeagent run --workspace . --allow-write --allow-shell "Implement feature and run tests"
codeagent worktree create --workspace . --task "Refactor subsystem"
codeagent worktree list --workspace .
codeagent patch stage --workspace . --diff-file change.patch
codeagent patch preview --workspace . --id PATCH_ID
codeagent patch apply --workspace . --id PATCH_ID --approve
codeagent eval-report --workspace .
```
Patch application is intentionally separate from model tool execution and requires explicit operator approval.

## MCP IDE integration
Run `codeagent mcp --workspace "D:\\Projects\\MyGame"` as an MCP stdio server. VS Code MCP config example:
```json
{
  "servers": {
    "codeagent": {
      "type": "stdio",
      "command": "codeagent",
      "args": ["mcp", "--workspace", "D:\\Projects\\MyGame"]
    }
  }
}
```
Android Studio and Unity integrations can use any MCP client/bridge that launches a stdio server. Configure the same command and set workspace to the Android or Unity project root. Unity Editor API automation is not included; this integration exposes project files and tools, not direct Editor control. Keep write/shell permissions off until explicitly needed.

## Components
- Tree-sitter grammars for Java, Kotlin, C/C++, Rust, C#, Python, TypeScript/TSX, JavaScript, Go, Ruby, PHP, Swift and Scala; persisted symbol spans and syntactic call edges.
- Patch staging, preview, SHA-256 integrity, base-HEAD validation and explicit apply approval.
- Git worktree task branches, checkpoints, rollback and cleanup.
- Architect, Developer, Tester, Reviewer and Debugger role state machine with dependencies and bounded scheduler.
- MCP stdio tools/list and tools/call, including symbol/call search, worktree lifecycle and staged patch preview tools.
- Evaluation metrics for success, tests, coverage, regression and duration.

## Security and honest limitations
Docker is not a VM boundary; use rootless Docker or a disposable VM for hostile repositories. Worktrees isolate task changes from the primary checkout but do not sandbox code. Network-disabled Docker execution requires dependencies to be preloaded. Tree-sitter edges are syntactic and do not resolve overloads or dynamic dispatch. Role orchestration persists distinct role tasks; it does not automatically mean five independently hosted models. Coverage and regression metrics must be supplied from actual test/baseline evidence.
