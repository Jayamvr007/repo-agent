import re
from collections.abc import Callable

from langchain_core.messages import RemoveMessage, ToolMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES

from educosys_claude.config import config
from educosys_claude.observability.logger import get_logger


logger = get_logger(__name__)

_TOOL_CALL_ERROR = "tool_calls must be followed by tool messages"
_PLACEHOLDER_TOOL_RESULT = (
    "Tool call was interrupted (refresh, denied, mode switch, or failed). Continue without this result."
)


def _message_content(msg) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    return content or ""


def should_cache_answer(answer: str) -> bool:
    """Do not persist empty, error, or placeholder assistant replies."""
    text = (answer or "").strip()
    if not text:
        return False
    low = text.lower()
    if low == "no answer was generated.":
        return False
    if low.startswith("error:"):
        return False
    return True


def _extract_final_answer(messages: list, question: str = "") -> str:
    """Last non-empty AIMessage, or read_file tool body when the model returns no text."""
    for msg in reversed(messages or []):
        if _is_ai_message(msg):
            text = _message_content(msg).strip()
            if text:
                return text
    q = question.lower()
    if "read" in q:
        n = 20
        m = re.search(r"first\s+(\d+)\s+lines", q)
        if m:
            n = max(1, int(m.group(1)))
        for msg in reversed(messages or []):
            if not _is_tool_message(msg):
                continue
            body = _message_content(msg).strip()
            if not body or body.startswith("Error:"):
                continue
            lines = body.splitlines()[:n]
            return f"First {len(lines)} line(s):\n\n" + "\n".join(lines)
    return ""


def _bypass_semantic_cache(question: str) -> bool:
    """
    Skip cache only when the question implies mutating tools (HITL must run).
    Read-only questions — including 'find every file' — are cached on repeat.
    """
    q = question.lower()
    guard = config.get("guardrails") or {}
    for tool in guard.get("require_approval_for") or []:
        if tool in q or tool.replace("_", " ") in q:
            return True
    extra = (
        "create a new file",
        "write to",
        "append to",
        "append ",
        "delete ",
        "run_command",
        "write_file",
        "append_file",
    )
    if any(h in q for h in extra):
        return True
    # Architecture answers: bypass cache so a prior wrong "no evidence" reply is not reused.
    arch = (
        "core data",
        "networking",
        "persistence",
        "userdefaults",
        "urlsession",
        "point to the files",
    )
    if sum(1 for h in arch if h in q) >= 2:
        return True
    if "networking" in q and "persistence" in q:
        return True
    return False


def _is_dangling_tool_call_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "tool_call" in text and (
        "must be followed" in text or "did not have response" in text or "invalid_request" in text
    )


def _msg_kind(msg) -> str:
    if isinstance(msg, dict):
        return str(msg.get("type") or msg.get("role") or "").lower()
    return type(msg).__name__.lower()


def _is_ai_message(msg) -> bool:
    kind = _msg_kind(msg)
    return kind in {"ai", "aimessage", "aimessagechunk", "assistant"}


def _is_tool_message(msg) -> bool:
    kind = _msg_kind(msg)
    return kind in {"tool", "toolmessage", "toolmessagechunk"}


def _tool_call_id(msg) -> str | None:
    if isinstance(msg, dict):
        return msg.get("tool_call_id")
    return getattr(msg, "tool_call_id", None)


def _ai_tool_calls(msg) -> list:
    if isinstance(msg, dict):
        tcs = msg.get("tool_calls") or []
        if tcs:
            return tcs
        extra = msg.get("additional_kwargs") or {}
        return extra.get("tool_calls") or []
    tcs = getattr(msg, "tool_calls", None) or []
    if tcs:
        return tcs
    extra = getattr(msg, "additional_kwargs", None) or {}
    return extra.get("tool_calls") or []


def _tc_id(tc) -> str | None:
    if isinstance(tc, dict):
        return tc.get("id")
    return getattr(tc, "id", None)


def rebuild_messages_with_tool_replies(messages: list) -> tuple[list, int]:
    """Insert ToolMessages immediately after any AI tool_calls that lack replies."""
    if not messages:
        return messages, 0

    inserted = 0
    fixed: list = []
    pending: list[str] = []

    def flush_pending() -> None:
        nonlocal inserted, pending
        for tid in pending:
            fixed.append(ToolMessage(content=_PLACEHOLDER_TOOL_RESULT, tool_call_id=tid))
            inserted += 1
        pending = []

    for msg in messages:
        if _is_tool_message(msg):
            tid = _tool_call_id(msg)
            if tid and tid in pending:
                pending = [p for p in pending if p != tid]
            elif pending:
                flush_pending()
            fixed.append(msg)
            continue
        if pending:
            flush_pending()
        fixed.append(msg)
        if _is_ai_message(msg):
            pending = [tid for tid in (_tc_id(tc) for tc in _ai_tool_calls(msg)) if tid]
    if pending:
        flush_pending()
    return fixed, inserted


