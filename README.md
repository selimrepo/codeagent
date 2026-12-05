# CodeAgent

Local-first software engineering workspace: Monaco-first native desktop UI, local llama.cpp models, tool-driven repository editing, Docker sandbox, Tree-sitter code intelligence, Git worktrees, MCP stdio and evidence-based evaluation.

## What CodeAgent provides

CodeAgent has two complementary execution modes:

- **Desktop coding workspace:** the native desktop shell embeds the same Monaco web workspace used by the local browser mode. It provides project conversations, editor tabs, AI diff review, agent orchestration, IDE control and Docker task execution. Tkinter is not imported or required by the desktop launcher.
- **Autonomous engineering workspace:** five independently configured roles — Architect, Developer, Tester, Reviewer and Debugger — with separate model clients/conversations, persisted task dependencies, isolated Git worktrees, approval-gated patches, Docker test execution, regression analysis and a separately approved merge.

These modes are intentionally distinct. The regular desktop chat does not silently fan a prompt out to the five-agent system; use the **Autonomous workspace** window (or the CLI) when you want the full engineering lifecycle.

### Documentation map

- [Installation and requirements](#requirements)
- [Local model configuration](#local-llamacpp-five-independent-model-profiles)
- [CLI reference and examples](#cli)
- [MCP and IDE integration](#mcp-ide-integration)
- [Autonomous engineering lifecycle](#autonomous-engineering-lifecycle)
- [Autonomous workspace UI](#autonomous-workspace-ui)
- [Desktop application](#desktop-application)
- [Security boundaries and limitations](#security-and-honest-limitations)

## Requirements
- Python 3.12+
- Git
- Docker Engine/Desktop for sandboxed builds and tests
- OpenAI-compatible local or remote model endpoint (llama.cpp supported)

## Install

Windows (Python 3.12+, Node.js/npm for the one-time Monaco asset bootstrap):
```powershell
git clone https://github.com/selimrepo/codeagent.git
cd codeagent
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python scripts/vendor_monaco.py
python -m pip install -e ".[dev,desktop]"
codeagent-gui --workspace D:\Projects\MyProject
```

Linux (Python 3.12+, Node.js/npm for the one-time asset bootstrap, and WebKitGTK for the native window):
```bash
git clone https://github.com/selimrepo/codeagent.git
cd codeagent
python3.12 -m venv .venv
source .venv/bin/activate
python scripts/vendor_monaco.py
python -m pip install -e ".[dev,desktop]"
codeagent-gui --workspace /path/to/project
```

The desktop launcher opens the Monaco workspace in a native WebView. It does not import Tkinter or launch the legacy UI. Windows requires the WebView2 runtime; Linux requires WebKitGTK. Node.js/npm is used only to fetch and copy the pinned Monaco distribution during the initial source bootstrap; it is not used by CodeAgent at runtime.

Build sandbox: `codeagent build-sandbox`.

## Local llama.cpp: five independent model profiles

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

## Autonomous engineering lifecycle
Each role has a distinct model client and fresh conversation. If role model variables are absent, they fall back to the global model. The workflow stages unified diffs and requires explicit approval before applying them in an isolated worktree. Tester and Reviewer run concurrently after patch application; failed gates route through Debugger and a corrective Developer task. Every corrective patch requires fresh approval. Worktrees are not automatically merged into the primary checkout.

```powershell
codeagent engineering run "Refactor the rendering pipeline" --workspace D:\MyProject --allow-write --allow-shell --test-command "pytest -q"
codeagent engineering resume --workspace D:\MyProject --id RUN_ID --approve-patch --allow-write --allow-shell
codeagent engineering status --workspace D:\MyProject --id RUN_ID
codeagent semantic-graph --workspace D:\MyProject --symbol Render
```

### Compiler-backed semantic resolution
Tree-sitter provides syntax and source locations; it cannot infer full types by itself. For compiler-aware cross-file targets, configure language servers using `CODEAGENT_LSP_JAVA`, `CODEAGENT_LSP_KOTLIN`, `CODEAGENT_LSP_CPP`, `CODEAGENT_LSP_RUST`, `CODEAGENT_LSP_CSHARP`, `CODEAGENT_LSP_PYTHON`, and `CODEAGENT_LSP_TYPESCRIPT`. LSP server commands are operator-configured host processes, not Docker-sandboxed commands.




## Autonomous coding workspace (baseline + regression + merge gates)

The engineering pipeline already creates a persisted Architect → Developer → Tester/Reviewer → Debugger dependency graph and a dedicated Git worktree per run. Inspect the graph with:

```powershell
codeagent orchestrate graph --workspace D:\\MyProject
```

Before starting an autonomous change, capture the current repository test baseline from a clean primary checkout. Tests run through the constrained Docker sandbox:

```powershell
codeagent autonomous baseline --workspace D:\\MyProject --test-command "pytest -q"
codeagent engineering run "Implement the requested feature" --workspace D:\\MyProject --allow-write --allow-shell --test-command "pytest -q"
```

Review the staged patch, then explicitly approve the patch application and engineering test/review loop:

```powershell
codeagent engineering resume --workspace D:\\MyProject --id RUN_ID --approve-patch --allow-write --allow-shell
```

After the engineering run completes, run the baseline comparison against its isolated worktree (the worktree ID is reported in the engineering run state), then approve a separate merge:

```powershell
codeagent autonomous regress --workspace D:\\MyProject --id WORKTREE_ID
codeagent autonomous merge --workspace D:\\MyProject --id WORKTREE_ID --approve-merge
```

The merge gate requires a clean primary checkout, unchanged baseline HEAD, unchanged candidate HEAD since regression analysis, a candidate based on the baseline commit, and an explicit `--approve-merge`. It creates a non-fast-forward merge commit; it never silently merges a worktree. Regression detection compares recognizable failing test identifiers (including pytest FAILED/ERROR lines) against the captured baseline. An opaque non-zero test run is blocked conservatively. This is test-output regression detection, not proof of semantic correctness; keep independent review and CI enabled. If test output format does not expose stable failing test identifiers, the gate will conservatively block rather than infer equivalence.

## Desktop application

The desktop application is a Codex-style, single-model workspace backed by one OpenAI-compatible llama.cpp endpoint.

### Install and launch

```powershell
pip install -e ".[dev]"
codeagent-gui
```

Start llama.cpp separately, for example:

```powershell
llama-server.exe -m D:\Models\Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -c 16384 -ngl 99
```

Configure the endpoint through environment variables or the project-root `.env`:

```dotenv
CODEAGENT_BASE_URL=http://127.0.0.1:8080/v1
CODEAGENT_API_KEY=local
CODEAGENT_MODEL=Qwen2.5-Coder-14B-Instruct
CODEAGENT_MAX_TOKENS=8192
CODEAGENT_REQUEST_TIMEOUT=180
```

### Desktop workflow

- **Live token streaming:** Server-Sent Events from `/v1/chat/completions`; streamed text and fragmented tool calls are assembled into one conversation.
- **Per-file change review:** Model `write_file` calls are intercepted and staged as proposals. The application shows a unified diff for the selected file; no proposed content is written until accepted.
- **Accept/reject controls:** Accept or reject a selected file, or accept/reject all staged proposals. Before applying, CodeAgent re-reads the target and compares its SHA-256 snapshot so external edits are not silently overwritten. Accepted files are written atomically.
- **IDE launch:** Open the current workspace in VS Code (`code`), IntelliJ IDEA (`idea`), Android Studio (`studio`) or Unity (`unity`) when the corresponding launcher is on PATH.
- **Task execution:** Run a typed command through the existing Docker sandbox from the desktop task bar. Docker task execution is disabled until explicitly enabled.
- **Repository explorer and Git status:** Browse files and refresh the working-tree status while keeping one shared local-model conversation.
- **Explicit file context:** Attach up to eight project files to a prompt. Attachments are bounded by file and total-context limits, restricted to the active workspace, and reject common credential/key files. Attached source is marked as untrusted reference data.
- **Source control panel:** Inspect per-file diffs, stage or unstage one selected path, and commit only the staged set. Git operations use argument arrays (not shell interpolation); committing always requires a message and confirmation.
- **Command palette:** Press `Ctrl+Shift+P` to search desktop actions without navigating menus.

### Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+Shift+P` | Open command palette |
| `Ctrl+L` | Focus the chat composer |
| `Ctrl+Enter` | Send the current prompt |
| `Ctrl+N` | Start a new chat |
| `Ctrl+S` | Save the current session |
| `Ctrl+O` | Choose a project folder |
| `Ctrl+Shift+R` | Refresh explorer and Git status |
| `Escape` | Request cancellation of the active generation |

The **Source control** window previews tracked and untracked changes. Stage/unstage operations affect only the selected file. **Commit staged…** commits the already-staged set and does not automatically stage unrelated working-tree changes.

### Autonomous workspace UI

Open the **Autonomous workspace** button in the desktop header. The window exposes the complete CLI engineering flow without requiring a terminal:

1. Enter the test command and enable **Allow Docker test execution**, then choose **Capture test baseline**. The result displays the baseline commit and test exit status.
2. Describe the task, enable **Allow source patch application** and Docker test execution, then choose **Plan & generate patch**. The Architect plan, run ID, isolated worktree ID and staged unified diff appear in the Plan & Run tab.
3. Inspect the staged diff. **Approve patch + test/review** is a separate operator action; it applies the staged patch in the task worktree and starts the Tester/Reviewer loop. Corrective patches return to the same approval stage.
4. Open **Dependency DAG** to inspect persisted role tasks, their status and dependency IDs.
5. Open **Worktrees · Regression · Merge**, select the candidate worktree and choose **Run regression analysis**. The report is written to the plan/evidence view and activity log.
6. Only after reviewing the report and candidate diff, choose **Approve & merge into current branch** and confirm the second approval dialog.

The UI also supports resuming a saved run: paste its run ID into the Run ID field and choose **Load run**, then approve the pending patch or inspect its status. The window refreshes the DAG and worktree inventory after operations. Long-running model and Docker work is executed off the Tk event loop. Baseline, test, patch-application and merge permissions are separate visible gates; the merge operation is never triggered by patch approval.

### Advanced desktop controls

- **Stop generation:** Cancel an active SSE response and prevent additional tool cycles. Text received before cancellation remains in the conversation.
- **Session persistence:** Save and restore JSON conversation sessions, workspace association and pending file proposals. Session files can contain source code and tool output; store them accordingly.
- **Live inference telemetry:** Approximate time-to-first-token, generated tokens/second (estimated from streamed characters) and streamed character count. These are UI estimates, not llama.cpp server-side token counters.
- **Safe session loading:** Validate session format/version, message roles and workspace existence before restoring.

The GUI is deliberately single-model: the desktop does not fan tasks out to the five-role orchestration system. The existing CLI/MCP engineering lifecycle remains available separately. IDE launch buttons open the project; they do not claim to inject commands into an IDE's private terminal or control its debugger. For deeper in-IDE task/debug integration, use the authenticated IDE adapters described in [Universal IDE Control](integrations/README.md).

File edits are staged by default in the desktop workflow and require explicit acceptance. Shell tasks execute in the configured Docker sandbox; Docker is not a VM security boundary.


## Monaco workspace and fully offline runtime

The native desktop and optional browser workspace use the same Monaco UI. Monaco Editor 0.52.2 is served from the local CodeAgent process; the page, editor loader, editor modules and web workers are not loaded from a CDN.

For a source checkout, vendor the pinned editor once:
```bash
python scripts/vendor_monaco.py
# If the npm package is already cached, force an offline-only bootstrap:
python scripts/vendor_monaco.py --offline
# Verify the local editor distribution without network access:
python scripts/vendor_monaco.py --check
```

After vendoring, editor runtime needs no internet connection and no Node.js. The official Windows/Linux standalone packages bundle Monaco assets and the Python application. A fully disconnected machine can run those packages without npm or an asset download. The local llama.cpp endpoint must of course be running for model inference; it can also be completely local.

To run the optional browser interface instead of the native desktop:
```powershell
pip install -e ".[web]"
$env:CODEAGENT_BASE_URL = "http://127.0.0.1:8080/v1"
$env:CODEAGENT_MODEL = "your-llama-server-model"
codeagent-web --workspace D:\Projects\MyProject
```
Open `http://127.0.0.1:8765`. Conversations are stored in `.codeagent/web/workspace.sqlite3`. The browser workspace exposes project-scoped chats, single-model/five-agent modes, tool events, Docker terminal, patch review, IDE debugger controls and llama.cpp/NVIDIA telemetry.

### Web security and operational controls

- The server binds to loopback by default and rejects non-loopback Host headers and cross-origin mutations.
- File writes require `CODEAGENT_ALLOW_WRITE=true` and use SHA-256 optimistic concurrency checks plus atomic replacement. Sensitive files, symlinks, and paths outside the workspace are rejected.
- The terminal is disabled by default. Set both `CODEAGENT_WEB_ENABLE_TERMINAL=true` and `CODEAGENT_ALLOW_SHELL=true` to enable argv-only execution inside the existing constrained Docker sandbox. The container has no network, drops capabilities, applies memory/CPU/PID limits and mounts the workspace read-only. Commands remain subject to the sandbox executable allowlist.
- Five-agent mode uses the existing independent role profiles and worktree pipeline. Model requests and tool calls are recorded as durable events, the dependency graph is polled from the orchestrator database, and active jobs can be cancelled. It stages a patch and leaves it awaiting explicit approval; per-hunk selections are revalidated before application. It does not silently merge into the primary checkout.
- Token totals and VRAM are shown only when the llama.cpp metrics endpoint and NVIDIA tooling export them. Missing metrics are shown as unavailable, not fabricated.
- IDE debugger control uses authenticated loopback VS Code / JetBrains / Unity adapters. VS Code exposes debug status/start/stop and breakpoint list/add/remove; JetBrains exposes its supported debugger pause/resume/step controls. Mutations require `CODEAGENT_ALLOW_WRITE=true` and adapter-level approval. No standalone debugger is fabricated when an IDE bridge is unavailable.

The browser workspace is an optional way to open the same application UI; the native Monaco webview is the default `codeagent-gui` desktop experience. For production deployment beyond a single-user local machine, add an authenticated reverse proxy, TLS, OS-level process isolation, audit retention and a dedicated service account; do not expose this loopback development service directly to a network.


## Electron desktop runtime (0.7.0)

**The native desktop application is Electron-based.** The Electron shell hosts the existing local workspace UI and starts the Python/FastAPI service as a bundled sidecar process. Monaco remains the editor engine inside the Electron window; it is packaged locally and does not use a CDN. The optional `codeagent-web` command remains available for browser use.

### Development launch

Install the Python project and Electron dependencies from the repository root:

```powershell
py -3.12 -m pip install -e ".[dev]"
npm install
npm start -- --workspace="D:\Projects\MyProject"
```

On Linux, use `python3 -m pip install -e ".[dev]"` and `npm start -- --workspace=/path/to/project`.

### Standalone packages

- Windows: `./scripts/build_windows.ps1` creates a Windows NSIS installer under `release/electron`.
- Linux: `bash scripts/build_linux.sh` creates a portable `linux-unpacked` directory and `release/CodeAgent-Linux-x86_64.tar.gz` (no AppImage/FUSE runtime).
- The Python API server is bundled as an onedir sidecar under Electron resources. Packaged users do not need Python, Node.js, npm, WebView2, WebKitGTK, or FUSE. Electron supplies Chromium and Node.js; the Python runtime is bundled with the sidecar.
- Monaco's local loader, modules and workers are included in the backend bundle. The app can run without internet access after packaging; model inference still requires the configured local or reachable OpenAI-compatible model endpoint. Linux distributions must still provide the standard shared libraries required by Chromium/Electron (including the distro's glibc and graphics stack); Electron cannot be made independent of the host OS ABI.

### Preserved workspace capabilities

Electron is a shell migration, not a replacement backend. It loads the same workspace frontend and FastAPI routes, preserving the existing editor, project explorer, chat/session persistence, single- and five-agent workflows, live job events, patch/hunk review and approval gates, terminal policy controls, Git operations, IDE adapters, model telemetry and local llama.cpp configuration. Existing CLI and MCP entry points remain separate and unchanged.

The native **File → Open Workspace…** command restarts the local backend against the selected project directory. The workspace now includes a command palette (`Ctrl+P`), quick access to loaded files and commands, and collapsible Explorer/Assistant panels (`Ctrl+Shift+E` / `Ctrl+Shift+B`). Electron runs with context isolation enabled, Node integration disabled, and a restricted preload bridge. The Python API remains bound to loopback and retains its existing path, origin, write-approval and terminal safeguards.

For the current desktop release, use the Electron installer or portable Linux tarball generated by the build scripts. The older pywebview launcher is no longer the packaged desktop entry point.
