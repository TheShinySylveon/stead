// Zero-dependency Node.js unit tests for Stead cockpit JS (run via `node --test tests/test_cockpit_js.mjs`).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const root = path.resolve(import.meta.dirname, "..");

const COCKPIT_SCRIPTS = [
  "ctx/cockpit/state.js",
  "ctx/cockpit/palette.js",
  "ctx/cockpit/views_core.js",
  "ctx/cockpit/views_pipeline.js",
  "ctx/cockpit/views_spaces.js",
  "ctx/cockpit/events_pipeline.js",
  "ctx/cockpit/events_ui.js",
  "ctx/cockpit/events_forms.js",
];

function makeMockEl(overrides = {}) {
  const attrs = new Map(Object.entries(overrides.attrs || {}));
  const classes = new Set(overrides.classes || []);
  const el = {
    id: overrides.id || "",
    tagName: (overrides.tagName || "DIV").toUpperCase(),
    dataset: { ...(overrides.dataset || {}) },
    value: overrides.value ?? "",
    checked: Boolean(overrides.checked),
    hidden: Boolean(overrides.hidden),
    disabled: Boolean(overrides.disabled),
    open: Boolean(overrides.open),
    textContent: overrides.textContent || "",
    innerHTML: overrides.innerHTML || "",
    isConnected: overrides.isConnected !== false,
    _focused: false,
    _closed: false,
    _shownModal: false,
    _listeners: new Map(),
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k) || Boolean(overrides.hasAttr && overrides.hasAttr.includes(k)); },
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!el._listeners.has(type)) el._listeners.set(type, []);
      el._listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = el._listeners.get(type) || [];
      el._listeners.set(type, list.filter(x => x !== fn));
    },
    focus() { el._focused = true; },
    blur() { el._focused = false; },
    click() { el._clicked = true; },
    remove() { el._removed = true; },
    reset() { el._reset = true; },
    showModal() { el.open = true; el._shownModal = true; },
    close() { el.open = false; el._closed = true; },
    matches(sel) { return Boolean(overrides.matches && overrides.matches(sel)); },
    closest(sel) {
      if (overrides.closest) return overrides.closest(sel);
      if (overrides.matchSelectors && overrides.matchSelectors.includes(sel)) return el;
      return null;
    },
    querySelector(sel) {
      return (overrides.children && overrides.children[sel]) || null;
    },
    querySelectorAll(sel) {
      return (overrides.childrenAll && overrides.childrenAll[sel]) || [];
    },
    ...overrides,
  };
  return el;
}

function makeBaseSnap(overrides = {}) {
  return {
    version: "0.6.6",
    ui_mode: "advanced",
    shared_server: false,
    session_role: "admin",
    deployment: { deployment: "single", bind: "127.0.0.1", port: 8765, token_set: false },
    model: { configured: true, provider: "openai", name: "gpt-4.1", base_url: "https://api.openai.com/v1", key_set: true, key_from: "env", key_env: "STEAD_MODEL_API_KEY" },
    model_profiles: { profiles: { fast: { provider: "openai", name: "gpt-4.1-mini" } }, roles: { build: "fast", draft: "", review: "", address: "", judge: "" } },
    factory: { trigger: "on-demand", reach: "shadow", build_minutes: 240, max_builds_per_day: 3 },
    projects: [{ id: "project-stead", title: "Stead", status: "active", counts: { "to-do": 1, doing: 1, done: 0, blocked: 0 } }],
    tasks: [{ id: "task-1", title: "Ship parity", project: "project-stead", status: "to-do" }],
    documents: [{ id: "document-adr-1", title: "Auth ADR", project: "project-stead", updated: "2026-12-01" }],
    meetings: [{ id: "meeting-sync-1", title: "Weekly Sync", project: "project-stead", updated: "2026-12-01" }],
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", status: "active", url: "https://github.com/org/stead", factory_reach: "pr", factory_trigger: "on-demand" }],
    contributions: [],
    pipeline: [{
      act_id: "contribution-org-stead-issue-1",
      id: "contribution-org-stead-issue-1",
      title: "Add feature",
      repo: "repo-org-stead",
      kind: "issue",
      number: 1,
      stage: "approved",
      ci: "pass",
      review: "none",
      updated: "2026-12-01",
      actions: [{ key: "build", label: "Build", tone: "primary" }],
    }],
    inbox: [
      { name: "2026-12-01-adr.md", kind: "decision", title: "Use SQLite", preview: "Fast index", updated: "2026-12-01", bytes: 120 },
      { name: "2026-12-01-note.md", kind: "note", title: "Random thought", preview: "Remember this", updated: "2026-12-01", bytes: 64 },
    ],
    improvements: [{ name: "imp-1.md", improvement_type: "prompt", title: "Clarify plan step", rationale: "Reduces retries", change: "Plan first." }],
    factories: [{ name: "feature-builder", needs: "contribution", shipped: true, prompts: [{ version: "v2", status: "production" }], evals: 3, recent_runs: [] }],
    runs: [],
    attention: [],
    timeline: [{ type: "document", id: "document-adr-1", title: "Auth ADR", when: "2026-12-01", repo: "repo-org-stead" }],
    actors: [{ id: "actor-alex", title: "Alex", kind: "human" }],
    accounts: [{ name: "alex", actor: "actor-alex", role: "admin" }],
    counts: { attention: 0, pending_runs: 0, open_tasks: 1, inbox: 2, improvements: 1 },
    schedule: { platform: "windows" },
    schedule_health: { jobs: {}, healthy: true },
    hook: { set: false },
    choices: {
      task_status: ["to-do", "doing", "blocked", "done"],
      contrib_state: ["open", "closed", "merged"],
      contrib_ci: ["none", "pending", "pass", "fail"],
      contrib_review: ["none", "requested", "approved", "changes"],
      contrib_role: ["author", "assignee", "reviewer"],
      method: ["spec-kit", "builtin"],
      contrib_kind: ["issue", "pr"],
      project_status: ["active", "paused", "done"],
      repo_kind: ["own", "oss"],
      repo_status: ["active", "paused", "archived"],
      factory_trigger: ["on-demand", "watch"],
      factory_reach: ["ghost", "shadow", "spec", "draft-pr", "pr", "merge"],
      factory_reach_install: ["ghost", "shadow", "spec", "draft-pr", "pr"],
      model_provider: [{ id: "openai", label: "OpenAI" }, { id: "anthropic", label: "Anthropic" }],
    },
    ...overrides,
  };
}

function loadCockpit(extra = {}) {
  const byId = new Map(Object.entries(extra.elements || {}));
  if (!byId.has("toast")) byId.set("toast", makeMockEl({ id: "toast", hidden: true }));
  if (!byId.has("toast-text")) byId.set("toast-text", makeMockEl({ id: "toast-text" }));
  if (!byId.has("toast-undo")) byId.set("toast-undo", makeMockEl({ id: "toast-undo", hidden: true }));
  if (!byId.has("reader")) byId.set("reader", makeMockEl({ id: "reader" }));
  if (!byId.has("modal")) byId.set("modal", makeMockEl({ id: "modal" }));
  if (!byId.has("palette")) byId.set("palette", makeMockEl({ id: "palette" }));
  if (!byId.has("nav")) byId.set("nav", makeMockEl({ id: "nav" }));
  if (!byId.has("title")) byId.set("title", makeMockEl({ id: "title" }));
  if (!byId.has("subtitle")) byId.set("subtitle", makeMockEl({ id: "subtitle" }));
  if (!byId.has("main")) byId.set("main", makeMockEl({ id: "main" }));
  if (!byId.has("q")) byId.set("q", makeMockEl({ id: "q" }));
  if (!byId.has("search-result")) byId.set("search-result", makeMockEl({ id: "search-result", hidden: true }));
  if (!byId.has("role-badge")) byId.set("role-badge", makeMockEl({ id: "role-badge", hidden: true }));

  const bodyEl = makeMockEl({ tagName: "BODY" });
  bodyEl.appendChild = () => {};

  const doc = {
    body: bodyEl,
    activeElement: extra.activeElement || bodyEl,
    title: "",
    querySelector: (sel) => {
      if (sel === 'meta[name="ctx-token"]') return { content: "test-token" };
      if (extra.querySelector) {
        const hit = extra.querySelector(sel);
        if (hit) return hit;
      }
      return null;
    },
    querySelectorAll: (sel) => (extra.querySelectorAll ? extra.querySelectorAll(sel) : []),
    getElementById: (id) => byId.get(id) || null,
    createElement: (tag) => makeMockEl({ tagName: tag }),
    addEventListener: () => {},
  };

  class MockFormData {
    constructor(form) {
      this._entries = form && form._entries ? Object.entries(form._entries) : [];
    }
    entries() { return this._entries; }
  }

  const sandbox = {
    __STEAD_NO_AUTO_LOAD: true,
    console,
    URLSearchParams,
    Blob: globalThis.Blob,
    URL: { createObjectURL: () => "blob:mock", revokeObjectURL: () => {} },
    FormData: MockFormData,
    CSS: { escape: (s) => String(s) },
    setTimeout: extra.setTimeout || setTimeout,
    clearTimeout: extra.clearTimeout || clearTimeout,
    document: doc,
    location: { hash: "", protocol: "http:" },
    history: { replaceState: () => {} },
    window: {
      location: { hash: "", reload: () => {} },
      scrollY: 0,
      scrollTo: () => {},
      addEventListener: () => {},
    },
    localStorage: {
      getItem: () => null,
      setItem: () => {},
    },
    navigator: { clipboard: { writeText: async () => {} } },
    ...(extra.globals || {}),
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  for (const rel of COCKPIT_SCRIPTS) {
    const src = fs.readFileSync(path.join(root, rel), "utf8");
    vm.runInContext(src, sandbox, { filename: rel });
  }
  sandbox.state = vm.runInContext("state", sandbox);
  sandbox._byId = byId;
  return sandbox;
}

const plain = (v) => JSON.parse(JSON.stringify(v));

// =========================================================================
// 1. Core utilities, Markdown, Navigation & Palette
// =========================================================================

test("01. esc escapes HTML entities safely", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.esc('<script>"&\'</script>'), "&lt;script&gt;&quot;&amp;&#39;&lt;/script&gt;");
});

test("02. renderMarkdown renders GFM tables, strikethrough, checklists, and escapes XSS", () => {
  const ctx = loadCockpit();
  const md = [
    "# Title",
    "",
    "Some ~~old~~ **new** text with <img src=x onerror=alert(1)>.",
    "",
    "| Name | Status |",
    "| --- | --- |",
    "| Alpha | **Ready** |",
    "| Beta | ~~Paused~~ |",
    "",
    "- [x] Done item",
    "- [ ] Open item",
  ].join("\n");
  const html = ctx.renderMarkdown(md);
  assert.match(html, /<h1 id="h-title">Title<\/h1>/);
  assert.match(html, /<del>old<\/del>/);
  assert.match(html, /<strong>new<\/strong>/);
  assert.doesNotMatch(html, /<img /);
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.match(html, /<table><thead><tr><th>Name<\/th><th>Status<\/th><\/tr><\/thead>/);
  assert.match(html, /<td><strong>Ready<\/strong><\/td>/);
  assert.match(html, /<td><del>Paused<\/del><\/td>/);
  assert.match(html, /<ul class="checklist">/);
});

test("03. renderMarkdown preserves escaped pipes in table cells and trailing paragraphs", () => {
  const ctx = loadCockpit();
  const md = "| Field | Values |\n| --- | --- |\n| status | to-do\\|doing\\|done |\nFollowing paragraph without blank line.";
  const html = ctx.renderMarkdown(md);
  assert.match(html, /<td>to-do\|doing\|done<\/td>/);
  assert.match(html, /<\/table><p>Following paragraph without blank line\.<\/p>/);
});

test("04. renderMarkdown renders fenced code blocks, blockquotes, ordered lists, and hr", () => {
  const ctx = loadCockpit();
  const md = "```js\nconst a = <b>1</b>;\n```\n\n> quoted line\n\n---\n\n2. Second\n3. Third";
  const html = ctx.renderMarkdown(md);
  assert.match(html, /<pre><code>const a = &lt;b&gt;1&lt;\/b&gt;;<\/code><\/pre>/);
  assert.match(html, /<blockquote>quoted line<\/blockquote>/);
  assert.match(html, /<hr>/);
  assert.match(html, /<ol start="2"><li>Second<\/li><li>Third<\/li><\/ol>/);
});

test("05. visibleNavGroups filters to core views in simplified mode and exposes all in advanced mode", () => {
  const ctx = loadCockpit();
  const simp = ctx.visibleNavGroups("simplified").flatMap(g => g.items.map(([id]) => id));
  const adv = ctx.visibleNavGroups("advanced").flatMap(g => g.items.map(([id]) => id));
  assert.deepEqual(plain(simp), ["inbox", "repos", "wiki", "factories", "settings"]);
  assert.ok(adv.length > simp.length && adv.includes("home") && adv.includes("tasks") && adv.includes("projects"));
});

test("06. scorePaletteMatch ranks exact > prefix > substring > fuzzy > miss", () => {
  const ctx = loadCockpit();
  const exact = ctx.scorePaletteMatch("settings", "Settings", "", "View");
  const prefix = ctx.scorePaletteMatch("set", "Settings", "", "View");
  const sub = ctx.scorePaletteMatch("ting", "Settings", "", "View");
  const fuzzy = ctx.scorePaletteMatch("sg", "Sync GitHub", "", "Action");
  const miss = ctx.scorePaletteMatch("zzz", "Settings", "", "View");
  assert.ok(exact > prefix && prefix > sub && sub > fuzzy && fuzzy > 0);
  assert.equal(miss, 0);
});

test("07. paletteItems ranks matches and merges FTS5 body hits without duplicates", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ documents: [{ id: "doc-1", title: "Alpha Spec", project: "" }] });
  const items = ctx.paletteItems("alpha", [
    { id: "doc-1", type: "document", title: "Alpha Spec", snippet: "dup" },
    { id: "doc-2", type: "document", title: "Beta Notes", snippet: "mentions alpha" },
  ]);
  const labels = items.map(it => it.label);
  assert.equal(labels.filter(l => l === "Alpha Spec").length, 1);
  assert.ok(labels.includes("Beta Notes"));
  assert.equal(items[0].label, "Alpha Spec");
});

test("08. paletteItems hides non-core views in simplified mode", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ ui_mode: "simplified" });
  const labels = ctx.paletteItems("").map(it => it.label);
  assert.ok(labels.includes("Pipeline & Repos"));
  assert.ok(!labels.includes("Tasks"));
  assert.ok(!labels.includes("Add a new task"));
});

test("09. schedulePaletteSearch handles array response from /api/search", async () => {
  const ctx = loadCockpit();
  vm.runInContext(`
    state.paletteQ = "cache";
    api = async () => [{ id: "doc-9", type: "document", title: "Cache Guide", snippet: "LRU" }];
    renderPaletteList = () => { globalThis.__rendered = (globalThis.__rendered || 0) + 1; };
    setTimeout = (fn) => { fn(); return 1; };
    clearTimeout = () => {};
  `, ctx);
  ctx.schedulePaletteSearch("cache");
  await new Promise(r => setImmediate(r));
  assert.equal(vm.runInContext("globalThis.__rendered", ctx), 1);
  assert.equal(vm.runInContext("state._paletteFtsHits.length", ctx), 1);
});

test("10. formatTaskMetrics and formatBytes format telemetry cleanly", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.formatBytes(512), "512 B");
  assert.equal(ctx.formatBytes(2048), "2.0 KB");
  assert.equal(ctx.formatBytes(2 * 1024 * 1024), "2.0 MB");
  const m = ctx.formatTaskMetrics({ elapsed: 12, metrics: { step: 3, max_steps: 20, tokens: 1500, max_tokens: 1000000, cost_usd: 0.0123, max_cost: 1.5 } });
  assert.match(m, /step 3\/20/);
  assert.match(m, /1\.5k\/1\.0M tok/);
  assert.match(m, /\$0\.01\/\$1\.50/);
  assert.match(m, /12s/);
});

test("11. parseHash parses wiki repo/page routes and wikiToc uses non-hash buttons", () => {
  const ctx = loadCockpit();
  const w = ctx.parseHash("#wiki/repo-demo/specs/feat-1");
  assert.equal(w.view, "wiki");
  assert.equal(w.wikiRepo, "repo-demo");
  assert.equal(w.wikiPath, "specs/feat-1");
  assert.equal(ctx.parseHash("#repos").view, "repos");
  assert.equal(ctx.parseHash("").view, "home");
  const toc = ctx.wikiToc("## Overview\n\n### Details\n");
  assert.match(toc, /data-wiki-heading="/);
  assert.doesNotMatch(toc, /<a href="#/);
});

test("12. reachLabel, reachChip, and reachOptions display universal Observe/Spec/Build/Deliver names", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.reachChip("shadow"), "observe");
  assert.equal(ctx.reachChip("spec"), "spec");
  assert.equal(ctx.reachChip("draft-pr"), "build (draft)");
  assert.equal(ctx.reachChip("pr"), "build");
  assert.equal(ctx.reachChip("merge"), "deliver");
  const html = ctx.reachOptions(["ghost", "shadow", "spec", "draft-pr", "pr", "merge"], "draft-pr");
  assert.match(html, /Observe · Local build \(shadow\)/);
  assert.match(html, /Spec · Docs PR/);
  assert.match(html, /value="draft-pr" selected>Build · Draft PR/);
  assert.match(html, /Deliver · Auto-merge/);
});

test("13. ago and when handle dates and invalid inputs safely", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.ago(""), "");
  assert.equal(ctx.ago("not-a-date"), "not-a-date");
  assert.equal(ctx.when(""), "");
  assert.equal(ctx.when("invalid"), "invalid");
});

// =========================================================================
// 2. View Renderers, Accessibility, & RBAC Guards
// =========================================================================

test("14. renderWelcome and renderWelcomeNextSteps escape titles and render 3-step onboarding", () => {
  const ctx = loadCockpit();
  assert.match(ctx.renderWelcome(), /3-step setup/);
  const next = ctx.renderWelcomeNextSteps("<App & Co>");
  assert.match(next, /&lt;App &amp; Co&gt;/);
  assert.match(next, /id="welcome-continue"/);
  assert.match(next, /id="welcome-go-repos"/);
  assert.match(next, /id="welcome-go-settings"/);
});

test("15. repoSafetyFields and flowTrack render universal autonomy chips", () => {
  const ctx = loadCockpit();
  const safetyHtml = ctx.repoSafetyFields({ id: "r-1", checks_isolation: "vm", checks_runtime: "runsc" });
  assert.match(safetyHtml, /data-field="checks_runtime"/);
  ctx.state.snap = makeBaseSnap({
    repos: [{ id: "r-1", factory_reach: "shadow" }, { id: "r-2", factory_reach: "merge" }],
  });
  const trackObs = ctx.flowTrack({ repo: "r-1", stage: "approved" });
  assert.match(trackObs, /autonomy · observe/);
  assert.match(trackObs, /class="beyond"/);
  const trackDel = ctx.flowTrack({ repo: "r-2", stage: "built" });
  assert.match(trackDel, /autonomy · deliver/);
  assert.doesNotMatch(trackDel, /class="beyond"/);
});

test("16. renderRepos shows inline Cancel button on active pipeline card", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  ctx.state.tasksList = [{ id: "tsk-42", kind: "build", target: "contribution-org-stead-issue-1", status: "running" }];
  const html = ctx.renderRepos();
  assert.match(html, /data-cancel-task="tsk-42"/);
  assert.match(html, /id="sync-digest"/);
});

test("17. renderRepos disables local actions on shared server with Copy CLI button", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ shared_server: true });
  const html = ctx.renderRepos();
  assert.match(html, /data-copy-cli="python -m stead build --contribution contribution-org-stead-issue-1"/);
  assert.match(html, /Copy CLI/);
});

test("18. renderActionButton and renderTasks enforce viewer read-only disabled state", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ shared_server: true, session_role: "viewer" });
  assert.equal(ctx.isViewer(), true);
  const btn = ctx.renderActionButton({ key: "approve", label: "Approve", tone: "primary" }, "c-1", "T");
  assert.match(btn, /disabled title="Viewer role is read-only"/);
  const tasksHtml = ctx.renderTasks();
  assert.match(tasksHtml, /draggable="false"/);
  assert.match(tasksHtml, /Add task<\/button>/);
  assert.match(tasksHtml, /disabled title="Viewer role is read-only"/);
});

test("19. renderHome uses live state.timelineItems when populated", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  ctx.state.timelineItems = [{ type: "event", id: "ev-1", title: "Live Build Merged", when: "2026-12-01", target: "contribution-1", summary: "ok" }];
  const html = ctx.renderHome();
  assert.match(html, /Live Build Merged/);
  assert.doesNotMatch(html, /Auth ADR/);
});

