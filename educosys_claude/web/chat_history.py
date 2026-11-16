from __future__ import annotations

from educosys_claude.agent.orchestrator import _message_content
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)


def messages_for_api(state_messages: list) -> list[dict[str, str]]:
    """User/assistant turns only — skip tools and empty model messages."""
    rows: list[dict[str, str]] = []
    for msg in state_messages or []:
        kind = type(msg).__name__
        if kind == "HumanMessage":
            text = _message_content(msg).strip()
            if text:
                rows.append({"role": "user", "content": text})
        elif kind == "AIMessage":
            text = _message_content(msg).strip()
            if text:
                rows.append({"role": "assistant", "content": text})
    return rows


async def load_thread_history(agent, session_id: str) -> list[dict[str, str]]:
    config = {"configurable": {"thread_id": session_id}}
    try:
        snapshot = await agent.aget_state(config)
    except Exception as exc:
        logger.warning("aget_state failed for session %s: %s", session_id, exc)
        return []
    messages = (snapshot.values or {}).get("messages") or []
    return messages_for_api(messages)