import pytest
from codeagent.planning import PlanStep, TaskPlan

def test_plan_rejects_cycle() -> None:
    plan = TaskPlan(goal="x", steps=[
        PlanStep(id="a", title="A", objective="A", depends_on=["b"]),
        PlanStep(id="b", title="B", objective="B", depends_on=["a"]),
    ])
    with pytest.raises(ValueError):
        plan.validate_dependencies()

def test_plan_ready_steps_respect_dependencies() -> None:
    plan = TaskPlan(goal="x", steps=[
        PlanStep(id="a", title="A", objective="A"),
        PlanStep(id="b", title="B", objective="B", depends_on=["a"]),
    ])
    plan.validate_dependencies()
    assert [step.id for step in plan.ready_steps()] == ["a"]
