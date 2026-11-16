from __future__ import annotations

import json

from rich.console import Console
from rich.panel import Panel

from educosys_claude.guardrails.policy import approve_tools_enabled
from educosys_claude.interaction.ui_mode import is_ui_mode
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)
_console = Console()


def _format_args(args: dict) -> str:
    try:
        args_text = json.dumps(args, indent=2, default=str)
    except TypeError:
        args_text = str(args)
    if len(args_text) > 2000:
        args_text = args_text[:2000] + "\n… (truncated)"
    return args_text


def prompt_tool_approval_terminal(tool_name: str, args: dict, *, in_plan: bool = False) -> bool:
    if tool_name == "git_push_review":
        return _prompt_git_push_review_terminal(args)
    if not approve_tools_enabled(in_plan=in_plan):
        return True

    _console.print(
        Panel(
            f"[bold]{tool_name}[/bold]\n{_format_args(args)}",
            title="[yellow]Tool approval required[/yellow]",
            border_style="yellow",
        )
    )
    while True:
        choice = input("[Y]es / [N]o: ").strip().upper()
        if choice in ("Y", "YES"):
            logger.info(f"Tool approved: {tool_name}")
            return True
        if choice in ("N", "NO"):
            logger.info(f"Tool denied: {tool_name}")
            return False
        _console.print("[dim]Enter Y or N[/dim]")


def _prompt_git_push_review_terminal(args: dict) -> bool:
    body = (
        f"[bold]Proposed push:[/bold] {args.get('proposed_command', '')}\n\n"
        f"[bold]git status -sb[/bold]\n{args.get('git_status', '')}\n\n"
        f"[bold]git diff --stat[/bold]\n{args.get('git_diff_stat', '')}\n\n"
        f"[bold]Recent commits[/bold]\n{args.get('git_log', '')}\n\n"
        f"[bold]git diff (excerpt)[/bold]\n{(args.get('git_diff', '') or '')[:4000]}"
    )
    _console.print(
        Panel(body, title="[yellow]Review changes before git push[/yellow]", border_style="yellow")
    )
    while True:
        choice = input("[Y]es, push / [N]o: ").strip().upper()
        if choice in ("Y", "YES"):
            return True
        if choice in ("N", "NO"):
            return False
        _console.print("[dim]Enter Y or N[/dim]")


async def resolve_tool_approval(
    tool_name: str, args: dict, *, in_plan: bool = False
) -> bool:
    if tool_name == "git_push_review":
        if is_ui_mode():
            from educosys_claude.interaction.approval_queue import request_tool_approval

            return await request_tool_approval(tool_name, args, in_plan=in_plan)
        return _prompt_git_push_review_terminal(args)
    if not approve_tools_enabled(in_plan=in_plan):
        return True
    if is_ui_mode():
        from educosys_claude.interaction.approval_queue import request_tool_approval

        return await request_tool_approval(tool_name, args, in_plan=in_plan)
    return prompt_tool_approval_terminal(tool_name, args, in_plan=in_plan)


def prompt_tool_approval(tool_name: str, args: dict, *, in_plan: bool = False) -> bool:
    """Sync entry point for CLI tool wrappers."""
    if not approve_tools_enabled(in_plan=in_plan):
        return True
    if is_ui_mode():
        raise RuntimeError("Use async tool path in UI mode (resolve_tool_approval)")
    return prompt_tool_approval_terminal(tool_name, args, in_plan=in_plan)