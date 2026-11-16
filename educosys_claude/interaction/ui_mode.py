"""Whether approvals and prompts are routed to the web UI instead of the terminal."""
from __future__ import annotations

import os
from contextvars import ContextVar

_ui_mode: ContextVar[bool] = ContextVar("ui_mode", default=False)


def is_ui_mode() -> bool:
    if _ui_mode.get():
        return True
    return os.environ.get("REPO_AGENT_UI", "").strip().lower() in ("1", "true", "yes")


def set_ui_mode(enabled: bool) -> None:
    _ui_mode.set(enabled)