async def repair_dangling_tool_calls(agent, thread_id: str) -> int:
    """Patch a thread so every tool_call is followed immediately by a ToolMessage."""
    agent_config = {"configurable": {"thread_id": thread_id}}
    try:
        snapshot = await agent.aget_state(agent_config)
    except Exception as exc:
        logger.warning("Could not read agent state for repair: %s", exc)
        return 0

    messages = (snapshot.values or {}).get("messages") or []
    fixed, inserted = rebuild_messages_with_tool_replies(list(messages))
    if inserted == 0:
        return 0

    try:
        await agent.aupdate_state(
            agent_config,
            {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *fixed]},
        )
        logger.info("Repaired %s dangling tool_call(s) in session %s", inserted, thread_id)
    except Exception as exc:
        logger.warning("Failed to repair dangling tool calls: %s", exc)
        return 0
    return inserted


async def handle_query(
    agent,
    question: str,
    thread_id: str,
    semantic_cache=None,
    cache_domain: str | None = None,
    rotate_thread: Callable[[], str] | None = None,
) -> tuple[str, bool]:
    """Entry point for all user queries - invokes the agent.

    When semantic_cache/cache_domain are provided, a cache hit returns the
    stored answer directly and skips the agent (and every tool call it would
    have made, including search_codebase) entirely. A miss falls through to
    the normal agent call and stores the fresh answer for next time.
    """
    logger.info(f"Handling query for session {thread_id}: {question}")
    model = config["llm"]["model"]

    use_cache = (
        semantic_cache is not None
        and cache_domain is not None
        and not _bypass_semantic_cache(question)
    )

    if use_cache:
        try:
            cached_response = await semantic_cache.get(question, domain=cache_domain, model=model)
        except Exception as e:
            logger.warning(f"Semantic cache lookup failed, falling back to agent: {e}")
            cached_response = None
        if cached_response is not None and should_cache_answer(cached_response):
            logger.info("Semantic cache HIT - skipping agent/tool calls")
            return cached_response, True
        if cached_response is not None:
            logger.info("Semantic cache skipped unusable cached entry")

    agent_config = {"configurable": {"thread_id": thread_id}}
    await repair_dangling_tool_calls(agent, thread_id)
    try:
        response = await agent.ainvoke(
            {"messages": [{"role": "user", "content": question}]}, agent_config
        )
        answer = _extract_final_answer(response["messages"], question)
    except Exception as e:
        if _is_dangling_tool_call_error(e):
            await repair_dangling_tool_calls(agent, thread_id)
            try:
                response = await agent.ainvoke(
                    {"messages": [{"role": "user", "content": question}]}, agent_config
                )
                answer = _extract_final_answer(response["messages"], question)
            except Exception as e2:
                if _is_dangling_tool_call_error(e2) and rotate_thread:
                    thread_id = rotate_thread()
                    agent_config = {"configurable": {"thread_id": thread_id}}
                    logger.warning("Ask thread was corrupt; retrying on a new session %s", thread_id)
                    try:
                        response = await agent.ainvoke(
                            {"messages": [{"role": "user", "content": question}]},
                            agent_config,
                        )
                        answer = _extract_final_answer(response["messages"], question)
                    except Exception as e3:
                        logger.error(f"Agent error: {e3}")
                        return f"Error: {e3}", False
                else:
                    logger.error(f"Agent error: {e2}")
                    return f"Error: {e2}", False
        elif rotate_thread and _is_dangling_tool_call_error(e):
            thread_id = rotate_thread()
            agent_config = {"configurable": {"thread_id": thread_id}}
            logger.warning("Ask thread was corrupt; retrying on a new session %s", thread_id)
            try:
                response = await agent.ainvoke(
                    {"messages": [{"role": "user", "content": question}]},
                    agent_config,
                )
                answer = _extract_final_answer(response["messages"], question)
            except Exception as e3:
                logger.error(f"Agent error: {e3}")
                return f"Error: {e3}", False
        else:
            logger.error(f"Agent error: {e}")
            return f"Error: {e}", False

    if not answer.strip():
        answer = "No answer was generated."

    if use_cache and should_cache_answer(answer):
        try:
            ttl = config.get("semantic_cache", {}).get("ttl", 86400)
            await semantic_cache.put(question, answer, domain=cache_domain, model=model, ttl=ttl)
        except Exception as e:
            logger.warning(f"Semantic cache store failed: {e}")

    return answer, False


