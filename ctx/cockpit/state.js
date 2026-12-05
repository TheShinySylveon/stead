const TOKEN = document.querySelector('meta[name="ctx-token"]').content;
const NAV_GROUPS = [
  { label: "Work", items: [["home", "Home"], ["inbox", "Inbox"], ["tasks", "Tasks"], ["projects", "Projects"]] },
  { label: "Code & Docs", items: [["repos", "Pipeline & Repos"], ["wiki", "Wiki"], ["library", "Library"]] },
  { label: "Automation", items: [["factories", "Factories"], ["improvements", "Improvements"], ["settings", "Settings"]] },
];
const VIEWS = NAV_GROUPS.flatMap(g => g.items);
const TITLES = {
  home: ["Home", "What needs you across projects, inbox, and factory runs."],
  tasks: ["Tasks", "Track work by status. Every change updates the markdown file and index together."],
  projects: ["Projects", "Onboard a project with its repo and constitution, or add a standalone project."],
  library: ["Library", "Private notes and meetings. Stored locally in context/."],
  repos: ["Pipeline & Repos", "Build pipeline for synced issues and PRs, plus repo autonomy settings. Sync is read-only."],
  wiki: ["Wiki", "The readable record for one repo: start with the essentials, then drill in."],
  inbox: ["Inbox", "Unsorted capture. File items into documents, meetings, or tasks, or delete them."],
  improvements: ["Improvements", "Model-proposed changes to evals, prompts, or code. Review and accept, edit, or reject."],
  factories: ["Factories", "Named pipelines that assemble context bundles and optionally draft locally."],
  settings: ["Settings", "Models, factory budgets and schedules, build metrics, server access, and maintenance."],
};
const state = { snap: null, view: "home", q: "", onboardResult: null,
  scheduleText: "", scheduleProject: "", hookToken: "",
  showAllRuns: false, evals: {}, dirty: false,
  logs: {}, results: {},
  wikiRepo: "", wiki: null, wikiPath: "", wikiPageData: null,
  wikiArrange: false, wikiRequestForm: false, detailId: null, detail: null,
  wikiSearchQ: "", wikiSearchResults: null, wikiSearchGlobal: false,
  timelineKind: "", timelineRepo: "", timelineSince: "", timelineGlobal: false, timelineItems: null,
  inboxKind: "", lastFocus: null, attachedTasks: new Set(),
  activity: null,
  settingsTab: "models", reposTab: "pipeline", taskProject: "", pipelineRepo: "",
  readerMode: "read", readerEditTab: "write", readerObj: null, openDetails: new Set(),
  wikiFocus: false, paletteQ: "", paletteIdx: 0, benchHistory: null,
  globalActivity: "", draftAllBusy: false, watchBuildBusy: false,
  uiTheme: "", readerGraph: null,
  mcpClient: "claude-code", mcpPublicOnly: false, mcpAllowWrites: false,
  mcpConfig: null, mcpCheckResult: null, mcpExport: null,
  slopRules: null, slopCheckResult: null, mounts: null,
  welcomeStep: 1, welcomeProject: "", welcomeRepoId: "", welcomeCodePath: "",
  welcomeProbe: null, welcomeProbeLoading: false,
  welcomeRepoStatus: "", welcomeModelStatus: "", welcomeAgentSnippet: "", welcomeAgentHint: "", welcomeInWizard: false,
  _captureQueryConsumed: false,
  diffLayout: "unified", diffViewed: new Set(), diffCache: {},
  activeTag: "", hooksSnippets: null, hooksActiveKind: "github_action",
  steerReceipts: {}, taskProgress: {}, lastTriageProject: (() => { try { return localStorage.getItem("stead_last_triage_project") || ""; } catch { return ""; } })(),
  _kbdPrefix: "", _kbdPrefixAt: 0 };

