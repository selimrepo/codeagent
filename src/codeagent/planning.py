"""Structured task planning and bounded execution state."""
from enum import StrEnum
from pydantic import BaseModel, Field


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"


class PlanStep(BaseModel):
    id: str
    title: str
    objective: str
    acceptance_criteria: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    status: StepStatus = StepStatus.PENDING
    evidence: list[str] = Field(default_factory=list)


class TaskPlan(BaseModel):
    goal: str
    assumptions: list[str] = Field(default_factory=list)
    steps: list[PlanStep] = Field(min_length=1, max_length=20)

    def validate_dependencies(self) -> None:
        ids = {step.id for step in self.steps}
        if len(ids) != len(self.steps):
            raise ValueError("Plan step IDs must be unique")
        for step in self.steps:
            unknown = set(step.depends_on) - ids
            if unknown:
                raise ValueError(f"Unknown dependencies for {step.id}: {sorted(unknown)}")
            if step.id in step.depends_on:
                raise ValueError(f"Step {step.id} cannot depend on itself")
        self._assert_acyclic()

    def _assert_acyclic(self) -> None:
        graph = {step.id: step.depends_on for step in self.steps}
        visiting: set[str] = set()
        visited: set[str] = set()
        def visit(node: str) -> None:
            if node in visiting:
                raise ValueError("Plan contains a dependency cycle")
            if node in visited:
                return
            visiting.add(node)
            for dependency in graph[node]:
                visit(dependency)
            visiting.remove(node)
            visited.add(node)
        for node in graph:
            visit(node)

    def ready_steps(self) -> list[PlanStep]:
        completed = {step.id for step in self.steps if step.status == StepStatus.DONE}
        return [
            step for step in self.steps
            if step.status == StepStatus.PENDING and set(step.depends_on) <= completed
        ]
