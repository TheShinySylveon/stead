// Zero-dependency Node.js unit tests for Stead cockpit JS (run via `node --test tests/test_cockpit_js.mjs`).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const root = path.resolve(import.meta.dirname, "..");

function loadCockpit() {
  const sandbox = {
    console,
    URLSearchParams,
    setTimeout,
    clearTimeout,
    document: {
      querySelector: () => ({ content: "test-token" }),
      querySelectorAll: () => [],
      getElementById: () => null,
    },
    window: {
      location: { hash: "" },
      scrollY: 0,
      scrollTo: () => {},
    },
    localStorage: {
      getItem: () => null,
      setItem: () => {},
    },
  };
  vm.createContext(sandbox);
  for (const rel of ["ctx/cockpit/state.js", "ctx/cockpit/palette.js", "ctx/cockpit/views.js"]) {
    const src = fs.readFileSync(path.join(root, rel), "utf8");
    vm.runInContext(src, sandbox, { filename: rel });
  }
  return sandbox;
}

test("esc escapes HTML entities safely", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.esc('<script>"&</script>'), "&lt;script&gt;&quot;&amp;&lt;/script&gt;");
});

test("renderMarkdown renders GFM tables, strikethrough, checklists, and escapes XSS", () => {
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

test("renderMarkdown preserves escaped pipes in table cells and does not swallow trailing text", () => {
  const ctx = loadCockpit();
  const md = [
    "| Field | Values |",
    "| --- | --- |",
    "| status | to-do\\|doing\\|done |",
    "Following paragraph without blank line.",
  ].join("\n");
  const html = ctx.renderMarkdown(md);
  assert.match(html, /<td>to-do\|doing\|done<\/td>/);
  assert.match(html, /<\/table><p>Following paragraph without blank line\.<\/p>/);
});

test("visibleNavGroups filters to core views in simplified mode and exposes all in advanced mode", () => {
  const ctx = loadCockpit();
  const simp = ctx.visibleNavGroups("simplified").flatMap(g => g.items.map(([id]) => id));
  const adv = ctx.visibleNavGroups("advanced").flatMap(g => g.items.map(([id]) => id));
  assert.ok(simp.includes("repos"));
  assert.ok(simp.includes("wiki"));
  assert.ok(simp.includes("inbox"));
  assert.ok(simp.includes("factories"));
  assert.ok(simp.includes("settings"));
  assert.ok(!simp.includes("tasks"));
  assert.ok(!simp.includes("projects"));
  assert.ok(adv.length > simp.length);
  assert.ok(adv.includes("tasks"));
  assert.ok(adv.includes("projects"));
  assert.ok(adv.includes("home"));
});

test("scorePaletteMatch ranks exact > prefix > substring > fuzzy > miss", () => {
  const ctx = loadCockpit();
  const exact = ctx.scorePaletteMatch("settings", "Settings", "", "View");
  const prefix = ctx.scorePaletteMatch("set", "Settings", "", "View");
  const sub = ctx.scorePaletteMatch("ting", "Settings", "", "View");
  const fuzzy = ctx.scorePaletteMatch("sg", "Sync GitHub", "", "Action");
  const miss = ctx.scorePaletteMatch("zzz", "Settings", "", "View");
  assert.ok(exact > prefix && prefix > sub && sub > fuzzy && fuzzy > 0);
  assert.equal(miss, 0);
});

test("paletteItems ranks matches and merges FTS5 body hits without duplicates", () => {
  const ctx = loadCockpit();
  vm.runInContext('state.snap = { ui_mode: "advanced", repos: [], projects: [], tasks: [], documents: [{ id: "doc-1", title: "Alpha Spec", project: "" }], meetings: [], pipeline: [], inbox: [] };', ctx);
  const items = ctx.paletteItems("alpha", [
    { id: "doc-1", type: "document", title: "Alpha Spec", snippet: "duplicate should be skipped" },
    { id: "doc-2", type: "document", title: "Beta Notes", snippet: "mentions alpha in body" },
  ]);
  const labels = items.map(it => it.label);
  assert.equal(labels.filter(l => l === "Alpha Spec").length, 1);
  assert.ok(labels.includes("Beta Notes"));
  assert.equal(items[0].label, "Alpha Spec");
});

test("formatTaskMetrics and formatBytes format telemetry cleanly", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.formatBytes(512), "512 B");
  assert.equal(ctx.formatBytes(2048), "2.0 KB");
  const m = ctx.formatTaskMetrics({ metrics: { step: 3, max_steps: 20, tokens: 1500, cost_usd: 0.0123 } });
  assert.match(m, /step 3\/20/);
  assert.match(m, /1,500|1\.5k|1500/);
  assert.match(m, /\$0\.01/);
});

