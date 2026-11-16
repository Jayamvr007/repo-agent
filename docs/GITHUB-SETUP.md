# Connect GitHub (for RepoAgent users)

RepoAgent uses Git in three ways. Set up the pieces you need.

| Feature | What you need |
|--------|----------------|
| Clone a **private** repo from the web UI | `GITHUB_TOKEN` in `.env` |
| **Ask** mode GitHub MCP tools (issues, PRs, search) | `GITHUB_TOKEN` + Node/`npx` for MCP |
| **Plan** → commit locally → **HITL** → `git push` | Git remotes + credentials on the **server machine** (see below) |

---

## Step 1 — Create a GitHub Personal Access Token (PAT)

1. Open [GitHub → Settings → Developer settings → Personal access tokens](https://github.com/settings/tokens).
2. **Fine-grained token** (recommended) or **Classic token**.
3. Grant at least:
   - **Repository**: read (clone); **write** if the agent should push after you approve.
   - **Contents** read/write for push workflows.
4. Copy the token once (you won’t see it again).

---

## Step 2 — Add token to RepoAgent `.env`

In the project root (`capstone_project/.env`):

```env
GITHUB_TOKEN=github_pat_xxxxxxxx   # or ghp_xxxx for classic
```

Restart the web server:

```bash
poetry run repo-agent-web
```

**Used for:** cloning private repos in **Open a project → GitHub URL**, and substituting into the GitHub MCP server config.

---

## Step 3 — Git credentials for `git push` (after human review)

`GITHUB_TOKEN` in `.env` does **not** automatically authenticate `git push` from Plan tasks. The agent runs `git` in your workspace; that uses **normal Git auth** on your Mac/Docker host.

Pick **one**:

### Option A — SSH (recommended for local dev)

```bash
cd /path/to/your/repo
git remote -v
# If HTTPS, switch:
git remote set-url origin git@github.com:OWNER/REPO.git

# Ensure your SSH key is added to GitHub and loaded:
ssh -T git@github.com
```

### Option B — HTTPS + credential helper (Mac)

```bash
git config --global credential.helper osxkeychain
cd /path/to/your/repo
git push   # enter GitHub username + PAT once; macOS Keychain stores it
```

After that, Plan **Approve push** can succeed without typing a password in the browser.

### Option C — Docker / EC2

- Mount an SSH key or use a deploy key on the repo, **or**
- Set HTTPS remote and configure credentials inside the container (deploy secret / `gh auth`).

See `docs/DEPLOY-AWS.md` for production notes.

---

## Step 4 — Tell users in the product (checklist)

When onboarding someone to RepoAgent, ask them to confirm:

1. [ ] `OPENAI_API_KEY` is set in `.env`
2. [ ] **Optional:** `GITHUB_TOKEN` if they use private clones or GitHub MCP
3. [ ] Open project: **local repo** or **GitHub URL**
4. [ ] For Plan + push: `git remote` points to their GitHub repo
5. [ ] SSH or HTTPS credentials tested with `git fetch` / `git push` on the **same machine** that runs RepoAgent
6. [ ] They know **Approvals** modal will appear for file writes and **Review changes before push** before any `git push`

---

## Step 5 — Quick test

```bash
# Token for clone/MCP
grep GITHUB_TOKEN .env

# Push auth (in the opened workspace)
cd /path/to/workspace
git status -sb
git push --dry-run origin HEAD
```

In the UI: small Plan goal → approve writes → when integrate runs, approve the **Review changes before push** modal → approve **run_command** if prompted → verify on GitHub.

---

## Troubleshooting

| Symptom | Fix |
|--------|-----|
| Public clone works, private fails | Set `GITHUB_TOKEN` in `.env`, restart server |
| Push fails after HITL approve | Fix `git push --dry-run` on host; use SSH or stored PAT |
| MCP GitHub tools missing | Install Node; check `educosys_mcp_servers.json` and token |
| `integrate` task failed, README OK | Often push/judge only; pull latest code with updated judge + HITL push rules |