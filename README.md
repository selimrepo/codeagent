# CodeAgent

Local-first software engineering workspace: Codex-style desktop UI, one llama.cpp model, tool-driven repository editing, Docker sandbox, Tree-sitter code intelligence, Git worktrees, MCP stdio and evidence-based evaluation.

## Requirements
- Python 3.12+
- Git
- Docker Engine/Desktop for sandboxed builds and tests
- OpenAI-compatible local or remote model endpoint (llama.cpp supported)

## Install
```powershell
git clone https://github.com/selimrepo/codeagent.git
cd codeagent
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```
Build sandbox: `codeagent build-sandbox`.

## Local llama.cpp: five independent model profiles (v0.5)

Start one or more llama.cpp servers with the OpenAI-compatible API enabled. Example single-server launch:

```powershell
llama-server.exe -m D:\Models\Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -c 16384 -ngl 99
```

For genuinely different models, run separate server processes/ports (only if VRAM/RAM permits), or use one shared server and switch its loaded model out-of-band. CodeAgent does not dynamically load GGUF files or hot-swap a model in a running llama-server.

Configure a shared default and override each role independently:

```powershell
$env:CODEAGENT_BASE_URL = "http://127.0.0.1:8080/v1"
$env:CODEAGENT_API_KEY = "local"
$env:CODEAGENT_MODEL = "Qwen2.5-Coder-14B-Instruct"
$env:CODEAGENT_MAX_TOKENS = "4096"
$env:CODEAGENT_ENDPOINT_MAX_PARALLEL_REQUESTS = "1"

$env:CODEAGENT_ARCHITECT_BASE_URL = "http://127.0.0.1:8081/v1"
$env:CODEAGENT_ARCHITECT_MODEL = "Qwen3-14B"
$env:CODEAGENT_DEVELOPER_BASE_URL = "http://127.0.0.1:8080/v1"
$env:CODEAGENT_DEVELOPER_MODEL = "Qwen2.5-Coder-14B-Instruct"
$env:CODEAGENT_TESTER_BASE_URL = "http://127.0.0.1:8082/v1"
$env:CODEAGENT_TESTER_MODEL = "DeepSeek-R1-Distill-Qwen-7B"
$env:CODEAGENT_REVIEWER_BASE_URL = "http://127.0.0.1:8081/v1"
$env:CODEAGENT_REVIEWER_MODEL = "Qwen3-14B"
$env:CODEAGENT_DEBUGGER_BASE_URL = "http://127.0.0.1:8082/v1"
$env:CODEAGENT_DEBUGGER_MODEL = "DeepSeek-R1-Distill-Qwen-7B"
```

Optional per-role controls follow the same naming convention: `CODEAGENT_<ROLE>_API_KEY`, `_TIMEOUT`, `_TEMPERATURE`, `_TOP_P`, and `_MAX_TOKENS`. For example, `CODEAGENT_DEVELOPER_MAX_TOKENS=8192`. Empty overrides inherit the global setting. Each role gets a separate HTTP client, conversation, model selection and inference settings. Roles sharing a base URL share an async admission semaphore; default is one in-flight request per endpoint, protecting a single GPU from accidental concurrent generation. Set `CODEAGENT_ENDPOINT_MAX_PARALLEL_REQUESTS` higher only after measuring throughput and VRAM headroom. A second global limiter, `CODEAGENT_GLOBAL_MAX_PARALLEL_REQUESTS` (default 1), caps concurrent generations across all endpoints; keep it at 1 when multiple llama-server processes share one GPU, and raise it only when separate GPUs or measured spare capacity are available.

llama.cpp server endpoints must implement `GET /v1/models` and `POST /v1/chat/completions`. Use the same configured model identifier returned by `/v1/models` when the server enforces model names. The API key may be any local placeholder if server auth is disabled. Do not expose llama-server on a public interface without authentication and network controls.

Probe every configured role endpoint before starting a task:

```powershell
codeagent models
```

The probe checks reachability, latency and advertised model IDs. It never prints API keys. A successful probe verifies the models endpoint, not that the model can follow tool-calling schemas; run a small engineering task to validate tool-call compatibility.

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
Android Studio and Unity can connect through the dedicated host-side adapters under `integrations/`. The adapters provide direct IDE API control, separately from source-file MCP tools. See [Universal IDE Control](integrations/README.md) for installation, tokens, command allowlists and current capability boundaries. Keep write/shell permissions off until explicitly needed.

## Universal IDE Control (v1)

The MCP server exposes `ide_health` and `ide_command` for authenticated local adapters:
- Unity Editor: Hierarchy, Inspector read/write, Selection, GameObjects, scene open/save, Play Mode, Test Runner launch and BuildPipeline.
- VS Code: workspace state, diagnostics, configured tasks and debug sessions.
- IntelliJ IDEA / Android Studio: project/run configurations, debugger controls, Android SDK and ADB device discovery.

