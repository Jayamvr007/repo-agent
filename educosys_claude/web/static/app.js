const API_HEADERS = { "Content-Type": "application/json" };

let sessionId = null;
let currentPlan = null;
let planGoal = "";
let currentApprovalId = null;
let chatMode = "ask";
let healthSynced = false;
let workspaceConnected = false;
let chatInFlight = false;

function apiKey() {
  return (localStorage.getItem("repo_agent_api_key") || "").trim();
}

function askApiKey() {
  const k = prompt("Enter API key (same value as REPO_AGENT_API_KEY on the server):");
  if (!k || !k.trim()) return false;
  localStorage.setItem("repo_agent_api_key", k.trim());
  return true;
}

async function api(path, options = {}, retried = false) {
  const headers = { ...API_HEADERS, ...(options.headers || {}) };
  const key = apiKey();
  if (key) headers["X-API-Key"] = key;
  const res = await fetch(path, { ...options, headers });
  if (res.status === 403 && !retried && askApiKey()) {
    return api(path, options, true);
  }
  if (!res.ok) {
    let detail = await res.text();
    try {
      detail = JSON.parse(detail).detail || detail;
    } catch {
      /* plain text */
    }
    throw new Error(detail || res.statusText);
  }
  return res.json();
}

function setComposerEnabled(enabled) {
  if (chatInFlight) return;
  document.getElementById("composerInput").disabled = !enabled;
  document.getElementById("composerSend").disabled = !enabled;
}

function showProjectModal(show) {
  const modal = document.getElementById("projectModal");
  modal.classList.toggle("hidden", !show);
  const dismiss = document.getElementById("btnDismissProjectModal");
  if (dismiss) dismiss.classList.toggle("hidden", !show || !workspaceConnected);
  if (show) loadLocalRepos();
}

function updateProjectChrome(name, connected) {
  workspaceConnected = connected;
  document.getElementById("projectName").textContent = connected ? name || "Connected" : "Not connected";
  document.getElementById("btnChangeProject").classList.toggle("hidden", !connected);
  setComposerEnabled(connected);
  showProjectModal(!connected);
}

async function loadWorkspace() {
  try {
    const ws = await api("/api/workspace");
    if (ws.session_id) sessionId = ws.session_id;
    return ws;
  } catch {
    return null;
  }
}

async function restoreChatHistory() {
  if (!workspaceConnected) return;
  try {
    const data = await api("/api/chat/history");
    if (data.session_id) sessionId = data.session_id;
    const rows = data.messages || [];
    if (!rows.length) return;
    const log = document.getElementById("chatLog");
    log.innerHTML = "";
    for (const row of rows) {
      appendMessage(row.role === "user" ? "user" : "bot", row.content);
    }
  } catch {
    /* no history yet */
  }
}

async function bootApp() {
  try {
    const h = await api("/api/health");
    if (h.api_key_required && !apiKey()) {
      askApiKey();
    }
    document.getElementById("modelPill").textContent = h.llm_model || "model";

    const ws = await loadWorkspace();
    const name = h.workspace_name || ws?.name;
    const connected = Boolean(h.workspace_connected && h.session_id);

    const serverBtn = document.getElementById("btnOpenServer");
    const showServer = Boolean(h.server_workspace_available);
    serverBtn.classList.toggle("hidden", !showServer);
    const pickHint = document.getElementById("localPickHint");
    const pickLabel = document.getElementById("localPickLabel");
    if (showServer) {
      document.getElementById("projectModalHint").textContent =
        "Fastest: click Use server workspace (your Docker-mounted folder).";
      if (pickLabel) {
        pickLabel.textContent = "Git repo inside Docker (/workspace)";
      }
      if (pickHint) {
        pickHint.textContent =
          "Not your Mac Downloads folder — only what is mounted into the container (capstone_project/workspace).";
      }
    } else {
      document.getElementById("projectModalHint").textContent =
        "Clone a public GitHub repo, or pick a local git repo below.";
      if (pickLabel) pickLabel.textContent = "Local repository on this machine";
      if (pickHint) {
        pickHint.textContent =
          "Shows git repos under your home folders or REPO_AGENT_LOCAL_ROOTS.";
      }
    }
    const ghStatus = document.getElementById("githubTokenStatus");
    if (ghStatus) {
      ghStatus.textContent = h.github_token_configured
        ? "GitHub token: configured (private clone + MCP)."
        : "GitHub token: not set — add GITHUB_TOKEN to .env for private repos.";
    }
    if (h.local_pick_enabled) {
      loadLocalRepos();
    }

    if (connected) {
      sessionId = h.session_id;
      healthSynced = true;
      updateProjectChrome(name, true);
      await restoreChatHistory();
    } else if (name) {
      document.getElementById("projectName").textContent = name;
      workspaceConnected = false;
      setComposerEnabled(false);
      showProjectModal(false);
    } else {
      updateProjectChrome(null, false);
    }
  } catch {
    document.getElementById("modelPill").textContent = "offline";
    updateProjectChrome(null, false);
  }
}

