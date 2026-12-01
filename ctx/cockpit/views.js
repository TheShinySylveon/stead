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

const LOCAL_ONLY_ACTIONS = new Set(["build", "publish", "merge", "comment", "address"]);
function cliCommandFor(action, actId) {
  const id = String(actId || "");
  if (action === "build") return `python -m stead build --contribution ${id}`;
  if (action === "retry") return `python -m stead build --contribution ${id} --retry`;
  if (action === "resume") return `python -m stead build --contribution ${id} --resume`;
  if (action === "clear-lock") return `python -m stead lock --contribution ${id} --clear`;
  if (action === "publish") return `python -m stead factory publish --contribution ${id}`;
  if (action === "merge") return `python -m stead factory merge --contribution ${id}`;
  if (action === "comment") return `python -m stead factory comment --contribution ${id}`;
  if (action === "address") return `python -m stead address --contribution ${id}`;
  return `python -m stead build --contribution ${id}`;
}
function renderActionButton(a, actId, title, { expanded = false, isCard = false } = {}) {
  if (isCard && a.key === "approve") {
    return `<button type="button" class="${expanded ? "quiet" : "primary"}" data-toggle-contrib="${esc(actId)}">${expanded ? "Hide spec" : "Review spec"}</button>`;
  }
  const shared = !!(state.snap && state.snap.shared_server);
  const role = (state.snap && state.snap.session_role) || "admin";
  if (shared && LOCAL_ONLY_ACTIONS.has(a.key)) {
    const cmd = cliCommandFor(a.key, actId);
    return `<span class="cli-hint-group" title="Runs locally — copy CLI command">` +
      `<button type="button" class="quiet muted-disabled" disabled title="Runs locally — copy CLI command">${esc(a.label)}</button>` +
      `<button type="button" class="quiet" data-copy-cli="${esc(cmd)}" data-copy-label="${esc(a.label)} CLI command" title="${esc(cmd)}">Copy CLI</button>` +
      `</span>`;
  }
  if (role === "viewer") {
    return `<button type="button" class="quiet muted-disabled" disabled title="Viewer role is read-only">${esc(a.label)}</button>`;
  }
  return `<button type="button" class="${a.tone}" data-action="${a.key}" data-id="${esc(actId)}" data-title="${esc(title)}">${esc(a.label)}</button>`;
}
function failureRecoveryBanner(failure, actId, repoId, title) {
  if (!failure) return "";
  const shared = !!(state.snap && state.snap.shared_server);
  const role = (state.snap && state.snap.session_role) || "admin";
  const actions = (failure.recovery_actions || []).map((key) => {
    if (shared && (key === "retry" || key === "resume" || key === "clear-lock")) {
      const label = key === "retry" ? "Retry build" : key === "resume" ? "Resume build" : "Clear lock";
      const cmd = cliCommandFor(key, actId);
      return `<span class="cli-hint-group" title="Runs locally — copy CLI command">` +
        `<button type="button" class="quiet muted-disabled" disabled title="Runs locally — copy CLI command">${esc(label)}</button>` +
        `<button type="button" class="quiet" data-copy-cli="${esc(cmd)}" data-copy-label="${esc(label)} CLI command" title="${esc(cmd)}">Copy CLI</button>` +
        `</span>`;
    }
    if (role === "viewer" && (key === "retry" || key === "resume" || key === "clear-lock")) {
      const label = key === "retry" ? "Retry build" : key === "resume" ? "Resume build" : "Clear lock";
      return `<button type="button" class="quiet muted-disabled" disabled title="Viewer role is read-only">${esc(label)}</button>`;
    }
    if (key === "retry") {
      return `<button type="button" class="primary" data-recovery-retry="${esc(actId)}" data-title="${esc(title)}">Retry build</button>`;
    }
    if (key === "resume") {
      return `<button type="button" class="quiet" data-recovery-resume="${esc(actId)}" data-title="${esc(title)}">Resume build</button>`;
    }
    if (key === "clear-lock") {
      return `<button type="button" class="quiet" data-recovery-clear-lock="${esc(actId)}">Clear lock</button>`;
    }
    if (key === "settings-model") {
      return `<button type="button" class="quiet" data-recovery-settings="models">Open Settings</button>`;
    }
    if (key === "settings-factory") {
      return `<button type="button" class="quiet" data-recovery-settings="factory">Open Settings</button>`;
    }
    if (key === "repo-settings") {
      return repoId
        ? `<button type="button" class="quiet" data-repo-settings="${esc(repoId)}">Repo safety settings</button>`
        : `<button type="button" class="quiet" data-recovery-settings="factory">Open Settings</button>`;
    }
    return "";
  }).filter(Boolean).join("");
  const recordBtn = failure.record_id
    ? `<button type="button" class="quiet" data-open data-type="document" data-id="${esc(failure.record_id)}">Build record</button>`
    : "";
  return `<div class="failure-recovery" data-failure-recovery="${esc(actId)}" data-failure-reason="${esc(failure.reason || "build")}" role="alert">` +
    `<div class="failure-recovery-head">${chip("failed: " + (failure.reason || "build"), "fail")}<span>${esc(failure.guidance || "")}</span></div>` +
    (failure.error ? `<div class="meta clip" style="margin-top:4px">${esc(failure.error)}</div>` : "") +
    `<div class="failure-recovery-actions">${actions}${recordBtn}</div>` +
    `</div>`;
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
const FLOW_STEPS = ["Draft", "Approve", "Build", "Publish"];
const FLOW_AT = { draft: 0, drafted: 1, approved: 2, built: 3, published: 4, pr: 4, merged: 4, closed: 4 };
function repoCeiling(repoId) {
  const repo = (state.snap.repos || []).find(r => r.id === repoId);
  return (repo && repo.factory_reach) || (state.snap.factory || {}).reach || "shadow";
}
function flowTrack(c) {
  // How far this repo lets a build go: ghost stops at the spec, shadow/observe at a
  // local build, spec/draft-pr and up may publish.
  const ceiling = repoCeiling(c.repo);
  const limitChip = reachChip(ceiling);
  const last = ceiling === "ghost" ? 1 : (ceiling === "shadow" || ceiling === "observe") ? 2 : 3;
  const at = FLOW_AT[c.stage] !== undefined ? FLOW_AT[c.stage] : 0;
  const steps = FLOW_STEPS.map((name, i) => {
    const cls = i > last ? "beyond" : i < at ? "done" : i === at ? "current" : "";
    const tip = i > last ? ` title="Beyond this repo's autonomy limit (${esc(limitChip)})"` : "";
    return `<li class="${cls}"${tip}><span class="dot" aria-hidden="true"></span>${name}</li>`;
  }).join("");
  const label = at >= 4 ? "Lifecycle complete" : `Lifecycle: ${FLOW_STEPS[at]} is next, step ${at + 1} of 4`;
  return `<ol class="flow" aria-label="${esc(label)}. Autonomy limit: ${esc(limitChip)}">${steps}<li class="limit">autonomy · ${esc(limitChip)}</li></ol>`;
}
function repoSafetyFields(repo) {
  const id = esc(repo.id);
  const input = (key, label, value, placeholder) => field(label,
    `<input type="text" data-set-repo-text data-id="${id}" data-field="${key}" value="${esc(value ?? repo[key] ?? "")}"${placeholder ? ` placeholder="${esc(placeholder)}"` : ""}>`);
  const select = (key, label, values, selected) => field(label,
    `<select data-set-repo data-id="${id}" data-field="${key}">${options(values, selected)}</select>`);
  const toggle = (key, label) => select(key, label, ["off", "on"], repo[key] ? "on" : "off");
  return `<div class="settings-grid">
    ${input("checks", "Checks command")}
    ${select("checks_isolation", "Checks isolation", ["host", "docker", "vm", "podman"], repo.checks_isolation || "host")}
    ${input("checks_runtime", "VM runtime", repo.checks_runtime || "", "runsc (for vm)")}
    ${input("checks_image", "Checks Docker image")}
    ${input("protected_paths", "Protected paths (comma-separated)", Array.isArray(repo.protected_paths) ? repo.protected_paths.join(", ") : repo.protected_paths)}
    ${select("trust_checks", "Trust host checks for merge", ["off", "host"], repo.trust_checks || "off")}
    ${select("executor", "Build executor", ["builtin", "cli"], repo.executor || "builtin")}
    ${input("executor_command", "Executor CLI command (e.g. codex exec --prompt-file {prompt_file})")}
    ${toggle("allow_comment", "Allow issue comments")}
    ${toggle("allow_issue_file", "Allow filing issues upstream")}
    ${toggle("allow_test_edits", "Allow test edits")}
    ${toggle("allow_ci_edits", "Allow CI edits")}
    ${toggle("allow_protected", "Allow protected-path edits")}
    ${toggle("merge_without_required_checks", "Allow merge without required checks")}
    ${toggle("merge_without_review", "Allow merge without independent review")}
    ${toggle("require_independent_reviewer", "Require reviewer model distinct from builder")}
  </div>`;
}

function renderAddressSummary(s) {
  if (!s || !s.commit) return "";
  const sha = String(s.commit).slice(0, 12);
  const resolved = Number(s.resolved || 0);
  const files = Array.isArray(s.files) ? s.files : [];
  const comments = Array.isArray(s.addressed_comments) ? s.addressed_comments : [];
  const locs = comments.map(item => {
    const loc = (item.path || "(general)") + (item.line ? ":" + item.line : "");
    return `<li><code>${esc(loc)}</code>${item.summary ? ` — ${esc(item.summary)}` : ""}</li>`;
  }).join("");
  const jsonPayload = JSON.stringify(s, null, 2);
  return `<div class="result-note ok" data-address-summary role="status">
    <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap">
      <span><strong>Addressed summary</strong> · commit <code>${esc(sha)}</code>${s.pushed ? " (pushed)" : " (local)"} · ${esc(resolved)} ${resolved === 1 ? "thread" : "threads"} resolved${files.length ? ` · files: ${esc(files.join(", "))}` : ""}</span>
      <button type="button" class="quiet" data-copy-address-json="${esc(jsonPayload)}" style="min-height:26px;padding:2px 8px;font-size:var(--text-xs)">Copy JSON</button>
    </div>
    ${locs ? `<ul class="address-list">${locs}</ul>` : ""}
  </div>`;
}

function renderRepos() {
  const repos = state.snap.repos.filter(match);
  const allContribs = (state.snap.pipeline || []).filter(match);
  const choices = state.snap.choices;
  const tab = state.reposTab === "repos" ? "repos" : "pipeline";
  const tabBar = `
    <div class="tablist" role="tablist" focusgroup="tablist nomemory" aria-label="Pipeline and Repos">
      <button type="button" role="tab" data-repos-tab="pipeline" aria-selected="${tab === "pipeline"}" ${tab === "pipeline" ? 'tabindex="0" focusgroupstart' : 'tabindex="-1"'}>Build pipeline <span class="badge">${allContribs.length}</span></button>
      <button type="button" role="tab" data-repos-tab="repos" aria-selected="${tab === "repos"}" ${tab === "repos" ? 'tabindex="0" focusgroupstart' : 'tabindex="-1"'}>Repos <span class="badge">${repos.length}</span></button>
    </div>`;
  if (tab === "repos") {
    return `${tabBar}
      <div class="grid">${repos.map(r => `
        <div class="card" style="display:block">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap">
            <button type="button" class="linkish" data-open data-type="repo" data-id="${esc(r.id)}">${esc(r.title)}</button>
            <span class="chips">${chip(r.kind || "oss", r.kind === "own" ? "doing" : "")}${chip(r.status || "active", REPO_STATUS_TONE[r.status] || "")}${chip("autonomy: " + reachChip(r.factory_reach || "shadow"), REACH_TONE[r.factory_reach || "shadow"] || "")}</span>
          </div>
          ${r.url ? `<div class="meta clip" style="margin-top:4px">${esc(r.url)}</div>` : ""}
          <div class="meta" style="margin-top:4px">Trigger: ${esc(r.factory_trigger || "on-demand")}${r.code_path ? " · local checkout set" : ""}</div>
          <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="quiet" data-repo-settings="${esc(r.id)}">Configure</button>
            <button type="button" class="quiet" data-open data-type="repo" data-id="${esc(r.id)}">Notes</button>
          </div>
        </div>`).join("") || `<div class="empty">No repos yet. Add one below or sync GitHub from the Build pipeline tab.</div>`}</div>
      ${disclose("Add a repo manually", `
        <form class="inline" id="add-repo" style="margin:0">
          <input type="text" name="title" placeholder="Repo name" required aria-label="Repo title">
          <input type="text" name="url" placeholder="https://github.com/owner/name" aria-label="Repo URL" style="min-width:240px">
          <select name="kind" aria-label="Repo kind">${options(choices.repo_kind, "oss")}</select>
          <select name="status" aria-label="Repo status">${options(choices.repo_status, "active")}</select>
          <button class="primary" type="submit">Add repo</button>
        </form>`, "repos-add-repo")}`;
  }
  const contribRow = (c) => {
    const expanded = state.detailId === c.act_id;
    // Approval is the human gate: read the spec first, approve inside it.
    const buttons = (c.actions || []).map(a =>
      renderActionButton(a, c.act_id, c.title, { expanded, isCard: true })).join("");
    const approveAndBuildBtn = c.stage === "drafted" && !state.snap.shared_server
      ? `<button type="button" class="quiet" data-approve-and-build="${esc(c.act_id)}" data-title="${esc(c.title)}">Approve &amp; Build</button>`
      : "";
    const repairCiBtn = c.ci === "fail" && !state.snap.shared_server
      ? `<button type="button" class="quiet" data-repair-ci="${esc(c.act_id)}" data-title="${esc(c.title)}">Repair CI</button>`
      : "";
    const r = c.readiness;
    let readinessHtml = "";
    if (r && !r.ready && r.hint) {
      let fixBtn = "";
      if (r.fix_action === "repo-settings" && c.repo) {
        fixBtn = `<button type="button" class="quiet readiness-fix" data-repo-settings="${esc(c.repo)}">Set code path</button>`;
      } else if (r.fix_action === "settings-model") {
        fixBtn = `<button type="button" class="quiet readiness-fix" data-nav="settings" data-settings-jump="models">Configure model</button>`;
      } else if (r.fix_action === "approve") {
        fixBtn = `<button type="button" class="quiet readiness-fix" data-toggle-contrib="${esc(c.act_id)}">Review &amp; re-approve</button>`;
      }
      readinessHtml = `<div class="readiness-line" data-readiness-hint>${chip("Not ready", "doing")}<span class="meta">${esc(r.hint)}</span>${fixBtn}</div>`;
    }
    const ciTone = c.ci === "pass" ? "pass" : c.ci === "fail" ? "fail" : "";
    const unresolved = Number(c.unresolved_comments || 0);
    const unresolvedBadge = unresolved > 0
      ? `<span class="chip fail" data-unresolved-comments="${esc(unresolved)}">${esc(unresolved)} ${unresolved === 1 ? "comment" : "comments"}</span>`
      : "";
    const runningTask = (state.tasksList || []).find(t => t && t.status === "running" && t.target === c.act_id);
    const running = (state.activity && state.activity.contribution === c.act_id) || !!runningTask;
    const runningTaskId = (state.activity && state.activity.contribution === c.act_id && state.activity.taskId)
      || (runningTask && runningTask.id) || "";
    const actText = running ? "● " + ((state.activity && state.activity.contribution === c.act_id && state.activity.line) || (runningTask && (runningTask.kind + " running…")) || "running…") : "";
    const cancelTaskBtn = runningTaskId && !isViewer()
      ? `<button type="button" class="danger" data-cancel-task="${esc(runningTaskId)}" style="min-height:26px;padding:2px 8px;font-size:var(--text-xs)">Cancel</button>`
      : "";
    const addrSummary = (state.results[c.act_id] && state.results[c.act_id].addressSummary) || c.last_address || null;
    const failureHtml = failureRecoveryBanner(c.last_failure, c.act_id, c.repo, c.title);
    return `
    <div class="card" style="display:block">
      <button type="button" class="linkish" data-toggle-contrib="${esc(c.act_id)}" aria-expanded="${expanded}" style="display:flex;justify-content:space-between;gap:8px;align-items:start;width:100%">
        <span style="min-width:0">
          <strong>${esc(c.title)}</strong>
          <span class="meta" style="display:block">${esc(c.kind)} #${esc(c.number)} · ${esc(repoName(c.repo))} · ${esc(ago(c.updated))}</span>
        </span>
        <span class="chips">${c.ci && c.ci !== "none" ? chip("ci " + c.ci, ciTone) : ""}${c.review && c.review !== "none" ? chip(c.review, "review") : ""}${unresolvedBadge}</span>
        <span class="chev" aria-hidden="true"></span>
      </button>
      ${flowTrack(c)}
      ${readinessHtml}
      ${failureHtml}
      <div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        ${buttons}
        ${approveAndBuildBtn}
        <button type="button" class="quiet" data-preview-bundle="${esc(c.act_id)}">Bundle</button>
        ${repairCiBtn}
        <span class="activity" data-activity="${esc(c.act_id)}">${esc(actText)}</span>
        ${cancelTaskBtn}
        ${String(c.url || "").startsWith("https://") ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">GitHub</a>` : ""}
      </div>
      ${addrSummary ? renderAddressSummary(addrSummary) : ""}
      <div class="contrib-slot" data-slot="${esc(c.act_id)}" hidden></div>
    </div>`;
  };
  const pipelineRepos = Array.from(new Set(allContribs.map(c => c.repo).filter(Boolean)));
  const activeRepo = pipelineRepos.includes(state.pipelineRepo) ? state.pipelineRepo : "";
  const contribs = activeRepo ? allContribs.filter(c => c.repo === activeRepo) : allContribs;
  const repoPills = pipelineRepos.length > 1 ? `
    <div class="pill-bar" role="group" aria-label="Filter pipeline by repo">
      <button type="button" class="pill-btn" data-pipeline-repo="" aria-pressed="${!activeRepo}">All repos (${allContribs.length})</button>
      ${pipelineRepos.map(rid => {
        const count = allContribs.filter(c => c.repo === rid).length;
        return `<button type="button" class="pill-btn" data-pipeline-repo="${esc(rid)}" aria-pressed="${activeRepo === rid}">${esc(repoName(rid))} (${count})</button>`;
      }).join("")}
    </div>` : "";
  const GROUPS = [
    ["approved", "Ready to build"],
    ["built", "Ready to publish"],
    ["published", "PR opened"],
    ["pr", "PR open"],
    ["drafted", "Needs approval"],
    ["draft", "Ready to draft"],
  ];
  const byStage = {};
  const doneList = [];
  for (const c of contribs) {
    if (c.stage === "merged" || c.stage === "closed") { doneList.push(c); continue; }
    const key = GROUPS.some(g => g[0] === c.stage) ? c.stage : "other";
    (byStage[key] = byStage[key] || []).push(c);
  }
  const sections = GROUPS.filter(g => byStage[g[0]] && byStage[g[0]].length).map(g =>
    `<div class="section-title">${g[1]} <span class="meta">${byStage[g[0]].length}</span></div>` +
    byStage[g[0]].map(contribRow).join("")).join("");
  const other = byStage.other || [];
  const otherHtml = other.length ? `<div class="section-title">Open</div>` + other.map(contribRow).join("") : "";
  const doneHtml = doneList.length ? disclose(`Done (${doneList.length})`, doneList.map(contribRow).join(""), "repos-done") : "";
  return `${tabBar}
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px">
      <button type="button" class="quiet" data-sync="0"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Sync GitHub</button>
      <button type="button" class="quiet" data-sync="1"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Re-index offline</button>
      <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="sync-digest"> Digest</label>
      <button type="button" class="quiet" data-draft-all ${state.draftAllBusy || isViewer() ? "disabled" : ""}>Draft all specs</button>
      <input type="text" id="sync-scope" placeholder="Scope: owner/name (optional)" aria-label="Sync scope" style="min-width:220px;max-width:300px;flex:1">
    </div>
    ${repoPills}
    ${state.globalActivity ? `<div class="banner" role="status">${esc(state.globalActivity)}</div>` : ""}
    ${contribs.length
      ? `${sections}${otherHtml}${doneHtml}`
      : `<div class="empty">Nothing in the pipeline yet. Sync GitHub to pull in your open PRs and assigned issues.</div>`}
    ${disclose("Add a local issue or feature spec", `
        <form class="stack" id="add-spec" style="margin:0">
          <p class="meta">Public file only. Nothing is posted to GitHub. Put private notes in a document.</p>
          ${field("Title", `<input type="text" name="title" placeholder="Short feature or issue title" required>`)}
          ${field("Repo", `<select name="repo" ${repos.length ? "" : "disabled"}>${repos.map(r => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join("")}</select>`)}
          <div class="inline fields" style="margin:0">
            ${field("Number", `<input type="number" name="number" min="0" placeholder="0 = local" style="width:120px">`)}
            ${field("Kind", `<select name="kind">${options(choices.contrib_kind, "issue")}</select>`)}
            ${field("Method", `<select name="method">${options(choices.method, "spec-kit")}</select>`)}
          </div>
          ${field("Description", `<textarea name="description" placeholder="What and why. No private strategy."></textarea>`)}
          ${field("Acceptance criteria", `<textarea name="criteria" placeholder="One acceptance criterion per line"></textarea>`)}
          <div><button class="primary" type="submit" ${repos.length ? "" : "disabled"}>Add to local cache</button></div>
        </form>`, "repos-add-spec")}`;
}
function wikiTree(nodes, current, depth, pinned, arrange) {
  const q = state.q;
  return (nodes || []).map(node => {
    const active = current === node.slug;
    const matchedChildren = (node.children || []).filter(ch => !q || String(ch.title || ch.slug || "").toLowerCase().includes(q));
    const selfMatch = !q || String(node.title || node.slug || "").toLowerCase().includes(q);
    if (q && !selfMatch && !matchedChildren.length) return "";
    const open = !!q || active || (current && current.startsWith(node.slug + "/"));
    const childList = q ? matchedChildren : (node.children || []);
    const kids = (open && childList.length)
      ? `<div class="wiki-children">${wikiTree(childList, current, depth + 1, pinned, arrange)}</div>` : "";
    const isPinned = (pinned || []).includes(node.slug);
    const controls = arrange
      ? `<span class="wiki-ctl"><button type="button" class="wiki-mini" data-wiki-move="${esc(node.slug)}" data-dir="up" aria-label="Move up">↑</button><button type="button" class="wiki-mini" data-wiki-move="${esc(node.slug)}" data-dir="down" aria-label="Move down">↓</button><button type="button" class="wiki-mini" data-wiki-pin="${esc(node.slug)}" data-pinned="${isPinned ? "1" : "0"}" aria-label="Pin">${isPinned ? "★" : "☆"}</button></span>`
      : "";
    return `<div class="wiki-node"><div class="wiki-node-row"><button type="button" data-wiki-page="${esc(node.slug)}" ${active ? 'aria-current="page"' : ""} style="padding-left:${8 + depth * 14}px">${esc(node.title)}</button>${controls}</div>${kids}</div>`;
  }).join("");
}
function wikiToc(markdown) {
  const rows = [];
  String(markdown || "").split("\n").forEach(line => {
    const match = line.match(/^(#{2,3}) (.+)$/);
    if (match) rows.push({ level: match[1].length, text: match[2] });
  });
  if (rows.length < 2) return "";
  return `<div class="wiki-toc"><div class="section-title">On this page</div>${rows.map(row =>
    `<button type="button" class="linkish meta" data-wiki-heading="${esc(headingId(row.text))}" style="display:block;text-align:left;padding-left:${(row.level - 2) * 12}px">${esc(row.text)}</button>`).join("")}</div>`;
}
function renderWiki() {
  const repos = (state.snap.repos || []).filter(match);
  if (!state.wikiRepo) {
    return `<p class="meta">Choose a repo. Each repo is a space: a home page, a page tree, and the detail behind it.</p>
      <div class="grid">${repos.map(repo => `<button type="button" class="card" data-wiki-open="${esc(repo.id)}" style="display:block;text-align:left">
        <strong>${esc(repo.title)}</strong>
        <div class="meta">${esc(repo.kind)} · ${esc(repo.status)}${repo.url ? " · " + esc(repo.url) : ""}</div>
      </button>`).join("") || `<div class="empty">${state.q ? "No repos match the filter." : "No repos yet. Add one on Repos."}</div>`}</div>`;
  }
  if (!state.wiki) return `<p class="meta">Loading ${esc(state.wikiRepo)}…</p>`;
  const data = state.wiki;
  const page = state.wikiPageData && state.wikiPageData.page;
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  const header = `
    <div class="inline" style="justify-content:space-between;margin-bottom:0">
      <div class="meta">${esc(data.repo.kind)} · ${esc(data.repo.status)}${data.repo.url ? " · " + esc(data.repo.url) : ""}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button type="button" class="quiet" data-wiki-focus aria-pressed="${state.wikiFocus}">${state.wikiFocus ? "Show tree" : "Focus"}</button>
        <button type="button" class="quiet" data-wiki-arrange${ro}>${state.wikiArrange ? "Done arranging" : "Arrange"}</button>
        <button type="button" class="quiet" data-wiki-request-open${ro}>Request a change</button>
        <button type="button" class="quiet" data-wiki-picker>Change repo</button>
      </div>
    </div>
    <form class="inline" id="wiki-search" style="margin:8px 0 6px">
      <input type="search" name="q" value="${esc(state.wikiSearchQ || "")}" placeholder="Search ${esc(data.repo.title)}…" aria-label="Search this repo wiki" style="flex:1;min-width:180px">
      <button type="submit" class="quiet">Search wiki</button>
      ${state.wikiSearchResults !== null ? `<button type="button" class="quiet" data-wiki-search-clear>Clear</button>` : ""}
    </form>
    ${state.wikiSearchResults !== null ? `<div class="panel" style="padding:10px 12px;margin-bottom:10px" data-wiki-search-results>
      <div class="meta" style="margin-bottom:6px">Wiki search “${esc(state.wikiSearchQ)}”: ${state.wikiSearchResults.length} match${state.wikiSearchResults.length === 1 ? "" : "es"}</div>
      ${state.wikiSearchResults.length ? `<div class="list">${state.wikiSearchResults.map(r => `
        <button type="button" class="row" data-open data-type="${esc(r.type)}" data-id="${esc(r.id)}">
          <span><strong>${esc(r.title || objectTitle(r.type, r.id))}</strong><br><small>${esc(r.snippet || "")}</small></span>
          ${chip(TYPE_LABEL[r.type] || r.type)}
        </button>`).join("")}</div>` : `<div class="empty">No matches in this repo.</div>`}
    </div>` : ""}`;
  const requestForm = state.wikiRequestForm ? `
    <form class="stack" id="wiki-request" data-repo="${esc(data.repo.id)}" data-page="${esc(page ? page.path : "")}" style="margin-top:10px">
      <input type="text" name="title" maxlength="200" placeholder="Title (optional)" aria-label="Request title">
      <textarea name="text" required maxlength="4000" placeholder="What should change, and why?" aria-label="Request description"></textarea>
      <div class="inline" style="margin:0">
        <button class="primary" type="submit">Send request</button>
        <button class="quiet" type="button" data-wiki-request-cancel>Cancel</button>
      </div>
    </form>` : "";
  const nav = `<nav class="wiki-nav" aria-label="Wiki pages">${wikiTree(data.tree, page ? page.path : "overview", 0, data.pinned, state.wikiArrange)}</nav>`;
  if (!page) {
    const start = (data.start || []).map(item => {
      const inner = `<strong>${esc(item.title)}</strong><div class="meta">${esc(item.why)}</div>`;
      if (item.slug) return `<button type="button" class="card" data-wiki-page="${esc(item.slug)}" style="display:block;text-align:left">${inner}</button>`;
      if (item.type) return `<button type="button" class="card" data-open data-type="${esc(item.type)}" data-id="${esc(item.id)}" style="display:block;text-align:left">${inner}</button>`;
      return `<div class="card">${inner}</div>`;
    }).join("");
    const groups = (data.tree || []).filter(node => node.slug !== "overview").map(node =>
      `<button type="button" class="card" data-wiki-page="${esc(node.slug)}" style="display:block;text-align:left">
        <strong>${esc(node.title)}</strong>
        <div class="meta">${(node.children || []).length} page${(node.children || []).length === 1 ? "" : "s"}</div></button>`).join("");
    const counts = data.counts || {};
    const recent = (data.recent || []).map(item => {
      const inner = `<span><strong>${esc(item.title)}</strong><br><small>${esc(item.kind)}</small></span><span class="meta">${esc(when(item.when))}</span>`;
      return item.slug
        ? `<button type="button" class="row" data-wiki-page="${esc(item.slug)}">${inner}</button>`
        : `<div class="row">${inner}</div>`;
    }).join("");
    return `${header}${requestForm}
      <div class="wiki${state.wikiFocus ? " wiki-focus" : ""}">
        ${nav}
        <div class="wiki-body">
      <h2 style="font-size:var(--text-2xl);margin-top:6px">${esc(data.repo.title)}</h2>
      <p class="meta" style="max-width:70ch">${inline(data.summary || "No summary yet. Add a sentence to the repo project.")}</p>
      <div class="chips" style="margin:10px 0">
        ${chip((counts.specs_open || 0) + " open specs")}
        ${chip((counts.decisions || 0) + " decisions")}
        ${chip((counts.tasks_open || 0) + " open tasks")}
        ${chip((counts.merged || 0) + " merged")}
      </div>
      <div class="section-title">Start here</div>      <div class="grid">${start || `<div class="empty">Nothing to start with yet.</div>`}</div>
      <div class="section-title">Space pages</div>
      <div class="grid">${groups || `<div class="empty">No pages yet.</div>`}</div>
      <div class="section-title">Recent</div>
      <div class="list">${recent || `<div class="empty">No recent activity.</div>`}</div>
        </div>
      </div>`;
  }
  const crumbs = (page.breadcrumb || []).map(crumb =>
    crumb.slug
      ? `<button type="button" data-wiki-page="${esc(crumb.slug)}">${esc(crumb.title)}</button>`
      : `<button type="button" data-wiki-home>${esc(crumb.title)}</button>`).join("<span>/</span>");
  const labels = (page.labels || []).map(label => chip(label)).join("");
  const meta = [page.updated ? "updated " + when(page.updated) : "", page.author ? "by " + page.author : ""]
    .filter(Boolean).join(" · ");
  const children = (page.children || []).map(item =>
    `<button type="button" class="card" data-wiki-page="${esc(item.slug)}" style="display:block;text-align:left">
      <strong>${esc(item.title)}</strong>
      <div class="meta">${esc(item.meta || "")}</div>
      ${item.blurb ? `<div class="meta" style="margin-top:4px">${inline(item.blurb)}</div>` : ""}
      <div class="chips" style="margin-top:6px">${(item.labels || []).map(label => chip(label)).join("")}</div>
    </button>`).join("");
  return `${header}${requestForm}
    <div class="wiki-crumb">${crumbs}</div>
    <div class="wiki${state.wikiFocus ? " wiki-focus" : ""}">
      ${nav}
      <div class="wiki-body">
        <div style="display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap">
          <h2 style="font-size:var(--text-xl);margin:0">${esc(page.title)}</h2>
          ${page.source_type && page.source_id ? `<button type="button" class="quiet" data-wiki-edit-source data-type="${esc(page.source_type)}" data-id="${esc(page.source_id)}"${ro}>Edit source</button>` : ""}
        </div>
        <div class="meta">${esc(meta)}</div>
        ${labels ? `<div class="chips" style="margin:8px 0">${labels}</div>` : ""}
        ${page.path.startsWith("requests/") && (page.labels || []).includes("open")
          ? `<button type="button" class="quiet" data-wiki-close-request="${esc(page.path.split("/")[1])}" style="margin-bottom:8px">Mark request done</button>`
          : ""}
        ${wikiToc(page.markdown)}
        ${page.markdown ? `<div class="reader-body">${renderMarkdown(page.markdown)}</div>` : ""}
        ${children ? `<div class="section-title">Child pages</div><div class="grid">${children}</div>` : ""}
        ${!page.markdown && !children ? `<div class="empty">Nothing here yet.</div>` : ""}
      </div>
    </div>`;
}

function renderInbox() {
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  const allItems = state.snap.inbox.filter(match);
  const kinds = ["", "decision", "glossary", "rule", "note"];
  const items = state.inboxKind ? allItems.filter(item => (item.kind || "note") === state.inboxKind) : allItems;
  const kindPills = `<div class="pill-bar" role="group" aria-label="Filter inbox by kind" style="margin-bottom:10px">
    ${kinds.map(k => {
      const count = k ? allItems.filter(item => (item.kind || "note") === k).length : allItems.length;
      const label = k ? k[0].toUpperCase() + k.slice(1) : "All";
      return `<button type="button" class="pill-btn" data-inbox-kind="${esc(k)}" aria-pressed="${state.inboxKind === k}">${esc(label)} (${count})</button>`;
    }).join("")}
  </div>`;
  return `
    <form class="stack" id="capture" style="margin-bottom:12px">
      <input type="text" name="title" placeholder="Capture a thought" required maxlength="200" aria-label="Capture title"${ro}>
      <div class="inline" style="margin:0">
        <textarea name="body" maxlength="20000" placeholder="Optional detail. Lands in inbox/ for triage — not in a contribution file." aria-label="Capture body" style="min-height:44px;flex:1"${ro}></textarea>
        <button class="primary" type="submit"${ro}>Drop in inbox</button>
      </div>
    </form>
    ${kindPills}
    <div class="panel-head"><span class="section-title" style="margin:0">Waiting</span><span class="meta">${items.length}</span></div>
    ${items.length ? `<div class="list">${items.map(item => `
      <div class="card" style="display:block">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px">
          <div style="min-width:0">
            <button type="button" class="linkish" data-open data-type="inbox" data-id="${esc(item.name)}">${esc(item.title || item.name)}</button>
            ${item.kind ? chip(item.kind) : ""}
            ${item.preview ? `<p class="inbox-preview">${esc(item.preview)}</p>` : ""}
            <div class="meta" style="margin-top:4px">${esc(item.name)} · ${esc(item.updated)} · ${esc(formatBytes(item.bytes))}</div>
          </div>
          <button class="danger" type="button" data-delete-inbox="${esc(item.name)}" aria-label="Delete ${esc(item.title || item.name)}"${ro}>Delete</button>
        </div>
        <form class="inline" data-triage="${esc(item.name)}" style="margin-top:10px;margin-bottom:0">
          <select name="type" aria-label="File destination for ${esc(item.title || item.name)}"${ro}>
            <option value="document">Document</option>
            <option value="meeting">Meeting</option>
            <option value="task" ${state.snap.projects.length ? "" : "disabled"}>Task</option>
          </select>
          <select name="project" aria-label="Project for ${esc(item.title || item.name)}"${ro}>${projectOptions()}</select>
          <input type="text" name="title" placeholder="Override title (optional)" aria-label="Filed title for ${esc(item.title || item.name)}" style="min-width:160px;flex:1;max-width:260px"${ro}>
          <button class="primary" type="submit"${ro}>File</button>
        </form>
      </div>`).join("")}</div>` : `<div class="empty">${state.inboxKind ? "No " + esc(state.inboxKind) + " items in inbox." : "Inbox is clear."}</div>`}
    ${disclose("Import a file",
      `<form class="inline" id="import-inbox" style="margin:0">
        <input type="file" name="file" accept=".eml,.ics,.md,.txt" required aria-label="Import a file"${ro}>
        <button class="quiet" type="submit"${ro}>Import to inbox</button>
        <span class="meta">.eml, .ics, .md, or .txt. Local only.</span>
      </form>`, "inbox-import")}`;
}
function renderImprovements() {
  const items = (state.snap.improvements || []).filter(match);
  const typeLabel = t => ({ "eval-case": "Eval case", "pipeline-eval": "Pipeline eval", "prompt": "Prompt", "code": "Code" }[t] || t);
  const typeTone = t => ({ "eval-case": "done", "prompt": "review", "code": "doing" }[t] || "");
  return `
    <p class="meta">The model proposes a concrete change (an eval case, a prompt, or a code fix). Accept applies the data types directly and files a task for code; reject dismisses; edit rewrites the change before you accept.</p>
    <div class="section-title">Proposed${items.length ? ` (${items.length})` : ""}</div>
    ${items.length ? `<div class="list">${items.map(item => `
      <div class="card" style="display:block">
        <div class="inline" style="margin:0;align-items:baseline">
          <strong>${esc(item.title)}</strong>
          ${chip(typeLabel(item.improvement_type), typeTone(item.improvement_type))}
          ${item.source ? `<span class="meta">from ${esc(item.source)}</span>` : ""}
        </div>
        ${item.rationale ? `<p class="meta" style="margin:6px 0 0">${esc(item.rationale)}</p>` : ""}
        <details class="disclose" style="margin-top:8px">
          <summary>Proposed change</summary>
          <pre class="meta" style="white-space:pre-wrap">${esc(item.change)}</pre>
        </details>
        <div class="inline" style="margin-top:8px">
          <button type="button" class="primary" data-improve-accept="${esc(item.name)}"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Accept</button>
          <button type="button" class="quiet" data-improve-edit="${esc(item.name)}"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Edit</button>
          <button type="button" class="quiet" data-improve-reject="${esc(item.name)}"${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Reject</button>
        </div>
      </div>`).join("")}</div>` : `<div class="empty">No proposed improvements. The model proposes them during a build when it notices a durable change worth making.</div>`}`;
}
function renderFactories() {
  const rank = ["weekly-contribution-digest", "weekly-project-status", "feature-builder", "context-maintenance"];
  const BLURBS = {
    "weekly-contribution-digest": "A weekly digest of your GitHub contributions in flight.",
    "weekly-project-status": "A status update for one project.",
    "feature-builder": "Turns an approved spec into a branch and PR.",
    "context-maintenance": "A triage note for the inbox, broken relations, stale objects, and duplicates.",
  };
  const NEEDS = {project: "a project", contribution: "an approved spec", none: "no input (whole cache)"};
  const factories = state.snap.factories
    .filter(f => match({title: f.name, id: f.name}))
    .sort((a, b) => (rank.indexOf(a.name) + 1 || 99) - (rank.indexOf(b.name) + 1 || 99) || a.name.localeCompare(b.name));
  const panels = factories.map(f => {
    const prod = (f.prompts || []).find(p => p.status === "production");
    const draftBox = `<label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="generate" value="1"> Draft with model</label>`;
    let form = "";
    if (f.needs === "contribution") {
      form = `<p class="meta">Draft → Approve → Build → Publish all live on the <button type="button" class="linkish" data-nav="repos">Pipeline &amp; Repos</button> tab. Use this panel for prompts, evals, and run history.</p>`;
    } else if (f.needs === "project") {
      const opts = state.snap.projects.map(p => `<option value="${esc(p.id)}">${esc(p.title)}</option>`).join("");
      form = `<p class="meta">Assembles a local shadow bundle. Check Draft with model to write output.md. Nothing is posted to GitHub.</p>
        <form class="inline" data-factory="${esc(f.name)}" data-needs="project">
          <select name="project" aria-label="Project for ${esc(f.name)}">${opts}</select>
          ${draftBox}
          <button class="primary" type="submit">Assemble shadow</button></form>`;
    } else {
      form = `<p class="meta">Assembles a local shadow bundle. Check Draft with model to write output.md. Nothing is posted to GitHub.</p>
        <form class="inline" data-factory="${esc(f.name)}" data-needs="none">
          ${draftBox}
          <button class="primary" type="submit">Assemble shadow</button></form>`;
    }
    const runs = (f.recent_runs || []).map(r =>
      `<div class="meta"><button type="button" class="linkish" data-run-open="${esc(r.id)}">${esc(when(r.created))} · ${esc(r.mode)} · ${esc(r.verdict)}</button></div>`
    ).join("");
    const report = state.evals[f.name];
    const outcomeTone = o => ({ improved: "done", pass: "done", unchanged: "review", regression: "fail", fail: "fail", missing_evidence: "doing" }[o] || "");
    const evalsBox = report ? `<div class="panel" style="padding:12px 14px;margin-top:10px">
      <strong>Evals${report.version ? " for " + esc(report.version) : ""}${report.previous_version ? " vs " + esc(report.previous_version) : ""}</strong>
      ${report.spec_gates?.cases ? `<p class="meta">Spec gates: ${report.spec_gates.passed}/${report.spec_gates.cases} passed</p>` : ""}
      ${report.check_problems?.length ? `<ul>${report.check_problems.map(problem => `<li>${esc(problem)}</li>`).join("")}</ul>` : ""}
      <div class="list" style="margin-top:8px">${report.cases.map(c => {
        const cur = c.runs ? `${c.passes}/${c.runs} passed (${(c.pass_rate * 100).toFixed(1)}%)` : "No result";
        const prev = c.previous ? (c.previous.runs ? ` · vs ${esc(c.previous.version)}: ${c.previous.passes}/${c.previous.runs} (${(c.previous.pass_rate * 100).toFixed(1)}%)` : ` · vs ${esc(c.previous.version)}: no result`) : "";
        const badge = c.outcome ? chip(c.outcome.replace("_", " "), outcomeTone(c.outcome)) : "";
        return `<div class="row">
        <span id="eval-case:${esc(f.name)}:${esc(c.id)}"><strong>${esc(c.title)}</strong> ${badge}<br><small>${esc(c.id)} · ${cur}${prev}</small></span>
        <form class="inline" action="/api/eval/judge" method="post" aria-labelledby="eval-case:${esc(f.name)}:${esc(c.id)}" data-eval-judge="${esc(c.id)}" data-eval-factory="${esc(f.name)}" data-version="${esc(report.version || "")}">
          <label for="eval-runs:${esc(f.name)}:${esc(c.id)}">Runs</label>
          <input id="eval-runs:${esc(f.name)}:${esc(c.id)}" name="runs" type="number" min="1" max="${report.max_judge_runs}" step="1" value="1" required style="width:5em">
          <button type="submit" class="quiet">Judge</button>
        </form>
      </div>`;
      }).join("") || `<div class="empty">No eval cases.</div>`}</div>
      <p class="meta">${report.previous_version ? `Comparing against ${esc(report.previous_version)}: promotion requires no regressions and recorded evidence for every case.` : "Promotion needs passing evidence and no recorded failures for every case at that version."}</p>
      ${report.pipeline ? `<div class="list" style="margin:8px 0">
        <div class="meta"><strong>Code-pipeline replay:</strong> ${report.pipeline.passed}/${report.pipeline.total} passed</div>
        ${(report.pipeline.cases || []).map(c => `<div class="row">
          <span><strong>${esc(c.title)}</strong><br><small>${esc(c.id)}${c.source ? " · " + esc(c.source) : ""}${c.prompt_version ? " · " + esc(c.prompt_version) : ""} · checks ${c.checks_passed ? "pass" : "fail"} · diff ${c.diff_lines}/${c.max_diff_lines} lines${c.elapsed_ms ? " · " + c.elapsed_ms + " ms" : ""} · ${esc(c.human_acceptance)}</small>${c.check_excerpt && !c.passed ? `<br><small class="meta">${esc(c.check_excerpt.slice(0, 180))}</small>` : ""}</span>
          ${chip(c.passed ? "pass" : "fail", c.passed ? "done" : "blocked")}
        </div>`).join("")}
      </div>` : ""}
      <div class="inline" style="margin-top:8px">
        ${f.name === "feature-builder" ? `<button type="button" class="quiet" data-eval-replay="${esc(f.name)}">Replay pipeline evals</button><label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="eval-replay-live"> Live model</label><select id="eval-replay-role" aria-label="Live replay role" style="width:auto"><option value="build">build</option><option value="draft">draft</option><option value="review">review</option></select>` : ""}
        <button type="button" class="quiet" data-eval-close="${esc(f.name)}">Close evals</button>
      </div>
    </div>` : "";
    return `<div class="panel" style="padding:14px 16px;margin-bottom:12px">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap">
        <strong>${esc(f.name)}</strong>
        <div class="chips">${chip(prod ? prod.version + " production" : "no prompt", prod ? "done" : "")}${chip(f.evals + " evals")}</div>
      </div>
      <p class="meta" style="margin:4px 0 8px">${esc(f.blurb || BLURBS[f.name] || "Custom factory.")} Needs: ${NEEDS[f.needs] || f.needs}.</p>
      ${form}
      <form class="inline" data-promote="${esc(f.name)}" style="margin-top:8px">
        <select name="version" aria-label="Prompt version for ${esc(f.name)}">${(f.prompts || []).map(p => `<option value="${esc(p.version)}" ${prod && prod.version === p.version ? "selected" : ""}>${esc(p.version)}${prod && prod.version === p.version ? " (production)" : ""}</option>`).join("")}</select>
        <button class="quiet" type="submit" data-promote-button ${prod ? "disabled" : ""}>Promote prompt</button>
        <button type="button" class="quiet" data-evals="${esc(f.name)}">Check evals</button>
        ${f.shipped ? "" : `<button type="button" class="danger" data-factory-delete="${esc(f.name)}">Delete</button>`}
      </form>
      ${evalsBox}
      ${runs || `<div class="meta">No runs yet.</div>`}
    </div>`;
  }).join("") || `<div class="empty">No factories.</div>`;
  const bgJobs = (state.tasksList || []).slice(0, 10);
  const bgJobsBox = bgJobs.length ? disclose(`Background jobs (${bgJobs.length})`, `
    <div class="stack">${bgJobs.map(t => {
      const mText = formatTaskMetrics(t);
      const tone = t.status === "done" ? "done" : (t.status === "running" ? "doing" : "fail");
      return `<div class="row" style="justify-content:space-between;gap:8px">
        <div style="min-width:0">
          <strong>${esc(t.kind)}</strong> <span class="meta">${esc(t.target)}</span>
          <div class="meta">${esc(t.elapsed)}s${mText ? " · " + esc(mText) : ""}${t.error ? " · " + esc(t.error) : ""}</div>
        </div>
        <div style="display:flex;gap:6px;align-items:center">
          ${chip(t.status, tone)}
          ${t.status === "running" ? `<button type="button" class="danger" data-cancel-task="${esc(t.id)}">Cancel</button>` : ""}
        </div>
      </div>`;
    }).join("")}</div>`, "factories-bg-jobs") : "";
  return `
    <p class="meta" style="margin-bottom:12px">A factory is a named pipeline: assemble a context bundle → draft → review → deliver. Factories draft locally. Only the build lifecycle on Pipeline &amp; Repos publishes to GitHub, and it asks first.</p>
    ${state.globalActivity ? `<div class="banner" role="status">${esc(state.globalActivity)}</div>` : ""}
    ${bgJobsBox}
    ${panels}
    ${disclose("Watch · create a custom factory",
      `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <button type="button" class="quiet" data-watch>Watch now</button>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center">Workers <input type="number" id="watch-workers" min="1" max="8" value="1" style="width:4em"></label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="watch-publish"> Publish</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="watch-merge"> Merge</label>
        <button type="button" class="quiet" data-watch-build ${state.watchBuildBusy || isViewer() ? "disabled" : ""}>Watch and build</button>
        <span class="meta">Watch assembles bundles for watched repos. Watch and build uses the model, runs checks, and commits locally (or publishes/merges when checked and permitted).</span>
      </div>
      <form class="stack" id="new-factory" style="margin:0">
        <div class="section-title">New factory</div>
        <p class="meta">A custom factory reads a project (its tasks, documents, and meetings). Trigger, autonomy ceiling, and checks live on the repo, not here.</p>
        <input type="text" name="name" placeholder="factory-name" required maxlength="40" pattern="[a-z][a-z0-9-]*" aria-label="New factory name">
        <input type="text" name="title" placeholder="What it drafts (one line)" required maxlength="80" aria-label="New factory title">
        <div><button class="primary" type="submit">Create factory</button></div>
      </form>
      <form class="stack" id="log-run" style="margin:12px 0 0">
        <div class="section-title">Log a manual run</div>
        <div class="inline">
          <select name="factory" aria-label="Factory for manual run">${factories.map(f => `<option value="${esc(f.name)}">${esc(f.name)}</option>`).join("")}</select>
          <input type="text" name="task" placeholder="task or contribution ref" required aria-label="Task reference">
          <select name="project" aria-label="Project for manual run"><option value="">No project</option>${state.snap.projects.map(p => `<option value="${esc(p.id)}">${esc(p.title)}</option>`).join("")}</select>
          <input type="text" name="prompt_version" placeholder="v1" value="v1" required style="width:6em" aria-label="Prompt version">
          <select name="mode" aria-label="Run mode"><option value="shadow">shadow</option><option value="live">live</option></select>
          <select name="verdict" aria-label="Run verdict"><option value="pending">pending</option><option value="approved">approved</option><option value="rejected">rejected</option><option value="pass">pass</option><option value="fail">fail</option></select>
        </div>
        <textarea name="output" rows="2" placeholder="Optional run output text" aria-label="Run output"></textarea>
        <div><button class="quiet" type="submit">Log run</button></div>
      </form>`, "factories-watch-new")}`;
}

function renderSettings() {
  const d = state.snap.deployment || {deployment: "single", token_set: false, bind: "127.0.0.1", port: 8765};
  const m = state.snap.model || {configured: false, key_set: false, provider: "", name: "", base_url: "", key_env: "STEAD_MODEL_API_KEY"};
  const actors = (state.snap.actors || []).filter(match);
  const pv = state.snap.model_profiles || {profiles: {}, roles: {}, legacy_build: false, legacy_reviewer: false};
  const stopped = !!state.snap.factory_stopped;
  const shown = state.settingsToken
    ? `<div class="banner"><span>New access token, shown once: <code>${esc(state.settingsToken)}</code></span><button type="button" class="quiet" data-copy="${esc(state.settingsToken)}" data-copy-label="Access token">Copy</button></div>`
    : "";
  const accountShown = state.accountPassword
    ? `<div class="banner"><span>Password for ${esc(state.accountName)}, shown once: <code>${esc(state.accountPassword)}</code></span><button type="button" class="quiet" data-copy="${esc(state.accountPassword)}" data-copy-label="Password">Copy</button></div>`
    : "";
  const opt = (value, label) => `<option value="${value}" ${m.provider === value ? "selected" : ""}>${label}</option>`;
  const TABS = [
    ["models", "Models"],
    ["factory", "Factory & Schedules"],
    ["metrics", "Metrics"],
    ["server", "Server & People"],
    ["maintenance", "Maintenance"],
  ];
  const tab = TABS.some(t => t[0] === state.settingsTab) ? state.settingsTab : "models";
  const tabBar = `
    <div class="tablist" role="tablist" focusgroup="tablist nomemory" aria-label="Settings sections">
      ${TABS.map(([id, label]) =>
        `<button type="button" role="tab" id="stab-${id}" data-settings-tab="${id}" aria-selected="${tab === id}" ${tab === id ? 'tabindex="0" focusgroupstart' : 'tabindex="-1"'}>${esc(label)}</button>`
      ).join("")}
    </div>`;

  let body = "";
  if (tab === "models") {
    body = `
    <div class="section-title" style="margin-top:0">Default model</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>${m.configured ? esc(m.provider) + " · " + esc(m.name) : "No model configured"}</strong>
      <p class="meta">Factories stay offline until you check Draft with model. Key ${m.key_set ? "set (" + esc(m.key_from) + ")" : "not set"}. Prefer ${esc(m.key_env)}. It is never written into context/.</p>
      <form class="stack" id="set-model">
        <div class="settings-grid">
          ${field("Provider", `<select name="provider">${(state.snap.choices.model_provider || []).map(p => opt(p.id, p.label)).join("")}</select>`)}
          ${field("Model name", `<input type="text" name="name" placeholder="e.g. llama3.1:8b" required value="${esc(m.name)}">`)}
          ${field("Base URL <span class=\"meta\">optional</span>", `<input type="text" name="base_url" placeholder="Endpoint /v1 address" value="${esc(m.base_url)}">`)}
          ${field("API key env <span class=\"meta\">optional</span>", `<input type="text" name="api_key_env" placeholder="STEAD_MODEL_API_KEY" value="${esc(m.key_env || "")}">`)}
          ${field("Call timeout, seconds <span class=\"meta\">optional</span>", `<input type="text" name="call_timeout" inputmode="numeric" placeholder="300" value="${esc(m.call_timeout || "")}">`)}
          ${field("Context window, tokens <span class=\"meta\">optional</span>", `<input type="text" name="context" inputmode="numeric" placeholder="0 = unset" value="${esc(m.context || "")}">`)}
          ${field("Max output tokens <span class=\"meta\">optional</span>", `<input type="number" name="max_tokens" min="1" placeholder="8192" value="${esc(m.max_tokens || "")}">`)}
          ${field("Input $/1M <span class=\"meta\">optional</span>", `<input type="number" name="input_price" min="0" step="0.01" placeholder="0" value="${esc(m.input_price_per_mtok || "")}">`)}
          ${field("Output $/1M <span class=\"meta\">optional</span>", `<input type="number" name="output_price" min="0" step="0.01" placeholder="0" value="${esc(m.output_price_per_mtok || "")}">`)}
        </div>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="prompt_caching" value="1"${m.prompt_caching ? " checked" : ""}> Enable Anthropic prompt caching</label>
        ${field("API key", `<input type="password" name="api_key" placeholder="Leave blank to keep the saved key" autocomplete="off">`)}
        <div class="inline" style="margin:4px 0 0">
          <button class="primary" type="submit">Save model</button>
          <button type="button" class="quiet" data-model-test>Test connection</button>
          <button type="button" class="quiet" data-model-bench>Bench model</button>
          <button type="button" class="quiet" data-model-bench-history>Compare history</button>
          <select id="model-bench-role" aria-label="Bench role" style="width:auto">
            ${(Object.keys(pv.roles || {}).length ? Object.keys(pv.roles) : ["build", "draft", "review", "address", "judge"]).map(r => `<option value="${esc(r)}">${esc(r)}</option>`).join("")}
          </select>
          <select id="model-bench-suite" aria-label="Bench suite" style="width:auto">
            <option value="all">all checks</option>
            <option value="core">core protocol</option>
            <option value="role">role contracts</option>
          </select>
          <input type="number" id="model-bench-timeout" min="1" placeholder="timeout s" aria-label="Bench timeout seconds" style="width:96px">
          <button type="button" class="quiet" data-model-list>List models</button>
        </div>
      </form>
      <div class="meta" id="model-test-result" style="margin-top:6px"></div>
      ${state.benchHistory ? (() => {
        const comp = state.benchHistory.comparison || [];
        const hist = (state.benchHistory.history || []).slice(0, 10);
        const compTable = comp.length ? `<div style="margin-top:10px"><strong>Profile comparison</strong>
          <table class="metrics-table" style="margin-top:4px"><thead><tr><th>Role</th><th>Profile / Provider</th><th>Model</th><th>Score</th><th>Latency</th><th>Status</th></tr></thead><tbody>
          ${comp.map(x => `<tr><td>${esc(x.role)}</td><td>${esc(x.profile || x.provider || "default")}</td><td>${esc(x.model || "—")}</td><td>${x.passed}/${x.total}</td><td>${x.total_ms || 0} ms</td><td>${chip(x.ready ? "READY" : "NOT READY", x.ready ? "done" : "fail")}</td></tr>`).join("")}
          </tbody></table></div>` : `<p class="meta" style="margin-top:8px">No benchmark comparisons recorded yet.</p>`;
        const histTable = hist.length ? `<div style="margin-top:10px"><strong>Recent benchmark runs</strong>
          <table class="metrics-table" style="margin-top:4px"><thead><tr><th>When</th><th>Role</th><th>Suite</th><th>Model</th><th>Score</th><th>Status</th></tr></thead><tbody>
          ${hist.map(x => `<tr><td>${esc(when(x.timestamp || ""))}</td><td>${esc(x.role)}</td><td>${esc(x.suite || "core")}</td><td>${esc(x.model || "—")}</td><td>${x.passed}/${x.total}</td><td>${chip(x.ready ? "READY" : "NOT READY", x.ready ? "done" : "fail")}</td></tr>`).join("")}
          </tbody></table></div>` : "";
        return compTable + histTable;
      })() : ""}
    </div>
    <div class="section-title">Model profiles &amp; role bindings</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <p class="meta" id="model-role-help">Bind jobs to saved connections: <strong>build</strong> = implementation · <strong>draft</strong> = spec/plan · <strong>review</strong> = independent review · <strong>address</strong> = review fixes · <strong>judge</strong> = factory evals. Without a judge binding, evals use the build model.</p>
      <div class="settings-grid" style="margin:10px 0">
        ${Object.keys(pv.roles || {}).map(role =>
          field(role, `<select id="model-role-${esc(role)}" data-model-role="${esc(role)}" ${role === "judge" ? 'aria-describedby="model-role-help"' : ""}>
            <option value="">${role === "judge" ? "Use build model" : "default"}</option>
            ${Object.keys(pv.profiles || {}).map(p => `<option value="${esc(p)}" ${(pv.roles || {})[role] === p ? "selected" : ""}>${esc(p)}</option>`).join("")}
          </select>`)).join("")}
      </div>
      <div class="chips" style="margin:10px 0">
        ${Object.entries(pv.profiles || {}).map(([name, p]) => `<span class="chip">${esc(name)} · ${esc(p.provider)} ${esc(p.name)} <button type="button" class="quiet" data-model-edit="${esc(name)}" aria-label="Edit ${esc(name)}" style="min-height:24px;padding:0 6px;margin-left:4px">edit</button> <button type="button" class="danger" data-model-remove="${esc(name)}" aria-label="Remove ${esc(name)}" style="min-height:24px;padding:0 6px">remove</button></span>`).join("") || `<span class="meta">No saved profiles yet.</span>`}
      </div>
      <form class="stack" id="add-model" style="margin-top:12px">
        ${field("Profile name", `<input type="text" name="profile" placeholder="e.g. local-fast" required>`)}
        <div class="settings-grid">
          ${field("Provider", `<select name="provider">${(state.snap.choices.model_provider || []).map(p => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("")}</select>`)}
          ${field("Model name", `<input type="text" name="name" placeholder="e.g. gpt-4.1-mini" required>`)}
          ${field("Base URL <span class=\"meta\">optional</span>", `<input type="text" name="base_url" placeholder="Endpoint /v1 address">`)}
          ${field("API key env <span class=\"meta\">optional</span>", `<input type="text" name="api_key_env" placeholder="STEAD_MODEL_API_KEY">`)}
          ${field("Call timeout, seconds <span class=\"meta\">optional</span>", `<input type="text" name="call_timeout" inputmode="numeric" placeholder="300">`)}
          ${field("Context window, tokens <span class=\"meta\">optional</span>", `<input type="text" name="context" inputmode="numeric" placeholder="0 = unset">`)}
          ${field("Max output tokens <span class=\"meta\">optional</span>", `<input type="number" name="max_tokens" min="1" placeholder="8192">`)}
          ${field("Input $/1M <span class=\"meta\">optional</span>", `<input type="number" name="input_price" min="0" step="0.01" placeholder="0">`)}
          ${field("Output $/1M <span class=\"meta\">optional</span>", `<input type="number" name="output_price" min="0" step="0.01" placeholder="0">`)}
        </div>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="prompt_caching" value="1"> Enable Anthropic prompt caching</label>
        ${field("API key", `<input type="password" name="api_key" placeholder="Leave blank to keep the saved key" autocomplete="off">`)}
        <div><button class="quiet" type="submit">Save profile</button></div>
      </form>
    </div>`;
  } else if (tab === "factory") {
    const fReach = (state.snap.factory || {}).reach || "shadow";
    body = `
    <div class="section-title" style="margin-top:0">Factory defaults &amp; kill switch</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
        <strong>Software factory</strong>
        ${chip(stopped ? "Builds stopped" : "Builds active", stopped ? "fail" : "done")}
      </div>
      <p class="meta">Install default is <strong>${esc((state.snap.factory || {}).trigger || "on-demand")}</strong> / <strong>${esc(reachLabel(fReach))}</strong> (${esc(REACH_DESC[fReach] || "")}). A repo can set a lower ceiling or opt into Deliver (merge) explicitly. Saving defaults pushes nothing.</p>
      <form class="inline fields" id="set-factory">
        ${field("Trigger", `<select name="trigger">${options(state.snap.choices.factory_trigger, (state.snap.factory || {}).trigger || "on-demand")}</select>`)}
        ${field("Default autonomy", `<select name="reach">${reachOptions(state.snap.choices.factory_reach_install, fReach)}</select>`)}
        ${field("Build minutes", `<input type="number" name="build_minutes" min="1" max="1440" placeholder="240" value="${esc((state.snap.factory || {}).build_minutes || 240)}" style="width:6.5em">`)}
        ${field("Builds/day", `<input type="number" name="max_builds_per_day" min="0" max="100" placeholder="3" value="${esc((state.snap.factory || {}).max_builds_per_day ?? 3)}" style="width:5.5em">`)}
        ${field("Max tokens", `<input type="number" name="max_tokens_per_build" min="0" placeholder="10000000" value="${esc((state.snap.factory || {}).max_tokens_per_build ?? 10000000)}" style="width:7.5em">`)}
        ${field("Max USD", `<input type="number" name="max_cost_per_build_usd" min="0" step="0.01" placeholder="0" value="${esc((state.snap.factory || {}).max_cost_per_build_usd ?? 0)}" style="width:5.5em">`)}
        ${field("Max USD/day", `<input type="number" name="max_spend_per_day_usd" min="0" step="0.01" placeholder="0" value="${esc((state.snap.factory || {}).max_spend_per_day_usd ?? 0)}" style="width:5.5em">`)}
        ${field("Max USD/mo", `<input type="number" name="max_spend_per_month_usd" min="0" step="0.01" placeholder="0" value="${esc((state.snap.factory || {}).max_spend_per_month_usd ?? 0)}" style="width:5.5em">`)}
        <button class="primary" type="submit">Save factory default</button>
      </form>
      ${state.snap.spend ? `<p class="meta">Cumulative spend: $${Number(state.snap.spend.day_usd || 0).toFixed(4)} today · $${Number(state.snap.spend.month_usd || 0).toFixed(4)} this month (${Number(state.snap.spend.month_tokens || 0).toLocaleString()} tokens).</p>` : ""}
      <div class="inline" style="margin-top:8px;margin-bottom:0">
        ${stopped
          ? `<button type="button" class="primary" data-start>Resume builds</button>`
          : `<button type="button" class="danger" data-stop>Stop builds</button>`}
        <span class="meta">${stopped ? "Builds are paused between steps (.stead-stop is present)." : "Stop halts active builds and watched runs between steps."}</span>
      </div>
    </div>
    <div class="section-title">Schedules &amp; capture webhook</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Weekly job</strong>
      <p class="meta">Read-only sync, a digest if the cache changed, a maintenance draft${state.scheduleProject ? ", and " + esc(projectName(state.scheduleProject)) + "'s status" : ""}. Nothing is pushed.</p>
      <div class="inline fields" style="margin:0">
        ${field("Status project", `<select id="schedule-project"><option value="">No status project</option>${state.snap.projects.map(p => `<option value="${esc(p.id)}" ${state.scheduleProject === p.id ? "selected" : ""}>${esc(p.title)}</option>`).join("")}</select>`)}
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="schedule-watch"> Watch</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="schedule-merge"> Merge</label>
        <button type="button" class="quiet" data-schedule="show">Show command</button>
        <button type="button" class="quiet" data-schedule="install" ${(state.snap.schedule || {}).platform === "windows" ? "" : "disabled"}>Install on Windows</button>
      </div>
      ${state.scheduleText ? `<pre style="overflow:auto;margin-top:8px"><code>${esc(state.scheduleText)}</code></pre>` : ""}
    </div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Monitor cadence</strong>
      <p class="meta">Read-only sync, auto-draft of new specs, then a watched build + publish. Nothing merges unless the repo ceiling is Deliver (merge).</p>
      <div class="inline fields" style="margin:0">
        ${field("Interval", `<select id="schedule-interval">
          <option value="">Off</option>
          <option value="hourly">Hourly</option>
          <option value="daily">Daily</option>
        </select>`)}
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="monitor-merge"> Allow merge</label>
        <button type="button" class="quiet" data-monitor="show">Show command</button>
        <button type="button" class="quiet" data-monitor="install" ${(state.snap.schedule || {}).platform === "windows" ? "" : "disabled"}>Install on Windows</button>
      </div>
    </div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Scheduled job health</strong>
      <p class="meta">Local last-run status for weekly and monitor jobs (offline metadata in <code>private/schedule-health.jsonl</code>).</p>
      ${(() => {
        const sh = state.snap.schedule_health || {jobs: {}, healthy: true};
        const rows = Object.values(sh.jobs || {}).map(j => {
          const badge = !j.total_runs ? chip("no runs")
            : j.last_ok ? chip("ok", "done")
            : chip(`failed (${j.consecutive_failures})`, "blocked");
          const detail = !j.total_runs ? "No runs recorded yet."
            : `Last run: ${esc(when(j.last_run))} · ${j.total_runs} run(s)${j.last_error && !j.last_ok ? " · " + esc(j.last_error) : ""}`;
          return `<div class="row"><span><strong>${esc(j.job)}</strong><br><small>${detail}</small></span>${badge}</div>`;
        }).join("");
        return `<div class="list">${rows || '<div class="empty">No scheduled jobs recorded.</div>'}</div>`;
      })()}
    </div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Capture webhook</strong>
      <p class="meta">${(state.snap.hook || {}).set ? "A webhook token is set. POST /hook accepts X-Stead-Hook, GitHub X-Hub-Signature-256, or GitLab X-Gitlab-Token." : "No webhook token. Enable it to accept Stead, GitHub, or GitLab webhooks into inbox/."} It never runs a factory.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="quiet" data-hook>${(state.snap.hook || {}).set ? "Rotate webhook token" : "Enable webhook"}</button>
        ${(state.snap.hook || {}).set ? `<button type="button" class="danger" data-hook-revoke>Revoke webhook</button>` : ""}
      </div>
      ${state.hookToken ? `<div class="banner" style="margin-top:8px"><span>Webhook token, shown once: <code>${esc(state.hookToken)}</code></span><button type="button" class="quiet" data-copy="${esc(state.hookToken)}" data-copy-label="Webhook token">Copy</button></div>` : ""}
    </div>`;
  } else if (tab === "metrics") {
    body = `
    <div class="section-title" style="margin-top:0">Build ledger</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Build outcomes &amp; correctness</strong>
      <p class="meta">Track how many specs were built, merged, verified correct, or failed. Mark recent builds to keep your accuracy rate honest.</p>
      <div class="inline fields" style="margin:0">
        ${field("Repo ID <span class=\"meta\">optional</span>", `<input type="text" id="metrics-repo" placeholder="e.g. repo-org-name" style="max-width:220px">`)}
        ${field("Since <span class=\"meta\">optional</span>", `<input type="text" id="metrics-since" placeholder="YYYY-MM-DD" style="max-width:170px">`)}
        <button type="button" class="primary" data-metrics>Load metrics</button>
      </div>
      <div id="metrics-result" style="margin-top:12px"></div>
    </div>`;
  } else if (tab === "server") {
    body = `
    <div class="section-title" style="margin-top:0">Deployment mode</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>${d.deployment === "multi" ? "Shared server" : "This computer (local only)"}</strong>
      <p class="meta">Bind ${esc(d.bind)} · port ${esc(d.port)} · token ${d.token_set ? "set" : "not set"} · ${(state.snap.accounts || []).length} sign-in${(state.snap.accounts || []).length === 1 ? "" : "s"}${state.snap.signed_in ? " · signed in as " + esc(state.snap.signed_in) : ""} · TLS ${location.protocol === "https:" || state.snap.tls_configured ? "enabled" : "off (use --tls-cert/--tls-key or reverse proxy)"}${(state.snap.trusted_proxies || []).length ? " · trusted proxies: " + esc(state.snap.trusted_proxies.join(", ")) : ""}. Local mode stays on this machine; shared server asks each person to sign in.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="${d.deployment !== "multi" ? "primary" : "quiet"}" data-deploy="single">Use this computer</button>
        <button type="button" class="${d.deployment === "multi" ? "primary" : "quiet"}" data-deploy="multi">Use a shared server</button>
        <button type="button" class="quiet" data-rotate-token ${d.deployment === "multi" ? "" : "disabled"}>Rotate token</button>
        ${d.deployment === "multi" && state.snap.signed_in ? `<button type="button" class="quiet" data-signout>Sign out</button>` : ""}
      </div>
    </div>
    <div class="section-title">People &amp; actors</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <p class="meta" style="margin-top:0">Step 1: Add the people or agents who write in this workspace. Step 2: Pick who you write as locally (or add shared-server sign-ins).</p>
      <form class="inline fields" id="add-actor">
        ${field("New actor", `<input type="text" name="title" placeholder="Person or agent name" required>`)}
        ${field("Kind", `<select name="kind"><option value="human">human</option><option value="agent">agent</option></select>`)}
        <button class="primary" type="submit">Add actor</button>
      </form>
      <form class="inline fields" id="use-actor">
        ${field("Write as", `<select name="id" ${(state.snap.actors || []).length ? "" : "disabled"}>${noneOption(state.snap.actors || [], "Add an actor first")}${(state.snap.actors || []).map(a => `<option value="${esc(a.id)}" ${state.snap.actor === a.id ? "selected" : ""}>${esc(a.title)}</option>`).join("")}</select>`)}
        <button class="quiet" type="submit" ${(state.snap.actors || []).length ? "" : "disabled"}>Write as this actor</button>
        <span class="meta">${state.snap.actor ? "Currently stamping " + esc(objectTitle("actor", state.snap.actor)) : "No actor selected. Edits are unstamped."}</span>
      </form>
      <form class="inline fields" id="add-account" style="margin-bottom:0">
        ${field("Shared-server sign-in name", `<input type="text" name="name" placeholder="e.g. sam" required>`)}
        ${field("Signs as actor", `<select name="actor" ${(state.snap.actors || []).length ? "" : "disabled"}>${noneOption(state.snap.actors || [], "Add an actor first")}${(state.snap.actors || []).map(a => `<option value="${esc(a.id)}">${esc(a.title)}</option>`).join("")}</select>`)}
        ${field("Role", `<select name="role"><option value="viewer">viewer</option><option value="editor"${(state.snap.accounts || []).length ? " selected" : ""}>editor</option><option value="admin"${(state.snap.accounts || []).length ? "" : " selected"}>admin</option></select>`)}
        <button class="quiet" type="submit" ${(state.snap.actors || []).length ? "" : "disabled"}>Add sign-in</button>
      </form>
      ${(state.snap.accounts || []).length ? `<div class="list" style="margin-top:12px">${state.snap.accounts.map(a => `<div class="row"><span><strong>${esc(a.name)}</strong><br><small>${esc(objectTitle("actor", a.actor))}</small></span><span class="chips"><select aria-label="Role for ${esc(a.name)}" data-account-role="${esc(a.name)}">${options(["viewer", "editor", "admin"], a.role || "admin")}</select><button type="button" class="quiet" data-account-reset="${esc(a.name)}">Reset password</button></span></div>`).join("")}</div>` : ""}
    </div>
    ${actors.length ? `<div class="list">${actors.map(a => `
      <div class="row"><span><strong>${esc(a.title)}</strong><br><small>${esc(a.id)}</small></span>${chip(a.kind || "human")}</div>`).join("")}</div>`
      : `<div class="empty">No actors yet. Add the humans and agents who will write in this checkout.</div>`}`;
  } else {
    body = `
    <div class="section-title" style="margin-top:0">Index &amp; health checks</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>SQLite index &amp; doctor</strong>
      <p class="meta">state.db is a rebuildable index over your markdown files. Rebuilding re-reads context/ and keeps runs and prompt promotions.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="quiet" data-init>Rebuild index</button>
        <button type="button" class="quiet" data-doctor>Run doctor</button>
        <button type="button" class="quiet" data-doctor-preview>Preview fixes</button>
        <button type="button" class="quiet" data-doctor-fix>Fix safe issues</button>
      </div>
      <div class="meta" id="doctor-result" style="margin-top:8px"></div>
    </div>
    <div class="section-title">Context git sync</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Multi-device context sync</strong>
      <p class="meta">Commits changes under <code>context/</code> and <code>inbox/</code> only (never <code>private/</code>, <code>state.db</code>, or <code>stead.json</code>), pulls with rebase, and rebuilds the SQLite index.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input type="text" id="context-sync-message" placeholder="Commit message (optional)" aria-label="Context sync commit message" style="min-width:220px;max-width:340px;flex:1">
        <button type="button" class="quiet" data-sync-context="0">Sync context</button>
        <button type="button" class="quiet" data-sync-context="1">Sync &amp; push</button>
      </div>
      <div class="meta" id="context-sync-result" style="margin-top:8px"></div>
    </div>
    <div class="section-title">Run-log retention (GC)</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Prune old factory run folders</strong>
      <p class="meta">Removes old artifacts under <code>factories/*/runs/</code> while keeping <code>context/</code>, <code>build-record</code> documents, evals, and <code>stead metrics</code> untouched. Preview is dry-run.</p>
      <div class="inline fields" style="margin:0">
        ${field("Factory", `<select id="gc-factory"><option value="">All factories</option>${(state.snap.factories || []).map(f => `<option value="${esc(f.name)}">${esc(f.name)}</option>`).join("")}</select>`)}
        ${field("Older than (days)", `<input type="number" id="gc-days" min="0" value="30" style="width:5.5em">`)}
        ${field("Keep newest", `<input type="number" id="gc-keep" min="0" value="20" style="width:5.5em">`)}
        <button type="button" class="quiet" data-gc-preview>Preview cleanup</button>
        <button type="button" class="danger" data-gc-apply>Prune old runs</button>
      </div>
      <div class="meta" id="gc-result" style="margin-top:8px"></div>
    </div>
    <div class="section-title">Workspace backup</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Verified online backup</strong>
      <p class="meta">Creates a SHA-256 checksummed zip archive of <code>context/</code>, <code>inbox/</code>, <code>history/</code>, factories, and an online snapshot of <code>state.db</code> under <code>private/backups/</code>.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="backup-private" checked> Include <code>private/</code></label>
        <button type="button" class="quiet" data-backup-create>Create backup</button>
      </div>
      <div class="meta" id="backup-result" style="margin-top:8px"></div>
    </div>
    <div class="section-title">Quarterly history compaction</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>Compact event log into quarterly summary</strong>
      <p class="meta">Summarizes public events from <code>history/events.jsonl</code> into <code>history/YYYY-QN.md</code>. Preview is dry-run.</p>
      <div class="inline fields" style="margin:0">
        ${field("Quarter", (() => { const d = new Date(); const q = `${d.getFullYear()}-Q${Math.floor(d.getMonth() / 3) + 1}`; return `<input type="text" id="compact-quarter" placeholder="${q}" value="${q}" style="width:7em">`; })())}
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="compact-private" value="1"> Include private</label>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="compact-generate" value="1"> Draft summary with model</label>
        <button type="button" class="quiet" data-compact-preview>Preview summary</button>
        <button type="button" class="quiet" data-compact-apply>Write summary</button>
      </div>
      <div class="meta" id="compact-result" style="margin-top:8px"></div>
      <pre id="compact-preview" style="overflow:auto;margin-top:8px;max-height:260px" hidden></pre>
    </div>
    <div class="panel danger-zone" style="padding:14px 16px;margin-bottom:16px">
      <strong>Danger zone</strong>
      <p class="meta">Resetting drops and recreates state.db tables, clearing logged factory runs and resetting prompt promotions. Markdown files in context/ are untouched.</p>
      <button type="button" class="danger" data-init-reset>Reset index &amp; runs</button>
    </div>`;
  }
  return `${shown}${accountShown}${tabBar}<div role="tabpanel" aria-labelledby="stab-${tab}">${body}</div>`;
}
const RENDER = {
  home: renderHome, tasks: renderTasks, projects: renderProjects,
  library: renderLibrary, repos: renderRepos, wiki: renderWiki, inbox: renderInbox,
  improvements: renderImprovements,
  factories: renderFactories, settings: renderSettings,
};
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
function render() {
  const first = !!(state.snap && state.snap.first_run);
  document.body.classList.toggle("first-run", first);
  if (first) {
    document.getElementById("nav").innerHTML = "";
    document.getElementById("main").innerHTML = renderWelcome();
    return;
  }
  renderNav();
  document.getElementById("main").innerHTML = RENDER[state.view]();
  if (state.view === "settings" && state.settingsTab === "metrics") {
    loadMetrics();
  }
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
async function openWiki(repo) {
  try {
    state.wikiRepo = repo;
    syncWikiHash();
    state.wiki = await api("/api/wiki?repo=" + encodeURIComponent(repo));
    if (state.wikiPath) {
      state.wikiPageData = await api("/api/wiki?repo=" + encodeURIComponent(repo) +
        "&page=" + encodeURIComponent(state.wikiPath));
    } else {
      state.wikiPageData = null;
    }
    render();
  } catch (err) {
    toast(err.message);
  }
}
async function openWikiPage(path) {
  if (!state.wikiRepo) return;
  try {
    state.wikiPath = path;
    syncWikiHash();
    state.wikiPageData = await api("/api/wiki?repo=" + encodeURIComponent(state.wikiRepo) +
      "&page=" + encodeURIComponent(path));
    render();
  } catch (err) {
    toast(err.message);
  }
}
function contributionDetail(data, title, id) {
  const flow = data.flow || {};
  const done = flow.stage === "merged" || flow.stage === "closed";
  const actId = flow.act_id || data.id || id;
  const stage = flow.stage || "";
  const primary = (flow.actions || []).map(a =>
    renderActionButton(a, actId, title)).join("");
  const approveAndBuild = stage === "drafted" && !state.snap.shared_server
    ? `<button type="button" class="primary" data-approve-and-build="${esc(actId)}" data-title="${esc(title)}">Approve &amp; Build</button>`
    : "";
  const ss = data.spec_summary || null;
  let approvalHeader = "";
  if (ss) {
    const warnList = Array.isArray(ss.gate_warnings) ? ss.gate_warnings : [];
    const warnCount = warnList.length;
    const critLabel = ss.criteria_count + (ss.criteria_count === 1 ? " criterion" : " criteria");
    const gateChip = chip(
      warnCount === 0 ? "0 warnings" : warnCount + (warnCount === 1 ? " warning" : " warnings"),
      warnCount === 0 ? "done" : "fail"
    );
    const statusChip = ss.approved
      ? chip("Approved" + (ss.approved_date ? " · " + ss.approved_date : ""), "done")
      : (ss.stale_approval ? chip("Edited since approval", "fail") : chip("Unapproved", "doing"));
    const warningsHtml = warnCount > 0
      ? `<ul class="approval-warnings">${warnList.map(w => `<li>${esc(w)}</li>`).join("")}</ul>`
      : "";
    const staleBanner = ss.stale_approval
      ? `<div class="banner" data-stale-approval>
          <span>Edited since approval — Re-approve</span>
          ${state.snap.shared_server ? "" : `<span style="display:flex;gap:6px;flex-wrap:wrap">
            <button type="button" class="primary" data-approve-spec="${esc(actId)}">Re-approve</button>
            <button type="button" class="quiet" data-approve-and-build="${esc(actId)}" data-title="${esc(title)}">Approve &amp; Build</button>
          </span>`}
        </div>`
      : "";
    approvalHeader = `<div class="approval-header" data-approval-header>
      <div class="chips">${chip(critLabel)}${gateChip}${statusChip}</div>
      ${warningsHtml}
      ${staleBanner}
    </div>`;
  }
  const metaFields = data.meta || {};
  const targetId = data.id || id;
  const sourceId = metaFields.drafted_from || targetId;
  const review = ["built", "published"].includes(stage)
    ? `<button type="button" class="quiet" data-review="${esc(actId)}">Review</button><label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-review-independent> Independent</label>` : "";
  const viewDiff = ["built", "published"].includes(stage) && !state.snap.shared_server
    ? `<button type="button" class="quiet" data-build-diff="${esc(actId)}">View diff</button>` : "";
  const redraft = metaFields.kind === "issue" && stage && !done
    ? `<button type="button" class="quiet" data-action="redraft" data-id="${esc(sourceId)}" data-title="${esc(title)}">Redraft</button>` : "";
  const fileUpstream = metaFields.kind === "issue" && !metaFields.url
    ? `<span class="inline" style="gap:4px;margin:0"><input type="text" data-file-issue-labels aria-label="GitHub labels (comma-separated)" placeholder="labels (optional)" style="width:130px"><button type="button" class="quiet" data-file-issue="${esc(targetId)}" data-title="${esc(title)}">File upstream</button></span>` : "";
  const pipe = (state.snap.pipeline || []).find(x => x.act_id === actId) || {};
  const repoId = pipe.repo || metaFields.repo || flow.repo || "";
  const ceiling = repoCeiling(repoId);
  const failureHtml = failureRecoveryBanner(flow.last_failure || data.last_failure, actId, repoId, title);
  const choices = state.snap.choices || {};
  const contribFields = `
    <details style="margin-top:10px">
      <summary class="meta">Fields</summary>
      <div class="inline" style="margin-top:8px;flex-wrap:wrap">
        <label class="meta">State <select data-set-contrib data-id="${esc(targetId)}" data-field="state">${options(choices.contrib_state || ["open", "closed", "merged"], metaFields.state || "open")}</select></label>
        <label class="meta">CI <select data-set-contrib data-id="${esc(targetId)}" data-field="ci">${options(choices.contrib_ci || ["none", "pending", "pass", "fail"], metaFields.ci || "none")}</select></label>
        <label class="meta">Review <select data-set-contrib data-id="${esc(targetId)}" data-field="review">${options(choices.contrib_review || ["none", "requested", "approved", "changes"], metaFields.review || "none")}</select></label>
        <label class="meta">Role <select data-set-contrib data-id="${esc(targetId)}" data-field="role">${options(choices.contrib_role || ["author", "assignee", "reviewer"], metaFields.role || "author")}</select></label>
        <label class="meta">Method <select data-set-contrib data-id="${esc(targetId)}" data-field="method">${options(choices.method || ["spec-kit", "builtin"], metaFields.method || "spec-kit")}</select></label>
      </div>
      ${state.snap.shared_server ? "" : `<div class="inline fields" style="margin-top:8px;margin-bottom:0">
        ${field("Acceptance command <span class=\"meta\">optional</span>", `<input type="text" data-set-contrib data-id="${esc(targetId)}" data-field="acceptance" value="${esc(metaFields.acceptance || "")}" placeholder="e.g. python -m unittest tests.test_feature" style="min-width:260px">`)}
        ${metaFields.acceptance ? field("Checkout path <span class=\"meta\">optional</span>", `<input type="text" data-acceptance-path value="" placeholder="repo code_path" style="min-width:160px">`) : ""}
        ${metaFields.acceptance ? `<button type="button" class="quiet" data-run-acceptance="${esc(targetId)}">Run acceptance</button>` : ""}
      </div>`}
    </details>`;
  const result = state.results[actId];
  const addrSummary = (result && result.addressSummary) || flow.last_address || null;
  const resultNote = addrSummary
    ? renderAddressSummary(addrSummary)
    : (result ? `<div class="result-note ${result.ok ? "ok" : "bad"}" role="status">${esc(result.text)}</div>` : "");
  const buildOptions = ["approved", "built", "published"].includes(stage) ? `
    <details data-build-options style="margin-top:10px">
      <summary class="meta">Build options</summary>
      <div class="inline fields" style="margin-top:8px">
        ${field("Minutes", `<input type="number" name="max_minutes" min="1" max="1440" placeholder="240" style="width:6.5em">`)}
        ${field("Max steps", `<input type="number" name="max_steps" min="1" placeholder="auto" style="width:5.5em">`)}
        ${field("Max tokens", `<input type="number" name="max_tokens" min="0" placeholder="default" style="width:6.5em">`)}
        ${field("Max USD", `<input type="number" name="max_cost" min="0" step="0.01" placeholder="0" style="width:6em">`)}
        ${field("Wait min", `<input type="number" name="wait_minutes" min="1" max="180" placeholder="30" style="width:5.5em">`)}
        ${field("Repair rounds", `<input type="number" name="repair_rounds" min="0" max="5" placeholder="2" style="width:5.5em">`)}
        ${field("Autonomy", `<select name="reach" aria-label="Autonomy (repo limit: ${esc(reachChip(ceiling))})">${reachOptions(state.snap.choices.factory_reach, ceiling)}</select>`)}
      </div>
      <div class="inline" style="margin-top:4px;margin-bottom:0">
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="resume"> Resume</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="retry"> Retry</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="wait"> Wait CI</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="no_push" data-no-push> Local only (no push)</label>
        <button type="button" class="quiet" data-assemble="${esc(actId)}">Preview bundle</button>
      </div>
      <div data-build-lock="${esc(actId)}" style="margin-top:8px"></div>
    </details>` : "";
  let body = String(data.body || "").trimStart();
  const dup = body.match(/^#\s+(.+?)(?:\r?\n+|$)/);
  if (dup && dup[1].trim() === String(title).trim()) body = body.slice(dup[0].length);
  return `
    <div class="contrib-detail">
      ${approvalHeader}
      <div class="reader-body">${renderMarkdown(body)}</div>
      <div class="panel" style="padding:12px 14px;margin-top:12px">
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          ${chip(flow.stage_label || "Ready to draft", done ? "done" : "doing")}
          ${primary}
          ${approveAndBuild}
          ${viewDiff}
          ${review}
          ${redraft}
          ${fileUpstream}
        </div>
        ${failureHtml}
        ${resultNote}
        <div class="diff-viewer" data-diff-panel hidden></div>
        ${buildOptions}
        ${contribFields}
        <details style="margin-top:10px">
          <summary class="meta">Edit spec</summary>
          <form id="save-spec" data-id="${esc(data.id || id)}" style="margin-top:8px">
            <textarea name="body" aria-label="Public spec body">${esc(data.body || "")}</textarea>
            <div><button class="primary" type="submit">Save</button></div>
          </form>
          <p class="meta" style="margin-top:6px">Public file. Private strategy belongs in a document, not here.</p>
        </details>
      </div>
      <pre class="build-log" data-log hidden></pre>
    </div>`;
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
function setExpanded() {
  document.querySelectorAll("[data-toggle-contrib]").forEach(b => {
    const isOpen = b.dataset.toggleContrib === state.detailId;
    if (b.classList.contains("linkish")) {
      b.setAttribute("aria-expanded", String(isOpen));
    } else if (b.textContent === "Review spec" || b.textContent === "Hide spec") {
      b.textContent = isOpen ? "Hide spec" : "Review spec";
      b.className = isOpen ? "quiet" : "primary";
    }
  });
}
function slotFor(id) {
  const nodes = document.querySelectorAll("[data-slot]");
  for (const n of nodes) if (n.dataset.slot === id) return n;
  return null;
}
async function toggleContrib(id) {
  const slot = slotFor(id);
  if (!slot) return;
  if (state.detailId === id && !slot.hidden) { state.detailId = null; slot.hidden = true; setExpanded(); return; }
  if (state.detailId && state.detailId !== id) {
    const prev = slotFor(state.detailId);
    if (prev) prev.hidden = true;
  }
  state.detailId = id;
  slot.hidden = false;
  setExpanded();
  if (slot.dataset.loaded === "1") return;
  slot.innerHTML = `<p class="meta">Loading…</p>`;
  try {
    const data = await api("/api/object?type=contribution&id=" + encodeURIComponent(id));
    slot.innerHTML = contributionDetail(data, data.title || id, id);
    slot.dataset.loaded = "1";
    restoreLog(slot, id);
    hydrateBuildLock(slot);
  } catch (err) {
    slot.innerHTML = `<p class="meta">${esc(err.message)}</p>`;
  }
}

function setReaderDirty(dirty) {
  state.dirty = !!dirty;
  const panel = document.getElementById("reader");
  if (panel) panel.setAttribute("closedby", state.dirty ? "none" : "any");
}
function showReaderPanel(label) {
  const panel = document.getElementById("reader");
  if (!panel.open && document.activeElement && document.activeElement !== document.body) {
    state.lastFocus = document.activeElement;
  }
  panel.setAttribute("aria-label", label || "Details");
  setReaderDirty(false);
  if (!panel.open) panel.showModal();
  return panel;
}
function renderReaderObject() {
  const panel = document.getElementById("reader");
  const cur = state.readerObj;
  if (!cur) return;
  const { type, id, data } = cur;
  let body = String(data.body || "").trimStart();
  const h1 = body.match(/^#\s+(.+?)(?:\r?\n+|$)/);
  const title = data.title || (h1 ? h1[1].trim() : data.name);
  if (h1 && h1[1].trim() === String(title).trim()) body = body.slice(h1[0].length);
  const editable = ["project", "task", "document", "meeting"].includes(type);
  const editing = editable && state.readerMode === "edit";
  const contrib = type === "contribution" ? contributionDetail(data, title, id) : "";
  const path = data.path ? `<div class="meta">${esc(data.path)}</div>` : "";
  const roll = data.rollup ? `
    <div class="panel" style="padding:12px 14px;margin-top:12px">
      <strong>Rollup</strong>
      <div class="chips" style="margin:8px 0">${Object.entries(data.rollup.counts).map(([key, n]) =>
        chip(key + " " + n, key === "done" ? "done" : key === "blocked" ? "fail" : key === "doing" ? "doing" : "")).join("")}${chip(data.rollup.documents + " docs")}${chip(data.rollup.meetings + " meetings")}</div>
      ${data.rollup.runs.length ? `<div style="display:flex;gap:6px;flex-wrap:wrap">${data.rollup.runs.map(r =>
        `<button type="button" class="quiet" data-run-open="${esc(r.id)}">run ${esc(r.id)} · ${esc(r.factory)} · ${esc(r.verdict)}</button>`).join("")}</div>`
        : `<div class="meta">No factory runs for this project yet.</div>`}
    </div>` : "";
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  const deletable = ["project", "task", "document", "meeting", "repo", "actor", "contribution"].includes(type);
  const danger = deletable && !editing ? `
    <div class="panel danger-zone" style="padding:12px 14px;margin-top:20px">
      <strong>Delete ${esc(type)}</strong>
      <p class="meta">Removes the file from context/. Git history keeps the previous versions.</p>
      <button type="button" class="danger" data-delete-object="${esc(data.id || id)}" data-delete-type="${esc(type)}"${ro}>Delete ${esc(type)}</button>
    </div>` : "";
  const mainBody = editing ? `
    <p class="dirty-notice" id="reader-dirty-msg" role="alert">You have unsaved changes. Save them or discard to close.</p>
    <form class="stack" id="save-object" data-type="${esc(type)}" data-id="${esc(data.id || id)}" data-orig-title="${esc(title)}">
      ${field("Title", `<input type="text" name="title" value="${esc(title)}" required>`)}
      <div class="tablist" role="tablist" aria-label="Editor view" style="margin-bottom:4px">
        <button type="button" role="tab" data-reader-tab="write" aria-selected="true" tabindex="0">Write</button>
        <button type="button" role="tab" data-reader-tab="preview" aria-selected="false" tabindex="-1">Preview</button>
      </div>
      <div data-editor-write>
        ${field("Markdown body", `<textarea name="body" rows="14">${esc(data.body || "")}</textarea>`)}
      </div>
      <div data-editor-preview class="panel reader-body" hidden style="padding:12px 14px;min-height:220px"></div>
      <div class="inline" style="margin-top:4px;justify-content:space-between;align-items:center">
        <span class="meta"><kbd>Ctrl</kbd>+<kbd>Enter</kbd> to save</span>
        <div style="display:flex;gap:8px">
          <button type="button" class="quiet" data-reader-cancel>Cancel</button>
          <button type="submit" class="primary">Save changes</button>
        </div>
      </div>
    </form>` : `
    ${contrib ? contrib : `<div class="reader-body">${renderMarkdown(body || "_No notes yet._")}</div>`}
    ${roll}
    ${danger}`;
  panel.innerHTML = `
    <div class="drawer-head">
      <div style="min-width:0">
        <h1 id="reader-title">${esc(title)}</h1>
        ${path}
      </div>
      <div class="drawer-actions">
        ${editable && !editing ? `<button type="button" class="quiet" data-reader-edit${ro}>Edit</button>` : ""}
        ${type === "repo" ? `<button type="button" class="quiet" data-repo-settings="${esc(data.id || id)}">Configure</button>` : ""}
        <button type="button" class="quiet" id="close-reader">Close</button>
      </div>
    </div>
    ${mainBody}`;
  panel.setAttribute("aria-labelledby", "reader-title");
  hydrateBuildLock(panel);
  if (editing) {
    const inp = panel.querySelector('#save-object input[name="title"]');
    if (inp) inp.focus();
  }
}
async function openReader(type, id) {
  const panel = showReaderPanel("Note");
  state.readerMode = "read";
  state.readerObj = null;
  panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Loading…</h1><button type="button" class="quiet" id="close-reader">Close</button></div>`;
  try {
    const data = type === "inbox"
      ? await api("/api/inbox?name=" + encodeURIComponent(id))
      : await api("/api/object?type=" + encodeURIComponent(type) + "&id=" + encodeURIComponent(id));
    state.readerObj = { type, id, data };
    renderReaderObject();
  } catch (err) {
    panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Error</h1><button type="button" class="quiet" id="close-reader">Close</button></div><p>${esc(err.message)}</p>`;
  }
}
function openRepoSettings(repoId) {
  const r = ((state.snap && state.snap.repos) || []).find(x => x.id === repoId);
  if (!r) { toast("Repo not found"); return; }
  const choices = state.snap.choices;
  const reach = r.factory_reach || "shadow";
  const panel = showReaderPanel("Configure " + r.title);
  state.readerObj = { type: "repo-settings", id: r.id, data: r };
  panel.innerHTML = `
    <div class="drawer-head">
      <div style="min-width:0">
        <h1 id="reader-title">${esc(r.title)} · Settings</h1>
        <div class="meta">Changes save automatically when you change a field.</div>
      </div>
      <div class="drawer-actions">
        <button type="button" class="quiet" id="close-reader">Done</button>
      </div>
    </div>
    <div class="section-title" style="margin-top:0">General</div>
    <div class="settings-grid">
      ${field("Kind", `<select data-set-repo data-id="${esc(r.id)}" data-field="kind">${options(choices.repo_kind, r.kind || "oss")}</select>`)}
      ${field("Forge", `<select data-set-repo data-id="${esc(r.id)}" data-field="forge">${options(["github", "gitlab", "forgejo", "local"], r.forge || "github")}</select>`)}
      ${field("Status", `<select data-set-repo data-id="${esc(r.id)}" data-field="status">${options(choices.repo_status, r.status || "active")}</select>`)}
      ${field("Repo URL", `<input type="text" data-set-repo-text data-id="${esc(r.id)}" data-field="url" value="${esc(r.url || "")}" placeholder="https://github.com/owner/name">`)}
      ${field("Default branch", `<input type="text" data-set-repo-text data-id="${esc(r.id)}" data-field="default_branch" value="${esc(r.default_branch || "")}" placeholder="main">`)}
      ${field("Local code path", `<input type="text" data-set-repo-text data-id="${esc(r.id)}" data-field="code_path" value="${esc(r.code_path || "")}" placeholder="Path to local git checkout">`)}
      ${field("Notes", `<input type="text" data-set-repo-text data-id="${esc(r.id)}" data-field="notes" value="${esc(r.notes || "")}" placeholder="Short repo note">`)}
    </div>
    <div class="section-title">Autonomy &amp; build gates</div>
    <p class="meta" data-reach-desc style="margin-top:0">${esc(REACH_DESC[reach] || "")}</p>
    <div class="settings-grid">
      ${field("Trigger", `<select data-set-repo data-id="${esc(r.id)}" data-field="trigger">${options(choices.factory_trigger, r.factory_trigger || "on-demand")}</select>`)}
      ${field("Autonomy ceiling", `<select data-set-repo data-id="${esc(r.id)}" data-field="reach">${reachOptions(choices.factory_reach, reach)}</select>`)}
      ${field("Auto-publish PR", `<select data-set-repo data-id="${esc(r.id)}" data-field="auto_publish">${options(["off", "on"], String(r.auto_publish || "").toLowerCase() === "true" ? "on" : "off")}</select>`)}
      ${field("Require tests", `<select data-set-repo data-id="${esc(r.id)}" data-field="require_tests">${options(["off", "on"], String(r.require_tests || "").toLowerCase() === "false" ? "off" : "on")}</select>`)}
      ${field("Anti-slop gate", `<select data-set-repo data-id="${esc(r.id)}" data-field="slop_gate">${options(["off", "on"], String(r.slop_gate || "").toLowerCase() === "false" ? "off" : "on")}</select>`)}
    </div>
    ${state.snap.shared_server ? `<p class="meta" style="margin-top:16px">Execution and safety fields are read-only on a shared server.</p>` : `<div class="section-title">Containment &amp; safety</div>${repoSafetyFields(r)}<div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="quiet" data-detect-checks="${esc(r.id)}">Detect checks</button><button type="button" class="quiet" data-publish-stead="${esc(r.id)}">Publish .stead/ context</button></div>`}`;
  panel.setAttribute("aria-labelledby", "reader-title");
}
async function closeReader(force) {
  const panel = document.getElementById("reader");
  if (!panel || !panel.open) return true;
  if (!force && state.dirty) {
    const ok = await confirmDialog({
      title: "Discard unsaved changes?",
      message: "Your edits haven't been saved yet.",
      confirmLabel: "Discard",
      danger: true,
    });
    if (!ok) return false;
  }
  setReaderDirty(false);
  state.readerObj = null;
  state.readerMode = "read";
  panel.close();
  if (state.lastFocus && state.lastFocus.isConnected && typeof state.lastFocus.focus === "function") {
    try { state.lastFocus.focus({ preventScroll: true }); } catch {}
  }
  state.lastFocus = null;
  return true;
}
function hydrateBuildLock(rootEl) {
  const lockCtl = rootEl && rootEl.querySelector("[data-build-lock]");
  if (!lockCtl) return;
  const cid = lockCtl.dataset.buildLock;
  api("/api/build/lock?contribution=" + encodeURIComponent(cid))
    .then(info => renderBuildLock(lockCtl, cid, info))
    .catch(() => {});
}
function renderBuildLock(el, cid, info) {
  if (!info || !info.exists) {
    el.innerHTML = `<span class="meta">Build lock: none</span>`;
    return;
  }
  const live = info.reclaimable === false;
  const parts = [];
  if (info.pid != null) parts.push("pid " + info.pid);
  if (info.host) parts.push(info.host);
  if (info.age_seconds != null) parts.push(Math.round(info.age_seconds) + "s old");
  const who = parts.length ? ": " + parts.join(" · ") : "";
  el.innerHTML = `
    <span class="meta" style="color:var(--color-bad)">Build lock held${esc(who)} — ${live ? "a build may be running" : "looks stale"}.</span>
    <button type="button" class="danger" data-lock-remove="${esc(cid)}" data-live="${live ? "1" : "0"}">Remove lock</button>`;
}
function renderDiffPanel(el, data, cid = "") {
  const raw = String(data.diff || "");
  const lines = raw ? raw.replace(/\r?\n$/, "").split(/\r?\n/) : [];
  const diffHtml = lines.map((line, idx) => {
    let cls = "diff-ctx";
    if (line.startsWith("diff --git ") || line.startsWith("index ") || line.startsWith("--- ") || line.startsWith("+++ ")) {
      cls = "diff-file";
    } else if (line.startsWith("@@")) {
      cls = "diff-hunk";
    } else if (line.startsWith("+")) {
      cls = "diff-add";
    } else if (line.startsWith("-")) {
      cls = "diff-del";
    }
    return `<span class="diff-line ${cls}"><span class="diff-ln" aria-hidden="true">${idx + 1}</span>${esc(line)}</span>`;
  }).join("");
  const trunc = data.truncated ? chip("Truncated", "doing") : "";
  const statHtml = data.stat
    ? `<pre class="diff-stat"><code>${esc(data.stat)}</code></pre>`
    : `<div class="diff-stat"><span class="meta">No committed changes ahead of ${esc(data.base || "main")}.</span></div>`;
  const codeHtml = diffHtml
    ? `<pre class="diff-code"><code>${diffHtml}</code></pre>`
    : "";
  const refreshBtn = cid
    ? `<button type="button" class="quiet" data-diff-refresh="${esc(cid)}" style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">Refresh</button>`
    : "";
  const copyBtn = raw
    ? `<button type="button" class="quiet" data-copy="${esc(raw)}" data-copy-label="Diff" style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">Copy</button>`
    : "";
  el.innerHTML = `
    <details class="diff-details" open>
      <summary class="diff-head">
        <span><code>${esc(data.branch || "")}</code> &larr; <code>${esc(data.base || "")}</code>${lines.length ? ` · ${lines.length} lines` : ""}</span>
        <span class="chips" style="display:inline-flex;align-items:center;gap:6px">${trunc}${refreshBtn}${copyBtn}</span>
      </summary>
      ${statHtml}
      ${codeHtml}
    </details>`;
}
function renderDoctorReport(report, fixedInfo = null) {
  const errors = (report && report.errors) || [];
  const warnings = (report && report.warnings) || [];
  const dirToType = {
    projects: "project", tasks: "task", documents: "document",
    meetings: "meeting", repos: "repo", contributions: "contribution", actors: "actor",
  };
  const issueRow = (item, severity) => {
    let otype = item.type || "";
    let oid = item.id || "";
    if ((!otype || !oid) && item.path) {
      const m = String(item.path).match(/^context\/([^/]+)\/([^/]+)\.md$/);
      if (m && dirToType[m[1]]) {
        otype = otype || dirToType[m[1]];
        oid = oid || (otype + "-" + m[2]);
      }
    }
    const tone = severity === "error" ? "fail" : "doing";
    const link = otype && oid
      ? `<button type="button" class="linkish" data-open data-type="${esc(otype)}" data-id="${esc(oid)}">${esc(item.path || oid)}</button>`
      : `<code>${esc(item.path || "(store)")}</code>`;
    return `<div class="row" style="align-items:baseline">
      <span>${link}<br><small>${esc(item.message || "")}</small></span>
      ${chip(severity, tone)}
    </div>`;
  };
  let fixBanner = "";
  if (fixedInfo) {
    const fixed = fixedInfo.fixed || [];
    const verb = fixedInfo.dryRun ? "Would fix" : "Fixed";
    const text = fixed.length
      ? `${verb} ${fixed.length} file(s): ${fixed.slice(0, 4).map(f => f.path + " (" + (f.changes || []).join(", ") + ")").join("; ")}`
      : "No safe fixes needed.";
    fixBanner = `<p class="meta" style="margin:6px 0">${esc(text)}${fixedInfo.reindexed ? " Index rebuilt." : ""}</p>`;
  }
  const allRows = errors.map(e => issueRow(e, "error")).concat(warnings.map(w => issueRow(w, "warning")));
  if (!allRows.length) {
    return `${fixBanner}<div class="result-note ok" role="status">No problems found (${esc((report && report.checked) || 0)} checked).</div>`;
  }
  return `${fixBanner}<div class="meta" style="margin:6px 0">${errors.length} error(s) · ${warnings.length} warning(s) across ${esc((report && report.checked) || 0)} file(s)</div>
    <div class="list" data-doctor-list>${allRows.join("")}</div>`;
}
async function openRun(id) {
  const panel = showReaderPanel("Factory run " + id);
  state.readerObj = { type: "run", id };
  panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Loading…</h1><button type="button" class="quiet" id="close-reader">Close</button></div>`;
  try {
    const r = await api("/api/run?id=" + encodeURIComponent(id));
    const block = (label, text) => text
      ? `<details style="margin-top:10px"><summary class="meta">${esc(label)}</summary><pre style="overflow:auto"><code>${esc(text)}</code></pre></details>`
      : "";
    const verdictPanel = r.verdict === "pending" ? `
      <div class="panel" style="padding:12px 14px;margin:12px 0">
        <strong>Review verdict</strong>
        <div class="inline" style="margin:8px 0 0">
          <input type="text" data-run-note="${esc(r.id)}" placeholder="Review note (optional)" aria-label="Review note for run ${esc(r.id)}" style="flex:1;min-width:180px">
          <button type="button" class="primary" data-verdict="approved" data-run="${esc(r.id)}">Approve</button>
          <button type="button" class="danger" data-verdict="rejected" data-run="${esc(r.id)}">Reject</button>
        </div>
      </div>` : (r.verdict === "approved" && ["weekly-contribution-digest", "weekly-project-status"].includes(r.factory)
        ? `<div style="margin:10px 0"><button type="button" class="primary" data-file-run="${esc(r.id)}">File as document</button></div>`
        : "");
    panel.innerHTML = `
      <div class="drawer-head">
        <div style="min-width:0">
          <h1 id="reader-title">${esc(r.factory)}</h1>
          <div class="meta">run ${esc(r.id)} · ${esc(r.task_ref)} · ${esc(r.prompt_version)} · ${esc(r.mode)} · ${esc(when(r.created))}</div>
        </div>
        <div class="drawer-actions">
          <button type="button" class="quiet" id="close-reader">Close</button>
        </div>
      </div>
      <div class="chips" style="margin:0 0 10px">${chip(r.verdict, r.verdict === "approved" || r.verdict === "pass" ? "done" : r.verdict === "rejected" || r.verdict === "fail" ? "fail" : "doing")}</div>
      ${verdictPanel}
      ${r.note ? `<div class="banner">Review note: ${esc(r.note)}</div>` : ""}
      <div class="reader-body">${renderMarkdown(r.draft || "_No draft yet. Run with --generate, or paste one with run log._")}</div>
      ${block("Prompt", r.prompt)}
      ${block("Bundle", r.bundle)}`;
    panel.setAttribute("aria-labelledby", "reader-title");
  } catch (err) {
    panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Error</h1><button type="button" class="quiet" id="close-reader">Close</button></div><p>${esc(err.message)}</p>`;
  }
}
