"""GTK4 desktop control center for CodeAgent."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

from .desktop_monitor import latest_engineering_run, parse_prometheus_metrics, token_totals

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

ROLES = ("architect", "developer", "tester", "reviewer", "debugger")
ROLE_LABELS = {
    "architect": "Architect · System design",
    "developer": "Developer · Code generation",
    "tester": "Tester · Test analysis",
    "reviewer": "Reviewer · Independent review",
    "debugger": "Debugger · Root-cause analysis",
}


def desktop_config_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "CodeAgent" / "desktop.json"


def project_root() -> Path:
    config = desktop_config_path()
    try:
        saved = json.loads(config.read_text(encoding="utf-8")).get("workspace")
        if saved and Path(saved).is_dir():
            return Path(saved).resolve()
    except (OSError, ValueError, TypeError):
        pass
    return Path.cwd().resolve()


def save_desktop_config(workspace: Path) -> None:
    config = desktop_config_path()
    config.parent.mkdir(parents=True, exist_ok=True)
    temp = config.with_suffix(".json.tmp")
    temp.write_text(json.dumps({"workspace": str(workspace)}, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(config)


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def write_env(path: Path, values: dict[str, str]) -> None:
    existing = read_env(path)
    for key, value in values.items():
        if value is None:
            existing.pop(key, None)
        else:
            existing[key] = value
    content = "# CodeAgent desktop configuration. Keep this file private.\n"
    content += "".join(f'{key}="{value.replace(chr(34), chr(92)+chr(34))}"\n'
                       for key, value in sorted(existing.items()))
    temp = path.with_suffix(".env.tmp")
    temp.write_text(content, encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(path)


class CodeAgentWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application):
        super().__init__(application=app, title="CodeAgent · Engineering Studio")
        self.set_default_size(1440, 940)
        self.set_size_request(900, 640)
        self.set_resizable(True)
        self.root = project_root()
        self.env_path = self.root / ".env"
        self.env = read_env(self.env_path)
        self.run_id = ""
        self.busy = False
        self._monitor_busy = False
        self.server_process: subprocess.Popen | None = None
        self.server_log_thread: threading.Thread | None = None
        self.fields: dict[str, Gtk.Entry] = {}
        self._build_shell()
        GLib.timeout_add_seconds(3, self._schedule_monitor)
        self._schedule_monitor()
        self._load_profiles()
        if not (self.root / ".codeagent" / "desktop-onboarding.done").exists():
            self.show_page("setup")

    def _build_shell(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        outer.add_css_class("app-shell")
        self.set_child(outer)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar.set_size_request(248, -1)
        sidebar.add_css_class("sidebar")
        brand = Gtk.Label(label="CODEAGENT")
        brand.add_css_class("brand")
        sidebar.append(brand)
        subtitle = Gtk.Label(label="AUTONOMOUS ENGINEERING")
        subtitle.add_css_class("sidebar-subtitle")
        sidebar.append(subtitle)
        self.nav = {}
        for key, label, icon in [
            ("dashboard", "Overview", "⌂"),
            ("setup", "First-run setup", "✦"),
            ("models", "Model profiles", "◈"),
            ("tasks", "Engineering tasks", "⇄"),
            ("settings", "Runtime settings", "⚙"),
        ]:
            button = Gtk.Button(label=f"{icon}    {label}")
            button.add_css_class("nav-button")
            button.set_halign(Gtk.Align.FILL)
            button.connect("clicked", lambda _b, page=key: self.show_page(page))
            sidebar.append(button)
            self.nav[key] = button
        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        sidebar.append(spacer)
        platform_name = "WINDOWS · NATIVE GTK" if os.name == "nt" else "LOCAL RUNTIME"
        self.status_label = Gtk.Label(label=f"●  {platform_name}")
        self.status_label.add_css_class("runtime-status")
        self.status_label.set_halign(Gtk.Align.START)
        sidebar.append(self.status_label)
        outer.append(sidebar)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        content.add_css_class("content-area")
        outer.append(content)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.add_css_class("topbar")
        self.page_title = Gtk.Label(label="Overview")
        self.page_title.add_css_class("page-title")
        self.page_title.set_halign(Gtk.Align.START)
        header.append(self.page_title)
        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        right.set_halign(Gtk.Align.END)
        right.set_hexpand(True)
        self.workspace_label = Gtk.Label(label=str(self.root))
        self.workspace_label.add_css_class("muted")
        right.append(self.workspace_label)
        refresh = Gtk.Button(label="↻  Refresh")
        refresh.connect("clicked", lambda _b: self.refresh_dashboard())
        right.append(refresh)
        header.append(right)
        content.append(header)
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(140)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        content.append(self.stack)
        self._build_dashboard()
        self._build_setup()
        self._build_models()
        self._build_tasks()
        self._build_settings()
        self._load_css()

    def _page(self, name: str, title: str) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.set_margin_top(26)
        page.set_margin_bottom(26)
        page.set_margin_start(30)
        page.set_margin_end(30)
        page.set_vexpand(True)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(page)
        self.stack.add_named(scroll, name)
        return page

    def _heading(self, parent, title: str, description: str = ""):
        label = Gtk.Label(label=title)
        label.add_css_class("section-title")
        label.set_halign(Gtk.Align.START)
        parent.append(label)
        if description:
            sub = Gtk.Label(label=description)
            sub.add_css_class("muted")
            sub.set_wrap(True)
            sub.set_halign(Gtk.Align.START)
            parent.append(sub)

    def _card(self, parent, title: str, description: str = "") -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("surface-card")
        title_label = Gtk.Label(label=title)
        title_label.add_css_class("card-title")
        title_label.set_halign(Gtk.Align.START)
        card.append(title_label)
        if description:
            desc = Gtk.Label(label=description)
            desc.add_css_class("muted")
            desc.set_wrap(True)
            desc.set_halign(Gtk.Align.START)
            card.append(desc)
        parent.append(card)
        return card

    def _entry(self, parent, label: str, value: str = "", key: str | None = None,
               placeholder: str = "") -> Gtk.Entry:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        caption = Gtk.Label(label=label)
        caption.add_css_class("field-label")
        caption.set_halign(Gtk.Align.START)
        box.append(caption)
        entry = Gtk.Entry()
        entry.set_text(value)
        entry.set_placeholder_text(placeholder)
        entry.set_hexpand(True)
        box.append(entry)
        parent.append(box)
        if key:
            self.fields[key] = entry
        return entry

    def _button(self, parent, label: str, callback, primary=False):
        button = Gtk.Button(label=label)
        button.add_css_class("primary-button" if primary else "secondary-button")
        button.set_halign(Gtk.Align.START)
        button.connect("clicked", callback)
        parent.append(button)
        return button

    def _build_dashboard(self):
        page = self._page("dashboard", "Overview")
        self._heading(page, "Engineering command center",
                      "Five independent AI roles, isolated worktrees and human-approved patches.")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        page.append(row)
        for title, value, note in [
            ("AGENT ROLES", "05", "Independent contexts"),
            ("MODEL ROUTING", "LOCAL", "llama.cpp compatible"),
            ("PATCH POLICY", "APPROVAL", "Human gate enabled"),
        ]:
            card = self._card(row, title, note)
            value_label = Gtk.Label(label=value)
            value_label.add_css_class("metric-value")
            value_label.set_halign(Gtk.Align.START)
            card.append(value_label)
        card = self._card(page, "Start an engineering task",
                          "A task begins with analysis and a staged diff. Applying changes requires explicit approval.")
        self.task_entry = Gtk.Entry()
        self.task_entry.set_placeholder_text("Describe the change you want the engineering team to implement…")
        card.append(self.task_entry)
        self.test_entry = Gtk.Entry()
        self.test_entry.set_placeholder_text("Optional sandbox test command, e.g. pytest -q")
        card.append(self.test_entry)
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        card.append(controls)
        self._button(controls, "Run Architect → Developer", self.start_task, True)
        self._button(controls, "Probe all model endpoints", self.probe_models)
        self._heading(page, "Five-agent workflow")
        roles = Gtk.Grid(column_spacing=10, row_spacing=10)
        page.append(roles)
        for i, role in enumerate(ROLES):
            item = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            item.add_css_class("role-tile")
            name = Gtk.Label(label=role.upper())
            name.add_css_class("role-name")
            name.set_halign(Gtk.Align.START)
            item.append(name)
            detail = Gtk.Label(label=ROLE_LABELS[role].split("·", 1)[1].strip())
            detail.add_css_class("muted")
            detail.set_halign(Gtk.Align.START)
            item.append(detail)
            roles.attach(item, i, 0, 1, 1)
        telemetry = self._card(page, "Live system telemetry", "GPU memory and token counters appear only when measurable.")
        self.telemetry_label = Gtk.Label(label="Waiting for runtime telemetry…")
        self.telemetry_label.set_halign(Gtk.Align.START)
        self.telemetry_label.set_selectable(True)
        telemetry.append(self.telemetry_label)
        self._heading(page, "Live five-agent task graph", "Persisted workflow state · refreshes every 3 seconds")
        self.agent_graph = Gtk.Grid(column_spacing=8, row_spacing=8)
        page.append(self.agent_graph)
        self.dashboard_output = self._output(page, "Activity and diagnostic output")
        self.live_log = self._output(page, "Live process log")

    def _build_setup(self):
        page = self._page("setup", "First-run setup")
        self._heading(page, "Welcome to CodeAgent",
                      "The setup wizard checks your machine, connects local model servers and validates the engineering runtime.")
        self.setup_step = Gtk.Label(label="STEP 1 OF 4  ·  SYSTEM CHECK")
        self.setup_step.add_css_class("step-indicator")
        self.setup_step.set_halign(Gtk.Align.START)
        page.append(self.setup_step)
        self.setup_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.append(self.setup_body)
        self._render_setup_step(0)
        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        page.append(nav)
        self._button(nav, "Back", lambda _b: self._render_setup_step(max(0, self.setup_index - 1)))
        self._button(nav, "Continue", lambda _b: self._render_setup_step(min(3, self.setup_index + 1)), True)
        self._button(nav, "Run checks / Finish", self.finish_setup)

    def _render_setup_step(self, index: int):
        self.setup_index = index
        names = ["SYSTEM CHECK", "WORKSPACE", "FIVE MODEL PROFILES", "VALIDATION"]
        self.setup_step.set_text(f"STEP {index + 1} OF 4  ·  {names[index]}")
        child = self.setup_body.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.setup_body.remove(child)
            child = nxt
        if index == 0:
            card = self._card(self.setup_body, "Prerequisites",
                              "CodeAgent runs locally. Docker is needed only for isolated test execution.")
            for label, binary in [("Python 3.12+", sys.executable), ("Git", shutil.which("git") or ""),
                                  ("Docker", shutil.which("docker") or ""),
                                  ("llama.cpp server", shutil.which("llama-server") or shutil.which("llama-server.exe") or "")]:
                status = "DETECTED" if binary else "NOT FOUND · optional until used"
                line = Gtk.Label(label=f"{label:<22} {status}")
                line.set_halign(Gtk.Align.START)
                line.add_css_class("check-line")
                card.append(line)
            self._button(card, "Re-check prerequisites", lambda _b: self._render_setup_step(0))
        elif index == 1:
            card = self._card(self.setup_body, "Project workspace",
                              "Choose the repository that CodeAgent will index and modify through isolated Git worktrees.")
            self.workspace_entry = self._entry(card, "Workspace directory", str(self.root))
            self._button(card, "Choose folder…", self.choose_workspace)
        elif index == 2:
            card = self._card(self.setup_body, "Role model routing",
                              "Use a different endpoint/model for each role, or leave endpoint overrides empty to inherit the default.")
            self._entry(card, "Default API base URL", self.env.get("CODEAGENT_BASE_URL", "http://127.0.0.1:8080/v1"), "CODEAGENT_BASE_URL")
            self._entry(card, "Default model ID", self.env.get("CODEAGENT_MODEL", "local-model"), "CODEAGENT_MODEL")
            for role in ROLES:
                self._entry(card, f"{role.title()} · endpoint", self.env.get(f"CODEAGENT_{role.upper()}_BASE_URL", ""), f"CODEAGENT_{role.upper()}_BASE_URL", "inherit default endpoint")
                self._entry(card, f"{role.title()} · model ID", self.env.get(f"CODEAGENT_{role.upper()}_MODEL", ""), f"CODEAGENT_{role.upper()}_MODEL", "inherit default model")
        else:
            card = self._card(self.setup_body, "Validation plan",
                              "The wizard saves configuration, probes /v1/models for each role, and reports Docker/Git readiness. It does not download multi-gigabyte GGUF files automatically.")
            for item in ["Configuration saved to workspace .env (permissions restricted where supported)",
                         "Five role endpoints checked independently",
                         "Git and Docker availability reported",
                         "Patch approval remains mandatory"]:
                line = Gtk.Label(label="✓  " + item)
                line.set_halign(Gtk.Align.START)
                line.set_wrap(True)
                card.append(line)

    def choose_workspace(self, _button):
        dialog = Gtk.FileDialog(title="Select project workspace")
        dialog.select_folder(self, None, self._folder_selected, None)

    def _folder_selected(self, dialog, result, _data):
        try:
            folder = dialog.select_folder_finish(result)
            self.workspace_entry.set_text(folder.get_path())
        except GLib.Error:
            pass

    def finish_setup(self, _button):
        self._save_fields()
        workspace = Path(self.workspace_entry.get_text()).expanduser() if hasattr(self, "workspace_entry") else self.root
        if not workspace.is_dir():
            self._notify("Workspace path is not an existing directory.")
            return
        self.root = workspace.resolve()
        self.env_path = self.root / ".env"
        self.env = read_env(self.env_path)
        save_desktop_config(self.root)
        self.workspace_label.set_text(str(self.root))
        self._save_fields()
        self._run_async([sys.executable, "-m", "codeagent.cli", "models"],
                        lambda code, out: self._setup_done(code, out))

    def _setup_done(self, code, output):
        self.dashboard_output.get_buffer().set_text(output)
        if code == 0:
            done = self.root / ".codeagent" / "desktop-onboarding.done"
            done.parent.mkdir(parents=True, exist_ok=True)
            done.write_text("completed\n", encoding="utf-8")
            self._notify("Setup completed. All configured model endpoints responded.")
            self.show_page("dashboard")
        else:
            self._notify("Setup saved. Some model endpoints need attention; inspect diagnostics.")

    def _build_models(self):
        page = self._page("models", "Model profiles")
        self._heading(page, "Independent inference profiles",
                      "Each role has a separate model selection and conversation. Shared endpoints are protected by admission control.")
        card = self._card(page, "Default endpoint", "Used when a role does not override its endpoint or model.")
        self._entry(card, "API base URL", self.env.get("CODEAGENT_BASE_URL", "http://127.0.0.1:8080/v1"), "CODEAGENT_BASE_URL")
        self._entry(card, "Model ID", self.env.get("CODEAGENT_MODEL", "local-model"), "CODEAGENT_MODEL")
        self._entry(card, "API key", self.env.get("CODEAGENT_API_KEY", "local"), "CODEAGENT_API_KEY")
        grid = Gtk.Grid(column_spacing=12, row_spacing=12)
        page.append(grid)
        for i, role in enumerate(ROLES):
            card = self._card(grid, ROLE_LABELS[role])
            card.set_hexpand(True)
            self._entry(card, "Endpoint override", self.env.get(f"CODEAGENT_{role.upper()}_BASE_URL", ""), f"CODEAGENT_{role.upper()}_BASE_URL", "inherit default")
            self._entry(card, "Model ID override", self.env.get(f"CODEAGENT_{role.upper()}_MODEL", ""), f"CODEAGENT_{role.upper()}_MODEL", "inherit default")
            self._entry(card, "Temperature", self.env.get(f"CODEAGENT_{role.upper()}_TEMPERATURE", ""), f"CODEAGENT_{role.upper()}_TEMPERATURE", "global default")
            grid.attach(card, i % 2, i // 2, 1, 1)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        page.append(actions)
        self._button(actions, "Save profiles", lambda _b: self._save_fields(), True)
        self._button(actions, "Probe all five roles", self.probe_models)
        self.models_output = self._output(page, "Endpoint diagnostics")

    def _build_tasks(self):
        page = self._page("tasks", "Engineering tasks")
        self._heading(page, "Task lifecycle",
                      "Inspect staged patches, run sandbox tests and approve each patch explicitly.")
        card = self._card(page, "Resume an existing run")
        self.run_id_entry = Gtk.Entry()
        self.run_id_entry.set_placeholder_text("Engineering RUN_ID")
        card.append(self.run_id_entry)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        card.append(actions)
        self._button(actions, "Load status", self.load_status)
        self._button(actions, "Approve and resume patch", self.approve_patch, True)
        self.task_output = self._output(page, "Run details, patch preview and test evidence")
        self._heading(page, "Dependency graph")
        self.task_graph = Gtk.Grid(column_spacing=8, row_spacing=8)
        page.append(self.task_graph)
        self.task_log = self._output(page, "Live execution log")

    def _build_settings(self):
        page = self._page("settings", "Runtime settings")
        self._heading(page, "Execution and safety",
                      "Tune concurrency and local sandbox behavior. Patch application always requires operator approval.")
        card = self._card(page, "Inference concurrency")
        self._entry(card, "Maximum simultaneous generations across endpoints",
                    self.env.get("CODEAGENT_GLOBAL_MAX_PARALLEL_REQUESTS", "1"),
                    "CODEAGENT_GLOBAL_MAX_PARALLEL_REQUESTS")
        self._entry(card, "Maximum requests per endpoint",
                    self.env.get("CODEAGENT_ENDPOINT_MAX_PARALLEL_REQUESTS", "1"),
                    "CODEAGENT_ENDPOINT_MAX_PARALLEL_REQUESTS")
        self._entry(card, "Request timeout (seconds)",
                    self.env.get("CODEAGENT_REQUEST_TIMEOUT", "180"),
                    "CODEAGENT_REQUEST_TIMEOUT")
        card2 = self._card(page, "Workspace and permissions",
                           "Write and shell access are requested per task, never silently enabled by this screen.")
        self._entry(card2, "Sandbox image", self.env.get("CODEAGENT_SANDBOX_IMAGE", "codeagent-sandbox:py312"), "CODEAGENT_SANDBOX_IMAGE")
        self._button(page, "Save runtime settings", lambda _b: self._save_fields(), True)
        server = self._card(page, "llama.cpp server control", "Launches a local llama-server with explicit arguments; no shell is used.")
        self.server_fields = {}
        self.server_fields["binary"] = self._entry(server, "llama-server executable", self.env.get("CODEAGENT_LLAMA_SERVER", shutil.which("llama-server") or ""), "CODEAGENT_LLAMA_SERVER", placeholder="C:\\msys64\\ucrt64\\bin\\llama-server.exe")
        self.server_fields["model"] = self._entry(server, "GGUF model file", self.env.get("CODEAGENT_LLAMA_MODEL", ""), "CODEAGENT_LLAMA_MODEL", placeholder="D:\\Models\\model.gguf")
        self.server_fields["port"] = self._entry(server, "Port", self.env.get("CODEAGENT_LLAMA_PORT", "8080"), "CODEAGENT_LLAMA_PORT")
        self.server_fields["context"] = self._entry(server, "Context length", self.env.get("CODEAGENT_LLAMA_CONTEXT", "8192"), "CODEAGENT_LLAMA_CONTEXT")
        self.server_fields["gpu_layers"] = self._entry(server, "GPU layers (-ngl)", self.env.get("CODEAGENT_LLAMA_GPU_LAYERS", "99"), "CODEAGENT_LLAMA_GPU_LAYERS")
        server_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        server.append(server_actions)
        self._button(server_actions, "Start llama.cpp", self.start_model_server, True)
        self._button(server_actions, "Stop managed server", self.stop_model_server)
        self.server_status = Gtk.Label(label="Server not managed by this window")
        self.server_status.set_halign(Gtk.Align.START)
        server.append(self.server_status)

    def _output(self, parent, title):
        card = self._card(parent, title)
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_size_request(-1, 170)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(170)
        scroll.set_child(view)
        card.append(scroll)
        return view

    def _load_profiles(self):
        # Values are refreshed as pages are created; environment is authoritative.
        pass

    def _save_fields(self):
        updates = {key: (widget.get_text().strip() or None) for key, widget in self.fields.items()}
        write_env(self.env_path, updates)
        self.env = read_env(self.env_path)
        self._notify(f"Configuration saved: {self.env_path}")

    def probe_models(self, _button):
        self._save_fields()
        self._run_async([sys.executable, "-m", "codeagent.cli", "models"],
                        lambda code, out: self._set_output(self.models_output if hasattr(self, "models_output") else self.dashboard_output, code, out))

    def start_task(self, _button):
        task = self.task_entry.get_text().strip()
        if not task:
            self._notify("Describe the engineering task first.")
            return
        self._save_fields()
        command = [sys.executable, "-m", "codeagent.cli", "engineering", "run", task,
                   "--workspace", str(self.root), "--allow-write"]
        test = self.test_entry.get_text().strip()
        if test:
            command += ["--allow-shell", "--test-command", test]
        self._run_async(command, self._task_started)

    def _task_started(self, code, output):
        self._set_output(self.dashboard_output, code, output)
        try:
            import json
            data = json.loads(output)
            self.run_id = data.get("id", "")
            if self.run_id:
                self.run_id_entry.set_text(self.run_id)
                self.task_output.get_buffer().set_text(output)
                self.show_page("tasks")
        except (ValueError, AttributeError):
            pass

    def load_status(self, _button):
        run_id = self.run_id_entry.get_text().strip()
        if not run_id:
            self._notify("Enter a RUN_ID.")
            return
        self._run_async([sys.executable, "-m", "codeagent.cli", "engineering", "status",
                         "--workspace", str(self.root), "--id", run_id],
                        lambda code, out: self._set_output(self.task_output, code, out))

    def approve_patch(self, _button):
        run_id = self.run_id_entry.get_text().strip()
        if not run_id:
            self._notify("Enter a RUN_ID and inspect its patch preview first.")
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("Apply the staged patch?")
        dialog.set_detail("This is an explicit approval. The patch will be applied only in the isolated task worktree; subsequent test/review gates still run.")
        dialog.set_buttons(["Cancel", "Approve patch"])
        dialog.set_default_button(0)
        dialog.set_cancel_button(0)
        dialog.choose(self, None, self._approval_selected, run_id)

    def _approval_selected(self, dialog, result, run_id):
        try:
            choice = dialog.choose_finish(result)
        except GLib.Error:
            return
        if choice != 1:
            return
        self._run_async([sys.executable, "-m", "codeagent.cli", "engineering", "resume",
                         "--workspace", str(self.root), "--id", run_id, "--approve-patch", "--allow-write", "--allow-shell"],
                        lambda code, out: self._set_output(self.task_output, code, out))

    def _run_async(self, command, callback):
        if self.busy:
            self._notify("A background operation is already running.")
            return
        self.busy = True
        self.status_label.set_text("●  WORKING")
        def worker():
            try:
                env = os.environ.copy()
                env.update(self.env)
                process = subprocess.Popen(command, cwd=self.root, env=env, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                    bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                chunks = []
                started = time.monotonic()
                assert process.stdout is not None
                for line in process.stdout:
                    chunks.append(line)
                    GLib.idle_add(self._append_live_log, line.rstrip("\n"))
                    if time.monotonic() - started > 3600:
                        process.kill()
                        raise TimeoutError("Background operation exceeded 3600 seconds")
                code = process.wait()
                output = "".join(chunks).strip()
            except Exception as exc:
                output, code = f"{type(exc).__name__}: {exc}", 1
            GLib.idle_add(self._finish_async, callback, code, output)
        threading.Thread(target=worker, daemon=True).start()

    def _finish_async(self, callback, code, output):
        self.busy = False
        self.status_label.set_text("●  " + ("WINDOWS · NATIVE GTK" if os.name == "nt" else "LOCAL RUNTIME"))
        callback(code, output)
        return GLib.SOURCE_REMOVE

    def _set_output(self, view, code, output):
        if view:
            view.get_buffer().set_text(f"Exit code: {code}\n\n{output}")
        if code:
            self._notify("Operation failed. Read the diagnostic output.")
        return GLib.SOURCE_REMOVE

    def _notify(self, message):
        dialog = Gtk.AlertDialog()
        dialog.set_message("CodeAgent")
        dialog.set_detail(message)
        dialog.set_buttons(["OK"])
        dialog.show(self)

    def refresh_dashboard(self):
        self.probe_models(None)

    def show_page(self, name):
        titles = {"dashboard": "Overview", "setup": "First-run setup", "models": "Model profiles",
                  "tasks": "Engineering tasks", "settings": "Runtime settings"}
        self.stack.set_visible_child_name(name)
        self.page_title.set_text(titles.get(name, "CodeAgent"))
        for key, button in self.nav.items():
            button.remove_css_class("nav-active")
            if key == name:
                button.add_css_class("nav-active")


    def _append_live_log(self, line: str):
        for view in (getattr(self, "live_log", None), getattr(self, "task_log", None)):
            if view is None:
                continue
            buffer = view.get_buffer()
            buffer.insert(buffer.get_end_iter(), line + "\n")
            lines = buffer.get_line_count()
            if lines > 1500:
                buffer.delete(buffer.get_start_iter(), buffer.get_iter_at_line(lines - 1500))
        return GLib.SOURCE_REMOVE

    def _schedule_monitor(self):
        if self._monitor_busy:
            return GLib.SOURCE_CONTINUE
        self._monitor_busy = True

        def collect():
            snapshot = {"run": latest_engineering_run(self.root), "server": {}, "gpu": None}
            parsed = urlsplit(self.env.get("CODEAGENT_BASE_URL", "http://127.0.0.1:8080/v1"))
            if parsed.scheme and parsed.netloc:
                root = f"{parsed.scheme}://{parsed.netloc}"
                for name in ("health", "metrics"):
                    try:
                        request = urllib.request.Request(root + "/" + name)
                        with urllib.request.urlopen(request, timeout=1.2) as response:
                            body = response.read(2_000_000).decode("utf-8", errors="replace")
                        snapshot["server"][name] = body if name == "metrics" else response.status
                    except (OSError, urllib.error.URLError, TimeoutError):
                        pass
            try:
                gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                    "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=1.5,
                    check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if gpu.returncode == 0 and gpu.stdout.strip():
                    snapshot["gpu"] = gpu.stdout.strip().splitlines()[0]
            except (OSError, subprocess.SubprocessError):
                pass
            metrics = parse_prometheus_metrics(snapshot["server"].get("metrics", ""))
            snapshot["tokens"] = token_totals(metrics)
            snapshot["server"]["processing"] = metrics.get("llamacpp:requests_processing")
            GLib.idle_add(self._render_monitor, snapshot)

        threading.Thread(target=collect, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def _render_monitor(self, snapshot: dict):
        self._monitor_busy = False
        gpu = snapshot.get("gpu") or "unavailable (nvidia-smi not found)"
        tokens = snapshot.get("tokens", {})
        prompt, generated = tokens.get("prompt_tokens"), tokens.get("generated_tokens")
        prompt_text = f"{prompt:,.0f}" if prompt is not None else "not exported by server"
        generated_text = f"{generated:,.0f}" if generated is not None else "not exported by server"
        server = snapshot.get("server", {})
        health = "reachable" if "health" in server or "metrics" in server else "not detected"
        self.telemetry_label.set_text(
            f"GPU: {gpu}\nllama-server: {health} · active requests: {server.get('processing', 'n/a')}\n"
            f"Prompt tokens (cumulative): {prompt_text} · generated tokens (cumulative): {generated_text}")
        run = snapshot.get("run")
        self._draw_agent_graph(self.agent_graph, run)
        self._draw_agent_graph(self.task_graph, run)
        return GLib.SOURCE_REMOVE

    def _draw_agent_graph(self, grid: Gtk.Grid, run: dict | None):
        child = grid.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            grid.remove(child)
            child = nxt
        if not run:
            label = Gtk.Label(label="No persisted engineering run yet.")
            label.set_halign(Gtk.Align.START)
            grid.attach(label, 0, 0, 1, 1)
            return
        labels = {"architect": "ARCHITECT", "developer": "DEVELOPER",
                  "tester": "TESTER", "reviewer": "REVIEWER", "debugger": "DEBUGGER"}
        dependencies = {"architect": "START", "developer": "↑ Architect",
                        "tester": "↑ Developer", "reviewer": "↑ Developer",
                        "debugger": "↑ Tester + Reviewer"}
        states = run.get("role_states", {})
        for index, role in enumerate(("architect", "developer", "tester", "reviewer", "debugger")):
            state = states.get(role, {}).get("status", "queued")
            tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            tile.add_css_class("role-tile")
            name = Gtk.Label(label=labels[role])
            name.add_css_class("role-name")
            name.set_halign(Gtk.Align.START)
            tile.append(name)
            status = Gtk.Label(label=state.upper())
            status.set_halign(Gtk.Align.START)
            status.add_css_class("muted")
            tile.append(status)
            dep = Gtk.Label(label=dependencies[role])
            dep.add_css_class("muted")
            dep.set_halign(Gtk.Align.START)
            tile.append(dep)
            grid.attach(tile, index, 0, 1, 1)
        summary = Gtk.Label(label=f"Run {run['id']} · {run.get('phase', 'unknown')} · {run.get('task', '')[:180]}")
        summary.set_halign(Gtk.Align.START)
        summary.set_wrap(True)
        grid.attach(summary, 0, 1, 5, 1)

    def start_model_server(self, _button):
        self._save_fields()
        if self.server_process and self.server_process.poll() is None:
            self._notify("A server started by this window is already running.")
            return
        values = {key: entry.get_text().strip() for key, entry in self.server_fields.items()}
        binary, model = Path(values["binary"]).expanduser(), Path(values["model"]).expanduser()
        try:
            port, context, gpu_layers = (int(values[key]) for key in ("port", "context", "gpu_layers"))
            if not (1 <= port <= 65535 and 256 <= context <= 1048576 and 0 <= gpu_layers <= 999):
                raise ValueError("Port/context/GPU-layer value is outside the allowed range.")
            if not binary.is_file() or not model.is_file():
                raise FileNotFoundError("Select an existing llama-server executable and GGUF model file.")
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return
        command = [str(binary), "-m", str(model), "--host", "127.0.0.1",
                   "--port", str(port), "-c", str(context), "-ngl", str(gpu_layers)]
        try:
            self.server_process = subprocess.Popen(command, cwd=self.root, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.server_status.set_text(f"Managed server PID {self.server_process.pid} · port {port}")
            self._append_live_log("Starting llama-server: " + " ".join(command))
            self.server_log_thread = threading.Thread(target=self._stream_server_log, daemon=True)
            self.server_log_thread.start()
        except OSError as exc:
            self._notify(f"Could not start llama-server: {exc}")

    def _stream_server_log(self):
        process = self.server_process
        if not process or not process.stdout:
            return
        for line in process.stdout:
            GLib.idle_add(self._append_live_log, "[llama-server] " + line.rstrip("\n"))
        return_code = process.wait()
        GLib.idle_add(self._server_exited, return_code)

    def _server_exited(self, return_code):
        self.server_status.set_text(f"llama-server exited · code {return_code}")
        return GLib.SOURCE_REMOVE

    def stop_model_server(self, _button):
        process = self.server_process
        if not process or process.poll() is not None:
            self.server_status.set_text("No managed llama-server process is running.")
            return
        process.terminate()
        self.server_status.set_text("Stopping managed llama-server…")
        threading.Thread(target=process.wait, daemon=True).start()

    def _load_css(self):
        css = b"""
        window { background: #0b1020; color: #e7ecf5; }
        .app-shell { background: #0b1020; }
        .sidebar { background: #10182b; padding: 26px 16px; }
        .brand { color: #8bb7ff; font-size: 24px; font-weight: 900; letter-spacing: 3px; }
        .sidebar-subtitle { color: #7183a4; font-size: 9px; letter-spacing: 2px; margin-bottom: 26px; }
        .nav-button { background: transparent; color: #aab8d0; border: 0; border-radius: 9px; padding: 12px; text-align: left; }
        .nav-active { background: #20365a; color: #ffffff; }
        .runtime-status { color: #6ee7b7; font-size: 11px; margin-top: 12px; }
        .content-area { background: #0b1020; }
        .topbar { padding: 18px 28px; border-bottom: 1px solid #1e2b43; }
        .page-title { font-size: 18px; font-weight: 700; color: #f5f7fb; }
        .muted { color: #91a0ba; font-size: 12px; }
        .section-title { font-size: 26px; font-weight: 800; color: #f4f7ff; }
        .surface-card { background: #121d32; border: 1px solid #233451; border-radius: 14px; padding: 18px; }
        .card-title { color: #dce7fb; font-size: 14px; font-weight: 700; }
        .metric-value { color: #8bb7ff; font-size: 27px; font-weight: 900; }
        .role-tile { background: #15233a; border: 1px solid #263a5c; border-radius: 10px; padding: 12px; }
        .role-name { color: #9bc1ff; font-weight: 800; }
        .field-label { color: #a8bad5; font-size: 11px; }
        entry { background: #0b1425; color: #f0f4fb; border: 1px solid #2b3d5b; border-radius: 8px; padding: 9px; }
        textview { background: #09111f; color: #c7d6ed; }
        .primary-button { background: #316bd6; color: white; border-radius: 8px; padding: 9px 15px; font-weight: 700; }
        .secondary-button { background: #1c2b45; color: #dbe7fa; border: 1px solid #31496d; border-radius: 8px; padding: 9px 15px; }
        .step-indicator { color: #8bb7ff; font-size: 11px; font-weight: 800; letter-spacing: 1px; }
        .check-line { color: #c3d0e4; font-family: monospace; }
        .role-tile { min-width: 120px; }
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(css)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class CodeAgentApplication(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.codeagent.desktop",
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        window = self.props.active_window
        if not window:
            window = CodeAgentWindow(self)
        window.present()


def main():
    app = CodeAgentApplication()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
