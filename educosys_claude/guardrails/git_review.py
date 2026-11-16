from __future__ import annotations

import re
import subprocess

from educosys_claude.config import config
from educosys_claude.guardrails.policy import get_workspace_root
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)

_PUSH_RE = re.compile(r"\bgit\s+push\b", re.IGNORECASE)


def is_git_push_command(command: str) -> bool:
    return bool(command and _PUSH_RE.search(command))


def git_push_review_required(*, in_plan: bool = False) -> bool:
    cfg = (config.get("guardrails") or {}).get("git") or {}
    if not cfg.get("require_review_before_push", True):
        return False
    if in_plan:
        return True
    return bool(cfg.get("require_review_before_push_in_ask", False))


def collect_git_review_context(command: str) -> dict[str, str]:
    root = get_workspace_root()
    cwd = str(root)

    def _run(shell_cmd: str) -> str:
        try:
            proc = subprocess.run(
                shell_cmd,
                shell=True,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=20,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            return out.strip() or "(no output)"
        except Exception as exc:
            logger.warning("git review command failed: %s", exc)
            return f"(failed: {exc})"

    diff = _run("git diff")
    if len(diff) > 12_000:
        diff = diff[:12_000] + "\n… (diff truncated)"

    return {
        "proposed_command": command.strip(),
        "git_status": _run("git status -sb"),
        "git_diff_stat": _run("git diff --stat"),
        "git_diff": diff,
        "git_log": _run("git log -8 --oneline"),
    }