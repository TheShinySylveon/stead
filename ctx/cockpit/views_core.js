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
    qEl.placeholder = canFilter ? "Filter, or Enter to search all" : "Enter to search all context";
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
      </section>
    </div>
    <section class="home-timeline" aria-label="Global timeline">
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
    </section>`;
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
      <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="no_import_docs" value="1"> Skip importing existing repo <code>docs/</code> or <code>wiki/</code></label>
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
  const activeTag = (state.activeTag || "").trim().toLowerCase();
  const tagMatch = (item) => {
    if (!activeTag) return true;
    const tags = Array.isArray(item.tags) ? item.tags : (item.tags ? [item.tags] : []);
    return tags.some(t => String(t).toLowerCase() === activeTag);
  };
  const docs = state.snap.documents.filter(item => match(item) && tagMatch(item));
  const meetings = state.snap.meetings.filter(item => match(item) && tagMatch(item));
  const tagBar = activeTag
    ? `<div class="banner" id="active-tag-bar" style="margin-bottom:12px"><span>Filtered by tag <code>#${esc(activeTag)}</code></span><button type="button" class="quiet" data-tag-clear>Clear tag</button></div>`
    : "";
  const tagChips = (item) => {
    const tags = Array.isArray(item.tags) ? item.tags : (item.tags ? [item.tags] : []);
    return tags.slice(0, 4).map(t => `<button type="button" class="quiet" data-tag-filter="${esc(t)}" style="min-height:22px;padding:1px 7px;font-size:var(--text-xs)">#${esc(t)}</button>`).join(" ");
  };
  const block = (title, items, type) => `
    <div class="section-title">${title}</div>
    ${items.length ? `<div class="list">${items.map(item => `
      <div class="row" data-open data-type="${type}" data-id="${esc(item.id)}">
        <span><strong>${esc(item.title)}</strong><br><small>${esc(projectName(item.project))} · ${esc(item.updated || "")}</small></span>
        <span class="chips" style="display:inline-flex;gap:4px;flex-wrap:wrap">${tagChips(item)}</span>
      </div>`).join("")}</div>` : `<div class="empty">None.</div>`}`;
  const add = (id, label, placeholder) => `
    <form class="stack" id="${id}" style="margin-bottom:8px">
      <div class="section-title">${label}</div>
      <input type="text" name="title" placeholder="${placeholder}" required aria-label="${placeholder}">
      <select name="project" aria-label="Project">${projectOptions()}</select>
      <textarea name="body" placeholder="Optional note" aria-label="${label} body"></textarea>
      <div><button class="primary" type="submit">Add ${label.toLowerCase()}</button></div>
    </form>`;
  return tagBar
    + block("Documents", docs, "document")
    + block("Meetings", meetings, "meeting")
    + disclose("Add a document or meeting",
      add("add-document", "Document", "New document") + add("add-meeting", "Meeting", "New meeting"));
}
function renderWizardStepper(step) {
  const steps = [
    [1, "1. Create workspace"],
    [2, "2. Link repo & checks"],
    [3, "3. Connect agent or model"],
  ];
  return `<ol class="wizard-steps" aria-label="3-step setup">${steps.map(([n, label]) => {
    const cls = n < step ? "done" : (n === step ? "active" : "");
    return `<li class="wizard-step ${cls}">${n < step ? "✓ " : ""}${esc(label)}</li>`;
  }).join("")}</ol>`;
}
function renderWelcomeEnvPillsInner() {
  if (state.snap && state.snap.shared_server) return "";
  if (state.welcomeProbeLoading && !state.welcomeProbe) {
    return `<span class="meta">Detecting local tools &amp; models…</span>`;
  }
  const p = state.welcomeProbe;
  if (!p) return "";
  const tools = p.tools || {};
  const pills = [];
  for (const name of ["git", "gh", "glab", "docker", "podman"]) {
    if (tools[name]) pills.push(chip(`${name} ready`, "done"));
  }
  for (const h of (p.harnesses || [])) {
    if (h && h.installed) pills.push(chip((h.label || h.executor) + " ready", "done"));
  }
  for (const srv of (p.local_models || [])) {
    const count = (srv.models || []).length;
    pills.push(chip(`${srv.label || srv.provider}${count ? ` (${count})` : ""}`, "doing"));
  }
  return pills.join("");
}
function renderWelcomeEnvPills() {
  if (state.snap && state.snap.shared_server) return "";
  const inner = renderWelcomeEnvPillsInner();
  return `<div class="env-pills" id="welcome-env-pills" aria-label="Detected local environment"${inner ? "" : " hidden"}>${inner}</div>`;
}
function renderWelcomeDetectedAgentsInner() {
  const installedHarnesses = ((state.welcomeProbe && state.welcomeProbe.harnesses) || []).filter(h => h && h.installed);
  const localServers = (state.welcomeProbe && state.welcomeProbe.local_models) || [];
  const localPresets = localServers.flatMap(srv => (srv.models || []).slice(0, 4).map(m =>
    `<button type="button" class="quiet" data-welcome-local-model="${esc(m)}" data-provider="${esc(srv.provider)}" data-base-url="${esc(srv.base_url || "")}">${esc(srv.label || srv.provider)}: ${esc(m)}</button>`
  ));
  return `${installedHarnesses.length ? `<div id="welcome-harnesses" style="margin-bottom:12px"><div class="meta" style="margin-bottom:6px">Detected CLI coding agents (1-click repo binding):</div><div style="display:flex;gap:6px;flex-wrap:wrap">${installedHarnesses.map(h => `<button type="button" class="quiet" data-welcome-harness="${esc(h.executor)}">Bind repo to ${esc(h.label || h.executor)}</button>`).join("")}</div></div>` : ""}${localPresets.length ? `<div style="margin-bottom:12px"><div class="meta" style="margin-bottom:6px">Detected local models (1-click setup, no API key):</div><div style="display:flex;gap:6px;flex-wrap:wrap">${localPresets.join("")}</div></div>` : ""}`;
}
function renderWelcomeStep2() {
  const title = state.welcomeProject || "Your project";
  const linked = !!state.welcomeRepoStatus;
  return `<div class="welcome" id="welcome-next-steps">
    <h2>Link a local repo</h2>
    ${renderWizardStepper(2)}
    <p><strong>${esc(title)}</strong> is saved as plain Markdown. Optionally point Stead at your local git checkout to auto-detect remote URL, default branch, and test commands.</p>
    <form class="stack" id="welcome-link-repo">
      <input type="hidden" name="repo_id" value="${esc(state.welcomeRepoId || "")}">
      ${field("Local checkout path <span class=\"meta\">optional</span>", `<input type="text" name="code_path" value="${esc(state.welcomeCodePath || "")}" placeholder="/path/to/your/repo" autofocus>`)}
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px">
        <button type="submit" class="${linked ? "quiet" : "primary"}">Link &amp; detect checks</button>
        <button type="button" class="${linked ? "primary" : "quiet"}" id="welcome-step-3">Next: Agent &amp; model setup →</button>
        <button type="button" class="quiet" id="welcome-continue">Open cockpit now</button>
      </div>
    </form>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
      <button type="button" class="linkish" id="welcome-go-repos">Open Repos view</button>
      <span class="meta">·</span>
      <button type="button" class="linkish" id="welcome-go-settings">Open Model settings</button>
    </div>
    ${state.welcomeRepoStatus ? `<div class="banner" style="margin-top:12px">${esc(state.welcomeRepoStatus)}</div>` : ""}
  </div>`;
}
function renderWelcomeStep3() {
  const rawProviders = (state.snap && state.snap.choices && Array.isArray(state.snap.choices.model_provider) && state.snap.choices.model_provider.length)
    ? state.snap.choices.model_provider
    : ["ollama", "lmstudio", "openai", "anthropic", "gemini", "grok", "openrouter", "custom"];
  const providerOpts = rawProviders.map(p => {
    const id = typeof p === "string" ? p : (p && p.id) || "";
    const label = typeof p === "string"
      ? (p === "ollama" ? "ollama (local)" : p === "lmstudio" ? "lmstudio (local)" : p)
      : ((p && p.label) || id);
    return `<option value="${esc(id)}">${esc(label)}</option>`;
  }).join("");
  const configured = !!state.welcomeModelStatus;
  return `<div class="welcome" id="welcome-model-step">
    <h2>Connect an agent or model <span class="meta">optional</span></h2>
    ${renderWizardStepper(3)}
    <p>Stead works offline without a model. Connect an external CLI coding agent, an IDE via MCP or ACP, a local Ollama/LM Studio server, or a hosted API provider — all are first-class paths.</p>
    <div id="welcome-detected-agents">${renderWelcomeDetectedAgentsInner()}</div>
    <div id="welcome-ide-snippets" style="margin-bottom:12px">
      <div class="meta" style="margin-bottom:6px">Connect an IDE or editor via MCP / ACP (1-click config snippet):</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button type="button" class="quiet" data-welcome-mcp="claude-code">Claude Code MCP</button>
        <button type="button" class="quiet" data-welcome-mcp="cursor">Cursor MCP</button>
        <button type="button" class="quiet" data-welcome-mcp="codex">Codex MCP</button>
        <button type="button" class="quiet" data-welcome-acp="zed">Zed ACP</button>
      </div>
      ${state.welcomeAgentSnippet ? `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px"><span class="meta">${esc(state.welcomeAgentHint || "Paste into your editor config:")}</span><button type="button" class="quiet" data-copy="${esc(state.welcomeAgentSnippet)}" data-copy-label="Config snippet" style="min-height:24px;padding:2px 8px;font-size:var(--text-xs)">Copy snippet</button></div><pre class="code-block" id="welcome-agent-snippet" style="margin-top:4px;overflow:auto">${esc(state.welcomeAgentSnippet)}</pre>` : ""}
    </div>
    <form class="stack" id="welcome-model">
      <div class="inline fields" style="margin:0">
        ${field("Provider", `<select name="provider">${providerOpts}</select>`)}
        ${field("Model name", `<input type="text" name="name" placeholder="e.g. llama3.2 or gpt-4.1-mini" required>`)}
      </div>
      ${field("Base URL <span class=\"meta\">optional for custom/local</span>", `<input type="text" name="base_url" placeholder="e.g. 127.0.0.1:11434/v1 (blank = provider default)">`)}
      <div class="inline fields" style="margin:0">
        ${field("API key <span class=\"meta\">optional, gitignored</span>", `<input type="password" name="api_key" autocomplete="off" placeholder="sk-... (optional, gitignored in stead.json)">`)}
        ${field("API key env var <span class=\"meta\">optional</span>", `<input type="text" name="api_key_env" placeholder="e.g. OPENAI_API_KEY (optional)">`)}
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px">
        <button type="submit" class="${configured ? "quiet" : "primary"}">Save &amp; test model</button>
        <button type="button" class="quiet" id="welcome-step-2">← Back</button>
        <button type="button" class="${configured ? "primary" : "quiet"}" id="welcome-continue">${configured ? "Open cockpit →" : "Skip — open cockpit"}</button>
      </div>
    </form>
    ${state.welcomeModelStatus ? `<div class="banner" style="margin-top:12px">${esc(state.welcomeModelStatus)}</div>` : ""}
  </div>`;
}
function renderWelcomeNextSteps(projectTitle) {
  state.welcomeProject = projectTitle || state.welcomeProject;
  state.welcomeStep = 2;
  return renderWelcomeStep2();
}
function renderWelcome() {
  if (state.welcomeStep === 2) return renderWelcomeStep2();
  if (state.welcomeStep === 3) return renderWelcomeStep3();
  const shared = !!(state.snap && state.snap.shared_server);
  const ws = (state.snap && state.snap.workspace) || {};
  const isSourceCheckout = !!ws.is_source_checkout;
  const otherRecents = Array.isArray(ws.recent_roots)
    ? ws.recent_roots.filter(r => r && r !== ws.root)
    : [];
  const existingPanel = shared ? "" : `
    <details class="settings-fold" id="welcome-import-existing" style="margin-top:16px">
      <summary><span>Already have a Stead workspace?</span><span class="fold-meta">Open folder or restore backup</span></summary>
      <div class="settings-fold-body">
        ${otherRecents.length ? `<div style="margin-bottom:12px"><div class="meta" style="margin-bottom:6px">Recent Stead workspaces (1-click open):</div><div style="display:flex;gap:6px;flex-wrap:wrap">${otherRecents.map(r => `<button type="button" class="quiet" data-workspace-open="${esc(r)}" style="min-height:28px;font-size:var(--text-xs)"><code>${esc(r)}</code></button>`).join("")}</div></div>` : ""}
        <form class="stack" id="welcome-open-workspace-form" style="margin-bottom:14px">
          ${field("Open an existing Stead workspace folder", `<input type="text" name="path" placeholder="/path/to/your/stead-workspace" required>`)}
          <label class="meta" style="display:flex;gap:8px;align-items:center"><input type="checkbox" name="save_default" checked> Remember as my default workspace</label>
          <div><button type="submit" class="quiet">Open existing workspace</button></div>
        </form>
        <form class="stack" id="welcome-restore-form" style="padding-top:12px;border-top:var(--rule-hair) solid var(--color-rule)">
          ${field("Or restore from a Stead backup archive (.zip)", `<input type="file" name="archive" accept=".zip" required>`)}
          <div class="inline fields" style="margin:0">
            ${field("Passphrase env var <span class=\"meta\">encrypted backups only</span>", `<input type="text" name="passphrase_env" value="STEAD_BACKUP_PASSPHRASE">`)}
          </div>
          <div style="display:flex;gap:14px;flex-wrap:wrap">
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="force"> Overwrite existing files</label>
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="include_private_config"> Restore private config</label>
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="save_default"${isSourceCheckout ? "" : " checked"}> Remember as default</label>
          </div>
          <div><button type="submit" class="quiet">Restore backup archive</button></div>
        </form>
      </div>
    </details>`;
  return `<div class="welcome">
    <h2>Welcome to Stead</h2>
    <p><strong>Rent the model. Own the context.</strong> Create your first project or explore a ready-made demo workspace — plain Markdown files on your machine, no account required.</p>
    ${(!shared && ws.root) ? `<p class="meta" id="welcome-workspace-path" style="margin-top:-6px">Workspace folder: <code>${esc(ws.root)}</code></p>` : ""}
    ${renderWizardStepper(1)}
    ${renderWelcomeEnvPills()}
    ${(!shared && isSourceCheckout) ? `<div class="banner" id="welcome-source-warning" role="status" style="margin-bottom:12px"><span><strong>Heads up:</strong> You launched Stead inside its own source repository. To keep personal projects separate from Stead's code, run <code>stead workspace use --create ~/stead-workspace</code> or launch with <code>stead --root ~/stead-workspace ui</code>.</span></div>` : ""}
    <form class="stack" id="welcome">
      ${field("Project title", `<input type="text" name="title" placeholder="e.g. My App" required autofocus>`)}
      ${field("GitHub or GitLab URL <span class=\"meta\">optional</span>", `<input type="text" name="url" placeholder="https://github.com/owner/name">`)}
      <label style="display:flex;gap:8px;align-items:baseline"><input type="radio" name="deployment" value="single" checked> <span><strong>Just me on this computer</strong> — private, local-only, no sign-in needed.</span></label>
      <label style="display:flex;gap:8px;align-items:baseline"><input type="radio" name="deployment" value="multi"> <span><strong>Shared team server</strong> — Docker deployment with sign-ins and an access token.</span></label>
      ${shared ? "" : `<label style="display:flex;gap:8px;align-items:baseline;margin-top:4px"><input type="checkbox" name="save_default"${isSourceCheckout ? "" : " checked"}> <span><strong>Remember this folder as my default workspace</strong> — run <code>stead</code> from any terminal without <code>--root</code>.</span></label>`}
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
        <button class="primary" type="submit">Create workspace</button>
        ${shared ? "" : `<button type="button" class="quiet" id="welcome-demo">Explore demo workspace</button>`}
      </div>
    </form>
    ${existingPanel}
  </div>`;
}
function renderDemoBanner() {
  if (!state.snap || !state.snap.demo_mode || state.snap.shared_server) return "";
  return `<div class="demo-banner" role="status" id="demo-banner">
    <span><strong>Demo workspace active</strong> — explore Pipeline, Wiki, Tasks, and <code>Ctrl+K</code> freely. Clearing never touches your projects.</span>
    <button type="button" class="quiet" data-demo-clear>Clear demo data</button>
  </div>`;
}
function renderOnboardingChecklist() {
  if (!state.snap || state.snap.first_run || state.snap.onboarding_dismissed) return "";
  const items = state.snap.onboarding_checklist || [];
  if (!items.length) return "";
  const doneCount = items.filter(i => i.done).length;
  const openByDefault = doneCount === 0;
  const openAttr = (state.openDetails && state.openDetails.has("onboarding-checklist")) || openByDefault ? " open" : "";
  const rows = items.map(item => {
    const btnLabel = item.done ? "Open" : "Go →";
    return `<div class="onboarding-item${item.done ? " done" : ""}">
      <div style="display:flex;gap:8px;align-items:flex-start;min-width:0">
        <span class="onboarding-check" aria-hidden="true">${item.done ? "✓" : ""}</span>
        <div style="min-width:0">
          <div><strong>${esc(item.title)}</strong>${item.optional ? ` <span class="meta">(optional)</span>` : ""}</div>
          <div class="meta">${esc(item.detail)}</div>
        </div>
      </div>
      <button type="button" class="quiet" data-onboarding-go="${esc(item.action)}">${btnLabel}</button>
    </div>`;
  }).join("");
  return `<details class="onboarding-card" id="onboarding-checklist" data-disclose-key="onboarding-checklist" aria-label="Getting started checklist"${openAttr}>
    <summary class="onboarding-summary">
      <span class="onboarding-summary-title"><strong>Getting started with Stead</strong> <span class="meta">${doneCount} of ${items.length} complete</span></span>
      <button type="button" class="quiet" data-onboarding-dismiss>Dismiss</button>
    </summary>
    <div class="onboarding-grid">${rows}</div>
  </details>`;
}
function renderTrustStrip() {
  if (!state.snap || state.snap.first_run) return "";
  const spend = state.snap.spend || {};
  const fdef = state.snap.factory || {};
  const todayUsd = Number(spend.today_usd ?? spend.day_usd ?? 0);
  const capDay = Number(fdef.max_spend_per_day_usd || 0);
  const spendRatio = capDay > 0 ? (todayUsd / capDay) : 0;
  const spendTone = spendRatio >= 0.9 ? " is-crit" : (spendRatio >= 0.75 ? " is-warn" : "");
  const spendLabel = capDay > 0
    ? `$${todayUsd.toFixed(2)} / $${capDay.toFixed(2)} today`
    : `$${todayUsd.toFixed(2)} today`;
  const openSpecs = (state.snap.pipeline || []).filter(c => c.state !== "closed" && c.state !== "merged").length;
  const attn = Number((state.snap.counts || {}).attention || 0);
  const modeTxt = state.snap.shared_server ? "Shared server" : "Local-only";
  return `<div class="trust-strip" id="trust-strip" aria-label="Workspace telemetry">
    <span class="trust-pill"><strong>${esc(modeTxt)}</strong></span>
    <span class="trust-sep" aria-hidden="true">·</span>
    <button type="button" class="trust-pill trust-btn" data-trust-jump="pipeline" title="Jump to Build pipeline">Open specs: <strong>${openSpecs}</strong></button>
    <span class="trust-sep" aria-hidden="true">·</span>
    <button type="button" class="trust-pill trust-btn${attn > 0 ? " is-warn" : ""}" data-trust-jump="attention" title="Jump to items needing attention">Needs you: <strong>${attn}</strong></button>
    <span class="trust-sep" aria-hidden="true">·</span>
    <button type="button" class="trust-pill trust-btn${spendTone}" data-trust-jump="spend" title="Open factory spend caps in Settings">Model spend: <strong>${esc(spendLabel)}</strong></button>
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
    .replace(/\[\[([^\]|]+?)(?:\|([^\]]+))?\]\]/g, (_, target, alias) => {
      const clean = target.trim();
      const label = (alias || clean).trim();
      return hold('<button type="button" class="linkish" data-wikilink="' + clean + '">') + label + hold("</button>");
    })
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
  const normalized = String(src || "").replace(/\r\n?/g, "\n");
  const text = normalized.replace(/```[\w-]*\n?([\s\S]*?)```/g, (_, code) => {
    const clean = code.replace(/^\n|\n$/g, "");
    fences.push(`<div class="code-block-wrap"><button type="button" class="quiet code-copy-btn" data-copy="${esc(clean)}" data-copy-label="Code">Copy</button><pre><code>${esc(clean)}</code></pre></div>`);
    return "\n\u0000" + (fences.length - 1) + "\u0000\n";
  });
  const parseCells = row => {
    const trimmed = row.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "");
    const cells = [];
    let cur = "";
    for (let j = 0; j < trimmed.length; j++) {
      if (trimmed[j] === "\\" && trimmed[j + 1] === "|") { cur += "|"; j++; }
      else if (trimmed[j] === "|") { cells.push(cur.trim()); cur = ""; }
      else { cur += trimmed[j]; }
    }
    cells.push(cur.trim());
    return cells;
  };
  const isFenceLine = l => /^\u0000(\d+)\u0000$/.test(l.trim());
  const isHrLine = l => /^(-{3,}|\*{3,}|_{3,})$/.test(l.trim());
  const isHeadingLine = l => /^(#{1,6}) (.+)$/.test(l);
  const isQuoteLine = l => /^\s*>\s?/.test(l);
  const isCheckLine = l => /^\s*[-*] \[([ xX])\] (.+)$/.test(l);
  const isUlLine = l => !isCheckLine(l) && /^\s*[-*] (.+)$/.test(l);
  const isOlLine = l => /^\s*(\d+)[.)] (.+)$/.test(l);
  const isTableStart = (arr, idx) =>
    idx + 1 < arr.length && arr[idx].includes("|") && /^\|?[\s:-]+\|[\s|:-]*$/.test(arr[idx + 1].trim());
  const isBlockStart = (arr, idx) => {
    const l = arr[idx];
    if (!l.trim()) return true;
    return isFenceLine(l) || isHrLine(l) || isHeadingLine(l) || isQuoteLine(l)
      || isCheckLine(l) || isUlLine(l) || isOlLine(l) || isTableStart(arr, idx);
  };

  const lines = text.split("\n");
  let html = "";
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = line.trim().match(/^\u0000(\d+)\u0000$/);
    if (fence) { html += fences[+fence[1]]; i++; continue; }
    if (isHrLine(line)) { html += "<hr>"; i++; continue; }
    const heading = line.match(/^(#{1,6}) (.+)$/);
    if (heading) {
      const n = heading[1].length;
      html += `<h${n} id="${headingId(heading[2])}">${inline(heading[2])}</h${n}>`;
      i++;
      continue;
    }
    if (isQuoteLine(line)) {
      const qLines = [];
      while (i < lines.length && isQuoteLine(lines[i])) {
        qLines.push(inline(lines[i].replace(/^\s*>\s?/, "")));
        i++;
      }
      html += "<blockquote>" + qLines.join("<br>") + "</blockquote>";
      continue;
    }
    if (isCheckLine(line)) {
      const items = [];
      while (i < lines.length && isCheckLine(lines[i])) {
        const m = lines[i].match(/^\s*[-*] \[([ xX])\] (.+)$/);
        const done = m[1].toLowerCase() === "x";
        items.push(`<li><span class="chk${done ? " checked" : ""}" aria-label="${done ? "Completed" : "Not completed"}">${done ? "☑" : "☐"}</span><span>${inline(m[2])}</span></li>`);
        i++;
      }
      html += '<ul class="checklist">' + items.join("") + "</ul>";
      continue;
    }
    if (isUlLine(line)) {
      const items = [];
      while (i < lines.length && isUlLine(lines[i])) {
        const m = lines[i].match(/^\s*[-*] (.+)$/);
        items.push("<li>" + inline(m[1]) + "</li>");
        i++;
      }
      html += "<ul>" + items.join("") + "</ul>";
      continue;
    }
    if (isOlLine(line)) {
      const items = [];
      let startNum = "1";
      while (i < lines.length && isOlLine(lines[i])) {
        const m = lines[i].match(/^\s*(\d+)[.)] (.+)$/);
        if (!items.length) startNum = m[1];
        items.push("<li>" + inline(m[2]) + "</li>");
        i++;
      }
      const start = startNum !== "1" ? ` start="${esc(startNum)}"` : "";
      html += `<ol${start}>` + items.join("") + "</ol>";
      continue;
    }
    if (isTableStart(lines, i)) {
      const headers = parseCells(lines[i]);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        bodyRows.push(parseCells(lines[i]));
        i++;
      }
      html += "<table><thead><tr>" + headers.map(h => `<th>${inline(h)}</th>`).join("") + "</tr></thead><tbody>"
        + bodyRows.map(cells => "<tr>" + headers.map((_, idx) => `<td>${inline(cells[idx] || "")}</td>`).join("") + "</tr>").join("")
        + "</tbody></table>";
      continue;
    }
    const pLines = [];
    while (i < lines.length && !isBlockStart(lines, i)) {
      pLines.push(lines[i].trim());
      i++;
    }
    if (pLines.length) html += "<p>" + inline(pLines.join(" ")) + "</p>";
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
