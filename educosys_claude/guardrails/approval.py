from __future__ import annotations

import json

from rich.console import Console
from rich.panel import Panel

from educosys_claude.guardrails.policy import approve_tools_enabled
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)
_console = Console()


def prompt_tool_approval(tool_name: str, args: dict, *, in_plan: bool = False) -> bool:
    """
    Ask the user to approve a tool call. Returns True if approved.
    """
    if not approve_tools_enabled(in_plan=in_plan):
        return True

    try:
        args_text = json.dumps(args, indent=2, default=str)
    except TypeError:
        args_text = str(args)
    if len(args_text) > 2000:
        args_text = args_text[:2000] + "\n… (truncated)"

    _console.print(
        Panel(
            f"[bold]{tool_name}[/bold]\n{args_text}",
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
