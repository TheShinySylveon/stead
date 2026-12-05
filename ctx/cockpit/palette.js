// Command Palette v2: ranked/fuzzy scoring, ARIA listbox/option a11y, and async FTS5 body search.
function scorePaletteMatch(query, label, meta, kind) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return 1;
  const lbl = String(label || "").toLowerCase();
  const hay = (lbl + " " + String(meta || "").toLowerCase() + " " + String(kind || "").toLowerCase());
  if (lbl === q) return 100;
  if (lbl.startsWith(q)) return 85;
  if (lbl.includes(" " + q) || lbl.includes("-" + q) || lbl.includes("/" + q)) return 75;
  if (lbl.includes(q)) return 65;
  if (hay.includes(q)) return 45;
  // Ordered fuzzy subsequence match on label (e.g. "sg" -> "Sync GitHub")
  let qi = 0;
  for (let i = 0; i < lbl.length && qi < q.length; i++) {
    if (lbl[i] === q[qi]) qi++;
  }
  return qi === q.length ? 25 : 0;
}

function paletteItems(query, extraHits) {
  const q = String(query || "").trim().toLowerCase();
  const s = state.snap || {};
  const scored = [];
  const seenKeys = new Set();
  const add = (label, meta, kind, run, key) => {
    const score = scorePaletteMatch(q, label, meta, kind);
    if (!score) return;
    const dedup = key || (kind + ":" + label);
    if (seenKeys.has(dedup)) return;
    seenKeys.add(dedup);
    scored.push({ score, label, meta, kind, run });
  };
  const mode = typeof effectiveUiMode === "function" ? effectiveUiMode() : "simplified";
  const allowedViews = (typeof SIMPLIFIED_VIEWS !== "undefined" && mode === "simplified")
    ? SIMPLIFIED_VIEWS : VALID_VIEWS;
  const VIEW_DESC = {
    home: "Needs you, projects, runs & timeline",
    inbox: "Unsorted capture & fast triage",
    tasks: "Kanban board by task status",
    projects: "Onboard or manage project spaces",
    repos: "Issues, specs, build queue & repo settings",
    wiki: "Auto-updating Markdown docs & Obsidian",
    library: "Private notes, ADRs & meeting records",
    factories: "Named pipelines, prompts & evals",
    improvements: "Model-proposed eval, prompt & code changes",
    settings: "Models, budgets, MCP, server & maintenance",
  };
  for (const [id, label] of VIEWS) {
    if (allowedViews.has(id)) add(label, VIEW_DESC[id] || "Workspace section", "View", () => go(id), "view:" + id);
  }
  add("Sync GitHub", "Refresh read-only PRs and issues", "Action", async () => {
    if (!(await go("repos", { reposTab: "pipeline" }))) return;
    const btn = document.querySelector('[data-sync="0"]');
    if (btn) btn.click();
  });
  add("Sync Markdown wiki", "Rebuild context/wiki/ & Obsidian mirror", "Action", async () => {
    try {
      const res = await api("/api/wiki/sync", { method: "POST", body: "{}" });
      toast(`Wiki synced (${res.created_count || 0} created, ${res.updated_count || 0} updated)`);
      await load();
    } catch (err) { toast(err.message); }
  });
  add("Toggle color theme", "Cycle system / light / dark theme", "Action", () => {
    const btn = document.querySelector("[data-ui-theme]");
    if (btn) btn.click();
  });
  add(mode === "simplified" ? "Switch to Advanced view" : "Switch to Simplified view",
    mode === "simplified" ? "Show Home, Tasks, Projects, Library & Improvements" : "Focus on Pipeline, Wiki, Inbox, Factories & Settings",
    "Action", () => {
      const btn = document.querySelector("[data-ui-mode]");
      if (btn) btn.click();
    });
  add("Quick capture", "Capture to Inbox, Task, or Document (N)", "Action", () => openQuickCapture());
  if (allowedViews.has("tasks")) {
    add("Add a new task", "Jump to Tasks quick-add", "Action", async () => {
      await go("tasks");
      const inp = document.querySelector('#add-task input[name="title"]');
      if (inp) inp.focus();
    });
  }
  add("Keyboard shortcuts", "Show shortcuts cheatsheet (?)", "Action", () => openShortcuts());
  const replaceReader = (run) => async () => {
    if (await closeReader(false)) await run();
  };
  const read = (type, id) => replaceReader(() => openReader(type, id));
  for (const r of (s.repos || [])) {
    add("Configure " + r.title, r.url || r.kind || "Repo settings", "Action", replaceReader(() => openRepoSettings(r.id)), "repo-cfg:" + r.id);
  }
  for (const p of (s.projects || [])) add(p.title, p.status || "active", "Project", read("project", p.id), "project:" + p.id);
  for (const t of (s.tasks || [])) add(t.title, (t.status || "to-do") + " · " + projectName(t.project), "Task", read("task", t.id), "task:" + t.id);
  for (const d of (s.documents || [])) add(d.title, projectName(d.project), "Document", read("document", d.id), "document:" + d.id);
  for (const m of (s.meetings || [])) add(m.title, projectName(m.project), "Meeting", read("meeting", m.id), "meeting:" + m.id);
  for (const c of (s.pipeline || [])) add(c.title, repoName(c.repo) + (c.number ? " · #" + c.number : " · local"), "Pipeline", read("contribution", c.act_id || c.id), "contribution:" + (c.act_id || c.id));
  for (const i of (s.inbox || [])) add(i.title || i.name, i.updated || "Inbox", "Inbox", read("inbox", i.name), "inbox:" + i.name);

  for (const h of (extraHits || [])) {
    const dedup = (h.type || "object") + ":" + (h.id || h.path);
    if (seenKeys.has(dedup)) continue;
    seenKeys.add(dedup);
    scored.push({
      score: 40,
      label: h.title || h.id || h.path,
      meta: (h.snippet || h.path || "Full-text match").slice(0, 120),
      kind: (TYPE_LABEL[h.type] || h.type || "Match") + " · FTS",
      run: read(h.type, h.id),
    });
  }
  if (q) scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, 16);
}

