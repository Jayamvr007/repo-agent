from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from educosys_claude.config import config
from educosys_claude.context.indexers.factory import get_indexer
from educosys_claude.observability.logger import get_logger
from educosys_claude.tasks.orchestrator import TaskOrchestrator
from educosys_claude.tasks.planner import ExecutionPlan
from educosys_claude.tasks.recovery import RecoveryManager
from educosys_claude.tasks.task_store import SQLiteTaskStore

logger = get_logger(__name__)


@dataclass
class PlanJobState:
    running: bool = False
    project_id: str | None = None
    goal: str | None = None
    error: str | None = None
    task: asyncio.Task | None = field(default=None, repr=False)


_job = PlanJobState()


def plan_job_state() -> PlanJobState:
    return _job


async def run_project_orchestration(project_id: str) -> None:
    db_path = config.get("tasks", {}).get("db_path", ".educosys/tasks.db")
    store = SQLiteTaskStore(db_path)
    recover = RecoveryManager(store)
    recovered = recover.recover(project_id)
    if recovered:
        logger.info("Recovered %s crashed task(s) for %s", recovered, project_id)

    orchestrator = TaskOrchestrator(store, max_concurrent=1)
    await orchestrator.run(project_id)

    try:
        get_indexer()(str(Path.cwd()))
        logger.info("Re-index after plan complete")
    except Exception as e:
        logger.warning("Re-index after plan failed: %s", e)


async def start_plan_execution(goal: str, plan: ExecutionPlan) -> str:
    global _job
    if _job.running and _job.task and not _job.task.done():
        raise RuntimeError("A plan is already running")

    db_path = config.get("tasks", {}).get("db_path", ".educosys/tasks.db")
    store = SQLiteTaskStore(db_path)
    store.archive_latest_project()
    project_id = store.create_project(goal, plan)
    _job.running = True
    _job.project_id = project_id
    _job.goal = goal
    _job.error = None

    async def _run() -> None:
        try:
            await run_project_orchestration(project_id)
        except Exception as e:
            logger.exception("Plan execution failed")
            _job.error = str(e)
        finally:
            _job.running = False

    _job.task = asyncio.create_task(_run())
    return project_id


async def resume_latest_project() -> str | None:
    global _job
    if _job.running and _job.task and not _job.task.done():
        raise RuntimeError("A plan is already running")

    db_path = config.get("tasks", {}).get("db_path", ".educosys/tasks.db")
    store = SQLiteTaskStore(db_path)
    project_id = store.get_latest_approved_project()
    if not project_id:
        return None

    _job.running = True
    _job.project_id = project_id
    _job.error = None

    async def _run() -> None:
        try:
            await run_project_orchestration(project_id)
        except Exception as e:
            logger.exception("Plan resume failed")
            _job.error = str(e)
        finally:
            _job.running = False

    _job.task = asyncio.create_task(_run())
    return project_id