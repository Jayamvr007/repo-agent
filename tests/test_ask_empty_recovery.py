from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from educosys_claude.agent.orchestrator import (
    _extract_final_answer,
    should_cache_answer,
)


def test_extract_from_tool_when_ai_empty():
    msgs = [
        HumanMessage(content="Read the first 3 lines of README.md"),
        AIMessage(content="", tool_calls=[]),
        ToolMessage(content="line1\nline2\nline3\nline4", tool_call_id="t1"),
    ]
    out = _extract_final_answer(msgs, msgs[0].content)
    assert "line1" in out
    assert "line4" not in out


def test_do_not_cache_placeholder():
    assert not should_cache_answer("No answer was generated.")
    assert not should_cache_answer("")
    assert should_cache_answer("Hello world")