test("20. renderInbox renders kind filter pills and filters items by state.inboxKind", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const allHtml = ctx.renderInbox();
  assert.match(allHtml, /data-inbox-kind="decision"/);
  assert.match(allHtml, /Use SQLite/);
  assert.match(allHtml, /Random thought/);
  ctx.state.inboxKind = "decision";
  const decHtml = ctx.renderInbox();
  assert.match(decHtml, /Use SQLite/);
  assert.doesNotMatch(decHtml, /Random thought/);
});

test("21. renderWiki renders repo-scoped search form, search results, and Edit source button", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  ctx.state.wikiRepo = "repo-org-stead";
  ctx.state.wiki = { repo: { id: "repo-org-stead", title: "stead", kind: "own", status: "active" }, tree: [], pinned: [] };
  ctx.state.wikiPageData = {
    page: {
      path: "decisions/document-adr-1", title: "Auth ADR", markdown: "## Choice\nCookies",
      breadcrumb: [], labels: ["decision"], source_type: "document", source_id: "document-adr-1",
    },
  };
  ctx.state.wikiSearchQ = "cookies";
  ctx.state.wikiSearchResults = [{ type: "document", id: "document-adr-1", title: "Auth ADR", snippet: "Cookies" }];
  const html = ctx.renderWiki();
  assert.match(html, /id="wiki-search"/);
  assert.match(html, /data-wiki-search-clear/);
  assert.match(html, /data-wiki-edit-source data-type="document" data-id="document-adr-1"/);
});

test("22. renderProjects exposes --no-specify checkbox in onboard form", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const html = ctx.renderProjects();
  assert.match(html, /name="no_specify"/);
});

test("23. renderFactories exposes watch publish/merge checkboxes and background job cancel", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  ctx.state.tasksList = [{ id: "job-1", kind: "watch", target: "workers=2", status: "running", elapsed: 5 }];
  const html = ctx.renderFactories();
  assert.match(html, /id="watch-publish"/);
  assert.match(html, /id="watch-merge"/);
  assert.match(html, /data-cancel-task="job-1"/);
});

test("24. renderSettings renders all 5 tabs including schedule watch/merge and monitor merge", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  for (const tab of ["models", "factory", "metrics", "server", "maintenance"]) {
    ctx.state.settingsTab = tab;
    const html = ctx.renderSettings();
    assert.ok(html.length > 100, `tab ${tab} rendered empty`);
    if (tab === "factory") {
      assert.match(html, /id="schedule-watch"/);
      assert.match(html, /id="schedule-merge"/);
      assert.match(html, /id="monitor-merge"/);
    }
    if (tab === "models") {
      assert.match(html, /name="max_tokens"/);
      assert.match(html, /name="prompt_caching"/);
    }
    if (tab === "maintenance") {
      assert.match(html, /id="compact-generate"/);
    }
  }
});

test("25. contributionDetail exposes wait_minutes, repair_rounds, no_push, and require_independent", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const html = ctx.contributionDetail({
    id: "contribution-org-stead-issue-1",
    body: "# Add feature\n\nDetails",
    meta: { kind: "issue", repo: "repo-org-stead" },
    flow: { stage: "built", act_id: "contribution-org-stead-issue-1", actions: [] },
  }, "Add feature", "contribution-org-stead-issue-1");
  assert.match(html, /name="wait_minutes"/);
  assert.match(html, /name="repair_rounds"/);
  assert.match(html, /data-no-push/);
  assert.match(html, /data-review-independent/);
});

test("26. renderDiffPanel renders collapsible details, line numbers, refresh, copy, and truncation", () => {
  const ctx = loadCockpit();
  const host = makeMockEl();
  ctx.renderDiffPanel(host, {
    branch: "stead/feat-1", base: "main", stat: "a.py | 2 +-",
    diff: "diff --git a/a.py b/a.py\n@@ -1 +1 @@\n-old\n+new\n",
    truncated: true,
  }, "contribution-1");
  assert.match(host.innerHTML, /<details class="diff-details" open>/);
  assert.match(host.innerHTML, /data-diff-refresh="contribution-1"/);
  assert.match(host.innerHTML, /data-copy-label="Diff"/);
  assert.match(host.innerHTML, /class="diff-ln"[^>]*>1<\/span>/);
  assert.match(host.innerHTML, /class="diff-line diff-add"/);
  assert.match(host.innerHTML, /class="diff-line diff-del"/);
  assert.match(host.innerHTML, /Truncated/);
});

test("27. renderDoctorReport renders structured errors, warnings, clickable links, and clean state", () => {
  const ctx = loadCockpit();
  const cleanHtml = ctx.renderDoctorReport({ checked: 5, errors: [], warnings: [] });
  assert.match(cleanHtml, /No problems found \(5 checked\)/);
  const badHtml = ctx.renderDoctorReport({
    checked: 3,
    errors: [{ path: "context/tasks/t1.md", message: "missing project", type: "task", id: "task-t1" }],
    warnings: [{ path: "context/documents/d1.md", message: "empty body" }],
  }, { fixed: [{ path: "context/tasks/t1.md", changes: ["updated"] }], dryRun: false, reindexed: true });
  assert.match(badHtml, /Fixed 1 file\(s\)/);
  assert.match(badHtml, /Index rebuilt/);
  assert.match(badHtml, /data-open data-type="task" data-id="task-t1"/);
  assert.match(badHtml, /data-open data-type="document" data-id="document-d1"/);
});

test("28. toast sets assertive role=alert on error messages and polite role=status on info", () => {
  const ctx = loadCockpit();
  ctx.toast("Saved successfully");
  const el = ctx._byId.get("toast");
  assert.equal(el.getAttribute("role"), "status");
  assert.equal(el.getAttribute("aria-live"), "polite");
  assert.equal(el.classList.contains("toast-error"), false);

  ctx.toast("Build failed: missing key");
  assert.equal(el.getAttribute("role"), "alert");
  assert.equal(el.getAttribute("aria-live"), "assertive");
  assert.equal(el.classList.contains("toast-error"), true);
  ctx.hideToast();
});

test("29. showReaderPanel saves activeElement and closeReader restores focus", async () => {
  const opener = makeMockEl({ id: "open-btn", tagName: "BUTTON" });
  const ctx = loadCockpit({ activeElement: opener });
  ctx.showReaderPanel("Note");
  assert.equal(ctx.state.lastFocus, opener);
  assert.equal(ctx._byId.get("reader").open, true);
  const ok = await ctx.closeReader(true);
  assert.equal(ok, true);
  assert.equal(opener._focused, true);
  assert.equal(ctx.state.lastFocus, null);
});

test("30. failureRecoveryBanner renders local buttons vs shared Copy CLI vs viewer disabled", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const f = { reason: "timeout", guidance: "Raise timeout", recovery_actions: ["retry", "resume", "clear-lock", "settings-model"] };
  const localHtml = ctx.failureRecoveryBanner(f, "c-1", "r-1", "Fix");
  assert.match(localHtml, /data-recovery-retry="c-1"/);
  assert.match(localHtml, /data-recovery-resume="c-1"/);
  assert.match(localHtml, /data-recovery-clear-lock="c-1"/);
  assert.match(localHtml, /data-recovery-settings="models"/);

  ctx.state.snap = makeBaseSnap({ shared_server: true });
  const sharedHtml = ctx.failureRecoveryBanner(f, "c-1", "r-1", "Fix");
  assert.match(sharedHtml, /Copy CLI/);

  ctx.state.snap = makeBaseSnap({ shared_server: false, session_role: "viewer" });
  const viewerHtml = ctx.failureRecoveryBanner(f, "c-1", "r-1", "Fix");
  assert.match(viewerHtml, /Viewer role is read-only/);
});

test("31. renderAddressSummary renders commit, files, resolved count, and Copy JSON", () => {
  const ctx = loadCockpit();
  const html = ctx.renderAddressSummary({
    commit: "abcdef1234567890", pushed: true, resolved: 2, files: ["ctx/a.py"],
    addressed_comments: [{ path: "ctx/a.py", line: 10, summary: "Fix edge case" }],
  });
  assert.match(html, /abcdef123456/);
  assert.match(html, /2 threads resolved/);
  assert.match(html, /ctx\/a\.py:10/);
  assert.match(html, /data-copy-address-json/);
});

// =========================================================================
// 3. SSE Streaming, Reconnect, Polling Fallback, & Reattach
// =========================================================================

test("32. attachToTask streams SSE progress and resolves on done event", async () => {
  const instances = [];
  class MockES {
    constructor(url) {
      this.url = url;
      this.listeners = new Map();
      this.closed = false;
      instances.push(this);
      setImmediate(() => {
        this.emit("progress", { lastEventId: "1", data: JSON.stringify({ status: "running", progress: ["step 1"], progress_total: 1, metrics: { step: 1 } }) });
        this.emit("done", { lastEventId: "2", data: JSON.stringify({ status: "done", progress: ["step 1", "done"], progress_total: 2, result: { branch: "stead/ok" } }) });
      });
    }
    addEventListener(ev, fn) { this.listeners.set(ev, fn); }
    emit(ev, payload) { const fn = this.listeners.get(ev); if (fn) fn(payload); }
    close() { this.closed = true; }
  }
  const ctx = loadCockpit({ globals: { EventSource: MockES } });
  const res = await ctx.attachToTask("t-1", "c-1", "Build", null);
  assert.equal(res.branch, "stead/ok");
  assert.equal(instances.length, 1);
  assert.equal(instances[0].closed, true);
  assert.ok(ctx.state.logs["c-1"].some(l => l.includes("step 1")));
  assert.equal(ctx.state.attachedTasks.has("t-1"), false);
});

test("33. attachToTask reconnects SSE with last_event_id after transient error", async () => {
  const urls = [];
  let attempt = 0;
  class ReconnectES {
    constructor(url) {
      urls.push(url);
      this.listeners = new Map();
      const myAttempt = ++attempt;
      setImmediate(() => {
        if (myAttempt === 1) {
          this.listeners.get("progress")({ lastEventId: "7", data: JSON.stringify({ status: "running", progress: ["first"], progress_total: 1 }) });
          this.onerror();
        } else {
          this.listeners.get("done")({ lastEventId: "8", data: JSON.stringify({ status: "done", progress: ["first", "second"], progress_total: 2, result: { ok: true } }) });
        }
      });
    }
    addEventListener(ev, fn) { this.listeners.set(ev, fn); }
    close() {}
  }
  const ctx = loadCockpit({
    globals: { EventSource: ReconnectES },
    setTimeout: (fn) => { setImmediate(fn); return 1; },
  });
  const res = await ctx.attachToTask("t-reconnect", "c-2", "Build", null);
  assert.equal(res.ok, true);
  assert.equal(urls.length, 2);
  assert.match(urls[1], /last_event_id=7/);
});

test("34. attachToTask falls back to /api/task polling when EventSource is unavailable", async () => {
  const ctx = loadCockpit({ setTimeout: (fn) => { setImmediate(fn); return 1; } });
  let polls = 0;
  ctx.api = async (url) => {
    assert.match(url, /^\/api\/task\?id=t-poll$/);
    polls += 1;
    if (polls === 1) return { status: "running", progress: ["working"], progress_total: 1 };
    return { status: "done", progress: ["working", "finished"], progress_total: 2, result: { polled: true } };
  };
  const res = await ctx.attachToTask("t-poll", "c-3", "Review", null);
  assert.equal(res.polled, true);
  assert.equal(polls, 2);
});

test("35. attachToTask rejects cleanly on cancelled or failed status", async () => {
  const ctx = loadCockpit({ setTimeout: (fn) => { setImmediate(fn); return 1; } });
  ctx.api = async () => ({ status: "cancelled", error: "cancelled by user", progress: [] });
  await assert.rejects(() => ctx.attachToTask("t-cancel", "c-4", "Build", null), /cancelled by user/);
  assert.equal(ctx.state.attachedTasks.has("t-cancel"), false);
});

test("36. reattachActiveTasks attaches only running tasks and avoids duplicates", () => {
  const ctx = loadCockpit();
  const attached = [];
  ctx.attachToTask = (id, contrib, verb, _log, opts) => {
    attached.push({ id, contrib, verb, reattach: opts && opts.reattach });
    ctx.state.attachedTasks.add(id);
    return new Promise(() => {});
  };
  ctx.state.tasksList = [
    { id: "r-1", status: "running", kind: "build", target: "contribution-a" },
    { id: "r-2", status: "done", kind: "build", target: "contribution-b" },
    { id: "r-3", status: "running", kind: "watch", target: "workers=2" },
  ];
  ctx.reattachActiveTasks();
  ctx.reattachActiveTasks(); // second call must not duplicate
  assert.equal(attached.length, 2);
  assert.equal(attached[0].id, "r-1");
  assert.equal(attached[0].contrib, "contribution-a");
  assert.equal(attached[0].reattach, true);
  assert.equal(attached[1].id, "r-3");
  assert.equal(attached[1].contrib, "");
});

// =========================================================================
// 4. buildPayloadFrom & Event Handlers (events_pipeline, events_ui, events_forms)
// =========================================================================

test("37. buildPayloadFrom extracts all numeric options, preserves zero caps, and reads checkboxes", () => {
  const ctx = loadCockpit();
  const fields = {
    '[data-build-options] [name="max_minutes"]': { value: "45" },
    '[data-build-options] [name="max_steps"]': { value: "12" },
    '[data-build-options] [name="max_tokens"]': { value: "0" },
    '[data-build-options] [name="max_cost"]': { value: "0" },
    '[data-build-options] [name="wait_minutes"]': { value: "15" },
    '[data-build-options] [name="repair_rounds"]': { value: "0" },
    '[data-build-options] [name="reach"]': { value: "spec" },
    '[data-build-options] [name="resume"]': { checked: true },
    '[data-build-options] [name="retry"]': { checked: false },
    '[data-build-options] [name="wait"]': { checked: true },
  };
  const detail = makeMockEl({ children: fields });
  const btn = makeMockEl({ closest: (sel) => (sel === ".contrib-detail" ? detail : null) });
  const payload = ctx.buildPayloadFrom(btn, "contribution-x", { build: true });
  assert.deepEqual(plain(payload), {
    contribution: "contribution-x",
    max_minutes: 45,
    max_steps: 12,
    max_tokens: 0,
    max_cost: 0,
    wait_minutes: 15,
    repair_rounds: 0,
    reach: "spec",
    resume: true,
    wait: true,
    build: true,
  });
});

test("38. handleUiClick switches inbox kind pills and re-renders", async () => {
  const ctx = loadCockpit();
  let rendered = 0;
  ctx.render = () => { rendered += 1; };
  const pill = makeMockEl({ dataset: { inboxKind: "rule" }, matchSelectors: ["[data-inbox-kind]"] });
  const handled = await ctx.handleUiClick({ target: pill });
  assert.equal(handled, true);
  assert.equal(ctx.state.inboxKind, "rule");
  assert.equal(rendered, 1);
});

