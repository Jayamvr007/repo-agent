# RepoAgent

Terminal **Claude Code–style** assistant with a **browser UI**: RAG over your repo, chat, plan DAG execution with approval, guardrails, and optional Redis semantic cache.

Python package: `educosys_claude`. Entry points: **`repo-agent-web`** (UI) and **`repo-agent`** (CLI).

## Features

- **RAG** — Tree-sitter chunking, ChromaDB, live index via watchdog
- **`/ask`** — LangChain agent with codebase search, MCP (GitHub + filesystem), skills
- **`/plan`** — LLM planner → **Approve / Modify / Reject** → SQLite task DAG → sub-agents → LLM judge
- **Guardrails** — Workspace sandbox, blocked paths (e.g. `.env`), shell blocklist
- **HITL** — Tool approval on risky `/ask` tools (`approve_tools`); plan runs after plan approval without per-tool prompts by default
- **Semantic cache** — Redis + embeddings for repeated `/ask` (optional)
- **Sessions** — SQLite checkpointer; summarization middleware for long chats

## Requirements

- Python **3.12** (3.13 not supported for `tree-sitter-languages`)
- [Poetry](https://python-poetry.org/)
- **OpenAI API key** (default config)
- **Redis** (only if `semantic_cache.enabled: true` in `educosys_claude/config.yaml`)

## Setup

```bash
cd capstone_project
cp .env.example .env
# Edit .env with OPENAI_API_KEY

poetry install
# or: python3.12 -m venv .venv && source .venv/bin/activate && poetry install
```

Optional Redis (macOS):

```bash
brew install redis
brew services start redis
```

## Run

Analyze **your project directory** by running from that folder (or set `EDUCOSYS_WORKDIR`):

```bash
cd /path/to/your/repo
/path/to/capstone_project/.venv/bin/repo-agent
```

Do **not** rely on `poetry -C capstone run` if you need files written into your target repo — the process cwd must be the project under analysis.

Startup should show:

- `Workspace: /path/to/your/repo`
- `Tool approval (HITL): on/off`
- `Semantic cache: enabled/disabled`

## Commands

| Command | Description |
|---------|-------------|
| `/ask <question>` | RAG + agent Q&A |
| `/plan <goal>` | Plan → HITL → execute tasks |
| `/task_status` | Task progress |
| `/skip_task <id>` | Skip a pending plan task |
| `/reindex` | Rebuild vector index |
| `/new_session`, `/switch <id>`, `/session` | Chat sessions |
| `/show_index` | List indexed chunks |
| `/exit` | Quit |

New plan after a completed one: remove `.educosys/tasks.db` in the workspace or use a fresh folder.

## Config

Edit [`educosys_claude/config.yaml`](educosys_claude/config.yaml):

- `guardrails.approve_tools` — HITL for `/ask` mutating tools
- `guardrails.approve_tools_in_plan` — extra HITL during `/plan` (default `false`)
- `semantic_cache.enabled` — Redis cache for `/ask`

Project rules: add `AGENTS.md` or `CLAUDE.md` in the workspace root (or `.educosys/AGENTS.md`).

Example skill: copy `educosys_claude/skills/examples/write_tests` → `.educosys/skills/` in your workspace.

## Web UI (recommended)

```bash
cp .env.example .env
poetry install
export EDUCOSYS_WORKDIR="$(pwd)"   # or path to repo you analyze
poetry run repo-agent-web
```

Open **http://127.0.0.1:8000** — Chat, Plan (approve & run), Tasks, and tool-approval prompts in the browser.

Optional: set `REPO_AGENT_API_KEY` in `.env` and paste the same key when the UI asks.

## Terminal CLI

```bash
poetry run repo-agent
```

## Docker (web UI on port 8000)

```bash
cp .env.example .env
mkdir -p workspace
docker compose up -d --build
```

Browse **http://localhost:8000**. For terminal mode: `REPO_AGENT_MODE=cli docker compose run --rm -it repo-agent`.

**AWS (EC2 + ECR):** [docs/DEPLOY-AWS.md](docs/DEPLOY-AWS.md)

## Tests

```bash
poetry run pytest tests/ -q
```

## License

Capstone / portfolio project — add a license if you publish publicly.
