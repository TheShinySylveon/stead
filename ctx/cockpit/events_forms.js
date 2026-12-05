// Form submission, field change, drag-and-drop, keyboard, and DOM bootstrap.
async function fetchTimeline() {
  const qs = new URLSearchParams();
  if (state.timelineKind) qs.set("kind", state.timelineKind);
  if (state.timelineRepo) qs.set("repo", state.timelineRepo);
  if (state.timelineSince) qs.set("since", state.timelineSince);
  if (state.timelineGlobal) qs.set("global", "1");
  if (!qs.toString()) {
    state.timelineItems = null;
    render();
    return;
  }
  try {
    state.timelineItems = await api("/api/context/timeline?" + qs.toString());
  } catch (err) {
    toast(err.message);
  }
  render();
}
async function handleChange(event) {
  if (event.target.id === "timeline-kind") {
    state.timelineKind = event.target.value;
    await fetchTimeline();
    return;
  }
  if (event.target.id === "timeline-repo") {
    state.timelineRepo = event.target.value;
    await fetchTimeline();
    return;
  }
  if (event.target.id === "timeline-since") {
    state.timelineSince = event.target.value;
    await fetchTimeline();
    return;
  }
  if (event.target.id === "timeline-global") {
    state.timelineGlobal = !!event.target.checked;
    await fetchTimeline();
    return;
  }
  if (event.target.id === "qc-dest") {
    const isInbox = event.target.value === "inbox";
    const kindWrap = document.getElementById("qc-kind-wrap");
    const kindSel = document.getElementById("qc-kind");
    const projWrap = document.getElementById("qc-project-wrap");
    const projSel = document.getElementById("qc-project");
    const hasProjects = Boolean((state.snap && state.snap.projects || []).length);
    if (kindWrap) kindWrap.hidden = !isInbox;
    if (kindSel) kindSel.disabled = !isInbox;
    if (projWrap) projWrap.hidden = isInbox;
    if (projSel) projSel.disabled = isInbox || !hasProjects;
    return;
  }
  if (event.target.id === "wiki-search-global") {
    state.wikiSearchGlobal = !!event.target.checked;
    return;
  }
  const roleSel = event.target.closest("[data-account-role]");
  if (roleSel) {
    try {
      await api("/api/account/role", {method: "POST", body: JSON.stringify({name: roleSel.dataset.accountRole, role: roleSel.value})});
      toast(`Role for ${roleSel.dataset.accountRole} set to ${roleSel.value}`);
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  if (event.target.closest && event.target.closest("#new-factory") && event.target.name === "template") {
    const form = event.target.closest("#new-factory");
    const inputSel = form && form.querySelector('select[name="input"]');
    if (inputSel && event.target.value === "inbound-pr-triage") {
      inputSel.value = "repo";
    }
    return;
  }
  if (event.target.id === "task-project-filter") {
    state.taskProject = event.target.value;
    render();
    return;
  }
  const promoteSelect = event.target.closest("[data-promote] select");
  if (promoteSelect) {
    const form = promoteSelect.closest("[data-promote]");
    const factory = state.snap.factories.find(f => f.name === form.dataset.promote);
    const prod = factory && (factory.prompts || []).find(p => p.status === "production");
    const button = form.querySelector("[data-promote-button]");
    if (button) button.disabled = !!(prod && promoteSelect.value === prod.version);
    return;
  }
  const status = event.target.closest("[data-set-status]");
  const contrib = event.target.closest("[data-set-contrib]");
  try {
    if (status) {
      const id = status.dataset.id;
      const next = status.value;
      const prev = status.dataset.prev || "";
      await api("/api/task/status", {method: "POST", body: JSON.stringify({id, status: next})});
      await load();
      const moved = document.querySelector(`[data-set-status][data-id="${CSS.escape(id)}"]`);
      if (moved) moved.focus({ preventScroll: true });
      toast("Status saved", prev && prev !== next ? {
        undo: async () => {
          await api("/api/task/status", {method: "POST", body: JSON.stringify({id, status: prev})});
          await load();
          toast("Restored to " + prev);
        },
      } : undefined);
    } else if (event.target.closest("[data-set-repo]")) {
      const repo = event.target.closest("[data-set-repo]");
      const field = repo.dataset.field;
      const rawVal = repo.type === "checkbox" ? (repo.checked ? "on" : "off") : repo.value;
      const value = field === "trust_checks" && rawVal === "off" ? "" : rawVal;
      await api("/api/repo", {method: "POST", body: JSON.stringify({id: repo.dataset.id, [field]: value})});
      toast("Repo updated");
      if (field === "reach") {
        const desc = document.querySelector("#reader [data-reach-desc]");
        if (desc) desc.textContent = REACH_DESC[value] || "";
      }
      await load();
    } else if (event.target.closest("[data-set-repo-text]")) {
      const repo = event.target.closest("[data-set-repo-text]");
      await api("/api/repo", {method: "POST", body: JSON.stringify({id: repo.dataset.id, [repo.dataset.field]: repo.value})});
      const labels = {
        code_path: "Code path", default_branch: "Default branch", url: "Repo URL",
        notes: "Notes", worktree_setup: "Worktree setup", checks_cache_volumes: "Cache volumes",
        max_diff_lines: "Max diff lines", devcontainer_path: "Devcontainer path",
        lsp_command: "LSP command", tracker_in_progress_state: "Tracker in-progress state",
        tracker_done_state: "Tracker done state",
      };
      toast((labels[repo.dataset.field] || "Repo") + " saved");
      await load();
    } else if (event.target.closest("[data-model-role]")) {
      const sel = event.target.closest("[data-model-role]");
      await api("/api/model/role", {method: "POST", body: JSON.stringify({role: sel.dataset.modelRole, profile: sel.value})});
      toast("Role binding saved");
      await load();
    } else if (event.target.closest("[data-set-project]")) {
      const project = event.target.closest("[data-set-project]");
      const id = project.dataset.id;
      const next = project.value;
      const prev = project.dataset.prev || "";
      await api("/api/project/status", {method: "POST", body: JSON.stringify({id, status: next})});
      await load();
      const restored = document.querySelector(`[data-set-project][data-id="${CSS.escape(id)}"]`);
      if (restored) restored.focus({ preventScroll: true });
      toast("Project updated", prev && prev !== next ? {
        undo: async () => {
          await api("/api/project/status", {method: "POST", body: JSON.stringify({id, status: prev})});
          await load();
          toast("Restored to " + prev);
        },
      } : undefined);
    } else if (contrib) {
      await api("/api/contribution", {method: "POST", body: JSON.stringify({id: contrib.dataset.id, [contrib.dataset.field]: contrib.value})});
      toast("Contribution updated");
      await load();
    }
  } catch (err) {
    toast(err.message);
    await load();
  }
}

async function handleSubmit(event) {
  const form = event.target;
  if (form.matches("[data-eval-judge]")) {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    if (button.disabled) return;
    const {evalFactory: factory, evalJudge: caseId, version} = form.dataset;
    const runs = form.elements.runs.valueAsNumber;
    button.disabled = true;
    button.textContent = "Judging…";
    try {
      const result = await awaitTask(form.action, {
        factory, case: caseId, version, runs, async: true,
      }, "Eval judge");
      toast(result.verdict + ": " + result.reason);
    } catch (err) { toast(err.message); }
    try {
      const status = await api("/api/eval/status", {method: "POST", body: JSON.stringify({factory, version})});
      if (state.evals[factory]?.version === version) {
        state.evals[factory] = status;
        render();
      }
    } catch (err) { toast(err.message); }
    finally { button.disabled = false; button.textContent = "Judge"; }
    return;
  }
  const handled = form.id === "add-task" || form.id === "capture" || form.id === "add-project"
    || form.id === "add-document" || form.id === "add-meeting" || form.id === "add-repo"
    || form.id === "save-object" || form.id === "save-spec"
    || form.id === "add-spec" || form.id === "onboard" || form.id === "welcome"
    || form.id === "welcome-link-repo" || form.id === "welcome-model"
    || form.id === "notify-config-form" || form.id === "embeddings-config-form"
    || form.id === "otel-config-form" || form.id === "chatops-config-form" || form.id === "restore-backup-form"
    || form.id === "welcome-open-workspace-form" || form.id === "settings-open-workspace-form" || form.id === "welcome-restore-form"
    || form.id === "quick-capture-form" || form.id === "bundle-inspector-form"
    || form.id === "add-actor" || form.id === "use-actor" || form.id === "add-account" || form.id === "change-password" || form.id === "set-model" || form.id === "set-factory"
    || form.id === "add-model" || form.id === "add-slop-rule"
    || form.id === "new-factory" || form.id === "log-run" || form.id === "import-inbox" || form.dataset.promote
    || form.id === "wiki-request" || form.id === "wiki-search" || form.id === "wiki-auto-form" || form.id === "wiki-create-import-form"
    || form.dataset.factory || form.dataset.triage;
  if (!handled) return;
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form).entries());
  if (event.submitter && event.submitter.name) data[event.submitter.name] = event.submitter.value;
  const submitter = event.submitter;
  if (submitter) submitter.disabled = true;
  try {
    if (form.id === "add-task") {
      await api("/api/task", {method: "POST", body: JSON.stringify(data)});
      toast("Task added");
    } else if (form.id === "welcome") {
      const result = await api("/api/welcome", {method: "POST", body: JSON.stringify({
        title: data.title,
        url: data.url,
        deployment: data.deployment || "single",
        save_default: !!form.querySelector('input[name="save_default"]')?.checked,
      })});
      if (result.access_token) {
        state.welcomeInWizard = false;
        document.getElementById("main").innerHTML = `<div class="welcome">
          <h2>Shared server</h2>
          <p>${esc(result.next || "")}</p>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px">
            <code style="font-size:var(--text-base);font-weight:600;word-break:break-all">${esc(result.access_token)}</code>
            <button type="button" class="quiet" data-copy="${esc(result.access_token)}" data-copy-label="Access token">Copy token</button>
          </div>
          <p class="meta">Copy it now. It will not be shown again. This window stays on this computer until you start Docker.</p>
          <button type="button" class="primary" id="welcome-continue">Continue on this computer</button>
        </div>`;
        return;
      }
      toast("Project created");
      state.welcomeInWizard = true;
      state.welcomeProject = data.title || "";
      state.welcomeRepoId = result.repo || "";
      state.welcomeCodePath = "";
      state.welcomeRepoStatus = "";
      state.welcomeModelStatus = "";
      state.welcomeAgentSnippet = "";
      state.welcomeAgentHint = "";
      state.welcomeStep = 2;
      render();
      return;
    } else if (form.id === "welcome-open-workspace-form" || form.id === "settings-open-workspace-form") {
      const path = String(data.path || "").trim();
      if (!path) { toast("Enter an existing Stead workspace path"); return; }
      const saveDefault = !!form.querySelector('input[name="save_default"]')?.checked;
      const result = await api("/api/workspace/open", {
        method: "POST",
        body: JSON.stringify({path, save_default: saveDefault}),
      });
      state.welcomeInWizard = false;
      state.welcomeStep = 1;
      toast("Opened workspace: " + (result.root || path));
      await load();
      return;
    } else if (form.id === "welcome-restore-form") {
      const file = form.querySelector('input[type="file"]');
      if (!file || !file.files.length) { toast("Choose a Stead backup .zip archive first"); return; }
      const body = new FormData();
      body.append("archive", file.files[0]);
      body.append("passphrase_env", String(data.passphrase_env || "STEAD_BACKUP_PASSPHRASE").trim());
      if (form.querySelector('input[name="force"]')?.checked) body.append("force", "true");
      if (form.querySelector('input[name="include_private_config"]')?.checked) body.append("include_private_config", "true");
      if (form.querySelector('input[name="save_default"]')?.checked) body.append("save_default", "true");
      const res = await fetch("/api/restore/upload", {
        method: "POST",
        headers: {"X-Ctx-Token": TOKEN},
        body,
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(result.error || res.statusText);
      state.welcomeInWizard = false;
      state.welcomeStep = 1;
      toast("Restored " + (result.restored_files || 0) + " file(s) from backup");
      form.reset();
      await load();
      return;
    } else if (form.id === "welcome-link-repo") {
      const repoId = (data.repo_id || state.welcomeRepoId || "").trim();
      const codePath = (data.code_path || "").trim();
      if (!codePath) {
        toast("Enter a local repo path, or click Next to skip");
        return;
      }
      state.welcomeCodePath = codePath;
      const repoRes = await api("/api/repo", {method: "POST", body: JSON.stringify({id: repoId, code_path: codePath})});
      let msg = `Linked ${codePath}.`;
      if (repoRes && repoRes.detected_url) msg += ` Remote: ${repoRes.detected_url}.`;
      if (repoRes && repoRes.detected_branch) msg += ` Branch: ${repoRes.detected_branch}.`;
      if (repoRes && repoRes.imported_docs) msg += ` Imported ${repoRes.imported_docs} existing doc(s) into wiki.`;
      try {
        const det = await api("/api/repo/detect-checks", {method: "POST", body: JSON.stringify({repo: repoId, apply: true})});
        msg += det.command ? ` Detected checks: ${det.command}` : " No standard test command detected — you can set checks later in Repos.";
      } catch (detErr) {
        msg += ` (${detErr.message})`;
      }
      state.welcomeRepoStatus = msg;
      toast("Repo linked");
      render();
      return;
    } else if (form.id === "welcome-model") {
      const body = {provider: data.provider, name: data.name, base_url: data.base_url || ""};
      if ((data.api_key || "").trim()) body.api_key = data.api_key.trim();
      if ((data.api_key_env || "").trim()) body.api_key_env = data.api_key_env.trim();
      await api("/api/model", {method: "POST", body: JSON.stringify(body)});
      let msg = `Saved ${data.provider}/${data.name}.`;
      try {
        const res = await api("/api/model/test", {method: "POST", body: JSON.stringify({})});
        msg += ` Connection OK (${res.ms ?? res.latency_ms ?? 0} ms).`;
      } catch (testErr) {
        msg += ` Saved, but live test failed: ${testErr.message}`;
      }
      state.welcomeModelStatus = msg;
      toast("Model configured");
      render();
      return;
    } else if (form.id === "notify-config-form") {
      const fd = new FormData(form);
      const body = {
        desktop: !!form.querySelector('input[name="desktop"]')?.checked,
        bell: !!form.querySelector('input[name="bell"]')?.checked,
        webhook_kind: String(fd.get("webhook_kind") || "generic"),
        events: fd.getAll("events").map(String),
      };
      const urlVal = String(fd.get("webhook_url") || "").trim();
      if (urlVal) body.webhook_url = urlVal;
      await api("/api/notify/config", {method: "POST", body: JSON.stringify(body)});
      toast("Notification settings saved");
      await load();
      return;
    } else if (form.id === "embeddings-config-form") {
      const body = {
        enabled: !!form.querySelector('input[name="enabled"]')?.checked,
        provider: String(data.provider || "ollama"),
        model: String(data.model || "").trim(),
        base_url: String(data.base_url || "").trim(),
        key_env: String(data.key_env || "").trim(),
      };
      await api("/api/embeddings/config", {method: "POST", body: JSON.stringify(body)});
      toast("Embeddings settings saved");
      await load();
      return;
    } else if (form.id === "otel-config-form") {
      const body = {
        enabled: !!form.querySelector('input[name="enabled"]')?.checked,
        endpoint: String(data.endpoint || "").trim(),
        service_name: String(data.service_name || "").trim() || "stead",
        headers_env: String(data.headers_env || "").trim(),
        include_prompts: !!form.querySelector('input[name="include_prompts"]')?.checked,
      };
      await api("/api/otel/config", {method: "POST", body: JSON.stringify(body)});
      toast("Saved OpenTelemetry settings");
      await load();
      return;
    } else if (form.id === "chatops-config-form") {
      const enabled = !!form.querySelector('input[name="enabled"]')?.checked;
      await api("/api/chatops/config", {method: "POST", body: JSON.stringify({enabled})});
      toast(enabled ? "ChatOps enabled" : "ChatOps disabled");
      await load();
      return;
    } else if (form.id === "restore-backup-form") {
      const archive = String(data.archive || "").trim();
      if (!archive) {
        toast("Archive path is required");
        return;
      }
      const passphraseEnv = String(data.passphrase_env || "").trim() || "STEAD_BACKUP_PASSPHRASE";
      const force = !!form.querySelector('input[name="force"]')?.checked;
      const includePrivateConfig = !!form.querySelector('input[name="include_private_config"]')?.checked;
      if (!(await confirmDialog({
        title: "Restore workspace from backup?",
        message: `Restore "${archive}" into this workspace?${force ? " Existing files will be overwritten." : ""}${includePrivateConfig ? " stead.json will also be restored." : ""}`,
        confirmLabel: "Restore backup",
        danger: true,
      }))) return;
      const res = await api("/api/restore", {
        method: "POST",
        body: JSON.stringify({
          archive,
          passphrase_env: passphraseEnv,
          force,
          include_private_config: includePrivateConfig,
          confirm: true,
        }),
      });
      const restoredCount = res.restored_count ?? res.file_count ?? 0;
      const msg = `Restored ${restoredCount} file(s) from ${res.archive || archive}`;
      state.restoreResult = msg;
      const out = document.getElementById("restore-result");
      if (out) out.textContent = msg;
      toast("Backup restored");
      await load();
      return;
    } else if (form.id === "bundle-inspector-form") {
      const cid = form.dataset.bundleCid || (state.readerObj && state.readerObj.id) || "";
      const budget = Number(data.budget || "12000");
      if (!Number.isInteger(budget) || budget < 200) { toast("Budget must be an integer >= 200"); return; }
      const privEl = form.querySelector('[name="include_private"]');
      const includePrivate = Boolean(privEl && privEl.checked);
      if (cid) await openBundleInspector(cid, { budget, includePrivate });
      return;
    } else if (form.id === "quick-capture-form") {
      const dest = String(data.dest || "inbox");
      const title = String(data.title || "").trim();
      const body = String(data.body || "");
      const project = String(data.project || "");
      const kind = String(data.kind || "note");
      if (dest === "task") {
        await api("/api/task", {method: "POST", body: JSON.stringify({title, project, status: "to-do"})});
        if (project) {
          state.lastTriageProject = project;
          try { localStorage.setItem("stead_last_triage_project", project); } catch {}
        }
        toast("Task captured");
      } else if (dest === "document") {
        await api("/api/object", {method: "POST", body: JSON.stringify({type: "document", title, project, body})});
        if (project) {
          state.lastTriageProject = project;
          try { localStorage.setItem("stead_last_triage_project", project); } catch {}
        }
        toast("Document captured");
      } else {
        await api("/api/capture", {method: "POST", body: JSON.stringify({title, body, kind})});
        toast("Captured to Inbox");
      }
      const dlg = document.getElementById("modal");
      if (dlg && dlg.open) dlg.close();
      await load();
      return;
    } else if (form.id === "set-factory") {
      const body = {trigger: data.trigger, reach: data.reach};
      if (data.build_minutes) body.build_minutes = Number(data.build_minutes);
      if (data.max_builds_per_day !== "") body.max_builds_per_day = Number(data.max_builds_per_day);
      if (data.max_tokens_per_build !== "") body.max_tokens_per_build = Number(data.max_tokens_per_build);
      if (data.max_cost_per_build_usd !== "") body.max_cost_per_build_usd = Number(data.max_cost_per_build_usd);
      if (data.max_spend_per_day_usd !== "") body.max_spend_per_day_usd = Number(data.max_spend_per_day_usd);
      if (data.max_spend_per_month_usd !== "") body.max_spend_per_month_usd = Number(data.max_spend_per_month_usd);
      await api("/api/factory/defaults", {method: "POST", body: JSON.stringify(body)});
      toast("Factory default saved");
    } else if (form.id === "set-model") {
      const body = {provider: data.provider, name: data.name, base_url: data.base_url || ""};
      if (data.api_key) body.api_key = data.api_key;
      if (data.api_key_env) body.api_key_env = data.api_key_env;
      if (data.input_price !== "") body.input_price = Number(data.input_price);
      if (data.output_price !== "") body.output_price = Number(data.output_price);
      if (data.call_timeout) body.call_timeout = Number(data.call_timeout);
      if (data.context) body.context = Number(data.context);
      if (data.max_tokens) body.max_tokens = Number(data.max_tokens);
      const pcEl = form.querySelector('[name="prompt_caching"]');
      if (pcEl) body.prompt_caching = Boolean(pcEl.checked);
      await api("/api/model", {method: "POST", body: JSON.stringify(body)});
      toast("Model saved");
    } else if (form.id === "add-model") {
      const body = {profile: data.profile, provider: data.provider, name: data.name, base_url: data.base_url || ""};
      if (data.api_key) body.api_key = data.api_key;
      if (data.api_key_env) body.api_key_env = data.api_key_env;
      if (data.input_price !== "") body.input_price = Number(data.input_price);
      if (data.output_price !== "") body.output_price = Number(data.output_price);
      if (data.call_timeout) body.call_timeout = Number(data.call_timeout);
      if (data.context) body.context = Number(data.context);
      if (data.max_tokens) body.max_tokens = Number(data.max_tokens);
      const pcEl = form.querySelector('[name="prompt_caching"]');
      if (pcEl) body.prompt_caching = Boolean(pcEl.checked);
      await api("/api/model/add", {method: "POST", body: JSON.stringify(body)});
      toast("Profile saved");
    } else if (form.id === "add-slop-rule") {
      const advEl = form.querySelector('[name="advisory"]');
      const advisory = Boolean(advEl && advEl.checked);
      await api("/api/slop/rules/add", {method: "POST", body: JSON.stringify({
        id: data.id,
        extensions: data.extensions || "*",
        pattern: data.pattern,
        message: data.message,
        hard: !advisory,
      })});
      state.slopRules = await api("/api/slop/rules").catch(() => null);
      toast("Custom anti-slop rule added");
      form.reset();
    } else if (form.id === "use-actor") {
      await api("/api/actor/use", {method: "POST", body: JSON.stringify({id: data.id})});
      toast("Writing as " + data.id);
    } else if (form.id === "add-account") {
      const result = await api("/api/account", {method: "POST", body: JSON.stringify({name: data.name, actor: data.actor, role: data.role || "editor"})});
      state.accountPassword = result.password || "";
      state.accountName = result.name || data.name;
      toast("Sign-in added. Copy the password.");
      form.reset();
    } else if (form.id === "change-password") {
      await api("/api/account/password", {method: "POST", body: JSON.stringify({
        current_password: data.current_password || "",
        new_password: data.new_password || "",
      })});
      toast("Password updated");
      form.reset();
    } else if (form.id === "add-actor") {
      await api("/api/actor", {method: "POST", body: JSON.stringify(data)});
      toast("Actor added");
      form.reset();
    } else if (form.id === "new-factory") {
      const payload = {
        name: data.name || "",
        title: data.title || "",
        input: data.input || "project",
        template: data.template || "",
      };
      const result = await api("/api/factory/new", {method: "POST", body: JSON.stringify(payload)});
      toast("Created " + result.name + ". Next: Check evals, then Assemble shadow.");
      form.reset();
      await load();
    } else if (form.id === "log-run") {
      const result = await api("/api/run/log", {method: "POST", body: JSON.stringify(data)});
      toast("Logged run #" + result.id);
      form.reset();
      await load();
    } else if (form.id === "import-inbox") {
      const file = form.querySelector('input[type="file"]');
      if (!file || !file.files.length) { toast("Choose a file first"); return; }
      const body = new FormData();
      body.append("file", file.files[0]);
      const res = await fetch("/api/inbox/import", {
        method: "POST", headers: {"X-Ctx-Token": TOKEN}, body,
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(result.error || res.statusText);
      toast("Imported " + result.imported.length + " note(s)");
      form.reset();
      await load();
    } else if (form.dataset.promote) {
      const result = await api("/api/prompt/promote", {method: "POST", body: JSON.stringify({
        factory: form.dataset.promote, version: data.version,
      })});
      toast(result.version + " is production");
      await load();
    } else if (form.id === "wiki-search") {
      const q = String(data.q || "").trim();
      const globalEl = form.querySelector("#wiki-search-global");
      const globalFlag = globalEl ? !!globalEl.checked : !!state.wikiSearchGlobal;
      state.wikiSearchGlobal = globalFlag;
      state.wikiSearchQ = q;
      if (!q) {
        state.wikiSearchResults = null;
      } else {
        state.wikiSearchResults = await api(
          "/api/search?q=" + encodeURIComponent(q)
            + "&repo=" + encodeURIComponent(state.wikiRepo || "")
            + (globalFlag ? "&global=1" : ""),
        );
      }
      render();
      return;
    } else if (form.id === "add-mount") {
      const res = await api("/api/context/mount", {
        method: "POST",
        body: JSON.stringify({repo: String(data.repo || "").trim(), path: String(data.path || "").trim()}),
      });
      toast(`Mounted ${res.repo}`);
      try {
        const listed = await api("/api/context/mounts");
        state.mounts = listed.mounts || [];
      } catch {}
      form.reset();
    } else if (form.id === "wiki-auto-form") {
      const vault = String(data.obsidian_vault || "").trim();
      const archMap = !!form.querySelector('input[name="architecture_map"]')?.checked;
      await api("/api/wiki/auto", {
        method: "POST",
        body: JSON.stringify({
          obsidian_vault: vault,
          architecture_map: archMap,
          sync_now: true,
        }),
      });
      toast(vault ? "Saved Obsidian vault & synced wiki" : "Saved auto-wiki settings & synced");
      await load();
      return;
    } else if (form.id === "wiki-create-import-form") {
      const targetVal = String(data.target || "").trim();
      const title = String(data.title || "").trim();
      const source = String(data.source || "").trim();
      const overwrite = data.overwrite === "1";
      let project = "";
      let repo = "";
      if (targetVal.startsWith("project:")) project = targetVal.slice("project:".length);
      else if (targetVal.startsWith("repo:")) repo = targetVal.slice("repo:".length);
      if (project || repo) {
        if (source || repo) {
          const res = await api("/api/wiki/import", {
            method: "POST",
            body: JSON.stringify({project, repo, source, overwrite}),
          });
          toast(`Wiki imported: ${res.imported_count || 0} new, ${res.updated_count || 0} updated${res.conflict_count ? `, ${res.conflict_count} conflict(s)` : ""}`);
        } else {
          const res = await api("/api/wiki/create", {
            method: "POST",
            body: JSON.stringify({project, repo}),
          });
          toast(`Wiki ready: ${res.home || res.title || ""}`);
        }
      } else {
        if (!title) {
          toast("Enter a project title or choose an existing target space");
          return;
        }
        const res = await api("/api/wiki/create", {
          method: "POST",
          body: JSON.stringify({title, source, overwrite}),
        });
        toast(res.mode === "import"
          ? `Created ${res.title} & imported ${res.imported_count || 0} doc(s)`
          : `Created wiki for ${res.title || title}`);
      }
      form.reset();
      await load();
      return;
    } else if (form.id === "wiki-request") {
      const result = await api("/api/wiki/action", {method: "POST", body: JSON.stringify({
        action: "request", repo: form.dataset.repo, page: form.dataset.page,
        title: data.title, text: data.text,
      })});
      state.wikiRequestForm = false;
      toast("Request filed: " + result.title);
      state.wikiPageData = await api("/api/wiki?repo=" + encodeURIComponent(state.wikiRepo) +
        (state.wikiPath ? "&page=" + encodeURIComponent(state.wikiPath) : ""));
      state.wiki = await api("/api/wiki?repo=" + encodeURIComponent(state.wikiRepo));
    } else if (form.id === "onboard") {
      state.onboardResult = await api("/api/onboard", {method: "POST", body: JSON.stringify({
        title: data.title, kind: data.kind, url: data.url, path: data.path,
        method: data.method, integration: data.integration,
        no_specify: data.no_specify === "1",
        no_import_docs: data.no_import_docs === "1",
      })});
      toast("Onboarded " + state.onboardResult.project);
      form.reset();
    } else if (form.id === "add-project") {
      await api("/api/object", {method: "POST", body: JSON.stringify({type: "project", title: data.title, status: data.status})});
      toast("Project added");
      form.reset();
    } else if (form.id === "add-document" || form.id === "add-meeting") {
      await api("/api/object", {method: "POST", body: JSON.stringify({
        type: form.id === "add-document" ? "document" : "meeting",
        title: data.title, project: data.project, body: data.body,
      })});
      toast("Saved");
      form.reset();
    } else if (form.id === "add-repo") {
      await api("/api/object", {method: "POST", body: JSON.stringify({
        type: "repo", title: data.title, url: data.url, kind: data.kind, status: data.status,
      })});
      toast("Repo added");
      form.reset();
    } else if (form.id === "add-spec") {
      await api("/api/contribution/add", {method: "POST", body: JSON.stringify(data)});
      toast("Added to the local cache");
      form.reset();
    } else if (form.id === "save-object") {
      let expUpdated = form.dataset.expectedUpdated || "";
      let expSha = form.dataset.expectedSha || "";
      if (data.title && data.title !== form.dataset.origTitle) {
        const titleRes = await api("/api/title", {method: "POST", body: JSON.stringify({
          type: form.dataset.type, id: form.dataset.id, title: data.title,
          expected_updated: expUpdated, expected_sha: expSha,
        })});
        if (titleRes && titleRes.updated) expUpdated = titleRes.updated;
        if (titleRes && titleRes.content_sha) expSha = titleRes.content_sha;
      }
      await api("/api/object/body", {method: "POST", body: JSON.stringify({
        type: form.dataset.type, id: form.dataset.id, body: data.body,
        expected_updated: expUpdated, expected_sha: expSha,
      })});
      setReaderDirty(false);
      toast("Saved");
      await load();
      await openReader(form.dataset.type, form.dataset.id);
      return;
    } else if (form.id === "save-spec") {
      await api("/api/contribution/body", {method: "POST", body: JSON.stringify({
        id: form.dataset.id, body: data.body,
        expected_updated: form.dataset.expectedUpdated || "",
        expected_sha: form.dataset.expectedSha || "",
      })});
      setReaderDirty(false);
      toast("Public spec saved");
      const inDrawer = document.getElementById("reader").open;
      await load();
      if (inDrawer) await openReader("contribution", form.dataset.id);
      return;
    } else if (form.dataset.triage) {
      await api("/api/inbox/triage", {method: "POST", body: JSON.stringify({
        name: form.dataset.triage, type: data.type, project: data.project, title: data.title,
      })});
      if (data.project) {
        state.lastTriageProject = data.project;
        try { localStorage.setItem("stead_last_triage_project", data.project); } catch {}
      }
      toast("Filed into context");
    } else if (form.id === "capture") {
      await api("/api/capture", {method: "POST", body: JSON.stringify(data)});
      toast("Dropped in inbox");
      form.reset();
    } else {
      const payload = {factory: form.dataset.factory};
      if (form.dataset.needs === "project") payload.project = data.project;
      if (form.dataset.needs === "repo") payload.repo = data.repo;
      if (form.dataset.needs === "contribution") {
        payload.contribution = data.contribution;
        if (data.reach) payload.reach = data.reach;
      }
      if (data.generate === "1") payload.generate = true;
      const result = await api("/api/factory/run", {method: "POST", body: JSON.stringify(payload)});
      toast(result.generated ? "Draft " + result.output_path : "Shadow run " + result.run_id + " · " + result.run_dir);
    }
    await load();
  } catch (err) {
    toast(err.message);
  } finally {
    if (submitter) submitter.disabled = false;
  }
}

function initCockpitEvents() {
  if (typeof document === "undefined" || !document.body) return;
  if (
    document.head
    && typeof document.createElement === "function"
    && (typeof document.head.querySelector !== "function" || !document.head.querySelector('link[rel="manifest"]'))
  ) {
    const manifestLink = document.createElement("link");
    manifestLink.rel = "manifest";
    manifestLink.href = "/manifest.webmanifest";
    document.head.appendChild(manifestLink);
  }
  document.body.addEventListener("click", async (event) => {
    if (await handleUiClick(event)) return;
    await handlePipelineClick(event);
  });
  document.body.addEventListener("change", handleChange);
  document.body.addEventListener("submit", handleSubmit);
  const readerEl = document.getElementById("reader");
  if (readerEl) {
    readerEl.addEventListener("cancel", (event) => {
      if (state.dirty) {
        event.preventDefault();
        const notice = document.getElementById("reader-dirty-msg");
        if (notice) notice.classList.add("visible");
        closeReader(false);
      }
    });
    readerEl.addEventListener("close", () => {
      setReaderDirty(false);
      state.readerObj = null;
      state.readerMode = "read";
      if (state.lastFocus && state.lastFocus.isConnected && typeof state.lastFocus.focus === "function") {
        try { state.lastFocus.focus({ preventScroll: true }); } catch {}
      }
      state.lastFocus = null;
    });
  }
  document.addEventListener("input", (event) => {
    if (event.target.closest && event.target.closest("#save-object, #reader #save-spec") && (event.target.tagName === "TEXTAREA" || event.target.tagName === "INPUT")) {
      setReaderDirty(true);
    }
  });
  if (typeof HTMLDialogElement !== "undefined" && !("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dlg) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dlg of document.querySelectorAll("dialog")) {
      let pressedOutside = false;
      dlg.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dlg); });
      dlg.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dlg) && dlg.getAttribute("closedby") === "any") dlg.close();
      });
    }
  }
  const skipEl = document.querySelector(".skip");
  if (skipEl) skipEl.addEventListener("click", (event) => { event.preventDefault(); document.getElementById("content").focus(); });
  document.body.addEventListener("toggle", (event) => {
    const det = event.target;
    if (det && det.tagName === "DETAILS" && det.dataset.discloseKey) {
      if (det.open) state.openDetails.add(det.dataset.discloseKey);
      else state.openDetails.delete(det.dataset.discloseKey);
    }
  }, true);
  const qEl = document.getElementById("q");
  if (qEl) {
    qEl.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); runSearch(event.target.value.trim()); }
      if (event.key === "Escape" && event.target.value) {
        event.stopPropagation();
        event.target.value = ""; state.q = ""; clearSearch(); render();
      }
    });
    qEl.addEventListener("input", (event) => { state.q = event.target.value.trim().toLowerCase(); render(); });
  }
  const palEl = document.getElementById("palette");
  if (palEl) {
    palEl.addEventListener("input", (event) => {
      if (event.target.id === "palette-input") {
        state.paletteQ = event.target.value;
        state.paletteIdx = 0;
        renderPaletteList();
        if (typeof schedulePaletteSearch === "function") schedulePaletteSearch(state.paletteQ);
      }
    });
    palEl.addEventListener("keydown", async (event) => {
      const items = state._paletteItems || [];
      if (!items.length) return;
      const focused = event.target.closest("[data-palette-idx]");
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const current = focused ? Number(focused.dataset.paletteIdx) : state.paletteIdx;
        const step = event.key === "ArrowDown" ? 1 : -1;
        state.paletteIdx = (current + step + items.length) % items.length;
        renderPaletteList();
        if (focused) event.currentTarget.querySelector(`[data-palette-idx="${state.paletteIdx}"]`).focus();
      } else if (event.key === "Enter" && event.target.id === "palette-input" && !event.isComposing) {
        event.preventDefault();
        const chosen = items[state.paletteIdx];
        document.getElementById("palette").close();
        if (chosen && chosen.run) await chosen.run();
      }
    });
  }
  let _dragTask = null;
  document.body.addEventListener("dragstart", (event) => {
    const card = event.target.closest && event.target.closest("[data-task-drag]");
    if (!card) return;
    _dragTask = { id: card.dataset.taskDrag, prev: card.dataset.taskStatus || "" };
    card.classList.add("dragging");
    if (event.dataTransfer) { event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", _dragTask.id); }
  });
  document.body.addEventListener("dragend", (event) => {
    const card = event.target.closest && event.target.closest("[data-task-drag]");
    if (card) card.classList.remove("dragging");
    document.querySelectorAll(".col.drag-over").forEach(c => c.classList.remove("drag-over"));
    _dragTask = null;
  });
  document.body.addEventListener("dragover", (event) => {
    if (!_dragTask) return;
    const col = event.target.closest && event.target.closest("[data-drop-status]");
    if (!col) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    document.querySelectorAll(".col.drag-over").forEach(c => { if (c !== col) c.classList.remove("drag-over"); });
    col.classList.add("drag-over");
  });
  document.body.addEventListener("dragleave", (event) => {
    const col = event.target.closest && event.target.closest("[data-drop-status]");
    if (col && !col.contains(event.relatedTarget)) col.classList.remove("drag-over");
  });
  document.body.addEventListener("drop", async (event) => {
    if (!_dragTask) return;
    const col = event.target.closest && event.target.closest("[data-drop-status]");
    if (!col) return;
    event.preventDefault();
    col.classList.remove("drag-over");
    const { id, prev } = _dragTask;
    const next = col.dataset.dropStatus;
    _dragTask = null;
    if (!id || !next || next === prev) return;
    try {
      await api("/api/task/status", {method: "POST", body: JSON.stringify({id, status: next})});
      await load();
      toast("Moved to " + next, {
        undo: async () => {
          await api("/api/task/status", {method: "POST", body: JSON.stringify({id, status: prev})});
          await load();
          toast("Restored to " + prev);
        },
      });
    } catch (err) { toast(err.message); }
  });
  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      const pal = document.getElementById("palette");
      if (pal.open) pal.close();
      else if (!document.body.classList.contains("first-run")) openPalette();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      const form = event.target.closest && event.target.closest("#save-object, #save-spec, #quick-capture-form, #capture");
      if (form) {
        event.preventDefault();
        if (form.requestSubmit) form.requestSubmit();
        else form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
        return;
      }
    }
    const tab = event.target.closest && event.target.closest('.tablist [role="tab"]');
    if (tab && ["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      const list = tab.closest(".tablist");
      const tabs = Array.from(list.querySelectorAll('[role="tab"]'));
      const idx = tabs.indexOf(tab);
      let next = idx;
      if (event.key === "ArrowRight") next = (idx + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      if (next !== idx) { event.preventDefault(); tabs[next].click(); }
      return;
    }
    const inField = document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
    const rEl = document.getElementById("reader");
    const mEl = document.getElementById("modal");
    const pEl = document.getElementById("palette");
    const modalOpen = (rEl && rEl.open) || (mEl && mEl.open) || (pEl && pEl.open);
    if (event.key === "?" && !inField && !modalOpen) { event.preventDefault(); openShortcuts(); return; }
    if (event.key.toLowerCase() === "n" && !inField && !modalOpen && !event.ctrlKey && !event.metaKey && !event.altKey && !document.body.classList.contains("first-run")) {
      event.preventDefault();
      openQuickCapture();
      return;
    }
    if (event.key === "/" && (!document.activeElement || document.activeElement.id !== "q") && !inField && !modalOpen) {
      event.preventDefault();
      const qBox = document.getElementById("q");
      if (qBox) qBox.focus();
      return;
    }
    if (!inField && !modalOpen && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const k = String(event.key || "").toLowerCase();
      const now = Date.now();
      if (state._kbdPrefix === "g" && (now - state._kbdPrefixAt) < 900) {
        state._kbdPrefix = "";
        const map = { h: "home", p: "repos", w: "wiki", i: "inbox", t: "tasks", f: "factories", s: "settings" };
        if (map[k]) {
          event.preventDefault();
          go(map[k]);
          return;
        }
      } else if (k === "g") {
        state._kbdPrefix = "g";
        state._kbdPrefixAt = now;
      }
    }
  });
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("hashchange", async () => {
      const parsed = parseHash(location.hash);
      if (!parsed.view) return;
      if (parsed.view === "wiki") {
        const wikiChanged = parsed.wikiRepo !== state.wikiRepo || parsed.wikiPath !== state.wikiPath;
        state.wikiRepo = parsed.wikiRepo;
        state.wikiPath = parsed.wikiPath;
        if (state.view !== "wiki") {
          await go("wiki");
        } else if (wikiChanged) {
          if (state.wikiRepo) await openWiki(state.wikiRepo);
          else { state.wiki = null; state.wikiPageData = null; render(); }
        }
        return;
      }
      if (parsed.view !== state.view) await go(parsed.view);
    });
  }
}
if (!globalThis.__STEAD_NO_AUTO_LOAD) {
  initCockpitEvents();
  if (typeof location !== "undefined" && !location.hash) history.replaceState(null, "", "#home");
  load().catch(err => {
    const main = document.getElementById("main");
    if (main) main.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  });
}