test("39. handleUiClick clears wiki search state on data-wiki-search-clear", async () => {
  const ctx = loadCockpit();
  ctx.state.wikiSearchQ = "auth";
  ctx.state.wikiSearchResults = [{ id: "d1" }];
  let rendered = 0;
  ctx.render = () => { rendered += 1; };
  const btn = makeMockEl({ matchSelectors: ["[data-wiki-search-clear]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.equal(ctx.state.wikiSearchQ, "");
  assert.equal(ctx.state.wikiSearchResults, null);
  assert.equal(rendered, 1);
});

test("40. handleUiClick opens editable source in edit mode on data-wiki-edit-source", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  let opened = null;
  let renderedObj = 0;
  ctx.openReader = async (t, id) => { opened = [t, id]; };
  ctx.renderReaderObject = () => { renderedObj += 1; };
  const btn = makeMockEl({ dataset: { type: "document", id: "document-adr-1" }, matchSelectors: ["[data-wiki-edit-source]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.deepEqual(opened, ["document", "document-adr-1"]);
  assert.equal(ctx.state.readerMode, "edit");
  assert.equal(renderedObj, 1);
});

test("41. handleUiClick passes ?project= filter on data-export-tasks", async () => {
  const ctx = loadCockpit();
  ctx.state.taskProject = "project-stead";
  const calls = [];
  ctx.api = async (url) => { calls.push(url); return []; };
  const btn = makeMockEl({ matchSelectors: ["[data-export-tasks]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.equal(calls[0], "/api/tasks/export?project=project-stead");
});

test("42. handleUiClick renders structured HTML report on data-doctor", async () => {
  const out = makeMockEl({ id: "doctor-result" });
  const ctx = loadCockpit({ elements: { "doctor-result": out } });
  ctx.api = async () => ({
    checked: 2,
    errors: [{ path: "context/tasks/a.md", message: "missing project", type: "task", id: "task-a" }],
    warnings: [],
  });
  const btn = makeMockEl({ matchSelectors: ["[data-doctor]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.match(out.innerHTML, /data-doctor-list/);
  assert.match(out.innerHTML, /data-id="task-a"/);
});

test("43. handleUiClick prompts for optional reason on data-improve-reject", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.promptDialog = async () => "Already covered by v2";
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { ok: true }; };
  ctx.load = async () => {};
  const btn = makeMockEl({ dataset: { improveReject: "imp-1.md" }, matchSelectors: ["[data-improve-reject]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.deepEqual(calls[0], ["/api/improve/reject", { name: "imp-1.md", reason: "Already covered by v2" }]);
});

test("44. handleUiClick sends watch and merge flags on data-schedule and data-monitor", async () => {
  const ctx = loadCockpit({
    elements: {
      "schedule-project": makeMockEl({ value: "project-stead" }),
      "schedule-watch": makeMockEl({ checked: true }),
      "schedule-merge": makeMockEl({ checked: true }),
      "schedule-interval": makeMockEl({ value: "hourly" }),
      "monitor-merge": makeMockEl({ checked: true }),
    },
  });
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { text: "cron" }; };
  ctx.render = () => {};
  const schedBtn = makeMockEl({ dataset: { schedule: "show" }, matchSelectors: ["[data-schedule]"] });
  assert.equal(await ctx.handleUiClick({ target: schedBtn }), true);
  assert.deepEqual(calls[0], ["/api/schedule", { project: "project-stead", watch: true, merge: true }]);

  const monBtn = makeMockEl({ dataset: { monitor: "show" }, matchSelectors: ["[data-monitor]"] });
  assert.equal(await ctx.handleUiClick({ target: monBtn }), true);
  assert.deepEqual(calls[1], ["/api/schedule", { interval: "hourly", watch: true, merge: true, install: false }]);
});

test("45. handleUiClick cancels a background task on data-cancel-task", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { ok: true }; };
  ctx.loadTasks = async () => {};
  ctx.render = () => {};
  const btn = makeMockEl({ dataset: { cancelTask: "tsk-99" }, matchSelectors: ["[data-cancel-task]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.deepEqual(calls[0], ["/api/task/cancel", { id: "tsk-99" }]);
});

test("46. handlePipelineClick refreshes diff panel on data-diff-refresh without toggling details", async () => {
  const ctx = loadCockpit();
  const panel = makeMockEl({ dataset: {} });
  let prevented = false;
  let stopped = false;
  ctx.api = async (url) => {
    assert.equal(url, "/api/build/diff?contribution=c-9");
    return { branch: "b", base: "main", stat: "1 file", diff: "+ok\n" };
  };
  const btn = makeMockEl({
    dataset: { diffRefresh: "c-9" },
    closest: (sel) => (sel === "[data-diff-refresh]" ? btn : sel === "[data-diff-panel]" ? panel : null),
  });
  const handled = await ctx.handlePipelineClick({
    target: btn,
    preventDefault() { prevented = true; },
    stopPropagation() { stopped = true; },
  });
  assert.equal(handled, true);
  assert.equal(prevented, true);
  assert.equal(stopped, true);
  assert.equal(panel.dataset.loaded, "1");
  assert.match(panel.innerHTML, /\+ok/);
});

test("47. handlePipelineClick sends digest:true on data-sync when #sync-digest is checked", async () => {
  const ctx = loadCockpit({
    elements: {
      "sync-scope": makeMockEl({ value: "org/stead" }),
      "sync-digest": makeMockEl({ checked: true }),
    },
  });
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { ok: true }; };
  ctx.load = async () => {};
  const btn = makeMockEl({ dataset: { sync: "0" }, matchSelectors: ["[data-sync]"] });
  assert.equal(await ctx.handlePipelineClick({ target: btn }), true);
  assert.deepEqual(calls[0], ["/api/sync", { offline: false, digest: true, repos: ["org/stead"], remember: true }]);
});

test("48. handlePipelineClick sends require_independent:true on data-review when checked", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.awaitTask = async (url, payload) => { calls.push([url, payload]); return { verdict: "pass", reason: "Clean" }; };
  const detail = makeMockEl({ children: { "[data-review-independent]": makeMockEl({ checked: true }) } });
  const btn = makeMockEl({
    dataset: { review: "c-7" },
    closest: (sel) => (sel === "[data-review]" ? btn : sel === ".contrib-detail" ? detail : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: btn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/review", { contribution: "c-7", require_independent: true }]);
});

test("49. handlePipelineClick sends no_push:true on address and repair when data-no-push is checked", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.confirmDialog = async () => true;
  ctx.awaitTask = async (url, payload) => { calls.push([url, payload]); return { branch: "b", pushed: false }; };
  ctx.load = async () => {};
  ctx.closeReader = async () => true;
  const detail = makeMockEl({ children: { "[data-no-push]": makeMockEl({ checked: true }) } });
  const addrBtn = makeMockEl({
    dataset: { action: "address", id: "c-8", title: "Fix" },
    closest: (sel) => (sel === "[data-action]" ? addrBtn : sel === ".contrib-detail" ? detail : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: addrBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/review/address", { contribution: "c-8", no_push: true }]);

  const repBtn = makeMockEl({
    dataset: { repairCi: "c-8" },
    closest: (sel) => (sel === "[data-repair-ci]" ? repBtn : sel === ".contrib-detail" ? detail : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: repBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/repair", { contribution: "c-8", no_push: true }]);
});

test("50. handlePipelineClick sends publish, merge, and confirm on data-watch-build", async () => {
  const ctx = loadCockpit({
    elements: {
      "watch-workers": makeMockEl({ value: "3" }),
      "watch-publish": makeMockEl({ checked: true }),
      "watch-merge": makeMockEl({ checked: true }),
    },
  });
  const calls = [];
  ctx.confirmDialog = async () => true;
  ctx.render = () => {};
  ctx.load = async () => {};
  ctx.awaitTask = async (url, payload) => { calls.push([url, payload]); return { ran: [], skipped: [] }; };
  const btn = makeMockEl({ matchSelectors: ["[data-watch-build]"] });
  assert.equal(await ctx.handlePipelineClick({ target: btn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/factory/watch", { build: true, workers: 3, async: true, publish: true, merge: true, confirm: true }]);
});

test("51. dead legacy click selectors are removed and not handled", async () => {
  const ctx = loadCockpit();
  for (const sel of ["[data-draft-spec]", "[data-publish]", "[data-merge]", "[data-comment]"]) {
    const btn = makeMockEl({ matchSelectors: [sel] });
    assert.equal(await ctx.handleUiClick({ target: btn }), false, `legacy ${sel} should be removed from handleUiClick`);
    assert.equal(await ctx.handlePipelineClick({ target: btn }), false, `legacy ${sel} should be removed from handlePipelineClick`);
  }
});

test("52. handleChange calls live /api/context/timeline on timeline filter changes", async () => {
  const ctx = loadCockpit();
  const urls = [];
  ctx.api = async (url) => { urls.push(url); return [{ type: "task", id: "task-1", title: "Live" }]; };
  ctx.render = () => {};
  await ctx.handleChange({ target: makeMockEl({ id: "timeline-kind", value: "task" }) });
  assert.equal(urls[0], "/api/context/timeline?kind=task");
  assert.equal(ctx.state.timelineItems.length, 1);

  await ctx.handleChange({ target: makeMockEl({ id: "timeline-since", value: "2026-12-01" }) });
  assert.equal(urls[1], "/api/context/timeline?kind=task&since=2026-12-01");

  await ctx.handleChange({ target: makeMockEl({ id: "timeline-kind", value: "" }) });
  await ctx.handleChange({ target: makeMockEl({ id: "timeline-since", value: "" }) });
  assert.equal(ctx.state.timelineItems, null);
});

test("53. handleSubmit executes repo-scoped /api/search on #wiki-search", async () => {
  const ctx = loadCockpit();
  ctx.state.wikiRepo = "repo-org-stead";
  const urls = [];
  ctx.api = async (url) => { urls.push(url); return [{ type: "document", id: "doc-1", title: "Hit" }]; };
  ctx.render = () => {};
  const form = makeMockEl({ id: "wiki-search", _entries: { q: "auth" } });
  let prevented = false;
  await ctx.handleSubmit({ target: form, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(urls[0], "/api/search?q=auth&repo=repo-org-stead");
  assert.equal(ctx.state.wikiSearchResults.length, 1);
});

test("54. handleSubmit sends no_specify:true on #onboard when checkbox is checked", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { project: "project-x" }; };
  ctx.load = async () => {};
  const form = makeMockEl({
    id: "onboard",
    _entries: { title: "X", kind: "own", url: "", path: "", method: "builtin", integration: "claude", no_specify: "1" },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.equal(calls[0][0], "/api/onboard");
  assert.equal(calls[0][1].no_specify, true);
});

test("55. handleSubmit ignores dead legacy save-title and save-body forms", async () => {
  const ctx = loadCockpit();
  let called = false;
  ctx.api = async () => { called = true; return {}; };
  for (const fid of ["save-title", "save-body"]) {
    let prevented = false;
    await ctx.handleSubmit({ target: makeMockEl({ id: fid }), preventDefault() { prevented = true; } });
    assert.equal(prevented, false, `dead legacy form #${fid} should not be handled`);
  }
  assert.equal(called, false);
});

test("56. handleSubmit posts max_tokens and prompt_caching on #set-model", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { ok: true }; };
  ctx.load = async () => {};
  const form = makeMockEl({
    id: "set-model",
    _entries: { provider: "anthropic", name: "claude-sonnet", base_url: "", max_tokens: "16384", prompt_caching: "1" },
    children: { '[name="prompt_caching"]': makeMockEl({ checked: true }) },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.equal(calls[0][0], "/api/model");
  assert.equal(calls[0][1].max_tokens, 16384);
  assert.equal(calls[0][1].prompt_caching, true);
});

test("57. handleUiClick handles account disable, delete, and session revocation", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, sessions: [{ id: "abcdef123456", account_name: "bob" }], revoked: 1 };
  };
  ctx.load = async () => {};
  ctx.render = () => {};

  const disBtn = makeMockEl({ dataset: { accountDisable: "bob", disabled: "1" } });
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-account-disable]" ? disBtn : null) } });
  assert.deepEqual(plain(calls[0]), ["/api/account/disable", { name: "bob", disabled: true }]);

  const delBtn = makeMockEl({ dataset: { accountDelete: "bob" } });
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-account-delete]" ? delBtn : null) } });
  assert.deepEqual(plain(calls[1]), ["/api/account/delete", { name: "bob" }]);

  const loadBtn = makeMockEl({});
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-sessions-load]" ? loadBtn : null) } });
  assert.equal(calls[2][0], "/api/account/sessions");
  assert.equal(ctx.state.sessions.length, 1);

  const revAllBtn = makeMockEl({});
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-sessions-revoke-all]" ? revAllBtn : null) } });
  assert.deepEqual(plain(calls[3]), ["/api/account/sessions/revoke", { all: true }]);
});

test("58. handleSubmit posts self-service #change-password to /api/account/password", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { ok: true }; };
  ctx.load = async () => {};
  const form = makeMockEl({
    id: "change-password",
    _entries: { current_password: "old-password-123", new_password: "new-password-456" },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.equal(calls[0][0], "/api/account/password");
  assert.equal(calls[0][1].current_password, "old-password-123");
  assert.equal(calls[0][1].new_password, "new-password-456");
});

test("59. handleUiClick updates account repo scope and loads audit entries", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.window.prompt = () => "repo-acme-alpha, repo-acme-beta";
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, entries: [{ method: "POST", path: "/api/capture", status: 200 }] };
  };
  ctx.load = async () => {};
  ctx.render = () => {};

  const repoBtn = makeMockEl({ dataset: { accountRepos: "bob", currentRepos: "" } });
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-account-repos]" ? repoBtn : null) } });
  assert.deepEqual(plain(calls[0]), ["/api/account/repos", { name: "bob", repos: ["repo-acme-alpha", "repo-acme-beta"] }]);

  const auditBtn = makeMockEl({});
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-audit-load]" ? auditBtn : null) } });
  assert.equal(calls[1][0], "/api/audit?limit=50");
  assert.equal(ctx.state.auditEntries.length, 1);
});

test("60. handleSubmit forwards expected_updated and expected_sha on #save-object", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true, updated: "2026-12-01", content_sha: "newsha123" };
  };
  ctx.load = async () => {};
  ctx.openReader = async () => {};
  const form = makeMockEl({
    id: "save-object",
    dataset: {
      type: "document", id: "doc-1", origTitle: "Old Title",
      expectedUpdated: "2026-11-30", expectedSha: "oldsha000",
    },
    _entries: { title: "New Title", body: "Updated body" },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.equal(calls[0][0], "/api/title");
  assert.equal(calls[0][1].expected_sha, "oldsha000");
  assert.equal(calls[1][0], "/api/object/body");
  assert.equal(calls[1][1].expected_sha, "newsha123");
});

test("61. handleUiClick previews and applies bundled factory upgrades", async () => {
  const ctx = loadCockpit();
  const calls = [];
  const resEl = makeMockEl({});
  const origGet = ctx.document.getElementById;
  ctx.document.getElementById = (id) => (id === "upgrade-result" ? resEl : origGet(id));
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true, added: ["a"], updated: ["b"], unchanged: ["c"] };
  };
  ctx.load = async () => {};
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-upgrade-preview]" ? makeMockEl({}) : null) } });
  assert.deepEqual(plain(calls[0]), ["/api/upgrade", { dry_run: true }]);
  assert.ok(resEl.textContent.includes("Preview: 1 added, 1 updated"));

  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-upgrade-apply]" ? makeMockEl({}) : null) } });
  assert.deepEqual(plain(calls[1]), ["/api/upgrade", { dry_run: false }]);
});

test("62. handleUiClick switches theme and posts to /api/settings/theme", async () => {
  const ctx = loadCockpit();
  const calls = [];
  ctx.api = async (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return { ok: true, theme: "light" }; };
  ctx.render = () => {};
  const btn = makeMockEl({ dataset: { uiTheme: "light" } });
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-ui-theme]" ? btn : null) } });
  assert.deepEqual(plain(calls[0]), ["/api/settings/theme", { theme: "light" }]);
  assert.equal(ctx.state.uiTheme, "light");
});

test("63. handleUiClick loads cross-repo graph on data-load-graph", async () => {
  const ctx = loadCockpit();
  const urls = [];
  ctx.api = async (url) => {
    urls.push(url);
    return { ok: true, root_id: "doc-1", cross_repo: true, nodes: [{ id: "doc-1", depth: 0 }, { id: "doc-2", type: "document", title: "Linked", depth: 1 }], edges: [{ src: "doc-1", dst: "doc-2", rel_type: "related" }] };
  };
  const btn = makeMockEl({ dataset: { loadGraph: "doc-1" } });
  await ctx.handleUiClick({ target: { closest: (s) => (s === "[data-load-graph]" ? btn : null) } });
  assert.equal(urls[0], "/api/context/graph?id=doc-1&depth=2");
  assert.equal(ctx.state.readerGraph.cross_repo, true);
});

test("64. repoSafetyFields renders worktree_setup and checks_cache_volumes", () => {
  const ctx = loadCockpit();
  const html = ctx.repoSafetyFields({
    id: "r-1",
    worktree_setup: "uv sync --frozen",
    checks_cache_volumes: ["stead-uv:/root/.cache/uv", "stead-npm:/root/.npm"],
  });
  assert.match(html, /data-field="worktree_setup"/);
  assert.match(html, /value="uv sync --frozen"/);
  assert.match(html, /data-field="checks_cache_volumes"/);
  assert.match(html, /value="stead-uv:\/root\/\.cache\/uv, stead-npm:\/root\/\.npm"/);
});

test("65. repair CI controls expose flaky_retries and forward it to /api/repair", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    pipeline: [{
      act_id: "c-fail", id: "c-fail", title: "Fix CI", kind: "pr", number: 9,
      repo: "repo-org-stead", ci: "fail", review: "none", stage: "published",
      updated: "2026-12-01", actions: [],
    }],
  });
  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /data-repair-ci="c-fail"/);
  assert.match(reposHtml, /data-flaky-retries/);

  const detailHtml = ctx.contributionDetail({
    id: "c-fail", body: "# Fix CI", meta: { kind: "pr", repo: "repo-org-stead" },
    flow: { stage: "published", act_id: "c-fail", actions: [] },
  }, "Fix CI", "c-fail");
  assert.match(detailHtml, /name="flaky_retries"/);

  const calls = [];
  const toasts = [];
  ctx.confirmDialog = async () => true;
  ctx.toast = (m) => toasts.push(m);
  ctx.load = async () => {};
  ctx.awaitTask = async (url, payload) => {
    calls.push([url, payload]);
    return { ok: true, repaired: false, flaky_quarantined: true };
  };
  const detail = makeMockEl({
    children: {
      "[data-no-push]": makeMockEl({ checked: true }),
      "[data-flaky-retries], [name='flaky_retries']": makeMockEl({ value: "2" }),
    },
  });
  const repBtn = makeMockEl({
    dataset: { repairCi: "c-fail" },
    closest: (sel) => (sel === "[data-repair-ci]" ? repBtn : sel === ".contrib-detail" ? detail : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: repBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/repair", { contribution: "c-fail", no_push: true, flaky_retries: 2 }]);
  assert.ok(toasts.some(t => /quarantined as flaky/i.test(t)));
});

test("66. loadMetrics renders flaky quarantined count when present", async () => {
  const ctx = loadCockpit();
  const out = makeMockEl();
  const origGet = ctx.document.getElementById;
  ctx.document.getElementById = (id) => (id === "metrics-result" ? out : origGet(id));
  ctx.api = async () => ({
    builds: 3, outcomes: { merged: 2 }, correct: 2, incorrect: 0,
    failure_rate: 0, flaky_quarantined: 2, recent: [],
  });
  await ctx.loadMetrics();
  assert.match(out.innerHTML, /2 flaky quarantined/);
});

test("67. renderSettings server tab renders IDE & MCP Server controls", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  ctx.state.settingsTab = "server";
  const html = ctx.renderSettings();
  assert.match(html, /IDE &amp; MCP Server/);
  assert.match(html, /id="mcp-client"/);
  assert.match(html, /id="mcp-public-only"/);
  assert.match(html, /id="mcp-allow-writes"/);
  assert.match(html, /data-mcp-config/);
  assert.match(html, /data-mcp-copy/);
  assert.match(html, /data-mcp-check/);
});

test("68. handleUiClick generates MCP config, copies snippet, and runs self-test", async () => {
  const ctx = loadCockpit();
  const apiCalls = [];
  const copied = [];
  const toasts = [];
  const clientEl = makeMockEl({ value: "codex" });
  const pubEl = makeMockEl({ checked: true });
  const wrEl = makeMockEl({ checked: true });
  const configOut = makeMockEl({ hidden: true });
  const checkOut = makeMockEl({});
  const origGet = ctx.document.getElementById;
  ctx.document.getElementById = (id) => {
    if (id === "mcp-client") return clientEl;
    if (id === "mcp-public-only") return pubEl;
    if (id === "mcp-allow-writes") return wrEl;
    if (id === "mcp-config-out") return configOut;
    if (id === "mcp-check-result") return checkOut;
    return origGet(id);
  };
  ctx.render = () => {};
  ctx.toast = (m) => toasts.push(m);
  ctx.copyText = async (text, label) => { copied.push([text, label]); };
  ctx.api = async (url, opts) => {
    apiCalls.push([url, opts ? JSON.parse(opts.body) : null]);
    if (url.startsWith("/api/mcp/config")) {
      return { ok: true, client: "codex", format: "toml", snippet: "[mcp_servers.stead]\ncommand = \"python\"\n" };
    }
    if (url === "/api/mcp/check") {
      return { ok: true, protocol_version: "2024-11-05", tool_count: 10, resource_count: 3, doctor_checked: 4 };
    }
    return {};
  };

  assert.equal(await ctx.handleUiClick({
    target: { closest: (s) => (s === "[data-mcp-config]" ? makeMockEl({}) : null) },
  }), true);
  assert.equal(apiCalls[0][0], "/api/mcp/config?client=codex&public_only=1&allow_writes=1");
  assert.equal(configOut.hidden, false);
  assert.match(configOut.textContent, /\[mcp_servers\.stead\]/);

  assert.equal(await ctx.handleUiClick({
    target: { closest: (s) => (s === "[data-mcp-copy]" ? makeMockEl({}) : null) },
  }), true);
  assert.equal(copied.length, 1);
  assert.match(copied[0][0], /\[mcp_servers\.stead\]/);

  assert.equal(await ctx.handleUiClick({
    target: { closest: (s) => (s === "[data-mcp-check]" ? makeMockEl({}) : null) },
  }), true);
  assert.deepEqual(plain(apiCalls[1]), ["/api/mcp/check", { public_only: true, allow_writes: true }]);
  assert.match(checkOut.textContent, /10 tools/);
  assert.match(checkOut.textContent, /3 resources/);
  assert.ok(toasts.some(t => /passed/i.test(t)));
});

test("69. Settings doctor-drift checkbox forwards ?drift=1 and renderDoctorReport renders drift items", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  ctx.state.settingsTab = "maintenance";
  const settingsHtml = ctx.renderSettings();
  assert.match(settingsHtml, /data-doctor-drift/);

  const driftChk = makeMockEl({ id: "doctor-drift", checked: true });
  const out = makeMockEl({ id: "doctor-result" });
  const origGet = ctx.document.getElementById;
  ctx.document.getElementById = (id) => (id === "doctor-drift" ? driftChk : id === "doctor-result" ? out : origGet(id));

  const urls = [];
  ctx.api = async (url) => {
    urls.push(url);
    return {
      checked: 4,
      errors: [],
      warnings: [{ path: "context/documents/a.md", message: "[dead-path] cited path `ctx/missing.py`", kind: "dead-path" }],
      drift: [{ path: "context/documents/a.md", message: "cited path `ctx/missing.py` does not exist", kind: "dead-path" }],
    };
  };
  const btn = makeMockEl({ matchSelectors: ["[data-doctor]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.equal(urls[0], "/api/doctor?drift=1");
  assert.match(out.innerHTML, /1 drift/);
  assert.match(out.innerHTML, /drift · dead-path/);
  assert.match(out.innerHTML, /ctx\/missing\.py/);
});

test("70. contributionDetail exposes data-spec-reject and handlePipelineClick posts to /api/spec/reject", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const detailHtml = ctx.contributionDetail({
    id: "c-spec-1",
    body: "# Feature\n\nBody text",
    meta: { kind: "issue", repo: "repo-org-stead" },
    flow: { stage: "drafted", act_id: "c-spec-1", actions: [{ key: "approve", label: "Approve", tone: "primary" }] },
  }, "Feature", "c-spec-1");
  assert.match(detailHtml, /data-spec-reject="c-spec-1"/);
  assert.match(detailHtml, /Reject &amp; remember dead-end/);

  const calls = [];
  ctx.promptDialog = async () => "Too brittle across platforms";
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true, contribution: "c-spec-1", document_id: "document-rejected-feature", path: "context/documents/rejected-feature.md" };
  };
  ctx.load = async () => {};
  const rejectBtn = makeMockEl({
    dataset: { specReject: "c-spec-1", title: "Feature" },
    closest: (s) => (s === "[data-spec-reject]" ? rejectBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: rejectBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/spec/reject", { contribution: "c-spec-1", reason: "Too brittle across platforms" }]);
});

test("71. openRun renders remember checkbox and handleUiClick forwards remember:true on reject", async () => {
  const ctx = loadCockpit();
  const reader = makeMockEl({ id: "reader", open: true });
  const origGet = ctx.document.getElementById;
  ctx.document.getElementById = (id) => (id === "reader" ? reader : origGet(id));
  ctx.api = async () => ({
    id: 7, factory: "feature-builder", task_ref: "c-1", prompt_version: "v2",
    mode: "shadow", verdict: "pending", created: "2026-12-01", draft: "Draft output",
  });
  await ctx.openRun(7);
  assert.match(reader.innerHTML, /data-run-remember="7"/);
  assert.match(reader.innerHTML, /Remember as dead-end/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true, id: 7, verdict: "rejected", document_id: "document-rejected-run" };
  };
  ctx.load = async () => {};
  ctx.state.readerObj = null;
  const noteEl = makeMockEl({ value: "Hallucinated nonexistent API" });
  const remEl = makeMockEl({ checked: true });
  const parent = makeMockEl({
    children: {
      "[data-run-note]": noteEl,
      "[data-run-remember]": remEl,
    },
  });
  const rejBtn = makeMockEl({
    dataset: { verdict: "rejected", run: "7" },
    parentElement: parent,
    closest: (s) => (s === "[data-verdict]" ? rejBtn : null),
  });
  assert.equal(await ctx.handleUiClick({ target: rejBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/run/verdict", { id: 7, verdict: "rejected", output: "Hallucinated nonexistent API", remember: true }]);
});

test("72. renderDiffPanel groups files, adds line note triggers, renders local_notes, and exposes address-local", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const host = makeMockEl();
  ctx.renderDiffPanel(host, {
    branch: "stead/feat-2",
    base: "main",
    stat: "a.py | 2 +-\nb.py | 1 +",
    diff: [
      "diff --git a/a.py b/a.py",
      "@@ -1,2 +1,2 @@",
      " def hi():",
      "-    return 'old'",
      "+    return 'new'",
      "diff --git a/b.py b/b.py",
      "@@ -1 +1,2 @@",
      " x = 1",
      "+y = 2",
      "",
    ].join("\n"),
    local_notes: [
      { id: "n111aaaa", path: "a.py", line: 2, body: "Use constant", resolved: false, resolved_commit: "", actor: "actor-alex" },
      { id: "n222bbbb", path: "docs/unmatched.md", line: 5, body: "Already fixed", resolved: true, resolved_commit: "deadbeef1234", actor: "actor-alex" },
    ],
  }, "c-local-1");

  assert.match(host.innerHTML, /<details class="diff-file-group" open data-diff-file="a\.py">/);
  assert.match(host.innerHTML, /<details class="diff-file-group" open data-diff-file="b\.py">/);
  assert.match(host.innerHTML, /data-diff-jump="a\.py"/);
  assert.match(host.innerHTML, /data-add-diff-note="c-local-1" data-path="a\.py" data-line="2"/);
  assert.match(host.innerHTML, /data-add-diff-note="c-local-1" data-path="b\.py" data-line="2"/);
  assert.match(host.innerHTML, /Use constant/);
  assert.match(host.innerHTML, /Already fixed/);
  assert.match(host.innerHTML, /data-delete-diff-note="c-local-1" data-note-id="n111aaaa"/);
  assert.match(host.innerHTML, /data-address-local="c-local-1"/);
  assert.match(host.innerHTML, /Address 1 local note/);

  // Viewer cannot annotate or address local notes
  ctx.state.snap = makeBaseSnap({ session_role: "viewer" });
  const viewerHost = makeMockEl();
  ctx.renderDiffPanel(viewerHost, {
    branch: "stead/feat-2", base: "main", stat: "a.py | 1 +",
    diff: "diff --git a/a.py b/a.py\n@@ -1 +1 @@\n+x\n",
    local_notes: [{ id: "n111aaaa", path: "a.py", line: 1, body: "Note", resolved: false }],
  }, "c-local-1");
  assert.doesNotMatch(viewerHost.innerHTML, /data-add-diff-note/);
  assert.doesNotMatch(viewerHost.innerHTML, /data-delete-diff-note/);
  assert.doesNotMatch(viewerHost.innerHTML, /data-address-local/);
});

test("73. handlePipelineClick wires data-add-diff-note, data-delete-diff-note, and data-address-local", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();
  const panel = makeMockEl({ dataset: {} });
  const apiCalls = [];
  const taskCalls = [];
  ctx.promptDialog = async () => "Fix line 2";
  ctx.api = async (url, opts) => {
    apiCalls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    if (url.startsWith("/api/build/diff")) {
      return { branch: "b", base: "main", stat: "a.py | 1 +", diff: "+ok\n", local_notes: [] };
    }
    return { ok: true };
  };
  ctx.awaitTask = async (url, payload) => {
    taskCalls.push([url, payload]);
    return { ok: true, branch: "stead/c-10", commit: "abcdef123456", pushed: false, files: ["a.py"], local: true };
  };
  ctx.load = async () => {};

  const addBtn = makeMockEl({
    dataset: { addDiffNote: "c-10", path: "a.py", line: "2" },
    closest: (s) => (s === "[data-add-diff-note]" ? addBtn : s === "[data-diff-panel]" ? panel : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: addBtn, preventDefault() {}, stopPropagation() {} }), true);
  assert.deepEqual(plain(apiCalls[0]), ["/api/review-note/add", { contribution: "c-10", path: "a.py", line: 2, body: "Fix line 2" }]);
  assert.equal(apiCalls[1][0], "/api/build/diff?contribution=c-10");

  const delBtn = makeMockEl({
    dataset: { deleteDiffNote: "c-10", noteId: "n-1" },
    closest: (s) => (s === "[data-delete-diff-note]" ? delBtn : s === "[data-diff-panel]" ? panel : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: delBtn, preventDefault() {}, stopPropagation() {} }), true);
  assert.deepEqual(plain(apiCalls[2]), ["/api/review-note/clear", { contribution: "c-10", id: "n-1" }]);

  const addrBtn = makeMockEl({
    dataset: { addressLocal: "c-10" },
    closest: (s) => (s === "[data-address-local]" ? addrBtn : s === "[data-diff-panel]" ? panel : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: addrBtn, preventDefault() {}, stopPropagation() {} }), true);
  assert.deepEqual(plain(taskCalls[0]), ["/api/address", { contribution: "c-10", local: true, no_push: true }]);
});

test("74. renderReviewResult renders walkthrough and proof, and contributionDetail forwards data-include-proof on publish", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();

  const reviewHtml = ctx.renderReviewResult({
    verdict: "approve",
    reason: "Clean change.",
    criteria: [{ criterion: "Works", status: "met", evidence: "app.py:1" }],
    proof: { ok: true, command_sha: "abcdef1234567890", duration_ms: 120 },
    walkthrough: [
      { layer: "core", risk: "low", title: "Core update", summary: "Updated handler", files: ["ctx/app.py"] },
      { layer: "tests", risk: "low", title: "Unit tests", summary: "Added test", files: ["tests/test_app.py"] },
    ],
  });
  assert.match(reviewHtml, /data-review-result/);
  assert.match(reviewHtml, /data-review-walkthrough/);
  assert.match(reviewHtml, /\[core \| low\] Core update/);
  assert.match(reviewHtml, /ctx\/app\.py/);
  assert.match(reviewHtml, /Proof verified/);

  const detailHtml = ctx.contributionDetail({
    id: "contribution-org-stead-issue-1",
    body: "# Add feature",
    meta: { kind: "issue", repo: "repo-org-stead" },
    proof: { ok: true, command_sha: "abcdef1234567890", duration_ms: 50 },
    flow: {
      stage: "built",
      stage_label: "Built",
      act_id: "contribution-org-stead-issue-1",
      actions: [{ key: "publish", label: "Publish PR", tone: "primary" }],
    },
  }, "Add feature", "contribution-org-stead-issue-1");
  assert.match(detailHtml, /Proof verified/);
  assert.match(detailHtml, /data-include-proof/);

  const calls = [];
  ctx.confirmDialog = async () => true;
  ctx.load = async () => {};
  ctx.closeReader = async () => true;
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true, url: "https://github.com/org/stead/pull/9" };
  };
  const detailEl = makeMockEl({
    children: { "[data-include-proof]": makeMockEl({ checked: true }) },
  });
  const pubBtn = makeMockEl({
    dataset: { action: "publish", id: "contribution-org-stead-issue-1", title: "Add feature" },
    closest: (sel) => (sel === "[data-action]" ? pubBtn : sel === ".contrib-detail" ? detailEl : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: pubBtn }), true);
  assert.deepEqual(plain(calls[0]), [
    "/api/factory/publish",
    { contribution: "contribution-org-stead-issue-1", confirm: true, include_proof: true },
  ]);
});

test("75. repoSafetyFields exposes allow_smoke_only_tests, renderReviewResult shows static_findings, and test-quality button calls /api/test-quality", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap();

  const safetyHtml = ctx.repoSafetyFields({ id: "r-1", allow_smoke_only_tests: true });
  assert.match(safetyHtml, /data-field="allow_smoke_only_tests"/);
  assert.match(safetyHtml, /Allow smoke-only tests/);

  const reviewHtml = ctx.renderReviewResult({
    verdict: "reject",
    reason: "static review check rejected the diff",
    static_findings: [
      { severity: "hard", rule: "hollow-test", path: "tests/test_new.py", detail: "test_smoke: no meaningful assertions" },
    ],
  });
  assert.match(reviewHtml, /data-review-static-findings/);
  assert.match(reviewHtml, /hollow-test/);
  assert.match(reviewHtml, /tests\/test_new\.py/);

  const detailHtml = ctx.contributionDetail({
    id: "contribution-org-stead-issue-1",
    body: "# Feature",
    meta: { kind: "issue", repo: "repo-org-stead" },
    flow: { stage: "built", stage_label: "Built", act_id: "contribution-org-stead-issue-1", actions: [] },
  }, "Feature", "contribution-org-stead-issue-1");
  assert.match(detailHtml, /data-test-quality="contribution-org-stead-issue-1"/);

  const calls = [];
  const slot = makeMockEl();
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return {
      ok: false,
      findings: [{ rule: "tautological-assert", path: "tests/test_new.py", function: "test_smoke" }],
    };
  };
  const detailEl = makeMockEl({
    children: { "[data-review-slot]": slot },
  });
  const btn = makeMockEl({
    dataset: { testQuality: "contribution-org-stead-issue-1" },
    closest: (sel) => (sel === "[data-test-quality]" ? btn : sel === ".contrib-detail" ? detailEl : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: btn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/test-quality", { contribution: "contribution-org-stead-issue-1" }]);
  assert.match(slot.innerHTML, /data-test-quality-result/);
  assert.match(slot.innerHTML, /tautological-assert/);
});

test("76. renderSettings maintenance renders Anti-Slop Rules card, #add-slop-rule submit, remove, and quick check", async () => {
  const ctx = loadCockpit();
  ctx.state.settingsTab = "maintenance";
  ctx.state.snap = makeBaseSnap({
    slop_rules: [
      { id: "no-eval", extensions: [".py", ".js"], pattern: "\\beval\\s*\\(", message: "avoid eval()", hard: true },
    ],
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="slop-rules-card"/);
  assert.match(html, /id="add-slop-rule"/);
  assert.match(html, /data-slop-remove="no-eval"/);
  assert.match(html, /data-slop-check/);

  // Improvements tab renders slop-rule type nicely
  ctx.state.snap.improvements = [
    { name: "propose-improvement-no-eval.md", improvement_type: "slop-rule", title: "Disallow eval", rationale: "unsafe", change: "{}" },
  ];
  assert.match(ctx.renderImprovements(), /Anti-slop rule/);

  // Submit #add-slop-rule
  const calls = [];
  ctx.load = async () => {};
  ctx.api = async (url, opts) => {
    const body = opts && opts.body ? JSON.parse(opts.body) : null;
    calls.push([url, body]);
    if (url === "/api/slop/rules") {
      return { ok: true, builtin: [{ id: "bare-except" }], custom: [{ id: "no-exec", extensions: [".py"], pattern: "\\bexec\\s*\\(", message: "avoid exec()", hard: true }] };
    }
    if (url === "/api/slop/check") {
      return { ok: false, mode: "snippet", hard_count: 1, advisory_count: 0, findings: [{ path: "snippet.py", rule: "no-exec", count: 1, hard: true, message: "avoid exec()" }] };
    }
    return { ok: true };
  };

  const advisoryBox = makeMockEl({ checked: false });
  const formEl = makeMockEl({
    id: "add-slop-rule",
    tagName: "FORM",
    dataset: {},
    matches: () => false,
    querySelector: (sel) => (sel === '[name="advisory"]' ? advisoryBox : null),
  });
  formEl[Symbol.iterator] = undefined;
  const origFormData = ctx.FormData;
  ctx.FormData = class {
    entries() {
      return [
        ["id", "no-exec"],
        ["extensions", ".py"],
        ["pattern", "\\bexec\\s*\\("],
        ["message", "avoid exec()"],
      ][Symbol.iterator]();
    }
  };
  await ctx.handleSubmit({ target: formEl, preventDefault() {}, submitter: makeMockEl() });
  ctx.FormData = origFormData;
  assert.deepEqual(plain(calls[0]), [
    "/api/slop/rules/add",
    { id: "no-exec", extensions: ".py", pattern: "\\bexec\\s*\\(", message: "avoid exec()", hard: true },
  ]);
  assert.equal(calls[1][0], "/api/slop/rules");

  // Click data-slop-remove
  const remBtn = makeMockEl({
    dataset: { slopRemove: "no-exec" },
    closest: (s) => (s === "[data-slop-remove]" ? remBtn : null),
  });
  assert.equal(await ctx.handleUiClick({ target: remBtn }), true);
  assert.deepEqual(plain(calls[2]), ["/api/slop/rules/remove", { id: "no-exec" }]);

  // Click data-slop-check with snippet
  ctx.document.getElementById = (id) => {
    if (id === "slop-check-contribution") return { value: "" };
    if (id === "slop-check-filename") return { value: "snippet.py" };
    if (id === "slop-check-text") return { value: "exec('1')\n" };
    return makeMockEl({ id });
  };
  const chkBtn = makeMockEl({
    closest: (s) => (s === "[data-slop-check]" ? chkBtn : null),
  });
  assert.equal(await ctx.handleUiClick({ target: chkBtn }), true);
  assert.deepEqual(plain(calls[4]), ["/api/slop/check", { text: "exec('1')\n", rel_path: "snippet.py" }]);
  assert.equal(ctx.state.slopCheckResult.hard_count, 1);
  assert.match(ctx.renderSettings(), /no-exec/);
});

test("77. Phase 21B: pipeline Blocked by chip, max_diff_lines in repoSafetyFields, depends_on field, and data-spec-split", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    repos: [{ id: "repo-org-stead", title: "Stead", kind: "own", status: "active", factory_reach: "shadow", max_diff_lines: "250" }],
    pipeline: [
      {
        id: "c-slice-2",
        act_id: "c-slice-2",
        title: "Slice 2",
        kind: "issue",
        number: 0,
        repo: "repo-org-stead",
        stage: "drafted",
        updated: "2026-12-01",
        depends_on: ["c-slice-1"],
        unmet_dependencies: ["c-slice-1"],
        ready: false,
        actions: [{ key: "approve", label: "Approve spec", tone: "primary" }],
      },
    ],
  });

  // 1. Blocked by chip on pipeline card
  const pipelineHtml = ctx.renderRepos();
  assert.match(pipelineHtml, /Blocked by c-slice-1/);

  // 2. max_diff_lines in repoSafetyFields
  const safetyHtml = ctx.repoSafetyFields(ctx.state.snap.repos[0]);
  assert.match(safetyHtml, /data-field="max_diff_lines"/);
  assert.match(safetyHtml, /value="250"/);

  // 3. contributionDetail renders Depends on input and Split into slices button
  const detailHtml = ctx.contributionDetail({
    id: "c-big",
    body: "# Big\n\nBody text",
    meta: { kind: "issue", repo: "repo-org-stead", depends_on: ["c-slice-1"] },
    flow: { stage: "drafted", act_id: "c-big", unmet_dependencies: ["c-slice-1"], actions: [{ key: "approve", label: "Approve", tone: "primary" }] },
    spec_summary: { criteria_count: 10, gate_warnings: ["large-spec"], approved: false, stale_approval: false },
  }, "Big", "c-big");
  assert.match(detailHtml, /data-field="depends_on"/);
  assert.match(detailHtml, /value="c-slice-1"/);
  assert.match(detailHtml, /data-spec-split="c-big"/);
  assert.match(detailHtml, /Split into slices/);

  // 4. Clicking data-spec-split posts to /api/spec/split
  const calls = [];
  ctx.promptDialog = async () => "3";
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true, parent: "c-big", slices: [{ id: "c-big-slice-1" }, { id: "c-big-slice-2" }, { id: "c-big-slice-3" }] };
  };
  ctx.load = async () => {};
  const splitBtn = makeMockEl({
    dataset: { specSplit: "c-big", title: "Big" },
    closest: (s) => (s === "[data-spec-split]" ? splitBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: splitBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/spec/split", { contribution: "c-big", max_slices: 3 }]);
});

test("78. Phase 21A: profile selector, micro chip, and data-steer-build posts to /api/build/steer", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", status: "active", factory_reach: "build" }],
    pipeline: [
      {
        id: "c-micro-1",
        act_id: "c-micro-1",
        title: "Tighten parser",
        repo: "repo-org-stead",
        kind: "issue",
        number: 77,
        profile: "micro",
        stage: "approved",
        stage_label: "Approved",
        actions: [{ key: "build", label: "Build", tone: "primary" }],
      },
    ],
  });
  ctx.state.snap.choices.spec_profile = ["standard", "micro"];
  ctx.state.activity = { contribution: "c-micro-1", taskId: "tsk-77", line: "step 1/300" };

  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /<select name="profile">/);
  assert.match(reposHtml, />micro</);
  assert.match(reposHtml, /data-steer-build="c-micro-1"/);

  const detailHtml = ctx.contributionDetail({
    id: "c-micro-1",
    body: "# Tighten parser",
    meta: { kind: "issue", repo: "repo-org-stead", profile: "micro" },
    spec_summary: { profile: "micro", criteria_count: 1, gate_warnings: [], approved: true },
    flow: { stage: "approved", stage_label: "Approved", act_id: "c-micro-1", actions: [] },
  }, "Tighten parser", "c-micro-1");
  assert.match(detailHtml, /data-set-contrib data-id="c-micro-1" data-field="profile"/);
  assert.match(detailHtml, /name="steer"/);
  assert.match(detailHtml, /data-steer-build="c-micro-1"/);

  const calls = [];
  ctx.promptDialog = async () => "Keep legacy alias intact";
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, pending_count: 1 };
  };
  const steerBtn = makeMockEl({
    dataset: { steerBuild: "c-micro-1" },
    closest: (sel) => (sel === "[data-steer-build]" ? steerBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: steerBtn }), true);
  assert.deepEqual(plain(calls[0]), [
    "/api/build/steer",
    { contribution: "c-micro-1", note: "Keep legacy alias intact" },
  ]);
});

