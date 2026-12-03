"""Native Windows desktop UI implemented with Python's bundled Tkinter.

This module deliberately has no GTK/PyGObject dependency. Tkinter is included in
the official Windows Python distribution and is bundled into the standalone build.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit
import urllib.request

from .desktop_monitor import latest_engineering_run, parse_prometheus_metrics, token_totals

ROLES = ("architect", "developer", "tester", "reviewer", "debugger")
ROLE_LABELS = {
    "architect": "Architect — system design",
    "developer": "Developer — code generation",
    "tester": "Tester — test analysis",
    "reviewer": "Reviewer — independent review",
    "debugger": "Debugger — root-cause analysis",
}


def config_path() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home())) if os.name == "nt" else Path.home() / ".config"
    return base / "CodeAgent" / "desktop.json"


def read_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip().strip('"').strip("'")
    return result


def write_env(path: Path, values: dict[str, str]) -> None:
    current = read_env(path)
    current.update({k: v for k, v in values.items() if v is not None})
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".env.tmp")
    temp.write_text(
        "# CodeAgent desktop configuration. Keep this file private.\n"
        + "".join(f'{k}="{v.replace(chr(34), chr(92) + chr(34))}"\n'
                  for k, v in sorted(current.items())),
        encoding="utf-8",
    )
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(path)


def initial_workspace() -> Path:
    try:
        saved = json.loads(config_path().read_text(encoding="utf-8")).get("workspace")
        if saved and Path(saved).is_dir():
            return Path(saved).resolve()
    except (OSError, ValueError, TypeError):
        pass
    return Path.cwd().resolve()


class CodeAgentDesktop(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("CodeAgent — Engineering Studio")
        self.geometry("1320x900")
        self.minsize(1000, 680)
        self.configure(bg="#0b1020")
        self.root = initial_workspace()
        self.env_path = self.root / ".env"
        self.env = read_env(self.env_path)
        self.entries: dict[str, ttk.Entry] = {}
        self.queue: queue.Queue = queue.Queue()
        self.busy = False
        self.server: subprocess.Popen | None = None
        self.run_id = ""
        self._style()
        self._build()
        self.after(100, self._drain_queue)
        self.after(3000, self._monitor)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background="#10182b", foreground="#e7ecf5", fieldbackground="#0b1425")
        style.configure("TFrame", background="#0b1020")
        style.configure("Card.TLabelframe", background="#121d32", foreground="#dce7fb",
                        bordercolor="#263a5c", padding=12)
        style.configure("Card.TLabelframe.Label", background="#121d32", foreground="#8bb7ff",
                        font=("Segoe UI", 10, "bold"))
        style.configure("TLabel", background="#0b1020", foreground="#e7ecf5")
        style.configure("Muted.TLabel", background="#0b1020", foreground="#91a0ba")
        style.configure("TButton", padding=8)
        style.configure("Accent.TButton", background="#316bd6", foreground="white", padding=9)
        style.configure("TEntry", padding=6)
        style.configure("TNotebook", background="#0b1020", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(16, 9), background="#15233a", foreground="#dce7fb")
        style.map("TNotebook.Tab", background=[("selected", "#316bd6")])

    def _build(self) -> None:
        header = ttk.Frame(self, padding=(18, 12))
        header.pack(fill="x")
        ttk.Label(header, text="CODEAGENT", font=("Segoe UI", 19, "bold"),
                  foreground="#8bb7ff").pack(side="left")
        self.workspace_label = ttk.Label(header, text=str(self.root), style="Muted.TLabel")
        self.workspace_label.pack(side="right")
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.dashboard = ttk.Frame(self.tabs, padding=16)
        self.models = ttk.Frame(self.tabs, padding=16)
        self.tasks = ttk.Frame(self.tabs, padding=16)
        self.settings = ttk.Frame(self.tabs, padding=16)
        self.tabs.add(self.dashboard, text="Overview")
        self.tabs.add(self.models, text="Model profiles")
        self.tabs.add(self.tasks, text="Engineering tasks")
        self.tabs.add(self.settings, text="Runtime settings")
        self._build_dashboard()
        self._build_models()
        self._build_tasks()
        self._build_settings()
        footer = ttk.Frame(self, padding=(18, 6))
        footer.pack(fill="x")
        self.status = ttk.Label(footer, text="● NATIVE WINDOWS — TKINTER", style="Muted.TLabel")
        self.status.pack(side="left")
        ttk.Button(footer, text="Save configuration", command=self._save).pack(side="right")

    def _card(self, parent, title: str) -> ttk.Labelframe:
        card = ttk.LabelFrame(parent, text=title, style="Card.TLabelframe")
        card.pack(fill="x", pady=7)
        return card

    def _field(self, parent, label: str, key: str, default: str = "", width: int = 72) -> ttk.Entry:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=29).pack(side="left")
        entry = ttk.Entry(row, width=width)
        entry.pack(side="left", fill="x", expand=True)
        entry.insert(0, self.env.get(key, default))
        self.entries[key] = entry
        return entry

    def _text(self, parent, height: int = 9) -> tk.Text:
        widget = tk.Text(parent, height=height, bg="#09111f", fg="#c7d6ed",
                         insertbackground="white", relief="flat", wrap="word")
        widget.pack(fill="both", expand=True, pady=5)
        return widget

    def _build_dashboard(self) -> None:
        ttk.Label(self.dashboard, text="Engineering command center",
                  font=("Segoe UI", 20, "bold")).pack(anchor="w", pady=(0, 8))
        ttk.Label(self.dashboard, text="Five isolated AI roles · local models · human-approved patches",
                  style="Muted.TLabel").pack(anchor="w")
        workspace = self._card(self.dashboard, "Project workspace")
        row = ttk.Frame(workspace); row.pack(fill="x")
        self.workspace_entry = ttk.Entry(row)
        self.workspace_entry.insert(0, str(self.root))
        self.workspace_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(row, text="Browse…", command=self._choose_workspace).pack(side="left")
        task = self._card(self.dashboard, "Start an engineering task")
        self.task_entry = ttk.Entry(task)
        self.task_entry.insert(0, "")
        self.task_entry.pack(fill="x", pady=4)
        self.task_entry.configure()
        self.task_entry.insert(0, "Describe the change for Architect and Developer…")
        self.test_entry = ttk.Entry(task)
        self.test_entry.insert(0, "Optional test command, e.g. pytest -q")
        self.test_entry.pack(fill="x", pady=4)
        actions = ttk.Frame(task); actions.pack(fill="x")
        ttk.Button(actions, text="Run engineering task", style="Accent.TButton",
                   command=self._start_task).pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Probe model endpoints", command=self._probe).pack(side="left")
        self.telemetry = ttk.Label(self.dashboard, text="Waiting for telemetry…", style="Muted.TLabel")
        self.telemetry.pack(anchor="w", pady=8)
        graph = self._card(self.dashboard, "Five-agent execution graph")
        self.graph = ttk.Label(graph, text="Architect → Developer → (Tester ∥ Reviewer) → Debugger",
                               font=("Segoe UI", 11, "bold"), foreground="#8bb7ff")
        self.graph.pack(anchor="w")
        self.log = self._text(self.dashboard, 12)

    def _build_models(self) -> None:
        ttk.Label(self.models, text="Independent role model profiles",
                  font=("Segoe UI", 18, "bold")).pack(anchor="w", pady=(0, 8))
        defaults = self._card(self.models, "Default OpenAI-compatible endpoint")
        for label, key, value in [
            ("Base URL", "CODEAGENT_BASE_URL", "http://127.0.0.1:8080/v1"),
            ("Model ID", "CODEAGENT_MODEL", "local-model"),
            ("API key", "CODEAGENT_API_KEY", "local"),
            ("Max tokens", "CODEAGENT_MAX_TOKENS", "4096"),
        ]:
            self._field(defaults, label, key, value)
        for role in ROLES:
            card = self._card(self.models, ROLE_LABELS[role])
            prefix = f"CODEAGENT_{role.upper()}_"
            self._field(card, "Endpoint override", prefix + "BASE_URL")
            self._field(card, "Model ID override", prefix + "MODEL")
            self._field(card, "API key override", prefix + "API_KEY")
            self._field(card, "Max tokens", prefix + "MAX_TOKENS")
        ttk.Button(self.models, text="Save and probe all roles", style="Accent.TButton",
                   command=self._probe).pack(anchor="w", pady=8)

    def _build_tasks(self) -> None:
        ttk.Label(self.tasks, text="Engineering task lifecycle",
                  font=("Segoe UI", 18, "bold")).pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(self.tasks); row.pack(fill="x")
        ttk.Label(row, text="Run ID").pack(side="left")
        self.run_entry = ttk.Entry(row, width=52); self.run_entry.pack(side="left", padx=8)
        ttk.Button(row, text="Load status", command=self._load_status).pack(side="left")
        ttk.Button(row, text="Approve staged patch…", style="Accent.TButton",
                   command=self._approve).pack(side="left", padx=8)
        self.task_output = self._text(self.tasks, 20)

    def _build_settings(self) -> None:
        ttk.Label(self.settings, text="Runtime and llama.cpp server",
                  font=("Segoe UI", 18, "bold")).pack(anchor="w", pady=(0, 8))
        card = self._card(self.settings, "llama-server process")
        for label, key, default in [
            ("llama-server.exe path", "CODEAGENT_LLAMA_SERVER", ""),
            ("GGUF model path", "CODEAGENT_LLAMA_MODEL", ""),
            ("Port", "CODEAGENT_LLAMA_PORT", "8080"),
            ("Context length", "CODEAGENT_LLAMA_CONTEXT", "8192"),
            ("GPU layers (-ngl)", "CODEAGENT_LLAMA_GPU_LAYERS", "99"),
        ]:
            self._field(card, label, key, default)
        row = ttk.Frame(card); row.pack(fill="x", pady=6)
        ttk.Button(row, text="Start server", command=self._start_server).pack(side="left")
        ttk.Button(row, text="Stop server", command=self._stop_server).pack(side="left", padx=8)
        self.server_status = ttk.Label(card, text="No managed server")
        self.server_status.pack(anchor="w")
        ttk.Label(self.settings, text="Server binds to 127.0.0.1. GGUF files are never downloaded automatically.",
                  style="Muted.TLabel").pack(anchor="w", pady=8)

    def _save(self) -> None:
        self.root = Path(self.workspace_entry.get().strip()).expanduser().resolve()
        if not self.root.is_dir():
            messagebox.showerror("CodeAgent", "Workspace directory does not exist.")
            return
        self.env_path = self.root / ".env"
        write_env(self.env_path, {key: entry.get().strip() for key, entry in self.entries.items()})
        cfg = config_path(); cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"workspace": str(self.root)}, indent=2), encoding="utf-8")
        self.workspace_label.configure(text=str(self.root))
        self.env = read_env(self.env_path)
        self._log(f"Configuration saved to {self.env_path}")

    def _choose_workspace(self) -> None:
        selected = filedialog.askdirectory(initialdir=str(self.root))
        if selected:
            self.workspace_entry.delete(0, "end"); self.workspace_entry.insert(0, selected)
            self._save()

    def _command(self, *args: str) -> list[str]:
        bundled = Path(sys.executable).with_name("codeagent.exe")
        if getattr(sys, "frozen", False) and bundled.is_file():
            return [str(bundled), *args]
        return [sys.executable, "-m", "codeagent.cli", *args]

    def _run(self, args: list[str], callback=None) -> None:
        if self.busy:
            messagebox.showinfo("CodeAgent", "Another background operation is running.")
            return
        self._save()
        self.busy = True
        self.status.configure(text="● WORKING")
        def worker():
            try:
                proc = subprocess.Popen(self._command(*args), cwd=self.root, env={**os.environ, **self.env},
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                lines = []
                assert proc.stdout
                for line in proc.stdout:
                    lines.append(line)
                    self.queue.put(("log", line.rstrip()))
                code = proc.wait()
                output = "".join(lines)
            except Exception as exc:
                code, output = 1, f"{type(exc).__name__}: {exc}"
            self.queue.put(("done", code, output, callback))
        threading.Thread(target=worker, daemon=True).start()

    def _start_task(self) -> None:
        task = self.task_entry.get().strip()
        if not task or task.startswith("Describe the change"):
            messagebox.showwarning("CodeAgent", "Enter an engineering task.")
            return
        args = ["engineering", "run", task, "--workspace", str(self.root), "--allow-write"]
        test = self.test_entry.get().strip()
        if test and not test.startswith("Optional test"):
            args += ["--allow-shell", "--test-command", test]
        self._run(args, "task")

    def _probe(self) -> None:
        self._run(["models"], "models")

    def _load_status(self) -> None:
        run_id = self.run_entry.get().strip()
        if run_id:
            self._run(["engineering", "status", "--workspace", str(self.root), "--id", run_id], "status")
        else:
            messagebox.showwarning("CodeAgent", "Enter a run ID.")

    def _approve(self) -> None:
        run_id = self.run_entry.get().strip()
        if not run_id:
            messagebox.showwarning("CodeAgent", "Load a run and inspect its patch preview first.")
            return
        if not messagebox.askyesno("Explicit patch approval",
            "Apply the staged patch in its isolated worktree and continue test/review gates?"):
            return
        self._run(["engineering", "resume", "--workspace", str(self.root), "--id", run_id,
                   "--approve-patch", "--allow-write", "--allow-shell"], "status")

    def _start_server(self) -> None:
        self._save()
        if self.server and self.server.poll() is None:
            messagebox.showinfo("CodeAgent", "Managed llama-server is already running.")
            return
        binary = Path(self.entries["CODEAGENT_LLAMA_SERVER"].get()).expanduser()
        model = Path(self.entries["CODEAGENT_LLAMA_MODEL"].get()).expanduser()
        try:
            port = int(self.entries["CODEAGENT_LLAMA_PORT"].get())
            context = int(self.entries["CODEAGENT_LLAMA_CONTEXT"].get())
            layers = int(self.entries["CODEAGENT_LLAMA_GPU_LAYERS"].get())
            if not binary.is_file() or not model.is_file():
                raise ValueError("Select an existing llama-server.exe and GGUF file.")
            if not 1 <= port <= 65535 or not 256 <= context <= 1048576 or not 0 <= layers <= 999:
                raise ValueError("Port, context or GPU-layer setting is out of range.")
            self.server = subprocess.Popen([str(binary), "-m", str(model), "--host", "127.0.0.1",
                "--port", str(port), "-c", str(context), "-ngl", str(layers)],
                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.server_status.configure(text=f"Running PID {self.server.pid} · port {port}")
            threading.Thread(target=self._stream_server, daemon=True).start()
        except (OSError, ValueError) as exc:
            messagebox.showerror("llama-server", str(exc))

    def _stream_server(self) -> None:
        assert self.server and self.server.stdout
        for line in self.server.stdout:
            self.queue.put(("log", "[llama-server] " + line.rstrip()))
        code = self.server.wait()
        self.queue.put(("server-exit", code))

    def _stop_server(self) -> None:
        if self.server and self.server.poll() is None:
            self.server.terminate()
            self.server_status.configure(text="Stopping managed server…")
        else:
            self.server_status.configure(text="No managed server is running.")

    def _log(self, line: str) -> None:
        self.log.insert("end", line + "\n")
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 1500:
            self.log.delete("1.0", f"{lines - 1500}.0")
        self.log.see("end")

    def _drain_queue(self) -> None:
        try:
            while True:
                item = self.queue.get_nowait()
                if item[0] == "log":
                    self._log(item[1])
                elif item[0] == "done":
                    _, code, output, callback = item
                    self.busy = False
                    self.status.configure(text="● NATIVE WINDOWS — TKINTER")
                    self.task_output.delete("1.0", "end")
                    self.task_output.insert("end", f"Exit code: {code}\n\n{output}")
                    if callback == "task":
                        try:
                            data = json.loads(output)
                            self.run_id = data.get("id", "")
                            if self.run_id:
                                self.run_entry.delete(0, "end"); self.run_entry.insert(0, self.run_id)
                                self.tabs.select(self.tasks)
                        except (ValueError, AttributeError):
                            pass
                    if code:
                        messagebox.showwarning("CodeAgent", "Operation failed. See output/log.")
                elif item[0] == "server-exit":
                    self.server_status.configure(text=f"llama-server exited · code {item[1]}")
                elif item[0] == "monitor":
                    snapshot = item[1]
                    tokens = snapshot.get("tokens", {})
                    prompt = tokens.get("prompt_tokens")
                    generated = tokens.get("generated_tokens")
                    prompt_text = f"{prompt:,.0f}" if prompt is not None else "not exported"
                    generated_text = f"{generated:,.0f}" if generated is not None else "not exported"
                    self.telemetry.configure(
                        text=f"GPU: {snapshot.get('gpu')}  |  llama.cpp: {snapshot.get('health')}  |  "
                             f"prompt tokens: {prompt_text}  |  generated tokens: {generated_text}"
                    )
                    run = snapshot.get("run")
                    if run:
                        states = run.get("role_states", {})
                        roles = "  ·  ".join(
                            f"{role.title()}: {states.get(role, {}).get('status', 'queued')}"
                            for role in ("architect", "developer", "tester", "reviewer", "debugger")
                        )
                        self.graph.configure(
                            text=f"{run.get('id', '')} · {run.get('phase', 'unknown')}\n{roles}"
                        )
                    else:
                        self.graph.configure(text="No persisted engineering run yet.")
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def _monitor(self) -> None:
        def collect():
            snapshot = {"run": latest_engineering_run(self.root), "gpu": "unavailable",
                        "health": "not detected", "tokens": {"prompt_tokens": None, "generated_tokens": None}}
            try:
                gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                    "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=1.5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if gpu.returncode == 0:
                    snapshot["gpu"] = gpu.stdout.strip().splitlines()[0]
            except (OSError, subprocess.SubprocessError, IndexError):
                pass
            base = self.env.get("CODEAGENT_BASE_URL", "http://127.0.0.1:8080/v1")
            parsed = urlsplit(base)
            if parsed.scheme and parsed.netloc:
                root_url = f"{parsed.scheme}://{parsed.netloc}"
                try:
                    with urllib.request.urlopen(root_url + "/metrics", timeout=1.2) as response:
                        metrics = parse_prometheus_metrics(response.read(2_000_000).decode("utf-8", "replace"))
                    snapshot["tokens"] = token_totals(metrics)
                    snapshot["health"] = "reachable"
                except (OSError, ValueError):
                    pass
            self.queue.put(("monitor", snapshot))
        threading.Thread(target=collect, daemon=True).start()
        self.after(3000, self._monitor)

    def _close(self) -> None:
        if self.server and self.server.poll() is None:
            self.server.terminate()
        self.destroy()


def main() -> None:
    app = CodeAgentDesktop()
    app.mainloop()


if __name__ == "__main__":
    main()
