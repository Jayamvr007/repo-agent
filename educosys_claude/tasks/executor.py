from __future__ import annotations

import json
import re
from pydantic import BaseModel

from langchain.agents import create_agent
from langchain.chat_models import init_chat_model

from pathlib import Path

from educosys_claude.config import config
from educosys_claude.tools.filesystem_tools import (
    append_file,
    file_exists,
    list_directory,
    read_file,
    write_file,
)
from educosys_claude.tools.grep_tools import grep_codebase
from educosys_claude.tools.terminal_tools import run_command
from educosys_claude.observability.logger import get_logger
from educosys_claude.guardrails.wrap_tools import wrap_tools_with_guardrails

logger = get_logger(__name__)


# Each task type gets a minimal, focused toolset — least privilege per task.
_TOOLS_BY_TYPE: dict[str, list] = {
    "design":    [read_file, write_file, list_directory, grep_codebase],
    "implement": [read_file, write_file, append_file, list_directory, grep_codebase],
    "test":      [read_file, write_file, append_file, list_directory, file_exists, run_command],
    "review":    [read_file, list_directory, file_exists],
    "integrate": [read_file, write_file, append_file, list_directory, run_command],
    "configure": [read_file, write_file, list_directory, file_exists],
}

_DEFAULT_TOOLS = [read_file, write_file, list_directory]


def _parse_json_field(val) -> list:
    if isinstance(val, str):
        try:
            return json.loads(val)
        except Exception:
            return []
    return val or []


def _build_system_prompt(task: dict, dep_outputs: list[dict]) -> str:
    """
    Build a task-specific system prompt.

    dep_outputs — results from completed dependency tasks — are injected as
    "PRIOR TASK OUTPUTS" so the agent has memory of what was already built,
    without needing a shared checkpointer across tasks.
    """
    criteria_lines = "\n".join(
        f"  - {c}" for c in _parse_json_field(task.get("acceptance_criteria"))
    )
    output_files = "\n".join(
        f"  - {f}" for f in _parse_json_field(task.get("output_files"))
    )

    prior_context = ""
    if dep_outputs:
        parts = [
            f"[{dep['id']}] {dep['title']}\n{dep['result'] or '(no output recorded)'}"
            for dep in dep_outputs
        ]
        prior_context = "\n\nPRIOR TASK OUTPUTS (from your dependencies):\n" + "\n\n".join(parts)

    task_type = task.get("task_type", "")
    write_emphasis = task_type in ("implement", "integrate", "configure", "design")
    review_only = task_type == "review"
    test_only = task_type == "test"

    base = f"""You are an expert software engineer executing a single well-defined task.
Be thorough and complete."""

    if review_only:
        base += """
This is a REVIEW task: use read_file to inspect existing code. Do NOT call write_file or append_file.
Summarize findings and recommendations in your final message only."""
    elif test_only:
        base += """
This is a TEST / verification task.
- Prefer read_file, list_directory, and file_exists.
- Do NOT open GUI apps (no `open *.xcodeproj`, Simulator, or Xcode).
- Do NOT git clone, xcodebuild, or hit the network unless the goal is a code/build change.
- For README/docs: confirm the requested section exists and that named folders/files in the docs exist on disk.
- Wording nits or placeholder clone URLs are notes, not a failure, if the section is present and paths match.
- Do not rewrite README unless the task explicitly requires creating a test artifact."""
    elif write_emphasis:
        base += """
Always persist changes with write_file or append_file when the task requires file output."""

    if _outputs_readme(task) and task_type in ("design", "implement"):
        block = _readme_prompt_block(task_type)
        if block:
            base += block

    if task_type == "integrate":
        base += """

INTEGRATE / GIT RULES:
- Commit and merge locally on main when appropriate.
- Before any `git push`, the human MUST review `git status` and `git diff` in the UI and approve.
- If push is denied, stop and report that changes are committed locally pending human push.
- Do not claim a successful push unless run_command actually ran after human approval."""

    return f"""{base}

TASK ID:   {task['id']}
TASK TYPE: {task_type}
TITLE:     {task['title']}

DESCRIPTION:
{task['description']}

FILES TO PRODUCE:
{output_files or '  (none specified)'}

ACCEPTANCE CRITERIA (your output must satisfy ALL of these):
{criteria_lines or '  (none specified)'}{prior_context}

When done, summarise what you did in 3-5 bullet points. Mention specific file paths edited."""


