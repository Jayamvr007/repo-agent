from educosys_claude.agent.orchestrator import _bypass_semantic_cache
from educosys_claude.guardrails import policy
from educosys_claude.tools.grep_tools import grep_codebase


def test_bypass_cache_only_for_mutating_asks():
    assert _bypass_semantic_cache("Find every Swift file that defines a View") is False
    assert _bypass_semantic_cache("list all files with URLSession") is False
    assert _bypass_semantic_cache("What does MetricRowView do?") is False
    assert _bypass_semantic_cache("please run_command to build") is True
    assert _bypass_semantic_cache("write to README.md") is True
    assert _bypass_semantic_cache("Append one word TEST to README.md") is True
    assert _bypass_semantic_cache(
        "Is there networking, persistence, or Core Data? Point to the files."
    ) is True


def test_grep_codebase_files_mode(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "A.swift").write_text("struct LoginScreen: View {\n}\n", encoding="utf-8")
    (tmp_path / "B.swift").write_text("class Foo {}\n", encoding="utf-8")
    (tmp_path / "C.py").write_text("class View:\n    pass\n", encoding="utf-8")
    policy.init_workspace_root(tmp_path)

    out = grep_codebase.invoke(
        {
            "pattern": r"struct\s+\w+\s*:\s*View",
            "file_glob": "*.swift",
            "output_mode": "files",
        }
    )
    assert "A.swift" in out
    assert "B.swift" not in out


def test_grep_no_uiviewcontroller(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "A.swift").write_text("struct LoginScreen: View {}\n", encoding="utf-8")
    policy.init_workspace_root(tmp_path)
    out = grep_codebase.invoke({"pattern": r":\s*UIViewController", "file_glob": "*.swift"})
    assert out == "No matches."
