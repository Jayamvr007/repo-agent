from __future__ import annotations

from pydantic import BaseModel
from langchain.agents import create_agent
from langchain.chat_models import init_chat_model

from educosys_claude.config import config
from educosys_claude.tasks.task_store import TaskType
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)


class PlannedTask(BaseModel):
    id: str                          # stable snake_case e.g. task_001
    title: str
    description: str
    task_type: TaskType
    depends_on: list[str]            # list of task IDs that must complete first
    estimated_minutes: int
    output_files: list[str]          # files this task will create/modify
    acceptance_criteria: list[str]   # what "done" looks like for the judge


class ExecutionPlan(BaseModel):
    project_name: str
    goal_summary: str
    tech_stack: list[str]
    total_estimated_hours: float
    tasks: list[PlannedTask]
    risks: list[str]
    assumptions: list[str]


_SYSTEM_PROMPT = """\
You are a senior software architect. Given a software goal, produce a detailed
ExecutionPlan broken into concrete tasks for an AI agent to implement.

Rules:
- 5 to 20 tasks
- Task IDs must be stable snake_case: task_001, task_002, ...
- depends_on must reference valid task IDs in the same plan
- Ordering must form a valid DAG (no cycles): architecture → schema → config → core → tests → integration
- output_files must list every file the task will write to disk
- acceptance_criteria must be concrete and verifiable (3-5 items per task)
- task_type must be one of: design, implement, test, review, integrate, configure
- integrate tasks: commit/merge locally only until human reviews diff and approves git push in the UI (HITL)
- If README.md may be absent, first review task should allow "file missing" as an outcome; implement task creates README.md
- For documentation-only goals (README, comments): test tasks MUST verify files with read_file/list_directory/file_exists. Do not require opening Xcode, running the app, xcodebuild, or network. Acceptance criteria must be file-checkable (section exists; named paths/commands match the repo).
- README goals: review task must inspect the real repo (structure, stack, entrypoints). implement task writes README.md only after that — content must be repo-specific, not a generic OSS template.
- README implement acceptance_criteria must include: no placeholder text (Feature 1, Step 1, link_to_); at least one real path or command from the repo (e.g. .xcodeproj, poetry run, package name).
- Prefer fewer, grounded sections over boilerplate Contributing/License/Code of Conduct unless those files exist in the repo.
"""


def create_plan(goal: str, extra_context: str = "") -> ExecutionPlan:
    """Call the LLM planner and return a structured ExecutionPlan."""
    provider = config["llm"]["provider"]
    model    = config["llm"]["model"]

    llm = init_chat_model(f"{provider}:{model}", temperature=0)

    planner_agent = create_agent(
        llm,
        tools=[],
        system_prompt=_SYSTEM_PROMPT,
        response_format=ExecutionPlan,
    )

    user_message = f"Goal: {goal}"
    if extra_context:
        user_message += f"\n\nAdditional context / change requests:\n{extra_context}"

    result = planner_agent.invoke({"messages": [{"role": "user", "content": user_message}]})
    plan: ExecutionPlan = result["structured_response"]
    logger.info(f"Plan created: {plan.project_name} with {len(plan.tasks)} tasks")
    return plan