All adapters bind to loopback and require per-install bearer tokens. Read-only inspection is available by default. IDE mutations are disabled unless MCP is launched with `--allow-write`; adapter-specific approval is still required for task/debug/run and Unity mutation commands. The integrations README documents the exact command set and limitations.

## Components
- Tree-sitter grammars for Java, Kotlin, C/C++, Rust, C#, Python, TypeScript/TSX, JavaScript, Go, Ruby, PHP, Swift and Scala; persisted symbol spans and syntactic call edges.
- Patch staging, preview, SHA-256 integrity, base-HEAD validation and explicit apply approval.
- Git worktree task branches, checkpoints, rollback and cleanup.
- Architect, Developer, Tester, Reviewer and Debugger role state machine with dependencies and bounded scheduler.
- MCP stdio tools/list and tools/call, including symbol/call search, worktree lifecycle and staged patch preview tools.
- Evaluation metrics for success, tests, coverage, regression and duration.

## Security and honest limitations
Docker is not a VM boundary; use rootless Docker or a disposable VM for hostile repositories. Worktrees isolate task changes from the primary checkout but do not sandbox code. Network-disabled Docker execution requires dependencies to be preloaded. Tree-sitter edges are syntactic and do not resolve overloads or dynamic dispatch. Coverage and regression metrics must be supplied from actual test/baseline evidence.

## Autonomous engineering lifecycle (v0.4)
Each role has a distinct model client and fresh conversation. If role model variables are absent, they fall back to the global model. The workflow stages unified diffs and requires explicit approval before applying them in an isolated worktree. Tester and Reviewer run concurrently after patch application; failed gates route through Debugger and a corrective Developer task. Every corrective patch requires fresh approval. Worktrees are not automatically merged into the primary checkout.

```powershell
codeagent engineering run "Refactor the rendering pipeline" --workspace D:\MyProject --allow-write --allow-shell --test-command "pytest -q"
codeagent engineering resume --workspace D:\MyProject --id RUN_ID --approve-patch --allow-write --allow-shell
codeagent engineering status --workspace D:\MyProject --id RUN_ID
codeagent semantic-graph --workspace D:\MyProject --symbol Render
```

### Compiler-backed semantic resolution
Tree-sitter provides syntax and source locations; it cannot infer full types by itself. For compiler-aware cross-file targets, configure language servers using `CODEAGENT_LSP_JAVA`, `CODEAGENT_LSP_KOTLIN`, `CODEAGENT_LSP_CPP`, `CODEAGENT_LSP_RUST`, `CODEAGENT_LSP_CSHARP`, `CODEAGENT_LSP_PYTHON`, and `CODEAGENT_LSP_TYPESCRIPT`. LSP server commands are operator-configured host processes, not Docker-sandboxed commands.



## Desktop application

CodeAgent provides a desktop control center with a platform-native frontend:
- **Windows 10/11:** native Tkinter UI. No MSYS2, GTK4, or PyGObject.
- **Linux:** GTK4/PyGObject UI (Ubuntu 24.04+ recommended).

### Windows 10/11 — standalone, no Python installation required

Download and extract the `CodeAgent-Windows-Standalone` artifact from the latest successful [GitHub Actions CI run](https://github.com/selimrepo/codeagent/actions/workflows/ci.yml). Keep both files in the same directory:
- `CodeAgentDesktop.exe` — desktop application
- `codeagent.exe` — companion CLI used by desktop task operations

Double-click `CodeAgentDesktop.exe`. No MSYS2, GTK runtime, Python, or separate installer is needed. llama.cpp and GGUF model files remain separately installed/provided by the operator.

To build the standalone package yourself from a Windows machine with Python 3.12+:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_windows.ps1
```

The executables are written to `dist\\CodeAgentDesktop.exe` and `dist\\codeagent.exe`. For source mode, install the project with `pip install -e .` and launch `scripts\\run_gui_windows.cmd`. The source-mode installer checks that the official Windows Python distribution includes Tcl/Tk.

### Linux (Ubuntu 24.04+ recommended)

GTK4/PyGObject are native system dependencies. From the repository root:

```bash
bash scripts/install_gui_linux.sh
bash scripts/run_gui.sh
```

Or install the project into an existing environment with `pip install -e .` and run `codeagent-gui`. The Linux installer uses distro GTK4/PyGObject packages and a virtual environment with `--system-site-packages`.

### Desktop capabilities

The desktop app provides five independent role model profiles, endpoint probing, engineering task launch/status, patch preview and explicit human approval, llama.cpp server controls, streamed process logs, persisted workflow-state visualization, GPU telemetry and supported cumulative token metrics. It uses the same CodeAgent CLI and orchestration engine as terminal users.

The Windows build is packaged as two standalone executables. The Linux GTK4 implementation remains available and unchanged. GGUF model downloads are not automated, and the llama-server process binds to loopback by default.
