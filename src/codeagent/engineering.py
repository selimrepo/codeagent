"""Persistent end-to-end engineering workflow with isolated role contexts."""
from __future__ import annotations
import asyncio
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from .config import Settings
from .evaluation import EvaluationEngine
from .llm import ChatClient
from .model_profiles import profile_for
from .orchestrator import MultiAgentOrchestrator
from .patch_engine import PatchEngine
from .sandbox import DockerSandbox, SandboxLimits
from .worktrees import WorktreeManager
from .semantic_graph import SemanticCallGraph
from .tools import Tool, build_registry

ROLE_PROMPTS = {
 "architect": "You are the Architect. Inspect the task and repository context, identify impacted modules, contracts, risks and acceptance criteria. Return a concise actionable implementation plan. Do not write code.",
 "developer": "You are the Developer. Produce a complete git unified diff only. Include diff --git, --- and +++ headers and correct hunks. Do not use markdown fences. Make the smallest complete change. Never claim tests passed.",
 "tester": "You are the Tester. Independently assess the supplied test command output. Separate observed exit status from inferred coverage. Identify missing tests and likely regressions. Return TEST_VERDICT: PASS or TEST_VERDICT: FAIL first.",
 "reviewer": "You are the Reviewer. Independently inspect the patch and test evidence for correctness, security, compatibility and missing tests. Return VERDICT: APPROVE or VERDICT: REVISE first, followed by actionable evidence. Do not assume tests passed.",
 "debugger": "You are the Debugger. Diagnose concrete test/reviewer failures, identify likely root causes and give a precise correction brief. Do not invent test results.",
}

