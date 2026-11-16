from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from educosys_claude.agent.factory import build_agent
from educosys_claude.cache.semantic_cache import build_semantic_cache, get_repo_domain
from educosys_claude.config import config
from educosys_claude.context.indexers.factory import get_indexer
from educosys_claude.context.indexers.watcher import start_watcher, stop_watcher
from educosys_claude.guardrails.policy import init_workspace_root
from educosys_claude.llm.factory import get_embedder, get_llm
from educosys_claude.memory.session import get_current_session
from educosys_claude.memory.short_term import get_checkpointer_db_path
from educosys_claude.observability.logger import get_logger
from educosys_claude.runtime.env_check import require_openai_api_key
from educosys_claude.workspace.manager import activate_workspace, resolve_workspace_path

logger = get_logger(__name__)


class NoWorkspaceConnected(RuntimeError):
    pass


def setup_workspace() -> Path:
    path = resolve_workspace_path()
    if path is None:
        raise NoWorkspaceConnected("Open a project before using RepoAgent.")
    return activate_workspace(path)


def get_or_create_index():
    repo_path = str(Path.cwd())
    logger.info(f"Indexing workspace: {repo_path}")
    return get_indexer()(repo_path)


@dataclass
class AppRuntime:
    workspace: Path
    llm: object
    embedder: object
    index: object
    agent: object
    session_id: str
    semantic_cache: object | None
    cache_domain: str | None
    cache_disable_reason: str | None
    observer: object | None
    checkpointer: AsyncSqliteSaver
    _loop: asyncio.AbstractEventLoop | None = None

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def on_files_changed(self) -> None:
        if self.semantic_cache is None or self.cache_domain is None or self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(
            self.semantic_cache.invalidate_domain(self.cache_domain),
            self._loop,
        )


async def build_runtime(checkpointer: AsyncSqliteSaver) -> AppRuntime:
    require_openai_api_key()
    workspace = setup_workspace()
    get_llm()
    get_embedder()
    repo_path = str(Path.cwd())
    index = await asyncio.to_thread(get_or_create_index)
    semantic_cache, cache_disable_reason = await build_semantic_cache()
    cache_domain = get_repo_domain(repo_path) if semantic_cache else None

    loop = asyncio.get_running_loop()

    def _invalidate() -> None:
        if semantic_cache is not None and cache_domain is not None:
            asyncio.run_coroutine_threadsafe(
                semantic_cache.invalidate_domain(cache_domain), loop
            )

    observer = start_watcher(repo_path, on_change=_invalidate)
    try:
        agent = await asyncio.wait_for(build_agent(checkpointer), timeout=120.0)
    except asyncio.TimeoutError as e:
        stop_watcher(observer)
        raise RuntimeError(
            "Agent startup timed out (often MCP). Retry or disable MCP in config."
        ) from e
    session_id = get_current_session()

    runtime = AppRuntime(
        workspace=workspace,
        llm=get_llm(),
        embedder=get_embedder(),
        index=index,
        agent=agent,
        session_id=session_id,
        semantic_cache=semantic_cache,
        cache_domain=cache_domain,
        cache_disable_reason=cache_disable_reason,
        observer=observer,
        checkpointer=checkpointer,
    )
    runtime.attach_loop(loop)
    logger.info("Runtime ready — workspace=%s session=%s", workspace, session_id)
    return runtime


def shutdown_runtime(runtime: AppRuntime | None) -> None:
    if runtime and runtime.observer is not None:
        stop_watcher(runtime.observer)