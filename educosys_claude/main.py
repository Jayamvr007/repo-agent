import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv
from rich.console import Console
from rich.prompt import Prompt

from educosys_claude.config import config
from educosys_claude.context.indexers.factory import get_indexer, get_index_inspector
from educosys_claude.llm.factory import get_llm, get_embedder
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from educosys_claude.agent.factory import build_agent
from educosys_claude.memory.short_term import get_checkpointer_db_path
from educosys_claude.agent.orchestrator import handle_query
from educosys_claude.memory.session import get_current_session, new_session, switch_session
from educosys_claude.cache.semantic_cache import build_semantic_cache, get_repo_domain
from educosys_claude.observability.logger import get_logger

from educosys_claude.tasks.orchestrator import handle_plan_command
from educosys_claude.tasks.status import show_task_status
from educosys_claude.context.indexers.watcher import start_watcher, stop_watcher
from educosys_claude.guardrails.policy import init_workspace_root, approve_tools_enabled
from educosys_claude.tasks.task_store import SQLiteTaskStore
from educosys_claude.runtime.env_check import require_openai_api_key

load_dotenv(Path(__file__).parent.parent / ".env")

console = Console()
logger = get_logger(__name__)


def setup_workspace() -> Path:
    """Optional EDUCOSYS_WORKDIR env, then initialize guardrails workspace root."""
    wd = os.environ.get("EDUCOSYS_WORKDIR", "").strip()
    if wd:
        path = Path(wd).expanduser()
        if not path.is_dir():
            logger.warning(
                "EDUCOSYS_WORKDIR=%r is not a directory — using %s",
                wd,
                Path.cwd().resolve(),
            )
        else:
            os.chdir(path.resolve())
    return init_workspace_root()


def get_or_create_index():
    repo_path = str(Path.cwd())
    logger.info(f"Checking index for: {repo_path}")
    console.print(f"[dim]Checking index for {repo_path}...[/dim]")
    return get_indexer()(repo_path)


async def initialize(checkpointer):
    """Bootstrap LLM, embedder, index, watcher, MCP tools, cache, and session before the REPL starts."""
    llm      = get_llm()
    embedder = get_embedder()
    console.print(f"[dim]LLM: {config['llm']['provider']} / {config['llm']['model']}[/dim]")
    console.print(f"[dim]Embedder: {config['embeddings']['provider']} / {config['embeddings']['model']}[/dim]")

    repo_path = str(Path.cwd())
    index = get_or_create_index()

    semantic_cache, cache_disable_reason = await build_semantic_cache()
    cache_domain = get_repo_domain(repo_path) if semantic_cache else None
    if semantic_cache is not None:
        console.print(f"[dim]Semantic cache: enabled (threshold={semantic_cache.threshold})[/dim]")
    elif cache_disable_reason:
        console.print(f"[yellow]Semantic cache: disabled[/yellow] — {cache_disable_reason}")
    else:
        console.print("[dim]Semantic cache: disabled[/dim]")

    loop = asyncio.get_running_loop()

    def _invalidate_cache_on_change() -> None:
        if semantic_cache is not None:
            asyncio.run_coroutine_threadsafe(
                semantic_cache.invalidate_domain(cache_domain), loop
            )

    observer   = start_watcher(repo_path, on_change=_invalidate_cache_on_change)
    agent      = await build_agent(checkpointer)
    session_id = get_current_session()
    console.print(f"[dim]Session: {session_id}[/dim]")
    console.print(f"[green]✓ Ready[/green]\n")
    return llm, embedder, index, agent, session_id, observer, semantic_cache, cache_domain


