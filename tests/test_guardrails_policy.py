import pytest
from pathlib import Path

from educosys_claude.guardrails import policy


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "allowed.txt").write_text("ok", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1", encoding="utf-8")
    policy.init_workspace_root(tmp_path)
    return tmp_path


def test_path_inside_workspace(workspace):
    assert policy.check_path_allowed("allowed.txt") is None


def test_path_outside_workspace_blocked(workspace):
    err = policy.check_path_allowed("/etc/passwd")
    assert err is not None
    assert "outside workspace" in err


def test_write_env_blocked(workspace):
    err = policy.check_path_allowed(".env", for_write=True)
    assert err is not None
    assert "blocked" in err.lower()


def test_tool_requires_approval_defaults():
    assert policy.tool_requires_approval("write_file") is True
    assert policy.tool_requires_approval("read_file") is False
    assert policy.tool_requires_approval("search_codebase") is False


def test_mcp_style_path_blocked_on_write(workspace):
    err = policy.check_tool_args_allowed(
        "write_file",
        {"path": str(workspace / ".env"), "content": "DEBUG=true"},
    )
    assert err is not None
    assert "blocked" in err.lower()


def test_mcp_filter_disabled(monkeypatch):
    from educosys_claude.config import config

    config.setdefault("guardrails", {})["mcp"] = {"enabled": False}
    class T:
        name = "mcp_test"

    assert policy.filter_mcp_tools([T()]) == []
