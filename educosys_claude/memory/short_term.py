from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langchain.agents.middleware import SummarizationMiddleware
from pathlib import Path


from educosys_claude.config import config
from educosys_claude.llm.factory import get_llm
from educosys_claude.observability.logger import get_logger
logger = get_logger(__name__)


def get_checkpointer_db_path() -> str:
    import os

    if os.environ.get("REPO_AGENT_UI", "").lower() in ("1", "true", "yes"):
        from educosys_claude.workspace.manager import app_state_dir

        db_path = app_state_dir() / "checkpointer.db"
    else:
        db_path = Path(config["memory"]["db_path"])
    db_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info(f"Using SQLite checkpointer at {db_path}")
    return str(db_path)


def get_checkpointer() -> AsyncSqliteSaver:
 db_path = get_checkpointer_db_path()
 return AsyncSqliteSaver.from_conn_string(db_path)


def get_summarization_middleware() -> SummarizationMiddleware:
 return SummarizationMiddleware(
     model=get_llm(),
     trigger=("tokens", config["memory"]["summarize_at_tokens"]),
     keep=("messages", config["memory"]["keep_last_messages"]),
 )
