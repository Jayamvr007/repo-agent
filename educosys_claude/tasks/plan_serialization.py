from __future__ import annotations

from educosys_claude.tasks.planner import ExecutionPlan, PlannedTask


def plan_to_dict(plan: ExecutionPlan) -> dict:
    return plan.model_dump()


def plan_from_dict(data: dict) -> ExecutionPlan:
    return ExecutionPlan.model_validate(data)


def patch_task_description(plan: ExecutionPlan, task_id: str, description: str) -> bool:
    for task in plan.tasks:
        if task.id == task_id:
            task.description = description
            return True
    return False