from educosys_claude.config import config
from educosys_claude.observability.logger import get_logger


logger = get_logger(__name__)


def _bypass_semantic_cache(question: str) -> bool:
    """
    Do not serve or store semantic cache for requests that imply mutating tools.
    Otherwise a prior read-only answer (e.g. 'file not found') can skip HITL/guardrails.
    """
    q = question.lower()
    guard = config.get("guardrails") or {}
    for tool in guard.get("require_approval_for") or []:
        if tool in q or tool.replace("_", " ") in q:
            return True
    extra = ("create a new file", "write to", "append to", "delete ", "run_command")
    return any(h in q for h in extra)


async def handle_query(
    agent,
    question: str,
    thread_id: str,
    semantic_cache=None,
    cache_domain: str | None = None,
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
        if cached_response is not None:
            logger.info("Semantic cache HIT - skipping agent/tool calls")
            return cached_response, True

    agent_config = {"configurable": {"thread_id": thread_id}}
    try:
        response = await agent.ainvoke(
            {"messages": [{"role": "user", "content": question}]}, agent_config
        )
        answer = response["messages"][-1].content
    except Exception as e:
        logger.error(f"Agent error: {e}")
        return f"Error: {e}", False

    if use_cache:
        try:
            ttl = config.get("semantic_cache", {}).get("ttl", 86400)
            await semantic_cache.put(question, answer, domain=cache_domain, model=model, ttl=ttl)
        except Exception as e:
            logger.warning(f"Semantic cache store failed: {e}")

    return answer, False