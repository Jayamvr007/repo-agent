from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from educosys_claude.guardrails.policy import init_workspace_root
from educosys_claude.paths import ensure_workspace_data_dirs
from educosys_claude.observability.logger import get_logger

logger = get_logger(__name__)

_GIT_URL = re.compile(r"^https://github\.com/[\w\-.]+/[\w\-.]+(?:\.git)?$", re.I)


def app_state_dir() -> Path:
    raw = os.environ.get("REPO_AGENT_STATE_DIR", "").strip()
    root = Path(raw).expanduser().resolve() if raw else Path(__file__).resolve().parents[2] / ".educosys" / "app_state"
    root.mkdir(parents=True, exist_ok=True)
    return root


def workspaces_root() -> Path:
    raw = os.environ.get("REPO_AGENT_WORKSPACES", "").strip()
    root = Path(raw).expanduser().resolve() if raw else app_state_dir() / "repos"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _active_file() -> Path:
    return app_state_dir() / "active_workspace.json"


def load_active_workspace() -> dict | None:
    path = _active_file()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not data.get("path") or not Path(data["path"]).is_dir():
        return None
    return data


def save_active_workspace(path: Path, *, name: str, source: str) -> dict:
    resolved = path.resolve()
    meta = {"path": str(resolved), "name": name, "source": source}
    _active_file().write_text(json.dumps(meta, indent=2), encoding="utf-8")
    logger.info("Active workspace: %s (%s)", name, source)
    return meta


def resolve_workspace_path() -> Path | None:
    saved = load_active_workspace()
    if saved:
        return Path(saved["path"])
    wd = os.environ.get("EDUCOSYS_WORKDIR", "").strip()
    if wd:
        p = Path(wd).expanduser()
        if p.is_dir():
            resolved = p.resolve()
            save_active_workspace(resolved, name=resolved.name, source="server")
            return resolved
    return None


def activate_workspace(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_dir():
        raise ValueError(f"Not a directory: {resolved}")
    os.chdir(resolved)
    init_workspace_root(resolved)
    ensure_workspace_data_dirs(resolved)
    return resolved


def workspace_public_info() -> dict:
    saved = load_active_workspace()
    if not saved:
        default = resolve_workspace_path()
        if default is None:
            return {"connected": False}
        return {
            "connected": True,
            "name": default.name,
            "source": "default",
            "can_change": True,
        }
    return {
        "connected": True,
        "name": saved.get("name") or Path(saved["path"]).name,
        "source": saved.get("source", "unknown"),
        "can_change": True,
    }


def _repo_slug(url: str) -> str:
    base = url.rstrip("/").removesuffix(".git")
    tail = base.split("/")[-1] or "repo"
    digest = hashlib.sha256(url.encode()).hexdigest()[:8]
    return f"{tail}-{digest}"


def clone_git_repository(repo_url: str, branch: str = "main") -> Path:
    url = repo_url.strip()
    if not _GIT_URL.match(url):
        raise ValueError("Only public https://github.com/owner/repo URLs are supported")
    if not url.endswith(".git"):
        url = url + ".git"

    dest = workspaces_root() / _repo_slug(repo_url)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    clone_url = url
    if token and "github.com" in url:
        clone_url = url.replace("https://", f"https://{token}@", 1)

    if dest.is_dir() and (dest / ".git").is_dir():
        logger.info("Updating existing clone at %s", dest)
        subprocess.run(
            ["git", "-C", str(dest), "fetch", "--depth", "1", "origin", branch],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(dest), "checkout", branch],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(dest), "reset", "--hard", f"origin/{branch}"],
            check=True,
            capture_output=True,
        )
    else:
        if dest.exists():
            raise ValueError("Workspace path exists but is not a git repo")
        dest.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["git", "clone", "--depth", "1", "-b", branch, clone_url, str(dest)]
        subprocess.run(cmd, check=True, capture_output=True, text=True)

    name = dest.name.split("-")[0] if "-" in dest.name else dest.name
    save_active_workspace(dest, name=name, source="git")
    return dest


def open_server_default() -> Path:
    wd = os.environ.get("EDUCOSYS_WORKDIR", "").strip()
    if not wd:
        raise ValueError(
            "No server workspace configured. Set EDUCOSYS_WORKDIR or clone a Git repository."
        )
    path = Path(wd).expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"EDUCOSYS_WORKDIR is not a directory: {path}")
    save_active_workspace(path, name=path.name, source="server")
    return path


def local_pick_enabled() -> bool:
    raw = os.environ.get("REPO_AGENT_LOCAL_PICK", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def local_scan_roots() -> list[Path]:
    raw = os.environ.get("REPO_AGENT_LOCAL_ROOTS", "").strip()
    roots: list[Path] = []
    if raw:
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            p = Path(part).expanduser().resolve()
            if p.is_dir():
                roots.append(p)
        return roots

    wd = os.environ.get("EDUCOSYS_WORKDIR", "").strip()
    if wd:
        p = Path(wd).expanduser().resolve()
        if p.is_dir():
            roots.append(p)
            parent = p.parent
            # e.g. EDUCOSYS_WORKDIR=/workspace → parent is /; scanning / breaks in Docker (PermissionError on /root/.git).
            if parent.is_dir() and parent != p.anchor:
                roots.append(parent)

    home = Path.home()
    for name in ("Projects", "projects", "code", "dev", "Downloads", "repos", "src"):
        candidate = home / name
        if candidate.is_dir():
            roots.append(candidate.resolve())

    ws = workspaces_root()
    if ws.is_dir():
        roots.append(ws)

    unique: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        key = str(r)
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def _path_under_local_roots(path: Path) -> bool:
    resolved = path.resolve()
    for root in local_scan_roots():
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def _path_hint(path: Path) -> str:
    parent = path.parent
    if parent == path.anchor:
        return ""
    return str(parent.name)


def list_local_repositories(*, max_entries: int = 80) -> list[dict[str, str]]:
    if not local_pick_enabled():
        return []

    repos: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_repo(candidate: Path) -> None:
        try:
            if not candidate.is_dir():
                return
            if not (candidate / ".git").is_dir():
                return
        except OSError:
            return
        try:
            resolved = candidate.resolve()
        except OSError:
            return
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        if not _path_under_local_roots(resolved):
            return
        repos.append(
            {
                "id": key,
                "name": resolved.name,
                "path_hint": _path_hint(resolved),
            }
        )

    for root in local_scan_roots():
        if not root.is_dir():
            continue
        add_repo(root)
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.name.startswith("."):
                continue
            add_repo(child)
            try:
                grandchildren = sorted(child.iterdir())
            except OSError:
                continue
            for grandchild in grandchildren:
                if grandchild.is_dir() and not grandchild.name.startswith("."):
                    add_repo(grandchild)
            if len(repos) >= max_entries:
                break
        if len(repos) >= max_entries:
            break

    repos.sort(key=lambda item: (item["name"].lower(), item["path_hint"]))
    return repos[:max_entries]


def open_local_repository(repo_path: str) -> Path:
    if not local_pick_enabled():
        raise ValueError("Local repository picker is disabled (REPO_AGENT_LOCAL_PICK=false).")
    if not repo_path.strip():
        raise ValueError("local_path is required")
    path = Path(repo_path).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("Not a directory or not accessible on the server.")
    if not _path_under_local_roots(path):
        raise ValueError("That path is outside REPO_AGENT_LOCAL_ROOTS (or default scan folders).")
    save_active_workspace(path, name=path.name, source="local")
    return path