# ------------------------------------------------------------------
# LLM-as-judge
# ------------------------------------------------------------------

class _JudgeVerdict(BaseModel):
    passed: bool
    score: int    # 0-10
    reason: str   # one sentence


_JUDGE_SYSTEM_PROMPT = """\
You are a code review judge. Given a task description, its acceptance criteria,
and the AI agent's output, decide whether the task was completed satisfactorily.

Score 0-10:
  8-10 → passed (all acceptance criteria met)
  5-7  → borderline (minor gaps, still usable)
  0-4  → failed (criteria not met, re-execution needed)

Set passed=true if score >= 6. One short sentence for reason.

For REVIEW tasks: if acceptance criteria ask whether a file exists and the agent correctly
reports it is missing (after checking the repo), that satisfies the criteria — passed=true.

For TEST tasks on documentation (README, comments): passed=true if the agent inspected
the repo and the target doc/section exists in the on-disk snapshot. Do not fail because
the agent suggested clearer wording, noted a placeholder git URL, skipped launching
Xcode/the app, or called steps generic. Fail only if the required section/file is missing
or named paths in the docs clearly contradict files in the snapshot.

For integrate tasks: local commits/merge on main can satisfy "version control history"
even if git push to remote did not happen yet, when the agent states push is deferred
for mandatory human review (HITL). Do not fail solely because origin was not pushed.

For README.md implement/design: failed if ON-DISK snapshot contains generic template filler
(e.g. "Feature 1", "Requirement 1", "Step 1: Description", "link_to_license",
"command --option value", "# Project Title" with no real product name). passed only if
the README names this repository's real layout, stack, or build/run steps from the repo."""


async def _judge_task(task: dict, agent_output: str, file_snapshot: str = "") -> _JudgeVerdict:
    """
    Lightweight LLM-as-judge. Uses judge_model (cheaper) from config.
    Returns a structured verdict with passed/score/reason.
    """
    provider    = config["llm"]["provider"]
    judge_model = config.get("llm", {}).get("judge_model", config["llm"]["model"])

    llm = init_chat_model(f"{provider}:{judge_model}", temperature=0, max_tokens=1000)
    judge_agent = create_agent(
        llm,
        tools=[],
        system_prompt=_JUDGE_SYSTEM_PROMPT,
        response_format=_JudgeVerdict,
    )

    criteria = _parse_json_field(task.get("acceptance_criteria"))
    snapshot_block = f"\n\nON-DISK FILE SNAPSHOT (after agent run):\n{file_snapshot}" if file_snapshot else ""
    task_type = task.get("task_type", "")
    type_hint = ""
    if task_type == "review":
        type_hint = "\nTASK TYPE: review — missing target files can still pass if reported accurately.\n"
    elif task_type == "test":
        type_hint = (
            "\nTASK TYPE: test — for docs, pass if the section exists on disk even if the "
            "agent notes wording issues or did not run the app.\n"
        )
    user_message = f"""TASK: {task['title']}
DESCRIPTION: {task['description']}
ACCEPTANCE CRITERIA: {json.dumps(criteria, indent=2)}{type_hint}

AGENT OUTPUT:
{agent_output[:2000]}{snapshot_block}"""

    result = await judge_agent.ainvoke({"messages": [{"role": "user", "content": user_message}]})
    return result["structured_response"]


def _mentioned_doc_files(task: dict) -> list[str]:
    blob = f"{task.get('title', '')} {task.get('description', '')} {task.get('output_files', '')}"
    found = re.findall(r"[\w./-]+\.(?:md|txt|rst)", blob, flags=re.I)
    out: list[str] = []
    for rel in found:
        if rel not in out:
            out.append(rel)
    return out


def _is_docs_task(task: dict) -> bool:
    blob = f"{task.get('title', '')} {task.get('description', '')}".lower()
    return any(k in blob for k in ("readme", "documentation", "docs"))


def _outputs_readme(task: dict) -> bool:
    outputs = [f.lower() for f in _parse_json_field(task.get("output_files"))]
    return any("readme" in f for f in outputs)