test("schedulePaletteSearch handles array response from /api/search", async () => {
  const ctx = loadCockpit();
  let rendered = 0;
  vm.runInContext(`
    state.paletteQ = "cache";
    api = async () => [{ id: "doc-9", type: "document", title: "Cache Guide", snippet: "LRU cache details" }];
    renderPaletteList = () => { globalThis.__rendered = (globalThis.__rendered || 0) + 1; };
    setTimeout = (fn) => { fn(); return 1; };
    clearTimeout = () => {};
  `, ctx);
  ctx.schedulePaletteSearch("cache");
  await new Promise(r => setImmediate(r));
  rendered = vm.runInContext("globalThis.__rendered || 0", ctx);
  const hitsLen = vm.runInContext("(state._paletteFtsHits || []).length", ctx);
  assert.equal(rendered, 1);
  assert.equal(hitsLen, 1);
});

test("parseHash parses wiki repo/page routes and wikiToc uses non-hash buttons", () => {
  const ctx = loadCockpit();
  const w = ctx.parseHash("#wiki/repo-demo/specs/feat-1");
  assert.equal(w.view, "wiki");
  assert.equal(w.wikiRepo, "repo-demo");
  assert.equal(w.wikiPath, "specs/feat-1");
  const r = ctx.parseHash("#repos");
  assert.equal(r.view, "repos");
  assert.equal(r.wikiRepo, "");
  const toc = ctx.wikiToc("## Overview\n\n### Details\n");
  assert.match(toc, /data-wiki-heading="/);
  assert.doesNotMatch(toc, /<a href="#/);
});

test("paletteItems hides non-core views in simplified mode", () => {
  const ctx = loadCockpit();
  vm.runInContext('state.snap = { ui_mode: "simplified", repos: [], projects: [], tasks: [], documents: [], meetings: [], pipeline: [], inbox: [] };', ctx);
  const labels = ctx.paletteItems("").map(it => it.label);
  assert.ok(labels.includes("Pipeline & Repos"));
  assert.ok(!labels.includes("Tasks"));
  assert.ok(!labels.includes("Add a new task"));
});

test("renderWelcome and renderWelcomeNextSteps render 3-step onboarding safely", () => {
  const ctx = loadCockpit();
  const w = ctx.renderWelcome();
  assert.match(w, /3-step setup/);
  const next = ctx.renderWelcomeNextSteps("<App & Co>");
  assert.match(next, /&lt;App &amp; Co&gt;/);
  assert.match(next, /id="welcome-continue"/);
  assert.match(next, /id="welcome-go-repos"/);
  assert.match(next, /id="welcome-go-settings"/);
});

test("reachLabel, reachChip, and reachOptions display universal Observe/Spec/Build/Deliver names", () => {
  const ctx = loadCockpit();
  assert.equal(ctx.reachChip("shadow"), "observe");
  assert.equal(ctx.reachChip("spec"), "spec");
  assert.equal(ctx.reachChip("draft-pr"), "build (draft)");
  assert.equal(ctx.reachChip("pr"), "build");
  assert.equal(ctx.reachChip("merge"), "deliver");
  const html = ctx.reachOptions(["ghost", "shadow", "spec", "draft-pr", "pr", "merge"], "draft-pr");
  assert.match(html, /<option value="shadow">Observe · Local build \(shadow\)<\/option>/);
  assert.match(html, /<option value="spec">Spec · Docs PR<\/option>/);
  assert.match(html, /<option value="draft-pr" selected>Build · Draft PR<\/option>/);
  assert.match(html, /<option value="merge">Deliver · Auto-merge<\/option>/);
});

test("repoSafetyFields and flowTrack render without errors and use universal autonomy chips", () => {
  const ctx = loadCockpit();
  const safetyHtml = ctx.repoSafetyFields({ id: "r-1", checks_isolation: "vm", checks_runtime: "runsc" });
  assert.match(safetyHtml, /data-field="checks_runtime"/);
  assert.match(safetyHtml, /placeholder="runsc \(for vm\)"/);
  vm.runInContext('state.snap = { repos: [{ id: "r-1", factory_reach: "shadow" }, { id: "r-2", factory_reach: "merge" }], factory: { reach: "shadow" } };', ctx);
  const trackObs = ctx.flowTrack({ repo: "r-1", stage: "approved" });
  assert.match(trackObs, /autonomy · observe/);
  assert.match(trackObs, /class="beyond"/);
  const trackDel = ctx.flowTrack({ repo: "r-2", stage: "built" });
  assert.match(trackDel, /autonomy · deliver/);
  assert.doesNotMatch(trackDel, /class="beyond"/);
});