test("79. Phase 22A: #new-factory template & repo input, #sync-inbound-prs, and data-pr-triage", async () => {
  const ctx = loadCockpit({
    elements: {
      "sync-scope": makeMockEl({ value: "acme/widget" }),
      "sync-digest": makeMockEl({ checked: false }),
      "sync-inbound-prs": makeMockEl({ checked: true }),
    },
  });
  ctx.state.snap = makeBaseSnap({
    repos: [{ id: "repo-acme-widget", title: "acme/widget", kind: "oss", status: "active", factory_reach: "shadow" }],
    factories: [
      {
        name: "inbound-pr-triage",
        needs: "repo",
        template: "inbound-pr-triage",
        blurb: "Inbound OSS PR triage",
        shipped: false,
        prompts: [{ version: "v1", status: "production" }],
        evals: 1,
        recent_runs: [],
      },
    ],
  });

  // 1. renderFactories exposes template dropdown, repo input option, and repo-scoped assemble form
  const factoriesHtml = ctx.renderFactories();
  assert.match(factoriesHtml, /<select name="template"/);
  assert.match(factoriesHtml, /value="inbound-pr-triage"/);
  assert.match(factoriesHtml, /<select name="input"/);
  assert.match(factoriesHtml, /<option value="repo">repo<\/option>/);
  assert.match(factoriesHtml, /data-factory="inbound-pr-triage" data-needs="repo"/);

  // 2. renderRepos exposes #sync-inbound-prs and data-pr-triage button on Repos tab
  const pipeHtml = ctx.renderRepos();
  assert.match(pipeHtml, /id="sync-inbound-prs"/);
  ctx.state.reposTab = "repos";
  const reposTabHtml = ctx.renderRepos();
  assert.match(reposTabHtml, /data-pr-triage="repo-acme-widget"/);

  // 3. #new-factory submit forwards template and input, and repo-scoped factory forwards repo
  const calls = [];
  ctx.load = async () => {};
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    if (url.startsWith("/api/pr-triage")) {
      return {
        ok: true,
        repo: "repo-acme-widget",
        repo_title: "acme/widget",
        total: 2,
        counts: { quick_win: 1, contested: 0, slop_or_gate_risk: 1, needs_arch_review: 0 },
        buckets: {
          quick_win: [{ id: "c-pr-1", number: 1, title: "Clean fix", pr_author: "alice", additions: 10, deletions: 2, ci: "pass", changed_files: ["tests/test_a.py"], closing_issues: [], risk_flags: [], contested_reasons: [] }],
          contested: [],
          slop_or_gate_risk: [{ id: "c-pr-2", number: 2, title: "Workflow tweak", pr_author: "bob", additions: 5, deletions: 1, ci: "pass", changed_files: [".github/workflows/ci.yml"], closing_issues: [], risk_flags: ["ci-workflow:.github/workflows/ci.yml"], contested_reasons: [] }],
          needs_arch_review: [],
        },
      };
    }
    return { ok: true, name: "inbound-pr-triage", run_id: 1, run_dir: "factories/inbound-pr-triage/runs/r1" };
  };

  const newFactoryForm = makeMockEl({
    id: "new-factory",
    dataset: {},
    _entries: { name: "", title: "", input: "repo", template: "inbound-pr-triage" },
  });
  await ctx.handleSubmit({ target: newFactoryForm, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), [
    "/api/factory/new",
    { name: "", title: "", input: "repo", template: "inbound-pr-triage" },
  ]);

  const repoRunForm = makeMockEl({
    id: "",
    dataset: { factory: "inbound-pr-triage", needs: "repo" },
    _entries: { repo: "repo-acme-widget" },
  });
  await ctx.handleSubmit({ target: repoRunForm, preventDefault() {} });
  assert.deepEqual(plain(calls[1]), [
    "/api/factory/run",
    { factory: "inbound-pr-triage", repo: "repo-acme-widget" },
  ]);

  // 4. data-sync forwards inbound_prs:true when #sync-inbound-prs is checked
  const syncBtn = makeMockEl({
    dataset: { sync: "0" },
    closest: (sel) => (sel === "[data-sync]" ? syncBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: syncBtn }), true);
  assert.deepEqual(plain(calls[2]), [
    "/api/sync",
    { offline: false, inbound_prs: true, repos: ["acme/widget"], remember: true },
  ]);

  // 5. data-pr-triage fetches GET /api/pr-triage?repo=... and renders bucketed results into #reader
  const triageBtn = makeMockEl({
    dataset: { prTriage: "repo-acme-widget" },
    closest: (sel) => (sel === "[data-pr-triage]" ? triageBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: triageBtn }), true);
  assert.equal(calls[3][0], "/api/pr-triage?repo=repo-acme-widget");
  const readerHtml = ctx.document.getElementById("reader").innerHTML;
  assert.match(readerHtml, /Inbound PR triage/);
  assert.match(readerHtml, /Clean fix/);
  assert.match(readerHtml, /ci-workflow:\.github\/workflows\/ci\.yml/);
});

