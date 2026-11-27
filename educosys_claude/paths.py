"""Resolve per-workspace .educosys paths (cwd-relative config → absolute dirs)."""

from __future__ import annotations

from pathlib import Path

from educosys_claude.config import config


def workspace_root() -> Path:
    return Path.cwd().resolve()


def resolve_under_workspace(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute():
        return p.resolve()
    return (workspace_root() / p).resolve()


def ensure_workspace_data_dirs(base: Path | None = None) -> Path:
    """Create .educosys/* under the active repo (required when switching projects in the UI)."""
    root = (base or workspace_root()).resolve()
    for part in ("chromadb", "memory", "skills"):
        (root / ".educosys" / part).mkdir(parents=True, exist_ok=True)
    tasks = resolve_under_workspace(config.get("tasks", {}).get("db_path", ".educosys/tasks.db"))
    tasks.parent.mkdir(parents=True, exist_ok=True)
    return root


def chroma_persist_dir() -> str:
    path = resolve_under_workspace(config["chromadb"]["persist_dir"])
    path.mkdir(parents=True, exist_ok=True)
    return str(path)