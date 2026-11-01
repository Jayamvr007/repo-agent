from langchain.agents import create_agent

from educosys_claude.llm.factory import get_llm
from educosys_claude.agent.tools import search_codebase
from educosys_claude.observability.logger import get_logger
from educosys_claude.tools.terminal_tools import run_command, run_in_directory
from educosys_claude.mcp.educosys_mcp_client import get_educosys_mcp_tools
from educosys_claude.skills.skill_tools import load_skill, build_skills_prompt
from educosys_claude.memory.short_term import get_summarization_middleware
from educosys_claude.guardrails.policy import filter_mcp_tools, get_workspace_root
from educosys_claude.guardrails.wrap_tools import wrap_tools_with_guardrails
from educosys_claude.guardrails.project_rules import load_project_rules

logger = get_logger(__name__)

SYSTEM_PROMPT = """You are a senior software engineer with deep knowledge of the codebase.
Always use the search_codebase tool before answering any question.
Reference specific file names, function names and line numbers in your answers.
If you cannot find the answer in the codebase, say so explicitly."""


async def build_agent(checkpointer):
    """Create and return a LangChain agent with persistent memory."""
    llm = get_llm()
    mcp_tools = filter_mcp_tools(await get_educosys_mcp_tools())

    skills_prompt = build_skills_prompt()
    rules_prompt = load_project_rules(get_workspace_root())
    full_prompt = SYSTEM_PROMPT + rules_prompt
    if skills_prompt:
        full_prompt = full_prompt + "\n\n" + skills_prompt

    raw_tools = [
        search_codebase,
        load_skill,
        run_command,
        run_in_directory,
        *mcp_tools,
    ]
    tools = wrap_tools_with_guardrails(raw_tools, in_plan=False)

    return create_agent(
        llm,
        tools=tools,
        system_prompt=full_prompt,
        checkpointer=checkpointer,
        middleware=[get_summarization_middleware()],
    )
