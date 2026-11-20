from langchain.agents import create_agent

from educosys_claude.llm.factory import get_llm
from educosys_claude.agent.tools import grep_codebase, search_codebase
from educosys_claude.observability.logger import get_logger
from educosys_claude.tools.filesystem_tools import file_exists, list_directory, read_file
from educosys_claude.tools.terminal_tools import run_command, run_in_directory
from educosys_claude.mcp.educosys_mcp_client import get_educosys_mcp_tools
from educosys_claude.skills.skill_tools import load_skill, build_skills_prompt
from educosys_claude.memory.short_term import get_summarization_middleware
from educosys_claude.guardrails.policy import filter_mcp_tools, get_workspace_root, mcp_enabled
from educosys_claude.guardrails.wrap_tools import wrap_tools_with_guardrails
from educosys_claude.guardrails.project_rules import load_project_rules

logger = get_logger(__name__)

SYSTEM_PROMPT = """You are a senior software engineer with deep knowledge of the codebase.

Retrieval:
- Conceptual questions: search_codebase first, then read_file for the exact file.
- Complete inventories ("every", "all", "list every file", "find all"): always grep_codebase
  with a precise regex (and file_glob like '*.swift'). Do not rely on search_codebase alone.
- If grep finds nothing for a type (e.g. UIViewController), say so. Do not substitute
  unrelated coordinators, extensions, or UIViewRepresentable unless the user asked for those.

Architecture (networking, persistence, Core Data, database):
- Never answer "no evidence" until you have run grep_codebase (output_mode files) for:
  Networking — URLSession|Alamofire|NWConnection|Service\.swift|/Services/
  Persistence — CoreData|NSPersistent|UserDefaults|@AppStorage|Keychain|FileManager.*encode
- Service-layer protocols and mocks (e.g. ProjectService, async fetch) COUNT as networking/data
  access even without URLSession. Say "mock/in-memory" when there is no real HTTP client.
- Core Data: only claim it exists if grep finds CoreData/NSPersistent; otherwise say "none".
- List concrete workspace-relative file paths under each category. Do not list UI screens as
  persistence unless they contain save/load code.

Output:
- Obey the user's format strictly. "Paths only" / "file paths only" → one workspace-relative
  path per line, no numbering, no commentary.
- Cite file paths (and line numbers when useful). If the code is not in the repo, say so.
- After read_file, always reply in your final message with the requested excerpt or summary —
  never end with an empty assistant message.

Follow-ups:
- "Repeat question #N" / "same question as #N" / "word-for-word" means answer that earlier
  question again. Do not quote the question unless they asked you to quote it.

To edit files in the open workspace, use write_file or append_file — not GitHub API tools."""


async def build_agent(checkpointer):
    """Create and return a LangChain agent with persistent memory."""
    llm = get_llm()
    if mcp_enabled():
        mcp_tools = filter_mcp_tools(await get_educosys_mcp_tools())
    else:
        mcp_tools = []
        logger.info("MCP disabled in config — skipping MCP tool servers")

    skills_prompt = build_skills_prompt()
    rules_prompt = load_project_rules(get_workspace_root())
    full_prompt = SYSTEM_PROMPT + rules_prompt
    if skills_prompt:
        full_prompt = full_prompt + "\n\n" + skills_prompt

    raw_tools = [
        search_codebase,
        grep_codebase,
        read_file,
        list_directory,
        file_exists,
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
