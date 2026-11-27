from __future__ import annotations

import asyncio
import json
import os
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel, Field

from educosys_claude.agent.orchestrator import handle_query, stream_query
from educosys_claude.config import config
from educosys_claude.guardrails.policy import approve_tools_enabled
from educosys_claude.interaction.approval_queue import list_pending_approvals, respond_tool_approval
from educosys_claude.interaction.ui_mode import set_ui_mode
from educosys_claude.memory.session import new_session, switch_session
from educosys_claude.memory.short_term import get_checkpointer_db_path
from educosys_claude.observability.logger import get_logger
from educosys_claude.runtime.bootstrap import NoWorkspaceConnected, build_runtime, get_or_create_index, shutdown_runtime
from educosys_claude.workspace.manager import (
    clone_git_repository,
    list_local_repositories,
    local_pick_enabled,
    open_local_repository,
    open_server_default,
    resolve_workspace_path,
    workspace_public_info,
)
from educosys_claude.tasks.plan_runner import plan_job_state, resume_latest_project, start_plan_execution
from educosys_claude.tasks.plan_serialization import patch_task_description, plan_from_dict, plan_to_dict
from educosys_claude.tasks.planner import create_plan
from educosys_claude.tasks.status import get_task_status_payload
from educosys_claude.tasks.task_store import SQLiteTaskStore
from educosys_claude.web.chat_history import load_thread_history

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

logger = get_logger(__name__)
STATIC_DIR = Path(__file__).parent / "static"

_checkpointer_conn: AsyncSqliteSaver | None = None
_runtime = None


async def _rebuild_runtime(app: FastAPI) -> None:
    shutdown_runtime(app.state.runtime)
    checkpointer = app.state.checkpointer
    try:
        app.state.runtime = await build_runtime(checkpointer)
    except NoWorkspaceConnected:
        app.state.runtime = None
        raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _checkpointer_conn, _runtime
    set_ui_mode(True)
    os.environ.setdefault("REPO_AGENT_UI", "true")

    async with AsyncSqliteSaver.from_conn_string(get_checkpointer_db_path()) as checkpointer:
        _checkpointer_conn = checkpointer
        app.state.checkpointer = checkpointer
        app.state.runtime = None
        app.state.workspace_open = {
            "running": False,
            "phase": "",
            "error": None,
            "session_id": None,
        }
        app.state.workspace_open_lock = asyncio.Lock()
        if resolve_workspace_path() is not None:
            try:
                _runtime = await build_runtime(checkpointer)
                app.state.runtime = _runtime
            except Exception as exc:
                logger.warning("Could not start runtime at boot: %s", exc)
        logger.info(
            "RepoAgent web UI started (workspace=%s)",
            workspace_public_info().get("connected", False),
        )
        yield
        shutdown_runtime(app.state.runtime)
        _runtime = None
        _checkpointer_conn = None


