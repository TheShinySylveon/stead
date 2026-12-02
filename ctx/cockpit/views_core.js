// Core navigation, workspace views (Home, Tasks, Projects, Library), Markdown, and Search.
function projectName(id) {
  const p = ((state.snap && state.snap.projects) || []).find(x => x.id === id);
  return p ? p.title : (id || "—");
}
function repoName(id) {
  const r = ((state.snap && state.snap.repos) || []).find(x => x.id === id);
  return r ? r.title : (id || "—");
}
function objectTitle(type, id) {
  if (!state.snap) return id;
  const bucket = {
    project: state.snap.projects, task: state.snap.tasks, document: state.snap.documents,
    meeting: state.snap.meetings, repo: state.snap.repos, contribution: state.snap.contributions,
    actor: state.snap.actors,
  }[type] || [];
  const hit = bucket.find(x => x.id === id);
  return (hit && hit.title) || id;
}

function navBadge(id) {
  const c = state.snap.counts || {};
  const n = { home: (c.attention || 0) + (c.pending_runs || 0), tasks: c.open_tasks, inbox: c.inbox, improvements: c.improvements, factories: c.pending_runs }[id];
  return n ? `<span class="badge">${esc(n)}</span>` : "";
}
const SIMPLIFIED_VIEWS = new Set(["repos", "wiki", "inbox", "factories", "settings"]);
function visibleNavGroups(mode) {
  if (mode === "advanced") return NAV_GROUPS;
  return NAV_GROUPS.map(g => ({
    label: g.label,
    items: g.items.filter(([id]) => SIMPLIFIED_VIEWS.has(id)),
  })).filter(g => g.items.length > 0);
}
function effectiveUiMode() {
  const local = (() => { try { return localStorage.getItem("stead_ui_mode"); } catch { return ""; } })();
  if (local === "simplified" || local === "advanced") return local;
  return (state.snap && state.snap.ui_mode) || "simplified";
}
function renderNav() {
  const mode = effectiveUiMode();
  if (mode === "simplified" && !SIMPLIFIED_VIEWS.has(state.view)) {
    state.view = "repos";
    if (typeof history !== "undefined" && location.hash !== "#repos") {
      history.replaceState(null, "", "#repos");
    }
  }
  const nextMode = mode === "simplified" ? "advanced" : "simplified";
  const groups = visibleNavGroups(mode);
  document.getElementById("nav").innerHTML = groups.map(g => `
    <div class="nav-group">
      <span class="nav-group-label">${esc(g.label)}</span>
      ${g.items.map(([id, label]) =>
        `<button type="button" data-nav="${id}" ${state.view === id ? 'aria-current="page"' : ""}><span>${esc(label)}</span>${navBadge(id)}</button>`
      ).join("")}
    </div>`).join("") + `
    <div class="nav-group" style="margin-top:12px">
      <button type="button" class="quiet" data-ui-mode="${nextMode}">${mode === "simplified" ? "All views (Advanced)" : "Simplified view"}</button>
      ${(() => { const th = currentTheme(); const next = th === "system" ? "light" : (th === "light" ? "dark" : "system"); return `<button type="button" class="quiet" data-ui-theme="${next}">Theme: ${esc(th)}</button>`; })()}
    </div>`;
  const [title, sub] = TITLES[state.view];
  document.getElementById("title").textContent = title;
  document.title = title + " · Stead";
  document.getElementById("subtitle").textContent = sub;
  const qEl = document.getElementById("q");
  if (qEl) {
    const canFilter = FILTERABLE_VIEWS.has(state.view);
    qEl.placeholder = canFilter ? "Filter this view, or press Enter to search all" : "Press Enter to search all context";
  }
  const roleBadge = document.getElementById("role-badge");
  if (roleBadge) {
    const role = (state.snap && state.snap.session_role) || "admin";
    const isShared = !!(state.snap && state.snap.shared_server);
    if (role === "viewer") {
      roleBadge.hidden = false;
      roleBadge.className = "chip review";
      roleBadge.textContent = "Read-only (viewer)";
      roleBadge.title = "Signed in as viewer — read-only access";
    } else if (isShared && role === "editor") {
      roleBadge.hidden = false;
      roleBadge.className = "chip";
      roleBadge.textContent = "Editor";
      roleBadge.title = "Signed in as editor — admin role required for server settings";
    } else {
      roleBadge.hidden = true;
      roleBadge.textContent = "";
    }
  }
}

