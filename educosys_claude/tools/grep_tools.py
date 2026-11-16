from __future__ import annotations

import fnmatch
import re
import shutil
import subprocess
from pathlib import Path

from langchain.tools import tool

from educosys_claude.guardrails.policy import get_workspace_root
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)

_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    "Pods",
    "Carthage",
    "DerivedData",
    ".build",
    ".educosys",
}
_MAX_MATCHES_CAP = 500


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root))
    except ValueError:
        return str(path)


def _rg_search(root: Path, pattern: str, file_glob: str, max_matches: int) -> str | None:
    rg = shutil.which("rg")
    if not rg:
        return None
    cmd = [
        rg,
        "--no-heading",
        "--line-number",
        "--color",
        "never",
        "--hidden",
        "-S",
        "--max-count",
        "20",
        "-g",
        "!**/.git/**",
        "-g",
        "!**/Pods/**",
        "-g",
        "!**/node_modules/**",
        "-g",
        "!**/.venv/**",
        "-g",
        "!**/.educosys/**",
    ]
    if file_glob:
        cmd.extend(["-g", file_glob])
    cmd.extend(["--", pattern, str(root)])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("rg failed: %s", exc)
        return None
    if result.returncode not in (0, 1):
        logger.warning("rg exit %s: %s", result.returncode, result.stderr[:400])
        return None
    lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
    if len(lines) > max_matches:
        lines = lines[:max_matches]
        lines.append(f"... truncated at {max_matches} matches")
    return "\n".join(lines) if lines else ""


def _python_search(root: Path, pattern: str, file_glob: str, max_matches: int) -> str:
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        return f"Error: invalid regex: {exc}"

    hits: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if file_glob and not fnmatch.fnmatch(path.name, file_glob) and not fnmatch.fnmatch(str(path), file_glob):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = _rel(path, root)
        for i, line in enumerate(text.splitlines(), start=1):
            if rx.search(line):
                snippet = line.strip()[:200]
                hits.append(f"{rel}:{i}:{snippet}")
                if len(hits) >= max_matches:
                    hits.append(f"... truncated at {max_matches} matches")
                    return "\n".join(hits)
    return "\n".join(hits)


def _files_only(raw: str) -> str:
    paths: list[str] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        if line.startswith("...") or line.startswith("Error:"):
            continue
        path = line.split(":", 1)[0]
        if path and path not in seen:
            seen.add(path)
            paths.append(path)
    return "\n".join(paths)


@tool
def grep_codebase(
    pattern: str,
    file_glob: str = "",
    output_mode: str = "content",
    max_matches: int = 200,
) -> str:
    """Exhaustive regex search of the workspace (like ripgrep).

    Use this when the user wants EVERY / ALL matching files or symbols
    (e.g. all Swift Views, UIViewController, URLSession, *Service.swift, CoreData,
    UserDefaults). Required before claiming networking or persistence is absent.
    search_codebase is semantic and incomplete; grep_codebase is complete.

    Args:
        pattern: Regular expression (e.g. 'struct\\\\s+\\\\w+\\\\s*:\\\\s*View').
        file_glob: Optional filename glob such as '*.swift' or '*.py'.
        output_mode: 'content' (path:line:text) or 'files' (unique paths only).
        max_matches: Cap on returned matches (default 200).
    """
    if not pattern or not pattern.strip():
        return "Error: pattern cannot be empty"
    root = get_workspace_root()
    cap = min(max(int(max_matches), 1), _MAX_MATCHES_CAP)
    logger.info("grep_codebase pattern=%r glob=%r mode=%s", pattern, file_glob, output_mode)

    raw = _rg_search(root, pattern.strip(), file_glob.strip(), cap)
    if raw is None:
        raw = _python_search(root, pattern.strip(), file_glob.strip(), cap)

    if raw == "":
        return "No matches."
    prefix = str(root.resolve()) + "/"
    lines = []
    for line in raw.splitlines():
        if line.startswith(prefix):
            lines.append(line[len(prefix) :])
        else:
            lines.append(line)
    raw = "\n".join(lines)
    if output_mode.strip().lower() in {"files", "paths", "file", "path"}:
        files = _files_only(raw)
        return files if files else "No matches."
    return raw