app = FastAPI(title="RepoAgent", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def optional_api_key(request: Request, call_next):
    secret = os.environ.get("REPO_AGENT_API_KEY", "").strip()
    path = request.url.path
    if secret and path.startswith("/api") and path != "/api/health":
        header = request.headers.get("X-API-Key", "")
        if header != secret:
            return JSONResponse(status_code=403, content={"detail": "Invalid API key"})
    return await call_next(request)


def _rt(request: Request):
    rt = request.app.state.runtime
    if rt is None:
        raise HTTPException(
            409,
            "Open a project first (connect a repository or use the server workspace).",
        )
    return rt


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: str | None = None


class PlanDraftRequest(BaseModel):
    goal: str = Field(..., min_length=3)
    extra_context: str = ""


class PlanExecuteRequest(BaseModel):
    goal: str = Field(..., min_length=3)
    plan: dict


class PlanPatchRequest(BaseModel):
    plan: dict
    task_id: str
    description: str


class ApprovalResponse(BaseModel):
    approved: bool


class SkipTaskRequest(BaseModel):
    task_id: str


class WorkspaceOpenRequest(BaseModel):
    source: str = Field(..., pattern="^(git|server|local)$")
    repo_url: str = ""
    branch: str = "main"
    local_path: str = ""


@app.get("/api/workspace")
async def workspace_status(request: Request):
    info = workspace_public_info()
    rt = request.app.state.runtime
    if rt is not None:
        info["connected"] = True
        info["session_id"] = rt.session_id
    elif info.get("connected"):
        info["session_id"] = None
    info["server_workspace_available"] = bool(os.environ.get("EDUCOSYS_WORKDIR", "").strip())
    info["local_pick_enabled"] = local_pick_enabled()
    info["github_token_configured"] = bool(os.environ.get("GITHUB_TOKEN", "").strip())
    return info


@app.get("/api/workspace/local/repos")
async def workspace_local_repos():
    if not local_pick_enabled():
        return {"enabled": False, "repos": []}
    return {"enabled": True, "repos": list_local_repositories()}


async def _run_workspace_open_job(app: FastAPI) -> None:
    state = app.state.workspace_open
    try:
        state["phase"] = "indexing"
        await _rebuild_runtime(app)
        rt = app.state.runtime
        if rt is None:
            raise RuntimeError("Runtime failed to start")
        rt.session_id = new_session()
        state["session_id"] = rt.session_id
        state["error"] = None
        logger.info("Workspace opened: %s", workspace_public_info().get("name"))
    except Exception as exc:
        logger.exception("Workspace open failed")
        state["error"] = str(exc)
        state["session_id"] = None
    finally:
        state["running"] = False
        state["phase"] = ""


@app.get("/api/workspace/open/status")
async def workspace_open_status(request: Request):
    state = request.app.state.workspace_open
    if state.get("error"):
        return {"status": "error", "error": state["error"]}
    if state.get("running"):
        return {"status": "opening", "phase": state.get("phase") or "starting"}
    rt = request.app.state.runtime
    if rt is not None:
        return {
            "status": "ready",
            "workspace": workspace_public_info(),
            "session_id": rt.session_id,
        }
    return {"status": "idle", "ready": False}


@app.post("/api/workspace/open")
async def workspace_open(body: WorkspaceOpenRequest, request: Request):
    state = request.app.state.workspace_open
    if state.get("running"):
        return {
            "status": "opening",
            "phase": state.get("phase") or "starting",
            "workspace": workspace_public_info(),
        }

    try:
        if body.source == "git":
            if not body.repo_url.strip():
                raise HTTPException(400, "repo_url is required for git")
            path = clone_git_repository(body.repo_url.strip(), body.branch.strip() or "main")
        elif body.source == "local":
            path = open_local_repository(body.local_path.strip())
        else:
            path = open_server_default()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except subprocess.CalledProcessError as e:
        detail = e.stderr or e.stdout or str(e)
        raise HTTPException(502, f"Git failed: {detail}") from e

    from educosys_claude.workspace.manager import activate_workspace

    resolved = path.resolve()
    rt = request.app.state.runtime
    if rt is not None and rt.workspace.resolve() == resolved:
        rt.session_id = new_session()
        pub = workspace_public_info()
        return {"status": "ok", "workspace": pub, "session_id": rt.session_id}

    activate_workspace(path)
    async with request.app.state.workspace_open_lock:
        if state.get("running"):
            return {
                "status": "opening",
                "phase": state.get("phase") or "starting",
                "workspace": workspace_public_info(),
            }
        state["running"] = True
        state["error"] = None
        state["session_id"] = None
        state["phase"] = "queued"
        asyncio.create_task(_run_workspace_open_job(request.app))

    return {
        "status": "opening",
        "phase": "indexing",
        "workspace": workspace_public_info(),
    }


@app.get("/api/health")
async def health(request: Request):
    ws = workspace_public_info()
    rt = request.app.state.runtime
    base = {
        "workspace_connected": ws.get("connected", False) and rt is not None,
        "workspace_name": ws.get("name"),
        "llm_model": config["llm"]["model"],
        "llm_provider": config["llm"]["provider"],
        "hitl": approve_tools_enabled(),
        "api_key_required": bool(os.environ.get("REPO_AGENT_API_KEY")),
        "server_workspace_available": bool(os.environ.get("EDUCOSYS_WORKDIR", "").strip()),
        "local_pick_enabled": local_pick_enabled(),
        "github_token_configured": bool(os.environ.get("GITHUB_TOKEN", "").strip()),
    }
    if rt is None:
        return {
            **base,
            "session_id": None,
            "semantic_cache": False,
            "plan_running": False,
        }
    return {
        **base,
        "session_id": rt.session_id,
        "semantic_cache": rt.semantic_cache is not None,
        "plan_running": plan_job_state().running,
    }


@app.get("/api/chat/history")
async def chat_history(request: Request):
    rt = request.app.state.runtime
    if rt is None:
        return {"session_id": None, "messages": []}
    messages = await load_thread_history(rt.agent, rt.session_id)
    return {"session_id": rt.session_id, "messages": messages}


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request):
    rt = _rt(request)
    if body.session_id and body.session_id != rt.session_id:
        rt.session_id = switch_session(body.session_id)
    session_id = rt.session_id

    def rotate_thread() -> str:
        rt.session_id = new_session()
        return rt.session_id

    answer, from_cache = await handle_query(
        rt.agent,
        body.message.strip(),
        session_id,
        semantic_cache=rt.semantic_cache,
        cache_domain=rt.cache_domain,
        rotate_thread=rotate_thread,
    )
    return {"answer": answer, "from_cache": from_cache, "session_id": rt.session_id}