function setOpenBusy(busy, message = "") {
  const status = document.getElementById("openProjectStatus");
  const ids = ["btnCloneGit", "btnOpenLocal", "btnOpenServer"];
  ids.forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.disabled = busy;
  });
  if (message) {
    status.textContent = message;
    status.classList.remove("hidden");
  } else if (!busy) {
    status.textContent = "";
    status.classList.add("hidden");
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function applyWorkspaceReady(data) {
  const ws = data.workspace || {};
  sessionId = data.session_id;
  healthSynced = true;
  updateProjectChrome(ws.name, true);
  document.getElementById("chatLog").innerHTML = `
      <div class="welcome">
        <p>Project <strong>${ws.name || ""}</strong> is ready. Ask or Plan below.</p>
      </div>`;
}

async function pollWorkspaceOpen() {
  setOpenBusy(true, "Opening project… indexing can take 1–3 minutes.");
  for (let i = 0; i < 240; i += 1) {
    await sleep(1500);
    const s = await api("/api/workspace/open/status");
    if (s.status === "error") {
      throw new Error(s.error || "Could not open project");
    }
    if (s.status === "opening") {
      const phase = s.phase === "indexing" ? "Indexing codebase…" : "Starting…";
      setOpenBusy(true, `${phase} (please wait)`);
      continue;
    }
    if (s.status === "ready") {
      applyWorkspaceReady(s);
      await refreshHealth();
      setOpenBusy(false);
      return;
    }
  }
  throw new Error("Timed out while opening project. Check server logs.");
}

async function openWorkspace(payload) {
  setOpenBusy(true, "Connecting…");
  try {
    const data = await api("/api/workspace/open", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (data.status === "opening") {
      await pollWorkspaceOpen();
      return;
    }
    if (data.status === "ok") {
      applyWorkspaceReady(data);
      await refreshHealth();
      setOpenBusy(false);
      return;
    }
    throw new Error("Unexpected response while opening project");
  } catch (err) {
    setOpenBusy(false);
    throw err;
  }
}

function setChatBusy(busy) {
  chatInFlight = busy;
  const composer = document.getElementById("composer");
  const send = document.getElementById("composerSend");
  const input = document.getElementById("composerInput");
  composer?.classList.toggle("busy", busy);
  if (send) send.disabled = busy || !workspaceConnected;
  if (input) input.disabled = busy ? true : !workspaceConnected;
}

function appendMessage(role, text, extra = "") {
  const log = document.getElementById("chatLog");
  const welcome = log.querySelector(".welcome");
  if (welcome) welcome.remove();

  const div = document.createElement("div");
  div.className = `bubble ${role}`;
  if (extra) {
    const tag = document.createElement("div");
    tag.className = "tag";
    tag.textContent = extra;
    div.appendChild(tag);
  }
  const body = document.createElement("div");
  body.textContent = text;
  div.appendChild(body);
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function appendThinkingBubble(initialStatus = "Thinking…") {
  const log = document.getElementById("chatLog");
  const welcome = log.querySelector(".welcome");
  if (welcome) welcome.remove();

  const div = document.createElement("div");
  div.className = "bubble bot thinking";
  const status = document.createElement("div");
  status.className = "thinking-status";
  status.textContent = initialStatus;
  const body = document.createElement("div");
  body.className = "thinking-body";
  const dots = document.createElement("span");
  dots.className = "typing-dots";
  dots.innerHTML = "<span></span><span></span><span></span>";
  div.appendChild(status);
  div.appendChild(body);
  body.appendChild(dots);
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;

  return {
    el: div,
    setStatus(message) {
      status.textContent = message;
      log.scrollTop = log.scrollHeight;
    },
    appendDelta(text) {
      if (dots.parentElement) dots.remove();
      body.classList.add("has-text");
      body.textContent += text;
      log.scrollTop = log.scrollHeight;
    },
    finalize(answer, extra = "") {
      div.classList.remove("thinking");
      status.remove();
      if (extra) {
        const tag = document.createElement("div");
        tag.className = "tag";
        tag.textContent = extra;
        div.insertBefore(tag, body);
      }
      body.textContent = answer;
      body.classList.add("has-text");
      log.scrollTop = log.scrollHeight;
    },
    fail(message) {
      div.classList.remove("thinking");
      status.remove();
      body.textContent = `Error: ${message}`;
      body.classList.add("has-text");
    },
  };
}

async function chatAskStream(message) {
  const thinking = appendThinkingBubble();
  try {
    const headers = { ...API_HEADERS, "Content-Type": "application/json" };
    const key = apiKey();
    if (key) headers["X-API-Key"] = key;

    let full = "";

    let res = await fetch("/api/chat/stream", {
      method: "POST",
      headers,
      body: JSON.stringify({ message, session_id: sessionId }),
    });
    if (res.status === 403 && askApiKey()) {
      headers["X-API-Key"] = apiKey();
      res = await fetch("/api/chat/stream", {
        method: "POST",
        headers,
        body: JSON.stringify({ message, session_id: sessionId }),
      });
    }
    if (!res.ok) {
      let detail = await res.text();
      try {
        detail = JSON.parse(detail).detail || detail;
      } catch {
        /* plain */
      }
      throw new Error(detail || res.statusText);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const chunks = buf.split("\n\n");
      buf = chunks.pop() || "";
      for (const chunk of chunks) {
        const dataLine = chunk.split("\n").find((l) => l.startsWith("data: "));
        if (!dataLine) continue;
        const evt = JSON.parse(dataLine.slice(6));
        if (evt.type === "status" && evt.message) {
          thinking.setStatus(evt.message);
        }
        if (evt.type === "delta" && evt.text) {
          full += evt.text;
          thinking.appendDelta(evt.text);
        }
        if (evt.type === "session" && evt.session_id) {
          sessionId = evt.session_id;
        }
        if (evt.type === "error") {
          throw new Error(evt.message || "Chat failed");
        }
        if (evt.type === "done") {
          if (evt.session_id) sessionId = evt.session_id;
          full = evt.answer || full;
          thinking.finalize(full, evt.from_cache ? "⚡ cache hit" : "");
        }
      }
    }
    if (!full) {
      throw new Error("Empty response from server");
    }
  } catch (err) {
    thinking.fail(err.message);
    throw err;
  }
}

function setMode(mode) {
  chatMode = mode;
  document.querySelectorAll(".mode-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });
  const input = document.getElementById("composerInput");
  const planActions = document.getElementById("planActions");
  if (mode === "ask") {
    input.placeholder = "Ask about this codebase…";
    planActions.classList.add("hidden");
  } else {
    input.placeholder = "Describe what to build (feature, refactor, tests…)…";
    planActions.classList.remove("hidden");
  }
}

async function loadLocalRepos() {
  const block = document.getElementById("localPickBlock");
  const select = document.getElementById("localRepoSelect");
  const divider = document.getElementById("localServerDivider");
  try {
    const data = await api("/api/workspace/local/repos");
    if (!data.enabled || !data.repos?.length) {
      block.classList.add("hidden");
      divider?.classList.add("hidden");
      return;
    }
    block.classList.remove("hidden");
    divider?.classList.remove("hidden");
    select.innerHTML = data.repos
      .map((r) => {
        const hint = r.path_hint ? ` — ${r.path_hint}` : "";
        const label = `${r.name}${hint}`.replace(/</g, "");
        return `<option value="">${label}</option>`;
      })
      .join("");
    select.querySelectorAll("option").forEach((opt, i) => {
      opt.value = data.repos[i].id;
      opt.textContent = `${data.repos[i].name}${data.repos[i].path_hint ? ` — ${data.repos[i].path_hint}` : ""}`;
    });
  } catch {
    block.classList.add("hidden");
    divider?.classList.add("hidden");
    select.innerHTML = '<option value="">Could not list local repos</option>';
  }
}

async function refreshHealth() {
  try {
    const h = await api("/api/health");
    if (h.api_key_required && !apiKey()) {
      askApiKey();
    }
    document.getElementById("modelPill").textContent = h.llm_model || "model";

    const connected = Boolean(h.workspace_connected);
    if (connected) {
      updateProjectChrome(h.workspace_name, true);
      if (!healthSynced && h.session_id) {
        sessionId = h.session_id;
        healthSynced = true;
      }
    } else if (!workspaceConnected) {
      updateProjectChrome(h.workspace_name, false);
    }

    const serverBtn = document.getElementById("btnOpenServer");
    const showServer = Boolean(h.server_workspace_available);
    serverBtn.classList.toggle("hidden", !showServer);
    const pickHint = document.getElementById("localPickHint");
    const pickLabel = document.getElementById("localPickLabel");
    if (showServer) {
      document.getElementById("projectModalHint").textContent =
        "Fastest: click Use server workspace (your Docker-mounted folder).";
      if (pickLabel) {
        pickLabel.textContent = "Git repo inside Docker (/workspace)";
      }
      if (pickHint) {
        pickHint.textContent =
          "Not your Mac Downloads folder — only what is mounted into the container (capstone_project/workspace).";
      }
    } else {
      document.getElementById("projectModalHint").textContent =
        "Clone a public GitHub repo, or pick a local git repo below.";
      if (pickLabel) pickLabel.textContent = "Local repository on this machine";
      if (pickHint) {
        pickHint.textContent =
          "Shows git repos under your home folders or REPO_AGENT_LOCAL_ROOTS.";
      }
    }
    const ghStatus = document.getElementById("githubTokenStatus");
    if (ghStatus) {
      ghStatus.textContent = h.github_token_configured
        ? "GitHub token: configured (private clone + MCP)."
        : "GitHub token: not set — add GITHUB_TOKEN to .env for private repos.";
    }
    if (h.local_pick_enabled) {
      loadLocalRepos();
    }
  } catch {
    document.getElementById("modelPill").textContent = "offline";
  }
}

async function pollApprovals() {
  if (!workspaceConnected) return;
  try {
    const { pending } = await api("/api/approvals/pending");
    const modal = document.getElementById("approvalModal");
    if (!pending.length) {
      modal.classList.add("hidden");
      currentApprovalId = null;
      return;
    }
    const p = pending[0];
    if (p.id === currentApprovalId) return;
    currentApprovalId = p.id;
    const title = document.getElementById("approvalTitle");
    const allowBtn = document.querySelector('.modal-actions button[data-approve="true"]');
    const denyBtn = document.querySelector('.modal-actions button[data-approve="false"]');
    const argsEl = document.getElementById("approvalArgs");
    const toolEl = document.getElementById("approvalTool");

    if (p.tool_name === "git_push_review") {
      title.textContent = "Review changes before push";
      toolEl.textContent = p.args?.proposed_command || "git push";
      const a = p.args || {};
      argsEl.textContent = [
        "git status -sb",
        a.git_status || "",
        "",
        "git diff --stat",
        a.git_diff_stat || "",
        "",
        "Recent commits",
        a.git_log || "",
        "",
        "git diff (excerpt)",
        a.git_diff || "",
      ].join("\n");
      if (allowBtn) allowBtn.textContent = "Approve push";
      if (denyBtn) denyBtn.textContent = "Deny push";
    } else {
      title.textContent = "Tool approval";
      toolEl.textContent = p.tool_name;
      argsEl.textContent = JSON.stringify(p.args, null, 2);
      if (allowBtn) allowBtn.textContent = "Allow";
      if (denyBtn) denyBtn.textContent = "Deny";
    }
    modal.classList.remove("hidden");
  } catch {
    /* ignore */
  }
}

document.querySelectorAll(".modal-actions button").forEach((btn) => {
  btn.addEventListener("click", async () => {
    if (!currentApprovalId) return;
    const approved = btn.dataset.approve === "true";
    const id = currentApprovalId;
    btn.disabled = true;
    try {
      await api(`/api/approvals/${id}`, {
        method: "POST",
        body: JSON.stringify({ approved }),
      });
      document.getElementById("approvalModal").classList.add("hidden");
      currentApprovalId = null;
    } catch (err) {
      alert(`Approval failed: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });
});

document.getElementById("gitOpenForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const repo_url = document.getElementById("gitRepoUrl").value.trim();
  const branch = document.getElementById("gitBranch").value.trim() || "main";
  try {
    await openWorkspace({ source: "git", repo_url, branch });
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById("btnOpenServer").addEventListener("click", async () => {
  try {
    await openWorkspace({ source: "server" });
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById("btnOpenLocal").addEventListener("click", async () => {
  const select = document.getElementById("localRepoSelect");
  const local_path = select.value;
  if (!local_path) {
    alert("Choose a repository from the list.");
    return;
  }
  try {
    await openWorkspace({ source: "local", local_path });
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById("btnChangeProject").addEventListener("click", () => {
  if (confirm("Switch project? The server will re-index the new codebase.")) {
    showProjectModal(true);
  }
});

document.getElementById("btnDismissProjectModal")?.addEventListener("click", () => {
  showProjectModal(false);
});

document.querySelectorAll(".mode-btn").forEach((btn) => {
  btn.addEventListener("click", () => setMode(btn.dataset.mode));
});

document.getElementById("composerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!workspaceConnected) {
    showProjectModal(true);
    return;
  }
  const input = document.getElementById("composerInput");
  const msg = input.value.trim();
  if (!msg) return;
  input.value = "";

  if (chatInFlight) return;

  if (chatMode === "ask") {
    appendMessage("user", msg);
    setChatBusy(true);
    try {
      await chatAskStream(msg);
    } catch {
      /* thinking bubble shows error */
    } finally {
      setChatBusy(false);
    }
    return;
  }

  planGoal = msg;
  appendMessage("user", `[Plan] ${msg}`);
  const planThinking = appendThinkingBubble("Generating plan…");
  setChatBusy(true);
  try {
    const data = await api("/api/plan/draft", {
      method: "POST",
      body: JSON.stringify({ goal: msg, extra_context: "" }),
    });
    currentPlan = data.plan;
    planThinking.finalize(formatPlanSummary(currentPlan));
    document.getElementById("btnRunPlan").disabled = false;
  } catch (err) {
    planThinking.fail(err.message);
    currentPlan = null;
    document.getElementById("btnRunPlan").disabled = true;
  } finally {
    setChatBusy(false);
  }
});

function formatPlanSummary(plan) {
  const lines = [`${plan.project_name}: ${plan.goal_summary}`, "", "Tasks:"];
  for (const t of plan.tasks || []) {
    lines.push(`• ${t.id} [${t.task_type}] ${t.title}`);
  }
  if (plan.risks?.length) {
    lines.push("", "Risks:", ...plan.risks.map((r) => `• ${r}`));
  }
  return lines.join("\n");
}

document.getElementById("btnRunPlan").addEventListener("click", async () => {
  if (!currentPlan || !planGoal) return;
  if (!confirm("Approve this plan and start execution?")) return;
  try {
    await api("/api/plan/execute", {
      method: "POST",
      body: JSON.stringify({ goal: planGoal, plan: currentPlan }),
    });
    appendMessage("bot", "Plan started. Open Tasks to watch progress.");
    openTasksDrawer();
    refreshTasks();
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById("btnResumePlan").addEventListener("click", async () => {
  try {
    await api("/api/plan/resume", { method: "POST" });
    appendMessage("bot", "Resumed latest project.");
    openTasksDrawer();
    refreshTasks();
  } catch (err) {
    alert(err.message);
  }
});

function openTasksDrawer() {
  document.getElementById("tasksDrawer").classList.remove("hidden");
  refreshTasks();
}

document.getElementById("btnTasks").addEventListener("click", openTasksDrawer);
document.getElementById("btnCloseTasks").addEventListener("click", () => {
  document.getElementById("tasksDrawer").classList.add("hidden");
});

async function refreshTasks() {
  const el = document.getElementById("taskTable");
  try {
    const data = await api("/api/tasks/status");
    if (!data.project_id) {
      el.innerHTML = '<p class="empty">No active project. Use Plan mode or archive old runs.</p>';
      return;
    }
    const rows = data.tasks
      .map(
        (t) => `
      <tr>
        <td>${t.id}</td>
        <td>${t.task_type}</td>
        <td>${t.title}</td>
        <td class="status-${t.status}">${t.status}</td>
        <td>${t.retry_count}/${t.max_retries}</td>
      </tr>`
      )
      .join("");
    const done = data.progress.completed || 0;
    const total = Object.values(data.progress).reduce((a, b) => a + b, 0);
    el.innerHTML = `
      <p class="project-id">${done}/${total} completed</p>
      <table><thead><tr>
        <th>ID</th><th>Type</th><th>Title</th><th>Status</th><th>Retries</th>
      </tr></thead><tbody>${rows}</tbody></table>`;
  } catch (err) {
    el.innerHTML = `<p>${err.message}</p>`;
  }
}

document.getElementById("btnRefreshTasks").addEventListener("click", refreshTasks);

document.getElementById("btnArchiveProject").addEventListener("click", async () => {
  try {
    await api("/api/projects/archive-latest", { method: "POST" });
    refreshTasks();
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById("btnReindex").addEventListener("click", async () => {
  try {
    await api("/api/reindex", { method: "POST" });
    appendMessage("bot", "Re-index complete.");
  } catch (e) {
    alert(e.message);
  }
});

document.getElementById("btnNewSession").addEventListener("click", async () => {
  if (!workspaceConnected) {
    showProjectModal(true);
    return;
  }
  const clearPlan = confirm(
    "Start a new chat?\n\nOK = also archive the last plan project (clears Tasks list).\nCancel = new chat only (Tasks unchanged)."
  );
  try {
    const data = await api("/api/session/new", {
      method: "POST",
      body: JSON.stringify({ clear_plan_history: clearPlan }),
    });
    sessionId = data.session_id;
    currentPlan = null;
    planGoal = "";
    document.getElementById("btnRunPlan").disabled = true;
    document.getElementById("chatLog").innerHTML = `
      <div class="welcome">
        <p>New conversation. Mode: <strong>${chatMode === "ask" ? "Ask" : "Plan"}</strong></p>
      </div>`;
    setMode("ask");
    if (clearPlan) refreshTasks();
  } catch (e) {
    alert(`New chat failed: ${e.message}`);
  }
});

setMode("ask");
bootApp();
setInterval(refreshHealth, 30000);
setInterval(pollApprovals, 800);