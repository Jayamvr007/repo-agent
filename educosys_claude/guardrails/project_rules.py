from __future__ import annotations

from pathlib import Path

from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)

_RULE_FILENAMES = ("AGENTS.md", "CLAUDE.md")


def load_project_rules(workspace: Path | None = None) -> str:
    """
    Load repo-specific instructions from AGENTS.md or CLAUDE.md in the workspace root.
    """
    root = workspace or Path.cwd()
    for name in _RULE_FILENAMES:
        path = root / name
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    logger.info(f"Loaded project rules from {path}")
                    return f"\n\n## Project rules ({name})\n\n{text}"
            except OSError as e:
                logger.warning(f"Could not read {path}: {e}")
    educosys_rules = root / ".educosys" / "AGENTS.md"
    if educosys_rules.is_file():
        try:
            text = educosys_rules.read_text(encoding="utf-8").strip()
            if text:
                logger.info(f"Loaded project rules from {educosys_rules}")
                return f"\n\n## Project rules (.educosys/AGENTS.md)\n\n{text}"
        except OSError as e:
            logger.warning(f"Could not read {educosys_rules}: {e}")
    return ""
