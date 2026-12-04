"""Codex-style single-model desktop workspace for CodeAgent.

Uses one OpenAI-compatible llama.cpp endpoint and one conversation. No role
profiles, role fan-out, or independent reviewer model are created here.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import httpx

from .config import Settings
from .tools import build_registry

SYSTEM_PROMPT = """You are CodeAgent, a senior software engineering assistant working inside the user's
selected repository. You are powered by one model; do not claim to be multiple agents.
Inspect before editing. Use tools to inspect files, search code, make focused changes,
and run tests when permitted. Explain plans briefly, preserve project conventions,
and never claim a command or test ran unless its tool returned evidence. Never access
secrets, leave the workspace, or run destructive commands. Ask the user before
expanding scope. The user explicitly enables file edits and shell/test execution in
the desktop controls; tool availability reflects those permissions."""


class CodexDesktop(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("CodeAgent")
        self.geometry("1440x920")
        self.minsize(1050, 700)
        self.configure(bg="#111318")
        self.settings = Settings()
        self.workspace = self.settings.workspace.expanduser().resolve()
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self._style()
        self._layout()
        self.refresh_files()
        self.after(100, self._drain)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _style(self) -> None:
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background="#191b20", foreground="#e8e9ed", fieldbackground="#22252c")
        s.configure("TFrame", background="#191b20")
        s.configure("TLabel", background="#191b20", foreground="#e8e9ed")
        s.configure("Muted.TLabel", background="#191b20", foreground="#969ba7")
        s.configure("TButton", background="#292d36", foreground="#e8e9ed", borderwidth=0, padding=8)
        s.map("TButton", background=[("active", "#383e4a")])
        s.configure("Accent.TButton", background="#2563eb", foreground="#ffffff", padding=9)
        s.map("Accent.TButton", background=[("active", "#1d4ed8")])
        s.configure("TCheckbutton", background="#191b20", foreground="#c9cbd2")
        s.configure("Treeview", background="#17191e", fieldbackground="#17191e",
                    foreground="#d7d9df", borderwidth=0, rowheight=25)
        s.configure("Treeview.Heading", background="#20232a", foreground="#aeb4c0")

    def _layout(self) -> None:
        top = ttk.Frame(self, padding=(16, 10))
        top.pack(fill="x")
        ttk.Label(top, text="◈  CODEAGENT", font=("Segoe UI", 16, "bold"),
                  foreground="#9bbcff").pack(side="left")
        self.path_label = ttk.Label(top, text=str(self.workspace), style="Muted.TLabel")
        self.path_label.pack(side="left", padx=22)
        ttk.Button(top, text="Open project", command=self.choose_workspace).pack(side="right")
        ttk.Button(top, text="New chat", command=self.new_chat).pack(side="right", padx=8)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        left = ttk.Frame(body, width=270)
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)
        ttk.Label(left, text="EXPLORER", font=("Segoe UI", 9, "bold"),
                  foreground="#969ba7").pack(anchor="w", padx=8, pady=(8, 10))
        self.files = ttk.Treeview(left, show="tree", selectmode="browse")
        self.files.pack(fill="both", expand=True)
        self.files.bind("<<TreeviewOpen>>", self._expand_tree)
        self.files.bind("<Double-1>", self.open_selected)
        ttk.Button(left, text="↻  Refresh files", command=self.refresh_files).pack(fill="x", pady=8)

        center = ttk.Frame(body)
        center.pack(side="left", fill="both", expand=True)
        self.chat = tk.Text(center, bg="#111318", fg="#e5e7eb", insertbackground="white",
                            relief="flat", wrap="word", padx=24, pady=18, font=("Segoe UI", 11),
                            spacing1=4, spacing3=10, state="disabled")
        self.chat.pack(fill="both", expand=True)
        self.chat.tag_configure("user", foreground="#a8c7ff", font=("Segoe UI", 11, "bold"))
        self.chat.tag_configure("assistant", foreground="#8ee0b2", font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("body", foreground="#e5e7eb")
        self.chat.tag_configure("tool", foreground="#e5b86b", font=("Consolas", 9))
        self.chat.tag_configure("error", foreground="#ff8b8b")
        composer = ttk.Frame(center, padding=(8, 8))
        composer.pack(fill="x")
        permissions = ttk.Frame(composer)
        permissions.pack(fill="x", pady=(0, 7))
        self.allow_write = tk.BooleanVar(value=False)
        self.allow_shell = tk.BooleanVar(value=False)
        ttk.Checkbutton(permissions, text="Allow file edits", variable=self.allow_write).pack(side="left")
        ttk.Checkbutton(permissions, text="Allow shell / tests (Docker)", variable=self.allow_shell).pack(side="left", padx=16)
        self.send_button = ttk.Button(permissions, text="Send  ↑", style="Accent.TButton", command=self.send)
        self.send_button.pack(side="right")
        self.prompt = tk.Text(composer, height=4, bg="#22252c", fg="#f2f3f5",
                              insertbackground="white", relief="flat", wrap="word",
                              padx=12, pady=10, font=("Segoe UI", 11))
        self.prompt.pack(fill="x")
        self.prompt.bind("<Control-Return>", lambda _e: self.send())

        right = ttk.Frame(body, width=300)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)
        ttk.Label(right, text="CHANGES", font=("Segoe UI", 9, "bold"),
                  foreground="#969ba7").pack(anchor="w", padx=8, pady=(8, 10))
        self.diff = tk.Text(right, bg="#15171c", fg="#c9cbd2", relief="flat",
                            wrap="none", font=("Consolas", 9), padx=8, pady=8)
        self.diff.pack(fill="both", expand=True)
        ttk.Button(right, text="Refresh Git diff", command=self.refresh_diff).pack(fill="x", pady=8)

        footer = ttk.Frame(self, padding=(14, 5))
        footer.pack(fill="x")
        self.status = ttk.Label(footer, text="●  SINGLE MODEL · LLAMA.CPP", style="Muted.TLabel")
        self.status.pack(side="left")
        self.model_label = ttk.Label(footer, text=f"{self.settings.model}  ·  {self.settings.base_url}",
                                     style="Muted.TLabel")
        self.model_label.pack(side="right")

    def _append(self, label: str, content: str, tag: str) -> None:
        self.chat.configure(state="normal")
        self.chat.insert("end", label + "\n", tag)
        self.chat.insert("end", content.rstrip() + "\n\n", "body" if tag != "error" else "error")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def new_chat(self) -> None:
        if self.busy:
            return
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self._append("CodeAgent", "New conversation. One local model is connected.", "assistant")

    def choose_workspace(self) -> None:
        selected = filedialog.askdirectory(initialdir=str(self.workspace))
        if selected:
            self.workspace = Path(selected).resolve()
            self.settings.workspace = self.workspace
            self.path_label.configure(text=str(self.workspace))
            self.messages = [{"role": "system", "content": SYSTEM_PROMPT + f"\nWorkspace: {self.workspace}"}]
            self.refresh_files()
            self.refresh_diff()

    def refresh_files(self) -> None:
        self.files.delete(*self.files.get_children())
        root_id = self.files.insert("", "end", text=self.workspace.name or str(self.workspace),
                                    values=[str(self.workspace)], open=True)
        self._populate(root_id, self.workspace, depth=0)

    def _populate(self, parent: str, folder: Path, depth: int) -> None:
        if depth > 2:
            return
        try:
            children = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
            for item in children:
                if item.name in {".git", ".venv", "venv", "node_modules", "__pycache__", ".codeagent", "dist", "build"}:
                    continue
                node = self.files.insert(parent, "end", text=item.name, values=[str(item)])
                if item.is_dir():
                    self.files.insert(node, "end", text="…", values=["__placeholder__"])
        except OSError:
            pass

    def _expand_tree(self, _event) -> None:
        node = self.files.focus()
        values = self.files.item(node, "values")
        if not values or values[0] == "__placeholder__":
            return
        path = Path(values[0])
        if not path.is_dir():
            return
        self.files.delete(*self.files.get_children(node))
        self._populate(node, path, depth=len(path.relative_to(self.workspace).parts) + 1)

    def open_selected(self, _event=None) -> None:
        node = self.files.focus()
        values = self.files.item(node, "values")
        if not values or values[0] == "__placeholder__":
            return
        path = Path(values[0])
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                messagebox.showerror("Open file", str(exc))
                return
            win = tk.Toplevel(self)
            win.title(str(path.relative_to(self.workspace)))
            win.geometry("900x650")
            view = tk.Text(win, bg="#111318", fg="#e5e7eb", insertbackground="white",
                           wrap="none", font=("Consolas", 10))
            view.pack(fill="both", expand=True)
            view.insert("1.0", content)
            view.configure(state="disabled")

    def refresh_diff(self) -> None:
        def worker():
            try:
                result = subprocess.run(["git", "diff", "--", "."], cwd=self.workspace,
                    capture_output=True, text=True, timeout=10, check=False)
                staged = subprocess.run(["git", "diff", "--cached", "--", "."], cwd=self.workspace,
                    capture_output=True, text=True, timeout=10, check=False)
                output = (result.stdout + "\n" + staged.stdout).strip() or "No tracked changes."
            except (OSError, subprocess.SubprocessError) as exc:
                output = f"Git diff unavailable: {exc}"
            self.events.put(("diff", output))
        threading.Thread(target=worker, daemon=True).start()

    def send(self) -> None:
        if self.busy:
            return
        prompt = self.prompt.get("1.0", "end").strip()
        if not prompt:
            return
        self.prompt.delete("1.0", "end")
        self._append("You", prompt, "user")
        self.messages.append({"role": "user", "content": prompt})
        self.busy = True
        self.send_button.configure(state="disabled")
        self.status.configure(text="◌  MODEL GENERATING")
        allow_write = self.allow_write.get()
        allow_shell = self.allow_shell.get()
        threading.Thread(target=self._run_turn, args=(allow_write, allow_shell), daemon=True).start()

    def _run_turn(self, allow_write: bool, allow_shell: bool) -> None:
        registry = None
        try:
            settings = Settings(
                base_url=self.settings.base_url, api_key=self.settings.api_key,
                model=self.settings.model, request_timeout=self.settings.request_timeout,
                max_tokens=self.settings.max_tokens, temperature=self.settings.temperature,
                top_p=self.settings.top_p, workspace=self.workspace,
                allow_write=allow_write, allow_shell=allow_shell,
                max_file_bytes=self.settings.max_file_bytes,
                sandbox_image=self.settings.sandbox_image, sandbox_memory=self.settings.sandbox_memory,
                sandbox_cpus=self.settings.sandbox_cpus, sandbox_timeout=self.settings.sandbox_timeout,
            )
            registry = build_registry(self.workspace, allow_write=settings.allow_write,
                allow_shell=settings.allow_shell, max_file_bytes=settings.max_file_bytes,
                sandbox_image=settings.sandbox_image, sandbox_memory=settings.sandbox_memory,
                sandbox_cpus=settings.sandbox_cpus, sandbox_timeout=settings.sandbox_timeout)
            headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
            url = settings.base_url.rstrip("/") + "/chat/completions"
            for _ in range(20):
                payload = {"model": settings.model, "messages": self.messages,
                           "temperature": settings.temperature, "top_p": settings.top_p,
                           "max_tokens": settings.max_tokens}
                specs = registry.specs()
                if specs:
                    payload.update({"tools": specs, "tool_choice": "auto"})
                response = httpx.post(url, json=payload, headers=headers,
                                      timeout=settings.request_timeout)
                response.raise_for_status()
                data = response.json()
                message = data["choices"][0]["message"]
                self.messages.append(message)
                calls = message.get("tool_calls") or []
                if not calls:
                    self.events.put(("answer", message.get("content") or "(empty response)"))
                    break
                for call in calls:
                    fn = call.get("function", {})
                    name, args = fn.get("name", ""), fn.get("arguments", "{}")
                    self.events.put(("tool", f"↳ {name}({args[:500]})"))
                    try:
                        result = registry.execute(name, args)
                    except Exception as exc:
                        result = f"TOOL_ERROR: {type(exc).__name__}: {exc}"
                    self.messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                          "name": name, "content": result[:20000]})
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
                if kind == "answer":
                    self._append("CodeAgent", value, "assistant")
                elif kind == "tool":
                    self._append("TOOL", value, "tool")
                elif kind == "error":
                    self._append("ERROR", value, "error")
                elif kind == "diff":
                    self.diff.delete("1.0", "end")
                    self.diff.insert("1.0", value)
                elif kind == "finished":
                    self.busy = False
                    self.send_button.configure(state="normal")
                    self.status.configure(text="●  READY · ONE LLAMA.CPP MODEL")
                    self.refresh_files()
                    self.refresh_diff()
        except queue.Empty:
            pass
        self.after(100, self._drain)


def main() -> None:
    app = CodexDesktop()
    app._append("CodeAgent", "Local-first coding workspace · one llama.cpp model · tool-driven edits.", "assistant")
    app.mainloop()


if __name__ == "__main__":
    main()