async def stream_query(
    agent,
    question: str,
    thread_id: str,
    semantic_cache=None,
    cache_domain: str | None = None,
    rotate_thread: Callable[[], str] | None = None,
):
    """Yield SSE-friendly events: status, delta, done, error."""
    logger.info(f"Streaming query for session {thread_id}: {question}")
    model = config["llm"]["model"]

    use_cache = (
        semantic_cache is not None
        and cache_domain is not None
        and not _bypass_semantic_cache(question)
    )

    if use_cache:
        try:
            cached_response = await semantic_cache.get(question, domain=cache_domain, model=model)
        except Exception as e:
            logger.warning(f"Semantic cache lookup failed, falling back to agent: {e}")
            cached_response = None
        if cached_response is not None and should_cache_answer(cached_response):
            logger.info("Semantic cache HIT - streaming cached answer")
            yield {"type": "status", "message": "Loaded from cache…"}
            yield {"type": "delta", "text": cached_response}
            yield {
                "type": "done",
                "answer": cached_response,
                "from_cache": True,
                "session_id": thread_id,
            }
            return
        if cached_response is not None:
            logger.info("Semantic cache skipped unusable cached entry")

    yield {"type": "status", "message": "Thinking…"}

    last_text = ""
    seen_tool_status: set[str] = set()
    active_thread = thread_id

    async def _consume(tid: str):
        nonlocal last_text, active_thread
        active_thread = tid
        agent_config = {"configurable": {"thread_id": tid}}
        async for step in agent.astream(
            {"messages": [{"role": "user", "content": question}]},
            agent_config,
            stream_mode="values",
        ):
            last_msg = step["messages"][-1]
            tool_calls = _ai_tool_calls(last_msg)
            for tc in tool_calls:
                tool_name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "tool")
                if isinstance(tc, dict) and not tool_name:
                    tool_name = (tc.get("function") or {}).get("name")
                tool_name = tool_name or "tool"
                if tool_name not in seen_tool_status:
                    seen_tool_status.add(tool_name)
                    yield {"type": "status", "message": f"Using {tool_name}…"}

            if _is_ai_message(last_msg):
                content = _message_content(last_msg)
                if len(content) > len(last_text):
                    yield {"type": "delta", "text": content[len(last_text) :]}
                    last_text = content

    await repair_dangling_tool_calls(agent, thread_id)
    try:
        async for evt in _consume(thread_id):
            yield evt
    except Exception as e:
        logger.error(f"Agent stream error: {e}")
        if not _is_dangling_tool_call_error(e):
            yield {"type": "error", "message": str(e)}
            return
        repaired = await repair_dangling_tool_calls(agent, thread_id)
        retried = False
        if repaired:
            yield {"type": "status", "message": "Retrying after a broken tool call…"}
            try:
                async for evt in _consume(thread_id):
                    yield evt
                retried = True
            except Exception as e2:
                logger.error(f"Agent stream retry error: {e2}")
                e = e2
        if not retried and rotate_thread:
            thread_id = rotate_thread()
            yield {"type": "session", "session_id": thread_id}
            yield {"type": "status", "message": "Starting a fresh Ask thread…"}
            try:
                async for evt in _consume(thread_id):
                    yield evt
                retried = True
            except Exception as e3:
                logger.error(f"Agent stream new-session error: {e3}")
                yield {"type": "error", "message": str(e3)}
                return
        if not retried:
            yield {"type": "error", "message": str(e)}
            return

    if not last_text.strip():
        try:
            snap = await agent.aget_state({"configurable": {"thread_id": active_thread}})
            recovered = _extract_final_answer(
                (snap.values or {}).get("messages") or [], question
            )
            if recovered:
                last_text = recovered
                yield {"type": "delta", "text": last_text}
        except Exception as exc:
            logger.warning("Could not recover answer from thread state: %s", exc)
    if not last_text.strip():
        last_text = "No answer was generated."
        yield {"type": "delta", "text": last_text}

    if use_cache and should_cache_answer(last_text):
        try:
            ttl = config.get("semantic_cache", {}).get("ttl", 86400)
            await semantic_cache.put(question, last_text, domain=cache_domain, model=model, ttl=ttl)
        except Exception as e:
            logger.warning(f"Semantic cache store failed: {e}")

    yield {
        "type": "done",
        "answer": last_text,
        "from_cache": False,
        "session_id": thread_id,
    }