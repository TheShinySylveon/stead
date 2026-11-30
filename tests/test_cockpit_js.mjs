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
  for (const rel of ["ctx/cockpit/state.js", "ctx/cockpit/views.js"]) {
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