let _paletteSearchTimer = null;
let _paletteSearchSeq = 0;

function schedulePaletteSearch(query) {
  if (_paletteSearchTimer) clearTimeout(_paletteSearchTimer);
  const q = String(query || "").trim();
  if (q.length < 2) {
    state._paletteFtsHits = [];
    return;
  }
  const seq = ++_paletteSearchSeq;
  _paletteSearchTimer = setTimeout(async () => {
    try {
      const res = await api("/api/search?q=" + encodeURIComponent(q));
      if (seq !== _paletteSearchSeq || String(state.paletteQ || "").trim() !== q) return;
      const rows = Array.isArray(res) ? res : (Array.isArray(res && res.results) ? res.results : []);
      state._paletteFtsHits = rows.slice(0, 6);
      renderPaletteList();
    } catch {
      // Offline or transient error: keep instant local matches.
    }
  }, 180);
}

function renderPaletteList() {
  const dlg = document.getElementById("palette");
  const list = dlg && dlg.querySelector(".palette-list");
  if (!list) return;
  const items = paletteItems(state.paletteQ, state._paletteFtsHits);
  state._paletteItems = items;
  if (state.paletteIdx >= items.length) state.paletteIdx = 0;
  list.innerHTML = items.length ? items.map((it, i) => `
    <button type="button" role="option" id="palette-opt-${i}" class="palette-item" data-palette-idx="${i}" aria-selected="${i === state.paletteIdx}">
      <span style="min-width:0"><strong class="clip" style="display:block">${esc(it.label)}</strong><span class="meta">${esc(it.meta)}</span></span>
      ${chip(it.kind)}
    </button>`).join("") : `<div class="empty" style="margin:8px">No matching views, actions, or objects.</div>`;
  const inp = document.getElementById("palette-input");
  if (inp) {
    if (items.length) inp.setAttribute("aria-activedescendant", "palette-opt-" + state.paletteIdx);
    else inp.removeAttribute("aria-activedescendant");
  }
}

function openPalette() {
  const dlg = document.getElementById("palette");
  if (!dlg || document.getElementById("modal").open) return;
  state.paletteQ = "";
  state.paletteIdx = 0;
  state._paletteFtsHits = [];
  dlg.innerHTML = `
    <input type="search" class="palette-input" id="palette-input" role="combobox" aria-expanded="true" aria-autocomplete="list" aria-controls="palette-list" placeholder="Jump to a view, object, or action…" aria-label="Command palette">
    <div id="palette-list" class="palette-list" role="listbox" aria-label="Matches"></div>
    <div class="palette-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> navigate · <kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div>`;
  renderPaletteList();
  if (!dlg.open) dlg.showModal();
  const inp = document.getElementById("palette-input");
  if (inp) inp.focus();
}
