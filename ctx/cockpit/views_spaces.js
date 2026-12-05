// Wiki space, Inbox, Improvements, Factories, Settings, Doctor report, Reader drawer, and View dispatcher.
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
  String(markdown || "").split(/\r?\n/).forEach(line => {
    const match = line.match(/^(#{2,3}) (.+)$/);
    if (match) rows.push({ level: match[1].length, text: match[2] });
  });
  if (rows.length < 2) return "";
  return `<div class="wiki-toc"><div class="section-title">On this page</div>${rows.map(row =>
    `<button type="button" class="linkish meta" data-wiki-heading="${esc(headingId(row.text))}" style="display:block;text-align:left;padding-left:${(row.level - 2) * 12}px">${esc(row.text)}</button>`).join("")}</div>`;
}
function obsidianUri(absPath) {
  const clean = String(absPath || "").trim();
  if (!clean) return "";
  return "obsidian://open?path=" + encodeURIComponent(clean);
}
function renderWikiAutoCard() {
  const ws = (state.snap && state.snap.wiki_sync) || {};
  const cfg = ws.config || { auto_sync: true, obsidian_vault: "", obsidian_vault_name: "", architecture_map: true };
  const shared = !!(state.snap && state.snap.shared_server);
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  const adminRo = (isViewer() || (shared && state.snap.session_role !== "admin")) ? ' disabled title="Admin role required"' : "";
  const autoOn = cfg.auto_sync !== false;
  const totalPages = Number(ws.total_pages || 0);
  const spaceCount = Number(ws.space_count || 0);
  const spacePages = (ws.spaces || []).reduce((acc, sp) => acc + Number(sp.page_count || 0), 0);
  const countSummary = spacePages > 0
    ? `${spacePages} space page${spacePages === 1 ? "" : "s"}${totalPages > spacePages ? " (+ Home.md)" : ""}`
    : `${totalPages} page${totalPages === 1 ? "" : "s"}`;
  const mirrorNote = cfg.obsidian_vault
    ? ` · Obsidian mirror: <code>${esc(cfg.obsidian_vault)}</code>`
    : "";
  const vaultForm = shared ? "" : disclose(
    "Obsidian vault mirror & auto-wiki settings",
    `<form class="stack" id="wiki-auto-form" style="margin-top:8px">
      <div class="meta">Markdown wiki files auto-update in <code>${esc(ws.wiki_dir || "context/wiki")}</code> with Obsidian <code>[[wikilinks]]</code>. Notes you add outside <code>&lt;!-- stead:wiki:start/end --&gt;</code> markers are preserved.</div>
      ${field("External Obsidian vault folder <span class=\"meta\">optional mirror into Stead Wiki/</span>", `<input type="text" name="obsidian_vault" value="${esc(cfg.obsidian_vault || "")}" placeholder="/path/to/your/ObsidianVault"${adminRo}>`)}
      <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="architecture_map"${cfg.architecture_map !== false ? " checked" : ""}${adminRo}> Generate <code>Architecture.md</code> from linked repo code maps</label>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="submit" class="primary"${adminRo}>Save &amp; sync wiki</button>
        ${cfg.obsidian_vault ? `<button type="button" class="quiet" data-wiki-clear-vault${adminRo}>Clear Obsidian mirror</button>` : ""}
      </div>
    </form>`,
  );
  const projectOpts = (state.snap.projects || []).map(p => `<option value="project:${esc(p.id)}">Project: ${esc(p.title)}</option>`).join("");
  const repoOpts = (state.snap.repos || []).map(r => `<option value="repo:${esc(r.id)}">Repo: ${esc(r.title)}</option>`).join("");
  const createImportForm = disclose(
    "Create or import an existing wiki",
    `<form class="stack" id="wiki-create-import-form" style="margin-top:8px">
      <div class="meta">Create a brand-new project wiki, or import an existing Markdown wiki / Obsidian folder / repo <code>docs/</code> into a new or existing space.</div>
      <div class="inline fields" style="margin:0">
        ${field("Target space <span class=\"meta\">or create new</span>", `<select name="target"${ro}><option value="">+ Create new project wiki</option>${projectOpts}${repoOpts}</select>`)}
        ${field("New project title <span class=\"meta\">when creating new</span>", `<input type="text" name="title" placeholder="e.g. Payments Platform"${ro}>`)}
      </div>
      ${shared ? "" : field("Existing wiki or docs path <span class=\"meta\">optional — folder or .md file (blank on a linked repo auto-imports docs/ &amp; wiki/)</span>", `<input type="text" name="source" placeholder="/path/to/repo.wiki or /path/to/Obsidian/Project"${adminRo}>`)}
      ${shared ? "" : `<label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="overwrite" value="1"${adminRo}> Overwrite locally edited Stead copies when source changed</label>`}
      <div><button type="submit" class="primary"${ro}>Create / Import wiki</button></div>
    </form>`,
  );
  return `<div class="panel" id="wiki-auto-card" style="padding:12px 14px;margin-bottom:14px">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
      <div>
        <strong>Auto-updating Markdown Wiki</strong>
        ${chip(autoOn ? "Auto-sync ON" : "Auto-sync OFF", autoOn ? "done" : "")}
        <div class="meta" style="margin-top:4px">${countSummary} across ${spaceCount} space${spaceCount === 1 ? "" : "s"} in <code>${esc(ws.wiki_dir || "context/wiki")}</code>${mirrorNote}</div>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button type="button" class="primary" data-wiki-sync${ro}>Sync wiki now</button>
        <button type="button" class="quiet" data-wiki-auto-toggle="${autoOn ? "0" : "1"}"${adminRo}>${autoOn ? "Pause auto-sync" : "Enable auto-sync"}</button>
      </div>
    </div>
    ${createImportForm}
    ${vaultForm}
  </div>`;
}
function renderWiki() {
  const repos = (state.snap.repos || []).filter(match);
  const ws = (state.snap && state.snap.wiki_sync) || {};
  const spaces = ws.spaces || [];
  const shared = !!(state.snap && state.snap.shared_server);
  const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
  if (!state.wikiRepo) {
    const projectOnlySpaces = spaces.filter(sp => sp.kind === "project" && (!sp.repo_ids || !sp.repo_ids.length)).filter(match);
    const spaceForRepo = (rid) => spaces.find(sp => (sp.repo_ids || []).includes(rid));
    return `${renderWikiAutoCard()}<p class="meta">Choose a repo or project space. Each space auto-generates Obsidian-compatible Markdown pages as docs, specs, decisions, tasks, and code maps become relevant.</p>
      <div class="grid">${repos.map(repo => {
        const sp = spaceForRepo(repo.id);
        const obs = (!shared && sp && sp.abs_home_path) ? `<a class="quiet" href="${esc(obsidianUri(sp.abs_home_path))}" style="font-size:var(--text-xs);padding:2px 7px;text-decoration:none" title="Open in Obsidian">Obsidian</a>` : "";
        return `<div class="card" style="display:block;text-align:left">
          <button type="button" class="linkish" data-wiki-open="${esc(repo.id)}" style="font-weight:600;padding:0">${esc(repo.title)}</button>
          <div class="meta">${esc(repo.kind)} · ${esc(repo.status)}${repo.url ? " · " + esc(repo.url) : ""}</div>
          ${sp ? `<div class="meta" style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center"><code>${esc(sp.home_path)}</code><span>(${sp.page_count} page${sp.page_count === 1 ? "" : "s"})</span>${obs}</div>` : ""}
        </div>`;
      }).join("") || (projectOnlySpaces.length ? "" : `<div class="empty">${state.q ? "No repos match the filter." : "No repos or projects yet. Add one on Projects or Repos."}</div>`)}</div>
      ${projectOnlySpaces.length ? `<div class="section-title" style="margin-top:16px">Project wikis (no repo linked yet)</div>
        <div class="grid" id="wiki-project-spaces">${projectOnlySpaces.map(sp => {
          const obs = (!shared && sp.abs_home_path) ? `<a class="quiet" href="${esc(obsidianUri(sp.abs_home_path))}" style="font-size:var(--text-xs);padding:2px 7px;text-decoration:none">Open in Obsidian</a>` : "";
          return `<div class="card" style="display:block;text-align:left">
            <button type="button" class="linkish" data-open data-type="project" data-id="${esc(sp.project_id)}" style="font-weight:600;padding:0">${esc(sp.title)}</button>
            <div class="meta"><code>${esc(sp.home_path)}</code> · ${sp.page_count} page${sp.page_count === 1 ? "" : "s"}</div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
              <button type="button" class="quiet" data-wiki-sync-project="${esc(sp.project_id)}"${ro}>Sync</button>
              ${shared ? "" : `<button type="button" class="quiet" data-wiki-enrich-project="${esc(sp.project_id)}"${ro}>Enrich with model</button>`}
              ${obs}
            </div>
          </div>`;
        }).join("")}</div>` : ""}`;
  }
  if (!state.wiki) return `<p class="meta">Loading ${esc(state.wikiRepo)}…</p>`;
  const data = state.wiki;
  const page = state.wikiPageData && state.wikiPageData.page;
  const activeSpace = spaces.find(sp => (sp.repo_ids || []).includes(data.repo.id));
  const obsBtn = (!shared && activeSpace && activeSpace.abs_home_path)
    ? `<a class="quiet btn-link" href="${esc(obsidianUri(activeSpace.abs_home_path))}" title="Open ${esc(activeSpace.home_path)} in Obsidian">Open in Obsidian</a>`
    : "";
  const header = `
    <div class="inline wiki-head-bar" style="justify-content:space-between;margin-bottom:0">
      <div class="meta">${esc(data.repo.kind)} · ${esc(data.repo.status)}${data.repo.url ? " · " + esc(data.repo.url) : ""}${activeSpace ? ` · <code>${esc(activeSpace.home_path)}</code>` : ""}</div>
      <div class="wiki-head-actions">
        <button type="button" class="quiet" data-wiki-sync-repo="${esc(data.repo.id)}"${ro}>Sync wiki</button>
        ${obsBtn}
        <button type="button" class="quiet" data-wiki-focus aria-pressed="${state.wikiFocus}">${state.wikiFocus ? "Show tree" : "Focus"}</button>
        <button type="button" class="quiet" popovertarget="wiki-actions-popover">More ▾</button>
        <div id="wiki-actions-popover" popover="auto" class="action-popover">
          ${shared ? "" : `<button type="button" class="action-popover-item" data-wiki-import-repo="${esc(data.repo.id)}"${ro}>Import docs</button>`}
          ${shared ? "" : `<button type="button" class="action-popover-item" data-wiki-enrich-repo="${esc(data.repo.id)}"${ro}>Enrich with model</button>`}
          <button type="button" class="action-popover-item" data-wiki-arrange${ro}>${state.wikiArrange ? "Done arranging" : "Arrange pages"}</button>
          <button type="button" class="action-popover-item" data-wiki-request-open${ro}>Request a change</button>
        </div>
        <button type="button" class="quiet" data-wiki-picker>Change repo</button>
      </div>
    </div>
    <form class="inline wiki-search-form" id="wiki-search" style="margin:8px 0 6px">
      <input type="search" name="q" value="${esc(state.wikiSearchQ || "")}" placeholder="Search ${esc(data.repo.title)}…" aria-label="Search this repo wiki" style="flex:1;min-width:180px">
      <label class="meta wiki-search-global-lbl"><input type="checkbox" name="global" id="wiki-search-global"${state.wikiSearchGlobal ? " checked" : ""}> Global (.stead/ mounts)</label>
      <button type="submit" class="quiet">Search wiki</button>
      ${state.wikiSearchResults !== null ? `<button type="button" class="quiet" data-wiki-search-clear>Clear</button>` : ""}
    </form>
    ${state.wikiSearchResults !== null ? `<div class="panel" style="padding:10px 12px;margin-bottom:10px" data-wiki-search-results>
      <div class="meta" style="margin-bottom:6px">Wiki search “${esc(state.wikiSearchQ)}”: ${state.wikiSearchResults.length} match${state.wikiSearchResults.length === 1 ? "" : "es"}</div>
      ${state.wikiSearchResults.length ? `<div class="list">${state.wikiSearchResults.map(r => r.mounted
        ? `<div class="row" style="cursor:default">
          <span><strong>${esc(r.title || r.id)}</strong><br><small>${esc(r.snippet || "")}</small></span>
          <span class="chips">${chip("mounted · " + (r.repo || ""))}${chip(TYPE_LABEL[r.type] || r.type)}</span>
        </div>`
        : `<button type="button" class="row" data-open data-type="${esc(r.type)}" data-id="${esc(r.id)}">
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
  const isNarrow = typeof window !== "undefined" && Number(window.innerWidth || 1280) <= 960;
  const nav = `<details class="wiki-nav-wrap"${isNarrow ? "" : " open"}><summary class="wiki-nav-toggle">Pages (${(data.tree || []).length})</summary><nav class="wiki-nav" aria-label="Wiki pages">${wikiTree(data.tree, page ? page.path : "overview", 0, data.pinned, state.wikiArrange)}</nav></details>`;
  const pl = (n, one, many) => `${n || 0} ${(n || 0) === 1 ? one : many}`;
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
        ${chip(pl(counts.specs_open, "open spec", "open specs"))}
        ${chip(pl(counts.decisions, "decision", "decisions"))}
        ${chip(pl(counts.tasks_open, "open task", "open tasks"))}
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
  const defaultTriageProj = state.lastTriageProject && (state.snap.projects || []).some(p => p.id === state.lastTriageProject)
    ? state.lastTriageProject
    : undefined;
  return `
    <form class="stack" id="capture" style="margin-bottom:10px">
      <div class="inline" style="margin:0">
        <input type="text" name="title" placeholder="Capture a thought" required maxlength="200" aria-label="Capture title" style="flex:1;min-width:200px"${ro}>
        <select name="kind" aria-label="Inbox kind" style="width:auto"${ro}>
          <option value="note">Note</option>
          <option value="decision">Decision</option>
          <option value="glossary">Glossary</option>
          <option value="rule">Rule</option>
        </select>
      </div>
      <div class="inline" style="margin:0">
        <textarea name="body" maxlength="20000" placeholder="Optional detail (Ctrl+Enter to capture). Lands in inbox/ for triage — not in a contribution file." aria-label="Capture body" style="min-height:44px;flex:1"${ro}></textarea>
        <button class="primary" type="submit"${ro}>Drop in inbox</button>
      </div>
    </form>
    ${disclose("Import a file (.eml, .ics, .md, .txt, .vtt, .srt)",
      `<form class="inline" id="import-inbox" style="margin:0">
        <input type="file" name="file" accept=".eml,.ics,.md,.txt,.vtt,.srt" required aria-label="Import a file"${ro}>
        <button class="quiet" type="submit"${ro}>Import to inbox</button>
        <span class="meta">Local only — converts transcripts, emails, and calendar invites into inbox notes.</span>
      </form>`, "inbox-import")}
    <div style="margin-top:12px">${kindPills}</div>
    <div class="panel-head" style="justify-content:flex-start;gap:8px"><span class="section-title" style="margin:0">Waiting</span><span class="badge">${items.length}</span></div>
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
          <select name="project" aria-label="Project for ${esc(item.title || item.name)}"${ro}>${projectOptions(defaultTriageProj)}</select>
          <input type="text" name="title" placeholder="Override title (optional)" aria-label="Filed title for ${esc(item.title || item.name)}" style="min-width:160px;flex:1;max-width:260px"${ro}>
          <button class="quiet" type="submit"${ro}>File</button>
        </form>
      </div>`).join("")}</div>` : `<div class="empty">${state.inboxKind ? "No " + esc(state.inboxKind) + " items in inbox." : "Inbox is clear."}</div>`}`;
}
function renderImprovements() {
  const items = (state.snap.improvements || []).filter(match);
  const typeLabel = t => ({ "eval-case": "Eval case", "pipeline-eval": "Pipeline eval", "prompt": "Prompt", "code": "Code", "slop-rule": "Anti-slop rule" }[t] || t);
  const typeTone = t => ({ "eval-case": "done", "prompt": "review", "code": "doing", "slop-rule": "review" }[t] || "");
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
  const NEEDS = {project: "a project", contribution: "an approved spec", repo: "a repository", none: "no input (whole cache)"};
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
          <button class="quiet" type="submit">Assemble shadow</button></form>`;
    } else if (f.needs === "repo") {
      const opts = (state.snap.repos || []).map(r => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join("");
      form = `<p class="meta">Assembles a local shadow bundle for one repo. Check Draft with model to write output.md. Nothing is posted to GitHub.</p>
        <form class="inline" data-factory="${esc(f.name)}" data-needs="repo">
          <select name="repo" aria-label="Repo for ${esc(f.name)}" ${(state.snap.repos || []).length ? "" : "disabled"}>${opts}</select>
          ${draftBox}
          <button class="quiet" type="submit" ${(state.snap.repos || []).length ? "" : "disabled"}>Assemble shadow</button></form>`;
    } else {
      form = `<p class="meta">Assembles a local shadow bundle. Check Draft with model to write output.md. Nothing is posted to GitHub.</p>
        <form class="inline" data-factory="${esc(f.name)}" data-needs="none">
          ${draftBox}
          <button class="quiet" type="submit">Assemble shadow</button></form>`;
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
          ${t.status === "running" && t.kind === "build" && t.target && !state.snap.shared_server && !isViewer() ? `<button type="button" class="quiet" data-steer-build="${esc(t.target)}">Steer</button>` : ""}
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
        <p class="meta">Create a blank custom factory or start from a built-in template (e.g. Inbound OSS PR triage, which scaffolds a repo-scoped read-only preset).</p>
        <div class="inline fields" style="margin:0">
          ${field("Template", `<select name="template" aria-label="Factory template"><option value="">Blank</option><option value="inbound-pr-triage">Inbound OSS PR triage</option></select>`)}
          ${field("Input", `<select name="input" aria-label="Factory input"><option value="project">project</option><option value="contribution">contribution</option><option value="repo">repo</option><option value="none">none</option></select>`)}
        </div>
        <input type="text" name="name" placeholder="factory-name (optional for preset)" maxlength="40" pattern="[a-z][a-z0-9-]*" aria-label="New factory name">
        <input type="text" name="title" placeholder="What it drafts (one line; optional for preset)" maxlength="80" aria-label="New factory title">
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
  const settingsFold = (title, metaHtml, innerHtml, key, openDefault = false, cardId = "") => {
    const open = (state.openDetails && state.openDetails.has(key)) || openDefault ? " open" : "";
    const idAttr = cardId ? ` id="${esc(cardId)}"` : "";
    return `<details class="panel settings-fold"${idAttr} data-disclose-key="${esc(key)}"${open}><summary class="settings-fold-head"><span><strong>${title}</strong>${metaHtml ? ` <span class="meta">${metaHtml}</span>` : ""}</span></summary><div class="settings-fold-body">${innerHtml}</div></details>`;
  };
  const EVENT_LABELS = {
    spec_drafted: "Spec drafted",
    build_completed: "Build completed",
    build_failed: "Build failed",
    ci_repair_needed: "CI repair needed",
    spend_cap_warning: "Spend cap warning",
  };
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
      <details class="disclose" id="add-model-fold" style="margin-top:10px">
        <summary>Add or edit a model profile</summary>
        <div class="disclose-body">
          <form class="stack" id="add-model" style="margin:0">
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
        </div>
      </details>
    </div>
    ${(() => {
      const ot = (state.snap && state.snap.otel) || {};
      const otBody = `<p class="meta" style="margin-top:0">Export <code>gen_ai.*</code> OTLP/HTTP trace spans for model calls and builds. Stored in gitignored <code>stead.json</code>.</p>
        <form class="stack" id="otel-config-form" style="margin-bottom:0">
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="enabled"${ot.enabled ? " checked" : ""}> Enable OTLP/HTTP span export</label>
          <div class="settings-grid">
            ${field("OTLP endpoint", `<input type="text" name="endpoint" value="${esc(ot.endpoint || "")}" placeholder="https://otel.example.com/v1/traces">`)}
            ${field("Service name", `<input type="text" name="service_name" value="${esc(ot.service_name || "stead")}" placeholder="stead">`)}
            ${field("Headers env var", `<input type="text" name="headers_env" value="${esc(ot.headers_env || "")}" placeholder="STEAD_OTEL_HEADERS">`)}
          </div>
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="include_prompts"${ot.include_prompts ? " checked" : ""}> Include prompt/completion text</label>
          <div><button type="submit" class="quiet">Save OpenTelemetry</button></div>
        </form>`;
      return settingsFold("OpenTelemetry (<code>gen_ai.*</code> spans)", ot.enabled ? chip("Enabled", "done") : "Off", otBody, "settings-otel", Boolean(ot.enabled), "otel-settings-card");
    })()}`;
  } else if (tab === "factory") {
    const fReach = (state.snap.factory || {}).reach || "shadow";
    const schedPlatform = String((state.snap.schedule || {}).platform || "").toLowerCase();
    const schedSupported = schedPlatform === "windows" || schedPlatform === "win32" || schedPlatform === "darwin" || schedPlatform.startsWith("linux");
    const schedPlatformLabel = (schedPlatform === "windows" || schedPlatform === "win32")
      ? "Windows"
      : (schedPlatform === "darwin" ? "macOS" : (schedPlatform.startsWith("linux") ? "Linux" : (schedPlatform || "this OS")));
    body = `
    <div class="section-title" style="margin-top:0">Factory defaults &amp; kill switch</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
        <strong>Software factory</strong>
        ${chip(stopped ? "Builds stopped" : "Builds active", stopped ? "fail" : "done")}
      </div>
      <p class="meta">Install default is <strong>${esc((state.snap.factory || {}).trigger || "on-demand")}</strong> / <strong>${esc(reachLabel(fReach))}</strong> — ${esc(REACH_DESC[fReach] || "")} A repo can set a lower ceiling or opt into Deliver explicitly. Saving defaults pushes nothing.</p>
      <form class="stack" id="set-factory" style="margin-bottom:10px">
        <div class="settings-grid">
          ${field("Trigger", `<select name="trigger">${options(state.snap.choices.factory_trigger, (state.snap.factory || {}).trigger || "on-demand")}</select>`)}
          ${field("Default autonomy", `<select name="reach">${reachOptions(state.snap.choices.factory_reach_install, fReach)}</select>`)}
          ${field("Build minutes", `<input type="number" name="build_minutes" min="1" max="1440" placeholder="240" value="${esc((state.snap.factory || {}).build_minutes || 240)}">`)}
          ${field("Builds/day", `<input type="number" name="max_builds_per_day" min="0" max="100" placeholder="3" value="${esc((state.snap.factory || {}).max_builds_per_day ?? 3)}">`)}
          ${field("Max tokens", `<input type="number" name="max_tokens_per_build" min="0" placeholder="10000000" value="${esc((state.snap.factory || {}).max_tokens_per_build ?? 10000000)}">`)}
          ${field("Max USD / build", `<input type="number" name="max_cost_per_build_usd" min="0" step="0.01" placeholder="0" value="${esc((state.snap.factory || {}).max_cost_per_build_usd ?? 0)}">`)}
          ${field("Max USD / day", `<input type="number" name="max_spend_per_day_usd" min="0" step="0.01" placeholder="0" value="${esc((state.snap.factory || {}).max_spend_per_day_usd ?? 0)}">`)}
          ${field("Max USD / month", `<input type="number" name="max_spend_per_month_usd" min="0" step="0.01" placeholder="0" value="${esc((state.snap.factory || {}).max_spend_per_month_usd ?? 0)}">`)}
        </div>
        <div><button class="primary" type="submit">Save factory default</button></div>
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
        <button type="button" class="quiet" data-schedule="install" ${schedSupported ? "" : "disabled"}>Install on ${esc(schedPlatformLabel)}</button>
        <button type="button" class="quiet" data-schedule="uninstall" ${schedSupported ? "" : "disabled"}>Uninstall schedule</button>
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
        <button type="button" class="quiet" data-monitor="install" ${schedSupported ? "" : "disabled"}>Install on ${esc(schedPlatformLabel)}</button>
        <button type="button" class="quiet" data-monitor="uninstall" ${schedSupported ? "" : "disabled"}>Uninstall schedule</button>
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
    <div class="settings-folds" style="margin-top:12px">
    ${settingsFold(
      "Capture webhook",
      (state.snap.hook || {}).set ? chip("Enabled", "done") : "Not set",
      `<p class="meta" style="margin-top:0">${(state.snap.hook || {}).set ? "A webhook token is set. POST /hook accepts X-Stead-Hook, GitHub X-Hub-Signature-256, or GitLab X-Gitlab-Token." : "No webhook token. Enable it to accept Stead, GitHub, or GitLab webhooks into inbox/."} It never runs a factory.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="quiet" data-hook>${(state.snap.hook || {}).set ? "Rotate webhook token" : "Enable webhook"}</button>
        ${(state.snap.hook || {}).set ? `<button type="button" class="danger" data-hook-revoke>Revoke webhook</button>` : ""}
      </div>
      ${state.hookToken ? `<div class="banner" style="margin-top:8px"><span>Webhook token, shown once: <code>${esc(state.hookToken)}</code></span><button type="button" class="quiet" data-copy="${esc(state.hookToken)}" data-copy-label="Webhook token">Copy</button></div>` : ""}`,
      "settings-hook",
      Boolean((state.snap.hook || {}).set || state.hookToken),
    )}
    ${(() => {
      const n = (state.snap && state.snap.notify) || {};
      const evs = new Set(n.events || []);
      const allEvs = n.available_events || ["spec_drafted", "build_completed", "build_failed", "ci_repair_needed", "spend_cap_warning"];
      const active = Boolean(n.desktop || n.bell || n.webhook_set);
      const notifyBody = `<p class="meta" style="margin-top:0">Get alerted when a background build completes, fails, or needs approval. Webhook URLs stay in gitignored <code>stead.json</code>.${n.webhook_set ? ` Current webhook: <code>${esc(n.webhook_redacted || "configured")}</code>.` : ""}</p>
        <form class="stack" id="notify-config-form" style="margin-bottom:0">
          <div style="display:flex;gap:14px;flex-wrap:wrap">
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="desktop"${n.desktop ? " checked" : ""}> Native OS desktop notifications</label>
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="bell"${n.bell ? " checked" : ""}> Terminal bell</label>
          </div>
          <div class="inline fields" style="margin:0">
            ${field("Webhook format", `<select name="webhook_kind">${["generic", "slack", "discord"].map(k => `<option value="${k}" ${(n.webhook_kind || "generic") === k ? "selected" : ""}>${k}</option>`).join("")}</select>`)}
            ${field("HTTPS webhook URL <span class=\"meta\">leave blank to keep</span>", `<input type="text" name="webhook_url" placeholder="https://hooks.slack.com/services/...">`)}
          </div>
          <div style="display:flex;gap:12px;flex-wrap:wrap">
            ${allEvs.map(ev => `<label class="meta" style="display:inline-flex;gap:5px;align-items:center"><input type="checkbox" name="events" value="${esc(ev)}"${evs.has(ev) ? " checked" : ""}> ${esc(EVENT_LABELS[ev] || ev.replace(/_/g, " "))}</label>`).join("")}
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="submit" class="quiet">Save notifications</button>
            <button type="button" class="quiet" data-notify-test>Send test notification</button>
            ${n.webhook_set ? `<button type="button" class="danger" data-notify-clear-webhook>Clear webhook</button>` : ""}
          </div>
        </form>`;
      return settingsFold("Notifications (OS desktop &amp; webhooks)", active ? chip("Configured", "done") : "Off", notifyBody, "settings-notify", active, "notify-settings-card");
    })()}
    ${(() => {
      const co = (state.snap && state.snap.chatops) || { enabled: true };
      const coEnabled = co.enabled !== false;
      const coSecrets = co.secrets || co.providers || {};
      const hasSlack = Boolean(co.slack_configured ?? co.slack ?? coSecrets.slack);
      const hasDiscord = Boolean(co.discord_configured ?? co.discord ?? coSecrets.discord);
      const hasTelegram = Boolean(co.telegram_configured ?? co.telegram ?? coSecrets.telegram);
      const hasSocketMode = Boolean(co.socket_mode_configured ?? co.socket_mode ?? coSecrets.socket_mode);
      const anyProvider = hasSlack || hasDiscord || hasTelegram || hasSocketMode;
      const coBody = `<p class="meta" style="margin-top:0">Cryptographically verified HTTPS control plane for <code>POST /api/chatops</code>. Plaintext HTTP requests are always refused.</p>
        <div class="chips" style="margin:8px 0">
          ${chip(coEnabled ? "Enabled" : "Disabled", coEnabled ? "done" : "blocked")}
          ${chip(co.tls_enabled ? "HTTPS ready" : "HTTPS required (inactive on HTTP)", co.tls_enabled ? "done" : "review")}
          ${chip("Slack: " + (hasSlack ? "configured" : "not set"), hasSlack ? "done" : "")}
          ${chip("Discord: " + (hasDiscord ? "configured" : "not set"), hasDiscord ? "done" : "")}
          ${chip("Telegram: " + (hasTelegram ? "configured" : "not set"), hasTelegram ? "done" : "")}
          ${chip("Socket Mode: " + (hasSocketMode ? "configured" : "not set"), hasSocketMode ? "done" : "")}
        </div>
        <form class="stack" id="chatops-config-form" style="margin:8px 0 0">
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="enabled"${coEnabled ? " checked" : ""}> Enable POST /api/chatops endpoint</label>
          <div><button type="submit" class="quiet">Save ChatOps</button></div>
        </form>`;
      return settingsFold("ChatOps (HTTPS Slack / Discord / Telegram)", anyProvider ? chip("Configured", "done") : "Optional", coBody, "settings-chatops", anyProvider, "chatops-settings-card");
    })()}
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
    <div class="section-title">Workspace &amp; onboarding</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px" id="workspace-settings-card">
      ${(() => {
        const ws = (state.snap && state.snap.workspace) || {};
        const dismissed = !!(state.snap && state.snap.onboarding_dismissed);
        const demoOn = !!(state.snap && state.snap.demo_mode);
        const ro = state.snap.shared_server ? ' disabled title="Local mode only"' : "";
        const recents = Array.isArray(ws.recent_roots) ? ws.recent_roots : [];
        const recentsHtml = recents.length
          ? `<div class="meta" style="margin-top:10px">Recent workspaces: ${recents.map(r => r === ws.root
              ? `<button type="button" class="quiet" data-copy="${esc(r)}" data-copy-label="Workspace path" style="min-height:22px;padding:1px 7px;font-size:var(--text-xs);margin:2px 4px 0 0" title="Active workspace — click to copy path"><code>${esc(r)}</code> (active)</button>`
              : `<button type="button" class="quiet" data-workspace-open="${esc(r)}"${ro} style="min-height:22px;padding:1px 7px;font-size:var(--text-xs);margin:2px 4px 0 0" title="Switch to this workspace">Open <code>${esc(r)}</code></button>`
            ).join("")}</div>`
          : "";
        const switchForm = state.snap.shared_server ? "" : `
        <details style="margin-top:10px">
          <summary class="meta" style="cursor:pointer">Open another existing workspace folder…</summary>
          <form class="inline" id="settings-open-workspace-form" style="margin-top:8px;gap:8px;flex-wrap:wrap;align-items:center">
            <input type="text" name="path" placeholder="/path/to/your/stead-workspace" required style="flex:1;min-width:220px" aria-label="Existing workspace path">
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="save_default" checked> Save default</label>
            <button type="submit" class="quiet">Open workspace</button>
          </form>
        </details>`;
        return `<strong>Default workspace &amp; first-run tools</strong>
        <p class="meta">${ws.root ? `Active workspace: <code>${esc(ws.root)}</code>` : "Shared server workspace."}${ws.is_default ? " · <strong>Saved as default</strong> (CLI commands auto-discover this folder without <code>--root</code>)." : (ws.default_root ? ` · Current default: <code>${esc(ws.default_root)}</code>` : " · Not saved as default yet.")}</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button type="button" class="${ws.is_default ? "quiet" : "primary"}" data-workspace-default="set"${ro}>Set as default workspace</button>
          ${ws.default_root ? `<button type="button" class="quiet" data-workspace-default="clear"${ro}>Clear default</button>` : ""}
          <button type="button" class="quiet" data-onboarding-toggle="${dismissed ? "show" : "dismiss"}">${dismissed ? "Show Getting Started checklist" : "Hide Getting Started checklist"}</button>
          ${demoOn ? `<button type="button" class="danger" data-demo-clear${ro}>Clear demo data</button>` : `<button type="button" class="quiet" data-demo-seed${ro}>Seed demo workspace</button>`}
        </div>${recentsHtml}${switchForm}`;
      })()}
    </div>
    <div class="settings-folds">
    ${settingsFold(
      "IDE &amp; MCP Server",
      "MCP 2.0, ACP &amp; agent instruction exports",
      `<p class="meta" style="margin-top:0">Generates client config for <code>python -m stead mcp</code> and runs an in-memory JSON-RPC round-trip self-test. Read-only unless you opt into inbox/task writes.</p>
      <div class="inline fields" style="margin:0">
        ${field("Client", `<select id="mcp-client">${["claude-code", "cursor", "codex", "windsurf", "antigravity"].map(c => `<option value="${c}" ${(state.mcpClient || "claude-code") === c ? "selected" : ""}>${c}</option>`).join("")}</select>`)}
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="mcp-public-only"${state.mcpPublicOnly ? " checked" : ""}> Public-only</label>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="mcp-allow-writes"${state.mcpAllowWrites ? " checked" : ""}> Allow inbox/task writes</label>
        <button type="button" class="primary" data-mcp-config>Generate Config</button>
        <button type="button" class="quiet" data-mcp-copy${state.mcpConfig && state.mcpConfig.snippet ? "" : " disabled"}>Copy</button>
        <button type="button" class="quiet" data-mcp-check>Run MCP Self-Test</button>
        <button type="button" class="quiet" data-acp-check>Run ACP Self-Test</button>
        <button type="button" class="quiet" data-context-bench>Run Context Bench</button>
        <button type="button" class="quiet" data-load-integrations>Desktop Integrations</button>
      </div>
      <div class="meta" id="mcp-check-result" style="margin-top:8px">${state.mcpCheckResult ? esc(`${state.mcpCheckResult.ok ? "OK" : "FAILED"} · protocol ${state.mcpCheckResult.protocol_version} · ${state.mcpCheckResult.tool_count} tools · ${state.mcpCheckResult.resource_count} resources · ${state.mcpCheckResult.doctor_checked} checked`) : ""}</div>
      <div class="meta" id="acp-check-result" style="margin-top:4px">${state.acpCheckResult ? esc(`ACP ${state.acpCheckResult.ok ? "OK" : "FAILED"} · protocol ${state.acpCheckResult.protocol_version || ""} · updates ${state.acpCheckResult.notification_count || 0}`) : ""}</div>
      <div class="meta" id="context-bench-result" style="margin-top:4px">${state.contextBenchResult ? esc(`Context bench: ${state.contextBenchResult.passed_count}/${state.contextBenchResult.total} passed · recall ${state.contextBenchResult.recall} · leak-free ${state.contextBenchResult.leak_free ? "yes" : "no"}`) : ""}</div>
      <div class="meta" id="mcp-config-hint" style="margin-top:8px"${state.mcpConfig && state.mcpConfig.config_hint ? "" : " hidden"}>${esc((state.mcpConfig && state.mcpConfig.config_hint) || "")}</div>
      <pre id="mcp-config-out" style="overflow:auto;margin-top:4px"${state.mcpConfig && state.mcpConfig.snippet ? "" : " hidden"}><code>${esc((state.mcpConfig && state.mcpConfig.snippet) || "")}</code></pre>
      <div style="margin-top:12px;padding-top:10px;border-top:var(--rule-hair) solid var(--color-rule)">
        <div class="meta" style="margin-bottom:6px"><strong>Agent instruction exports &amp; Streamable HTTP MCP</strong> — Streamable HTTP endpoint: <code>POST /mcp</code> (JSON-RPC 2.0 + MCP 2.0 <code>Mcp-Method</code>/<code>Mcp-Name</code> headers).</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button type="button" class="quiet" data-mcp-export="agents">Generate AGENTS.md</button>
          <button type="button" class="quiet" data-mcp-export="skill">Generate SKILL.md</button>
          <button type="button" class="quiet" data-mcp-export="claude">CLAUDE.md</button>
          <button type="button" class="quiet" data-mcp-export="gemini">GEMINI.md</button>
          <button type="button" class="quiet" data-mcp-export="cursor">Cursor Rules</button>
          <button type="button" class="quiet" data-mcp-export="copilot">Copilot</button>
          <button type="button" class="quiet" data-mcp-export="windsurf">Windsurf</button>
          <button type="button" class="quiet" data-mcp-export="all">All Targets</button>
          ${state.mcpExport && state.mcpExport.content ? `<button type="button" class="quiet" data-copy="${esc(state.mcpExport.content)}" data-copy-label="${esc(state.mcpExport.filename || "Export")}">Copy ${esc(state.mcpExport.filename || "export")}</button>` : ""}
        </div>
        ${(() => {
          const linkedRepos = ((state.snap && state.snap.repos) || []).filter(r => r.code_path);
          if (!linkedRepos.length || state.snap.shared_server) return "";
          const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
          const targets = ["all", "agents", "skill", "claude", "gemini", "cursor", "copilot", "windsurf"];
          return `<div class="inline fields" style="margin:10px 0 0">
            ${field("Repo", `<select id="mcp-export-repo" aria-label="Repo for agent export">${linkedRepos.map(r => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join("")}</select>`)}
            ${field("Target", `<select id="mcp-export-target" aria-label="Agent export target">${targets.map(t => `<option value="${esc(t)}">${esc(t)}</option>`).join("")}</select>`)}
            <button type="button" class="quiet" data-mcp-export-write${ro}>Write to repo</button>
            <button type="button" class="quiet" data-mcp-export-drift>Check export drift</button>
          </div>
          <div class="meta" id="mcp-export-drift-result" style="margin-top:6px">${esc(state.mcpExportDrift || "")}</div>`;
        })()}
        <pre id="mcp-export-out" style="overflow:auto;margin-top:8px;max-height:260px"${state.mcpExport && state.mcpExport.content ? "" : " hidden"}><code>${esc((state.mcpExport && state.mcpExport.content) || "")}</code></pre>
        ${state.integrationsData ? `<div style="margin-top:10px;padding-top:10px;border-top:var(--rule-hair) solid var(--color-rule)">
          <div class="meta" style="margin-bottom:6px"><strong>Desktop Quick-Capture</strong> (Raycast + Web Clipper bookmarklet)</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <button type="button" class="quiet" data-copy="${esc(state.integrationsData.raycast_capture || "")}" data-copy-label="Raycast capture script">Copy Raycast Capture</button>
            <button type="button" class="quiet" data-copy="${esc(state.integrationsData.raycast_search || "")}" data-copy-label="Raycast search script">Copy Raycast Search</button>
            <button type="button" class="quiet" data-copy="${esc(state.integrationsData.bookmarklet || "")}" data-copy-label="Web Clipper bookmarklet">Copy Bookmarklet</button>
          </div>
          <pre style="overflow:auto;max-height:140px"><code>${esc(state.integrationsData.bookmarklet || "")}</code></pre>
        </div>` : ""}
      </div>`,
      "settings-mcp",
      Boolean(state.mcpConfig || state.mcpExport || state.integrationsData || state.mcpCheckResult || state.acpCheckResult),
    )}
    ${(() => {
      const packs = (state.snap && state.snap.optional_packs) || {};
      const PACK_META = [
        ["rag", "stead[rag]", "Local FastEmbed ONNX embeddings (stdlib fallback: SQLite FTS5 BM25 + Ollama/OpenAI HTTP)"],
        ["code", "stead[code]", "Tree-sitter AST symbol maps (stdlib fallback: Python ast + regex symbol extraction)"],
        ["security", "stead[security]", "AES-256-GCM encrypted backups & Ed25519 Discord signatures (stdlib fallback: SHA-256 zip backups)"],
        ["live", "stead[live]", "File watching via watchfiles (stdlib fallback: polling / manual reload)"],
      ];
      const activePacks = PACK_META.filter(([key]) => {
        const info = packs[key];
        return typeof info === "boolean" ? info : Boolean(info && info.installed);
      }).length;
      const rows = PACK_META.map(([key, label, defaultDesc]) => {
        const info = packs[key];
        const installed = typeof info === "boolean" ? info : Boolean(info && info.installed);
        const desc = (info && typeof info === "object" && (info.description || info.fallback)) || defaultDesc;
        return `<div class="row">
          <span><strong><code>${esc(label)}</code></strong><br><small>${esc(desc)}</small></span>
          ${chip(installed ? "active" : "stdlib fallback", installed ? "done" : "")}
        </div>`;
      }).join("");
      const ro = state.snap.shared_server ? ' disabled title="Local mode only"' : "";
      const pr = state.probeResult || null;
      let probeHtml = "";
      if (pr) {
        const tools = pr.tools || {};
        const toolChips = Object.entries(tools).map(([name, ok]) => chip(`${name}: ${ok ? "ready" : "missing"}`, ok ? "done" : "")).join("");
        const models = Array.isArray(pr.local_models) ? pr.local_models : [];
        const modelChips = models.map(srv => {
          const mlist = Array.isArray(srv.models) ? srv.models : [];
          return chip(`${srv.label || srv.provider}: ${mlist.length ? mlist.slice(0, 4).join(", ") : "reachable"}`, "doing");
        }).join("");
        probeHtml = `<div id="probe-result" style="margin-top:10px">
          <div class="chips">${toolChips || `<span class="meta">No CLI tools reported.</span>`}${modelChips}</div>
        </div>`;
      }
      const packsBody = `<p class="meta" style="margin-top:0">Stead runs with zero required dependencies. Optional extras unlock native ONNX embeddings, tree-sitter maps, encrypted backups, and live file watching.</p>
        <div class="list" style="margin:8px 0">${rows}</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <button type="button" class="quiet" data-run-probe${ro}>Probe local tools &amp; models</button>
        </div>
        ${probeHtml}`;
      return settingsFold("Optional capability packs &amp; local tools", `${activePacks}/${PACK_META.length} extras active`, packsBody, "settings-packs", Boolean(state.probeResult), "optional-packs-card");
    })()}
    ${settingsFold(
      "People &amp; actors",
      `${actors.length} actor${actors.length === 1 ? "" : "s"} · ${(state.snap.accounts || []).length} sign-in${(state.snap.accounts || []).length === 1 ? "" : "s"}`,
      `<p class="meta" style="margin-top:0">Step 1: Add the people or agents who write in this workspace. Step 2: Pick who you write as locally (or add shared-server sign-ins).</p>
      <form class="inline fields" id="add-actor">
        ${field("New actor", `<input type="text" name="title" placeholder="Person or agent name" required>`)}
        ${field("Kind", `<select name="kind"><option value="human">human</option><option value="agent">agent</option></select>`)}
        <button class="quiet" type="submit">Add actor</button>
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
      ${(state.snap.accounts || []).length ? `<div class="list" style="margin-top:12px">${state.snap.accounts.map(a => `<div class="row"><span><strong>${esc(a.name)}</strong>${a.disabled ? ` ${chip("disabled", "bad")}` : ""}${(a.allowed_repos || []).length ? ` ${chip(a.allowed_repos.length + " repo" + (a.allowed_repos.length === 1 ? "" : "s"))}` : ""}<br><small>${esc(objectTitle("actor", a.actor))}${(a.allowed_repos || []).length ? " · repos: " + esc(a.allowed_repos.join(", ")) : " · all repos"}</small></span><span class="chips"><select aria-label="Role for ${esc(a.name)}" data-account-role="${esc(a.name)}">${options(["viewer", "editor", "admin"], a.role || "admin")}</select><button type="button" class="quiet" data-account-repos="${esc(a.name)}" data-current-repos="${esc((a.allowed_repos || []).join(","))}">Repos</button><button type="button" class="quiet" data-account-reset="${esc(a.name)}">Reset password</button><button type="button" class="quiet" data-account-disable="${esc(a.name)}" data-disabled="${a.disabled ? "0" : "1"}">${a.disabled ? "Enable" : "Disable"}</button><button type="button" class="danger" data-account-delete="${esc(a.name)}">Delete</button></span></div>`).join("")}</div>` : ""}
      ${actors.length ? `<div class="list" style="margin-top:12px">${actors.map(a => `<div class="row"><span><strong>${esc(a.title)}</strong><br><small>${esc(a.id)}</small></span>${chip(a.kind || "human")}</div>`).join("")}</div>` : `<div class="empty" style="margin-top:12px">No actors yet. Add the humans and agents who will write in this checkout.</div>`}`,
      "settings-people",
      d.deployment === "multi",
    )}
    ${d.deployment === "multi" && state.snap.signed_in ? `<div class="panel" style="padding:14px 16px">
      <strong>Change my password</strong>
      <form class="inline fields" id="change-password" style="margin:8px 0 0">
        ${field("Current password", `<input type="password" name="current_password" autocomplete="current-password" required>`)}
        ${field("New password (12+ chars)", `<input type="password" name="new_password" autocomplete="new-password" minlength="12" required>`)}
        <button class="quiet" type="submit">Update password</button>
      </form>
    </div>` : ""}
    ${settingsFold(
      "Active sessions",
      "shared-server SQLite sessions",
      `<p class="meta" style="margin-top:0">Sessions are persisted in SQLite with per-session CSRF tokens and sliding expiry.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
        <button type="button" class="quiet" data-sessions-load>Load active sessions</button>
        <button type="button" class="danger" data-sessions-revoke-all>Revoke all sessions</button>
      </div>
      <div id="sessions-list">${Array.isArray(state.sessions) ? (state.sessions.length ? `<div class="list">${state.sessions.map(s => `<div class="row"><span><strong>${esc(s.account_name || s.actor)}</strong> <code>${esc(s.id)}</code><br><small>Last seen ${esc(s.last_seen || "")} · expires ${esc(s.expires || "")}</small></span><button type="button" class="quiet" data-session-revoke="${esc(s.id)}">Revoke</button></div>`).join("")}</div>` : `<div class="meta">No active sessions.</div>`) : ""}</div>`,
      "settings-sessions",
      d.deployment === "multi" || Array.isArray(state.sessions),
    )}
    ${settingsFold(
      "Mutation audit log",
      "private/audit.jsonl · admin only",
      `<p class="meta" style="margin-top:0">Append-only shared-server mutation log stored in gitignored <code>private/audit.jsonl</code> (admin only).</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
        <button type="button" class="quiet" data-audit-load>Load recent audit entries</button>
      </div>
      <div id="audit-list">${Array.isArray(state.auditEntries) ? (state.auditEntries.length ? `<div class="list">${state.auditEntries.map(e => `<div class="row"><span><strong>${esc(e.method || "POST")} ${esc(e.path || "")}</strong> ${chip(String(e.status || ""), Number(e.status) >= 400 ? "bad" : "ok")}<br><small>${esc(e.ts || "")} · ${esc(e.account || e.actor || "-")} (${esc(e.role || "-")}) · ${esc(e.client_ip || "")}${e.target ? " · " + esc(e.target) : ""}</small></span></div>`).join("")}</div>` : `<div class="meta">No audit entries recorded yet.</div>`) : ""}</div>`,
      "settings-audit",
      Array.isArray(state.auditEntries),
    )}
    </div>`;
  } else {
    body = `
    <div class="section-title" style="margin-top:0">Index &amp; health checks</div>
    <div class="panel" style="padding:14px 16px;margin-bottom:16px">
      <strong>SQLite index &amp; doctor</strong>
      <p class="meta">state.db is a rebuildable index over your markdown files. Rebuilding re-reads context/ and keeps runs and prompt promotions.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <button type="button" class="quiet" data-init>Rebuild index</button>
        <button type="button" class="quiet" data-doctor>Run doctor</button>
        <button type="button" class="quiet" data-doctor-preview>Preview fixes</button>
        <button type="button" class="quiet" data-doctor-fix>Fix safe issues</button>
        <button type="button" class="quiet" data-doctor-sarif>Copy SARIF</button>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="doctor-drift" data-doctor-drift> Check context drift</label>
      </div>
      <div class="meta" id="doctor-result" style="margin-top:8px"></div>
    </div>
    <div class="settings-folds">
    ${settingsFold(
      "Context git sync",
      "multi-device context/ &amp; inbox/ commit + rebase",
      `<p class="meta" style="margin-top:0">Commits changes under <code>context/</code> and <code>inbox/</code> only (never <code>private/</code>, <code>state.db</code>, or <code>stead.json</code>), pulls with rebase, and rebuilds the SQLite index.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input type="text" id="context-sync-message" placeholder="Commit message (optional)" aria-label="Context sync commit message" style="min-width:220px;max-width:340px;flex:1">
        <button type="button" class="quiet" data-sync-context="0">Sync context</button>
        <button type="button" class="quiet" data-sync-context="1">Sync &amp; push</button>
      </div>
      <div class="meta" id="context-sync-result" style="margin-top:8px"></div>`,
      "maint-git-sync",
      false,
    )}
    ${(() => {
      const mounts = Array.isArray(state.mounts) ? state.mounts : (state.snap.mounts || []);
      const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
      const rows = mounts.length
        ? `<div class="list" style="margin:10px 0">${mounts.map(m => `<div class="row">
            <span><strong>${esc(m.repo)}</strong> ${chip(m.auto ? "auto" : "mounted")}${m.exists === false ? ` ${chip("missing", "blocked")}` : ""}<br><small><code>${esc(m.path)}</code></small></span>
            ${m.auto ? "" : `<button type="button" class="danger" data-mount-remove="${esc(m.repo)}"${ro}>Unmount</button>`}
          </div>`).join("")}</div>`
        : `<div class="meta" style="margin:8px 0">No mounted or auto-discovered peer <code>.stead/</code> directories yet.</div>`;
      const mountBody = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <p class="meta" style="margin:0">Mount read-only peer <code>.stead/</code> directories in <code>context/mounts.json</code> for <code>--global</code> federated search and timeline.</p>
          <button type="button" class="quiet" data-mounts-refresh>Refresh</button>
        </div>
        ${rows}
        <form class="inline fields" id="add-mount" style="margin:0">
          ${field("Peer repo ID", `<input type="text" name="repo" placeholder="e.g. repo-peer-app" required pattern="[a-z0-9][a-z0-9_-]{1,80}">`)}
          ${field("Path to checkout or .stead/", `<input type="text" name="path" placeholder="/path/to/repo" required style="min-width:220px">`)}
          <button type="submit" class="quiet"${ro}>Mount .stead/</button>
        </form>`;
      const openAttr = (state.openDetails && state.openDetails.has("maint-mounts")) || mounts.length > 0 ? " open" : "";
      return `<details class="panel settings-fold" id="mounts-card" data-disclose-key="maint-mounts"${openAttr}><summary class="settings-fold-head"><span><strong>External <code>.stead/</code> Mounts</strong> <span class="meta">${mounts.length} mounted</span></span></summary><div class="settings-fold-body">${mountBody}</div></details>`;
    })()}
    ${settingsFold(
      "Run-log retention (GC)",
      "prune old factory runs &amp; orphaned sidecars",
      `<p class="meta" style="margin-top:0">Removes old artifacts under <code>factories/*/runs/</code> (plus orphaned <code>private/{local_reviews,proofs,steer}</code> sidecars when enabled) while keeping <code>context/</code>, <code>build-record</code> documents, active sidecars, evals, and <code>stead metrics</code> untouched. Preview is dry-run.</p>
      <div class="inline fields" style="margin:0">
        ${field("Factory", `<select id="gc-factory"><option value="">All factories</option>${(state.snap.factories || []).map(f => `<option value="${esc(f.name)}">${esc(f.name)}</option>`).join("")}</select>`)}
        ${field("Older than (days)", `<input type="number" id="gc-days" min="0" value="30" style="width:5.5em">`)}
        ${field("Keep newest", `<input type="number" id="gc-keep" min="0" value="20" style="width:5.5em">`)}
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="gc-orphans" checked> Sweep orphaned <code>private/</code> sidecars</label>
        <button type="button" class="quiet" data-gc-preview>Preview cleanup</button>
        <button type="button" class="danger" data-gc-apply>Prune old runs</button>
      </div>
      <div class="meta" id="gc-result" style="margin-top:8px"></div>`,
      "maint-gc",
      false,
    )}
    ${(() => {
      const restoreRo = (state.snap.shared_server || isViewer()) ? ' disabled title="Local admin/editor mode only"' : "";
      const backups = Array.isArray(state.snap.backups) ? state.snap.backups : [];
      const backupOpts = backups.map(b => {
        const val = typeof b === "string" ? b : (b.path || b.name || "");
        const lbl = typeof b === "string" ? b : (b.name || b.path || "");
        return val ? `<option value="${esc(val)}">${esc(lbl)}</option>` : "";
      }).join("");
      const bkBody = `<p class="meta" style="margin-top:0">Creates a SHA-256 checksummed zip archive (or AES-256-GCM <code>.zip.enc</code>) of <code>context/</code>, <code>inbox/</code>, <code>history/</code>, factories, and an online snapshot of <code>state.db</code> under <code>private/backups/</code>.</p>
        <div class="inline fields" style="margin:0 0 8px">
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="backup-private" checked> Include <code>private/</code></label>
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="backup-encrypt"> Encrypt (.zip.enc, stead[security])</label>
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="backup-include-config"> Include <code>stead.json</code></label>
          ${field("Passphrase env var", `<input type="text" id="backup-passphrase-env" value="STEAD_BACKUP_PASSPHRASE" placeholder="STEAD_BACKUP_PASSPHRASE">`)}
          <button type="button" class="quiet" data-backup-create${restoreRo}>Create backup</button>
        </div>
        <div class="meta" id="backup-result" style="margin-top:8px">${esc(state.backupResult || "")}</div>
        <div style="margin-top:12px;padding-top:10px;border-top:var(--rule-hair) solid var(--color-rule)">
          <strong>Restore from archive</strong>
          <form class="stack" id="restore-backup-form" style="margin:8px 0 0">
            <div class="inline fields" style="margin:0">
              ${field("Archive path", `<input type="text" name="archive" list="restore-backup-list" placeholder="private/backups/stead-backup.zip" required style="min-width:240px"${restoreRo}><datalist id="restore-backup-list">${backupOpts}</datalist>`)}
              ${field("Passphrase env var", `<input type="text" name="passphrase_env" value="STEAD_BACKUP_PASSPHRASE" placeholder="STEAD_BACKUP_PASSPHRASE"${restoreRo}>`)}
            </div>
            <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:center">
              <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="force"${restoreRo}> Overwrite existing files</label>
              <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="include_private_config"${restoreRo}> Restore <code>stead.json</code></label>
              <button type="submit" class="danger"${restoreRo}>Restore archive</button>
            </div>
          </form>
          <div class="meta" id="restore-result" style="margin-top:6px">${esc(state.restoreResult || "")}</div>
        </div>`;
      return settingsFold("Workspace backup &amp; restore", `${backups.length} archive${backups.length === 1 ? "" : "s"}`, bkBody, "maint-backup", Boolean(state.backupResult || state.restoreResult));
    })()}
    ${settingsFold(
      "Quarterly history compaction",
      "summarize events into history/YYYY-QN.md",
      `<p class="meta" style="margin-top:0">Summarizes public events from <code>history/events.jsonl</code> into <code>history/YYYY-QN.md</code>. Preview is dry-run.</p>
      <div class="inline fields" style="margin:0">
        ${field("Quarter", (() => { const d = new Date(); const q = `${d.getFullYear()}-Q${Math.floor(d.getMonth() / 3) + 1}`; return `<input type="text" id="compact-quarter" placeholder="${q}" value="${q}" style="width:7em">`; })())}
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="compact-private" value="1"> Include private</label>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="compact-generate" value="1"> Draft summary with model</label>
        <button type="button" class="quiet" data-compact-preview>Preview summary</button>
        <button type="button" class="quiet" data-compact-apply>Write summary</button>
      </div>
      <div class="meta" id="compact-result" style="margin-top:8px"></div>
      <pre id="compact-preview" style="overflow:auto;margin-top:8px;max-height:260px" hidden></pre>`,
      "maint-compact",
      false,
    )}
    ${settingsFold(
      "Bundled factory upgrades",
      "sync shipped prompts &amp; evals",
      `<p class="meta" style="margin-top:0">Pulls updated <code>FACTORY.md</code>, <code>prompts/</code>, and <code>evals/</code> from this Stead version into <code>factories/</code> without touching run logs, custom factories, or prompt promotions.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="quiet" data-upgrade-preview>Preview factory updates</button>
        <button type="button" class="quiet" data-upgrade-apply>Apply factory updates</button>
      </div>
      <div class="meta" id="upgrade-result" style="margin-top:8px"></div>`,
      "maint-upgrade",
      false,
    )}
    ${(() => {
      const emb = (state.snap && state.snap.embeddings) || {};
      const ro = state.snap.shared_server ? ' disabled title="Local mode only"' : "";
      const embBody = `<p class="meta" style="margin-top:0">SQLite FTS5 BM25 is always on. Optionally blend embeddings from local Ollama (<code>nomic-embed-text</code>) or an OpenAI-compatible endpoint cached in <code>state.db</code> (${Number(emb.indexed_count || 0)} object(s) indexed).</p>
        <form class="stack" id="embeddings-config-form" style="margin-bottom:0">
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="enabled"${emb.enabled ? " checked" : ""}> Enable hybrid semantic search</label>
          <div class="settings-grid">
            ${field("Provider", `<select name="provider">${["ollama", "openai", "fastembed", "custom"].map(p => `<option value="${p}" ${(emb.provider || "ollama") === p ? "selected" : ""}>${p}</option>`).join("")}</select>`)}
            ${field("Model", `<input type="text" name="model" value="${esc(emb.model || "nomic-embed-text")}" placeholder="nomic-embed-text">`)}
            ${field("Base URL", `<input type="text" name="base_url" value="${esc(emb.base_url || "")}" placeholder="127.0.0.1:11434">`)}
            ${field("API key env", `<input type="text" name="key_env" value="${esc(emb.key_env || "")}" placeholder="OPENAI_API_KEY">`)}
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <button type="submit" class="quiet">Save embeddings</button>
            <button type="button" class="quiet" data-embeddings-index${ro}>Build / refresh index</button>
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="embeddings-force"${ro}> Force re-index</label>
          </div>
        </form>`;
      return settingsFold("Semantic search (optional embeddings)", emb.enabled ? chip("Enabled", "done") : "BM25 only", embBody, "maint-embeddings", Boolean(emb.enabled), "embeddings-settings-card");
    })()}
    ${(() => {
      const repos = (state.snap && state.snap.repos) || [];
      const linked = repos.filter(r => r.code_path);
      const ro = state.snap.shared_server ? ' disabled title="Local mode only"' : "";
      const snip = state.hooksSnippets ? (state.hooksSnippets[state.hooksActiveKind] || "") : "";
      const hooksBody = `<p class="meta" style="margin-top:0">Generate a ready-to-commit GitHub Actions workflow (<code>.github/workflows/stead-check.yml</code>) or install a local <code>pre-push</code> hook into a linked repository.</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <button type="button" class="quiet" data-hooks-preview="github_action">GitHub Actions YAML</button>
          <button type="button" class="quiet" data-hooks-preview="pre_push">Pre-push Git Hook</button>
          ${snip ? `<button type="button" class="quiet" data-copy="${esc(snip)}" data-copy-label="Hook snippet">Copy snippet</button>` : ""}
          ${linked.length ? `<select id="hooks-install-repo" aria-label="Repo for pre-push hook">${linked.map(r => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join("")}</select><button type="button" class="quiet" data-hooks-install${ro}>Install pre-push hook</button>` : `<span class="meta">Link a local repo with <code>code_path</code> to install a pre-push hook.</span>`}
        </div>
        <pre id="ci-hooks-out" style="overflow:auto;margin-top:8px;max-height:240px"${snip ? "" : " hidden"}><code>${esc(snip)}</code></pre>`;
      return settingsFold("CI &amp; Git Hooks", "GitHub Actions &amp; pre-push gate", hooksBody, "maint-hooks", Boolean(snip), "ci-hooks-card");
    })()}
    ${(() => {
      const customRules = (state.slopRules && Array.isArray(state.slopRules.custom))
        ? state.slopRules.custom
        : (state.snap.slop_rules || []);
      const builtinCount = (state.slopRules && Array.isArray(state.slopRules.builtin))
        ? state.slopRules.builtin.length
        : 0;
      const ro = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
      const ruleRows = customRules.length
        ? `<div class="list" style="margin:10px 0">${customRules.map(r => `<div class="row">
            <span><strong>${esc(r.id)}</strong> ${chip(r.hard ? "hard" : "advisory", r.hard ? "blocked" : "review")} ${chip((r.extensions || ["*"]).join(", "))}<br><small><code>${esc(r.pattern)}</code> — ${esc(r.message)}</small></span>
            <button type="button" class="danger" data-slop-remove="${esc(r.id)}"${ro}>Remove</button>
          </div>`).join("")}</div>`
        : `<div class="meta" style="margin:8px 0">No custom rules yet in <code>context/slop-rules.json</code>.</div>`;
      const chk = state.slopCheckResult;
      const chkOut = chk ? ((chk.findings || []).length
        ? `<div class="list" style="margin-top:8px">${chk.findings.map(f => `<div class="row"><span><strong>${esc(f.rule)}</strong> ${chip(f.hard ? "hard" : "advisory", f.hard ? "blocked" : "review")}<br><small>${esc(f.path)} (${f.count}x): ${esc(f.message)}</small></span></div>`).join("")}</div>`
        : `<div class="meta" style="margin-top:8px">Clean — 0 findings (${esc(chk.mode || "snippet")}).</div>`) : "";
      const slopBody = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <p class="meta" style="margin:0">Built-in and custom rules run on new files and added diff hunks during builds. Rules in <code>context/slop-rules.json</code> are ReDoS-checked before saving.</p>
          <button type="button" class="quiet" data-slop-load>${builtinCount ? `Built-in: ${builtinCount} · Refresh` : "Load rules"}</button>
        </div>
        ${ruleRows}
        <form class="stack" id="add-slop-rule" style="margin-top:10px">
          <div class="settings-grid">
            ${field("Rule ID", `<input type="text" name="id" placeholder="e.g. no-eval" required pattern="[a-z0-9][a-z0-9_-]{1,63}">`)}
            ${field("Extensions", `<input type="text" name="extensions" value="*" placeholder=".py, .js or *">`)}
            ${field("Regex pattern", `<input type="text" name="pattern" placeholder="e.g. \\\\beval\\\\s*\\\\(" required maxlength="240">`)}
            ${field("Message", `<input type="text" name="message" placeholder="Why this pattern is blocked" required maxlength="300">`)}
          </div>
          <div class="inline" style="margin:0;align-items:center">
            <label class="meta" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" name="advisory" value="1"> Advisory only</label>
            <button type="submit" class="quiet"${ro}>Add custom rule</button>
          </div>
        </form>
        <div style="margin-top:14px;padding-top:12px;border-top:var(--rule-hair) solid var(--color-rule)">
          <strong>Quick check (snippet, contribution, or repo diff)</strong>
          <div class="settings-grid" style="margin-top:8px">
            ${field("Contribution", `<select id="slop-check-contribution"><option value="">Test snippet / repo below</option>${(state.snap.contributions || []).map(c => `<option value="${esc(c.id)}">${esc(c.title || c.id)}</option>`).join("")}</select>`)}
            ${field("Filename", `<input type="text" id="slop-check-filename" value="snippet.py" placeholder="snippet.py">`)}
            ${field("Repo diff <span class=\"meta\">optional</span>", `<select id="slop-check-repo"><option value="">No repo diff</option>${((state.snap && state.snap.repos) || []).filter(r => r.code_path).map(r => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join("")}</select>`)}
            ${field("Git diff range", `<input type="text" id="slop-check-diff" placeholder="e.g. HEAD~1..HEAD">`)}
          </div>
          <label class="meta" style="display:inline-flex;gap:6px;align-items:center;margin-top:8px"><input type="checkbox" id="slop-check-staged"> Staged changes only</label>
          <textarea id="slop-check-text" rows="3" placeholder="Paste code snippet to test against active rules..." aria-label="Code snippet to check" style="width:100%;margin-top:6px"></textarea>
          <div style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="quiet" data-slop-check>Check snippet / contribution</button>
            <button type="button" class="quiet" data-slop-sarif>Copy SARIF</button>
          </div>
          <div id="slop-check-result">${chkOut}</div>
        </div>`;
      return settingsFold("Anti-slop rules", `${customRules.length} custom`, slopBody, "maint-slop", customRules.length > 0 || Boolean(chk), "slop-rules-card");
    })()}
    </div>
    <div class="panel danger-zone" style="padding:14px 16px;margin-top:16px;margin-bottom:16px">
      <strong>Danger zone</strong>
      <p class="meta">Resetting drops and recreates state.db tables, clearing logged factory runs and resetting prompt promotions. Markdown files in context/ are untouched.</p>
      <button type="button" class="danger" data-init-reset>Reset index &amp; runs</button>
    </div>`;
  }
  return `${shown}${accountShown}${tabBar}<div role="tabpanel" aria-labelledby="stab-${tab}">${body}</div>`;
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
function renderKnowledgeGraphSvg(graph, rootId) {
  const nodes = Array.isArray(graph && graph.nodes) ? graph.nodes : [];
  const edges = Array.isArray(graph && graph.edges) ? graph.edges : [];
  if (!nodes.length || !edges.length) return "";
  const width = 600;
  const height = 320;
  const cx = Math.floor(width / 2);
  const cy = Math.floor(height / 2);
  const pos = new Map();
  const rootNode = nodes.find(n => n.id === rootId) || nodes[0];
  pos.set(rootNode.id, { x: cx, y: cy, node: rootNode });
  const hop1 = nodes.filter(n => n.id !== rootNode.id && (n.depth || 1) === 1);
  const hop2 = nodes.filter(n => n.id !== rootNode.id && (n.depth || 1) > 1);
  const placeRing = (ringNodes, rx, ry, phase) => {
    const count = ringNodes.length;
    ringNodes.forEach((n, idx) => {
      const angle = phase + (2 * Math.PI * idx) / Math.max(1, count);
      const rScale = count > 4 ? (idx % 2 === 0 ? 1.04 : 0.84) : 1;
      pos.set(n.id, {
        x: Math.round(cx + rx * rScale * Math.cos(angle)),
        y: Math.round(cy + ry * rScale * Math.sin(angle)),
        node: n,
      });
    });
  };
  placeRing(hop1, 132, 74, -Math.PI / 2);
  placeRing(hop2, 214, 122, -Math.PI / 2 + Math.PI / Math.max(2, hop2.length));
  const edgeSvg = edges.map(e => {
    const a = pos.get(e.src);
    const b = pos.get(e.dst);
    if (!a || !b) return "";
    const mx = Math.round((a.x + b.x) / 2);
    const my = Math.round((a.y + b.y) / 2) - 10;
    const rel = esc(e.rel_type || "link");
    return `<path d="M ${a.x} ${a.y} Q ${mx} ${my}, ${b.x} ${b.y}" fill="none" stroke="var(--color-rule-2)" stroke-width="1.3"><title>${rel}</title></path>`;
  }).join("");
  const nodeSvg = Array.from(pos.values()).map(({ x, y, node }) => {
    const isRoot = node.id === rootNode.id;
    const rawLabel = String(node.title || node.id || "");
    const label = rawLabel.length > 15 ? rawLabel.slice(0, 14).trimEnd() + "…" : rawLabel;
    const fill = isRoot ? "var(--color-accent)" : "var(--color-paper-3)";
    const stroke = isRoot ? "var(--color-accent)" : "var(--color-cool)";
    const r = isRoot ? 13 : 9;
    const clickable = !isRoot && node.type && node.type !== "unknown";
    const attrs = clickable
      ? ` data-open="${esc(node.id)}" data-type="${esc(node.type)}" role="button" tabindex="0" style="cursor:pointer"`
      : "";
    return `<g class="kg-node"${attrs}><title>${esc(rawLabel)} (${esc(node.type || "object")})</title><circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width="1.6" /><text x="${x}" y="${y + r + 12}" text-anchor="middle" fill="var(--color-ink)" font-size="9.5" font-family="var(--font-display)">${esc(label)}</text></g>`;
  }).join("");
  return `<svg class="kg-svg" width="100%" viewBox="0 0 ${width} ${height}" role="img" aria-label="Knowledge graph" style="max-width:${width}px;height:auto;display:block;margin:8px 0">${edgeSvg}${nodeSvg}</svg>`;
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
  const graphBlock = !editing ? `
    <div class="panel" style="padding:12px 14px;margin-top:14px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <strong>Related graph</strong>
        <button type="button" class="quiet" data-load-graph="${esc(data.id || id)}">Load relations</button>
      </div>
      <div id="reader-graph-out" class="meta" style="margin-top:8px">${state.readerGraph && state.readerGraph.root_id === (data.id || id) ? (
        (state.readerGraph.edges || []).length
          ? `${state.readerGraph.cross_repo ? chip("cross-repo", "cool") + " " : ""}${(state.readerGraph.nodes || []).length} nodes · ${(state.readerGraph.edges || []).length} edges${renderKnowledgeGraphSvg(state.readerGraph, data.id || id)}<div class="list" style="margin-top:8px">${state.readerGraph.nodes.filter(n => n.id !== (data.id || id)).map(n => `<div class="row"><span><strong>${esc(n.title || n.id)}</strong> <small>(${esc(n.type)}, hop ${n.depth})</small></span>${n.type && n.type !== "unknown" ? `<button type="button" class="quiet" data-open="${esc(n.id)}" data-type="${esc(n.type)}">Open</button>` : ""}</div>`).join("")}</div>`
          : "No linked relations."
      ) : "Inspect incoming and outgoing cross-repo links."}</div>
    </div>` : "";
  const mainBody = editing ? `
    <p class="dirty-notice" id="reader-dirty-msg" role="alert">You have unsaved changes. Save them or discard to close.</p>
    <form class="stack" id="save-object" data-type="${esc(type)}" data-id="${esc(data.id || id)}" data-orig-title="${esc(title)}" data-expected-updated="${esc(data.updated || "")}" data-expected-sha="${esc(data.content_sha || "")}">
      ${field("Title", `<input type="text" name="title" value="${esc(title)}" required>`)}
      <div class="tablist" role="tablist" aria-label="Editor view" style="margin-bottom:4px">
        <button type="button" role="tab" data-reader-tab="write" aria-selected="true" tabindex="0">Write</button>
        <button type="button" role="tab" data-reader-tab="split" aria-selected="false" tabindex="-1">Split</button>
        <button type="button" role="tab" data-reader-tab="preview" aria-selected="false" tabindex="-1">Preview</button>
      </div>
      <div data-editor-panes>
        <div data-editor-write>
          ${field("Markdown body", `<textarea name="body" rows="14">${esc(data.body || "")}</textarea>`)}
        </div>
        <div data-editor-preview class="panel reader-body" hidden style="padding:12px 14px;min-height:220px"></div>
      </div>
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
    ${graphBlock}
    ${danger}`;
  panel.innerHTML = `
    <div class="drawer-head">
      <div style="min-width:0">
        <h1 id="reader-title">${esc(title)}</h1>
        ${path}
      </div>
      <div class="drawer-actions">
        ${!editing && body ? `<button type="button" class="quiet" data-copy="${esc(body)}" data-copy-label="Markdown">Copy .md</button><button type="button" class="quiet" data-download-md="${esc((data.id || id || "note") + ".md")}">Download .md</button><button type="button" class="quiet" data-print-page>Print / PDF</button>` : ""}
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
        <button type="button" class="quiet" id="close-reader">Close</button>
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
    </div>
    <div class="toggle-grid" style="margin-top:10px">
      <label class="toggle-row"><span>Auto-publish PR after green build</span><input type="checkbox" switch data-set-repo data-id="${esc(r.id)}" data-field="auto_publish"${String(r.auto_publish || "").toLowerCase() === "true" ? " checked" : ""}></label>
      <label class="toggle-row"><span>Require test changes for code specs</span><input type="checkbox" switch data-set-repo data-id="${esc(r.id)}" data-field="require_tests"${String(r.require_tests || "").toLowerCase() === "false" ? "" : " checked"}></label>
      <label class="toggle-row"><span>Enforce diff-hunk anti-slop gate</span><input type="checkbox" switch data-set-repo data-id="${esc(r.id)}" data-field="slop_gate"${String(r.slop_gate || "").toLowerCase() === "false" ? "" : " checked"}></label>
    </div>
    ${state.snap.shared_server ? `<p class="meta" style="margin-top:16px">Execution and safety fields are read-only on a shared server.</p>` : `<div class="section-title">Containment &amp; safety</div>${repoSafetyFields(r, { skipCore: true })}<div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="quiet" data-detect-checks="${esc(r.id)}">Detect checks</button><button type="button" class="quiet" data-publish-stead="${esc(r.id)}">Publish .stead/ context</button></div>`}`;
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
function renderDoctorReport(report, fixedInfo = null) {
  const errors = (report && report.errors) || [];
  const rawWarnings = (report && report.warnings) || [];
  const driftItems = (report && Array.isArray(report.drift)) ? report.drift : [];
  const warnings = driftItems.length ? rawWarnings.filter(w => !w.kind) : rawWarnings;
  const dirToType = {
    projects: "project", tasks: "task", documents: "document",
    meetings: "meeting", repos: "repo", contributions: "contribution", actors: "actor",
  };
  const issueRow = (item, severity, label = severity) => {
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
      ${chip(label, tone)}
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
  const allRows = errors.map(e => issueRow(e, "error"))
    .concat(warnings.map(w => issueRow(w, "warning")))
    .concat(driftItems.map(d => issueRow(d, "drift", d.kind ? "drift · " + d.kind : "drift")));
  if (!allRows.length) {
    return `${fixBanner}<div class="result-note ok" role="status">No problems found (${esc((report && report.checked) || 0)} checked).</div>`;
  }
  const driftSummary = driftItems.length ? ` · ${driftItems.length} drift` : "";
  return `${fixBanner}<div class="meta" style="margin:6px 0">${errors.length} error(s) · ${warnings.length} warning(s)${driftSummary} across ${esc((report && report.checked) || 0)} file(s)</div>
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
          <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-run-remember="${esc(r.id)}"> Remember as dead-end</label>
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
const RENDER = {
  home: renderHome, tasks: renderTasks, projects: renderProjects,
  library: renderLibrary, repos: renderRepos, wiki: renderWiki, inbox: renderInbox,
  improvements: renderImprovements,
  factories: renderFactories, settings: renderSettings,
};
async function loadWelcomeProbe() {
  if (state.welcomeProbeLoading || state.welcomeProbe || (state.snap && state.snap.shared_server)) return;
  state.welcomeProbeLoading = true;
  const pillsBefore = document.getElementById("welcome-env-pills");
  if (pillsBefore) {
    pillsBefore.innerHTML = renderWelcomeEnvPillsInner();
    pillsBefore.hidden = false;
  }
  try {
    state.welcomeProbe = await api("/api/onboard/probe");
  } catch {
    state.welcomeProbe = { tools: {}, local_models: [] };
  } finally {
    state.welcomeProbeLoading = false;
  }
  if (!((state.snap && state.snap.first_run) || state.welcomeInWizard)) return;
  // Patch probe slots in-place so we never wipe out what the user is typing in the wizard form.
  let patched = false;
  const pillsEl = document.getElementById("welcome-env-pills");
  if (pillsEl) {
    const inner = renderWelcomeEnvPillsInner();
    pillsEl.innerHTML = inner;
    pillsEl.hidden = !inner;
    patched = true;
  }
  const detectedEl = document.getElementById("welcome-detected-agents");
  if (detectedEl) {
    detectedEl.innerHTML = renderWelcomeDetectedAgentsInner();
    patched = true;
  }
  if (!patched && state.welcomeStep !== 1) render();
}
function render() {
  const first = !!((state.snap && state.snap.first_run) || state.welcomeInWizard);
  document.body.classList.toggle("first-run", first);
  if (first) {
    document.getElementById("nav").innerHTML = "";
    document.getElementById("main").innerHTML = renderWelcome();
    if (!state.welcomeProbe && !state.welcomeProbeLoading && !(state.snap && state.snap.shared_server)) {
      loadWelcomeProbe();
    }
    return;
  }
  renderNav();
  if (typeof document !== "undefined" && state.snap && state.snap.counts) {
    const attn = Number(state.snap.counts.attention || 0);
    document.title = attn > 0 ? `(${attn}) Stead` : "Stead";
  }
  const topBanner = renderDemoBanner()
    + ((state.view === "home" || state.view === "repos") ? renderTrustStrip() + renderOnboardingChecklist() : "");
  document.getElementById("main").innerHTML = topBanner + RENDER[state.view]();
  if (state.view === "settings" && state.settingsTab === "metrics") {
    loadMetrics();
  }
}

