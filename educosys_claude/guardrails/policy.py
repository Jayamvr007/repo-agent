from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from educosys_claude.config import config

_workspace_root: Path | None = None


def _guardrails_cfg() -> dict:
    return config.get("guardrails") or {}


def init_workspace_root(base: Path | str | None = None) -> Path:
    """Resolve and store the absolute workspace root (call once at startup)."""
    global _workspace_root
    cfg = _guardrails_cfg()
    raw = base if base is not None else cfg.get("workspace_root", ".")
    root = Path(raw).expanduser()
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    else:
        root = root.resolve()
    _workspace_root = root
    return root


def get_workspace_root() -> Path:
    if _workspace_root is None:
        return init_workspace_root()
    return _workspace_root


def _normalize_path(path: str) -> Path:
    p = Path(path.strip()).expanduser()
    if not p.is_absolute():
        p = (get_workspace_root() / p).resolve()
    else:
        p = p.resolve()
    return p


def _path_inside_workspace(resolved: Path) -> bool:
    cfg = _guardrails_cfg()
    if cfg.get("allow_paths_outside_workspace", False):
        return True
    root = get_workspace_root()
    try:
        resolved.relative_to(root)
        return True
    except ValueError:
        return False


def check_path_allowed(path: str, *, for_write: bool = False) -> str | None:
    """
    Return an error message if path is not allowed, else None.
    """
    if not path or not path.strip():
        return "Error: path cannot be empty"
    try:
        resolved = _normalize_path(path)
    except OSError as e:
        return f"Error: invalid path: {e}"
    if not _path_inside_workspace(resolved):
        return (
            f"Error: path outside workspace is not allowed: {path} "
            f"(workspace: {get_workspace_root()})"
        )
    if for_write and is_write_blocked(str(resolved)):
        return f"Error: writing to this path is blocked by guardrails: {path}"
    return None


def is_write_blocked(path: str) -> bool:
    """True if path matches blocked_write_globs (relative to workspace when possible)."""
    globs = (_guardrails_cfg().get("files") or {}).get("blocked_write_globs") or []
    if not globs:
        return False
    resolved = _normalize_path(path)
    root = get_workspace_root()
    try:
        rel = str(resolved.relative_to(root))
    except ValueError:
        rel = str(resolved)
    name = resolved.name
    for pattern in globs:
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
            return True
        if fnmatch.fnmatch(str(resolved), pattern):
            return True
    return False


_PATH_ARG_KEYS = frozenset(
    {"file_path", "path", "filepath", "directory", "dir", "target", "destination"}
)
_WRITE_TOOL_NAME_HINTS = ("write", "append", "edit", "create", "delete", "move", "patch")


def check_tool_args_allowed(tool_name: str, kwargs: dict) -> str | None:
    """
    Validate path-like tool arguments (including MCP tools using 'path').
    Runs before HITL approval so blocked paths never reach the user prompt.
    """
    lower_name = tool_name.lower()
    tool_is_mutating = any(h in lower_name for h in _WRITE_TOOL_NAME_HINTS)

    for key, val in kwargs.items():
        if not isinstance(val, str) or not val.strip():
            continue
        key_l = key.lower()
        if key_l not in _PATH_ARG_KEYS and not key_l.endswith("_path"):
            continue
        is_dir_key = "dir" in key_l
        for_write = tool_is_mutating and not is_dir_key
        if is_dir_key and not tool_is_mutating:
            for_write = False
        err = check_path_allowed(val, for_write=for_write)
        if err:
            return err
    return None


def max_read_bytes() -> int:
    return int((_guardrails_cfg().get("files") or {}).get("max_read_bytes", 10 * 1024 * 1024))


def shell_blocked_substrings() -> set[str]:
    defaults = {"rm -rf /", "mkfs", "dd if=", ":(){:|:&};:"}
    custom = (_guardrails_cfg().get("shell") or {}).get("blocked_substrings")
    if custom:
        return set(custom)
    return defaults


def shell_timeout_seconds() -> int:
    return int((_guardrails_cfg().get("shell") or {}).get("timeout_seconds", 30))


def approve_tools_enabled(*, in_plan: bool = False) -> bool:
    cfg = _guardrails_cfg()
    if in_plan:
        return bool(cfg.get("approve_tools_in_plan", False))
    return bool(cfg.get("approve_tools", True))


def tool_requires_approval(tool_name: str, *, in_plan: bool = False) -> bool:
    if tool_name == "git_push_review":
        return True
    if not approve_tools_enabled(in_plan=in_plan):
        return False
    cfg = _guardrails_cfg()
    if in_plan:
        auto_plan = set(cfg.get("approved_tools_auto_in_plan") or [])
        auto_plan |= set(cfg.get("approved_tools_auto") or [])
        if tool_name in auto_plan:
            return False
        plan_required = cfg.get("require_approval_in_plan_for")
        if plan_required is not None:
            return tool_name in set(plan_required)
        return tool_name in {"write_file", "append_file"}

    auto = set(cfg.get("approved_tools_auto") or [])
    if tool_name in auto:
        return False
    required = set(cfg.get("require_approval_for") or [])
    if tool_name in required:
        return True
    mutating_hints = ("write", "edit", "delete", "run", "exec", "create", "patch")
    lower = tool_name.lower()
    if any(h in lower for h in mutating_hints):
        return True
    return False


def mcp_enabled() -> bool:
    return bool((_guardrails_cfg().get("mcp") or {}).get("enabled", True))


def mcp_blocked_patterns() -> list[re.Pattern[str]]:
    raw = (_guardrails_cfg().get("mcp") or {}).get("block_tool_name_patterns") or []
    return [re.compile(p, re.IGNORECASE) for p in raw]


def filter_mcp_tools(tools: list) -> list:
    if not mcp_enabled():
        return []
    patterns = mcp_blocked_patterns()
    if not patterns:
        return tools
    kept = []
    for t in tools:
        name = getattr(t, "name", str(t))
        if any(p.search(name) for p in patterns):
            continue
        kept.append(t)
    return kept