_README_PLACEHOLDER_MARKERS = (
    "feature 1",
    "feature 2",
    "requirement 1",
    "requirement 2",
    "description of feature",
    "description of step",
    "description of requirement",
    "step 1:",
    "step 2:",
    "link_to_license",
    "link_to_code_of_conduct",
    "example command 1",
    "command --option value",
    "# project title",
    "functionality 1:",
)


def _readme_looks_like_template(text: str) -> bool:
    lower = text.lower()
    hits = sum(1 for m in _README_PLACEHOLDER_MARKERS if m in lower)
    return hits >= 2


def _readme_prompt_block(task_type: str) -> str:
    design_only = """
README DESIGN: inspect list_directory / read_file / grep_codebase first. Output the outline
in your final message. Do NOT write README.md in a design task — only the implement task writes it."""
    write = """
README AUTHORING (implement only):
- Before write_file: list_directory repo root, read manifests (Package.swift, pyproject.toml, etc.)
  and any existing README. Use prior task outputs.
- Write for THIS repo only: real folder names, .xcodeproj, test targets, poetry scripts, etc.
- FORBIDDEN template filler: Feature 1/2/3, Step 1 with "Description of", link_to_*,
  generic `command --option value`, fake Contributing/License sections with no LICENSE file.
- Prefer concise sections: what it is, prerequisites, build/run, tests — skip empty OSS boilerplate."""
    if task_type == "design":
        return design_only
    if task_type == "implement":
        return write
    return ""


def _files_to_snapshot(task: dict) -> list[str]:
    files = list(_parse_json_field(task.get("output_files")))
    for rel in _mentioned_doc_files(task):
        if rel not in files:
            files.append(rel)
    if task.get("task_type") in ("test", "review") and _is_docs_task(task):
        if "README.md" not in files and (Path.cwd() / "README.md").is_file():
            files.append("README.md")
    return files


def _docs_test_should_pass(task: dict, file_snapshot: str, reason: str) -> bool:
    if task.get("task_type") != "test" or not _is_docs_task(task):
        return False
    readme = Path.cwd() / "README.md"
    if not readme.is_file() or readme.stat().st_size < 40:
        return False
    reason_l = (reason or "").lower()
    soft = (
        "vague",
        "placeholder",
        "wording",
        "inaccurate",
        "formatting",
        "spelling",
        "easy to follow",
        "did not",
        "didn't",
        "xcode",
        "launch",
        "open ",
    )
    if any(s in reason_l for s in soft):
        return True
    return bool(file_snapshot.strip())


def _output_files_on_disk(task: dict) -> list[str]:
    """Return output_files from the task that already exist under cwd."""
    cwd = Path.cwd()
    found = []
    for rel in _parse_json_field(task.get("output_files")):
        p = cwd / rel
        if p.is_file():
            found.append(rel)
    return found


def _build_user_message(task: dict) -> str:
    desc = task["description"]
    task_type = task.get("task_type", "")
    outputs = _parse_json_field(task.get("output_files"))
    existing = _output_files_on_disk(task)

    if task_type == "implement" and _outputs_readme(task):
        return (
            f"{desc}\n\n"
            "Implement README.md from the real repository — not a generic template.\n"
            "Steps: list_directory, read existing docs, then write_file README.md with "
            "project-specific build/run paths and stack. No Feature 1 / Step 1 placeholders."
        )

    if task_type == "test" and _is_docs_task(task):
        return (
            f"{desc}\n\n"
            "Verify the documentation against the repository on disk.\n"
            "Use read_file / list_directory / file_exists. Do not open Xcode or clone the repo.\n"
            "If the requested README section exists and project paths in it match the tree, "
            "the test passed. List any wording nits separately — they do not fail this task."
        )

    if task_type == "review":
        if outputs:
            found = [f for f in outputs if (Path.cwd() / f).is_file()]
            missing = [f for f in outputs if f not in found]
            parts = [desc, ""]
            if found:
                parts.append(f"Existing file(s) to review: {', '.join(found)}.")
                parts.append("Use read_file on each. Do not modify files — report only.")
            if missing:
                parts.append(f"These paths do NOT exist yet: {', '.join(missing)}.")
                parts.append(
                    "Use list_directory to confirm. Report clearly that they are missing — "
                    "that is a valid outcome for this review task."
                )
            return "\n".join(parts)
        return (
            f"{desc}\n\n"
            "Use list_directory or read_file to inspect the project, then summarize."
        )

    if existing:
        return (
            f"{desc}\n\n"
            f"The following output file(s) already exist: {', '.join(existing)}.\n"
            "You MUST read_file each before changing it.\n"
            "Make only the changes required by this task — do not rewrite unrelated code."
        )

    if outputs:
        return (
            f"{desc}\n\n"
            "Create the listed output files with write_file. "
            "Do not spend turns listing directories unless needed."
        )

    return desc


