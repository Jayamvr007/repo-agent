from pathlib import Path

from langchain.tools import tool

from educosys_claude.config import config
from educosys_claude.context.retrievers.factory import get_retriever
from educosys_claude.guardrails.policy import get_workspace_root
from educosys_claude.observability.logger import get_logger
from educosys_claude.tools.grep_tools import grep_codebase  # noqa: F401  re-exported

logger = get_logger(__name__)


def _default_top_k() -> int:
    return int((config.get("rag") or {}).get("top_k", 12))


def _rel_source(path: str) -> str:
    try:
        return str(Path(path).resolve().relative_to(get_workspace_root()))
    except Exception:
        return path


@tool
def search_codebase(query: str, k: int = 0) -> str:
    """Semantic search for relevant classes, functions, or logic.

    Best for 'how does X work?' and 'where is Y implemented?'.
    Incomplete for inventories — use grep_codebase when the user wants
    every / all matching files or symbols.
    """
    top_k = k if k and k > 0 else _default_top_k()
    top_k = min(max(int(top_k), 1), 40)
    logger.info("Tool called: search_codebase query=%r k=%s", query, top_k)
    retrieve = get_retriever()
    chunks = retrieve(query, k=top_k)
    if not chunks:
        return "No relevant code found."

    results = []
    for chunk in chunks:
        results.append(
            f"File: {_rel_source(chunk['source'])} (lines {chunk['start_line']}-{chunk['end_line']})\n"
            f"Type: {chunk['type']} — {chunk['name']}\n"
            f"Code:\n{chunk['content']}\n"
        )
    return "\n---\n".join(results)