function currentTheme() {
  if (state.uiTheme) return state.uiTheme;
  try {
    const saved = localStorage.getItem("stead_theme");
    if (saved === "system" || saved === "dark" || saved === "light") return saved;
  } catch { /* ignore storage errors */ }
  const snapTheme = state.snap && state.snap.ui_theme;
  return (snapTheme === "dark" || snapTheme === "light") ? snapTheme : "system";
}
function applyTheme(theme) {
  const chosen = (theme === "dark" || theme === "light") ? theme : "system";
  state.uiTheme = chosen;
  if (typeof document !== "undefined" && document.documentElement) {
    if (chosen === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", chosen);
  }
  return chosen;
}
applyTheme(currentTheme());

const VALID_VIEWS = new Set(VIEWS.map(([id]) => id));
const FILTERABLE_VIEWS = new Set(["home", "tasks", "projects", "library", "repos", "wiki", "inbox", "improvements", "factories"]);
function parseHash(raw) {
  const h = String(raw || "").replace(/^#\/?/, "");
  if (!h) return { view: "home", wikiRepo: "", wikiPath: "" };
  const parts = h.split("/");
  const head = parts[0];
  if (head === "wiki") {
    try {
      const wikiRepo = parts[1] ? decodeURIComponent(parts[1]) : "";
      const wikiPath = parts.length > 2 ? parts.slice(2).map(decodeURIComponent).join("/") : "";
      return { view: "wiki", wikiRepo, wikiPath };
    } catch {
      return { view: "wiki", wikiRepo: "", wikiPath: "" };
    }
  }
  return { view: VALID_VIEWS.has(head) ? head : "", wikiRepo: "", wikiPath: "" };
}
function viewFromHash() {
  return parseHash(location.hash).view;
}
function syncWikiHash() {
  if (state.view !== "wiki") return;
  let target = "#wiki";
  if (state.wikiRepo) {
    target += "/" + encodeURIComponent(state.wikiRepo);
    if (state.wikiPath) {
      target += "/" + state.wikiPath.split("/").map(encodeURIComponent).join("/");
    }
  }
  if (location.hash !== target) history.replaceState(null, "", target);
}
function setMobileNav(open) {
  const sidebar = document.getElementById("sidebar");
  const toggle = document.getElementById("nav-toggle");
  if (sidebar) sidebar.classList.toggle("nav-open", open);
  if (toggle) toggle.setAttribute("aria-expanded", String(open));
}
async function go(view, { reposTab } = {}) {
  if (!VALID_VIEWS.has(view)) return false;
  const changed = view !== state.view;
  if (!(await closeReader(false))) {
    if (location.hash !== "#" + state.view) history.replaceState(null, "", "#" + state.view);
    return false;
  }
  if (view === "repos" && reposTab) state.reposTab = reposTab;
  state.view = view;
  state.settingsToken = "";
  setMobileNav(false);
  if (changed) clearSearch();
  if (changed && location.hash !== "#" + view) location.hash = view;
  if (view === "wiki" && state.wikiRepo) {
    await openWiki(state.wikiRepo);
  } else {
    if (view === "factories") await loadTasks();
    render();
  }
  // A new view is a new page: put focus on its heading so it is announced.
  if (changed) document.getElementById("title").focus({ preventScroll: true });
  return true;
}

function when(value) {
  if (!value) return "";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString();
}
function ago(value) {
  if (!value) return "";
  const d = new Date(String(value).slice(0, 10) + "T00:00:00");
  if (Number.isNaN(d.getTime())) return String(value);
  const days = Math.round((Date.now() - d.getTime()) / 86400000);
  if (days < 0) return "just now";
  if (days === 0) return "today";
  if (days < 7) return days + "d ago";
  if (days < 30) return Math.floor(days / 7) + "w ago";
  if (days < 365) return Math.floor(days / 30) + "mo ago";
  return Math.floor(days / 365) + "y ago";
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}
function chip(text, tone) {
  return `<span class="chip ${esc(tone || "")}">${esc(text)}</span>`;
}
function match(item) {
  if (!state.q) return true;
  const hay = [
    item.title, item.id, item.name, item.status, item.state, item.kind,
    item.project ? projectName(item.project) : "",
    item.repo ? repoName(item.repo) : "",
  ].filter(Boolean).join(" ").toLowerCase();
  return hay.includes(state.q);
}
function options(values, selected) {
  return values.map(v => `<option${v === selected ? " selected" : ""}>${esc(v)}</option>`).join("");
}
function disclose(summary, body, key) {
  const k = key || summary;
  const open = state.openDetails.has(k) ? " open" : "";
  return `<details class="disclose" data-disclose-key="${esc(k)}"${open}><summary>${summary}</summary><div class="disclose-body">${body}</div></details>`;
}
function formatBytes(n) {
  if (n == null || Number.isNaN(Number(n))) return "";
  const v = Number(n);
  if (v < 1024) return v + " B";
  if (v < 1024 * 1024) return (v / 1024).toFixed(1) + " KB";
  return (v / (1024 * 1024)).toFixed(1) + " MB";
}
const TYPE_LABEL = {
  task: "Task", contribution: "Contribution", inbox: "Inbox", document: "Document",
  meeting: "Meeting", project: "Project", repo: "Repo", actor: "Actor",
};
const REACH_TONE = {
  ghost: "done", shadow: "doing", observe: "doing",
  spec: "doing", "draft-pr": "review", pr: "review", build: "review",
  merge: "fail", deliver: "fail",
};
const REACH_LABEL = {
  ghost: "Observe · Plan only (ghost)",
  shadow: "Observe · Local build (shadow)",
  observe: "Observe · Local build",
  spec: "Spec · Docs PR",
  "draft-pr": "Build · Draft PR",
  pr: "Build · Pull request",
  build: "Build · Pull request",
  merge: "Deliver · Auto-merge",
  deliver: "Deliver · Auto-merge",
};
const REACH_CHIP = {
  ghost: "observe (ghost)",
  shadow: "observe",
  observe: "observe",
  spec: "spec",
  "draft-pr": "build (draft)",
  pr: "build",
  build: "build",
  merge: "deliver",
  deliver: "deliver",
};
function reachLabel(v) { return REACH_LABEL[v] || String(v || "Observe"); }
function reachChip(v) { return REACH_CHIP[v] || String(v || "observe"); }
function reachOptions(values, selected) {
  return (values || []).map(v =>
    `<option value="${esc(v)}"${v === selected ? " selected" : ""}>${esc(reachLabel(v))}</option>`
  ).join("");
}
const REACH_DESC = {
  ghost: "Observe (ghost): spec and plan only. No code changes, no checks, no remote writes.",
  shadow: "Observe (shadow): plans, edits locally, and runs checks. Never pushes to GitHub.",
  observe: "Observe: plans, edits locally, and runs checks. Never pushes to GitHub.",
  spec: "Spec: may open a docs/spec-only pull request (.stead/, docs/, *.md). Refuses code edits.",
  "draft-pr": "Build (draft-pr): may push an isolated branch and open a draft pull request. Human merges.",
  pr: "Build (pr): may push an isolated branch and open a pull request. Human merges.",
  build: "Build: may push an isolated branch and open a pull request. Human merges.",
  merge: "Deliver (merge): may merge when checks pass and independent review approves. Never pushes default branch.",
  deliver: "Deliver: may merge when checks pass and independent review approves. Never pushes default branch.",
};
const REPO_STATUS_TONE = { active: "", paused: "blocked", archived: "done" };
function hideToast() {
  const el = document.getElementById("toast");
  if (!el) return;
  clearTimeout(toast._t);
  toast._undo = null;
  const undoBtn = document.getElementById("toast-undo");
  if (undoBtn) undoBtn.hidden = true;
  try { if (el.matches && el.matches(":popover-open")) el.hidePopover(); } catch {}
  el.hidden = true;
}
function isViewer() {
  return ((state.snap && state.snap.session_role) || "admin") === "viewer";
}
function toast(message, opts) {
  const cfg = typeof opts === "number" ? { ms: opts } : (opts || {});
  const el = document.getElementById("toast");
  const textEl = document.getElementById("toast-text");
  const undoBtn = document.getElementById("toast-undo");
  const isError = /fail|error|refus|missing|wrong|cannot|too |invalid|not found/i.test(String(message));
  el.hidden = false;
  el.setAttribute("role", isError ? "alert" : "status");
  el.setAttribute("aria-live", isError ? "assertive" : "polite");
  el.classList.toggle("toast-error", isError);
  if (textEl) textEl.textContent = message;
  else el.textContent = message;
  toast._undo = typeof cfg.undo === "function" ? cfg.undo : null;
  if (undoBtn) undoBtn.hidden = !toast._undo;
  // Promote toast into the top layer so it stays visible above modal <dialog> elements.
  if (typeof el.showPopover === "function") {
    try {
      if (el.matches(":popover-open")) el.hidePopover();
      el.showPopover();
    } catch {}
  }
  clearTimeout(toast._t);
  const wait = cfg.ms || (toast._undo ? 6000 : isError ? 10000 : 3000);
  const scheduleHide = () => {
    clearTimeout(toast._t);
    toast._t = setTimeout(() => {
      if (typeof document !== "undefined" && typeof el.contains === "function" && el.contains(document.activeElement)) {
        if (typeof el.addEventListener === "function") el.addEventListener("focusout", scheduleHide, { once: true });
        return;
      }
      hideToast();
    }, wait);
  };
  scheduleHide();
}
function openShortcuts() {
  const dlg = document.getElementById("modal");
  if (dlg.open) return; // Never replace a pending confirmation or prompt.
  dlg.setAttribute("aria-labelledby", "modal-title");
  dlg.innerHTML = `
    <div class="modal-head"><h1 id="modal-title">Keyboard shortcuts</h1><form method="dialog"><button type="submit" value="close" class="modal-x" aria-label="Close">×</button></form></div>
    <table class="kbd-table">
      <tr><td>Open command palette (jump / actions)</td><td><kbd>Ctrl</kbd> + <kbd>K</kbd></td></tr>
      <tr><td>Quick capture (Inbox / Task / Document)</td><td><kbd>n</kbd></td></tr>
      <tr><td>Focus filter / global search</td><td><kbd>/</kbd></td></tr>
      <tr><td>Go to Home / Pipeline / Wiki / Inbox / Tasks / Factories / Settings</td><td><kbd>g</kbd> then <kbd>h</kbd>/<kbd>p</kbd>/<kbd>w</kbd>/<kbd>i</kbd>/<kbd>t</kbd>/<kbd>f</kbd>/<kbd>s</kbd></td></tr>
      <tr><td>Save note or spec while editing</td><td><kbd>Ctrl</kbd> + <kbd>Enter</kbd></td></tr>
      <tr><td>Switch sub-tabs</td><td><kbd>←</kbd> / <kbd>→</kbd></td></tr>
      <tr><td>Close drawer, modal, or clear filter</td><td><kbd>Esc</kbd></td></tr>
      <tr><td>Show this shortcuts reference</td><td><kbd>?</kbd></td></tr>
    </table>
    <form method="dialog" class="modal-actions">
      <button type="submit" value="close" class="primary" autofocus>Close</button>
    </form>`;
  dlg.showModal();
}
function openQuickCapture(prefill = null) {
  const dlg = document.getElementById("modal");
  if (!dlg || dlg.open) return;
  const projects = (state.snap && state.snap.projects) || [];
  const savedProj = state.lastTriageProject && projects.some(p => p.id === state.lastTriageProject) ? state.lastTriageProject : "";
  const projOpts = projects.map(p => `<option value="${esc(p.id)}"${p.id === savedProj ? " selected" : ""}>${esc(p.title)}</option>`).join("");
  const initTitle = (prefill && prefill.title) ? String(prefill.title) : "";
  const rawBody = (prefill && prefill.body) ? String(prefill.body) : "";
  const rawUrl = (prefill && prefill.url) ? String(prefill.url) : "";
  const initBody = rawUrl && rawBody
    ? (rawBody.includes(rawUrl) ? rawBody : (rawUrl + "\n\n" + rawBody))
    : (rawUrl || rawBody);
  const reqDest = (prefill && prefill.dest) ? String(prefill.dest) : "";
  const initDest = (reqDest === "task" || reqDest === "document") && projects.length ? reqDest : "inbox";
  const isInbox = initDest === "inbox";
  const initKind = (prefill && prefill.kind) ? String(prefill.kind) : "note";
  dlg.setAttribute("aria-labelledby", "modal-title");
  dlg.innerHTML = `
    <div class="modal-head"><h1 id="modal-title">Quick capture</h1><button type="button" class="modal-x" id="qc-close" aria-label="Close">×</button></div>
    <p class="meta" style="margin-top:0">Drop a thought into Inbox, add a Task, or create a private Document from anywhere.</p>
    <form class="stack" id="quick-capture-form">
      <div class="inline fields" style="margin:0">
        ${field("Destination", `<select name="dest" id="qc-dest"><option value="inbox"${isInbox ? " selected" : ""}>Inbox note</option><option value="task"${projects.length ? "" : " disabled"}${initDest === "task" ? " selected" : ""}>Task</option><option value="document"${projects.length ? "" : " disabled"}${initDest === "document" ? " selected" : ""}>Document</option></select>`)}
        <div id="qc-kind-wrap"${isInbox ? "" : " hidden"}>${field("Inbox kind", `<select name="kind" id="qc-kind"${isInbox ? "" : " disabled"}><option value="note"${initKind === "note" ? " selected" : ""}>Note</option><option value="decision"${initKind === "decision" ? " selected" : ""}>Decision</option><option value="glossary"${initKind === "glossary" ? " selected" : ""}>Glossary</option><option value="rule"${initKind === "rule" ? " selected" : ""}>Rule</option></select>`)}</div>
        <div id="qc-project-wrap"${isInbox ? " hidden" : ""}>${field("Project", `<select name="project" id="qc-project"${isInbox || !projects.length ? " disabled" : ""}>${projOpts || '<option value="">No project</option>'}</select>`)}</div>
      </div>
      ${field("Title", `<input type="text" name="title" value="${esc(initTitle)}" placeholder="Short title or summary" required autofocus>`)}
      ${field("Details <span class=\"meta\">optional Markdown</span>", `<textarea name="body" rows="4" placeholder="Notes, URL, or context...">${esc(initBody)}</textarea>`)}
      <div class="modal-actions" style="justify-content:space-between;align-items:center">
        <span class="meta"><kbd>Ctrl</kbd>+<kbd>Enter</kbd> to capture</span>
        <div style="display:flex;gap:8px">
          <button type="button" class="quiet" id="qc-cancel">Cancel</button>
          <button type="submit" class="primary">Capture</button>
        </div>
      </div>
    </form>`;
  dlg.showModal();
}
function consumeCaptureQuery() {
  if (state._captureQueryConsumed) return;
  const search = (typeof location !== "undefined" && location.search) ? location.search : "";
  if (!search) return;
  const params = new URLSearchParams(search);
  if (params.get("capture") !== "1") return;
  if (!document.getElementById("modal")) return;
  state._captureQueryConsumed = true;
  const title = params.get("title") || "";
  const url = params.get("url") || "";
  const body = params.get("body") || "";
  const dest = params.get("dest") || "";
  params.delete("capture");
  params.delete("title");
  params.delete("url");
  params.delete("body");
  params.delete("dest");
  if (typeof history !== "undefined" && typeof history.replaceState === "function") {
    const qs = params.toString();
    const pathname = (typeof location !== "undefined" && location.pathname) ? location.pathname : "/";
    const hash = (typeof location !== "undefined" && location.hash) ? location.hash : "";
    const nextUrl = pathname + (qs ? "?" + qs : "") + hash;
    history.replaceState(null, "", nextUrl);
  }
  openQuickCapture({ title, url, body, dest });
}
// Command Palette implementation lives in ctx/cockpit/palette.js.
async function loadMetrics() {
  const out = document.getElementById("metrics-result");
  if (!out) return;
  out.innerHTML = `<p class="meta">Loading metrics…</p>`;
  try {
    const mRepo = ((document.getElementById("metrics-repo") || {}).value || "").trim();
    const mSince = ((document.getElementById("metrics-since") || {}).value || "").trim();
    const qs = new URLSearchParams();
    if (mRepo) qs.set("repo", mRepo);
    if (mSince) qs.set("since", mSince);
    const url = "/api/metrics" + (qs.toString() ? "?" + qs.toString() : "");
    const r = await api(url);
    const rows = (r.recent || []).map(rec => `<div class="row">
      <span><strong>${esc(rec.title)}</strong><br><small>${esc(rec.created)} · ${esc(rec.outcome)} · ${esc(repoName(rec.repo))}</small></span>
      <span class="chips">${chip(rec.correct || "unverified", rec.correct === "true" ? "done" : rec.correct === "false" ? "fail" : "doing")}
      <button type="button" class="quiet" data-mark="${esc(rec.id)}" data-correct="true">Correct</button>
      <button type="button" class="danger" data-mark="${esc(rec.id)}" data-correct="false">Incorrect</button></span>
    </div>`).join("");
    const flakyPart = r.flaky_quarantined ? ` · ${r.flaky_quarantined} flaky quarantined` : "";
    out.innerHTML = `<p class="meta">${r.builds} builds · ${r.outcomes.merged} merged · ${r.correct} correct · ${r.incorrect} incorrect · failure rate ${Math.round((r.failure_rate || 0) * 100)}%${flakyPart}</p>
      <div class="list">${rows || '<div class="empty">No build records.</div>'}</div>`;
  } catch (err) {
    out.innerHTML = `<p class="meta">${esc(err.message)}</p>`;
    toast(err.message);
  }
}
function confirmDialog(opts) {
  const cfg = typeof opts === "string" ? { title: "Confirm", message: opts } : opts;
  const dlg = document.getElementById("modal");
  const confirmClass = cfg.danger ? "danger solid" : "primary";
  const confirmLabel = cfg.confirmLabel || (cfg.danger ? "Delete" : "Confirm");
  dlg.setAttribute("aria-labelledby", "modal-title");
  dlg.innerHTML = `
    <h1 id="modal-title">${esc(cfg.title || "Confirm")}</h1>
    <p class="modal-msg">${esc(cfg.message || "")}</p>
    <form method="dialog" class="modal-actions">
      <button type="submit" value="cancel" class="quiet" ${cfg.danger ? "autofocus" : ""}>Cancel</button>
      <button type="submit" value="ok" class="${confirmClass}" ${cfg.danger ? "" : "autofocus"}>${esc(confirmLabel)}</button>
    </form>`;
  return new Promise(resolve => {
    const onClose = () => {
      const val = dlg.returnValue;
      dlg.returnValue = "";
      dlg.removeEventListener("close", onClose);
      resolve(val === "ok");
    };
    dlg.addEventListener("close", onClose);
    dlg.showModal();
  });
}
function promptDialog(opts) {
  const dlg = document.getElementById("modal");
  dlg.setAttribute("aria-labelledby", "modal-title");
  const input = opts.multiline
    ? `<textarea id="modal-input" rows="8" placeholder="${esc(opts.placeholder || "")}" aria-label="${esc(opts.title || "Value")}">${esc(opts.value || "")}</textarea>`
    : `<input id="modal-input" type="text" value="${esc(opts.value || "")}" placeholder="${esc(opts.placeholder || "")}" aria-label="${esc(opts.title || "Value")}" style="width:100%">`;
  dlg.innerHTML = `
    <h1 id="modal-title">${esc(opts.title || "Edit")}</h1>
    ${opts.message ? `<p class="modal-msg">${esc(opts.message)}</p>` : ""}
    <form method="dialog">
      ${input}
      <div class="modal-actions">
        <button type="submit" value="cancel" class="quiet">Cancel</button>
        <button type="submit" value="ok" class="primary">${esc(opts.confirmLabel || "Save")}</button>
      </div>
    </form>`;
  return new Promise(resolve => {
    const onClose = () => {
      const val = dlg.returnValue;
      const inp = dlg.querySelector("#modal-input");
      const text = inp ? inp.value : "";
      dlg.returnValue = "";
      dlg.removeEventListener("close", onClose);
      resolve(val === "ok" ? text : null);
    };
    dlg.addEventListener("close", onClose);
    dlg.showModal();
    const inp = dlg.querySelector("#modal-input");
    if (inp) inp.focus();
  });
}
async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(text);
    toast((label || "Copied") + " to clipboard");
  } catch {
    toast("Could not copy automatically — select and copy manually.");
  }
}
async function api(path, opts) {
  const res = await fetch(path, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
      "X-Ctx-Token": TOKEN,
      ...(opts && opts.headers),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}
function logFor(el) {
  const detail = el && el.closest ? el.closest(".contrib-detail") : null;
  return detail ? detail.querySelector("[data-log]") : null;
}
function liveLog(id) {
  const slot = slotFor(id);
  return slot ? slot.querySelector("[data-log]") : null;
}
function restoreLog(slot, id) {
  const lines = state.logs[id];
  const log = slot.querySelector("[data-log]");
  if (log && lines && lines.length) { log.textContent = lines.join("\n") + "\n"; log.hidden = false; }
}
function formatTaskMetrics(snap) {
  const m = (snap && snap.metrics) || {};
  const parts = [];
  if (m.step != null) {
    parts.push(m.max_steps ? `step ${m.step}/${m.max_steps}` : `step ${m.step}`);
  }
  if (m.tokens != null && m.tokens > 0) {
    const tokStr = m.tokens >= 1000 ? `${(m.tokens / 1000).toFixed(1)}k` : String(m.tokens);
    if (m.max_tokens) {
      const capStr = m.max_tokens >= 1000000 ? `${(m.max_tokens / 1000000).toFixed(1)}M`
        : m.max_tokens >= 1000 ? `${Math.round(m.max_tokens / 1000)}k` : String(m.max_tokens);
      parts.push(`${tokStr}/${capStr} tok`);
    } else {
      parts.push(`${tokStr} tok`);
    }
  }
  if (m.cost_usd != null && m.cost_usd > 0) {
    parts.push(m.max_cost ? `$${Number(m.cost_usd).toFixed(2)}/$${Number(m.max_cost).toFixed(2)}`
      : `$${Number(m.cost_usd).toFixed(2)}`);
  }
  if (snap && snap.elapsed != null) {
    parts.push(`${Number(snap.elapsed).toFixed(0)}s`);
  }
  return parts.join(" · ");
}
function computeTaskProgress(snap) {
  const m = (snap && snap.metrics) || {};
  const ratios = [];
  if (m.step != null && m.max_steps > 0) ratios.push(Number(m.step) / Number(m.max_steps));
  if (m.tokens != null && m.max_tokens > 0) ratios.push(Number(m.tokens) / Number(m.max_tokens));
  if (m.cost_usd != null && m.max_cost > 0) ratios.push(Number(m.cost_usd) / Number(m.max_cost));
  const burnRatios = [];
  if (m.tokens != null && m.max_tokens > 0) burnRatios.push(Number(m.tokens) / Number(m.max_tokens));
  if (m.cost_usd != null && m.max_cost > 0) burnRatios.push(Number(m.cost_usd) / Number(m.max_cost));
  const maxBurn = burnRatios.length ? Math.max(...burnRatios) : 0;
  const tone = maxBurn >= 0.9 ? "crit" : (maxBurn >= 0.75 ? "warn" : "");
  if (!ratios.length) return { indeterminate: true, pct: null, tone, label: formatTaskMetrics(snap) };
  const pct = Math.max(0, Math.min(100, Math.round(Math.max(...ratios) * 100)));
  return { indeterminate: false, pct, tone, label: formatTaskMetrics(snap) };
}
async function attachToTask(taskId, contribution, verb, logEl, { reattach = false } = {}) {
  state.attachedTasks.add(taskId);
  if (contribution && !state.logs[contribution]) state.logs[contribution] = [];
  const updateProgressBar = (snap) => {
    if (!contribution) return;
    const prog = computeTaskProgress(snap);
    state.taskProgress[contribution] = prog;
    const bar = Array.from(document.querySelectorAll("[data-activity-bar]"))
      .find(el => el.dataset.activityBar === contribution);
    if (!bar) return;
    bar.hidden = false;
    bar.classList.toggle("is-warn", prog.tone === "warn");
    bar.classList.toggle("is-crit", prog.tone === "crit");
    if (prog.indeterminate) bar.removeAttribute("value");
    else bar.setAttribute("value", String(prog.pct));
  };
  const setActivityLine = (text) => {
    if (!contribution) return;
    state.activity = { contribution, verb, line: text, taskId };
    const lineEl = Array.from(document.querySelectorAll("[data-activity]"))
      .find(el => el.dataset.activity === contribution);
    if (lineEl) lineEl.textContent = text;
  };
  const write = (text, metricsText) => {
    if (contribution) state.logs[contribution].push(text);
    const targets = new Set();
    if (logEl && logEl.isConnected) targets.add(logEl);
    const card = contribution && liveLog(contribution);
    if (card) targets.add(card);
    for (const live of targets) { live.hidden = false; live.textContent += text + "\n"; live.scrollTop = live.scrollHeight; }
    setActivityLine(metricsText ? `${metricsText} — ${text}` : text);
  };
  write(reattach ? verb + " resumed stream…" : verb + " started…");
  let seen = 0;
  const consumeSnap = (snap) => {
    updateProgressBar(snap);
    const metricsText = formatTaskMetrics(snap);
    const lines = snap.progress || [];
    const total = snap.progress_total;
    if (total != null) {
      const fresh = total - seen;
      if (fresh > 0) {
        const start = Math.max(0, lines.length - fresh);
        for (let j = start; j < lines.length; j++) write(lines[j], metricsText);
        seen = total;
      } else if (metricsText) {
        setActivityLine(metricsText);
      }
    } else {
      for (let j = seen; j < lines.length; j++) write(lines[j], metricsText);
      seen = lines.length;
    }
    if (snap.status === "done") {
      write("✓ " + verb + " finished.", metricsText);
      return { done: true, result: snap.result };
    }
    if (snap.status === "failed" || snap.status === "interrupted" || snap.status === "cancelled") {
      const msg = snap.error || (verb + " " + snap.status);
      write("✗ " + msg, metricsText);
      return { done: true, error: new Error(msg) };
    }
    return { done: false };
  };
  let lastEventId = 0;
  const streamOnce = () => new Promise((resolve, reject) => {
    if (typeof EventSource === "undefined") { reject(new Error("no-sse")); return; }
    const suffix = lastEventId ? "&last_event_id=" + encodeURIComponent(String(lastEventId)) : "";
    const es = new EventSource("/api/task/stream?id=" + encodeURIComponent(taskId) + suffix);
    let settled = false;
    const finish = (fn, val) => {
      if (settled) return;
      settled = true;
      es.close();
      fn(val);
    };
    const handle = (ev) => {
      try {
        if (ev.lastEventId) {
          const parsedId = Number(ev.lastEventId);
          if (Number.isFinite(parsedId) && parsedId > lastEventId) lastEventId = parsedId;
        }
        const snap = JSON.parse(ev.data);
        const out = consumeSnap(snap);
        if (out.done) {
          if (out.error) finish(reject, out.error);
          else finish(resolve, out.result);
        }
      } catch (err) {
        finish(reject, err);
      }
    };
    es.addEventListener("progress", handle);
    es.addEventListener("done", handle);
    es.addEventListener("failed", handle);
    es.addEventListener("interrupted", handle);
    es.addEventListener("cancelled", handle);
    es.onerror = () => { finish(reject, new Error("sse-retry")); };
  });
  const streamViaSSE = async () => {
    const delays = [500, 1500, 3000];
    for (let attempt = 0; attempt <= delays.length; attempt++) {
      try {
        return await streamOnce();
      } catch (err) {
        if (!err || err.message !== "sse-retry") throw err;
        if (attempt === delays.length) throw new Error("sse-fallback");
        setActivityLine("Reconnecting live stream…");
        await new Promise(r => setTimeout(r, delays[attempt]));
      }
    }
    throw new Error("sse-fallback");
  };
  try {
    try {
      return await streamViaSSE();
    } catch (err) {
      if (err && err.message !== "no-sse" && err.message !== "sse-fallback") throw err;
    }
    let pollErrs = 0;
    while (true) {
      await new Promise(r => setTimeout(r, pollErrs ? Math.min(5000, 1200 * (pollErrs + 1)) : 1200));
      let snap;
      try {
        snap = await api("/api/task?id=" + encodeURIComponent(taskId));
        pollErrs = 0;
      } catch (err) {
        pollErrs += 1;
        if (pollErrs >= 5) throw err;
        setActivityLine("Connection blip — retrying…");
        continue;
      }
      const out = consumeSnap(snap);
      if (out.done) {
        if (out.error) throw out.error;
        return out.result;
      }
    }
  } finally {
    state.attachedTasks.delete(taskId);
    if (contribution && state.activity && state.activity.taskId === taskId) {
      state.activity = null;
      delete state.taskProgress[contribution];
      const lineEl = Array.from(document.querySelectorAll("[data-activity]"))
        .find(el => el.dataset.activity === contribution);
      if (lineEl) lineEl.textContent = "";
      const bar = Array.from(document.querySelectorAll("[data-activity-bar]"))
        .find(el => el.dataset.activityBar === contribution);
      if (bar) bar.hidden = true;
    }
  }
}
async function awaitTask(path, payload, verb, logEl) {
  const contribution = payload.contribution || "";
  if (contribution) { state.logs[contribution] = []; delete state.results[contribution]; }
  const started = await api(path, {method: "POST", body: JSON.stringify(payload)});
  const taskId = started.task;
  if (!taskId) throw new Error(verb + " did not start");
  loadTasks().then(() => { if (state.view === "factories" || state.view === "repos") render(); });
  return attachToTask(taskId, contribution, verb, logEl);
}
function reattachActiveTasks() {
  const running = (state.tasksList || []).filter(t => t && t.status === "running" && t.id && !state.attachedTasks.has(t.id));
  for (const t of running) {
    const target = String(t.target || "");
    const contribution = target.startsWith("contribution-") ? target : "";
    const verb = String(t.kind || "Task");
    attachToTask(t.id, contribution, verb, null, { reattach: true })
      .then(() => { toast(verb + " finished"); load(); })
      .catch((err) => { if (err && err.message) toast(err.message); load(); });
  }
}
async function loadTasks() {
  try {
    const res = await api("/api/tasks?limit=15");
    state.tasksList = Array.isArray(res && res.tasks) ? res.tasks : [];
  } catch {
    state.tasksList = state.tasksList || [];
  }
}
async function load() {
  const y = window.scrollY;
  state.snap = await api("/api/snapshot");
  if (!state.uiTheme && state.snap && state.snap.ui_theme) applyTheme(state.snap.ui_theme);
  await loadTasks();
  const parsed = parseHash(location.hash);
  if (parsed.view) state.view = parsed.view;
  if (parsed.view === "wiki" && parsed.wikiRepo) {
    state.wikiRepo = parsed.wikiRepo;
    state.wikiPath = parsed.wikiPath || "";
    await openWiki(state.wikiRepo);
  } else {
    render();
  }
  const version = document.getElementById("version");
  if (version) version.textContent = "v" + state.snap.version;
  window.scrollTo(0, y);
  if (state.detailId) toggleContrib(state.detailId);
  reattachActiveTasks();
  consumeCaptureQuery();
}