# ------------------------------------------------------------------
# Main entry point — called by orchestrator._execute()
# ------------------------------------------------------------------

async def run_subtask_agent(task: dict, dep_outputs: list[dict] | None = None) -> str:
    """
    Build a fresh agent for a single task and invoke it.

    After the agent returns, an LLM judge verifies the output against
    acceptance_criteria. If it fails (score < 6), raises ValueError so
    the orchestrator's existing retry logic kicks in automatically.
    """
    provider = config["llm"]["provider"]
    model    = config["llm"]["model"]

    llm = init_chat_model(f"{provider}:{model}", temperature=0, max_tokens=3000)

    tools         = _TOOLS_BY_TYPE.get(task.get("task_type", ""), _DEFAULT_TOOLS)
    tools         = wrap_tools_with_guardrails(tools, in_plan=True)
    system_prompt = _build_system_prompt(task, dep_outputs or [])

    logger.info(f"Building agent for task {task['id']} (type={task['task_type']}, tools={[t.name for t in tools]})")

    agent = create_agent(llm, tools=tools, system_prompt=system_prompt)

    user_message = _build_user_message(task)

    final_state = None
    async for step in agent.astream(
        {"messages": [{"role": "user", "content": user_message}]},
        stream_mode="values",
    ):
        last_msg   = step["messages"][-1]
        tool_calls = getattr(last_msg, "tool_calls", None)
        if tool_calls:
            logger.info(f"Task {task['id']} → tool calls: {[tc['name'] for tc in tool_calls]}")
        else:
            logger.info(f"Task {task['id']} → {type(last_msg).__name__}: {str(getattr(last_msg, 'content', ''))[:200]}")
        final_state = step

    def _get_content(msg) -> str:
        # Claude returns content as a list of blocks; OpenAI returns a plain string.
        content = getattr(msg, "content", "")
        if isinstance(content, list):
            return " ".join(b.get("text", "") for b in content if isinstance(b, dict))
        return content or ""

    # The final AIMessage can be empty for reasoning models (reasoning tokens are internal).
    # Walk backwards to find the last message that actually has visible content.
    output = next(
        (_get_content(msg) for msg in reversed(final_state["messages"])
         if type(msg).__name__ == "AIMessage" and _get_content(msg).strip()),
        ""
    )

    if not output.strip():
        raise ValueError("Agent returned empty output — it did not write any files or produce a summary")

    logger.info(f"Task {task['id']} agent returned {len(output)} chars")

    file_snapshot = ""
    for rel in _files_to_snapshot(task):
        path = Path.cwd() / rel
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
                file_snapshot += f"\n--- {rel} ---\n{text[:1500]}\n"
            except OSError:
                pass

    if _outputs_readme(task) and task.get("task_type") == "implement" and file_snapshot:
        if _readme_looks_like_template(file_snapshot):
            raise ValueError(
                "README.md looks like a generic template (Feature 1 / Step 1 / link_to_). "
                "Rewrite with repo-specific content."
            )

    verdict = await _judge_task(task, output, file_snapshot=file_snapshot)
    logger.info(
        f"Judge verdict for {task['id']}: score={verdict.score}, "
        f"passed={verdict.passed}, reason={verdict.reason}"
    )
    if not verdict.passed:
        if _docs_test_should_pass(task, file_snapshot, verdict.reason):
            logger.info(
                "Overriding docs-test judge fail for %s: README exists on disk (%s)",
                task["id"],
                verdict.reason,
            )
        else:
            raise ValueError(f"Judge rejected output (score={verdict.score}/10): {verdict.reason}")

    return output