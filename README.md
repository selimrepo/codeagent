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

## Autonomous engineering lifecycle (v0.4)

The engineering pipeline gives each role a separate model client and a fresh, role-specific conversation. You can route roles to different OpenAI-compatible model names:

```powershell
$env:CODEAGENT_ARCHITECT_MODEL = "reasoning-model"
$env:CODEAGENT_DEVELOPER_MODEL = "coding-model"
$env:CODEAGENT_TESTER_MODEL = "reasoning-model"
$env:CODEAGENT_REVIEWER_MODEL = "review-model"
$env:CODEAGENT_DEBUGGER_MODEL = "reasoning-model"
```

Unset role model variables fall back to `CODEAGENT_MODEL`. Separate clients/conversations isolate role context; model weights may still be the same if all variables resolve to the same model.

Start a task. This creates a dedicated Git worktree, indexes its symbols/calls, sends repository context to Architect and Developer, and stages a unified diff. It does not modify the task worktree yet:

```powershell
codeagent engineering run "Refactor the rendering pipeline" --workspace D:\\MyProject --allow-write --allow-shell --test-command "pytest -q"
```

Inspect the returned `patch_preview`, then explicitly approve that staged patch:

```powershell
codeagent engineering resume --workspace D:\\MyProject --id RUN_ID --approve-patch --allow-write --allow-shell
```

After approval, CodeAgent applies the patch in the isolated worktree, checkpoints it, runs the requested allowlisted test command inside Docker, and runs Tester and Reviewer concurrently with separate model contexts. Failed gates route through Debugger and a new Developer task. Each corrective patch is staged for a fresh human approval. The task remains in its worktree for inspection; it is not silently merged into the primary checkout.

Build the cross-file call graph:

```powershell
codeagent semantic-graph --workspace D:\\MyProject --symbol Render
```

The graph resolves simple cross-file imports and receiver types and labels edges as resolved, ambiguous or unresolved with confidence. It is a conservative Tree-sitter static-analysis layer, not full compiler type inference: overload resolution, generic substitution, virtual dispatch, reflection, macros and dynamic language semantics can remain unresolved. Unknown calls are not guessed.

The automated lifecycle requires both `--allow-write` and explicit `--approve-patch` on resume. Test execution additionally requires `--allow-shell`, an available Docker daemon, and the prebuilt sandbox image. No network is available inside the test container. Use disposable worktrees/VMs for untrusted code; Docker shares the host kernel.

Each role now has a bounded read-only tool loop (repository listing, file reading, text/FTS search, symbols and semantic call graph). The Developer cannot write through those tools: source edits are emitted as a diff and remain staged until a human approves them. Tester and Reviewer execute concurrently after patch application; Debugger and the next Developer iteration are scheduled only when a gate fails.

Inspect a persisted run and its role states at any time:

```powershell
codeagent engineering status --workspace D:\\MyProject --id RUN_ID
```

The MCP server also exposes `start_engineering_task` and `engineering_status`. Starting through MCP only creates a worktree and stages a patch; applying it still requires the explicit CLI approval step above. Run the MCP server with `--allow-write` to enable task creation, and `--allow-shell` if the eventual test command will run in Docker.

### Compiler-backed semantic resolution

Tree-sitter provides syntax and source locations; it cannot infer full types by itself. For compiler-aware cross-file targets, CodeAgent can optionally delegate definition queries to language servers. Install the language servers separately, then configure their executable argv:

```powershell
$env:CODEAGENT_LSP_JAVA = "jdtls"
$env:CODEAGENT_LSP_KOTLIN = "kotlin-language-server"
$env:CODEAGENT_LSP_CPP = "clangd"
$env:CODEAGENT_LSP_RUST = "rust-analyzer"
$env:CODEAGENT_LSP_CSHARP = "omnisharp --languageserver"
$env:CODEAGENT_LSP_PYTHON = "pyright-langserver --stdio"
$env:CODEAGENT_LSP_TYPESCRIPT = "typescript-language-server --stdio"
```

When configured, semantic indexing asks the language server for each call site's definition and records compiler-backed edges with confidence 1.0. If no server is configured, startup fails, or a definition is ambiguous, the graph falls back to conservative import/receiver-type heuristics and keeps unresolved calls explicit. LSP server commands are operator-configured host processes, not Docker-sandboxed commands; install only trusted servers. Calls sharing a source line can still require more precise Tree-sitter column data, so inspect ambiguous results before treating them as proof.


## Independent llama.cpp role models (v0.5)

Each engineering role has its own OpenAI-compatible base URL, API key, model alias, context-window budget, output-token limit, sampling temperature and request-concurrency limit. Configure five independent llama.cpp servers or use distinct aliases on a shared compatible endpoint.

PowerShell example:

```powershell
$env:CODEAGENT_ARCHITECT_BASE_URL = "http://127.0.0.1:8081/v1"
$env:CODEAGENT_ARCHITECT_MODEL = "qwen-architect"
$env:CODEAGENT_ARCHITECT_CONTEXT_SIZE = "16384"
$env:CODEAGENT_ARCHITECT_MAX_TOKENS = "4096"

$env:CODEAGENT_DEVELOPER_BASE_URL = "http://127.0.0.1:8082/v1"
$env:CODEAGENT_DEVELOPER_MODEL = "qwen-coder"
$env:CODEAGENT_DEVELOPER_CONTEXT_SIZE = "32768"
$env:CODEAGENT_DEVELOPER_MAX_TOKENS = "8192"

$env:CODEAGENT_TESTER_BASE_URL = "http://127.0.0.1:8083/v1"
$env:CODEAGENT_TESTER_MODEL = "qwen-review"
$env:CODEAGENT_TESTER_TEMPERATURE = "0.0"

$env:CODEAGENT_REVIEWER_BASE_URL = "http://127.0.0.1:8084/v1"
$env:CODEAGENT_REVIEWER_MODEL = "deepseek-review"
$env:CODEAGENT_REVIEWER_TEMPERATURE = "0.0"

$env:CODEAGENT_DEBUGGER_BASE_URL = "http://127.0.0.1:8085/v1"
$env:CODEAGENT_DEBUGGER_MODEL = "qwen-reasoner"
$env:CODEAGENT_DEBUGGER_MAX_TOKENS = "4096"
$env:CODEAGENT_ROLE_MAX_CONCURRENCY = "1"
```

Each URL is the OpenAI-compatible API root; CodeAgent appends `/chat/completions`. Role API keys use `CODEAGENT_<ROLE>_API_KEY` and inherit `CODEAGENT_API_KEY` when unset. All role settings follow `CODEAGENT_<ROLE>_{BASE_URL,MODEL,API_KEY,CONTEXT_SIZE,MAX_TOKENS,TEMPERATURE}`. Run `codeagent models` to inspect effective profiles without exposing keys.

`CONTEXT_SIZE` is a profile/budget declaration, not a remote context-resize command. Start llama.cpp with a compatible `--ctx-size`; ensure prompt plus `MAX_TOKENS` fits. CodeAgent transmits `max_tokens` and `temperature`. Tool calling requires a model/server combination that supports the OpenAI-compatible tools schema.

A profile is not a promise that five large models fit in VRAM simultaneously. On a 12 GB GPU, prefer one GPU-resident model plus CPU/RAM-backed model servers, or model aliases on a shared serving layer. Tester and Reviewer run concurrently; keep concurrency at 1 unless memory headroom is measured. Model profile metadata is persisted per run, excluding API keys.