test("80. Phase 22B: data-sync-tracker, tracker safety fields, and External .stead/ Mounts controls", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    repos: [
      {
        id: "repo-org-stead",
        title: "Stead",
        kind: "own",
        status: "active",
        factory_reach: "build",
        tracker: "linear",
        tracker_url: "",
        tracker_project: "ENG",
      },
    ],
    mounts: [
      { repo: "repo-peer-app", repo_id: "repo-peer-app", path: "/tmp/peer/.stead", auto: false, exists: true },
    ],
  });

  // 1. Pipeline & Repos renders Sync Tracker button and tracker safety fields
  const pipelineHtml = ctx.renderRepos();
  assert.match(pipelineHtml, /data-sync-tracker/);
  const safetyHtml = ctx.repoSafetyFields(ctx.state.snap.repos[0]);
  assert.match(safetyHtml, /data-field="tracker"/);
  assert.match(safetyHtml, /data-field="tracker_url"/);
  assert.match(safetyHtml, /data-field="tracker_project"/);

  // 2. Clicking data-sync-tracker posts to /api/sync/tracker
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, fetched: 2, new: 1, updated: 1 };
  };
  ctx.load = async () => {};
  const syncTrackerBtn = makeMockEl({
    closest: (sel) => (sel === "[data-sync-tracker]" ? syncTrackerBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: syncTrackerBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/sync/tracker", {}]);

  // 3. Settings -> Maintenance renders External .stead/ Mounts card & unmount posts to /api/context/unmount
  ctx.state.settingsTab = "maintenance";
  const settingsHtml = ctx.renderSettings();
  assert.match(settingsHtml, /External .*\.stead\/.* Mounts/);
  assert.match(settingsHtml, /repo-peer-app/);
  assert.match(settingsHtml, /data-mount-remove="repo-peer-app"/);
  assert.match(settingsHtml, /id="add-mount"/);

  const uiCalls = [];
  ctx.api = async (url, opts) => {
    uiCalls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    if (url === "/api/context/mounts") return { ok: true, mounts: [] };
    return { ok: true, removed: true };
  };
  const unmountBtn = makeMockEl({
    dataset: { mountRemove: "repo-peer-app" },
    closest: (sel) => (sel === "[data-mount-remove]" ? unmountBtn : null),
  });
  assert.equal(await ctx.handleUiClick({ target: unmountBtn }), true);
  assert.deepEqual(plain(uiCalls[0]), ["/api/context/unmount", { repo: "repo-peer-app" }]);

  // 4. Home timeline & Wiki search render Global (.stead/ mounts) checkbox
  const homeHtml = ctx.renderHome();
  assert.match(homeHtml, /id="timeline-global"/);
});

test("81. Maintenance GC card renders #gc-orphans checkbox and forwards prune_orphans to /api/gc", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "maintenance";
  ctx.state.snap = makeBaseSnap({
    ui_mode: "advanced",
    session_role: "admin",
    shared_server: false,
    factories: [{ name: "feature-builder" }],
  });

  const html = ctx.renderSettings();
  assert.match(html, /id="gc-orphans"/);
  assert.match(html, /Sweep orphaned/);

  const elements = {
    "gc-days": makeMockEl({ value: "30" }),
    "gc-keep": makeMockEl({ value: "20" }),
    "gc-factory": makeMockEl({ value: "" }),
    "gc-orphans": makeMockEl({ checked: false }),
    "gc-result": makeMockEl({ textContent: "" }),
  };
  const origGetById = ctx.document.getElementById.bind(ctx.document);
  ctx.document.getElementById = (id) => elements[id] || origGetById(id);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return {
      ok: true,
      pruned_count: 2,
      orphans_pruned: 2,
      kept_count: 5,
      bytes_reclaimed: 2048,
    };
  };

  const prevBtn = makeMockEl({
    closest: (sel) => (sel === "[data-gc-preview]" ? prevBtn : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: prevBtn }), true);
  assert.deepEqual(plain(calls[0]), [
    "/api/gc",
    {
      older_than_days: 30,
      keep_last: 20,
      factory: "",
      prune_orphans: false,
      dry_run: true,
      confirm: false,
    },
  ]);
  assert.match(elements["gc-result"].textContent, /\[2 orphaned sidecar\(s\)\]/);
});

test("82. Phase 23 Welcome wizard renders 3 steps, demo button, and detected local model presets", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ first_run: true, shared_server: false });
  ctx.state.welcomeProbe = {
    tools: { git: true, gh: true, docker: false },
    local_models: [{ provider: "ollama", label: "Ollama (local)", base_url: "http://127.0.0.1:11434/v1", models: ["llama3.2"] }],
  };

  // Step 1 renders Explore demo workspace & detected environment pills
  const step1 = ctx.renderWelcome();
  assert.match(step1, /id="welcome-demo"/);
  assert.match(step1, /git ready/);
  assert.match(step1, /Ollama \(local\) \(1\)/);

  // Step 2 renders inline repo linking form
  ctx.state.welcomeStep = 2;
  ctx.state.welcomeProject = "My App";
  ctx.state.welcomeRepoId = "repo-my-app";
  const step2 = ctx.renderWelcome();
  assert.match(step2, /id="welcome-link-repo"/);
  assert.match(step2, /Link &amp; detect checks/);

  // Step 3 renders 1-click detected local model preset + skip button
  ctx.state.welcomeStep = 3;
  const step3 = ctx.renderWelcome();
  assert.match(step3, /data-welcome-local-model="llama3\.2"/);
  assert.match(step3, /Skip — open cockpit/);

  // Clicking #welcome-demo calls /api/demo/seed and navigates to Pipeline
  const calls = [];
  let landed = null;
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, demo_mode: true };
  };
  ctx.load = async () => {};
  ctx.go = (v, opts) => { landed = [v, opts]; };
  const demoBtn = makeMockEl({ id: "welcome-demo" });
  assert.equal(await ctx.handleUiClick({ target: demoBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/demo/seed", {}]);
  assert.deepEqual(plain(landed), ["repos", { reposTab: "pipeline" }]);
});

test("83. Phase 23 Demo banner, Getting Started checklist, and Settings workspace default controls", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    first_run: false,
    shared_server: false,
    demo_mode: true,
    onboarding_dismissed: false,
    onboarding_checklist: [
      { id: "workspace", title: "Create workspace", detail: "Ready", done: true, action: "home", optional: false },
      { id: "mcp", title: "Connect your IDE via MCP", detail: "Copy config", done: false, action: "mcp", optional: true },
    ],
    workspace: { root: "/tmp/my-ws", default_root: "", is_default: false },
  });

  const banner = ctx.renderDemoBanner();
  assert.match(banner, /Demo workspace active/);
  assert.match(banner, /data-demo-clear/);

  const card = ctx.renderOnboardingChecklist();
  assert.match(card, /Getting started with Stead/);
  assert.match(card, /1 of 2 complete/);
  assert.match(card, /data-onboarding-dismiss/);

  ctx.state.view = "settings";
  ctx.state.settingsTab = "server";
  const settingsHtml = ctx.renderSettings();
  assert.match(settingsHtml, /id="workspace-settings-card"/);
  assert.match(settingsHtml, /data-workspace-default="set"/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true };
  };
  ctx.load = async () => {};

  const dismissBtn = makeMockEl({ matchSelectors: ["[data-onboarding-dismiss]"] });
  assert.equal(await ctx.handleUiClick({ target: dismissBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/settings/onboarding", { dismissed: true }]);

  const wsBtn = makeMockEl({ dataset: { workspaceDefault: "set" }, matchSelectors: ["[data-workspace-default]"] });
  assert.equal(await ctx.handleUiClick({ target: wsBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/workspace/default", { action: "set" }]);
});

test("84. Phase 24 executor presets and AGENTS.md / SKILL.md export controls", async () => {
  const ctx = loadCockpit();
  const safetyHtml = ctx.repoSafetyFields({ id: "r-1", executor: "claude-code" });
  assert.match(safetyHtml, /claude-code/);
  assert.match(safetyHtml, /codex/);
  assert.match(safetyHtml, /gemini-cli/);

  ctx.state.view = "settings";
  ctx.state.settingsTab = "server";
  ctx.state.snap = makeBaseSnap({ shared_server: false });
  const html = ctx.renderSettings();
  assert.match(html, /data-mcp-export="agents"/);
  assert.match(html, /data-mcp-export="skill"/);
  assert.match(html, /POST \/mcp/);

  const calls = [];
  ctx.api = async (url) => {
    calls.push(url);
    return { kind: "agents", filename: "AGENTS.md", content: "# AGENTS.md" };
  };
  ctx.render = () => {};
  const btn = makeMockEl({ dataset: { mcpExport: "agents" }, matchSelectors: ["[data-mcp-export]"] });
  assert.equal(await ctx.handleUiClick({ target: btn }), true);
  assert.equal(calls[0], "/api/mcp/export?kind=agents");
  assert.equal(ctx.state.mcpExport.filename, "AGENTS.md");
});

test("85. Phase 25 Diff Explorer supports side-by-side toggle, offline syntax highlighting, and Viewed checkboxes", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ shared_server: false });
  const el = makeMockEl({});
  const diffData = {
    branch: "feat/demo",
    base: "main",
    stat: "1 file changed",
    diff: "diff --git a/ctx/app.py b/ctx/app.py\n--- a/ctx/app.py\n+++ b/ctx/app.py\n@@ -1,2 +1,2 @@\n-def old(): return 1\n+def new(): return 2\n",
  };

  ctx.renderDiffPanel(el, diffData, "c-1");
  assert.match(el.innerHTML, /data-diff-layout="split"/);
  assert.match(el.innerHTML, /data-diff-viewed="ctx\/app\.py"/);
  assert.match(el.innerHTML, /0\/1 viewed/);

  // Switch to side-by-side mode
  ctx.state.diffLayout = "split";
  ctx.renderDiffPanel(el, diffData, "c-1");
  assert.match(el.innerHTML, /class="diff-split"/);
  assert.match(el.innerHTML, /syn-kw/);
  assert.match(el.innerHTML, /data-diff-layout="unified"/);

  // Mark file viewed
  ctx.state.diffViewed.add("ctx/app.py");
  ctx.renderDiffPanel(el, diffData, "c-1");
  assert.match(el.innerHTML, /1\/1 viewed/);
});

test("86. Phase 25 renders SVG depends_on DAG, Trust telemetry strip, and IDE deep-links", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    spend: { today_usd: 0.42 },
    factory: { max_spend_per_day_usd: 5.0 },
    counts: { attention: 2 },
    repos: [{ id: "r-1", title: "My Repo", kind: "own", code_path: "/tmp/my-repo" }],
    pipeline: [
      { id: "c-1", act_id: "c-1", title: "Slice 1", repo: "r-1", stage: "merged", depends_on: [] },
      { id: "c-2", act_id: "c-2", title: "Slice 2", repo: "r-1", stage: "drafted", depends_on: ["c-1"] },
    ],
  });

  const strip = ctx.renderTrustStrip();
  assert.match(strip, /\$0\.42 \/ \$5\.00 today/);
  assert.match(strip, /Local-only/);

  const dag = ctx.renderPipelineDag(ctx.state.snap.pipeline);
  assert.match(dag, /id="pipeline-dag"/);
  assert.match(dag, /<svg /);
  assert.match(dag, /Slice 2/);

  ctx.state.reposTab = "repos";
  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /vscode:\/\/file\/%2Ftmp%2Fmy-repo|vscode:\/\/file\/\/tmp\/my-repo/);
  assert.match(reposHtml, /cursor:\/\/file\//);
});

test("87. Phase 26 renders Obsidian [[wikilinks]], Semantic Search card, and allow_tracker_comment", async () => {
  const ctx = loadCockpit();
  const md = ctx.renderMarkdown("Read [[ADR-001|Rate Limiting]] and [[acme-glossary]].");
  assert.match(md, /data-wikilink="ADR-001"/);
  assert.match(md, />Rate Limiting<\/button>/);
  assert.match(md, /data-wikilink="acme-glossary"/);

  const safetyHtml = ctx.repoSafetyFields({ id: "r-1", tracker: "linear", allow_tracker_comment: true });
  assert.match(safetyHtml, /data-field="allow_tracker_comment"/);

  ctx.state.view = "settings";
  ctx.state.settingsTab = "maintenance";
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    embeddings: { enabled: true, provider: "ollama", model: "nomic-embed-text", indexed_count: 12 },
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="embeddings-settings-card"/);
  assert.match(html, /12 object\(s\) indexed/);
  assert.match(html, /data-embeddings-index/);
});

test("88. Phase 27 code-block copy button, clickable #tag filter in Library, and CI & Git Hooks card", async () => {
  const ctx = loadCockpit();
  const md = ctx.renderMarkdown("```python\nprint('hi')\n```");
  assert.match(md, /code-copy-btn/);
  assert.match(md, /data-copy=/);

  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    documents: [
      { id: "d-1", title: "Auth ADR", project: "", updated: "2026-12-03", tags: ["decision", "auth"] },
      { id: "d-2", title: "UI Notes", project: "", updated: "2026-12-03", tags: ["design"] },
    ],
    meetings: [],
    repos: [{ id: "r-1", title: "My App", code_path: "/tmp/my-app" }],
    workspace: { root: "/tmp/ws", default_root: "/tmp/ws", is_default: true, recent_roots: ["/tmp/ws", "/tmp/other"] },
  });

  const libAll = ctx.renderLibrary();
  assert.match(libAll, /data-tag-filter="auth"/);
  assert.match(libAll, /Auth ADR/);
  assert.match(libAll, /UI Notes/);

  ctx.state.activeTag = "auth";
  const libFiltered = ctx.renderLibrary();
  assert.match(libFiltered, /id="active-tag-bar"/);
  assert.match(libFiltered, /Auth ADR/);
  assert.doesNotMatch(libFiltered, /UI Notes/);

  ctx.state.view = "settings";
  ctx.state.settingsTab = "maintenance";
  const maintHtml = ctx.renderSettings();
  assert.match(maintHtml, /id="ci-hooks-card"/);
  assert.match(maintHtml, /data-hooks-preview="github_action"/);
  assert.match(maintHtml, /data-hooks-install/);

  ctx.state.settingsTab = "server";
  const srvHtml = ctx.renderSettings();
  assert.match(srvHtml, /Recent workspaces:/);
  assert.match(srvHtml, /\/tmp\/other/);
});

test("89. Phase 27 Reader exposes Copy .md, Download .md, Print/PDF, and Split editor tab", () => {
  const panel = makeMockEl({});
  const ctx = loadCockpit({ elements: { reader: panel } });
  ctx.state.snap = makeBaseSnap({ shared_server: false });
  ctx.state.readerMode = "read";
  ctx.state.readerObj = { type: "document", id: "d-1", data: { id: "d-1", title: "Spec", body: "# Hello\n" } };
  ctx.renderReaderObject();
  assert.match(panel.innerHTML, /data-download-md="d-1\.md"/);
  assert.match(panel.innerHTML, /data-print-page/);
  assert.match(panel.innerHTML, /Copy \.md/);

  ctx.state.readerMode = "edit";
  ctx.renderReaderObject();
  assert.match(panel.innerHTML, /data-reader-tab="split"/);
  assert.match(panel.innerHTML, /data-editor-panes/);
});

test("90. Phase 28D Unified syntax highlighting, Split inline annotations, and intra-line diff-word marks", () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", status: "active", code_path: "/tmp/my-repo" }],
  });
  const el = makeMockEl({});
  const diffData = {
    branch: "stead/feat-28d",
    base: "main",
    stat: "ctx/app.py | 2 +-",
    diff: [
      "diff --git a/ctx/app.py b/ctx/app.py",
      "--- a/ctx/app.py",
      "+++ b/ctx/app.py",
      "@@ -1,3 +1,3 @@",
      " import os",
      "-def old_fn(): return 1",
      "+def new_fn(): return 2",
      " x = 'ok'",
    ].join("\n") + "\n",
  };

  // Unified mode highlights code tokens while keeping leading +/-/space sign
  ctx.state.diffLayout = "unified";
  ctx.renderDiffPanel(el, diffData, "contribution-org-stead-issue-1");
  assert.match(el.innerHTML, /class="diff-line diff-add"[^>]*>.*\+<span class="syn-kw">def<\/span>/);
  assert.match(el.innerHTML, /class="diff-line diff-del"[^>]*>.*-<span class="syn-kw">def<\/span>/);
  assert.match(el.innerHTML, /class="diff-line diff-ctx"[^>]*>.* <span class="syn-kw">import<\/span>/);
  assert.match(el.innerHTML, /<span class="syn-str">&#39;ok&#39;<\/span>/);

  // Diff file headers include vscode://, cursor://, and zed:// deep-links in local mode
  assert.match(el.innerHTML, /href="vscode:\/\/file\/\/tmp\/my-repo\/ctx\/app\.py"/);
  assert.match(el.innerHTML, /href="cursor:\/\/file\/\/tmp\/my-repo\/ctx\/app\.py"/);
  assert.match(el.innerHTML, /href="zed:\/\/file\/\/tmp\/my-repo\/ctx\/app\.py"/);

  // Split mode renders inline + annotation triggers on added and context right-hand cells AND <mark class="diff-word">
  ctx.state.diffLayout = "split";
  ctx.renderDiffPanel(el, diffData, "contribution-org-stead-issue-1");
  assert.match(el.innerHTML, /class="diff-split"/);
  assert.match(el.innerHTML, /<mark class="diff-word">old_fn<\/mark>/);
  assert.match(el.innerHTML, /<mark class="diff-word">new_fn<\/mark>/);
  assert.match(el.innerHTML, /<mark class="diff-word"><span class="syn-num">1<\/span><\/mark>/);
  assert.match(el.innerHTML, /<mark class="diff-word"><span class="syn-num">2<\/span><\/mark>/);
  assert.match(el.innerHTML, /data-add-diff-note="contribution-org-stead-issue-1" data-path="ctx\/app\.py" data-line="1"/);
  assert.match(el.innerHTML, /data-add-diff-note="contribution-org-stead-issue-1" data-path="ctx\/app\.py" data-line="2"/);
  assert.match(el.innerHTML, /data-add-diff-note="contribution-org-stead-issue-1" data-path="ctx\/app\.py" data-line="3"/);

  // Shared server hides IDE deep-links and inline annotation triggers
  ctx.state.snap = makeBaseSnap({
    shared_server: true,
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", status: "active", code_path: "/tmp/my-repo" }],
  });
  ctx.renderDiffPanel(el, diffData, "contribution-org-stead-issue-1");
  assert.doesNotMatch(el.innerHTML, /zed:\/\/file\//);
  assert.doesNotMatch(el.innerHTML, /data-add-diff-note=/);
});

test("91. Phase 28D repo cards include zed:// link and Settings schedules support macOS/Linux install & uninstall", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    schedule: { platform: "darwin" },
    repos: [{ id: "r-1", title: "My Repo", kind: "own", code_path: "/tmp/my-repo" }],
  });

  // Repo card includes zed:// deep-link
  ctx.state.reposTab = "repos";
  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /href="zed:\/\/file\/\/tmp\/my-repo"/);

  // Settings -> Factory & Schedules enables macOS install + Uninstall schedule buttons
  ctx.state.settingsTab = "factory";
  const macHtml = ctx.renderSettings();
  assert.match(macHtml, /data-schedule="install" >Install on macOS</);
  assert.match(macHtml, /data-schedule="uninstall" >Uninstall schedule</);
  assert.match(macHtml, /data-monitor="install" >Install on macOS</);
  assert.match(macHtml, /data-monitor="uninstall" >Uninstall schedule</);

  // Linux is also enabled
  ctx.state.snap = makeBaseSnap({ shared_server: false, schedule: { platform: "linux" } });
  const linuxHtml = ctx.renderSettings();
  assert.match(linuxHtml, /data-schedule="install" >Install on Linux</);

  // Clicking uninstall buttons posts {action: "uninstall", job: ...} to /api/schedule
  const calls = [];
  ctx.confirmDialog = async () => true;
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, removed: [] };
  };
  const uninstWeekly = makeMockEl({
    dataset: { schedule: "uninstall" },
    matchSelectors: ["[data-schedule]"],
  });
  assert.equal(await ctx.handleUiClick({ target: uninstWeekly }), true);
  assert.deepEqual(plain(calls[0]), ["/api/schedule", { action: "uninstall", job: "weekly" }]);

  const uninstMonitor = makeMockEl({
    dataset: { monitor: "uninstall" },
    matchSelectors: ["[data-monitor]"],
  });
  assert.equal(await ctx.handleUiClick({ target: uninstMonitor }), true);
  assert.deepEqual(plain(calls[1]), ["/api/schedule", { action: "uninstall", job: "monitor" }]);
});

