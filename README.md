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
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```
Build sandbox: `codeagent build-sandbox`.

## Local llama.cpp: five independent model profiles (v0.5)

Start one or more llama.cpp servers with the OpenAI-compatible API enabled. Example single-server launch:

```powershell
llama-server.exe -m D:\\Models\\Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -c 16384 -ngl 99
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
Android Studio and Unity integrations can use any MCP client/bridge that launches a stdio server. Configure the same command and set workspace to the Android or Unity project root. Unity Editor API automation is not included; this integration exposes project files and tools, not direct Editor control. Keep write/shell permissions off until explicitly needed.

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
codeagent engineering run "Refactor the rendering pipeline" --workspace D:\\MyProject --allow-write --allow-shell --test-command "pytest -q"
codeagent engineering resume --workspace D:\\MyProject --id RUN_ID --approve-patch --allow-write --allow-shell
codeagent engineering status --workspace D:\\MyProject --id RUN_ID
codeagent semantic-graph --workspace D:\\MyProject --symbol Render
```

### Compiler-backed semantic resolution
Tree-sitter provides syntax and source locations; it cannot infer full types by itself. For compiler-aware cross-file targets, configure language servers using `CODEAGENT_LSP_JAVA`, `CODEAGENT_LSP_KOTLIN`, `CODEAGENT_LSP_CPP`, `CODEAGENT_LSP_RUST`, `CODEAGENT_LSP_CSHARP`, `CODEAGENT_LSP_PYTHON`, and `CODEAGENT_LSP_TYPESCRIPT`. LSP server commands are operator-configured host processes, not Docker-sandboxed commands.



## GTK4 desktop application

CodeAgent includes an optional GTK4/PyGObject desktop control center. It provides a first-run wizard (prerequisite checks, workspace selection, five-role endpoint/model configuration and endpoint validation), a live overview, model diagnostics, engineering task launch, run status, explicit patch-approval confirmation and runtime concurrency settings.

### Linux (Ubuntu 24.04+ recommended)

GTK4/PyGObject are native system dependencies. From the repository root:

```bash
bash scripts/install_gui_linux.sh
```

Launch later with:

```bash
bash scripts/run_gui.sh
```

Or install the optional extra into an existing environment:

```bash
pip install -e .
codeagent-gui
```

The installer uses Ubuntu's system GTK4/PyGObject packages and creates a virtual environment with `--system-site-packages`, which is the reliable way to expose distro-provided GI bindings to Python.

### Windows 10/11 (native GTK4, no WSL required)

The Windows desktop build uses the MSYS2 UCRT64 Python + GTK4 + PyGObject runtime. From a PowerShell window in the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/install_gui_windows.ps1
```

The installer installs MSYS2 through WinGet if it is not already present, installs the UCRT64 GTK4/PyGObject packages, installs CodeAgent into that Python environment and verifies that GTK can be imported. Start the application with:

```powershell
scripts\\run_gui_windows.cmd
```

For an existing custom MSYS2 installation, set `$env:MSYS2_ROOT` before running either script. The native launcher stores the selected workspace under `%APPDATA%\\CodeAgent\\desktop.json`; you do not need to launch the UI from the project directory each time. Windows Defender SmartScreen or organizational policy may ask for confirmation when WinGet installs MSYS2. The installer does not download model weights or launch llama-server automatically.

WSL2 + WSLg remains an optional alternative; it is no longer the only supported Windows route.

### First-run flow

1. Check Python, Git, Docker and llama.cpp server availability (Docker and llama.cpp checks are informational until those capabilities are used).
2. Select the project workspace.
3. Configure default and per-role OpenAI-compatible endpoint/model IDs.
4. Probe all five `/v1/models` endpoints and save the private workspace `.env`.
5. Launch tasks, inspect run state and patch preview, then explicitly approve before applying a patch to the isolated worktree.

The UI does not silently download large GGUF model files or launch arbitrary model binaries. Install llama.cpp and acquire model files from sources you trust; start each server yourself, then enter its API endpoint and advertised model ID in Model Profiles. Example:

```bash
llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080 -c 16384 -ngl 99
```

The desktop app invokes the same CodeAgent CLI and pipeline as terminal users. Long-running work is executed off the GTK main thread. The patch approval dialog is an explicit human gate; task runs still use isolated Git worktrees and Docker sandbox policy from the core engine.
