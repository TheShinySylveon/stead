// Build pipeline, repo safety controls, contribution detail, build lock, and diff viewer.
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
    const cls = i < at ? "done" : i > last ? "beyond" : i === at ? "current" : "";
    const tip = cls === "beyond" ? ` title="Beyond this repo's autonomy limit (${esc(limitChip)})"` : "";
    return `<li class="${cls}"${tip}><span class="dot" aria-hidden="true"></span>${name}</li>`;
  }).join("");
  const label = at >= 4 ? "Lifecycle complete" : `Lifecycle: ${FLOW_STEPS[at]} is next, step ${at + 1} of 4`;
  return `<ol class="flow" aria-label="${esc(label)}. Autonomy limit: ${esc(limitChip)}">${steps}<li class="limit">autonomy · ${esc(limitChip)}</li></ol>`;
}
function repoSafetyFields(repo, { skipCore = false } = {}) {
  const id = esc(repo.id);
  const input = (key, label, value, placeholder) => field(label,
    `<input type="text" data-set-repo-text data-id="${id}" data-field="${key}" value="${esc(value ?? repo[key] ?? "")}"${placeholder ? ` placeholder="${esc(placeholder)}"` : ""}>`);
  const select = (key, label, values, selected) => field(label,
    `<select data-set-repo data-id="${id}" data-field="${key}">${options(values, selected)}</select>`);
  const toggle = (key, label, defaultOn = false) => {
    const raw = repo[key];
    const isOn = raw === undefined || raw === null || raw === ""
      ? defaultOn
      : (typeof raw === "boolean" ? raw : String(raw).toLowerCase() !== "false" && String(raw).toLowerCase() !== "off");
    return `<label class="toggle-row"><span>${label}</span><input type="checkbox" switch data-set-repo data-id="${id}" data-field="${key}"${isOn ? " checked" : ""}></label>`;
  };
  const fold = (title, meta, body, key, openDefault = false) => {
    const open = (state.openDetails && state.openDetails.has(key)) || openDefault ? " open" : "";
    return `<details class="settings-fold" data-disclose-key="${esc(key)}"${open}><summary class="settings-fold-head"><span><strong>${esc(title)}</strong>${meta ? ` <span class="meta">${esc(meta)}</span>` : ""}</span></summary><div class="settings-fold-body">${body}</div></details>`;
  };
  const checksBody = `<div class="settings-grid">
    ${skipCore ? "" : select("forge", "Git forge", ["github", "gitlab", "forgejo", "local"], repo.forge || "github")}
    ${input("checks", "Checks command")}
    ${input("worktree_setup", "Worktree setup command", repo.worktree_setup || "", "e.g. uv sync --frozen")}
    ${select("checks_isolation", "Checks isolation", ["host", "docker", "vm", "podman", "devcontainer"], repo.checks_isolation || "host")}
    ${input("devcontainer_path", "Devcontainer config path (optional)", repo.devcontainer_path || "", ".devcontainer/devcontainer.json")}
    ${input("checks_runtime", "VM runtime", repo.checks_runtime || "", "runsc (for vm)")}
    ${input("checks_image", "Checks Docker image")}
    ${input("checks_cache_volumes", "Container cache volumes (comma-separated)", Array.isArray(repo.checks_cache_volumes) ? repo.checks_cache_volumes.join(", ") : (repo.checks_cache_volumes || ""), "e.g. stead-uv:/root/.cache/uv")}
    ${select("trust_checks", "Trust host checks for merge", ["off", "host"], repo.trust_checks || "off")}
    ${field("Max diff lines (0 = off)", `<input type="number" min="0" step="1" data-set-repo-text data-id="${id}" data-field="max_diff_lines" value="${esc(repo.max_diff_lines ?? "")}" placeholder="0">`)}
  </div>`;
  const execBody = `<div class="settings-grid">
    ${select("executor", "Build executor", ["builtin", "cli", "claude-code", "codex", "gemini-cli", "opencode", "aider"], repo.executor || "builtin")}
    ${input("executor_command", "Executor CLI command (optional override; e.g. codex exec --prompt-file {prompt_file})")}
    ${input("lsp_command", "LSP command override (optional)", repo.lsp_command || "", "e.g. pyright-langserver --stdio")}
  </div>
  <div class="toggle-grid" style="margin-top:10px">
    ${toggle("lsp_enabled", "Enable stdio LSP diagnostics")}
  </div>`;
  const trackerBody = `<div class="settings-grid">
    ${select("tracker", "Issue tracker", ["none", "linear", "jira"], repo.tracker || "none")}
    ${input("tracker_url", "Tracker URL (Jira base)", repo.tracker_url || "", "https://acme.atlassian.net")}
    ${input("tracker_project", "Tracker project/team key", repo.tracker_project || "", "ENG")}
    ${input("tracker_in_progress_state", "Tracker in-progress state (optional)", repo.tracker_in_progress_state || "", "In Progress")}
    ${input("tracker_done_state", "Tracker done state (optional)", repo.tracker_done_state || "", "Done")}
  </div>
  <div class="toggle-grid" style="margin-top:10px">
    ${toggle("allow_tracker_comment", "Allow Linear/Jira issue comments")}
    ${toggle("allow_tracker_transition", "Allow Linear/Jira status transitions")}
  </div>`;
  const guardrailsBody = `<div class="settings-grid" style="margin-bottom:10px">
    ${input("protected_paths", "Protected paths (comma-separated)", Array.isArray(repo.protected_paths) ? repo.protected_paths.join(", ") : repo.protected_paths)}
  </div>
  <div class="toggle-grid">
    ${skipCore ? "" : toggle("auto_publish", "Auto-publish PR after green build")}
    ${skipCore ? "" : toggle("require_tests", "Require test changes for code specs", true)}
    ${skipCore ? "" : toggle("slop_gate", "Enforce diff-hunk anti-slop gate", true)}
    ${toggle("allow_comment", "Allow issue comments")}
    ${toggle("allow_issue_file", "Allow filing issues upstream")}
    ${toggle("allow_test_edits", "Allow test edits")}
    ${toggle("allow_ci_edits", "Allow CI edits")}
    ${toggle("allow_protected", "Allow protected-path edits")}
    ${toggle("allow_smoke_only_tests", "Allow smoke-only tests")}
    ${toggle("merge_without_required_checks", "Allow merge without required checks")}
    ${toggle("merge_without_review", "Allow merge without independent review")}
    ${toggle("require_independent_reviewer", "Require reviewer model distinct from builder")}
  </div>`;
  const execMeta = (repo.executor && repo.executor !== "builtin") ? repo.executor : "builtin";
  const trackerMeta = (repo.tracker && repo.tracker !== "none") ? repo.tracker : "none";
  const checksMeta = repo.checks_isolation && repo.checks_isolation !== "host" ? repo.checks_isolation : (repo.checks ? "configured" : "host");
  return `<div class="settings-folds">
    ${fold("Checks & sandbox", checksMeta, checksBody, `repo-checks-${repo.id}`, true)}
    ${fold("Build executor & LSP", execMeta, execBody, `repo-exec-${repo.id}`, execMeta !== "builtin" || Boolean(repo.lsp_enabled))}
    ${fold("Issue tracker (Linear / Jira)", trackerMeta, trackerBody, `repo-tracker-${repo.id}`, trackerMeta !== "none")}
    ${fold("Write & merge guardrails", "overrides & permissions", guardrailsBody, `repo-guard-${repo.id}`, false)}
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

function renderSteerReceipt(steerStatus, cid) {
  const st = (cid && state.steerReceipts && state.steerReceipts[cid]) || steerStatus || null;
  if (!st || !st.latest) return `<div class="steer-receipt-slot" data-steer-receipt="${esc(cid || "")}" hidden></div>`;
  const pending = Number(st.pending_count || 0);
  const latest = st.latest || {};
  const noteRaw = String(latest.note || "").trim();
  const excerpt = noteRaw.length > 90 ? noteRaw.slice(0, 89).trimEnd() + "…" : noteRaw;
  if (pending > 0) {
    return `<div class="steer-receipt-slot steer-receipt is-queued" data-steer-receipt="${esc(cid || "")}" role="status">
      ${chip(`Steer queued (${pending})`, "doing")}
      <span class="meta">${excerpt ? `“${esc(excerpt)}” — applies next step` : "Applies on next build step"}</span>
    </div>`;
  }
  const stepTxt = latest.consumed_step != null ? ` · step ${latest.consumed_step}` : "";
  return `<div class="steer-receipt-slot steer-receipt is-applied" data-steer-receipt="${esc(cid || "")}" role="status">
    ${chip(`✓ Steer applied${stepTxt}`, "done")}
    ${excerpt ? `<span class="meta">“${esc(excerpt)}”</span>` : ""}
  </div>`;
}

function renderBundleInspector(cid, res, { budget = 12000, includePrivate = false } = {}) {
  const panel = document.getElementById("reader");
  if (!panel) return;
  const used = Number(res.used_chars || 0);
  const cap = Math.max(1, Number(res.budget || budget || 12000));
  const pct = Math.min(100, Math.round((used / cap) * 100));
  const meterTone = pct >= 95 ? " is-crit" : (pct >= 80 ? " is-warn" : "");
  const items = Array.isArray(res.items) ? res.items : [];
  const md = String(res.markdown || "");
  const presets = [8000, 12000, 24000, 50000];
  const presetBtns = presets.map(v => {
    const lbl = `${Math.round(v / 1000)}k`;
    const active = Number(budget) === v;
    return `<button type="button" class="${active ? "primary" : "quiet"}" data-bundle-preset="${v}" data-bundle-cid="${esc(cid)}" style="min-height:28px;padding:2px 8px;font-size:var(--text-xs)">${lbl}</button>`;
  }).join("");
  const itemRows = items.length ? `<div class="chips" style="margin:8px 0">${items.map(it => {
    const tier = String(it.tier || "relevant");
    const chars = it.chars != null ? ` · ${Number(it.chars).toLocaleString()} ch` : "";
    return chip(`${it.id || it.title || "item"} [${tier}${chars}]`, tier === "mandatory" ? "doing" : "");
  }).join("")}</div>` : `<p class="meta">No context items selected.</p>`;
  panel.innerHTML = `
    <div class="drawer-head">
      <div style="min-width:0">
        <h1 id="reader-title">Context bundle</h1>
        <div class="meta"><code>${esc(cid)}</code> · ${Number(res.mandatory_count || 0)} mandatory · ${Number(res.relevant_count || 0)} relevant</div>
      </div>
      <div class="drawer-actions">
        ${md ? `<button type="button" class="quiet" data-copy="${esc(md)}" data-copy-label="Context bundle">Copy bundle</button>` : ""}
        <button type="button" class="quiet" id="close-reader">Close</button>
      </div>
    </div>
    <form class="panel bundle-controls" id="bundle-inspector-form" data-bundle-cid="${esc(cid)}" style="padding:12px 14px;margin-bottom:12px">
      <div class="inline fields" style="margin:0;gap:8px;align-items:flex-end">
        ${field("Budget (chars)", `<input type="number" name="budget" min="200" max="200000" step="500" value="${esc(cap)}" style="width:8em">`)}
        <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;padding-bottom:4px">${presetBtns}</div>
        <label class="meta" style="display:inline-flex;gap:6px;align-items:center;padding-bottom:8px"><input type="checkbox" name="include_private"${includePrivate ? " checked" : ""}> Include private docs</label>
        <button type="submit" class="quiet" style="margin-bottom:2px">Re-assemble</button>
      </div>
      <div style="margin-top:10px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px">
          <span class="meta" role="status">${used.toLocaleString()} / ${cap.toLocaleString()} chars (${pct}%)</span>
          ${res.truncated ? chip("Truncated to budget", "doing") : chip("Fits budget", "done")}
        </div>
        <progress class="meter-bar${meterTone}" max="${cap}" value="${Math.min(used, cap)}" aria-label="Context bundle budget utilization"></progress>
      </div>
      <div style="margin-top:10px">
        <div class="meta"><strong>Included context (${items.length})</strong></div>
        ${itemRows}
      </div>
    </form>
    <div class="reader-body">${renderMarkdown(md || "_Empty bundle._")}</div>
    <details class="disclose" style="margin-top:12px">
      <summary>Raw bundle Markdown</summary>
      <div class="disclose-body"><pre style="overflow:auto;max-height:320px"><code>${esc(md)}</code></pre></div>
    </details>`;
  panel.setAttribute("aria-labelledby", "reader-title");
}

async function openBundleInspector(cid, { budget = 12000, includePrivate = false } = {}) {
  const panel = showReaderPanel("Context bundle");
  state.readerObj = { type: "bundle", id: cid, budget, includePrivate };
  panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Context bundle</h1><button type="button" class="quiet" id="close-reader">Close</button></div><p class="meta">Assembling budgeted context bundle…</p>`;
  try {
    const qs = `contribution=${encodeURIComponent(cid)}&budget=${encodeURIComponent(budget)}&include_private=${includePrivate ? "1" : "0"}`;
    const res = await api("/api/context/bundle?" + qs);
    renderBundleInspector(cid, res, { budget, includePrivate });
  } catch (err) {
    panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Context bundle error</h1><button type="button" class="quiet" id="close-reader">Close</button></div><p class="meta">${esc(err.message)}</p>`;
    toast(err.message);
  }
}

function renderReviewResult(result) {
  if (!result || !result.verdict) return "";
  const ok = result.verdict === "approve" || result.verdict === "pass";
  const crit = Array.isArray(result.criteria) ? result.criteria : [];
  const metCount = crit.filter(c => c && c.status === "met").length;
  const critMeta = crit.length ? ` · ${metCount}/${crit.length} criteria met` : "";
  const proofChip = result.proof
    ? chip(result.proof.ok ? "Proof verified" : "Proof failed", result.proof.ok ? "done" : "fail")
    : "";
  const staticFindings = Array.isArray(result.static_findings) ? result.static_findings : [];
  const staticHtml = staticFindings.length
    ? `<ul class="address-list" data-review-static-findings>${staticFindings.map(f =>
        `<li><strong>[${esc(f.severity || "hard")}] ${esc(f.rule || "")}</strong>${f.path ? ` <code>${esc(f.path)}</code>` : ""}${f.detail ? ` — ${esc(f.detail)}` : ""}</li>`
      ).join("")}</ul>`
    : "";
  const steps = Array.isArray(result.walkthrough) ? result.walkthrough : [];
  const stepsHtml = steps.length
    ? `<ol class="address-list" data-review-walkthrough>${steps.map(step => {
        const files = Array.isArray(step.files) ? step.files : [];
        const filesHtml = files.length
          ? ` — ${files.map(f => `<button type="button" class="quiet walkthrough-file-btn" data-walkthrough-file="${esc(f)}" title="Jump to ${esc(f)} in diff"><code>${esc(f)}</code></button>`).join(" ")}`
          : "";
        const summaryHtml = step.summary ? `<div class="meta">${esc(step.summary)}</div>` : "";
        return `<li><strong>[${esc(step.layer || "core")} | ${esc(step.risk || "low")}] ${esc(step.title || "")}</strong>${filesHtml}${summaryHtml}</li>`;
      }).join("")}</ol>`
    : "";
  return `<div class="result-note ${ok ? "ok" : "bad"}" data-review-result role="status">
    <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap">
      <span>${chip("review " + result.verdict, ok ? "done" : "fail")}${critMeta}${result.reason ? " · " + esc(result.reason) : ""}</span>
      ${proofChip ? `<span class="chips">${proofChip}</span>` : ""}
    </div>
    ${staticHtml}
    ${stepsHtml}
  </div>`;
}

function renderPrTriageDrawer(report) {
  const counts = (report && report.counts) || {};
  const buckets = (report && report.buckets) || {};
  const META = [
    ["quick_win", "Quick wins", "done"],
    ["contested", "Contested / duplicate PRs", "review"],
    ["slop_or_gate_risk", "Slop or gate risks", "fail"],
    ["needs_arch_review", "Needs architecture review", "doing"],
  ];
  const sections = META.map(([key, label, tone]) => {
    const items = buckets[key] || [];
    const rows = items.length ? items.map(pr => {
      const files = Array.isArray(pr.changed_files) ? pr.changed_files : [];
      const flags = Array.isArray(pr.risk_flags) ? pr.risk_flags : [];
      const contested = Array.isArray(pr.contested_reasons) ? pr.contested_reasons : [];
      const issues = Array.isArray(pr.closing_issues) ? pr.closing_issues : [];
      return `<div class="row" style="align-items:flex-start">
        <div style="min-width:0">
          <button type="button" class="linkish" data-open data-type="contribution" data-id="${esc(pr.id)}">#${esc(pr.number)} ${esc(pr.title)}</button>
          <div class="meta">${pr.pr_author ? "@" + esc(pr.pr_author) + " · " : ""}+${esc(pr.additions || 0)}/-${esc(pr.deletions || 0)} · ci ${esc(pr.ci || "none")}${issues.length ? " · closes " + esc(issues.join(", ")) : ""}</div>
          ${contested.length ? `<div class="meta">Contested: ${esc(contested.join("; "))}</div>` : ""}
          ${flags.length ? `<div class="meta">Risks: ${esc(flags.join(", "))}</div>` : ""}
          ${files.length ? `<div class="meta clip">Files (${files.length}): ${esc(files.slice(0, 6).join(", "))}${files.length > 6 ? "…" : ""}</div>` : ""}
        </div>
        ${chip(key, tone)}
      </div>`;
    }).join("") : `<div class="meta">None.</div>`;
    return `<div class="section-title">${esc(label)} <span class="meta">${items.length}</span></div><div class="list">${rows}</div>`;
  }).join("");
  return `
    <div class="drawer-head">
      <div style="min-width:0">
        <h1 id="reader-title">Inbound PR triage · ${esc((report && (report.repo_title || report.repo)) || "")}</h1>
        <div class="meta">Deterministic read-only triage across ${(report && report.total) || 0} open PR(s). Nothing is posted to GitHub.</div>
      </div>
      <div class="drawer-actions">
        <button type="button" class="quiet" id="close-reader">Close</button>
      </div>
    </div>
    <div class="chips" style="margin:0 0 12px">
      ${chip(`quick_win ${counts.quick_win || 0}`, "done")}
      ${chip(`contested ${counts.contested || 0}`, "review")}
      ${chip(`slop_or_gate_risk ${counts.slop_or_gate_risk || 0}`, "fail")}
      ${chip(`needs_arch_review ${counts.needs_arch_review || 0}`, "doing")}
    </div>
    ${sections}`;
}

function renderStackSummary(res) {
  if (!res) return "";
  if (res.mode === "restack" || Array.isArray(res.rebased)) {
    const rebased = Array.isArray(res.rebased) ? res.rebased : [];
    const upToDate = Array.isArray(res.up_to_date) ? res.up_to_date : [];
    const conflicts = Array.isArray(res.conflicts) ? res.conflicts : [];
    const skipped = Array.isArray(res.skipped) ? res.skipped : [];
    const tone = conflicts.length ? "bad" : "ok";
    const conflictHtml = conflicts.length
      ? `<div class="meta" style="margin-top:4px">Conflicts: ${conflicts.map(c => `<code>${esc(c.branch || c.id || "")}</code>`).join(", ")}</div>`
      : "";
    return `<div class="result-note ${tone}" data-stack-summary style="margin-top:8px">
      <strong>Restack</strong> · ${rebased.length} rebased · ${upToDate.length} up to date · ${conflicts.length} conflict(s)${skipped.length ? ` · ${skipped.length} skipped` : ""}
      ${conflictHtml}
    </div>`;
  }
  const chains = Array.isArray(res.chains) ? res.chains : [];
  const count = res.count != null ? Number(res.count) : Object.keys(res.nodes || {}).length;
  if (!count && !chains.length) {
    return `<div class="meta" data-stack-summary style="margin-top:8px">Stack status: no stacked slices in this repo.</div>`;
  }
  const chainRows = chains.map(chain => {
    const steps = (Array.isArray(chain) ? chain : []).map(item =>
      `<code>${esc(item.branch || item.id)}</code> → <code>${esc(item.effective_base || item.default_branch || "main")}</code>`
    ).join(" · ");
    return `<div class="meta">${steps}</div>`;
  }).join("");
  return `<div class="result-note ok" data-stack-summary style="margin-top:8px">
    <strong>Stack status</strong> · ${count} slice(s) in ${chains.length} chain(s)${res.cycle ? " · cycle detected" : ""}
    ${chainRows}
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
    const restackRo = isViewer() ? ' disabled title="Viewer role is read-only"' : "";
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
            <button type="button" class="quiet" data-pr-triage="${esc(r.id)}">Triage PRs</button>
            <button type="button" class="quiet" data-repo-settings="${esc(r.id)}">Configure</button>
            <button type="button" class="quiet" data-open data-type="repo" data-id="${esc(r.id)}">Notes</button>
            ${r.code_path && !state.snap.shared_server ? `<button type="button" class="quiet" data-stack-status="${esc(r.id)}">Stack status</button><button type="button" class="quiet" data-stack-restack="${esc(r.id)}"${restackRo}>Restack</button><a class="quiet" style="text-decoration:none;display:inline-flex;align-items:center;padding:4px 10px;border:var(--rule-hair) solid var(--color-edge);border-radius:var(--radius-control);font-size:var(--text-xs)" href="vscode://file/${encodeURI(String(r.code_path).replace(/\\/g, "/"))}">VS Code</a><a class="quiet" style="text-decoration:none;display:inline-flex;align-items:center;padding:4px 10px;border:var(--rule-hair) solid var(--color-edge);border-radius:var(--radius-control);font-size:var(--text-xs)" href="cursor://file/${encodeURI(String(r.code_path).replace(/\\/g, "/"))}">Cursor</a><a class="quiet" style="text-decoration:none;display:inline-flex;align-items:center;padding:4px 10px;border:var(--rule-hair) solid var(--color-edge);border-radius:var(--radius-control);font-size:var(--text-xs)" href="zed://file/${encodeURI(String(r.code_path).replace(/\\/g, "/"))}">Zed</a><button type="button" class="quiet" data-copy="${esc(r.code_path)}" data-copy-label="Repo path">Copy path</button>` : ""}
          </div>
          ${renderStackSummary(state.stackResult && state.stackResult[r.id])}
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
      ? `<button type="button" class="quiet" data-approve-and-build="${esc(c.act_id)}" data-card-approve-build="${esc(c.act_id)}" data-title="${esc(c.title)}"${expanded ? " hidden" : ""}>Approve &amp; Build</button>`
      : "";
    const repairCiBtn = c.ci === "fail" && !state.snap.shared_server
      ? `<span class="inline" style="gap:4px;margin:0"><button type="button" class="quiet" data-repair-ci="${esc(c.act_id)}" data-title="${esc(c.title)}">Repair CI</button><label class="meta" style="display:inline-flex;gap:4px;align-items:center">Flaky retries <input type="number" name="flaky_retries" data-flaky-retries min="0" max="5" placeholder="1" aria-label="Flaky retries" style="width:4.5em"></label></span>`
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
    const unmetDeps = Array.isArray(c.unmet_dependencies) ? c.unmet_dependencies : [];
    const blockedChip = unmetDeps.length
      ? chip("Blocked by " + unmetDeps.join(", "), "fail")
      : "";
    const profileBadge = c.profile === "micro" ? chip("micro", "doing") : "";
    const unresolved = Number(c.unresolved_comments || 0);
    const unresolvedBadge = unresolved > 0
      ? `<span class="chip fail" data-unresolved-comments="${esc(unresolved)}">${esc(unresolved)} ${unresolved === 1 ? "comment" : "comments"}</span>`
      : "";
    const runningTask = (state.tasksList || []).find(t => t && t.status === "running" && t.target === c.act_id);
    const running = (state.activity && state.activity.contribution === c.act_id) || !!runningTask;
    const runningTaskId = (state.activity && state.activity.contribution === c.act_id && state.activity.taskId)
      || (runningTask && runningTask.id) || "";
    const actText = running ? "● " + ((state.activity && state.activity.contribution === c.act_id && state.activity.line) || (runningTask && (runningTask.kind + " running…")) || "running…") : "";
    const prog = (state.taskProgress && state.taskProgress[c.act_id]) || (runningTask ? computeTaskProgress(runningTask) : null);
    const barTone = prog && prog.tone ? ` is-${prog.tone}` : "";
    const barValAttr = prog && !prog.indeterminate && prog.pct != null ? ` value="${esc(prog.pct)}"` : "";
    const activityBarHtml = `<progress class="meter-bar activity-meter${barTone}" data-activity-bar="${esc(c.act_id)}" max="100"${barValAttr}${running ? "" : " hidden"} aria-label="Build progress for ${esc(c.title)}"></progress>`;
    const steerReceiptHtml = renderSteerReceipt(c.steer_status, c.act_id);
    const steerBuildBtn = running && !state.snap.shared_server && !isViewer()
      ? `<button type="button" class="quiet" data-steer-build="${esc(c.act_id)}" style="min-height:26px;padding:2px 8px;font-size:var(--text-xs)">Steer</button>`
      : "";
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
          <span class="meta" style="display:block">${c.number ? `${esc(c.kind)} #${esc(c.number)}` : `local ${esc(c.kind)}`} · ${esc(repoName(c.repo))} · ${esc(ago(c.updated))}</span>
        </span>
        <span class="chips">${blockedChip}${profileBadge}${c.ci && c.ci !== "none" ? chip("ci " + c.ci, ciTone) : ""}${c.review && c.review !== "none" ? chip(c.review, "review") : ""}${unresolvedBadge}</span>
        <span class="chev" aria-hidden="true"></span>
      </button>
      ${flowTrack(c)}
      ${readinessHtml}
      ${failureHtml}
      ${activityBarHtml}
      ${steerReceiptHtml}
      <div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        ${buttons}
        ${approveAndBuildBtn}
        <button type="button" class="quiet" data-preview-bundle="${esc(c.act_id)}">Bundle</button>
        ${repairCiBtn}
        <span class="activity" data-activity="${esc(c.act_id)}">${esc(actText)}</span>
        ${steerBuildBtn}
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
      <button type="button" class="quiet" data-sync-tracker${isViewer() ? ' disabled title="Viewer role is read-only"' : ""}>Sync Tracker</button>
      <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="sync-digest"> Digest</label>
      <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" id="sync-inbound-prs"> Inbound PRs</label>
      ${activeRepo ? `<button type="button" class="quiet" data-pr-triage="${esc(activeRepo)}">Triage PRs</button>` : ""}
      <button type="button" class="quiet" data-draft-all ${state.draftAllBusy || isViewer() ? "disabled" : ""}>Draft all specs</button>
      <input type="text" id="sync-scope" placeholder="Scope: owner/name" aria-label="Sync scope (optional)" style="min-width:190px;max-width:280px;flex:1">
    </div>
    ${repoPills}
    ${renderPipelineDag(contribs)}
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
            ${field("Profile", `<select name="profile">${options(choices.spec_profile || ["standard", "micro"], "standard")}</select>`)}
          </div>
          ${field("Description", `<textarea name="description" placeholder="What and why. No private strategy."></textarea>`)}
          ${field("Acceptance criteria", `<textarea name="criteria" placeholder="One acceptance criterion per line"></textarea>`)}
          <div><button class="primary" type="submit" ${repos.length ? "" : "disabled"}>Add to local cache</button></div>
        </form>`, "repos-add-spec")}`;
}
function contributionDetail(data, title, id) {
  const flow = data.flow || {};
  const done = flow.stage === "merged" || flow.stage === "closed";
  const actId = flow.act_id || data.id || id;
  const stage = flow.stage || "";
  const primary = (flow.actions || []).map(a =>
    renderActionButton(a, actId, title)).join("");
  const approveAndBuild = stage === "drafted" && !state.snap.shared_server
    ? `<button type="button" class="quiet" data-approve-and-build="${esc(actId)}" data-title="${esc(title)}">Approve &amp; Build</button>`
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
  if (ss) {
    const profileTag = (ss.profile === "micro" || metaFields.profile === "micro") ? chip("micro", "doing") : "";
    if (profileTag) {
      approvalHeader = approvalHeader.replace('<div class="chips">', `<div class="chips">${profileTag}`);
    }
  }
  const review = ["built", "published"].includes(stage)
    ? `<button type="button" class="quiet" data-review="${esc(actId)}">Review</button><label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-review-independent> Independent</label>` : "";
  const viewDiff = ["built", "published"].includes(stage) && !state.snap.shared_server
    ? `<button type="button" class="quiet" data-build-diff="${esc(actId)}">View diff</button>` : "";
  const testQuality = ["built", "published"].includes(stage) && !state.snap.shared_server
    ? `<button type="button" class="quiet" data-test-quality="${esc(actId)}">Test quality</button><button type="button" class="quiet" data-test-quality-sarif="${esc(actId)}">SARIF</button>` : "";
  const redraft = metaFields.kind === "issue" && stage && !done
    ? `<button type="button" class="quiet" data-action="redraft" data-id="${esc(sourceId)}" data-title="${esc(title)}">Redraft</button>` : "";
  const hasLargeSpec = Boolean(ss && Array.isArray(ss.gate_warnings) && ss.gate_warnings.includes("large-spec"));
  const splitSpecBtn = metaFields.kind === "issue" && !done && !isViewer()
    ? `<button type="button" class="${hasLargeSpec ? "primary" : "quiet"}" data-spec-split="${esc(actId)}" data-title="${esc(title)}">Split into slices</button><label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-split-dag> Fan-out DAG</label><label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-split-stack> Stacked branches</label>` : "";
  const rejectSpec = metaFields.kind === "issue" && !done && !isViewer()
    ? `<button type="button" class="danger" data-spec-reject="${esc(targetId)}" data-title="${esc(title)}">Reject &amp; remember dead-end</button>` : "";
  const fileUpstream = metaFields.kind === "issue" && !metaFields.url
    ? `<span class="inline" style="gap:4px;margin:0"><input type="text" data-file-issue-labels aria-label="GitHub labels (comma-separated)" placeholder="labels (optional)" style="width:150px"><button type="button" class="quiet" data-file-issue="${esc(targetId)}" data-title="${esc(title)}">File upstream</button></span>` : "";
  const pipe = (state.snap.pipeline || []).find(x => x.act_id === actId) || {};
  const repoId = pipe.repo || metaFields.repo || flow.repo || "";
  const repoObj = (state.snap.repos || []).find(r => r.id === repoId);
  const isOwnRepo = Boolean(repoObj && repoObj.kind === "own");
  const hasPublish = (flow.actions || []).some(a => a.key === "publish");
  const includeProofCtl = isOwnRepo && hasPublish && !state.snap.shared_server
    ? `<label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-include-proof> Include proof in PR</label>`
    : "";
  const proofChip = data.proof
    ? chip(data.proof.ok ? "Proof verified" : "Proof failed", data.proof.ok ? "done" : "fail")
    : "";
  const ceiling = repoCeiling(repoId);
  const failureHtml = failureRecoveryBanner(flow.last_failure || data.last_failure, actId, repoId, title);
  const choices = state.snap.choices || {};
  const dependsVal = Array.isArray(metaFields.depends_on)
    ? metaFields.depends_on.join(", ")
    : (metaFields.depends_on || "");
  const flowBlocked = Array.isArray(flow.unmet_dependencies) ? flow.unmet_dependencies : [];
  const blockedDetailChip = flowBlocked.length
    ? chip("Blocked by " + flowBlocked.join(", "), "fail")
    : "";
  const contribFields = `
    <details style="margin-top:10px">
      <summary class="meta">Fields</summary>
      <div class="inline" style="margin-top:8px;flex-wrap:wrap">
        <label class="meta">State <select data-set-contrib data-id="${esc(targetId)}" data-field="state">${options(choices.contrib_state || ["open", "closed", "merged"], metaFields.state || "open")}</select></label>
        <label class="meta">CI <select data-set-contrib data-id="${esc(targetId)}" data-field="ci">${options(choices.contrib_ci || ["none", "pending", "pass", "fail"], metaFields.ci || "none")}</select></label>
        <label class="meta">Review <select data-set-contrib data-id="${esc(targetId)}" data-field="review">${options(choices.contrib_review || ["none", "requested", "approved", "changes"], metaFields.review || "none")}</select></label>
        <label class="meta">Role <select data-set-contrib data-id="${esc(targetId)}" data-field="role">${options(choices.contrib_role || ["author", "assignee", "reviewer"], metaFields.role || "author")}</select></label>
        <label class="meta">Method <select data-set-contrib data-id="${esc(targetId)}" data-field="method">${options(choices.method || ["spec-kit", "builtin"], metaFields.method || "spec-kit")}</select></label>
        <label class="meta">Profile <select data-set-contrib data-id="${esc(targetId)}" data-field="profile">${options(choices.spec_profile || ["standard", "micro"], metaFields.profile || "standard")}</select></label>
      </div>
      <div class="inline fields" style="margin-top:8px;margin-bottom:0">
        ${field("Depends on <span class=\"meta\">comma-separated IDs</span>", `<input type="text" data-set-contrib data-id="${esc(targetId)}" data-field="depends_on" value="${esc(dependsVal)}" placeholder="contribution-..." style="min-width:260px">`)}
      </div>
      ${state.snap.shared_server ? "" : `<div class="inline fields" style="margin-top:8px;margin-bottom:0">
        ${field("Acceptance command <span class=\"meta\">optional</span>", `<input type="text" data-set-contrib data-id="${esc(targetId)}" data-field="acceptance" value="${esc(metaFields.acceptance || "")}" placeholder="e.g. python -m unittest tests.test_feature" style="min-width:260px">`)}
        ${metaFields.acceptance ? field("Checkout path <span class=\"meta\">optional</span>", `<input type="text" data-acceptance-path value="" placeholder="repo code_path" style="min-width:160px">`) : ""}
        ${metaFields.acceptance ? `<button type="button" class="quiet" data-run-acceptance="${esc(targetId)}">Run acceptance</button>` : ""}
      </div>`}
    </details>`;
  const result = state.results[actId];
  const addrSummary = (result && result.addressSummary) || flow.last_address || null;
  const reviewSummary = result && result.reviewResult ? renderReviewResult(result.reviewResult) : "";
  const resultNote = addrSummary
    ? renderAddressSummary(addrSummary)
    : (reviewSummary ? "" : (result ? `<div class="result-note ${result.ok ? "ok" : "bad"}" role="status">${esc(result.text)}</div>` : ""));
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
        ${field("Flaky retries", `<input type="number" name="flaky_retries" data-flaky-retries min="0" max="5" placeholder="1" style="width:5.5em">`)}
        ${field("Autonomy", `<select name="reach" aria-label="Autonomy (repo limit: ${esc(reachChip(ceiling))})">${reachOptions(state.snap.choices.factory_reach, ceiling)}</select>`)}
        ${field("Steer note <span class=\"meta\">optional</span>", `<input type="text" name="steer" placeholder="Mid-build operator amendment" style="min-width:220px">`)}
      </div>
      <div class="inline" style="margin-top:4px;margin-bottom:0">
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="resume"> Resume</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="retry"> Retry</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="wait"> Wait CI</label>
        <label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" name="no_push" data-no-push> Local only (no push)</label>
        <button type="button" class="quiet" data-assemble="${esc(actId)}">Preview bundle</button>
        ${!state.snap.shared_server && !isViewer() ? `<button type="button" class="quiet" data-steer-build="${esc(actId)}">Steer</button>` : ""}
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
          ${blockedDetailChip}
          ${proofChip}
          ${primary}
          ${includeProofCtl}
          ${approveAndBuild}
          ${viewDiff}
          ${testQuality}
          ${review}
          ${redraft}
          ${splitSpecBtn}
          ${rejectSpec}
          ${fileUpstream}
        </div>
        ${failureHtml}
        ${renderSteerReceipt(flow.steer_status, actId)}
        ${resultNote}
        <div data-review-slot>${reviewSummary}</div>
        <div class="diff-viewer" data-diff-panel hidden></div>
        ${buildOptions}
        ${contribFields}
        <details style="margin-top:10px">
          <summary class="meta">Edit spec</summary>
          <form id="save-spec" data-id="${esc(data.id || id)}" data-expected-updated="${esc(data.updated || "")}" data-expected-sha="${esc(data.content_sha || "")}" style="margin-top:8px">
            <textarea name="body" aria-label="Public spec body">${esc(data.body || "")}</textarea>
            <div><button class="primary" type="submit">Save</button></div>
          </form>
          <p class="meta" style="margin-top:6px">Public file. Private strategy belongs in a document, not here.</p>
        </details>
      </div>
      <pre class="build-log" data-log hidden></pre>
    </div>`;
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
  document.querySelectorAll("[data-card-approve-build]").forEach(b => {
    b.hidden = b.dataset.cardApproveBuild === state.detailId;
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
function parseDiffSections(raw) {
  const text = String(raw || "").replace(/\r?\n$/, "");
  if (!text) return [];
  const lines = text.split(/\r?\n/);
  const hasGitHeader = lines.some(l => l.startsWith("diff --git "));
  if (!hasGitHeader) {
    return [{
      filePath: "",
      lines,
      adds: lines.filter(l => l.startsWith("+") && !l.startsWith("+++ ")).length,
      dels: lines.filter(l => l.startsWith("-") && !l.startsWith("--- ")).length,
    }];
  }
  const sections = [];
  let current = null;
  for (const line of lines) {
    const gitMatch = line.match(/^diff --git a\/(.+?) b\/(.+)$/);
    if (gitMatch) {
      current = { filePath: gitMatch[2], lines: [line], adds: 0, dels: 0 };
      sections.push(current);
      continue;
    }
    if (!current) {
      current = { filePath: "", lines: [], adds: 0, dels: 0 };
      sections.push(current);
    }
    current.lines.push(line);
    if (line.startsWith("+++ b/")) {
      current.filePath = line.slice(6);
    } else if (line.startsWith("+") && !line.startsWith("+++ ")) {
      current.adds += 1;
    } else if (line.startsWith("-") && !line.startsWith("--- ")) {
      current.dels += 1;
    }
  }
  return sections;
}
function renderDiffNoteItem(note, cid, canAnnotate) {
  const n = note || {};
  const resolved = Boolean(n.resolved);
  const badge = chip(
    resolved
      ? ("Resolved" + (n.resolved_commit ? " · " + String(n.resolved_commit).slice(0, 7) : ""))
      : "Open",
    resolved ? "done" : "doing"
  );
  const delBtn = (canAnnotate && n.id)
    ? `<button type="button" class="quiet" data-delete-diff-note="${esc(cid)}" data-note-id="${esc(n.id)}" style="min-height:22px;padding:1px 6px;font-size:var(--text-xs)">Delete</button>`
    : "";
  const who = n.actor ? ` · ${esc(n.actor)}` : "";
  return `<div class="diff-note-item ${resolved ? "is-resolved" : ""}" data-diff-note-id="${esc(n.id || "")}">
    <div class="diff-note-meta">
      <span><code>${esc(n.path || "")}:${esc(n.line || "")}</code>${who}</span>
      <span class="chips" style="display:inline-flex;align-items:center;gap:6px">${badge}${delBtn}</span>
    </div>
    <div class="diff-note-body">${esc(n.body || "")}</div>
  </div>`;
}
function renderDiffLines(lines, filePath, cid, canAnnotate) {
  let newLine = null;
  return lines.map((line, idx) => {
    let cls = "diff-ctx";
    if (line.startsWith("diff --git ") || line.startsWith("index ") || line.startsWith("--- ") || line.startsWith("+++ ")) {
      cls = "diff-file";
    } else if (line.startsWith("@@")) {
      cls = "diff-hunk";
      const m = line.match(/^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@/);
      if (m) newLine = Number(m[1]);
    } else if (line.startsWith("+")) {
      cls = "diff-add";
    } else if (line.startsWith("-")) {
      cls = "diff-del";
    }
    let targetLine = null;
    let lnLabel = String(idx + 1);
    if (cls === "diff-add" || cls === "diff-ctx") {
      if (newLine != null && newLine > 0) {
        targetLine = newLine;
        lnLabel = String(targetLine);
        newLine += 1;
      }
    } else if (cls === "diff-del" && newLine != null) {
      lnLabel = "−";
    }
    const triggerBtn = (canAnnotate && filePath && targetLine != null && (cls === "diff-add" || cls === "diff-ctx"))
      ? `<button type="button" class="diff-note-trigger" data-add-diff-note="${esc(cid)}" data-path="${esc(filePath)}" data-line="${esc(targetLine)}" title="Add local review note at ${esc(filePath)}:${esc(targetLine)}" aria-label="Add review note at ${esc(filePath)} line ${esc(targetLine)}">+</button>`
      : "";
    let lineHtml;
    if ((cls === "diff-add" || cls === "diff-del" || cls === "diff-ctx") && line.length > 0 && (line[0] === "+" || line[0] === "-" || line[0] === " ")) {
      lineHtml = esc(line[0]) + highlightCodeLine(line.slice(1), filePath);
    } else if (cls === "diff-ctx") {
      lineHtml = highlightCodeLine(line, filePath);
    } else {
      lineHtml = esc(line);
    }
    return `<span class="diff-line ${cls}">${triggerBtn}<span class="diff-ln" aria-hidden="true">${esc(lnLabel)}</span>${lineHtml}</span>`;
  }).join("");
}
function renderPipelineDag(items) {
  const list = Array.isArray(items) ? items : [];
  const withDeps = list.filter(c => Array.isArray(c.depends_on) && c.depends_on.length > 0);
  if (!withDeps.length) return "";
  const idSet = new Set();
  const depMap = new Map();
  for (const c of withDeps) {
    const cid = c.id || c.act_id;
    idSet.add(cid);
    const deps = [];
    for (const d of c.depends_on) {
      idSet.add(d);
      deps.push(d);
    }
    depMap.set(cid, deps);
  }
  // Topological depth rank computation (cycle-safe)
  const rankById = new Map();
  const computeRank = (id, visiting) => {
    if (rankById.has(id)) return rankById.get(id);
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const deps = depMap.get(id) || [];
    let rank = 0;
    for (const d of deps) {
      rank = Math.max(rank, computeRank(d, visiting) + 1);
    }
    visiting.delete(id);
    rankById.set(id, rank);
    return rank;
  };
  for (const id of idSet) computeRank(id, new Set());

  const columns = new Map();
  let maxRank = 0;
  for (const id of idSet) {
    const r = rankById.get(id) || 0;
    if (r > maxRank) maxRank = r;
    if (!columns.has(r)) columns.set(r, []);
    columns.get(r).push(id);
  }
  const nodeW = 184;
  const nodeH = 40;
  const colGap = 44;
  const rowGap = 24;
  const padX = 16;
  const padY = 16;
  let maxRows = 1;
  for (const ids of columns.values()) {
    if (ids.length > maxRows) maxRows = ids.length;
  }
  const totalContentH = maxRows * nodeH + Math.max(0, maxRows - 1) * rowGap;
  const nodes = [];
  for (let r = 0; r <= maxRank; r += 1) {
    const colIds = columns.get(r) || [];
    const colH = colIds.length * nodeH + Math.max(0, colIds.length - 1) * rowGap;
    const offsetY = padY + Math.floor((totalContentH - colH) / 2);
    colIds.forEach((id, rowIdx) => {
      const obj = list.find(c => (c.id || c.act_id) === id);
      const title = (obj && obj.title ? obj.title : id).slice(0, 26);
      const done = obj && (obj.stage === "merged" || obj.stage === "closed");
      const blocked = obj && Array.isArray(obj.blocked_by) && obj.blocked_by.length > 0;
      const stroke = done ? "var(--color-ok)" : (blocked ? "var(--color-accent)" : "var(--color-cool)");
      nodes.push({
        id,
        title,
        rank: r,
        x: padX + r * (nodeW + colGap),
        y: offsetY + rowIdx * (nodeH + rowGap),
        stroke,
      });
    });
  }
  const byId = new Map(nodes.map(n => [n.id, n]));
  const edges = [];
  for (const c of withDeps) {
    const to = byId.get(c.id || c.act_id);
    if (!to) continue;
    for (const depId of c.depends_on) {
      const from = byId.get(depId);
      if (from) edges.push([from, to]);
    }
  }
  const height = Math.max(82, totalContentH + padY * 2 + 8);
  const width = Math.max(240, (maxRank + 1) * nodeW + maxRank * colGap + padX * 2 + 8);
  const edgeSvg = edges.map(([a, b]) => {
    const x1 = a.x + nodeW;
    const y1 = a.y + nodeH / 2;
    const x2 = b.x;
    const y2 = b.y + nodeH / 2;
    const dx = Math.max(24, Math.abs(x2 - x1) * 0.5);
    const cx1 = x1 + dx;
    const cx2 = x2 - dx;
    return `<path d="M ${x1} ${y1} C ${cx1} ${y1}, ${cx2} ${y2}, ${x2} ${y2}" fill="none" stroke="var(--color-rule-2)" stroke-width="1.5" marker-end="url(#dag-arrow)" />`;
  }).join("");
  const nodeSvg = nodes.map(n =>
    `<g data-toggle-contrib="${esc(n.id)}" role="button" tabindex="0" style="cursor:pointer"><rect x="${n.x}" y="${n.y}" width="${nodeW}" height="${nodeH}" rx="6" fill="var(--color-paper-3)" stroke="${n.stroke}" stroke-width="1.5" /><text x="${n.x + 10}" y="${n.y + 24}" fill="var(--color-ink)" font-size="11" font-family="var(--font-display)">${esc(n.title)}</text></g>`
  ).join("");
  return `<div class="dag-panel" id="pipeline-dag" aria-label="Spec dependency graph">
    <div class="meta" style="margin-bottom:6px"><strong>Spec dependency DAG</strong> (${nodes.length} slices, ${edges.length} link${edges.length === 1 ? "" : "s"}, ${maxRank + 1} rank${maxRank === 0 ? "" : "s"})</div>
    <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="Spec dependency graph">
      <defs><marker id="dag-arrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto"><path d="M0,0 L0,6 L7,3 z" fill="var(--color-rule-2)" /></marker></defs>
      ${edgeSvg}${nodeSvg}
    </svg>
  </div>`;
}
function highlightCodeLine(line, filePath) {
  const ext = String(filePath || "").split(".").pop().toLowerCase();
  const raw = String(line || "");
  if (!["py", "js", "ts", "mjs", "jsx", "tsx", "go", "rs", "sh", "json", "yml", "yaml"].includes(ext)) {
    return esc(raw);
  }
  const tokenRe = /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(#.*$|\/\/.*$)|\b(def|class|return|import|from|if|elif|else|for|while|try|except|with|as|async|await|const|let|var|function|export|true|false|null|None|True|False|fn|pub|struct|func)\b|\b(\d+(?:\.\d+)?)\b/g;
  let out = "";
  let last = 0;
  let m;
  while ((m = tokenRe.exec(raw)) !== null) {
    if (m.index > last) out += esc(raw.slice(last, m.index));
    if (m[1] !== undefined) out += `<span class="syn-str">${esc(m[1])}</span>`;
    else if (m[2] !== undefined) out += `<span class="syn-com">${esc(m[2])}</span>`;
    else if (m[3] !== undefined) out += `<span class="syn-kw">${esc(m[3])}</span>`;
    else if (m[4] !== undefined) out += `<span class="syn-num">${esc(m[4])}</span>`;
    last = tokenRe.lastIndex;
  }
  if (last < raw.length) out += esc(raw.slice(last));
  return out;
}
function highlightIntraLinePair(delText, addText, filePath) {
  const aStr = String(delText ?? "");
  const bStr = String(addText ?? "");
  if (aStr === bStr) {
    const hi = highlightCodeLine(aStr, filePath);
    return { delHtml: hi, addHtml: hi };
  }
  const tokRe = /[A-Za-z0-9_]+|\s+|[^\sA-Za-z0-9_]/g;
  const aToks = aStr.match(tokRe) || [];
  const bToks = bStr.match(tokRe) || [];
  const aChanged = new Array(aToks.length).fill(true);
  const bChanged = new Array(bToks.length).fill(true);

  let pre = 0;
  while (pre < aToks.length && pre < bToks.length && aToks[pre] === bToks[pre]) {
    aChanged[pre] = false;
    bChanged[pre] = false;
    pre += 1;
  }
  let suf = 0;
  while (
    suf < aToks.length - pre &&
    suf < bToks.length - pre &&
    aToks[aToks.length - 1 - suf] === bToks[bToks.length - 1 - suf]
  ) {
    aChanged[aToks.length - 1 - suf] = false;
    bChanged[bToks.length - 1 - suf] = false;
    suf += 1;
  }

  const aMidLen = aToks.length - pre - suf;
  const bMidLen = bToks.length - pre - suf;
  if (aMidLen > 0 && bMidLen > 0 && aMidLen <= 160 && bMidLen <= 160) {
    const cols = bMidLen + 1;
    const dp = new Uint16Array((aMidLen + 1) * cols);
    for (let i = aMidLen - 1; i >= 0; i--) {
      const aVal = aToks[pre + i];
      const row = i * cols;
      const nextRow = (i + 1) * cols;
      for (let j = bMidLen - 1; j >= 0; j--) {
        if (aVal === bToks[pre + j]) {
          dp[row + j] = dp[nextRow + j + 1] + 1;
        } else {
          const down = dp[nextRow + j];
          const right = dp[row + j + 1];
          dp[row + j] = down >= right ? down : right;
        }
      }
    }
    let i = 0;
    let j = 0;
    while (i < aMidLen && j < bMidLen) {
      if (aToks[pre + i] === bToks[pre + j]) {
        aChanged[pre + i] = false;
        bChanged[pre + j] = false;
        i += 1;
        j += 1;
      } else if (dp[(i + 1) * cols + j] >= dp[i * cols + j + 1]) {
        i += 1;
      } else {
        j += 1;
      }
    }
  }

  const renderRuns = (toks, flags) => {
    let html = "";
    let idx = 0;
    while (idx < toks.length) {
      const changed = flags[idx];
      let run = toks[idx];
      idx += 1;
      while (idx < toks.length && flags[idx] === changed) {
        run += toks[idx];
        idx += 1;
      }
      const hi = highlightCodeLine(run, filePath);
      html += changed ? `<mark class="diff-word">${hi}</mark>` : hi;
    }
    return html;
  };

  return {
    delHtml: renderRuns(aToks, aChanged),
    addHtml: renderRuns(bToks, bChanged),
  };
}
function diffRepoCodePath(data, cid) {
  if (data && data.code_path) return String(data.code_path);
  const snap = state.snap || {};
  const contribs = [...(snap.pipeline || []), ...(snap.contributions || [])];
  const item = contribs.find(c => c && (c.act_id === cid || c.id === cid));
  const repoId = (data && data.repo) || (item && item.repo) || "";
  if (!repoId) return "";
  const repo = (snap.repos || []).find(r => r && r.id === repoId);
  return (repo && repo.code_path) ? String(repo.code_path) : "";
}
function renderDiffSplit(lines, filePath, cid = "", canAnnotate = false) {
  const rows = [];
  let oldLn = 0;
  let newLn = 0;
  const dels = [];
  const adds = [];
  const noteBtn = (ln) => (canAnnotate && filePath && ln)
    ? `<button type="button" class="diff-note-trigger" data-add-diff-note="${esc(cid)}" data-path="${esc(filePath)}" data-line="${esc(ln)}" title="Add local review note at ${esc(filePath)}:${esc(ln)}" aria-label="Add review note at ${esc(filePath)} line ${esc(ln)}">+</button>`
    : "";
  const flush = () => {
    const n = Math.max(dels.length, adds.length);
    const pairedBlock = dels.length > 0 && dels.length === adds.length;
    for (let i = 0; i < n; i++) {
      const d = dels[i];
      const a = adds[i];
      let dHtml = d ? highlightCodeLine(d.text, filePath) : "";
      let aHtml = a ? highlightCodeLine(a.text, filePath) : "";
      if (pairedBlock && d && a) {
        const pair = highlightIntraLinePair(d.text, a.text, filePath);
        dHtml = pair.delHtml;
        aHtml = pair.addHtml;
      }
      const trigger = a ? noteBtn(a.ln) : "";
      rows.push(`<tr><td class="diff-ln-cell">${d ? esc(String(d.ln)) : ""}</td><td class="${d ? "diff-del" : ""}">${dHtml}</td><td class="diff-ln-cell">${a ? esc(String(a.ln)) : ""}</td><td class="${a ? "diff-add" : ""}">${trigger}${aHtml}</td></tr>`);
    }
    dels.length = 0;
    adds.length = 0;
  };
  for (const line of lines) {
    if (line.startsWith("diff --git ") || line.startsWith("index ") || line.startsWith("--- ") || line.startsWith("+++ ")) continue;
    if (line.startsWith("@@")) {
      flush();
      const m = line.match(/^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@/);
      if (m) { oldLn = Number(m[1]); newLn = Number(m[2]); }
      rows.push(`<tr><td colspan="4" class="diff-hunk">${esc(line)}</td></tr>`);
      continue;
    }
    if (line.startsWith("-")) {
      dels.push({ ln: oldLn || "", text: line.slice(1) });
      if (oldLn) oldLn += 1;
    } else if (line.startsWith("+")) {
      adds.push({ ln: newLn || "", text: line.slice(1) });
      if (newLn) newLn += 1;
    } else {
      flush();
      const txt = line.startsWith(" ") ? line.slice(1) : line;
      const hi = highlightCodeLine(txt, filePath);
      const trigger = noteBtn(newLn);
      rows.push(`<tr><td class="diff-ln-cell">${oldLn || ""}</td><td>${hi}</td><td class="diff-ln-cell">${newLn || ""}</td><td>${trigger}${hi}</td></tr>`);
      if (oldLn) oldLn += 1;
      if (newLn) newLn += 1;
    }
  }
  flush();
  return `<table class="diff-split" aria-label="Side-by-side diff"><tbody>${rows.join("")}</tbody></table>`;
}
function renderDiffPanel(el, data, cid = "") {
  if (cid) state.diffCache[cid] = data;
  const raw = String(data.diff || "");
  const allLines = raw ? raw.replace(/\r?\n$/, "").split(/\r?\n/) : [];
  const sections = parseDiffSections(raw);
  const canAnnotate = Boolean(cid) && !isViewer() && !(state.snap && state.snap.shared_server);
  const splitMode = state.diffLayout === "split";
  const localNotes = Array.isArray(data.local_notes) ? data.local_notes : [];
  const unresolvedNotes = localNotes.filter(n => !n.resolved);
  const sectionPaths = new Set(sections.map(s => s.filePath).filter(Boolean));
  const notesByFile = new Map();
  const topNotes = [];
  for (const n of localNotes) {
    if (n && n.path && sectionPaths.has(n.path)) {
      if (!notesByFile.has(n.path)) notesByFile.set(n.path, []);
      notesByFile.get(n.path).push(n);
    } else if (n) {
      topNotes.push(n);
    }
  }
  const jumpFiles = sections.filter(s => s.filePath);
  const viewedCount = jumpFiles.filter(s => state.diffViewed.has(s.filePath)).length;
  const jumpBar = jumpFiles.length
    ? `<div class="diff-file-jump" role="navigation" aria-label="Changed files">${jumpFiles.map(sec => {
        const fNotes = notesByFile.get(sec.filePath) || [];
        const fOpen = fNotes.filter(n => !n.resolved).length;
        const noteTag = fOpen ? ` · ${fOpen} note${fOpen === 1 ? "" : "s"}` : "";
        const vMark = state.diffViewed.has(sec.filePath) ? "✓ " : "";
        return `<button type="button" class="quiet diff-jump-btn" data-diff-jump="${esc(sec.filePath)}"><code>${vMark}${esc(sec.filePath)}</code> <span class="meta">+${sec.adds}/-${sec.dels}${noteTag}</span></button>`;
      }).join("")}</div>`
    : "";
  const addressLocalBtn = (canAnnotate && unresolvedNotes.length > 0)
    ? `<button type="button" class="primary" data-address-local="${esc(cid)}" style="min-height:26px;padding:2px 10px;font-size:var(--text-xs)">Address ${unresolvedNotes.length} local ${unresolvedNotes.length === 1 ? "note" : "notes"}</button>`
    : "";
  const defaultPath = jumpFiles.length ? jumpFiles[0].filePath : (data.file || "");
  const quickBar = canAnnotate
    ? `<div class="diff-note-bar">
        <input type="text" data-diff-note-path placeholder="file path (e.g. ctx/app.py)" value="${esc(defaultPath)}" aria-label="Note file path">
        <input type="number" data-diff-note-line min="1" value="1" aria-label="Note line number" style="width:5.5em">
        <input type="text" data-diff-note-body placeholder="Add local review note…" aria-label="Note comment">
        <button type="button" class="quiet" data-add-diff-note="${esc(cid)}">Add note</button>
        ${addressLocalBtn}
      </div>`
    : "";
  const topNotesHtml = topNotes.length
    ? `<div class="diff-notes-list diff-notes-top" data-diff-notes-top>${topNotes.map(n => renderDiffNoteItem(n, cid, canAnnotate)).join("")}</div>`
    : "";
  const sharedServer = Boolean(state.snap && state.snap.shared_server);
  const repoCodePath = sharedServer ? "" : diffRepoCodePath(data, cid);
  const filesHtml = sections.map(sec => {
    const bodyHtml = splitMode
      ? renderDiffSplit(sec.lines, sec.filePath, cid, canAnnotate)
      : `<pre class="diff-code"><code>${renderDiffLines(sec.lines, sec.filePath, cid, canAnnotate)}</code></pre>`;
    if (!sec.filePath) {
      return bodyHtml;
    }
    const fNotes = notesByFile.get(sec.filePath) || [];
    const fOpen = fNotes.filter(n => !n.resolved).length;
    const badge = fNotes.length
      ? chip(fOpen ? `${fOpen} open` : `${fNotes.length} resolved`, fOpen ? "doing" : "done")
      : "";
    const notesHtml = fNotes.length
      ? `<div class="diff-notes-list">${fNotes.map(n => renderDiffNoteItem(n, cid, canAnnotate)).join("")}</div>`
      : "";
    const isViewed = state.diffViewed.has(sec.filePath);
    const absFile = (!sharedServer && repoCodePath)
      ? `${repoCodePath.replace(/\\/g, "/").replace(/\/+$/, "")}/${String(sec.filePath).replace(/^\/+/, "")}`
      : "";
    const ideLinks = absFile
      ? `<a class="quiet diff-ide-link" href="vscode://file/${encodeURI(absFile)}" title="Open in VS Code">VS Code</a><a class="quiet diff-ide-link" href="cursor://file/${encodeURI(absFile)}" title="Open in Cursor">Cursor</a><a class="quiet diff-ide-link" href="zed://file/${encodeURI(absFile)}" title="Open in Zed">Zed</a>`
      : "";
    return `<details class="diff-file-group"${isViewed ? "" : " open"} data-diff-file="${esc(sec.filePath)}">
      <summary class="diff-file-head">
        <span><code>${esc(sec.filePath)}</code></span>
        <span class="chips" style="display:inline-flex;align-items:center;gap:6px">${ideLinks}<label class="meta" style="display:inline-flex;gap:4px;align-items:center"><input type="checkbox" data-diff-viewed="${esc(sec.filePath)}" data-diff-cid="${esc(cid)}"${isViewed ? " checked" : ""}> Viewed</label><span class="meta">+${sec.adds}/-${sec.dels}</span>${badge}</span>
      </summary>
      ${bodyHtml}
      ${notesHtml}
    </details>`;
  }).join("");
  const trunc = data.truncated ? chip("Truncated", "doing") : "";
  const statHtml = data.stat
    ? `<pre class="diff-stat"><code>${esc(data.stat)}</code></pre>`
    : `<div class="diff-stat"><span class="meta">No committed changes ahead of ${esc(data.base || "main")}.</span></div>`;
  const layoutBtn = `<button type="button" class="quiet" data-diff-layout="${splitMode ? "unified" : "split"}" data-diff-cid="${esc(cid)}" style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">${splitMode ? "Unified" : "Side-by-side"}</button>`;
  const collapseViewedBtn = jumpFiles.length > 1
    ? `<button type="button" class="quiet" data-diff-collapse-viewed style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">Collapse viewed</button><button type="button" class="quiet" data-diff-expand-all style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">Expand all</button>`
    : "";
  const refreshBtn = cid
    ? `<button type="button" class="quiet" data-diff-refresh="${esc(cid)}" style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">Refresh</button>`
    : "";
  const copyBtn = raw
    ? `<button type="button" class="quiet" data-copy="${esc(raw)}" data-copy-label="Diff" style="min-height:24px;padding:1px 8px;font-size:var(--text-xs)">Copy</button>`
    : "";
  const viewedTxt = jumpFiles.length ? ` · ${viewedCount}/${jumpFiles.length} viewed` : "";
  el.innerHTML = `
    <details class="diff-details" open>
      <summary class="diff-head">
        <span><code>${esc(data.branch || "")}</code> &larr; <code>${esc(data.base || "")}</code>${allLines.length ? ` · ${allLines.length} lines` : ""}${viewedTxt}${localNotes.length ? ` · ${unresolvedNotes.length}/${localNotes.length} local notes` : ""}</span>
        <span class="chips" style="display:inline-flex;align-items:center;gap:6px">${trunc}${layoutBtn}${collapseViewedBtn}${refreshBtn}${copyBtn}</span>
      </summary>
      ${statHtml}
      ${jumpBar}
      ${quickBar}
      ${topNotesHtml}
      ${filesHtml}
    </details>`;
}
