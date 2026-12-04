"""Codex-like single-model workspace with streaming, staged edits and IDE launchers."""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import os
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import httpx

from .config import Settings
from .ide_control import IDEControlClient
from .safety import resolve_workspace_path
from .tools import build_registry
from .context import build_context_block
from .git_changes import commit_staged, diff_for_path, list_changes, stage_path, unstage_path

SYSTEM_PROMPT = """You are CodeAgent, a senior software engineer using one local model.
Inspect before editing. For every file modification call write_file with the COMPLETE
new file content. The desktop intercepts write_file and stages a reviewable proposal;
it does not modify disk until the user accepts it. Use focused changes, preserve project
conventions, and explain trade-offs. Never claim tests ran without tool evidence.
Never access secrets, leave the workspace, or run destructive commands. Shell execution
is available only when explicitly enabled by the user. You are one model, not multiple agents."""


class CodexDesktop(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("CodeAgent")
        self.geometry("1560x960")
        self.minsize(1100, 720)
        self.configure(bg="#111318")
        self.settings = Settings()
        self.workspace = self.settings.workspace.expanduser().resolve()
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.cancel_event = threading.Event()
        self.turn_started = 0.0
        self.first_token_at = 0.0
        self.stream_chars = 0
        self.messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.proposals: dict[str, dict] = {}
        self.selected_proposal: str | None = None
        self.context_files: list[str] = []
        self._style()
        self._layout()
        self._bind_shortcuts()
        self.refresh_files()
        self.refresh_diff()
        self.after(60, self._drain)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _style(self) -> None:
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background="#191b20", foreground="#e8e9ed", fieldbackground="#22252c")
        s.configure("TFrame", background="#191b20")
        s.configure("TLabel", background="#191b20", foreground="#e8e9ed")
        s.configure("Muted.TLabel", background="#191b20", foreground="#969ba7")
        s.configure("TButton", background="#292d36", foreground="#e8e9ed", borderwidth=0, padding=7)
        s.map("TButton", background=[("active", "#383e4a")])
        s.configure("Accent.TButton", background="#2563eb", foreground="#ffffff", padding=8)
        s.map("Accent.TButton", background=[("active", "#1d4ed8")])
        s.configure("Treeview", background="#17191e", fieldbackground="#17191e",
                    foreground="#d7d9df", borderwidth=0, rowheight=24)
        s.configure("Treeview.Heading", background="#20232a", foreground="#aeb4c0")

    def _layout(self) -> None:
        top = ttk.Frame(self, padding=(14, 9))
        top.pack(fill="x")
        ttk.Label(top, text="◈ CODEAGENT", font=("Segoe UI", 15, "bold"),
                  foreground="#9bbcff").pack(side="left")
        self.path_label = ttk.Label(top, text=str(self.workspace), style="Muted.TLabel")
        self.path_label.pack(side="left", padx=18)
        ttk.Button(top, text="Source control", command=self.open_source_control).pack(side="right", padx=4)
        ttk.Button(top, text="Open project", command=self.choose_workspace).pack(side="right")
        ttk.Button(top, text="Autonomous workspace", command=self.open_autonomous_workspace,
                   style="Accent.TButton").pack(side="right", padx=6)
        ttk.Button(top, text="Load session", command=self.load_session).pack(side="right", padx=4)
        ttk.Button(top, text="Save session", command=self.save_session).pack(side="right", padx=4)
        ttk.Button(top, text="New chat", command=self.new_chat).pack(side="right", padx=6)

        idebar = ttk.Frame(self, padding=(10, 0, 10, 8))
        idebar.pack(fill="x")
        ttk.Label(idebar, text="OPEN IN IDE", style="Muted.TLabel").pack(side="left", padx=(0, 10))
        for label, command in (("VS Code", "code"), ("IntelliJ IDEA", "idea"),
                               ("Android Studio", "studio"), ("Unity", "unity")):
            ttk.Button(idebar, text=label, command=lambda c=command: self.open_ide(c)).pack(side="left", padx=3)
        ttk.Label(idebar, text="Run task in Docker sandbox:", style="Muted.TLabel").pack(side="left", padx=(18, 6))
        self.task_entry = ttk.Entry(idebar)
        self.task_entry.pack(side="left", fill="x", expand=True)
        self.task_entry.insert(0, "pytest -q")
        ttk.Button(idebar, text="Run", command=self.run_task).pack(side="left", padx=6)

        ide_actions = ttk.Frame(self, padding=(10, 0, 10, 8))
        ide_actions.pack(fill="x")
        ttk.Label(ide_actions, text="IDE BRIDGE", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.ide_name = tk.StringVar(value="vscode")
        ttk.Combobox(ide_actions, textvariable=self.ide_name, values=("vscode", "jetbrains", "unity"),
                     state="readonly", width=12).pack(side="left", padx=3)
        self.ide_command = ttk.Entry(ide_actions, width=34)
        self.ide_command.pack(side="left", padx=3)
        self.ide_command.insert(0, "vscode.tasks.list")
        self.ide_arguments = ttk.Entry(ide_actions)
        self.ide_arguments.pack(side="left", fill="x", expand=True, padx=3)
        self.ide_arguments.insert(0, "{}")
        self.allow_ide_mutations = tk.BooleanVar(value=False)
        ttk.Checkbutton(ide_actions, text="Allow IDE mutations", variable=self.allow_ide_mutations).pack(side="left", padx=5)
        ttk.Button(ide_actions, text="Execute in IDE", command=self.run_ide_command).pack(side="left", padx=3)
        ttk.Button(ide_actions, text="IDE health", command=self.check_ide_health).pack(side="left", padx=3)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        left = ttk.Frame(body, width=245)
        left.pack(side="left", fill="y", padx=(0, 8))
        left.pack_propagate(False)
        ttk.Label(left, text="EXPLORER", style="Muted.TLabel").pack(anchor="w", padx=7, pady=6)
        self.files = ttk.Treeview(left, show="tree", selectmode="browse")
        self.files.pack(fill="both", expand=True)
        self.files.bind("<<TreeviewOpen>>", self._expand_tree)
        self.files.bind("<Double-1>", self.open_selected)
        ttk.Button(left, text="Refresh files", command=self.refresh_files).pack(fill="x", pady=6)

        center = ttk.Frame(body)
        center.pack(side="left", fill="both", expand=True)
        self.chat = tk.Text(center, bg="#111318", fg="#e5e7eb", insertbackground="white",
                            relief="flat", wrap="word", padx=20, pady=16, font=("Segoe UI", 10),
                            spacing1=3, spacing3=8, state="disabled")
        self.chat.pack(fill="both", expand=True)
        for tag, color in (("user", "#a8c7ff"), ("assistant", "#8ee0b2"),
                           ("body", "#e5e7eb"), ("tool", "#e5b86b"),
                           ("error", "#ff8b8b"), ("stream", "#c8d2e4")):
            self.chat.tag_configure(tag, foreground=color)
        composer = ttk.Frame(center, padding=(6, 7))
        composer.pack(fill="x")
        permissions = ttk.Frame(composer)
        permissions.pack(fill="x", pady=(0, 6))
        self.allow_write = tk.BooleanVar(value=True)
        self.allow_shell = tk.BooleanVar(value=False)
        ttk.Checkbutton(permissions, text="Stage file edits for review", variable=self.allow_write).pack(side="left")
        ttk.Checkbutton(permissions, text="Allow Docker task execution", variable=self.allow_shell).pack(side="left", padx=12)
        self.send_button = ttk.Button(permissions, text="Send ↑", style="Accent.TButton", command=self.send)
        self.send_button.pack(side="right")
        self.cancel_button = ttk.Button(permissions, text="Stop ■", command=self.cancel_generation, state="disabled")
        self.cancel_button.pack(side="right", padx=6)
        context_bar = ttk.Frame(composer)
        context_bar.pack(fill="x", pady=(0, 5))
        self.context_label = ttk.Label(context_bar, text="Context · no files attached", style="Muted.TLabel")
        self.context_label.pack(side="left")
        ttk.Button(context_bar, text="＋ Attach files", command=self.attach_context_files).pack(side="right", padx=3)
        ttk.Button(context_bar, text="Clear context", command=self.clear_context_files).pack(side="right", padx=3)
        self.prompt = tk.Text(composer, height=4, bg="#22252c", fg="#f2f3f5",
                              insertbackground="white", relief="flat", wrap="word",
                              padx=11, pady=9, font=("Segoe UI", 10))
        self.prompt.pack(fill="x")
        self.prompt.bind("<Control-Return>", lambda _e: self.send())

        right = ttk.Frame(body, width=360)
        right.pack(side="right", fill="y", padx=(8, 0))
        right.pack_propagate(False)
        ttk.Label(right, text="PENDING FILE CHANGES", style="Muted.TLabel").pack(anchor="w", padx=6, pady=6)
        self.change_list = tk.Listbox(right, bg="#17191e", fg="#e5e7eb",
                                      selectbackground="#334b70", relief="flat", height=7)
        self.change_list.pack(fill="x")
        self.change_list.bind("<<ListboxSelect>>", self.select_proposal)
        actions = ttk.Frame(right)
        actions.pack(fill="x", pady=6)
        ttk.Button(actions, text="Accept file", style="Accent.TButton",
                   command=self.accept_proposal).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ttk.Button(actions, text="Reject file", command=self.reject_proposal).pack(side="left", expand=True, fill="x", padx=(3, 0))
        ttk.Button(right, text="Accept all", command=self.accept_all).pack(fill="x", pady=(0, 3))
        ttk.Button(right, text="Reject all", command=self.reject_all).pack(fill="x", pady=(0, 7))
        ttk.Label(right, text="FILE DIFF PREVIEW", style="Muted.TLabel").pack(anchor="w", padx=6, pady=4)
        self.diff = tk.Text(right, bg="#111318", fg="#d5d9e2", relief="flat",
                            wrap="none", font=("Consolas", 8), padx=7, pady=7)
        self.diff.pack(fill="both", expand=True)
        self.diff.tag_configure("add", foreground="#8ee0b2")
        self.diff.tag_configure("del", foreground="#ff9292")
        self.diff.tag_configure("hunk", foreground="#8bbcff")

        footer = ttk.Frame(self, padding=(12, 4))
        footer.pack(fill="x")
        self.status = ttk.Label(footer, text="● READY · ONE LLAMA.CPP MODEL", style="Muted.TLabel")
        self.status.pack(side="left")
        self.telemetry = ttk.Label(footer, text="TTFT -- · 0 tok/s · 0 chars", style="Muted.TLabel")
        self.telemetry.pack(side="left", padx=18)
        self.model_label = ttk.Label(footer, text=f"{self.settings.model} · {self.settings.base_url}",
                                     style="Muted.TLabel")
        self.model_label.pack(side="right")

    def _append(self, label: str, content: str, tag: str) -> None:
        self.chat.configure(state="normal")
        self.chat.insert("end", label + "\n", tag)
        self.chat.insert("end", content.rstrip() + "\n\n", "body" if tag not in {"error"} else "error")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _stream_token(self, token: str) -> None:
        self.chat.configure(state="normal")
        self.chat.insert("end", token, "stream")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def new_chat(self) -> None:
        if self.busy:
            return
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT + f"\nWorkspace: {self.workspace}"}]
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self._append("CodeAgent", "New conversation · one local model.", "assistant")

    def save_session(self) -> None:
        if self.busy:
            messagebox.showwarning("Session", "Stop the active generation before saving.")
            return
        path = filedialog.asksaveasfilename(initialdir=str(self.workspace), defaultextension=".json",
            filetypes=[("CodeAgent session", "*.json")], title="Save conversation")
        if not path:
            return
        payload = {"format": "codeagent-session", "version": 1, "workspace": str(self.workspace),
                   "model": self.settings.model, "messages": self.messages,
                   "pending_proposals": self.proposals, "context_files": self.context_files}
        try:
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self.status.configure(text=f"SESSION SAVED · {Path(path).name}")
        except OSError as exc:
            messagebox.showerror("Save session failed", str(exc))

    def load_session(self) -> None:
        if self.busy:
            messagebox.showwarning("Session", "Stop the active generation before loading.")
            return
        path = filedialog.askopenfilename(initialdir=str(self.workspace),
            filetypes=[("CodeAgent session", "*.json")], title="Load conversation")
        if not path:
            return
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            if payload.get("format") != "codeagent-session" or payload.get("version") != 1:
                raise ValueError("Unsupported session format or version")
            messages = payload.get("messages")
            if not isinstance(messages, list) or not messages or not isinstance(messages[0], dict) or messages[0].get("role") != "system":
                raise ValueError("Session does not contain a valid conversation")
            if any(not isinstance(m, dict) or m.get("role") not in {"system", "user", "assistant", "tool"} for m in messages):
                raise ValueError("Session contains an invalid message")
            workspace = Path(payload.get("workspace", self.workspace)).expanduser().resolve()
            if workspace != self.workspace and not messagebox.askyesno(
                    "Change workspace", f"Load this session's workspace?\n{workspace}"):
                return
            if not workspace.is_dir():
                raise ValueError(f"Session workspace does not exist: {workspace}")
            self.workspace = workspace
            self.settings.workspace = workspace
            self.path_label.configure(text=str(workspace))
            self.messages = messages
            proposals = payload.get("pending_proposals", {})
            if not isinstance(proposals, dict):
                raise ValueError("Session proposals must be an object")
            for relpath, proposal in proposals.items():
                if (not isinstance(relpath, str) or not isinstance(proposal, dict)
                        or not isinstance(proposal.get("content"), str)
                        or not isinstance(proposal.get("original"), str)
                        or not isinstance(proposal.get("exists"), bool)
                        or (proposal.get("digest") is not None and not isinstance(proposal.get("digest"), str))):
                    raise ValueError("Session contains an invalid pending file proposal")
            context_files = payload.get("context_files", [])
            if (not isinstance(context_files, list)
                    or any(not isinstance(item, str) for item in context_files)):
                raise ValueError("Session context_files must be a list of workspace-relative paths")
            self.context_files = context_files
            self._update_context_label()
            self.proposals = proposals
            self.chat.configure(state="normal")
            self.chat.delete("1.0", "end")
            for item in messages[1:]:
                role = item.get("role")
                if role == "user":
                    self.chat.insert("end", "You\n", "user")
                    self.chat.insert("end", str(item.get("content", "")) + "\n\n", "body")
                elif role == "assistant" and item.get("content"):
                    self.chat.insert("end", "CodeAgent\n", "assistant")
                    self.chat.insert("end", str(item["content"]) + "\n\n", "body")
            self.chat.configure(state="disabled")
            self._refresh_proposal_list()
            self.refresh_files()
            self.refresh_diff()
            self.status.configure(text=f"SESSION LOADED · {Path(path).name}")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("Load session failed", str(exc))

    def cancel_generation(self) -> None:
        if self.busy:
            self.cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self.status.configure(text="STOP REQUESTED · WAITING FOR STREAM")

    def choose_workspace(self) -> None:
        selected = filedialog.askdirectory(initialdir=str(self.workspace))
        if selected:
            self.workspace = Path(selected).resolve()
            self.settings.workspace = self.workspace
            self.context_files.clear()
            self._update_context_label()
            self.path_label.configure(text=str(self.workspace))
            self.new_chat()
            self.refresh_files()
            self.refresh_diff()

    def refresh_files(self) -> None:
        self.files.delete(*self.files.get_children())
        root = self.files.insert("", "end", text=self.workspace.name or str(self.workspace),
                                 values=[str(self.workspace)], open=True)
        self._populate(root, self.workspace, 0)

    def _populate(self, parent: str, folder: Path, depth: int) -> None:
        if depth > 2:
            return
        try:
            for item in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())):
                if item.name in {".git", ".venv", "venv", "node_modules", "__pycache__", ".codeagent", "dist", "build"}:
                    continue
                node = self.files.insert(parent, "end", text=item.name, values=[str(item)])
                if item.is_dir():
                    self.files.insert(node, "end", text="…", values=["__placeholder__"])
        except OSError:
            pass

    def _expand_tree(self, _event) -> None:
        node = self.files.focus()
        vals = self.files.item(node, "values")
        if not vals or vals[0] == "__placeholder__":
            return
        folder = Path(vals[0])
        if folder.is_dir():
            self.files.delete(*self.files.get_children(node))
            self._populate(node, folder, len(folder.relative_to(self.workspace).parts) + 1)

    def open_selected(self, _event=None) -> None:
        vals = self.files.item(self.files.focus(), "values")
        if not vals or vals[0] == "__placeholder__":
            return
        path = Path(vals[0])
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                messagebox.showerror("Open file", str(exc))
                return
            win = tk.Toplevel(self)
            win.title(str(path.relative_to(self.workspace)))
            win.geometry("900x650")
            view = tk.Text(win, bg="#111318", fg="#e5e7eb", wrap="none", font=("Consolas", 10))
            view.pack(fill="both", expand=True)
            view.insert("1.0", content)
            view.configure(state="disabled")

    def open_ide(self, command: str) -> None:
        executable = shutil.which(command)
        if not executable:
            messagebox.showwarning("IDE not found", f"'{command}' was not found on PATH. Add its launcher to PATH, then retry.")
            return
        try:
            subprocess.Popen([executable, str(self.workspace)], cwd=self.workspace)
            self.status.configure(text=f"OPENED IN {command.upper()}")
        except OSError as exc:
            messagebox.showerror("IDE launch failed", str(exc))

    def run_task(self) -> None:
        command = self.task_entry.get().strip()
        if not command or self.busy:
            return
        if not self.allow_shell.get():
            messagebox.showwarning("Permission required", "Enable Docker task execution before running a task.")
            return
        self.busy = True
        self.send_button.configure(state="disabled")
        self.status.configure(text="RUNNING DOCKER TASK")
        threading.Thread(target=self._task_worker, args=(command,), daemon=True).start()

    def _task_worker(self, command: str) -> None:
        registry = None
        try:
            registry = build_registry(self.workspace, allow_write=False, allow_shell=True,
                max_file_bytes=self.settings.max_file_bytes, sandbox_image=self.settings.sandbox_image,
                sandbox_memory=self.settings.sandbox_memory, sandbox_cpus=self.settings.sandbox_cpus,
                sandbox_timeout=self.settings.sandbox_timeout)
            result = registry.execute("run_command", json.dumps({"command": command}))
            self.events.put(("task", f"$ {command}\n{result}"))
        except Exception as exc:
            self.events.put(("error", f"Task failed: {type(exc).__name__}: {exc}"))
        finally:
            if registry:
                registry.close()
            self.events.put(("finished", None))

    def run_ide_command(self) -> None:
        ide = self.ide_name.get().strip()
        command = self.ide_command.get().strip()
        try:
            arguments = json.loads(self.ide_arguments.get().strip() or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("IDE arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            messagebox.showerror("Invalid IDE arguments", str(exc))
            return
        if not command or self.busy:
            return
        read_only = {
            "vscode.status", "vscode.workspace.info", "vscode.diagnostics", "vscode.tasks.list",
            "vscode.debug.status", "vscode.editor.active", "unity.status", "unity.hierarchy.list",
            "unity.selection.get", "unity.inspector.get", "jetbrains.status",
            "jetbrains.run-configurations.list", "jetbrains.android.sdk", "android.adb.devices",
            "android.emulator.list", "android.gradle.status", "jetbrains.debugger.status",
        }
        if command not in read_only and not self.allow_ide_mutations.get():
            messagebox.showwarning("IDE permission required", "Enable Allow IDE mutations only after reviewing this operation.")
            return
        self.busy = True
        self.send_button.configure(state="disabled")
        self.status.configure(text=f"EXECUTING {ide.upper()} COMMAND")
        threading.Thread(target=self._ide_worker, args=(ide, command, arguments,
                         self.allow_ide_mutations.get()), daemon=True).start()

    def check_ide_health(self) -> None:
        ide = self.ide_name.get().strip()
        if self.busy:
            return
        self.busy = True
        self.send_button.configure(state="disabled")
        threading.Thread(target=self._ide_health_worker, args=(ide,), daemon=True).start()

    def _ide_worker(self, ide: str, command: str, arguments: dict, allow_mutations: bool) -> None:
        try:
            result = asyncio.run(IDEControlClient().execute(ide, command, arguments,
                                                           allow_mutations=allow_mutations))
            self.events.put(("task", f"IDE {ide} · {command}\n{json.dumps(result, ensure_ascii=False, indent=2)}"))
        except Exception as exc:
            self.events.put(("error", f"IDE command failed: {type(exc).__name__}: {exc}"))
        finally:
            self.events.put(("finished", None))

    def _ide_health_worker(self, ide: str) -> None:
        try:
            result = asyncio.run(IDEControlClient().health(ide))
            self.events.put(("task", f"IDE {ide} health\n{json.dumps(result, ensure_ascii=False, indent=2)}"))
        except Exception as exc:
            self.events.put(("error", f"IDE health failed: {type(exc).__name__}: {exc}"))
        finally:
            self.events.put(("finished", None))

    def _proposal(self, relpath: str, content: str) -> str:
        target = resolve_workspace_path(self.workspace, relpath)
        if target.exists() and not target.is_file():
            raise ValueError("Cannot replace a directory")
        if len(content.encode("utf-8")) > self.settings.max_file_bytes:
            raise ValueError("Proposed file exceeds configured size limit")
        original = target.read_text(encoding="utf-8") if target.exists() else ""
        digest = hashlib.sha256(original.encode("utf-8")).hexdigest() if target.exists() else None
        self.proposals[relpath] = {"content": content, "original": original, "digest": digest,
                                   "exists": target.exists()}
        self.events.put(("proposal", relpath))
        return f"Staged {relpath} for review. No disk changes made; user must accept this file."

    def select_proposal(self, _event=None) -> None:
        selection = self.change_list.curselection()
        if not selection:
            return
        relpath = self.change_list.get(selection[0]).split("  ·  ")[0]
        self.selected_proposal = relpath
        proposal = self.proposals.get(relpath)
        if proposal:
            self._render_diff(relpath, proposal)

    def _render_diff(self, relpath: str, proposal: dict) -> None:
        old = proposal["original"].splitlines(keepends=True)
        new = proposal["content"].splitlines(keepends=True)
        lines = list(difflib.unified_diff(old, new, fromfile=f"a/{relpath}", tofile=f"b/{relpath}"))
        self.diff.configure(state="normal")
        self.diff.delete("1.0", "end")
        for line in lines or ["(No textual difference)\n"]:
            tag = "add" if line.startswith("+") and not line.startswith("+++") else (
                "del" if line.startswith("-") and not line.startswith("---") else (
                    "hunk" if line.startswith("@@") else "body"))
            self.diff.insert("end", line, tag)
        self.diff.configure(state="disabled")

    def _refresh_proposal_list(self) -> None:
        self.change_list.delete(0, "end")
        for relpath in sorted(self.proposals):
            status = "new" if not self.proposals[relpath]["exists"] else "modified"
            self.change_list.insert("end", f"{relpath}  ·  {status}")
        self.selected_proposal = None
        self.diff.configure(state="normal")
        self.diff.delete("1.0", "end")
        self.diff.configure(state="disabled")

    def accept_proposal(self) -> None:
        relpath = self.selected_proposal
        proposal = self.proposals.get(relpath or "")
        if not proposal:
            return
        try:
            target = resolve_workspace_path(self.workspace, relpath)
            current_exists = target.exists()
            current = target.read_text(encoding="utf-8") if current_exists else ""
            current_digest = hashlib.sha256(current.encode("utf-8")).hexdigest() if current_exists else None
            if current_digest != proposal["digest"]:
                raise RuntimeError("File changed since proposal was generated. Reject or regenerate to avoid overwriting external edits.")
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(target.name + ".codeagent.tmp")
            temp.write_text(proposal["content"], encoding="utf-8")
            os.replace(temp, target)
            del self.proposals[relpath]
            self._refresh_proposal_list()
            self.refresh_files()
            self._append("Change accepted", relpath, "assistant")
        except Exception as exc:
            messagebox.showerror("Cannot accept change", str(exc))

    def reject_proposal(self) -> None:
        if self.selected_proposal and self.selected_proposal in self.proposals:
            del self.proposals[self.selected_proposal]
            self._refresh_proposal_list()

    def accept_all(self) -> None:
        for relpath in list(self.proposals):
            self.selected_proposal = relpath
            self.accept_proposal()
            if relpath in self.proposals:
                break

    def reject_all(self) -> None:
        self.proposals.clear()
        self._refresh_proposal_list()

    def refresh_diff(self) -> None:
        def worker():
            try:
                result = subprocess.run(["git", "status", "--short"], cwd=self.workspace,
                                        capture_output=True, text=True, timeout=10, check=False)
                output = result.stdout.strip() or "No working tree changes."
            except (OSError, subprocess.SubprocessError) as exc:
                output = f"Git status unavailable: {exc}"
            self.events.put(("gitstatus", output))
        threading.Thread(target=worker, daemon=True).start()

    def send(self) -> None:
        if self.busy:
            return
        prompt = self.prompt.get("1.0", "end").strip()
        if not prompt:
            return
        try:
            context = build_context_block(
                self.workspace, self.context_files,
                max_files=8, max_file_bytes=min(self.settings.max_file_bytes, 200_000),
                max_total_chars=120_000)
        except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Context could not be attached", str(exc))
            return
        self.prompt.delete("1.0", "end")
        message_content = prompt + (f"\n\n{context}" if context else "")
        visible_prompt = prompt
        if self.context_files:
            visible_prompt += "\n\n[Attached context: " + ", ".join(self.context_files) + "]"
        self._append("You", visible_prompt, "user")
        self.messages.append({"role": "user", "content": message_content})
        self.busy = True
        self.cancel_event.clear()
        self.turn_started = time.monotonic()
        self.first_token_at = 0.0
        self.stream_chars = 0
        self.telemetry.configure(text="TTFT -- · 0 tok/s · 0 chars")
        self.send_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.status.configure(text="STREAMING · LLAMA.CPP")
        self._append("CodeAgent", " ", "assistant")
        allow_write, allow_shell = self.allow_write.get(), self.allow_shell.get()
        threading.Thread(target=self._run_turn, args=(allow_write, allow_shell), daemon=True).start()

    def _stream_request(self, settings: Settings, payload: dict):
        headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
        url = settings.base_url.rstrip("/") + "/chat/completions"
        payload["stream"] = True
        content_parts: list[str] = []
        tool_calls: dict[int, dict] = {}
        with httpx.stream("POST", url, json=payload, headers=headers,
                          timeout=settings.request_timeout) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if self.cancel_event.is_set():
                    break
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                token = delta.get("content")
                if isinstance(token, str) and token:
                    content_parts.append(token)
                    now = time.monotonic()
                    if not self.first_token_at:
                        self.first_token_at = now
                    self.stream_chars += len(token)
                    elapsed = max(now - self.first_token_at, 0.001)
                    rate = self.stream_chars / 4.0 / elapsed
                    ttft = self.first_token_at - self.turn_started
                    self.events.put(("token", token))
                    self.events.put(("metrics", f"TTFT {ttft:.2f}s · ~{rate:.1f} tok/s · {self.stream_chars} chars"))
                for item in delta.get("tool_calls") or []:
                    index = item.get("index", 0)
                    call = tool_calls.setdefault(index, {"id": "", "type": "function",
                        "function": {"name": "", "arguments": ""}})
                    if item.get("id"):
                        call["id"] = item["id"]
                    fn = item.get("function") or {}
                    call["function"]["name"] += fn.get("name", "")
                    call["function"]["arguments"] += fn.get("arguments", "")
        message = {"role": "assistant", "content": "".join(content_parts)}
        if tool_calls:
            message["tool_calls"] = [tool_calls[i] for i in sorted(tool_calls)]
        return message

    def _run_turn(self, allow_write: bool, allow_shell: bool) -> None:
        registry = None
        try:
            settings = Settings(
                base_url=self.settings.base_url, api_key=self.settings.api_key,
                model=self.settings.model, request_timeout=self.settings.request_timeout,
                max_tokens=self.settings.max_tokens, temperature=self.settings.temperature,
                top_p=self.settings.top_p, workspace=self.workspace, allow_write=allow_write,
                allow_shell=allow_shell, max_file_bytes=self.settings.max_file_bytes,
                sandbox_image=self.settings.sandbox_image, sandbox_memory=self.settings.sandbox_memory,
                sandbox_cpus=self.settings.sandbox_cpus, sandbox_timeout=self.settings.sandbox_timeout)
            registry = build_registry(self.workspace, allow_write=False, allow_shell=allow_shell,
                max_file_bytes=settings.max_file_bytes, sandbox_image=settings.sandbox_image,
                sandbox_memory=settings.sandbox_memory, sandbox_cpus=settings.sandbox_cpus,
                sandbox_timeout=settings.sandbox_timeout)
            for _ in range(20):
                if self.cancel_event.is_set():
                    self.events.put(("answer", "Generation stopped by user."))
                    break
                payload = {"model": settings.model, "messages": self.messages,
                           "temperature": settings.temperature, "top_p": settings.top_p,
                           "max_tokens": settings.max_tokens}
                specs = registry.specs()
                if allow_write:
                    specs = [s for s in specs if s["function"]["name"] != "write_file"]
                    specs.append({"type": "function", "function": {"name": "write_file",
                        "description": "Propose a complete file replacement. It will be staged for user review and NOT written to disk.",
                        "parameters": {"type": "object", "additionalProperties": False,
                            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                            "required": ["path", "content"]}}})
                if specs:
                    payload.update({"tools": specs, "tool_choice": "auto"})
                message = self._stream_request(settings, payload)
                if self.cancel_event.is_set():
                    if message.get("content"):
                        self.messages.append(message)
                    self.events.put(("answer", "Generation stopped by user. Partial response retained."))
                    break
                self.messages.append(message)
                calls = message.get("tool_calls") or []
                if not calls:
                    if not message.get("content"):
                        self.events.put(("answer", "(empty response)"))
                    else:
                        self.events.put(("answer_done", None))
                    break
                for call in calls:
                    if self.cancel_event.is_set():
                        self.events.put(("answer", "Generation stopped; remaining tool calls were skipped."))
                        break
                    fn = call.get("function", {})
                    name, args = fn.get("name", ""), fn.get("arguments", "{}")
                    self.events.put(("tool", f"{name}({args[:400]})"))
                    try:
                        if name == "write_file":
                            parsed = json.loads(args or "{}")
                            result = self._proposal(parsed["path"], parsed["content"])
                        else:
                            result = registry.execute(name, args)
                    except Exception as exc:
                        result = f"TOOL_ERROR: {type(exc).__name__}: {exc}"
                    self.messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                          "name": name, "content": str(result)[:20000]})
            else:
                self.events.put(("answer", "Stopped after 20 tool cycles to prevent runaway execution."))
        except Exception as exc:
            self.events.put(("error", f"{type(exc).__name__}: {exc}"))
        finally:
            if registry:
                registry.close()
            self.events.put(("finished", None))

    def _drain(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "token":
                    self._stream_token(value)
                elif kind == "answer_done":
                    self.chat.configure(state="normal")
                    self.chat.insert("end", "\n\n")
                    self.chat.configure(state="disabled")
                elif kind in {"answer", "task"}:
                    self._append("CodeAgent" if kind == "answer" else "TASK OUTPUT", value, "assistant" if kind == "answer" else "tool")
                elif kind == "tool":
                    self._append("TOOL", value, "tool")
                elif kind == "error":
                    self._append("ERROR", value, "error")
                elif kind == "proposal":
                    self._refresh_proposal_list()
                    self._append("Pending change", f"{value} · review the file diff before accepting.", "assistant")
                elif kind == "gitstatus":
                    self.status.configure(text=f"READY · {value[:120]}")
                elif kind == "metrics":
                    self.telemetry.configure(text=value)
                elif kind == "finished":
                    self.busy = False
                    self.send_button.configure(state="normal")
                    self.cancel_button.configure(state="disabled")
                    self.status.configure(text="● READY · ONE LLAMA.CPP MODEL")
                    self.refresh_files()
                    self.refresh_diff()
        except queue.Empty:
            pass
        self.after(60, self._drain)


    def open_source_control(self) -> None:
        if getattr(self, "_source_control_window", None) and self._source_control_window.winfo_exists():
            self._source_control_window.lift()
            return
        win = tk.Toplevel(self)
        self._source_control_window = win
        win.title("CodeAgent · Source control")
        win.geometry("1050x720")
        win.minsize(760, 500)
        win.transient(self)
        win.configure(bg="#111318")
        events: queue.Queue = queue.Queue()
        state = {"busy": False, "selected": ""}

        header = ttk.Frame(win, padding=10)
        header.pack(fill="x")
        ttk.Label(header, text="SOURCE CONTROL", foreground="#9bbcff",
                  font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Label(header, text="Changes are staged and committed only through explicit actions.",
                  style="Muted.TLabel").pack(side="left", padx=12)

        body = ttk.Panedwindow(win, orient="horizontal")
        body.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        left = ttk.Frame(body, padding=4)
        right = ttk.Frame(body, padding=4)
        body.add(left, weight=1)
        body.add(right, weight=3)
        tree = ttk.Treeview(left, columns=("status", "path"), show="headings", selectmode="browse")
        tree.heading("status", text="State")
        tree.heading("path", text="Changed file")
        tree.column("status", width=65, anchor="center")
        tree.column("path", width=300, anchor="w")
        tree.pack(fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", lambda _event: select_change())
        diff = tk.Text(right, bg="#111318", fg="#dce3ee", relief="flat",
                       wrap="none", font=("Consolas", 9), padx=8, pady=8)
        diff.pack(fill="both", expand=True)
        diff.tag_configure("add", foreground="#8ee0b2")
        diff.tag_configure("del", foreground="#ff9292")
        diff.tag_configure("hunk", foreground="#8bbcff")
        status_label = ttk.Label(win, text="Ready", style="Muted.TLabel")
        status_label.pack(anchor="w", padx=12, pady=(0, 5))
        controls = ttk.Frame(win, padding=10)
        controls.pack(fill="x")
        refresh_button = ttk.Button(controls, text="Refresh", command=lambda: refresh())
        refresh_button.pack(side="left", padx=3)
        stage_button = ttk.Button(controls, text="Stage selected", command=lambda: mutate("stage"))
        stage_button.pack(side="left", padx=3)
        unstage_button = ttk.Button(controls, text="Unstage selected", command=lambda: mutate("unstage"))
        unstage_button.pack(side="left", padx=3)
        commit_button = ttk.Button(controls, text="Commit staged…", style="Accent.TButton",
                                   command=lambda: commit())
        commit_button.pack(side="right", padx=3)

        def set_diff(value: str) -> None:
            diff.configure(state="normal")
            diff.delete("1.0", "end")
            for line in value.splitlines(keepends=True):
                tag = "add" if line.startswith("+") and not line.startswith("+++") else (
                    "del" if line.startswith("-") and not line.startswith("---") else (
                        "hunk" if line.startswith("@@") else ""))
                diff.insert("end", line, tag)
            diff.configure(state="disabled")

        def run_worker(action: str, callback) -> None:
            if state["busy"]:
                return
            state["busy"] = True
            status_label.configure(text=f"{action}…")
            for button in (refresh_button, stage_button, unstage_button, commit_button):
                button.configure(state="disabled")
            def execute():
                try:
                    events.put(("ok", action, callback()))
                except Exception as exc:
                    events.put(("error", action, f"{type(exc).__name__}: {exc}"))
                finally:
                    events.put(("done", action, None))
            threading.Thread(target=execute, daemon=True).start()

        def refresh() -> None:
            run_worker("Refreshing changes", lambda: list_changes(self.workspace))

        def select_change() -> None:
            selection = tree.selection()
            if not selection:
                return
            relative = selection[0]
            state["selected"] = relative
            run_worker("Loading diff", lambda: diff_for_path(self.workspace, relative))

        def mutate(action: str) -> None:
            relative = state["selected"]
            if not relative:
                messagebox.showinfo("Select a file", "Choose a changed file first.", parent=win)
                return
            operation = stage_path if action == "stage" else unstage_path
            run_worker(f"{action.title()} file", lambda: (operation(self.workspace, relative), list_changes(self.workspace)))

        def commit() -> None:
            message = simpledialog.askstring("Commit staged changes", "Commit message:", parent=win)
            if message is None:
                return
            if not message.strip():
                messagebox.showwarning("Commit message required", "Enter a non-empty commit message.", parent=win)
                return
            if not messagebox.askyesno("Confirm commit", "Commit only the currently staged changes?", parent=win):
                return
            run_worker("Committing staged changes", lambda: (commit_staged(self.workspace, message), list_changes(self.workspace)))

        def poll() -> None:
            if not win.winfo_exists():
                return
            try:
                while True:
                    kind, action, value = events.get_nowait()
                    if kind == "ok":
                        if isinstance(value, list):
                            tree.delete(*tree.get_children())
                            for item in value:
                                tree.insert("", "end", iid=item["path"], values=(item["status"], item["path"]))
                            status_label.configure(text=f"{len(value)} changed file(s)")
                            if not value:
                                state["selected"] = ""
                                set_diff("Working tree clean.")
                        elif isinstance(value, str):
                            set_diff(value)
                            status_label.configure(text=f"Diff · {state['selected']}")
                        elif isinstance(value, tuple):
                            status_label.configure(text=f"{action} complete")
                            if isinstance(value[-1], list):
                                tree.delete(*tree.get_children())
                                for item in value[-1]:
                                    tree.insert("", "end", iid=item["path"], values=(item["status"], item["path"]))
                    elif kind == "error":
                        status_label.configure(text=f"{action} failed")
                        messagebox.showerror("Source control", value, parent=win)
                    elif kind == "done":
                        state["busy"] = False
                        for button in (refresh_button, stage_button, unstage_button, commit_button):
                            button.configure(state="normal")
            except queue.Empty:
                pass
            win.after(80, poll)

        win.protocol("WM_DELETE_WINDOW", win.destroy)
        set_diff("Select a changed file to inspect its diff.")
        poll()
        refresh()

    def _bind_shortcuts(self) -> None:
        self.bind_all("<Control-Shift-P>", lambda _event: self.open_command_palette())
        self.bind_all("<Control-l>", lambda _event: self.prompt.focus_set())
        self.bind_all("<Control-n>", lambda _event: self.new_chat())
        self.bind_all("<Control-s>", lambda _event: self.save_session())
        self.bind_all("<Control-o>", lambda _event: self.choose_workspace())
        self.bind_all("<Control-Shift-R>", lambda _event: (self.refresh_files(), self.refresh_diff()))
        self.bind_all("<Escape>", lambda _event: self.cancel_generation() if self.busy else None)

    def _update_context_label(self) -> None:
        count = len(self.context_files)
        names = ", ".join(Path(item).name for item in self.context_files[:3])
        suffix = f" · {names}" if names else ""
        if count > 3:
            suffix += f" · +{count - 3} more"
        self.context_label.configure(text=f"Context · {count} file(s){suffix}" if count else "Context · no files attached")

    def attach_context_files(self) -> None:
        selected = filedialog.askopenfilenames(
            parent=self, initialdir=str(self.workspace), title="Attach project files as model context",
            filetypes=[("Text and source files", "*.py *.js *.jsx *.ts *.tsx *.java *.kt *.rs *.cpp *.h *.cs *.go *.rb *.php *.swift *.scala *.md *.txt *.json *.yaml *.yml *.toml *.xml *.sql *.sh *.ps1 *.html *.css"), ("All files", "*")])
        if not selected:
            return
        added = 0
        for raw_path in selected:
            try:
                resolved = Path(raw_path).resolve()
                relative = resolved.relative_to(self.workspace).as_posix()
                if relative not in self.context_files:
                    self.context_files.append(relative)
                    added += 1
            except ValueError:
                messagebox.showwarning("Outside workspace", f"Only files inside the active project can be attached:\n{raw_path}", parent=self)
        if len(self.context_files) > 8:
            self.context_files = self.context_files[:8]
            messagebox.showwarning("Context limit", "A maximum of 8 files can be attached at once.", parent=self)
        self._update_context_label()
        if added:
            self.status.configure(text=f"CONTEXT ATTACHED · {len(self.context_files)} FILE(S)")

    def clear_context_files(self) -> None:
        self.context_files.clear()
        self._update_context_label()

    def open_command_palette(self) -> None:
        if getattr(self, "_palette_window", None) and self._palette_window.winfo_exists():
            self._palette_window.lift()
            return
        win = tk.Toplevel(self)
        self._palette_window = win
        win.title("CodeAgent · Command palette")
        win.geometry("560x390")
        win.transient(self)
        win.configure(bg="#111318")
        ttk.Label(win, text="COMMAND PALETTE  ·  type to filter",
                  foreground="#9bbcff", font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 7))
        query = tk.StringVar()
        entry = ttk.Entry(win, textvariable=query)
        entry.pack(fill="x", padx=12, pady=(0, 8))
        actions = [
            ("New chat", self.new_chat),
            ("Open project folder", self.choose_workspace),
            ("Attach files to context", self.attach_context_files),
            ("Clear attached context", self.clear_context_files),
            ("Save conversation", self.save_session),
            ("Load conversation", self.load_session),
            ("Refresh project explorer and Git status", lambda: (self.refresh_files(), self.refresh_diff())),
            ("Open autonomous engineering workspace", self.open_autonomous_workspace),
            ("Stop current generation", self.cancel_generation),
        ]
        listing = tk.Listbox(win, bg="#17191e", fg="#e5e7eb", selectbackground="#334b70",
                             relief="flat", activestyle="none", font=("Segoe UI", 10), height=13)
        listing.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        def render(*_args) -> None:
            term = query.get().casefold().strip()
            listing.delete(0, "end")
            for label, _callback in actions:
                if term in label.casefold():
                    listing.insert("end", label)
            if listing.size():
                listing.selection_set(0)

        def execute(_event=None) -> None:
            selection = listing.curselection()
            if not selection:
                return
            label = listing.get(selection[0])
            callback = next((fn for name, fn in actions if name == label), None)
            win.destroy()
            if callback:
                callback()

        query.trace_add("write", render)
        listing.bind("<Double-1>", execute)
        listing.bind("<Return>", execute)
        entry.bind("<Return>", lambda _event: (listing.focus_set(), execute()))
        entry.bind("<Down>", lambda _event: listing.focus_set())
        win.bind("<Escape>", lambda _event: win.destroy())
        render()
        entry.focus_set()

    def open_autonomous_workspace(self) -> None:
        if getattr(self, "_autonomous_window", None) and self._autonomous_window.winfo_exists():
            self._autonomous_window.lift()
            return
        win = tk.Toplevel(self)
        self._autonomous_window = win
        win.title("CodeAgent · Autonomous Workspace")
        win.geometry("1180x820")
        win.minsize(900, 650)
        win.configure(bg="#111318")
        win.transient(self)
        events: queue.Queue = queue.Queue()
        state = {"run_id": "", "worktree_id": "", "busy": False}

        header = ttk.Frame(win, padding=12)
        header.pack(fill="x")
        ttk.Label(header, text="AUTONOMOUS CODING WORKSPACE",
                  font=("Segoe UI", 14, "bold"), foreground="#9bbcff").pack(side="left")
        ttk.Label(header, text=str(self.workspace), style="Muted.TLabel").pack(side="left", padx=18)
        ttk.Button(header, text="Refresh all", command=lambda: refresh_all()).pack(side="right")

        config = ttk.LabelFrame(win, text="Task configuration", padding=10)
        config.pack(fill="x", padx=12, pady=(0, 8))
        ttk.Label(config, text="Test command").grid(row=0, column=0, sticky="w")
        test_entry = ttk.Entry(config, width=48)
        test_entry.grid(row=0, column=1, sticky="ew", padx=6)
        test_entry.insert(0, "pytest -q")
        ttk.Label(config, text="Max repair iterations").grid(row=0, column=2, padx=(12, 0))
        iterations = tk.StringVar(value="2")
        ttk.Combobox(config, textvariable=iterations, values=("1", "2", "3", "4"),
                     state="readonly", width=4).grid(row=0, column=3, padx=6)
        allow_write = tk.BooleanVar(value=False)
        allow_shell = tk.BooleanVar(value=False)
        ttk.Checkbutton(config, text="Allow source patch application (explicit approval still required)",
                        variable=allow_write).grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Checkbutton(config, text="Allow Docker test execution",
                        variable=allow_shell).grid(row=1, column=2, columnspan=2, sticky="w", pady=(8, 0))
        config.columnconfigure(1, weight=1)

        tabs = ttk.Notebook(win)
        tabs.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        overview = ttk.Frame(tabs, padding=10)
        graph_tab = ttk.Frame(tabs, padding=10)
        worktree_tab = ttk.Frame(tabs, padding=10)
        tabs.add(overview, text="Plan & Run")
        tabs.add(graph_tab, text="Dependency DAG")
        tabs.add(worktree_tab, text="Worktrees · Regression · Merge")

        ttk.Label(overview, text="Task request").pack(anchor="w")
        task_entry = tk.Text(overview, height=4, bg="#22252c", fg="#f2f3f5",
                             insertbackground="white", relief="flat", wrap="word", padx=8, pady=7)
        task_entry.pack(fill="x", pady=(4, 8))
        task_entry.insert("1.0", "Refactor the rendering pipeline")
        buttons = ttk.Frame(overview)
        buttons.pack(fill="x", pady=(0, 8))
        ttk.Button(buttons, text="Capture test baseline", command=lambda: launch("baseline")).pack(side="left", padx=(0, 5))
        ttk.Button(buttons, text="Plan & generate patch", style="Accent.TButton",
                   command=lambda: launch("run")).pack(side="left", padx=5)
        ttk.Button(buttons, text="Approve patch + test/review",
                   command=lambda: launch("resume")).pack(side="left", padx=5)
        ttk.Button(buttons, text="Refresh run status", command=lambda: launch("status")).pack(side="left", padx=5)
        run_controls = ttk.Frame(overview)
        run_controls.pack(fill="x", pady=(0, 5))
        ttk.Label(run_controls, text="Run ID").pack(side="left")
        run_id_entry = ttk.Entry(run_controls, width=36)
        run_id_entry.pack(side="left", padx=6)
        ttk.Button(run_controls, text="Load run", command=lambda: load_run()).pack(side="left")
        run_info = ttk.Label(run_controls, text="No active engineering run.", style="Muted.TLabel")
        run_info.pack(side="left", padx=12)
        ttk.Label(overview, text="Architect plan / execution evidence").pack(anchor="w")
        plan_view = tk.Text(overview, height=10, bg="#111318", fg="#dce3ee",
                            relief="flat", wrap="word", font=("Consolas", 9))
        plan_view.pack(fill="both", expand=True, pady=(4, 8))
        ttk.Label(overview, text="Staged patch preview").pack(anchor="w")
        patch_view = tk.Text(overview, height=9, bg="#111318", fg="#dce3ee",
                             relief="flat", wrap="none", font=("Consolas", 8))
        patch_view.pack(fill="both", expand=True, pady=(4, 0))
        for view in (plan_view, patch_view):
            view.configure(state="disabled")

        graph_tree = ttk.Treeview(graph_tab, columns=("role", "status", "dependencies", "title"),
                                  show="headings")
        for col, label, width in (("role", "Role", 110), ("status", "Status", 110),
                                  ("dependencies", "Depends on", 260), ("title", "Task", 480)):
            graph_tree.heading(col, text=label)
            graph_tree.column(col, width=width, anchor="w")
        graph_tree.pack(fill="both", expand=True)

        worktree_tree = ttk.Treeview(worktree_tab, columns=("branch", "status", "path"),
                                     show="headings", height=8)
        for col, label, width in (("branch", "Branch", 230), ("status", "State", 90),
                                  ("path", "Worktree path", 520)):
            worktree_tree.heading(col, text=label)
            worktree_tree.column(col, width=width, anchor="w")
        worktree_tree.pack(fill="both", expand=True)
        worktree_tree.bind("<<TreeviewSelect>>", lambda _e: select_worktree())
        selected_label = ttk.Label(worktree_tab, text="Selected worktree: none", style="Muted.TLabel")
        selected_label.pack(anchor="w", pady=6)
        merge_buttons = ttk.Frame(worktree_tab)
        merge_buttons.pack(fill="x")
        ttk.Button(merge_buttons, text="Run regression analysis",
                   command=lambda: launch("regress")).pack(side="left", padx=(0, 6))
        ttk.Button(merge_buttons, text="Approve & merge into current branch",
                   style="Accent.TButton", command=lambda: approve_merge()).pack(side="left", padx=6)
        ttk.Label(worktree_tab, text="Merge is a separate irreversible repository operation. Review the report and diff before approval.",
                  style="Muted.TLabel").pack(anchor="w", pady=7)

        activity_frame = ttk.LabelFrame(win, text="Activity / audit log", padding=6)
        activity_frame.pack(fill="both", padx=12, pady=(0, 10))
        activity = tk.Text(activity_frame, height=6, bg="#111318", fg="#cbd5e1",
                           relief="flat", wrap="word", font=("Consolas", 8), state="disabled")
        activity.pack(fill="both", expand=True)

        def log(message: str) -> None:
            activity.configure(state="normal")
            activity.insert("end", message.rstrip() + "\n")
            activity.see("end")
            activity.configure(state="disabled")

        def set_text(widget: tk.Text, value: str) -> None:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", value)
            widget.configure(state="disabled")

        def set_busy(value: bool) -> None:
            state["busy"] = value
            win.configure(cursor="watch" if value else "")
            if value:
                run_info.configure(text="Operation running in background…")
            win.update_idletasks()

        def worker(action: str, fn) -> None:
            if state["busy"]:
                return
            set_busy(True)
            def execute():
                try:
                    result = fn()
                    events.put(("result", action, result))
                except Exception as exc:
                    events.put(("error", action, f"{type(exc).__name__}: {exc}"))
                finally:
                    events.put(("finished", action, None))
            threading.Thread(target=execute, daemon=True).start()

        def launch(action: str) -> None:
            if state["busy"]:
                return
            command = test_entry.get().strip()
            task = task_entry.get("1.0", "end").strip()
            requested_run_id = run_id_entry.get().strip()
            if action in {"status", "resume"} and requested_run_id:
                state["run_id"] = requested_run_id
            write_allowed = allow_write.get()
            shell_allowed = allow_shell.get()
            iteration_count = int(iterations.get())
            if action in {"baseline", "run", "resume"} and not command:
                messagebox.showwarning("Test command required", "Enter the test command to run.", parent=win)
                return
            if action == "run" and not task:
                messagebox.showwarning("Task required", "Describe the coding task.", parent=win)
                return
            if action in {"baseline", "run", "resume"} and not shell_allowed:
                messagebox.showwarning("Permission required", "Enable Docker test execution for this operation.", parent=win)
                return
            if action in {"run", "resume"} and not write_allowed:
                messagebox.showwarning("Permission required", "Enable source patch application. Patch still requires the separate approval button.", parent=win)
                return

            def operation():
                from .autonomous_workspace import AutonomousWorkspace
                from .engineering import EngineeringPipeline
                from .config import Settings as RuntimeSettings
                settings = RuntimeSettings(workspace=self.workspace, allow_write=write_allowed,
                                           allow_shell=shell_allowed,
                                           sandbox_image=self.settings.sandbox_image,
                                           sandbox_memory=self.settings.sandbox_memory,
                                           sandbox_cpus=self.settings.sandbox_cpus,
                                           sandbox_timeout=self.settings.sandbox_timeout)
                if action == "baseline":
                    return {"baseline": AutonomousWorkspace(self.workspace).capture_baseline(command)}
                if action == "run":
                    async def run_pipeline():
                        pipeline = EngineeringPipeline(settings)
                        try:
                            return await pipeline.run(task, test_command=command,
                                                      max_iterations=iteration_count)
                        finally:
                            await pipeline.close()
                    return {"run": asyncio.run(run_pipeline())}
                if action == "resume":
                    if not state["run_id"]:
                        raise ValueError("No run ID. Start a task first or load a run ID in the future.")
                    async def resume_pipeline():
                        pipeline = EngineeringPipeline(settings)
                        try:
                            return await pipeline.resume(state["run_id"], approve_patch=True)
                        finally:
                            await pipeline.close()
                    return {"run": asyncio.run(resume_pipeline())}
                if action == "status":
                    if not state["run_id"]:
                        raise ValueError("No active run ID")
                    async def read_status():
                        pipeline = EngineeringPipeline(settings)
                        try:
                            return pipeline.status(state["run_id"])
                        finally:
                            await pipeline.close()
                    return {"status": asyncio.run(read_status())}
                if action == "regress":
                    if not state["worktree_id"]:
                        raise ValueError("Select a worktree first")
                    return {"regression": AutonomousWorkspace(self.workspace).regression_report(state["worktree_id"])}
                raise ValueError(f"Unknown UI action: {action}")
            worker(action, operation)

        def select_worktree() -> None:
            selection = worktree_tree.selection()
            if not selection:
                return
            values = worktree_tree.item(selection[0], "values")
            if values:
                state["worktree_id"] = selection[0]
                selected_label.configure(text=f"Selected worktree: {state['worktree_id']} · {values[0]}")
                tabs.select(worktree_tab)

        def load_run() -> None:
            run_id = run_id_entry.get().strip()
            if not run_id:
                messagebox.showwarning("Run ID required", "Paste a previously created engineering run ID.", parent=win)
                return
            state["run_id"] = run_id
            launch("status")

        def approve_merge() -> None:
            if state["busy"]:
                return
            if not state["worktree_id"]:
                messagebox.showwarning("Worktree required", "Select a worktree first.", parent=win)
                return
            if not messagebox.askyesno("Confirm merge",
                    f"Merge the selected task branch into the current branch?\n\nWorktree: {state['worktree_id']}\n\nThis changes the primary checkout.",
                    parent=win):
                return
            def operation():
                from .autonomous_workspace import AutonomousWorkspace
                return {"merge": AutonomousWorkspace(self.workspace).merge(state["worktree_id"], approved=True)}
            worker("merge", operation)

        def refresh_all() -> None:
            if state["busy"]:
                return
            def operation():
                from .orchestrator import MultiAgentOrchestrator
                from .worktrees import WorktreeManager
                manager = MultiAgentOrchestrator(self.workspace / ".codeagent")
                try:
                    nodes = manager.list()
                finally:
                    manager.close()
                return {"refresh": {"nodes": nodes, "worktrees": WorktreeManager(self.workspace).list()}}
            worker("refresh", operation)

        def update_run(data: dict) -> None:
            state["run_id"] = data.get("id", state["run_id"])
            state["worktree_id"] = data.get("worktree_id", state["worktree_id"])
            run_id_entry.delete(0, "end")
            run_id_entry.insert(0, state["run_id"])
            run_info.configure(text=f"Run {state['run_id'] or '—'} · phase: {data.get('phase', 'unknown')} · worktree: {state['worktree_id'] or '—'}")
            set_text(plan_view, data.get("plan", data.get("message", "")))
            set_text(patch_view, data.get("patch_preview", ""))
            if state["worktree_id"]:
                selected_label.configure(text=f"Selected worktree: {state['worktree_id']}")

        def render_refresh(data: dict) -> None:
            graph_tree.delete(*graph_tree.get_children())
            for node in data.get("nodes", []):
                deps = ", ".join(node.get("dependencies", []))
                graph_tree.insert("", "end", iid=node["id"], values=(
                    node.get("role", ""), node.get("status", ""), deps, node.get("title", "")))
            worktree_tree.delete(*worktree_tree.get_children())
            for item in data.get("worktrees", []):
                worktree_tree.insert("", "end", iid=item["id"], values=(
                    item.get("branch", ""), item.get("status", ""), item.get("path", "")))
            log(f"Refreshed DAG ({len(data.get('nodes', []))} nodes) and worktrees ({len(data.get('worktrees', []))}).")

        def poll() -> None:
            if not win.winfo_exists():
                return
            try:
                while True:
                    kind, action, value = events.get_nowait()
                    if kind == "result":
                        if "baseline" in value:
                            baseline = value["baseline"]
                            log(f"Baseline captured at {baseline.get('base_head')} · test exit {baseline['evidence']['exit_code']}")
                            run_info.configure(text=f"Baseline: {baseline.get('base_head')} · test passed: {baseline['evidence']['passed']}")
                        elif "run" in value:
                            data = value["run"]
                            update_run(data)
                            log(f"Engineering run {data.get('id')} · phase {data.get('phase')} · worktree {data.get('worktree_id')}")
                        elif "status" in value:
                            update_run(value["status"])
                            log(f"Run status: {value['status'].get('phase')}")
                        elif "regression" in value:
                            report = value["regression"]
                            log(f"Regression result: clean={report.get('regression_free')} · new failures={report.get('new_failures')} · opaque={report.get('opaque_failure')}")
                            set_text(plan_view, json.dumps(report, ensure_ascii=False, indent=2))
                        elif "merge" in value:
                            log(f"MERGED · {value['merge'].get('merge_commit')}")
                            messagebox.showinfo("Merge completed", f"Merge commit: {value['merge'].get('merge_commit')}", parent=win)
                        elif "refresh" in value:
                            render_refresh(value["refresh"])
                    elif kind == "error":
                        log(f"{action.upper()} ERROR · {value}")
                        messagebox.showerror(f"{action.title()} failed", value, parent=win)
                    elif kind == "finished":
                        set_busy(False)
                        if action != "refresh":
                            refresh_all()
            except queue.Empty:
                pass
            win.after(100, poll)

        win.protocol("WM_DELETE_WINDOW", win.destroy)
        log("Autonomous workspace ready. Baseline → plan/patch → approve/test/review → regression → separately approved merge.")
        poll()
        refresh_all()


def main() -> None:
    app = CodexDesktop()
    app._append("CodeAgent", "Streaming local coding workspace · staged per-file edits · explicit review · IDE launchers.", "assistant")
    app.mainloop()


if __name__ == "__main__":
    main()