@app.post("/api/chat/stream")
async def chat_stream(body: ChatRequest, request: Request):
    rt = _rt(request)
    if body.session_id and body.session_id != rt.session_id:
        rt.session_id = switch_session(body.session_id)
    session_id = rt.session_id

    def rotate_thread() -> str:
        rt.session_id = new_session()
        return rt.session_id

    async def event_generator():
        async for event in stream_query(
            rt.agent,
            body.message.strip(),
            session_id,
            semantic_cache=rt.semantic_cache,
            cache_domain=rt.cache_domain,
            rotate_thread=rotate_thread,
        ):
            if event.get("type") == "session" and event.get("session_id"):
                rt.session_id = event["session_id"]
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class SessionNewRequest(BaseModel):
    clear_plan_history: bool = False


@app.post("/api/session/new")
async def session_new(request: Request, body: SessionNewRequest | None = None):
    body = body or SessionNewRequest()
    rt = _rt(request)
    rt.session_id = new_session()
    if body.clear_plan_history:
        store = SQLiteTaskStore(config.get("tasks", {}).get("db_path", ".educosys/tasks.db"))
        store.archive_latest_project()
    return {"session_id": rt.session_id, "cleared_plan": body.clear_plan_history}


@app.post("/api/projects/archive-latest")
async def archive_latest_project():
    store = SQLiteTaskStore(config.get("tasks", {}).get("db_path", ".educosys/tasks.db"))
    if not store.archive_latest_project():
        raise HTTPException(404, "No active project to archive")
    return {"status": "ok"}


@app.post("/api/reindex")
async def reindex(request: Request):
    rt = _rt(request)
    rt.index = get_or_create_index()
    if rt.semantic_cache and rt.cache_domain:
        await rt.semantic_cache.invalidate_domain(rt.cache_domain)
    return {"status": "ok"}


@app.get("/api/approvals/pending")
async def approvals_pending():
    return {"pending": await list_pending_approvals()}


@app.post("/api/approvals/{approval_id}")
async def approvals_respond(approval_id: str, body: ApprovalResponse):
    ok = await respond_tool_approval(approval_id, body.approved)
    if not ok:
        raise HTTPException(404, "Approval not found or already resolved")
    return {"status": "ok"}


@app.post("/api/plan/draft")
async def plan_draft(body: PlanDraftRequest):
    plan = create_plan(body.goal.strip(), body.extra_context.strip())
    return {"plan": plan_to_dict(plan)}


@app.post("/api/plan/patch-task")
async def plan_patch(body: PlanPatchRequest):
    plan = plan_from_dict(body.plan)
    if not patch_task_description(plan, body.task_id, body.description):
        raise HTTPException(404, f"Task {body.task_id} not found")
    return {"plan": plan_to_dict(plan)}


@app.post("/api/plan/execute")
async def plan_execute(body: PlanExecuteRequest, request: Request):
    plan = plan_from_dict(body.plan)
    try:
        project_id = await start_plan_execution(body.goal.strip(), plan)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:
        logger.exception("plan/execute failed")
        raise HTTPException(500, f"Could not start plan: {e}") from e
    return {"project_id": project_id, "status": "started"}


@app.post("/api/plan/resume")
async def plan_resume():
    try:
        project_id = await resume_latest_project()
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    if not project_id:
        raise HTTPException(404, "No approved project to resume")
    return {"project_id": project_id, "status": "resumed"}


@app.get("/api/plan/job")
async def plan_job():
    job = plan_job_state()
    return {
        "running": job.running,
        "project_id": job.project_id,
        "goal": job.goal,
        "error": job.error,
    }


@app.get("/api/tasks/status")
async def tasks_status():
    return get_task_status_payload()


@app.post("/api/tasks/skip")
async def tasks_skip(body: SkipTaskRequest):
    db_path = config.get("tasks", {}).get("db_path", ".educosys/tasks.db")
    store = SQLiteTaskStore(db_path)
    if not store.skip_task(body.task_id):
        raise HTTPException(400, "Could not skip task")
    return {"status": "ok"}


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def run_web():
    import uvicorn

    uvicorn.run(
        "educosys_claude.web.server:app",
        host=os.environ.get("REPO_AGENT_HOST", "0.0.0.0"),
        port=int(os.environ.get("REPO_AGENT_PORT", "8000")),
        reload=False,
    )