test("92. Phase 32 topological Bézier SVG Pipeline DAG and clickable node groups", () => {
  const ctx = loadCockpit();
  const html = ctx.renderPipelineDag([
    { id: "c-root", act_id: "c-root", title: "Base slice", stage: "merged", depends_on: [] },
    { id: "c-a", act_id: "c-a", title: "Branch A", stage: "drafted", depends_on: ["c-root"] },
    { id: "c-b", act_id: "c-b", title: "Branch B", stage: "drafted", depends_on: ["c-root"] },
    { id: "c-join", act_id: "c-join", title: "Fan-in join", stage: "drafted", depends_on: ["c-a", "c-b"] },
  ]);
  assert.match(html, /id="pipeline-dag"/);
  assert.match(html, /3 ranks/);
  assert.match(html, /<path d="M \d+ \d+ C /);
  assert.match(html, /data-toggle-contrib="c-root"/);
  assert.match(html, /data-toggle-contrib="c-join"/);

  // Verify rank 0 < rank 1 < rank 2 x positions left-to-right
  const xOf = (id) => {
    const m = html.match(new RegExp(`data-toggle-contrib="${id}"[^>]*><rect x="(\\d+)"`));
    assert.ok(m, `missing node rect for ${id}`);
    return Number(m[1]);
  };
  assert.ok(xOf("c-root") < xOf("c-a"));
  assert.equal(xOf("c-a"), xOf("c-b"));
  assert.ok(xOf("c-a") < xOf("c-join"));
});

test("93. Phase 32 SVG Knowledge Graph, .vtt/.srt inbox accept, devcontainer choice, and ACP/Bench/Integrations", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ shared_server: false });

  // Inbox accepts .vtt and .srt transcripts
  const inboxHtml = ctx.renderInbox();
  assert.match(inboxHtml, /accept="\.eml,\.ics,\.md,\.txt,\.vtt,\.srt"/);

  // Repo safety fields include devcontainer isolation
  const safetyHtml = ctx.repoSafetyFields({ id: "r-1", checks_isolation: "devcontainer" });
  assert.match(safetyHtml, /<option selected>devcontainer<\/option>/);

  // Reader Related graph renders interactive SVG Knowledge Graph alongside relation list
  const kgSvg = ctx.renderKnowledgeGraphSvg({
    root_id: "doc-1",
    cross_repo: true,
    nodes: [
      { id: "doc-1", title: "Root ADR", type: "document", depth: 0 },
      { id: "task-1", title: "Impl Task", type: "task", depth: 1 },
      { id: "proj-1", title: "Core Project", type: "project", depth: 2 },
    ],
    edges: [
      { src: "doc-1", dst: "task-1", rel_type: "mentions" },
      { src: "task-1", dst: "proj-1", rel_type: "project" },
    ],
  }, "doc-1");
  assert.match(kgSvg, /<svg class="kg-svg"/);
  assert.match(kgSvg, /data-open="task-1" data-type="task"/);
  assert.match(kgSvg, /data-open="proj-1" data-type="project"/);

  // Settings Server tab exposes ACP check, Context Bench, Desktop Integrations, and multi-target exports
  ctx.state.view = "settings";
  ctx.state.settingsTab = "server";
  const settingsHtml = ctx.renderSettings();
  assert.match(settingsHtml, /data-acp-check/);
  assert.match(settingsHtml, /data-context-bench/);
  assert.match(settingsHtml, /data-load-integrations/);
  assert.match(settingsHtml, /data-mcp-export="claude"/);
  assert.match(settingsHtml, /data-mcp-export="all"/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.method || "GET"]);
    if (url === "/api/acp/check") return { ok: true, protocol_version: "1", notification_count: 1 };
    if (url === "/api/context/bench") return { ok: true, passed_count: 1, total: 1, recall: 1.0, leak_free: true };
    if (url.startsWith("/api/integrations")) return { ok: true, raycast_capture: "#!/bin/sh", raycast_search: "#!/bin/sh", bookmarklet: "javascript:void(0)" };
    if (url.startsWith("/api/mcp/export")) return { ok: true, target: "claude", filename: "CLAUDE.md", content: "# CLAUDE" };
    return { ok: true };
  };
  ctx.render = () => {};

  const acpBtn = makeMockEl({ matchSelectors: ["[data-acp-check]"] });
  assert.equal(await ctx.handleUiClick({ target: acpBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/acp/check", "POST"]);

  const benchBtn = makeMockEl({ matchSelectors: ["[data-context-bench]"] });
  assert.equal(await ctx.handleUiClick({ target: benchBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/context/bench", "GET"]);

  const intBtn = makeMockEl({ matchSelectors: ["[data-load-integrations]"] });
  assert.equal(await ctx.handleUiClick({ target: intBtn }), true);
  assert.match(calls[2][0], /^\/api\/integrations\?origin=/);

  const claudeBtn = makeMockEl({ dataset: { mcpExport: "claude" }, matchSelectors: ["[data-mcp-export]"] });
  assert.equal(await ctx.handleUiClick({ target: claudeBtn }), true);
  assert.equal(calls[3][0], "/api/mcp/export?target=claude");
});

// =========================================================================
// Phase 33B: Cockpit Frontend Parity (9 Controls & Handlers)
// =========================================================================

test("94. Phase 33B Embeddings card exposes fastembed, key_env, and force re-index", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "maintenance";
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    embeddings: {
      enabled: true,
      provider: "fastembed",
      model: "BAAI/bge-small-en-v1.5",
      base_url: "",
      key_env: "OPENAI_API_KEY",
      indexed_count: 7,
    },
  });
  const html = ctx.renderSettings();
  assert.match(html, /<option value="fastembed" selected>fastembed<\/option>/);
  assert.match(html, /name="key_env"[^>]*value="OPENAI_API_KEY"/);
  assert.match(html, /id="embeddings-force"/);
  assert.match(html, /Force re-index/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, indexed: 7, skipped: 0 };
  };
  ctx.load = async () => {};

  const embForm = makeMockEl({
    id: "embeddings-config-form",
    _entries: { provider: "fastembed", model: "BAAI/bge-small-en-v1.5", base_url: "", key_env: "CUSTOM_EMB_KEY" },
    children: { 'input[name="enabled"]': { checked: true } },
  });
  await ctx.handleSubmit({ target: embForm, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), [
    "/api/embeddings/config",
    { enabled: true, provider: "fastembed", model: "BAAI/bge-small-en-v1.5", base_url: "", key_env: "CUSTOM_EMB_KEY" },
  ]);

  const forceBox = makeMockEl({ id: "embeddings-force", checked: true });
  ctx._byId.set("embeddings-force", forceBox);
  const idxBtn = makeMockEl({ matchSelectors: ["[data-embeddings-index]"] });
  assert.equal(await ctx.handleUiClick({ target: idxBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/embeddings/index", { force: true }]);
});

test("95. Phase 33B Backup & Restore card forwards encryption options and confirmation-gated restore", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "maintenance";
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    backups: [
      { path: "private/backups/stead-2026.zip.enc", name: "stead-2026.zip.enc" },
      "private/backups/stead-plain.zip",
    ],
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="backup-encrypt"/);
  assert.match(html, /id="backup-include-config"/);
  assert.match(html, /id="backup-passphrase-env"/);
  assert.match(html, /id="restore-backup-form"/);
  assert.match(html, /private\/backups\/stead-2026\.zip\.enc/);
  assert.match(html, /private\/backups\/stead-plain\.zip/);

  // Shared server disables restore form controls
  ctx.state.snap = makeBaseSnap({ shared_server: true, backups: ["b1.zip"] });
  const sharedHtml = ctx.renderSettings();
  assert.match(sharedHtml, /id="restore-backup-form"[\s\S]*disabled/);

  // Viewer role disables restore form controls
  ctx.state.snap = makeBaseSnap({ shared_server: false, session_role: "viewer", backups: ["b1.zip"] });
  const viewerHtml = ctx.renderSettings();
  assert.match(viewerHtml, /id="restore-backup-form"[\s\S]*disabled/);

  // Trigger backup create with encryption + include stead.json
  ctx.state.snap = makeBaseSnap({ shared_server: false });
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    if (url === "/api/backup") return { ok: true, path: "private/backups/out.zip.enc", file_count: 5, bytes: 2048 };
    if (url === "/api/restore") return { ok: true, restored_count: 5, archive: "private/backups/out.zip.enc" };
    return { ok: true };
  };
  ctx.load = async () => {};

  const outEl = makeMockEl({ id: "backup-result" });
  ctx._byId.set("backup-private", makeMockEl({ id: "backup-private", checked: true }));
  ctx._byId.set("backup-encrypt", makeMockEl({ id: "backup-encrypt", checked: true }));
  ctx._byId.set("backup-include-config", makeMockEl({ id: "backup-include-config", checked: true }));
  ctx._byId.set("backup-passphrase-env", makeMockEl({ id: "backup-passphrase-env", value: "MY_BACKUP_KEY" }));
  ctx._byId.set("backup-result", outEl);

  const backupBtn = makeMockEl({ matchSelectors: ["[data-backup-create]"] });
  assert.equal(await ctx.handlePipelineClick({ target: backupBtn }), true);
  assert.deepEqual(plain(calls[0]), [
    "/api/backup",
    { include_private: true, encrypt: true, passphrase_env: "MY_BACKUP_KEY", include_private_config: true },
  ]);
  assert.match(outEl.textContent, /out\.zip\.enc/);

  // Restore cancelled on confirmDialog -> false
  let confirmCalls = 0;
  ctx.confirmDialog = async () => { confirmCalls += 1; return false; };
  const restoreForm = makeMockEl({
    id: "restore-backup-form",
    _entries: { archive: "private/backups/out.zip.enc", passphrase_env: "MY_BACKUP_KEY" },
    children: {
      'input[name="force"]': { checked: true },
      'input[name="include_private_config"]': { checked: true },
    },
  });
  await ctx.handleSubmit({ target: restoreForm, preventDefault() {} });
  assert.equal(confirmCalls, 1);
  assert.equal(calls.length, 1);

  // Restore confirmed -> POST /api/restore
  ctx.confirmDialog = async () => true;
  await ctx.handleSubmit({ target: restoreForm, preventDefault() {} });
  assert.deepEqual(plain(calls[1]), [
    "/api/restore",
    {
      archive: "private/backups/out.zip.enc",
      passphrase_env: "MY_BACKUP_KEY",
      force: true,
      include_private_config: true,
      confirm: true,
    },
  ]);
});

test("96. Phase 33B OpenTelemetry card renders in Models tab and submits to /api/otel/config", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "models";
  ctx.state.snap = makeBaseSnap({
    otel: {
      enabled: true,
      endpoint: "https://otel.example.com/v1/traces",
      service_name: "stead-prod",
      headers_env: "STEAD_OTEL_HEADERS",
      include_prompts: true,
    },
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="otel-settings-card"/);
  assert.match(html, /id="otel-config-form"/);
  assert.match(html, /https:\/\/otel\.example\.com\/v1\/traces/);
  assert.match(html, /value="stead-prod"/);
  assert.match(html, /STEAD_OTEL_HEADERS/);
  assert.doesNotMatch(html, /http:\/\//);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true };
  };
  ctx.load = async () => {};
  let lastToast = "";
  ctx.toast = (msg) => { lastToast = msg; };

  const form = makeMockEl({
    id: "otel-config-form",
    _entries: {
      endpoint: "https://collector.internal/v1/traces",
      service_name: "stead-ci",
      headers_env: "OTEL_HDRS",
    },
    children: {
      'input[name="enabled"]': { checked: true },
      'input[name="include_prompts"]': { checked: false },
    },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), [
    "/api/otel/config",
    {
      enabled: true,
      endpoint: "https://collector.internal/v1/traces",
      service_name: "stead-ci",
      headers_env: "OTEL_HDRS",
      include_prompts: false,
    },
  ]);
  assert.equal(lastToast, "Saved OpenTelemetry settings");
});

test("97. Phase 33B repoSafetyFields exposes all 10 new repo configuration fields with proper defaults", () => {
  const ctx = loadCockpit();
  const defHtml = ctx.repoSafetyFields({ id: "r-1" });
  for (const key of [
    "forge",
    "devcontainer_path",
    "lsp_enabled",
    "lsp_command",
    "allow_tracker_transition",
    "tracker_in_progress_state",
    "tracker_done_state",
    "auto_publish",
    "require_tests",
    "slop_gate",
  ]) {
    assert.match(defHtml, new RegExp(`data-field="${key}"`), `missing field ${key}`);
  }
  assert.match(defHtml, /<option selected>github<\/option><option>gitlab<\/option><option>forgejo<\/option><option>local<\/option>/);
  // require_tests and slop_gate default to checked ("on") when undefined
  assert.match(defHtml, /type="checkbox" switch[^>]*data-field="require_tests" checked/);
  assert.match(defHtml, /type="checkbox" switch[^>]*data-field="slop_gate" checked/);
  // Explicit false leaves them unchecked; explicit true checks lsp_enabled
  const offHtml = ctx.repoSafetyFields({ id: "r-2", forge: "gitlab", require_tests: false, slop_gate: false, lsp_enabled: true });
  assert.match(offHtml, /data-field="forge">.*<option selected>gitlab<\/option>/);
  assert.match(offHtml, /type="checkbox" switch[^>]*data-field="require_tests">/);
  assert.doesNotMatch(offHtml, /data-field="require_tests" checked/);
  assert.match(offHtml, /type="checkbox" switch[^>]*data-field="slop_gate">/);
  assert.doesNotMatch(offHtml, /data-field="slop_gate" checked/);
  assert.match(offHtml, /type="checkbox" switch[^>]*data-field="lsp_enabled" checked/);
});

