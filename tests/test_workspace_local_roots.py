import os
from pathlib import Path

from educosys_claude.workspace import manager


def test_local_scan_roots_skips_filesystem_root_parent(monkeypatch, tmp_path):
    work = tmp_path / "workspace"
    work.mkdir()
    monkeypatch.setenv("REPO_AGENT_LOCAL_ROOTS", "")
    monkeypatch.setenv("EDUCOSYS_WORKDIR", str(work))
    monkeypatch.delenv("REPO_AGENT_WORKSPACES", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    roots = manager.local_scan_roots()
    assert work.resolve() in roots
    assert Path(work.anchor) not in roots


def test_list_local_repositories_ignores_permission_errors(monkeypatch, tmp_path):
    root = tmp_path / "scan"
    root.mkdir()
    repo = root / "myrepo"
    repo.mkdir()
    (repo / ".git").mkdir()
    monkeypatch.setenv("REPO_AGENT_LOCAL_ROOTS", str(root))
    monkeypatch.setenv("EDUCOSYS_WORKDIR", "")

    repos = manager.list_local_repositories()
    assert len(repos) == 1
    assert repos[0]["name"] == "myrepo"