function renderHome() {
  const s = state.snap;
  const attention = s.attention.filter(match);
  const pendingRuns = (s.runs || []).filter(r => r.verdict === "pending")
    .filter(r => match({title: r.factory, id: r.task_ref, status: r.verdict}));
  const projects = s.projects.filter(match);
  // Show decided runs in Recent runs by default so pending runs aren't duplicated next to Needs you.
  const allFiltered = (s.runs || []).filter(r => match({title: r.factory, id: r.task_ref, status: r.verdict}));
  const decided = allFiltered.filter(r => r.verdict !== "pending");
  const pool = state.showAllRuns ? allFiltered : decided;
  const runs = state.showAllRuns ? pool : pool.slice(0, 6);
  const runRows = runs.map(r => `
    <div class="card" style="display:block;min-width:0">
      <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start;flex-wrap:wrap">
        <div style="min-width:0"><strong>${esc(r.factory)}</strong><div class="meta">${esc(r.task_ref)} · ${esc(r.prompt_version)} · ${esc(r.mode)}</div></div>
        <span class="chips">${chip(r.verdict, r.verdict === "approved" || r.verdict === "pass" ? "done" : r.verdict === "rejected" || r.verdict === "fail" ? "fail" : "doing")}</span>
      </div>
      <div class="meta" style="margin-top:6px" title="${esc(r.bundle_path || "")}">${esc(when(r.created))}</div>
      ${r.note ? `<div class="meta">Review: ${esc(r.note)}</div>` : ""}
      <div style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <button type="button" class="quiet" data-run-open="${esc(r.id)}">Open run</button>
        ${r.verdict === "approved" && ["weekly-contribution-digest", "weekly-project-status"].includes(r.factory) ? `<button type="button" class="quiet" data-file-run="${esc(r.id)}">File as document</button>` : ""}
      </div>
    </div>`).join("");
  const schedHealth = state.snap.schedule_health || {jobs: {}, healthy: true};
  const schedFailures = Object.values(schedHealth.jobs || {}).filter(j => j.total_runs && !j.last_ok);
  const schedBanner = schedFailures.length
    ? `<div class="banner" role="alert" style="margin-bottom:12px"><span>Scheduled job attention: ${schedFailures.map(j => `${esc(j.job)} failed (${j.consecutive_failures}x${j.last_error ? ": " + esc(j.last_error) : ""})`).join(" · ")}</span><button type="button" class="quiet" data-nav="settings">View schedules</button></div>`
    : "";
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  return `
    <div class="tools">
      <form id="capture"><input type="text" name="title" placeholder="Capture a thought for the inbox" required maxlength="200" aria-label="Quick capture"${ro}><button class="quiet" type="submit"${ro}>Capture</button></form>
    </div>
    ${schedBanner}
    <div class="home-split">
      <section>
        <div class="panel-head"><span class="section-title" style="margin:0">Needs you</span><span class="meta">${attention.length + pendingRuns.length}</span></div>
        ${attention.length || pendingRuns.length ? `<div class="list">${attention.map(item => `
          <button type="button" class="row" data-open data-type="${esc(item.type)}" data-id="${esc(item.id)}">
            <span><strong>${esc(item.title)}</strong><br><small>${esc(TYPE_LABEL[item.type] || item.type)}</small></span>
            <span class="chips">${(item.labels || [[item.label, item.tone]]).map(([label, tone]) => chip(label, tone)).join("")}</span>
          </button>`).join("")}${pendingRuns.map(r => `
          <button type="button" class="row" data-run-open="${esc(r.id)}">
            <span><strong>Review ${esc(r.factory)}</strong><br><small>Factory run · ${esc(when(r.created))}</small></span>
            <span class="chips">${chip("Needs verdict", "doing")}</span>
          </button>`).join("")}</div>` : `<div class="empty">${state.q ? "Nothing here matches the filter." : "Nothing waiting. Capture a note, or enjoy the quiet."}</div>`}
      </section>
      <section>
        <div class="section-title">Projects</div>
        <div class="list">${projects.map(projectCard).join("") || `<div class="empty">No projects yet.</div>`}</div>
        <div class="section-title">Recent runs${allFiltered.length !== runs.length ? ` (${runs.length} of ${allFiltered.length})` : ""}</div>
        ${runRows || `<div class="empty">${pendingRuns.length ? "Pending runs are in Needs you." : "No factory runs yet."}</div>`}
        ${allFiltered.length > runs.length || state.showAllRuns ? `<button type="button" class="quiet" data-toggle-runs style="margin-top:10px">${state.showAllRuns ? "Show decided only" : `Show all ${allFiltered.length} runs`}</button>` : ""}
        <div class="section-title">Global timeline</div>
        <div class="inline" style="gap:6px;margin-bottom:8px;flex-wrap:wrap">
          <select id="timeline-kind" aria-label="Filter timeline by type" style="width:auto">
            <option value="">All types</option>
            ${["project", "task", "document", "meeting", "repo", "contribution", "run", "event"].map(k => `<option value="${k}"${state.timelineKind === k ? " selected" : ""}>${k}</option>`).join("")}
          </select>
          <select id="timeline-repo" aria-label="Filter timeline by repo" style="width:auto">
            <option value="">All repos</option>
            ${(s.repos || []).map(r => `<option value="${esc(r.id)}"${state.timelineRepo === r.id ? " selected" : ""}>${esc(r.title)}</option>`).join("")}
          </select>
          <input type="date" id="timeline-since" aria-label="Timeline since date" value="${esc(state.timelineSince || "")}" style="width:auto">
          <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="timeline-global"${state.timelineGlobal ? " checked" : ""}> Global (.stead/ mounts)</label>
          <button type="button" class="quiet" data-export-timeline>Export JSON</button>
        </div>
        ${(() => {
          const sourceTimeline = state.timelineItems !== null ? state.timelineItems : (s.timeline || []);
          const tItems = sourceTimeline.filter(item => {
            if (state.timelineKind && item.type !== state.timelineKind) return false;
            if (state.timelineRepo && item.repo !== state.timelineRepo && item.id !== state.timelineRepo) return false;
            if (state.timelineSince && String(item.when || "").slice(0, 10) < state.timelineSince) return false;
            return match(item);
          }).slice(0, 20);
          return tItems.length ? `<div class="list">${tItems.map(item => {
            if (item.mounted) {
              return `<div class="row" style="cursor:default">
                <span><strong>${esc(item.title)}</strong><br><small>${esc(TYPE_LABEL[item.type] || item.type)} · ${esc(String(item.when || "").slice(0, 10))}${item.repo ? " · " + esc(item.repo) : ""}</small></span>
                <span class="chips">${chip("mounted")}${item.status ? chip(item.status) : ""}</span>
              </div>`;
            }
            if (item.type === "event") {
              const tgt = String(item.target || "");
              const tgtType = tgt.startsWith("contribution-") ? "contribution"
                : tgt.startsWith("repo-") ? "repo"
                : tgt.startsWith("project-") ? "project"
                : tgt.startsWith("task-") ? "task"
                : tgt.startsWith("document-") ? "document"
                : tgt.startsWith("meeting-") ? "meeting" : "";
              if (tgtType) {
                return `<button type="button" class="row" data-open data-type="${esc(tgtType)}" data-id="${esc(tgt)}">
                  <span><strong>${esc(item.title)}</strong><br><small>Event · ${esc(String(item.when || "").slice(0, 10))}${item.summary ? " · " + esc(item.summary) : ""}</small></span>
                  ${item.status ? chip(item.status) : ""}
                </button>`;
              }
              return `<div class="row" style="cursor:default">
                <span><strong>${esc(item.title)}</strong><br><small>Event · ${esc(String(item.when || "").slice(0, 10))}${item.summary ? " · " + esc(item.summary) : ""}</small></span>
                ${item.status ? chip(item.status) : ""}
              </div>`;
            }
            return `<button type="button" class="row" ${item.type === "run" ? `data-run-open="${esc(item.id)}"` : `data-open data-type="${esc(item.type)}" data-id="${esc(item.id)}"`}>
            <span><strong>${esc(item.title)}</strong><br><small>${esc(TYPE_LABEL[item.type] || item.type)} · ${esc(String(item.when || "").slice(0, 10))}</small></span>
            ${item.status ? chip(item.status) : ""}
          </button>`;
          }).join("")}</div>` : `<div class="empty">No recent activity yet.</div>`;
        })()}
      </section>
    </div>`;
}
function projectOptions(selected) {
  const blank = selected === undefined ? `<option value="">No project</option>` : "";
  return blank + state.snap.projects.map(p =>
    `<option value="${esc(p.id)}"${p.id === selected ? " selected" : ""}>${esc(p.title)}</option>`).join("");
}
function projectCard(p) {
  const c = p.counts || {};
  const statuses = (state.snap.choices && state.snap.choices.project_status) || ["active", "paused", "done"];
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  return `<div class="card" style="display:block">
    <button type="button" class="linkish" data-open data-type="project" data-id="${esc(p.id)}">${esc(p.title)}</button>
    <div class="meta">${esc(c["doing"] || 0)} doing · ${esc(c["to-do"] || 0)} to do</div>
    <div style="margin-top:8px">
      <select data-set-project data-id="${esc(p.id)}" data-prev="${esc(p.status || "active")}" aria-label="Status for ${esc(p.title)}"${ro}>${options(statuses, p.status || "active")}</select>
    </div>
  </div>`;
}
function renderTasks() {
  const rawChoices = state.snap.choices.task_status || ["to-do", "doing", "blocked", "done"];
  // Left-to-right workflow progression: to-do -> doing -> blocked -> done
  const order = ["to-do", "doing", "blocked", "done"];
  const choices = order.filter(s => rawChoices.includes(s)).concat(rawChoices.filter(s => !order.includes(s)));
  const projects = state.snap.projects;
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  const tasks = state.snap.tasks
    .filter(t => !state.taskProject || t.project === state.taskProject)
    .filter(match);
  const nextAction = { "to-do": ["doing", "Start"], doing: ["done", "Done ✓"], blocked: ["doing", "Resume"] };
  const cols = choices.map(status => {
    const items = tasks.filter(t => (t.status || "to-do") === status);
    return `<div class="col ${esc(status)}" data-drop-status="${esc(status)}"><h3><span>${esc(status)}</span><span class="meta">${items.length}</span></h3>${items.length ? items.map(t => {
      const cur = t.status || "to-do";
      const nxt = nextAction[cur];
      return `
      <div class="card" draggable="${isViewer() ? "false" : "true"}" data-task-drag="${esc(t.id)}" data-task-status="${esc(cur)}">
        <button type="button" class="linkish" data-open data-type="task" data-id="${esc(t.id)}">${esc(t.title)}</button>
        <div class="meta">${esc(projectName(t.project))}</div>
        <div class="card-actions">
          <select data-set-status data-id="${esc(t.id)}" data-prev="${esc(cur)}" aria-label="Status for ${esc(t.title)}"${ro}>${options(choices, cur)}</select>
          ${nxt ? `<button type="button" class="quiet" data-quick-status="${esc(nxt[0])}" data-id="${esc(t.id)}" data-prev="${esc(cur)}" style="min-height:30px;padding:2px 8px;font-size:var(--text-xs)"${ro}>${esc(nxt[1])}</button>` : ""}
        </div>
      </div>`;
    }).join("") : `<div class="col-empty">Drop or move tasks here</div>`}</div>`;
  }).join("");
  const projOpts = projects.map(p => `<option value="${esc(p.id)}"${state.taskProject === p.id ? " selected" : ""}>${esc(p.title)}</option>`).join("");
  const exportBtn = `<button type="button" class="quiet" data-export-tasks>Export JSON</button>`;
  const toolbar = `
    <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap;margin-bottom:16px">
      ${projects.length ? `<form class="inline" id="add-task" style="margin:0;flex:1">
        <input type="text" name="title" placeholder="Add a new task…" required aria-label="Task title" style="min-width:200px;flex:1;max-width:340px"${ro}>
        <select name="project" aria-label="Project"${ro}>${projects.map(p => `<option value="${esc(p.id)}"${state.taskProject === p.id ? " selected" : ""}>${esc(p.title)}</option>`).join("")}</select>
        <select name="status" aria-label="Status"${ro}>${options(choices, "to-do")}</select>
        <button class="primary" type="submit"${ro}>Add task</button>
      </form>` : `<div class="empty" style="flex:1">Add a project first — tasks have to belong to one.</div>`}
      <div style="display:flex;align-items:flex-end;gap:8px;flex-wrap:wrap">
        ${projects.length > 1 ? `<label class="field"><span class="field__label">Filter by project</span><select id="task-project-filter" aria-label="Filter tasks by project"><option value="">All projects</option>${projOpts}</select></label>` : ""}
        ${exportBtn}
      </div>
    </div>`;
  return `
    ${toolbar}
    ${tasks.length ? `<div class="board">${cols}</div>` : `<div class="empty">${state.q || state.taskProject ? "No tasks match the current filter." : "No tasks yet. Add your first task above."}</div>`}`;
}
function renderProjects() {
  const items = state.snap.projects.filter(match);
  const statuses = state.snap.choices.project_status;
  const result = state.onboardResult;
  const resultBox = result ? `<div class="panel" style="padding:14px 16px;margin-bottom:16px">
    <strong>Onboarded ${esc(result.project)}</strong>
    <div class="meta">Repo ${esc(result.repo)} · constitution ${esc(result.constitution)} · specify ${esc(result.specify)}</div>
    <p>${esc(result.specify_detail || "")}</p>
    ${result.specify_command && result.specify !== "ran" ? `<p class="meta">${esc(result.specify_command)}</p>` : ""}
  </div>` : "";
  const onboardForm = `
    <form class="stack" id="onboard">
      <div class="section-title">Onboard</div>
      <p class="meta">Creates the project, the repo record, and the constitution. specify init runs only in a code directory you name, and only if specify is installed. Nothing is pushed.</p>
      <input type="text" name="title" placeholder="Project title" required aria-label="Onboard title">
      <div class="inline" style="margin:0">
        <select name="kind" aria-label="Repo kind">${options(state.snap.choices.repo_kind, "own")}</select>
        <select name="method" aria-label="Spec method">${options(state.snap.choices.method, "spec-kit")}</select>
        <select name="integration" aria-label="Spec Kit integration">
          ${["claude", "copilot", "gemini", "codex", "generic"].map(name => `<option${name === "claude" ? " selected" : ""}>${esc(name)}</option>`).join("")}
        </select>
      </div>
      <input type="text" name="url" placeholder="https://github.com/owner/name (optional)" aria-label="Repo URL">
      <input type="text" name="path" placeholder="Existing code directory (optional)" aria-label="Code directory">
      <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="no_specify" value="1"> Skip specify init (<code>--no-specify</code>)</label>
      <div><button class="primary" type="submit"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Onboard project</button></div>
    </form>
    <form class="inline" id="add-project">
      <input type="text" name="title" placeholder="Project only, no repo" required aria-label="Project title">
      <select name="status" aria-label="Project status">${options(statuses, "active")}</select>
      <button class="quiet" type="submit"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Add project</button>
    </form>`;
  return `
    ${resultBox}
    ${items.length ? `<div class="grid">${items.map(projectCard).join("")}</div>` : `<div class="empty">No projects yet. Add the first one below.</div>`}
    ${disclose("Onboard a project · or add one without a repo", onboardForm)}`;
}
function renderLibrary() {
  const docs = state.snap.documents.filter(match);
  const meetings = state.snap.meetings.filter(match);
  const block = (title, items, type) => `
    <div class="section-title">${title}</div>
    ${items.length ? `<div class="list">${items.map(item => `
      <button type="button" class="row" data-open data-type="${type}" data-id="${esc(item.id)}">
        <span><strong>${esc(item.title)}</strong><br><small>${esc(projectName(item.project))} · ${esc(item.updated || "")}</small></span>
      </button>`).join("")}</div>` : `<div class="empty">None.</div>`}`;
  const add = (id, label, placeholder) => `
    <form class="stack" id="${id}" style="margin-bottom:8px">
      <div class="section-title">${label}</div>
      <input type="text" name="title" placeholder="${placeholder}" required aria-label="${placeholder}">
      <select name="project" aria-label="Project">${projectOptions()}</select>
      <textarea name="body" placeholder="Optional note" aria-label="${label} body"></textarea>
      <div><button class="primary" type="submit">Add ${label.toLowerCase()}</button></div>
    </form>`;
  return block("Documents", docs, "document")
    + block("Meetings", meetings, "meeting")
    + disclose("Add a document or meeting",
      add("add-document", "Document", "New document") + add("add-meeting", "Meeting", "New meeting"));
}
function renderWelcomeNextSteps(projectTitle) {
  return `<div class="welcome" id="welcome-next-steps">
    <h2>Workspace ready</h2>
    <p><strong>${esc(projectTitle || "Your project")}</strong> is saved as plain Markdown. Everything works offline with no model required.</p>
    <ol class="stack" style="padding-left:20px;margin:12px 0">
      <li><strong>Step 1 — Workspace created ✓</strong> <span class="meta">Markdown files and local SQLite index initialized.</span></li>
      <li><strong>Step 2 — Link a local repo &amp; checks</strong> <span class="meta">Optional: open Repos to set <code>code_path</code> and run Detect checks.</span></li>
      <li><strong>Step 3 — Configure a model profile</strong> <span class="meta">Optional: open Settings → Model only when you want AI drafting or builds.</span></li>
    </ol>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
      <button type="button" class="primary" id="welcome-continue">Open cockpit</button>
      <button type="button" class="quiet" id="welcome-go-repos">Link repo &amp; checks</button>
      <button type="button" class="quiet" id="welcome-go-settings">Configure model</button>
    </div>
  </div>`;
}
function renderWelcome() {
  return `<div class="welcome">
    <h2>Welcome to Stead</h2>
    <p>Create your first project to set up this workspace. Everything is saved as plain Markdown files you own.</p>
    <p class="meta"><strong>3-step setup:</strong> 1. Create workspace → 2. Link repo &amp; checks (optional) → 3. Configure model (optional)</p>
    <form class="stack" id="welcome">
      ${field("Project title", `<input type="text" name="title" placeholder="e.g. My App" required autofocus>`)}
      ${field("GitHub URL <span class=\"meta\">optional</span>", `<input type="text" name="url" placeholder="https://github.com/owner/name">`)}
      <label style="display:flex;gap:8px;align-items:baseline"><input type="radio" name="deployment" value="single" checked> <span><strong>Just me on this computer</strong> — private, local-only, no sign-in needed.</span></label>
      <label style="display:flex;gap:8px;align-items:baseline"><input type="radio" name="deployment" value="multi"> <span><strong>Shared team server</strong> — Docker deployment with sign-ins and an access token.</span></label>
      <div style="margin-top:8px"><button class="primary" type="submit">Create workspace</button></div>
    </form>
  </div>`;
}
function inline(s) {
  // Code spans and link tags are set aside first so emphasis cannot touch them.
  const kept = [];
  const hold = (html) => "\u0001" + (kept.push(html) - 1) + "\u0001";
  return esc(s)
    .replace(/`([^`]+)`/g, (_, code) => hold("<code>" + code + "</code>"))
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, text, url) => hold('<a href="' + url + '" target="_blank" rel="noopener">') + text + hold("</a>"))
    .replace(/\[([^\]]+)\]\(((?:specs|decisions|glossary|tasks|history|requests)\/[A-Za-z0-9._-]+)\)/g, (_, text, slug) => hold('<button type="button" class="linkish" data-wiki-page="' + slug + '">') + text + hold("</button>"))
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/~~([^~]+)~~/g, "<del>$1</del>")
    .replace(/(^|[^\w*])\*([^*\s][^*]*?)\*(?![\w*])/g, "$1<em>$2</em>")
    .replace(/(^|[^\w])_([^_\s][^_]*?)_(?!\w)/g, "$1<em>$2</em>")
    .replace(/\u0001(\d+)\u0001/g, (_, i) => kept[+i]);
}
function headingId(text) {
  return "h-" + String(text).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}
function renderMarkdown(src) {
  const fences = [];
  const text = String(src || "").replace(/```[\w-]*\n?([\s\S]*?)```/g, (_, code) => {
    fences.push("<pre><code>" + esc(code.replace(/^\n|\n$/g, "")) + "</code></pre>");
    return "\u0000" + (fences.length - 1) + "\u0000";
  });
  let html = "";
  for (const block of text.split(/\n{2,}/)) {
    const lines = block.split("\n").filter(line => line.trim());
    if (!lines.length) continue;
    const fence = lines[0].match(/^\u0000(\d+)\u0000$/);
    if (fence && lines.length === 1) { html += fences[+fence[1]]; continue; }
    if (lines.length === 1 && /^(-{3,}|\*{3,}|_{3,})$/.test(lines[0].trim())) {
      html += "<hr>";
      continue;
    }
    const heading = lines[0].match(/^(#{1,6}) (.+)$/);
    if (heading && lines.length === 1) {
      const n = heading[1].length;
      html += `<h${n} id="${headingId(heading[2])}">${inline(heading[2])}</h${n}>`;
      continue;
    }
    if (lines.every(line => /^\s*>\s?/.test(line))) {
      html += "<blockquote>" + lines.map(l => inline(l.replace(/^\s*>\s?/, ""))).join("<br>") + "</blockquote>";
      continue;
    }
    const checkItems = lines.map(line => line.match(/^\s*[-*] \[([ xX])\] (.+)$/));
    if (checkItems.every(Boolean)) {
      html += '<ul class="checklist">' + checkItems.map(item => {
        const done = item[1].toLowerCase() === "x";
        return `<li><span class="chk${done ? " checked" : ""}" aria-label="${done ? "Completed" : "Not completed"}">${done ? "☑" : "☐"}</span><span>${inline(item[2])}</span></li>`;
      }).join("") + "</ul>";
      continue;
    }
    const ulItems = lines.map(line => line.match(/^\s*[-*] (.+)$/));
    if (ulItems.every(Boolean)) {
      html += "<ul>" + ulItems.map(item => "<li>" + inline(item[1]) + "</li>").join("") + "</ul>";
      continue;
    }
    const olItems = lines.map(line => line.match(/^\s*(\d+)[.)] (.+)$/));
    if (olItems.every(Boolean)) {
      const start = olItems[0][1] !== "1" ? ` start="${esc(olItems[0][1])}"` : "";
      html += `<ol${start}>` + olItems.map(item => "<li>" + inline(item[2]) + "</li>").join("") + "</ol>";
      continue;
    }
    if (lines.length >= 2 && lines[0].includes("|") && /^\|?[\s:-]+\|[\s|:-]*$/.test(lines[1].trim())) {
      const parseCells = row => {
        const trimmed = row.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "");
        const cells = [];
        let cur = "";
        for (let i = 0; i < trimmed.length; i++) {
          if (trimmed[i] === "\\" && trimmed[i + 1] === "|") { cur += "|"; i++; }
          else if (trimmed[i] === "|") { cells.push(cur.trim()); cur = ""; }
          else { cur += trimmed[i]; }
        }
        cells.push(cur.trim());
        return cells;
      };
      const headers = parseCells(lines[0]);
      const bodyRows = [];
      let tailStart = lines.length;
      for (let i = 2; i < lines.length; i++) {
        if (!lines[i].includes("|")) { tailStart = i; break; }
        bodyRows.push(parseCells(lines[i]));
      }
      html += "<table><thead><tr>" + headers.map(h => `<th>${inline(h)}</th>`).join("") + "</tr></thead><tbody>"
        + bodyRows.map(cells => "<tr>" + headers.map((_, idx) => `<td>${inline(cells[idx] || "")}</td>`).join("") + "</tr>").join("")
        + "</tbody></table>";
      if (tailStart < lines.length) {
        html += renderMarkdown(lines.slice(tailStart).join("\n"));
      }
      continue;
    }
    html += "<p>" + inline(lines.join(" ")) + "</p>";
  }
  return html;
}
async function runSearch(q) {
  const out = document.getElementById("search-result");
  if (!q) { clearSearch(); return; }
  out.hidden = false;
  out.innerHTML = `<p class="meta">Searching all context for “${esc(q)}”…</p>`;
  try {
    const results = await api("/api/search?q=" + encodeURIComponent(q));
    out.innerHTML = `
      <div class="panel-head"><span class="section-title" style="margin:0">Search: “${esc(q)}” · ${results.length} ${results.length === 1 ? "match" : "matches"}</span>
        <button type="button" class="quiet" data-search-close>Close search</button></div>
      ${results.length
        ? `<div class="list">${results.map(r => {
            const title = r.title || objectTitle(r.type, r.id);
            return `<button type="button" class="row" data-open data-type="${esc(r.type)}" data-id="${esc(r.id)}">
              <span><strong>${esc(title)}</strong><br><small>${esc(r.snippet)}</small></span>
              <span class="chips">${chip(TYPE_LABEL[r.type] || r.type)}</span>
            </button>`;
          }).join("")}</div>`
        : `<div class="empty">No object mentions “${esc(q)}”. Try a shorter word.</div>`}`;
  } catch (err) {
    out.innerHTML = `<div class="empty">Search failed: ${esc(err.message)}</div>`;
  }
}
function clearSearch() {
  const out = document.getElementById("search-result");
  out.hidden = true;
  out.innerHTML = "";
}
function field(label, control) {
  return `<label class="field"><span class="field__label">${label}</span>${control}</label>`;
}
function noneOption(list, text) {
  return list.length ? "" : `<option value="">${text}</option>`;
}
