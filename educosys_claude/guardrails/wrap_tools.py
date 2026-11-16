from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from educosys_claude.guardrails.approval import prompt_tool_approval, resolve_tool_approval
from educosys_claude.guardrails.git_review import (
    collect_git_review_context,
    git_push_review_required,
    is_git_push_command,
)
from educosys_claude.guardrails.policy import check_tool_args_allowed, tool_requires_approval


def wrap_tools_with_guardrails(tools: list[BaseTool], *, in_plan: bool = False) -> list[BaseTool]:
    return [_wrap_tool(t, in_plan=in_plan) for t in tools]


def _wrap_tool(tool: BaseTool, *, in_plan: bool) -> BaseTool:
    name = tool.name

    def _guard(kwargs: dict) -> str | None:
        return check_tool_args_allowed(name, kwargs)

    async def _coroutine(**kwargs: Any) -> Any:
        if err := _guard(kwargs):
            return err
        if name in ("run_command", "run_in_directory"):
            cmd = kwargs.get("command", "")
            if is_git_push_command(cmd) and git_push_review_required(in_plan=in_plan):
                review = collect_git_review_context(cmd)
                if not await resolve_tool_approval("git_push_review", review, in_plan=in_plan):
                    return (
                        "Error: git push denied — human rejected changes after review. "
                        "Leave commits local or ask the user to push manually."
                    )
        if tool_requires_approval(name, in_plan=in_plan):
            if not await resolve_tool_approval(name, kwargs, in_plan=in_plan):
                return f"Error: user denied approval for tool '{name}'"
        if hasattr(tool, "ainvoke"):
            return await tool.ainvoke(kwargs)
        return tool.invoke(kwargs)

    def _sync(**kwargs: Any) -> Any:
        if err := _guard(kwargs):
            return err
        if name in ("run_command", "run_in_directory"):
            cmd = kwargs.get("command", "")
            if is_git_push_command(cmd) and git_push_review_required(in_plan=in_plan):
                review = collect_git_review_context(cmd)
                if not prompt_tool_approval("git_push_review", review, in_plan=in_plan):
                    return (
                        "Error: git push denied — human rejected changes after review. "
                        "Leave commits local or ask the user to push manually."
                    )
        if tool_requires_approval(name, in_plan=in_plan):
            if not prompt_tool_approval(name, kwargs, in_plan=in_plan):
                return f"Error: user denied approval for tool '{name}'"
        return tool.invoke(kwargs)

    coroutine = _coroutine if getattr(tool, "coroutine", None) or _tool_supports_async(tool) else None
    return StructuredTool(
        name=tool.name,
        description=tool.description or "",
        args_schema=tool.args_schema,
        func=_sync,
        coroutine=coroutine or _coroutine,
    )


def _tool_supports_async(tool: BaseTool) -> bool:
    try:
        return tool.coroutine is not None
    except Exception:
        return False
