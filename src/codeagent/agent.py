"""Multi-stage planning, execution, validation, and review loop."""
import json
from pathlib import Path
from typing import Any
from .config import Settings
from .index import CodeIndex
from .llm import ChatClient
from .memory import ProjectMemory
from .planning import TaskPlan, PlanStep
from .tools import build_registry

SYSTEM_PROMPT = """You are CodeAgent, an autonomous senior software engineering team.
Work in phases: understand repository, plan, implement, validate, review, report.
Inspect before changing. Prefer minimal changes and preserve project conventions.
Use indexed code search and symbols for large repositories.
For changes, run relevant tests/builds in Docker, inspect failures, fix them, and rerun.
Never claim validation passed unless a command returned exit_code=0. Preserve failed evidence.
Do not run destructive commands, access secrets, or weaken sandbox controls.
If blocked, state the exact blocker."""

class Agent:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.workspace: Path = settings.resolved_workspace()
        self.tools = build_registry(self.workspace, allow_write=settings.allow_write, allow_shell=settings.allow_shell,
            max_file_bytes=settings.max_file_bytes, sandbox_image=settings.sandbox_image,
            sandbox_memory=settings.sandbox_memory, sandbox_cpus=settings.sandbox_cpus, sandbox_timeout=settings.sandbox_timeout)
        self.client = ChatClient(settings.base_url, settings.api_key, settings.model, settings.request_timeout)
        self.index = CodeIndex(self.workspace)
        self.memory = ProjectMemory(self.workspace)

    async def _plan(self, task: str) -> TaskPlan:
        prompt = ("Return ONLY JSON: {goal:string, assumptions:string[], steps:[{id:string,title:string,"
                  "objective:string,acceptance_criteria:string[],depends_on:string[]}]}. Create 2-8 verifiable steps. Task: " + task)
        try:
            response = await self.client.complete([
                {"role": "system", "content": "You are a precise engineering planner. Output valid JSON only."},
                {"role": "user", "content": prompt}], [])
            raw = response.get("content", "")
            plan = TaskPlan.model_validate_json(raw[raw.find("{"):raw.rfind("}") + 1])
            plan.validate_dependencies()
            return plan
        except Exception:
            return TaskPlan(goal=task, assumptions=["Planner fallback used."],
                steps=[PlanStep(id="step-1", title="Complete task", objective=task)])

    async def run(self, task: str) -> str:
        index_stats = self.index.index()
        plan = await self._plan(task)
        recent = self.memory.recent(12)
        self.memory.add("task_started", {"task": task, "plan": plan.model_dump(mode="json"), "index": index_stats})
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT + f"\nWorkspace: {self.workspace}\nPlan: {json.dumps(plan.model_dump(mode='json'), ensure_ascii=False)}\nMemory: {json.dumps(recent, ensure_ascii=False)}"},
            {"role": "user", "content": f"Complete end-to-end: {task}\nInspect relevant code, follow the plan, use tools, and validate changes. Writes and Docker execution are permitted only if operator enabled them. Iterate on failures within the step budget. Report evidence."}
        ]
        for _ in range(self.settings.max_steps):
            response = await self.client.complete(messages, self.tools.specs())
            calls = response.get("tool_calls") or []
            if not calls:
                draft = response.get("content") or "Model returned an empty response."
                review = await self.client.complete([
                    {"role": "system", "content": "You are an independent code reviewer. Output VERDICT: APPROVE or VERDICT: REVISE on the first line, then concise evidence. Be skeptical and distinguish observed facts from assumptions."},
                    {"role": "user", "content": f"Review the implementation and transcript. Check correctness, missing tests, regressions, and security. Use VERDICT: REVISE only if actionable changes are needed; otherwise VERDICT: APPROVE. Do not claim tests ran unless transcript proves it.\nTask: {task}\nPlan: {json.dumps(plan.model_dump(mode='json'), ensure_ascii=False)}\nTranscript: {json.dumps(messages[-30:], ensure_ascii=False)}\nAgent report: {draft}"}
                ], [])
                review_text = review.get("content") or "VERDICT: REVIEW_UNAVAILABLE"
                if review_text.strip().upper().startswith("VERDICT: REVISE"):
                    messages.append({"role": "assistant", "content": "Independent reviewer findings:\n" + review_text + "\nAddress actionable issues and rerun affected tests. Do not loop indefinitely."})
                    for _ in range(min(4, self.settings.max_steps)):
                        follow = await self.client.complete(messages, self.tools.specs())
                        follow_calls = follow.get("tool_calls") or []
                        if not follow_calls:
                            draft = follow.get("content") or draft
                            break
                        messages.append(follow)
                        for call in follow_calls:
                            fn = call.get("function", {})
                            try:
                                output = self.tools.execute(fn.get("name", ""), fn.get("arguments", "{}"))
                            except Exception as exc:
                                output = f"TOOL_ERROR: {type(exc).__name__}: {exc}"
                            messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "name": fn.get("name", ""), "content": output[:20000]})
                final = draft + "\n\nIndependent review:\n" + review_text
                self.memory.add("task_completed", {"task": task, "report": final[:8000]})
                return final
            messages.append(response)
            for call in calls:
                fn = call.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments", "{}")
                try:
                    output = self.tools.execute(name, args)
                except Exception as exc:
                    output = f"TOOL_ERROR: {type(exc).__name__}: {exc}"
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "name": name, "content": output[:20000]})
        return "Stopped at max_steps. Review tool evidence and continue with a narrower task."

    async def close(self) -> None:
        self.tools.close()
        self.index.close()
        self.memory.close()
        await self.client.close()