class EngineeringPipeline:
    """Runs five role-isolated models with per-role profiles and endpoint admission control."""

    def __init__(self, settings: Settings, event_callback: Callable[[str, dict[str, Any]], Any] | None = None):
        self.settings = settings
        self.event_callback = event_callback
        self.root = settings.resolved_workspace()
        self.state_dir = self.root / ".codeagent" / "engineering"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.worktrees = WorktreeManager(self.root)
        self.orchestrator = MultiAgentOrchestrator(self.root / ".codeagent")
        self.evaluation = EvaluationEngine(self.root / ".codeagent")
        self.tools = None
        self.profiles = {role: profile_for(settings, role) for role in ROLE_PROMPTS}
        # Clients sharing a llama-server endpoint share one limiter. This prevents
        # concurrent Tester/Reviewer requests from overcommitting a single GPU.
        endpoint_limits: dict[str, asyncio.Semaphore] = {}
        global_limit = asyncio.Semaphore(settings.global_max_parallel_requests)
        self.clients = {}
        for role, profile in self.profiles.items():
            key = profile.base_url.rstrip("/").casefold()
            limiter = endpoint_limits.setdefault(
                key, asyncio.Semaphore(profile.max_parallel_requests))
            self.clients[role] = ChatClient(
                profile.base_url, profile.api_key, profile.model, profile.timeout,
                temperature=profile.temperature, max_tokens=profile.max_tokens,
                top_p=profile.top_p, semaphore=limiter, global_semaphore=global_limit)

    async def _emit_event(self, kind: str, payload: dict[str, Any]) -> None:
        if self.event_callback is None:
            return
        result = self.event_callback(kind, payload)
        if asyncio.iscoroutine(result):
            await result

    async def close(self) -> None:
        await asyncio.gather(*(client.close() for client in self.clients.values()))
        if self.tools is not None:
            self.tools.close()
            self.tools = None
        self.orchestrator.close()
        self.evaluation.close()

    def _state_path(self, run_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise ValueError("Invalid engineering run id")
        return self.state_dir / f"{run_id}.json"

    def _save(self, state: dict[str, Any]) -> None:
        path = self._state_path(state["id"])
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)

    def _load(self, run_id: str) -> dict[str, Any]:
        path = self._state_path(run_id)
        if not path.is_file():
            raise FileNotFoundError(run_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def _open_tools(self, worktree: Path) -> None:
        if self.tools is not None:
            self.tools.close()
        self.tools = build_registry(worktree, allow_write=False, allow_shell=False,
            max_file_bytes=self.settings.max_file_bytes, sandbox_image=self.settings.sandbox_image,
            sandbox_memory=self.settings.sandbox_memory, sandbox_cpus=self.settings.sandbox_cpus,
            sandbox_timeout=self.settings.sandbox_timeout)
        semantic = SemanticCallGraph(worktree)
        self.tools._closers.append(semantic.close)
        schema = {"type": "object", "additionalProperties": False,
                  "properties": {"symbol": {"type": "string", "default": ""},
                                 "limit": {"type": "integer", "default": 500}}}
        self.tools.register(Tool("semantic_calls", "Search cross-file type-aware call edges; ambiguous calls are explicitly marked.",
            schema, lambda symbol="", limit=500: (semantic.index(),
                json.dumps(semantic.calls(symbol, limit), ensure_ascii=False))[1]))

        from .ide_control import IDEControlClient
        ide_client = IDEControlClient()
        ide_schema = {"type": "object", "additionalProperties": False,
                      "properties": {"ide": {"type": "string", "enum": ["unity", "vscode", "jetbrains"]}},
                      "required": ["ide"]}
        command_schema = {"type": "object", "additionalProperties": False,
                          "properties": {"ide": {"type": "string", "enum": ["unity", "vscode", "jetbrains"]},
                                         "command": {"type": "string"}, "arguments": {"type": "object", "default": {}}},
                          "required": ["ide", "command"]}
        self.tools.register(Tool("ide_health", "Inspect the connected IDE adapter and its advertised capabilities.",
            ide_schema, lambda ide: json.dumps(asyncio.run(ide_client.health(ide)), ensure_ascii=False)))
        self.tools.register(Tool("ide_command", "Run an allowlisted IDE command. Read-only inspection is default; mutations require operator --allow-write and adapter-specific approval.",
            command_schema, lambda ide, command, arguments=None: json.dumps(
                asyncio.run(ide_client.execute(ide, command, arguments or {}, allow_mutations=self.settings.allow_write)),
                ensure_ascii=False)))

    async def _ask(self, role: str, prompt: str) -> str:
        if self.tools is None:
            raise RuntimeError("Role tool registry has not been initialized")
        allowed = {"list_files", "read_file", "search_text", "index_repository",
                   "search_code", "list_symbols", "recall", "semantic_calls", "ide_health", "ide_command"}
        specs = [spec for spec in self.tools.specs() if spec["function"]["name"] in allowed]
        messages = [
            {"role": "system", "content": ROLE_PROMPTS[role] + "\nYou have read-only repository tools and authenticated IDE adapter tools. Inspect evidence before conclusions. IDE mutations are blocked unless the operator explicitly enabled --allow-write; never fabricate approval or claim an action succeeded without an observed adapter result."},
            {"role": "user", "content": prompt},
        ]
        for _ in range(8):
            await self._emit_event("agent.model.request", {"role": role, "model": self.profiles[role].model, "prompt_chars": len(messages[-1].get("content", ""))})
            response = await self.clients[role].complete(messages, specs)
            calls = response.get("tool_calls") or []
            await self._emit_event("agent.model.response", {"role": role, "model": self.profiles[role].model, "content_chars": len(response.get("content") or ""), "tool_calls": len(calls)})
            if not calls:
                return (response.get("content") or "").strip()
            messages.append(response)
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                raw = fn.get("arguments", "{}")
                if not isinstance(raw, str):
                    raw = json.dumps(raw)
                await self._emit_event("agent.tool.started", {"role": role, "tool": name})
                try:
                    output = self.tools.execute(name, raw)
                except Exception as exc:
                    output = f"TOOL_ERROR: {type(exc).__name__}: {exc}"
                await self._emit_event("agent.tool.completed", {"role": role, "tool": name, "output_chars": len(output), "failed": output.startswith("TOOL_ERROR:")})
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                 "name": name, "content": output[:16000]})
        return "Role step limit reached. Evidence gathered:\n" + (messages[-1].get("content") or "")

    def _role_task(self, role: str, title: str, dependencies: list[str]) -> dict:
        return self.orchestrator.create(role, title, dependencies=dependencies)

    def _transition(self, task: dict, status: str, result: Any = None) -> dict:
        return self.orchestrator.transition(task["id"], status, result)

    @staticmethod
    def _diff_only(text: str) -> str:
        start = text.find("diff --git ")
        if start < 0:
            start = text.find("--- a/")
        if start < 0:
            raise ValueError("Developer did not return a unified diff")
        diff = text[start:].strip() + "\n"
        if not ("--- " in diff and "+++ " in diff and "@@" in diff):
            raise ValueError("Developer response is not a complete unified diff")
        return diff

    def _repository_context(self, worktree: Path, task: str) -> str:
        ignored = {".git", ".venv", "venv", "node_modules", "target", "build", "dist", ".codeagent"}
        source_suffixes = {".py", ".java", ".kt", ".kts", ".cpp", ".cc", ".c", ".h", ".hpp",
                           ".rs", ".cs", ".ts", ".tsx", ".js", ".jsx", ".go", ".scala", ".sql"}
        tokens = {x.casefold() for x in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", task)}
        files: list[str] = []
        scored: list[tuple[int, str, str]] = []
        for path in sorted(worktree.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(worktree)
            if any(part in ignored for part in rel.parts):
                continue
            name = rel.as_posix()
            files.append(name)
            if path.suffix.lower() not in source_suffixes or path.stat().st_size > 80000:
                continue
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            folded = source.casefold()
            score = sum(3 for token in tokens if token in name.casefold())
            score += sum(1 for token in tokens if token in folded)
            if score:
                scored.append((score, name, source))
            if len(files) >= 400:
                break
        sections = ["Repository files (first 400):\n" + "\n".join(files)]
        manifests = {"README.md", "pyproject.toml", "package.json", "Cargo.toml", "build.gradle",
                     "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "pom.xml",
                     "go.mod", "Directory.Build.props", "global.json"}
        for rel in files:
            if Path(rel).name in manifests or rel.lower().endswith((".sln", ".csproj")):
                try:
                    data = (worktree / rel).read_text(encoding="utf-8", errors="replace")[:3500]
                    sections.append(f"\n--- {rel} ---\n{data}")
                except OSError:
                    continue
                if sum(map(len, sections)) > 14000:
                    break
        for _, rel, source in sorted(scored, reverse=True)[:12]:
            sections.append(f"\n--- relevant source: {rel} ---\n{source[:4500]}")
            if sum(map(len, sections)) > 30000:
                break
        try:
            graph = SemanticCallGraph(worktree)
            try:
                stats = graph.index()
                sections.append(f"\nStatic graph summary: {json.dumps(stats)}")
                relevant = []
                for token in sorted(tokens)[:8]:
                    relevant.extend(graph.symbols(token, 20))
                sections.append("Relevant symbols: " + json.dumps(relevant[:100], ensure_ascii=False)[:8000])
            finally:
                graph.close()
        except Exception as exc:
            sections.append(f"Static graph unavailable: {type(exc).__name__}: {exc}")
        return "\n".join(sections)[:40000]

    async def run(self, task: str, *, test_command: str = "", max_iterations: int = 2) -> dict[str, Any]:
        if not self.settings.allow_write:
            raise PermissionError("Engineering workflow requires --allow-write.")
        if test_command and not self.settings.allow_shell:
            raise PermissionError("Running tests requires --allow-shell and the Docker sandbox.")
        run_id = uuid.uuid4().hex
        wt = self.worktrees.create(task)
        self._open_tools(Path(wt["path"]))
        architect = self._role_task("architect", f"Architecture: {task}", [])
        developer = self._role_task("developer", f"Implement: {task}", [architect["id"]])
        tester = self._role_task("tester", f"Test: {task}", [developer["id"]])
        reviewer = self._role_task("reviewer", f"Review: {task}", [developer["id"]])
        debugger = self._role_task("debugger", f"Debug: {task}", [tester["id"], reviewer["id"]])
        repo_context = self._repository_context(Path(wt["path"]), task)
        state = {
            "id": run_id, "task": task, "worktree_id": wt["id"], "worktree_path": wt["path"],
            "phase": "planning", "created": time.time(), "test_command": test_command,
            "max_iterations": max(1, min(max_iterations, 4)), "iteration": 0,
            "role_tasks": {x["role"]: x["id"] for x in (architect, developer, tester, reviewer, debugger)},
            "model_profiles": {role: profile.public_dict() for role, profile in self.profiles.items()},
            "evidence": [], "patch_id": None, "approved": False,
        }
        self._save(state)
        self._transition(architect, "running")
        context = f"Task: {task}\nRepository root: {self.root}\nTask worktree: {wt['path']}\nRepository context:\n{repo_context}\n"
        role_started = time.monotonic()
        plan = await self._ask("architect", context + "Produce architecture plan, impacted files, constraints and acceptance criteria.")
        self.evaluation.record(task=task, agent="architect", success=bool(plan),
            duration=time.monotonic() - role_started, regressions=None,
            metadata={"run_id": run_id, "role_task_id": architect["id"], "model": self.profiles["architect"].model})
        self._transition(architect, "succeeded", {"plan": plan[:12000]})
        state["plan"] = plan
        self._transition(developer, "running")
        role_started = time.monotonic()
        diff_text = await self._ask("developer", context + f"Architecture plan:\n{plan}\nReturn a complete unified diff only.")
        diff = self._diff_only(diff_text)
        self.evaluation.record(task=task, agent="developer", success=True,
            duration=time.monotonic() - role_started, regressions=None,
            metadata={"run_id": run_id, "role_task_id": developer["id"], "patch_bytes": len(diff.encode()),
                      "model": self.profiles["developer"].model})
        self._transition(developer, "succeeded", {"diff_bytes": len(diff.encode())})
        patch_engine = PatchEngine(Path(wt["path"]), state_dir=self.state_dir / run_id / "patches")
        staged = patch_engine.stage(diff)
        state["patch_id"] = staged["id"]
        state["patch_preview"] = staged["preview"]
        state["phase"] = "awaiting_approval"
        self._save(state)
        return self._public_state(state) | {"message": "Patch staged. Inspect the preview, then resume with explicit --approve-patch."}

    def status(self, run_id: str) -> dict[str, Any]:
        state = self._load(run_id)
        role_states = {}
        for role, task_id in state.get("role_tasks", {}).items():
            if isinstance(task_id, str):
                try:
                    item = self.orchestrator.get(task_id)
                    role_states[role] = {"id": task_id, "status": item["status"], "attempts": item["attempts"]}
                except KeyError:
                    continue
        return self._public_state(state) | {"role_states": role_states, "plan": state.get("plan", ""),
            "model_profiles": state.get("model_profiles", {})}

    async def resume(self, run_id: str, *, approve_patch: bool = False) -> dict[str, Any]:
        if not self.settings.allow_write:
            raise PermissionError("Resuming requires --allow-write.")
        state = self._load(run_id)
        if state.get("test_command") and not self.settings.allow_shell:
            raise PermissionError("This run has tests configured; resume requires --allow-shell.")
        if state["phase"] != "awaiting_approval":
            raise ValueError(f"Run is not awaiting approval: {state['phase']}")
        if not approve_patch:
            raise PermissionError("Explicit --approve-patch is required.")
        state["approved"] = True
        self._save(state)
        self._open_tools(Path(state["worktree_path"]))
        patch_engine = PatchEngine(Path(state["worktree_path"]), state_dir=self.state_dir / run_id / "patches")
        tasks = {role: self.orchestrator.get(state["role_tasks"][role]) for role in ("tester", "reviewer", "debugger")}
        return await self._continue_approved(state, patch_engine, tasks["tester"], tasks["reviewer"], tasks["debugger"])

    async def _continue_approved(self, state: dict, patch_engine: PatchEngine,
                                 tester: dict, reviewer: dict, debugger: dict) -> dict[str, Any]:
        worktree = Path(state["worktree_path"])
        task = state["task"]
        iteration_started = time.monotonic()
        applied = patch_engine.apply(state["patch_id"], approved=True)
        state["evidence"].append({"iteration": state["iteration"], "patch": applied})
        checkpoint = self.worktrees.checkpoint(
            state["worktree_id"], f"CodeAgent iteration {state['iteration'] + 1}")
        state["evidence"].append({"checkpoint": checkpoint})
        self._save(state)

        sandbox_result = "TESTS_NOT_RUN: no --test-command supplied"
        exit_ok = False
        test_duration = 0.0
        if state["test_command"]:
            sandbox = DockerSandbox(worktree, SandboxLimits(
                image=self.settings.sandbox_image, memory=self.settings.sandbox_memory,
                cpus=self.settings.sandbox_cpus, timeout=self.settings.sandbox_timeout))
            test_started = time.monotonic()
            sandbox_result = sandbox.run(state["test_command"])
            test_duration = time.monotonic() - test_started
            exit_ok = sandbox_result.startswith("exit_code=0")

        developer_id = state["role_tasks"]["developer"]
        test_task = self.orchestrator.get(tester["id"])
        review_task = self.orchestrator.get(reviewer["id"])
        if test_task["status"] != "queued":
            test_task = self._role_task("tester", f"Test iteration {state['iteration'] + 1}: {task}", [developer_id])
        if review_task["status"] != "queued":
            review_task = self._role_task("reviewer", f"Review iteration {state['iteration'] + 1}: {task}", [developer_id])
        if debugger["status"] != "queued":
            debugger = self._role_task("debugger", f"Debug iteration {state['iteration'] + 1}: {task}",
                [test_task["id"], review_task["id"]])
        state["role_tasks"]["tester"] = test_task["id"]
        state["role_tasks"]["reviewer"] = review_task["id"]
        state["role_tasks"]["debugger"] = debugger["id"]
        for role_task in (test_task, review_task):
            self._transition(role_task, "running")

        test_prompt = (
            f"Task: {task}\nCommand: {state['test_command'] or 'not supplied'}"
            f"\nObserved sandbox output:\n{sandbox_result}"
            "\nAssess what passed and failed; do not infer coverage.")
        review_prompt = (
            f"Task: {task}\nPlan:\n{state.get('plan', '')}"
            f"\nPatch:\n{state.get('patch_preview', '')}"
            f"\nTest evidence:\n{sandbox_result}"
            "\nInspect changed files with read-only tools. Approve only if code quality and evidence are sufficient.")
        parallel_started = time.monotonic()
        test_text, review_text = await asyncio.gather(self._ask("tester", test_prompt), self._ask("reviewer", review_prompt))
        parallel_duration = time.monotonic() - parallel_started
        test_pass = exit_ok and test_text.startswith("TEST_VERDICT: PASS")
        review_pass = review_text.startswith("VERDICT: APPROVE")

        self._transition(test_task, "succeeded" if test_pass else "failed", {
            "sandbox_exit_zero": exit_ok, "assessment": test_text[:8000], "raw": sandbox_result[-12000:]})
        self._transition(review_task, "succeeded" if review_pass else "failed", {"assessment": review_text[:10000]})
        state["evidence"].append({"test": test_text, "review": review_text, "sandbox": sandbox_result[-12000:]})
        state["iteration"] += 1
        self.evaluation.record(task=task, agent="tester", success=test_pass,
            tests_passed=1 if exit_ok else 0, tests_failed=0 if exit_ok else 1,
            duration=test_duration + parallel_duration, regressions=None,
            metadata={"run_id": state["id"], "iteration": state["iteration"], "model": self.profiles["tester"].model})
        self.evaluation.record(task=task, agent="reviewer", success=review_pass,
            duration=parallel_duration, regressions=None,
            metadata={"run_id": state["id"], "iteration": state["iteration"], "model": self.profiles["reviewer"].model})
        state["approved"] = False
        if test_pass and review_pass:
            state["phase"] = "completed"
            state["final_status"] = "approved_and_tested"
            state["duration"] = time.monotonic() - iteration_started
            self._save(state)
            return self._public_state(state)
        if state["iteration"] >= state["max_iterations"]:
            state["phase"] = "blocked"
            state["final_status"] = "iteration_limit_reached"
            self._save(state)
            return self._public_state(state)

        self._transition(debugger, "running")
        debug_text = await self._ask("debugger",
            f"Task: {task}\nTest assessment: {test_text}\nReview assessment: {review_text}\nSandbox output: {sandbox_result}")
        self._transition(debugger, "succeeded", {"diagnosis": debug_text[:10000]})
        self.evaluation.record(task=task, agent="debugger", success=bool(debug_text),
            duration=0.0, regressions=None, metadata={"run_id": state["id"], "model": self.profiles["debugger"].model})
        dev_task = self._role_task("developer", f"Corrective patch iteration {state['iteration'] + 1}: {task}", [debugger["id"]])
        self._transition(dev_task, "running")
        diff_text = await self._ask("developer",
            f"Task: {task}\nDebugger diagnosis: {debug_text}\nPrevious patch: {state.get('patch_preview', '')}\nReturn a corrective unified diff only.")
        diff = self._diff_only(diff_text)
        self._transition(dev_task, "succeeded", {"diff_bytes": len(diff.encode())})
        state["role_tasks"]["developer"] = dev_task["id"]
        staged = patch_engine.stage(diff)
        state["patch_id"] = staged["id"]
        state["patch_preview"] = staged["preview"]
        state["phase"] = "awaiting_approval"
        state["approved"] = False
        self._save(state)
        return self._public_state(state) | {"message": "Corrective patch staged. A second explicit approval is required."}

    @staticmethod
    def _public_state(state: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in state.items() if key not in {"internal_secrets"}}