test("98. Phase 33B Stacked PRs (/api/stack) buttons, inline summary, and DAG/Stack spec split", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", status: "active", code_path: "/tmp/stead" }],
  });

  // contributionDetail exposes data-split-dag and data-split-stack beside data-spec-split
  const detailHtml = ctx.contributionDetail({
    id: "c-big",
    body: "# Big spec\n",
    meta: { kind: "issue", repo: "repo-org-stead" },
    flow: { stage: "drafted", act_id: "c-big", actions: [] },
  }, "Big spec", "c-big");
  assert.match(detailHtml, /data-split-dag/);
  assert.match(detailHtml, /data-split-stack/);

  // Clicking data-spec-split inside .contrib-detail forwards dag and stack booleans
  const calls = [];
  ctx.promptDialog = async () => "4";
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    if (url === "/api/spec/split") return { ok: true, slices: [{ id: "s1" }, { id: "s2" }] };
    if (url === "/api/stack") {
      const b = JSON.parse(opts.body);
      if (b.action === "status") {
        return { ok: true, count: 2, chains: [[{ id: "s1", branch: "stead/s1", effective_base: "main" }, { id: "s2", branch: "stead/s2", effective_base: "stead/s1" }]] };
      }
      return { ok: true, rebased: [{ id: "s2", branch: "stead/s2" }], up_to_date: [], conflicts: [], skipped: [] };
    }
    return { ok: true };
  };
  ctx.load = async () => {};
  ctx.render = () => {};

  const detailEl = makeMockEl({
    children: {
      "[data-split-dag]": { checked: true },
      "[data-split-stack]": { checked: true },
    },
  });
  const splitBtn = makeMockEl({
    dataset: { specSplit: "c-big", title: "Big spec" },
    closest: (sel) => (sel === "[data-spec-split]" ? splitBtn : sel === ".contrib-detail" ? detailEl : null),
  });
  assert.equal(await ctx.handlePipelineClick({ target: splitBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/spec/split", { contribution: "c-big", max_slices: 4, dag: true, stack: true }]);

  // Repo card shows Stack status & Restack when code_path set & local mode
  ctx.state.reposTab = "repos";
  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /data-stack-status="repo-org-stead"/);
  assert.match(reposHtml, /data-stack-restack="repo-org-stead"/);

  const statusBtn = makeMockEl({ dataset: { stackStatus: "repo-org-stead" }, matchSelectors: ["[data-stack-status]"] });
  assert.equal(await ctx.handlePipelineClick({ target: statusBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/stack", { action: "status", repo: "repo-org-stead" }]);
  const withStatusHtml = ctx.renderRepos();
  assert.match(withStatusHtml, /data-stack-summary/);
  assert.match(withStatusHtml, /2 slice\(s\) in 1 chain\(s\)/);

  ctx.confirmDialog = async () => true;
  const restackBtn = makeMockEl({ dataset: { stackRestack: "repo-org-stead" }, matchSelectors: ["[data-stack-restack]"] });
  assert.equal(await ctx.handlePipelineClick({ target: restackBtn }), true);
  assert.deepEqual(plain(calls[2]), ["/api/stack", { action: "restack", repo: "repo-org-stead" }]);
  const withRestackHtml = ctx.renderRepos();
  assert.match(withRestackHtml, /1 rebased/);
});

test("99. Phase 33B ChatOps card renders status chips and posts to /api/chatops/config", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "factory";
  ctx.state.snap = makeBaseSnap({
    chatops: {
      enabled: true,
      tls_enabled: false,
      slack_configured: true,
      discord_configured: false,
      telegram_configured: true,
      socket_mode_configured: false,
    },
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="chatops-settings-card"/);
  assert.match(html, /id="chatops-config-form"/);
  assert.match(html, /HTTPS required \(inactive on HTTP\)/);
  assert.match(html, /Slack: configured/);
  assert.match(html, /Telegram: configured/);
  assert.match(html, /Socket Mode: not set/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { ok: true };
  };
  ctx.load = async () => {};

  const form = makeMockEl({
    id: "chatops-config-form",
    children: { 'input[name="enabled"]': { checked: false } },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), ["/api/chatops/config", { enabled: false }]);
});

test("100. Phase 33B Optional Capability Packs & Environment Probe card in Server tab", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "server";
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    optional_packs: {
      rag: { installed: true, fallback: "FastEmbed active" },
      code: { installed: false },
      security: { installed: true },
      live: { installed: false },
    },
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="optional-packs-card"/);
  assert.match(html, /stead\[rag\]/);
  assert.match(html, /stead\[code\]/);
  assert.match(html, /stead\[security\]/);
  assert.match(html, /stead\[live\]/);
  assert.match(html, />active</);
  assert.match(html, />stdlib fallback</);
  assert.match(html, /data-run-probe/);

  const calls = [];
  ctx.api = async (url) => {
    calls.push(url);
    return {
      tools: { git: true, gh: true, docker: false },
      local_models: [{ provider: "ollama", label: "Ollama", models: ["llama3.2", "nomic-embed-text"] }],
    };
  };
  ctx.render = () => {};

  const probeBtn = makeMockEl({ matchSelectors: ["[data-run-probe]"] });
  assert.equal(await ctx.handleUiClick({ target: probeBtn }), true);
  assert.equal(calls[0], "/api/onboard/probe");
  const afterHtml = ctx.renderSettings();
  assert.match(afterHtml, /id="probe-result"/);
  assert.match(afterHtml, /git: ready/);
  assert.match(afterHtml, /Ollama: llama3\.2, nomic-embed-text/);
});

test("101. Phase 33B Agent Exports write-to-repo and drift check controls in Server tab", async () => {
  const ctx = loadCockpit();
  ctx.state.view = "settings";
  ctx.state.settingsTab = "server";
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", code_path: "/tmp/stead" }],
  });
  const html = ctx.renderSettings();
  assert.match(html, /id="mcp-export-repo"/);
  assert.match(html, /id="mcp-export-target"/);
  assert.match(html, /data-mcp-export-write/);
  assert.match(html, /data-mcp-export-drift/);
  assert.match(html, /id="mcp-export-drift-result"/);

  const calls = [];
  ctx.api = async (url, opts) => {
    const body = JSON.parse(opts.body);
    calls.push([url, body]);
    if (body.action === "write") return { ok: true, written: ["AGENTS.md", "CLAUDE.md"] };
    return { ok: true, drifted: ["AGENTS.md"], missing: [], in_sync: ["CLAUDE.md"] };
  };
  ctx.render = () => {};

  const driftOut = makeMockEl({ id: "mcp-export-drift-result" });
  ctx._byId.set("mcp-export-repo", makeMockEl({ id: "mcp-export-repo", value: "repo-org-stead" }));
  ctx._byId.set("mcp-export-target", makeMockEl({ id: "mcp-export-target", value: "all" }));
  ctx._byId.set("mcp-export-drift-result", driftOut);

  const writeBtn = makeMockEl({ matchSelectors: ["[data-mcp-export-write]"] });
  assert.equal(await ctx.handleUiClick({ target: writeBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/mcp/export", { repo: "repo-org-stead", target: "all", action: "write" }]);
  assert.match(driftOut.textContent, /Wrote 2 export file\(s\)/);

  const driftBtn = makeMockEl({ matchSelectors: ["[data-mcp-export-drift]"] });
  assert.equal(await ctx.handleUiClick({ target: driftBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/mcp/export", { repo: "repo-org-stead", target: "all", action: "check_drift" }]);
  assert.match(driftOut.textContent, /1 drifted \(AGENTS\.md\)/);
});

test("102. Phase 33B SARIF 2.1.0 export (Doctor, Anti-Slop, Test Quality) and Repo Diff Slop check", async () => {
  const copied = [];
  const ctx = loadCockpit({
    globals: {
      navigator: { clipboard: { writeText: async (txt) => { copied.push(txt); } } },
    },
  });
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    repos: [{ id: "repo-org-stead", title: "stead", kind: "own", code_path: "/tmp/stead" }],
  });

  // Maintenance tab renders doctor SARIF + slop repo/diff/staged/SARIF controls
  ctx.state.view = "settings";
  ctx.state.settingsTab = "maintenance";
  const maintHtml = ctx.renderSettings();
  assert.match(maintHtml, /data-doctor-sarif/);
  assert.match(maintHtml, /id="slop-check-repo"/);
  assert.match(maintHtml, /id="slop-check-diff"/);
  assert.match(maintHtml, /id="slop-check-staged"/);
  assert.match(maintHtml, /data-slop-sarif/);

  // contributionDetail renders test-quality SARIF button
  const detailHtml = ctx.contributionDetail({
    id: "c-1",
    body: "# Spec",
    meta: { kind: "issue", repo: "repo-org-stead" },
    flow: { stage: "built", act_id: "c-1", actions: [] },
  }, "Spec", "c-1");
  assert.match(detailHtml, /data-test-quality-sarif="c-1"/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, sarif: { version: "2.1.0", runs: [{ tool: { driver: { name: "stead" } } }] }, findings: [] };
  };
  ctx.render = () => {};

  // 1. Doctor SARIF with drift checked
  ctx._byId.set("doctor-drift", makeMockEl({ id: "doctor-drift", checked: true }));
  const docSarifBtn = makeMockEl({ matchSelectors: ["[data-doctor-sarif]"] });
  assert.equal(await ctx.handleUiClick({ target: docSarifBtn }), true);
  assert.equal(calls[0][0], "/api/doctor?format=sarif&drift=1");
  assert.equal(ctx.state.lastSarif.version, "2.1.0");
  assert.match(copied[0], /"version": "2\.1\.0"/);

  // 2. Repo diff slop check & SARIF
  ctx._byId.set("slop-check-contribution", makeMockEl({ value: "" }));
  ctx._byId.set("slop-check-repo", makeMockEl({ value: "repo-org-stead" }));
  ctx._byId.set("slop-check-diff", makeMockEl({ value: "HEAD~1..HEAD" }));
  ctx._byId.set("slop-check-staged", makeMockEl({ checked: true }));

  const slopChkBtn = makeMockEl({ matchSelectors: ["[data-slop-check]"] });
  assert.equal(await ctx.handleUiClick({ target: slopChkBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/slop/check", { repo: "repo-org-stead", diff: "HEAD~1..HEAD", staged: true }]);

  const slopSarifBtn = makeMockEl({ matchSelectors: ["[data-slop-sarif]"] });
  assert.equal(await ctx.handleUiClick({ target: slopSarifBtn }), true);
  assert.deepEqual(plain(calls[2]), ["/api/slop/check", { repo: "repo-org-stead", diff: "HEAD~1..HEAD", staged: true, format: "sarif" }]);
  assert.equal(copied.length, 2);

  // 3. Test quality SARIF
  const tqSarifBtn = makeMockEl({ dataset: { testQualitySarif: "c-1" }, matchSelectors: ["[data-test-quality-sarif]"] });
  assert.equal(await ctx.handlePipelineClick({ target: tqSarifBtn }), true);
  assert.deepEqual(plain(calls[3]), ["/api/test-quality", { contribution: "c-1", format: "sarif" }]);
  assert.equal(copied.length, 3);
});

test("103. Phase 34B Welcome Step 1 save_default checkbox, source-checkout warning, and harness env pills", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    first_run: true,
    shared_server: false,
    workspace: { root: "/tmp/my-ws", default_root: "", is_default: false, recent_roots: [], is_source_checkout: false },
  });
  ctx.state.welcomeProbe = {
    tools: { git: true, gh: true, podman: true, docker: false },
    harnesses: [
      { binary: "claude", executor: "claude-code", label: "Claude Code", installed: true },
      { binary: "codex", executor: "codex", label: "Codex CLI", installed: false },
    ],
    local_models: [],
  };

  // Normal folder: save_default checked by default, no source-checkout warning
  const normalHtml = ctx.renderWelcome();
  assert.doesNotMatch(normalHtml, /id="welcome-source-warning"/);
  assert.match(normalHtml, /<input type="checkbox" name="save_default" checked>/);
  assert.match(normalHtml, /podman ready/);
  assert.match(normalHtml, /Claude Code ready/);
  assert.doesNotMatch(normalHtml, /Codex CLI ready/);

  // Source checkout: warning banner shown, save_default unchecked by default
  ctx.state.snap.workspace.is_source_checkout = true;
  const srcHtml = ctx.renderWelcome();
  assert.match(srcHtml, /id="welcome-source-warning"/);
  assert.match(srcHtml, /stead --root ~\/stead-workspace ui/);
  assert.match(srcHtml, /<input type="checkbox" name="save_default">/);

  // Submitting #welcome includes save_default boolean in POST /api/welcome
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, JSON.parse(opts.body)]);
    return { project: "project-app", repo: "repo-app", deployment: "single", saved_default: true };
  };
  ctx.render = () => {};

  const formChecked = makeMockEl({
    id: "welcome",
    _entries: { title: "My App", url: "https://github.com/org/app", deployment: "single" },
    children: { 'input[name="save_default"]': { checked: true } },
  });
  await ctx.handleSubmit({ target: formChecked, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), ["/api/welcome", {
    title: "My App",
    url: "https://github.com/org/app",
    deployment: "single",
    save_default: true,
  }]);
  assert.equal(ctx.state.welcomeStep, 2);

  const formUnchecked = makeMockEl({
    id: "welcome",
    _entries: { title: "Local Test", url: "", deployment: "single" },
    children: { 'input[name="save_default"]': { checked: false } },
  });
  await ctx.handleSubmit({ target: formUnchecked, preventDefault() {} });
  assert.deepEqual(plain(calls[1]), ["/api/welcome", {
    title: "Local Test",
    url: "",
    deployment: "single",
    save_default: false,
  }]);
});

test("104. Phase 34B Welcome Step 2 displays auto-detected remote URL and default branch from POST /api/repo", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({ first_run: true, shared_server: false });
  ctx.state.welcomeStep = 2;
  ctx.state.welcomeProject = "My App";
  ctx.state.welcomeRepoId = "repo-my-app";

  const step2Html = ctx.renderWelcome();
  assert.match(step2Html, /Next: Agent &amp; model setup →/);

  const calls = [];
  ctx.api = async (url, opts) => {
    const body = JSON.parse(opts.body);
    calls.push([url, body]);
    if (url === "/api/repo") {
      return { ok: true, id: body.id, detected_url: "https://github.com/acme/my-app", detected_branch: "main" };
    }
    if (url === "/api/repo/detect-checks") {
      return { ok: true, command: "pytest" };
    }
    return { ok: true };
  };
  ctx.render = () => {};

  const form = makeMockEl({
    id: "welcome-link-repo",
    _entries: { repo_id: "repo-my-app", code_path: "/Users/dev/my-app" },
  });
  await ctx.handleSubmit({ target: form, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), ["/api/repo", { id: "repo-my-app", code_path: "/Users/dev/my-app" }]);
  assert.match(ctx.state.welcomeRepoStatus, /Linked \/Users\/dev\/my-app\./);
  assert.match(ctx.state.welcomeRepoStatus, /Remote: https:\/\/github\.com\/acme\/my-app\./);
  assert.match(ctx.state.welcomeRepoStatus, /Branch: main\./);
  assert.match(ctx.state.welcomeRepoStatus, /Detected checks: pytest/);

  const updatedHtml = ctx.renderWelcome();
  assert.match(updatedHtml, /Remote: https:\/\/github\.com\/acme\/my-app\./);
  assert.match(updatedHtml, /Branch: main\./);
});

test("105. Phase 34B Welcome Step 3 providers, API keys, CLI harness binding, and MCP/ACP config snippets", async () => {
  const copied = [];
  const ctx = loadCockpit({
    globals: {
      navigator: { clipboard: { writeText: async (txt) => { copied.push(txt); } } },
    },
  });
  ctx.state.snap = makeBaseSnap({ first_run: true, shared_server: false, choices: undefined });
  ctx.state.welcomeStep = 3;
  ctx.state.welcomeRepoId = "repo-my-app";
  ctx.state.welcomeProbe = {
    tools: { git: true },
    harnesses: [
      { binary: "claude", executor: "claude-code", label: "Claude Code", installed: true },
      { binary: "gemini", executor: "gemini-cli", label: "Gemini CLI", installed: true },
      { binary: "aider", executor: "aider", label: "Aider", installed: false },
    ],
    local_models: [{ provider: "lmstudio", label: "LM Studio", base_url: "127.0.0.1:1234/v1", models: ["qwen2.5"] }],
  };

  // Fallback 8-item provider list includes gemini and lmstudio; harness & IDE buttons render
  const step3Fallback = ctx.renderWelcome();
  assert.match(step3Fallback, /3\. Connect agent or model/);
  assert.match(step3Fallback, /<h2>Connect an agent or model/);
  assert.match(step3Fallback, /<option value="ollama">ollama \(local\)<\/option>/);
  assert.match(step3Fallback, /<option value="lmstudio">lmstudio \(local\)<\/option>/);
  assert.match(step3Fallback, /<option value="gemini">gemini<\/option>/);
  assert.match(step3Fallback, /name="api_key"/);
  assert.match(step3Fallback, /name="api_key_env"/);
  assert.match(step3Fallback, /id="welcome-harnesses"/);
  assert.match(step3Fallback, /data-welcome-harness="claude-code"/);
  assert.match(step3Fallback, /data-welcome-harness="gemini-cli"/);
  assert.doesNotMatch(step3Fallback, /data-welcome-harness="aider"/);
  assert.match(step3Fallback, /id="welcome-ide-snippets"/);
  assert.match(step3Fallback, /data-welcome-mcp="claude-code"/);
  assert.match(step3Fallback, /data-welcome-mcp="cursor"/);
  assert.match(step3Fallback, /data-welcome-mcp="codex"/);
  assert.match(step3Fallback, /data-welcome-acp="zed"/);

  // Also supports object-shaped state.snap.choices.model_provider from backend snapshot
  ctx.state.snap.choices = {
    model_provider: [
      { id: "gemini", label: "Google Gemini" },
      { id: "lmstudio", label: "LM Studio, this computer" },
    ],
  };
  const step3ObjChoices = ctx.renderWelcome();
  assert.match(step3ObjChoices, /<option value="gemini">Google Gemini<\/option>/);
  assert.match(step3ObjChoices, /<option value="lmstudio">LM Studio, this computer<\/option>/);

  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    if (url === "/api/model/test") return { ok: true, ms: 42 };
    if (url.startsWith("/api/mcp/config")) return { ok: true, client: "cursor", format: "json", snippet: '{"mcpServers":{"stead":{}}}' };
    if (url.startsWith("/api/acp/config")) return { ok: true, client: "zed", format: "json", snippet: '{"agent_servers":{"stead":{}}}' };
    return { ok: true };
  };
  ctx.render = () => {};

  // 1. Submit #welcome-model with api_key and api_key_env
  const modelForm = makeMockEl({
    id: "welcome-model",
    _entries: {
      provider: "gemini",
      name: "gemini-2.5-flash",
      base_url: "",
      api_key: "  sk-test-123  ",
      api_key_env: "  GEMINI_API_KEY ",
    },
  });
  await ctx.handleSubmit({ target: modelForm, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), ["/api/model", {
    provider: "gemini",
    name: "gemini-2.5-flash",
    base_url: "",
    api_key: "sk-test-123",
    api_key_env: "GEMINI_API_KEY",
  }]);
  assert.equal(calls[1][0], "/api/model/test");
  assert.match(ctx.state.welcomeModelStatus, /Connection OK \(42 ms\)\./);

  // 2. Click [data-welcome-harness] binds repo executor
  const harnessBtn = makeMockEl({ dataset: { welcomeHarness: "claude-code" }, matchSelectors: ["[data-welcome-harness]"] });
  assert.equal(await ctx.handleUiClick({ target: harnessBtn }), true);
  assert.deepEqual(plain(calls[2]), ["/api/repo", { id: "repo-my-app", executor: "claude-code" }]);
  assert.match(ctx.state.welcomeModelStatus, /Bound repo-my-app to CLI executor: claude-code\./);

  // 3. Click [data-welcome-mcp] fetches snippet, copies, renders #welcome-agent-snippet
  const mcpBtn = makeMockEl({ dataset: { welcomeMcp: "cursor" }, matchSelectors: ["[data-welcome-mcp]"] });
  assert.equal(await ctx.handleUiClick({ target: mcpBtn }), true);
  assert.equal(calls[3][0], "/api/mcp/config?client=cursor");
  assert.equal(copied[0], '{"mcpServers":{"stead":{}}}');
  const afterMcp = ctx.renderWelcome();
  assert.match(afterMcp, /id="welcome-agent-snippet"/);
  assert.match(afterMcp, /mcpServers/);

  // 4. Click [data-welcome-acp] fetches ACP snippet, copies, renders #welcome-agent-snippet
  const acpBtn = makeMockEl({ dataset: { welcomeAcp: "zed" }, matchSelectors: ["[data-welcome-acp]"] });
  assert.equal(await ctx.handleUiClick({ target: acpBtn }), true);
  assert.equal(calls[4][0], "/api/acp/config?client=zed");
  assert.equal(copied[1], '{"agent_servers":{"stead":{}}}');
  const afterAcp = ctx.renderWelcome();
  assert.match(afterAcp, /id="welcome-agent-snippet"/);
  assert.match(afterAcp, /agent_servers/);
});

test("106. Phase 34B Web Clipper ?capture=1 auto-opens Quick Capture prefilled and strips query params", () => {
  const replaced = [];
  const ctx = loadCockpit({
    globals: {
      location: {
        pathname: "/",
        search: "?keep=yes&capture=1&title=Clipped%20Article&url=https%3A%2F%2Fexample.com%2Fpost&body=Key%20takeaway",
        hash: "#inbox",
        protocol: "https:",
      },
      history: {
        replaceState: (_st, _title, url) => { replaced.push(url); },
      },
    },
  });
  ctx.state.snap = makeBaseSnap();

  ctx.consumeCaptureQuery();
  const modal = ctx._byId.get("modal");
  assert.equal(ctx.state._captureQueryConsumed, true);
  assert.equal(modal.open, true);
  assert.match(modal.innerHTML, /value="Clipped Article"/);
  assert.match(modal.innerHTML, /https:\/\/example\.com\/post\n\nKey takeaway/);
  assert.deepEqual(replaced, ["/?keep=yes#inbox"]);

  // Idempotent: calling again does not reopen or rewrite history
  modal.open = false;
  ctx.consumeCaptureQuery();
  assert.equal(modal.open, false);
  assert.equal(replaced.length, 1);

  // Prefill helper handles body already containing URL and valid dest selection
  ctx.openQuickCapture({
    title: "Ship task",
    url: "https://example.com/issue/7",
    body: "See https://example.com/issue/7 for context",
    dest: "task",
  });
  assert.equal(modal.open, true);
  assert.match(modal.innerHTML, /<option value="task" selected>Task<\/option>/);
  assert.match(modal.innerHTML, />See https:\/\/example\.com\/issue\/7 for context<\/textarea>/);
});

test("107. Welcome probe patches pills in-place without wiping Step 1 form, and wizard navigation/copy polish", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    first_run: true,
    shared_server: false,
    workspace: { root: "/home/dev/stead-ws", default_root: "", is_default: false, is_source_checkout: false },
  });

  // Step 1 shows workspace path and in-place #welcome-env-pills container
  const step1Html = ctx.renderWelcome();
  assert.match(step1Html, /id="welcome-workspace-path"/);
  assert.match(step1Html, /\/home\/dev\/stead-ws/);
  assert.match(step1Html, /id="welcome-env-pills"/);

  // loadWelcomeProbe patches #welcome-env-pills in-place and does NOT re-render #main
  const pillsEl = makeMockEl({ id: "welcome-env-pills" });
  ctx._byId.set("welcome-env-pills", pillsEl);
  let renderCalls = 0;
  ctx.render = () => { renderCalls += 1; };
  ctx.api = async (url) => {
    if (url === "/api/onboard/probe") {
      return {
        tools: { git: true, docker: true },
        harnesses: [{ binary: "claude", executor: "claude-code", label: "Claude Code", installed: true }],
        local_models: [],
      };
    }
    return { ok: true };
  };
  await ctx.loadWelcomeProbe();
  assert.equal(renderCalls, 0);
  assert.match(pillsEl.innerHTML, /git ready/);
  assert.match(pillsEl.innerHTML, /Claude Code ready/);
  assert.equal(pillsEl.hidden, false);

  // Step 2 preserves welcomeCodePath and promotes Next button after linking
  ctx.state.welcomeStep = 2;
  ctx.state.welcomeProject = "My App";
  ctx.state.welcomeRepoId = "repo-my-app";
  ctx.state.welcomeCodePath = "/code/my-app";
  ctx.state.welcomeRepoStatus = "Linked /code/my-app.";
  const step2Html = ctx.renderWelcome();
  assert.match(step2Html, /value="\/code\/my-app"/);
  assert.match(step2Html, /class="primary" id="welcome-step-3"/);

  // Step 3 has Back button, Copy snippet + hint, and promotes Open cockpit once configured
  ctx.state.welcomeStep = 3;
  ctx.state.welcomeAgentSnippet = '{"mcpServers":{"stead":{}}}';
  ctx.state.welcomeAgentHint = "Save to .cursor/mcp.json";
  ctx.state.welcomeModelStatus = "Connected ollama/llama3.2.";
  const step3Html = ctx.renderWelcome();
  assert.match(step3Html, /id="welcome-step-2"/);
  assert.match(step3Html, /Save to \.cursor\/mcp\.json/);
  assert.match(step3Html, /Copy snippet/);
  assert.match(step3Html, /class="primary" id="welcome-continue">Open cockpit →<\/button>/);

  // Clicking #welcome-step-2 returns to Step 2
  const backBtn = makeMockEl({ id: "welcome-step-2" });
  assert.equal(await ctx.handleUiClick({ target: backBtn }), true);
  assert.equal(ctx.state.welcomeStep, 2);

  // Shared server token screen includes Copy token button
  ctx.api = async (url) => {
    if (url === "/api/welcome") {
      return { ok: true, deployment: "multi", access_token: "tok-secret-999", next: "Start Docker" };
    }
    return { ok: true };
  };
  const sharedForm = makeMockEl({
    id: "welcome",
    _entries: { title: "Team App", url: "", deployment: "multi" },
    querySelector: () => null,
  });
  await ctx.handleSubmit({ target: sharedForm, preventDefault() {} });
  const mainHtml = ctx._byId.get("main").innerHTML;
  assert.match(mainHtml, /tok-secret-999/);
  assert.match(mainHtml, /data-copy="tok-secret-999"/);
  assert.match(mainHtml, /Copy token/);
});