async def _run_async():
    logger.info("Starting RepoAgent")
    require_openai_api_key()
    workspace = setup_workspace()
    console.print("\n[bold blue]RepoAgent[/bold blue] — RAG-powered code assistant")
    console.print(f"[dim]Workspace: {workspace}[/dim]")
    console.print(
        f"[dim]Tool approval (HITL): {'on' if approve_tools_enabled() else 'off'}[/dim]"
    )

    async with AsyncSqliteSaver.from_conn_string(get_checkpointer_db_path()) as checkpointer:
        llm, embedder, index, agent, session_id, observer, semantic_cache, cache_domain = await initialize(checkpointer)
        console.print("Type [bold]'/exit'[/bold] to quit\n")

        try:
            while True:
                user_input = Prompt.ask("[bold green]>[/bold green]")

                if not user_input.strip():
                    continue
                if user_input.lower() in ("/exit", "/quit"):
                    logger.info("Shutting down")
                    console.print("[dim]Goodbye![/dim]")
                    break
                elif user_input.startswith("/ask "):
                    question = user_input.removeprefix("/ask ").strip()
                    logger.info(f"Ask command received: {question}")
                    console.print(f"[dim]Searching for: {question}...[/dim]")
                    response, from_cache = await handle_query(
                        agent, question, session_id,
                        semantic_cache=semantic_cache, cache_domain=cache_domain,
                    )
                    if from_cache:
                        console.print("[dim green]⚡ Semantic cache hit (agent skipped)[/dim green]")
                    console.print(response)
                elif user_input == "/reindex":
                    console.print("[dim]Re-indexing current directory...[/dim]")
                    get_or_create_index()
                    if semantic_cache is not None:
                        await semantic_cache.invalidate_domain(cache_domain)
                        console.print("[dim]Semantic cache invalidated for this repo.[/dim]")
                    console.print("[green]✓ Re-index complete.[/green]")
                elif user_input == "/new_session":
                    session_id = new_session()
                    console.print(f"[green]New session started: {session_id}[/green]")
                elif user_input.startswith("/switch "):
                    target = user_input.removeprefix("/switch ").strip()
                    session_id = switch_session(target)
                    console.print(f"[green]Switched to session: {session_id}[/green]")
                elif user_input == "/session":
                    console.print(f"[dim]Current session: {session_id}[/dim]")
                elif user_input == "/show_index":
                    logger.info("Showing index")
                    get_index_inspector()(index)
                elif user_input.startswith("/plan "):
                    goal = user_input.removeprefix("/plan ").strip()
                    logger.info(f"Plan command received: {goal}")
                    await handle_plan_command(goal)
                elif user_input == "/task_status":
                    show_task_status()
                elif user_input.startswith("/skip_task "):
                    task_id = user_input.removeprefix("/skip_task ").strip()
                    db_path = config.get("tasks", {}).get("db_path", ".educosys/tasks.db")
                    store = SQLiteTaskStore(db_path)
                    if store.skip_task(task_id):
                        console.print(f"[green]Task {task_id} marked skipped.[/green]")
                    else:
                        console.print(
                            f"[red]Could not skip {task_id}[/red] "
                            "(not found or not pending/blocked)"
                        )
                else:
                    logger.warning(f"Unknown command received: {user_input}")
                    console.print("[yellow]Unknown command. Try:[/yellow]")
                    console.print("  [bold]/ask <question>[/bold]          — ask a question about the codebase")
                    console.print("  [bold]/show_index[/bold]              — show all chunks in the index")
                    console.print("  [bold]/reindex[/bold]                 — manually re-index current directory")
                    console.print("  [bold]/new_session[/bold]             — start a fresh conversation")
                    console.print("  [bold]/switch <session_id>[/bold]     — resume a past session")
                    console.print("  [bold]/session[/bold]                 — show current session id")
                    console.print("  [bold]/plan <goal>[/bold]             — generate and execute a plan")
                    console.print("  [bold]/task_status[/bold]             — show task progress for active project")
                    console.print("  [bold]/skip_task <task_id>[/bold]     — skip a pending plan task")
        finally:
            stop_watcher(observer)

def run():
    asyncio.run(_run_async())

if __name__ == "__main__":
    run()