test("108. Auto-updating Markdown Wiki card, Obsidian deep-links, project spaces, and sync/auto/enrich handlers", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    shared_server: false,
    repos: [{ id: "repo-acme", title: "Acme", kind: "own", status: "active" }],
    wiki_sync: {
      ok: true,
      config: { auto_sync: true, obsidian_vault: "/vaults/work", obsidian_vault_name: "work", architecture_map: true },
      wiki_dir: "context/wiki",
      total_pages: 5,
      space_count: 2,
      spaces: [
        {
          kind: "project",
          id: "project-acme",
          slug: "acme",
          title: "Acme",
          project_id: "project-acme",
          repo_ids: ["repo-acme"],
          home_path: "context/wiki/acme/Home.md",
          abs_home_path: "/ws/context/wiki/acme/Home.md",
          exists: true,
          page_count: 3,
          pages: ["Home.md", "Overview.md", "Tasks.md"],
        },
        {
          kind: "project",
          id: "project-solo",
          slug: "solo",
          title: "Solo Project",
          project_id: "project-solo",
          repo_ids: [],
          home_path: "context/wiki/solo/Home.md",
          abs_home_path: "/ws/context/wiki/solo/Home.md",
          exists: true,
          page_count: 2,
          pages: ["Home.md", "Overview.md"],
        },
      ],
    },
  });

  // Top-level wiki picker shows auto-wiki card, Obsidian links, and project-only wiki spaces
  ctx.state.wikiRepo = "";
  const pickerHtml = ctx.renderWiki();
  assert.match(pickerHtml, /id="wiki-auto-card"/);
  assert.match(pickerHtml, /Auto-sync ON/);
  assert.match(pickerHtml, /data-wiki-sync/);
  assert.match(pickerHtml, /obsidian:\/\/open\?path=%2Fws%2Fcontext%2Fwiki%2Facme%2FHome\.md/);
  assert.match(pickerHtml, /id="wiki-project-spaces"/);
  assert.match(pickerHtml, /Solo Project/);
  assert.match(pickerHtml, /data-wiki-enrich-project="project-solo"/);

  // Handlers post to /api/wiki/sync, /api/wiki/auto, and /api/wiki/enrich
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, created_count: 1, updated_count: 0, path: "context/wiki/solo/Narrative.md" };
  };
  ctx.load = async () => {};

  const syncBtn = makeMockEl({ matchSelectors: ["[data-wiki-sync]"] });
  assert.equal(await ctx.handleUiClick({ target: syncBtn }), true);
  assert.deepEqual(plain(calls[0]), ["/api/wiki/sync", {}]);

  const toggleBtn = makeMockEl({ dataset: { wikiAutoToggle: "0" }, matchSelectors: ["[data-wiki-auto-toggle]"] });
  assert.equal(await ctx.handleUiClick({ target: toggleBtn }), true);
  assert.deepEqual(plain(calls[1]), ["/api/wiki/auto", { auto_sync: false }]);

  const enrichBtn = makeMockEl({ dataset: { wikiEnrichProject: "project-solo" }, matchSelectors: ["[data-wiki-enrich-project]"] });
  assert.equal(await ctx.handleUiClick({ target: enrichBtn }), true);
  assert.deepEqual(plain(calls[2]), ["/api/wiki/enrich", { project: "project-solo" }]);

  const autoForm = makeMockEl({
    id: "wiki-auto-form",
    _entries: { obsidian_vault: "/vaults/new" },
    querySelector: (sel) => (sel === 'input[name="architecture_map"]' ? { checked: true } : null),
  });
  await ctx.handleSubmit({ target: autoForm, preventDefault() {} });
  assert.deepEqual(plain(calls[3]), ["/api/wiki/auto", { obsidian_vault: "/vaults/new", architecture_map: true, sync_now: true }]);

  // Create-or-import form renders and handles both new wiki creation and importing into an existing repo
  assert.match(pickerHtml, /id="wiki-create-import-form"/);
  const createForm = makeMockEl({
    id: "wiki-create-import-form",
    _entries: { target: "", title: "Payments", source: "/vault/payments", overwrite: "" },
    reset() {},
  });
  await ctx.handleSubmit({ target: createForm, preventDefault() {} });
  assert.deepEqual(plain(calls[4]), ["/api/wiki/create", { title: "Payments", source: "/vault/payments", overwrite: false }]);

  const importForm = makeMockEl({
    id: "wiki-create-import-form",
    _entries: { target: "repo:repo-acme", title: "", source: "", overwrite: "1" },
    reset() {},
  });
  await ctx.handleSubmit({ target: importForm, preventDefault() {} });
  assert.deepEqual(plain(calls[5]), ["/api/wiki/import", { project: "", repo: "repo-acme", source: "", overwrite: true }]);
});

test("109. UI Wave 1: renderMarkdown compact headings/CRLF, Knowledge Graph render, flowTrack done, local numbers, collapsible onboarding, hash sync", async () => {
  const ctx = loadCockpit();

  // 1. renderMarkdown parses headings immediately followed by text/lists/checklists and CRLF
  const compactMd = "# Title\r\n\r\n## Problem\r\nClients receive no Retry-After.\r\n\r\n## Plan\r\n1. Return seconds.\r\n2. Set header.\r\n\r\n## Acceptance criteria\r\n- [ ] Include header\r\n- [x] Passes tests";
  const html = ctx.renderMarkdown(compactMd);
  assert.match(html, /<h2 id="h-problem">Problem<\/h2><p>Clients receive no Retry-After\.<\/p>/);
  assert.match(html, /<h2 id="h-plan">Plan<\/h2><ol><li>Return seconds\.<\/li><li>Set header\.<\/li><\/ol>/);
  assert.match(html, /<h2 id="h-acceptance-criteria">Acceptance criteria<\/h2><ul class="checklist">/);
  assert.doesNotMatch(html, /## Problem/);
  assert.doesNotMatch(html, /- \[ \]/);

  // 2. flowTrack marks all steps done for merged PR even on shadow repo; missing number renders "local issue"
  ctx.state.snap = makeBaseSnap({
    repos: [{ id: "repo-acme", title: "Acme", kind: "own", status: "active", factory_reach: "shadow" }],
    pipeline: [
      { id: "c-merged", act_id: "c-merged", title: "Merged PR", repo: "repo-acme", kind: "pr", number: 41, stage: "merged", state: "merged", updated: "2026-12-04", actions: [] },
      { id: "c-local", act_id: "c-local", title: "Local spec", repo: "repo-acme", kind: "issue", number: null, stage: "drafted", state: "open", updated: "2026-12-04", actions: [] },
    ],
  });
  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /pr #41/);
  assert.match(reposHtml, /local issue/);
  assert.doesNotMatch(reposHtml, /issue # ·/);
  const trackMerged = ctx.flowTrack({ repo: "repo-acme", stage: "merged" });
  assert.doesNotMatch(trackMerged, /class="beyond"/);
  assert.equal((trackMerged.match(/class="done"/g) || []).length, 4);

  // 3. Load relations calls renderReaderObject without ReferenceError
  let renderedGraph = false;
  ctx.state.readerObj = { type: "document", id: "doc-1", data: { id: "doc-1", title: "ADR-001", body: "Text" } };
  ctx.api = async (url) => {
    if (String(url).startsWith("/api/context/graph")) {
      return { root_id: "doc-1", nodes: [{ id: "doc-1", title: "ADR-001", type: "document", depth: 0 }, { id: "c-1", title: "Spec", type: "contribution", depth: 1 }], edges: [{ src: "doc-1", dst: "c-1", rel_type: "related" }] };
    }
    return { ok: true };
  };
  const origRenderReaderObj = ctx.renderReaderObject;
  ctx.renderReaderObject = () => { renderedGraph = true; return origRenderReaderObj(); };
  const graphBtn = makeMockEl({ dataset: { loadGraph: "doc-1" }, matchSelectors: ["[data-load-graph]"] });
  assert.equal(await ctx.handleUiClick({ target: graphBtn }), true);
  assert.equal(renderedGraph, true);

  // 4. Onboarding checklist renders as native <details>, collapsed when some items are done, open when 0 done
  ctx.state.snap.onboarding_dismissed = false;
  ctx.state.snap.onboarding_checklist = [
    { id: "a", title: "Step A", detail: "Done", done: true, action: "home" },
    { id: "b", title: "Step B", detail: "Todo", done: false, action: "mcp" },
  ];
  const collapsedCard = ctx.renderOnboardingChecklist();
  assert.match(collapsedCard, /^<details class="onboarding-card"/);
  assert.doesNotMatch(collapsedCard, /aria-label="Getting started checklist" open>/);
  ctx.state.snap.onboarding_checklist[0].done = false;
  const openCard = ctx.renderOnboardingChecklist();
  assert.match(openCard, /aria-label="Getting started checklist" open>/);

  // 5. Switching from Advanced (#tasks) to Simplified syncs URL hash to #repos
  ctx.state.view = "tasks";
  ctx.location.hash = "#tasks";
  let replacedHash = "";
  ctx.history.replaceState = (_s, _t, u) => { replacedHash = u; };
  ctx.render = () => {};
  const modeBtn = makeMockEl({ dataset: { uiMode: "simplified" }, matchSelectors: ["[data-ui-mode]"] });
  assert.equal(await ctx.handleUiClick({ target: modeBtn }), true);
  assert.equal(ctx.state.view, "repos");
  assert.equal(replacedHash, "#repos");
});

test("110. UI Wave 2: Repo Settings dedup + switch toggles, collapsible Settings folds, humanized events, Wiki popover + pluralization + count clarity", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    repos: [{ id: "repo-acme", title: "Acme API", kind: "own", status: "active", factory_reach: "shadow", forge: "github" }],
    wiki_sync: {
      config: { auto_sync: true, obsidian_vault: "", architecture_map: true },
      wiki_dir: "context/wiki",
      total_pages: 9,
      space_count: 1,
      spaces: [{ id: "acme", kind: "repo", title: "Acme API", repo_ids: ["repo-acme"], home_path: "context/wiki/acme/Home.md", abs_home_path: "/ws/context/wiki/acme/Home.md", page_count: 8 }],
    },
  });

  // 1. openRepoSettings renders zero duplicate core fields and uses switch checkboxes
  ctx.openRepoSettings("repo-acme");
  const readerHtml = ctx.document.getElementById("reader").innerHTML;
  for (const key of ["forge", "auto_publish", "require_tests", "slop_gate"]) {
    const matches = readerHtml.match(new RegExp(`data-field="${key}"`, "g")) || [];
    assert.equal(matches.length, 1, `expected field ${key} once in Repo Settings, got ${matches.length}`);
  }
  assert.match(readerHtml, /Checks &amp; sandbox/);
  assert.match(readerHtml, /Build executor &amp; LSP/);
  assert.match(readerHtml, /Issue tracker \(Linear \/ Jira\)/);
  assert.match(readerHtml, /Write &amp; merge guardrails/);

  // 2. Checkbox switch change handler posts "on"/"off" to /api/repo
  const posted = [];
  ctx.api = async (url, opts) => {
    posted.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true };
  };
  ctx.load = async () => {};
  const sw = makeMockEl({
    type: "checkbox",
    checked: true,
    dataset: { id: "repo-acme", field: "lsp_enabled" },
    matchSelectors: ["[data-set-repo]"],
  });
  await ctx.handleChange({ target: sw });
  assert.deepEqual(plain(posted[0]), ["/api/repo", { id: "repo-acme", lsp_enabled: "on" }]);

  // 3. Settings tabs collapse secondary cards and humanize notification event labels
  ctx.state.settingsTab = "models";
  const modelsHtml = ctx.renderSettings();
  assert.match(modelsHtml, /<details class="disclose" id="add-model-fold"/);
  assert.match(modelsHtml, /<details class="panel settings-fold" id="otel-settings-card"/);

  ctx.state.settingsTab = "factory";
  const factoryHtml = ctx.renderSettings();
  assert.match(factoryHtml, /Spec drafted/);
  assert.match(factoryHtml, /Build completed/);
  assert.doesNotMatch(factoryHtml, /\(Observe \(shadow\)/);

  // 4. Wiki auto card clarifies space pages + Home.md, and Wiki space uses More popover + singular grammar
  ctx.state.wikiRepo = "";
  const wikiPicker = ctx.renderWiki();
  assert.match(wikiPicker, /8 space pages \(\+ Home\.md\) across 1 space/);

  ctx.state.wikiRepo = "repo-acme";
  ctx.state.wiki = {
    repo: { id: "repo-acme", title: "Acme API", kind: "own", status: "active" },
    summary: "Demo API",
    counts: { specs_open: 1, decisions: 1, tasks_open: 1, merged: 1 },
    tree: [{ slug: "overview", title: "Overview", children: [] }],
    start: [],
    recent: [],
    pinned: [],
  };
  ctx.state.wikiPageData = null;
  const wikiSpace = ctx.renderWiki();
  assert.match(wikiSpace, /popovertarget="wiki-actions-popover"/);
  assert.match(wikiSpace, /id="wiki-actions-popover" popover="auto"/);
  assert.match(wikiSpace, /class="quiet btn-link"/);
  assert.match(wikiSpace, />1 open spec</);
  assert.match(wikiSpace, />1 decision</);
  assert.match(wikiSpace, />1 open task</);
  assert.match(wikiSpace, /class="wiki-nav-wrap"/);
});

test("111. UI Wave 3: Bundle Inspector drawer, Steering receipts, burn meters, Trust Strip jump, Walkthrough diff links, unified Capture & Palette", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    projects: [{ id: "proj-a", title: "Alpha" }, { id: "proj-b", title: "Beta" }],
    repos: [{ id: "repo-acme", title: "Acme API", kind: "own", status: "active", factory_reach: "shadow" }],
    spend: { today_usd: 4.6 },
    factory: { max_spend_per_day_usd: 5.0 },
    counts: { attention: 2 },
    pipeline: [{
      id: "c-42", act_id: "c-42", title: "Add Retry-After", repo: "repo-acme", kind: "issue", number: 42,
      stage: "approved", state: "open", updated: "2026-12-05", actions: [],
      steer_status: { pending_count: 0, consumed_count: 1, latest: { id: "st-1", note: "Keep v1 compat", consumed: true, consumed_step: 4 } },
    }],
  });

  // 1. Bundle Inspector drawer opens on [data-preview-bundle] without promptDialog
  let promptCalled = false;
  ctx.promptDialog = async () => { promptCalled = true; return null; };
  ctx.api = async (url) => {
    if (String(url).startsWith("/api/context/bundle")) {
      return {
        used_chars: 9600,
        budget: 12000,
        mandatory_count: 2,
        relevant_count: 3,
        truncated: false,
        items: [{ id: "c-42", tier: "mandatory", chars: 2000 }, { id: "doc-adr", tier: "relevant", chars: 1500 }],
        markdown: "## Context\nKeep v1 compat.",
      };
    }
    return { ok: true };
  };
  const bundleBtn = makeMockEl({ dataset: { previewBundle: "c-42" }, matchSelectors: ["[data-preview-bundle]"] });
  assert.equal(await ctx.handlePipelineClick({ target: bundleBtn }), true);
  assert.equal(promptCalled, false);
  const readerHtml = ctx.document.getElementById("reader").innerHTML;
  assert.match(readerHtml, /id="bundle-inspector-form"/);
  assert.match(readerHtml, /<progress class="meter-bar is-warn"/);
  assert.match(readerHtml, /9,600 \/ 12,000 chars \(80%\)/);
  assert.match(readerHtml, /data-bundle-preset="24000"/);

  // 2. Steering receipts render both applied (step 4) and queued states
  const reposHtml = ctx.renderRepos();
  assert.match(reposHtml, /✓ Steer applied · step 4/);
  assert.match(reposHtml, /Keep v1 compat/);
  const queuedHtml = ctx.renderSteerReceipt({ pending_count: 1, latest: { note: "Use UTC timestamps", consumed: false } }, "c-99");
  assert.match(queuedHtml, /Steer queued \(1\)/);
  assert.match(queuedHtml, /applies next step/);

  // 3. Live burn progress computes warn/crit tones and Trust Strip pills jump cleanly
  const pWarn = ctx.computeTaskProgress({ metrics: { tokens: 80000, max_tokens: 100000 } });
  assert.equal(pWarn.pct, 80);
  assert.equal(pWarn.tone, "warn");
  const pCrit = ctx.computeTaskProgress({ metrics: { cost_usd: 1.9, max_cost: 2.0 } });
  assert.equal(pCrit.pct, 95);
  assert.equal(pCrit.tone, "crit");
  const stripHtml = ctx.renderTrustStrip();
  assert.match(stripHtml, /data-trust-jump="spend"/);
  assert.match(stripHtml, /trust-btn is-crit/);
  let jumpedView = "";
  ctx.go = async (v) => { jumpedView = v; return true; };
  const spendBtn = makeMockEl({ dataset: { trustJump: "spend" }, matchSelectors: ["[data-trust-jump]"] });
  assert.equal(await ctx.handleUiClick({ target: spendBtn }), true);
  assert.equal(ctx.state.settingsTab, "factory");
  assert.equal(jumpedView, "settings");

  // 4. Reviewer walkthrough file chips are clickable and Diff Viewer exposes Collapse viewed / Expand all
  const revHtml = ctx.renderReviewResult({
    verdict: "approve",
    walkthrough: [{ layer: "core", risk: "low", title: "Add header", files: ["ctx/app.py"] }],
  });
  assert.match(revHtml, /data-walkthrough-file="ctx\/app\.py"/);
  const diffHost = makeMockEl();
  ctx.renderDiffPanel(diffHost, {
    branch: "stead/42",
    base: "main",
    diff: "diff --git a/a.py b/a.py\n+++ b/a.py\n@@ -1 +1 @@\n+x\ndiff --git a/b.py b/b.py\n+++ b/b.py\n@@ -1 +1 @@\n+y\n",
  }, "c-42");
  assert.match(diffHost.innerHTML, /data-diff-collapse-viewed/);
  assert.match(diffHost.innerHTML, /data-diff-expand-all/);

  // 5. Quick Capture shows Kind (hiding Project) for Inbox and posts kind to /api/capture
  ctx.openQuickCapture();
  const modalHtml = ctx.document.getElementById("modal").innerHTML;
  assert.match(modalHtml, /id="qc-kind-wrap">/);
  assert.match(modalHtml, /id="qc-project-wrap" hidden>/);
  assert.match(modalHtml, /<kbd>Ctrl<\/kbd>\+<kbd>Enter<\/kbd> to capture/);
  const calls = [];
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true };
  };
  ctx.load = async () => {};
  const qcForm = makeMockEl({
    id: "quick-capture-form",
    _entries: { dest: "inbox", kind: "decision", title: "Use SQLite", body: "Zero deps" },
  });
  await ctx.handleSubmit({ target: qcForm, preventDefault() {} });
  assert.deepEqual(plain(calls[0]), ["/api/capture", { title: "Use SQLite", body: "Zero deps", kind: "decision" }]);

  // 6. Command Palette has descriptive view labels and quick actions
  const palLabels = ctx.paletteItems("").map(i => i.label);
  assert.ok(palLabels.includes("Sync Markdown wiki"));
  assert.ok(palLabels.includes("Toggle color theme"));
  assert.ok(ctx.paletteItems("").every(i => i.meta !== "Go to section"));
});

test("112. Welcome existing-workspace open & backup restore panel + Settings workspace switcher", async () => {
  const ctx = loadCockpit();
  ctx.state.snap = makeBaseSnap({
    first_run: true,
    shared_server: false,
    workspace: {
      root: "/ws/empty",
      default_root: "",
      is_default: false,
      recent_roots: ["/ws/empty", "/ws/existing-work"],
      is_source_checkout: false,
    },
  });
  ctx.state.welcomeStep = 1;

  const welcomeHtml = ctx.renderWelcome();
  assert.match(welcomeHtml, /id="welcome-import-existing"/);
  assert.match(welcomeHtml, /Already have a Stead workspace\?/);
  assert.match(welcomeHtml, /data-workspace-open="\/ws\/existing-work"/);
  assert.match(welcomeHtml, /id="welcome-open-workspace-form"/);
  assert.match(welcomeHtml, /id="welcome-restore-form"/);

  // Hidden on shared server
  ctx.state.snap.shared_server = true;
  assert.doesNotMatch(ctx.renderWelcome(), /id="welcome-import-existing"/);
  ctx.state.snap.shared_server = false;

  // Settings Server tab exposes 1-click Open on non-active recent workspaces + switch form
  ctx.state.settingsTab = "server";
  const settingsHtml = ctx.renderSettings();
  assert.match(settingsHtml, /data-workspace-open="\/ws\/existing-work"/);
  assert.match(settingsHtml, /id="settings-open-workspace-form"/);

  // Clicking data-workspace-open posts to /api/workspace/open and reloads
  const calls = [];
  let loaded = 0;
  ctx.api = async (url, opts) => {
    calls.push([url, opts && opts.body ? JSON.parse(opts.body) : null]);
    return { ok: true, root: "/ws/existing-work" };
  };
  ctx.load = async () => { loaded += 1; };

  const openBtn = makeMockEl({
    dataset: { workspaceOpen: "/ws/existing-work" },
    closest(sel) { return sel === "[data-workspace-open]" ? this : null; },
  });
  const handled = await ctx.handleUiClick({ target: openBtn, preventDefault() {} });
  assert.equal(handled, true);
  assert.deepEqual(plain(calls[0]), ["/api/workspace/open", { path: "/ws/existing-work", save_default: true }]);
  assert.equal(loaded, 1);

  // Submitting #welcome-open-workspace-form posts path + save_default
  const saveChk = makeMockEl({ checked: false });
  const openForm = makeMockEl({
    tagName: "FORM",
    id: "welcome-open-workspace-form",
    _entries: { path: "/ws/cloned" },
    querySelector(sel) { return sel === 'input[name="save_default"]' ? saveChk : null; },
  });
  await ctx.handleSubmit({ target: openForm, preventDefault() {} });
  assert.deepEqual(plain(calls[1]), ["/api/workspace/open", { path: "/ws/cloned", save_default: false }]);
  assert.equal(loaded, 2);
});
