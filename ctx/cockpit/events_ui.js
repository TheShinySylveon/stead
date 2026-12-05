// Workspace, navigation, reader, wiki, inbox, improvements, doctor, and account click handlers.
async function handleUiClick(event) {
  const popItem = event.target.closest(".action-popover-item");
  if (popItem) {
    const pop = popItem.closest("[popover]");
    if (pop && typeof pop.hidePopover === "function") {
      try { pop.hidePopover(); } catch {}
    }
  }
  if (event.target.closest("#palette-open")) {
    openPalette();
    return true;
  }
  const palItem = event.target.closest("[data-palette-idx]");
  if (palItem) {
    const item = (state._paletteItems || [])[Number(palItem.dataset.paletteIdx)];
    document.getElementById("palette").close();
    if (item && item.run) await item.run();
    return true;
  }
  if (event.target.closest("#toast-undo")) {
    const fn = toast._undo;
    hideToast();
    try {
      if (fn) await fn();
    } catch (err) {
      toast("Undo failed: " + err.message);
    }
    return true;
  }
  if (event.target.closest("#nav-toggle")) {
    const sidebar = document.getElementById("sidebar");
    setMobileNav(!(sidebar && sidebar.classList.contains("nav-open")));
    return true;
  }
  if (event.target.closest("#toast-close")) {
    hideToast();
    return true;
  }
  const trustJump = event.target.closest("[data-trust-jump]");
  if (trustJump) {
    const dest = trustJump.dataset.trustJump;
    if (dest === "pipeline") {
      await go("repos", { reposTab: "pipeline" });
    } else if (dest === "spend") {
      state.settingsTab = "factory";
      await go("settings");
    } else if (dest === "attention") {
      const mode = typeof effectiveUiMode === "function" ? effectiveUiMode() : "simplified";
      if (mode === "advanced") await go("home");
      else await go("repos", { reposTab: "pipeline" });
    }
    return true;
  }
  const pipeRepo = event.target.closest("[data-pipeline-repo]");
  if (pipeRepo) {
    state.pipelineRepo = pipeRepo.dataset.pipelineRepo;
    render();
    return true;
  }
  if (event.target.closest("[data-wiki-focus]")) {
    state.wikiFocus = !state.wikiFocus;
    render();
    return true;
  }
  if (event.target.closest("[data-wiki-sync]")) {
    try {
      const res = await api("/api/wiki/sync", {method: "POST", body: JSON.stringify({})});
      const mir = res.obsidian_mirror && res.obsidian_mirror.mirrored ? ` · mirrored to Obsidian` : "";
      toast(`Wiki synced (${res.created_count || 0} created, ${res.updated_count || 0} updated${mir})`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiSyncRepo = event.target.closest("[data-wiki-sync-repo]");
  if (wikiSyncRepo) {
    try {
      const res = await api("/api/wiki/sync", {method: "POST", body: JSON.stringify({repo: wikiSyncRepo.dataset.wikiSyncRepo})});
      toast(`Wiki synced (${res.created_count || 0} created, ${res.updated_count || 0} updated)`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiSyncProj = event.target.closest("[data-wiki-sync-project]");
  if (wikiSyncProj) {
    try {
      const res = await api("/api/wiki/sync", {method: "POST", body: JSON.stringify({project: wikiSyncProj.dataset.wikiSyncProject})});
      toast(`Project wiki synced (${res.created_count || 0} created, ${res.updated_count || 0} updated)`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiAutoToggle = event.target.closest("[data-wiki-auto-toggle]");
  if (wikiAutoToggle) {
    try {
      const enable = wikiAutoToggle.dataset.wikiAutoToggle === "1";
      await api("/api/wiki/auto", {method: "POST", body: JSON.stringify({auto_sync: enable})});
      toast(enable ? "Auto-wiki sync enabled" : "Auto-wiki sync paused");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-wiki-clear-vault]")) {
    try {
      await api("/api/wiki/auto", {method: "POST", body: JSON.stringify({clear_obsidian_vault: true})});
      toast("Cleared external Obsidian vault mirror");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiImportRepo = event.target.closest("[data-wiki-import-repo]");
  if (wikiImportRepo) {
    const repoId = wikiImportRepo.dataset.wikiImportRepo;
    const source = await promptDialog({
      title: "Import existing wiki or docs",
      message: "Enter a local Markdown folder or .md file path, or leave blank to auto-import docs/ and wiki/ from the linked repo checkout:",
      placeholder: "Leave blank to auto-detect repo docs/ or wiki/",
      confirmLabel: "Import",
      allowEmpty: true,
    });
    if (source === null) return true;
    try {
      const res = await api("/api/wiki/import", {
        method: "POST",
        body: JSON.stringify({repo: repoId, source: String(source || "").trim()}),
      });
      toast(`Imported ${res.imported_count || 0} doc(s) (${res.updated_count || 0} updated, ${res.unchanged_count || 0} unchanged)`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiEnrichRepo = event.target.closest("[data-wiki-enrich-repo]");
  if (wikiEnrichRepo) {
    try {
      toast("Drafting Narrative.md with model…");
      const res = await api("/api/wiki/enrich", {method: "POST", body: JSON.stringify({repo: wikiEnrichRepo.dataset.wikiEnrichRepo})});
      toast(`Enriched wiki → ${res.path || "Narrative.md"}`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiEnrichProj = event.target.closest("[data-wiki-enrich-project]");
  if (wikiEnrichProj) {
    try {
      toast("Drafting Narrative.md with model…");
      const res = await api("/api/wiki/enrich", {method: "POST", body: JSON.stringify({project: wikiEnrichProj.dataset.wikiEnrichProject})});
      toast(`Enriched wiki → ${res.path || "Narrative.md"}`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const readerTab = event.target.closest("[data-reader-tab]");
  if (readerTab) {
    const tab = readerTab.dataset.readerTab;
    const form = document.getElementById("save-object");
    if (form) {
      form.querySelectorAll("[data-reader-tab]").forEach(b => {
        const sel = b.dataset.readerTab === tab;
        b.setAttribute("aria-selected", String(sel));
        b.tabIndex = sel ? 0 : -1;
      });
      const panesEl = form.querySelector("[data-editor-panes]");
      const writeEl = form.querySelector("[data-editor-write]");
      const prevEl = form.querySelector("[data-editor-preview]");
      if (panesEl) panesEl.classList.toggle("md-split", tab === "split");
      if (writeEl) writeEl.hidden = tab === "preview";
      if (prevEl) {
        prevEl.hidden = tab === "write";
        if (tab === "preview" || tab === "split") {
          const ta = form.querySelector('textarea[name="body"]');
          prevEl.innerHTML = renderMarkdown((ta && ta.value) || "_Nothing to preview._");
        }
      }
      readerTab.focus();
    }
    return true;
  }
  const quickStatus = event.target.closest("[data-quick-status]");
  if (quickStatus) {
    const id = quickStatus.dataset.id;
    const next = quickStatus.dataset.quickStatus;
    const prev = quickStatus.dataset.prev;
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
    return true;
  }
  const copyBtn = event.target.closest("[data-copy]");
  if (copyBtn) {
    await copyText(copyBtn.dataset.copy, copyBtn.dataset.copyLabel);
    return true;
  }
  const copyAddrBtn = event.target.closest("[data-copy-address-json]");
  if (copyAddrBtn) {
    await copyText(copyAddrBtn.dataset.copyAddressJson, "Address summary JSON");
    return true;
  }
  const copyCliBtn = event.target.closest("[data-copy-cli]");
  if (copyCliBtn) {
    await copyText(copyCliBtn.dataset.copyCli, copyCliBtn.dataset.copyLabel || "CLI command");
    return true;
  }
  const settingsTab = event.target.closest("[data-settings-tab]");
  if (settingsTab) {
    state.settingsTab = settingsTab.dataset.settingsTab;
    render();
    const active = document.querySelector(`[data-settings-tab="${state.settingsTab}"]`);
    if (active) active.focus();
    return true;
  }
  const reposTab = event.target.closest("[data-repos-tab]");
  if (reposTab) {
    state.reposTab = reposTab.dataset.reposTab;
    render();
    const active = document.querySelector(`[data-repos-tab="${state.reposTab}"]`);
    if (active) active.focus();
    return true;
  }
  const repoSettingsBtn = event.target.closest("[data-repo-settings]");
  if (repoSettingsBtn) {
    openRepoSettings(repoSettingsBtn.dataset.repoSettings);
    return true;
  }
  if (event.target.closest("[data-reader-edit]")) {
    state.readerMode = "edit";
    renderReaderObject();
    return true;
  }
  if (event.target.closest("[data-reader-cancel]")) {
    if (state.dirty) {
      const ok = await confirmDialog({ title: "Discard unsaved changes?", message: "Your edits haven't been saved yet.", confirmLabel: "Discard", danger: true });
      if (!ok) return true;
    }
    setReaderDirty(false);
    state.readerMode = "read";
    renderReaderObject();
    return true;
  }
  const exportTasks = event.target.closest("[data-export-tasks]");
  if (exportTasks) {
    try {
      exportTasks.disabled = true;
      const qs = state.taskProject ? "?project=" + encodeURIComponent(state.taskProject) : "";
      const rows = await api("/api/tasks/export" + qs);
      const blob = new Blob([JSON.stringify(rows, null, 2)], {type: "application/json"});
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "tasks.json";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast("Downloaded tasks.json");
    } catch (err) {
      toast(err.message);
    } finally {
      exportTasks.disabled = false;
    }
    return true;
  }
  const verdict = event.target.closest("[data-verdict]");
  if (verdict) {
    try {
      const container = verdict.parentElement;
      const note = container && container.querySelector("[data-run-note]");
      const rememberEl = container && container.querySelector("[data-run-remember]");
      const runId = Number(verdict.dataset.run);
      const payload = {
        id: runId,
        verdict: verdict.dataset.verdict,
        output: note ? note.value : "",
      };
      if (verdict.dataset.verdict === "rejected" && rememberEl && rememberEl.checked) {
        payload.remember = true;
      }
      const res = await api("/api/run/verdict", {method: "POST", body: JSON.stringify(payload)});
      toast(verdict.dataset.verdict === "approved"
        ? "Run approved"
        : (res && res.document_id ? "Run rejected & dead-end saved" : "Run rejected"));
      await load();
      if (document.getElementById("reader").open && state.readerObj && state.readerObj.type === "run") {
        await openRun(runId);
      }
    } catch (err) {
      toast(err.message);
    }
    return true;
  }
  const deploy = event.target.closest("[data-deploy]");
  if (deploy) {
    try {
      const result = await api("/api/settings", {method: "POST", body: JSON.stringify({deployment: deploy.dataset.deploy})});
      state.settingsToken = result.access_token || "";
      toast(result.deployment === "multi" ? "Shared server selected" : "This computer selected");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const rotate = event.target.closest("[data-rotate-token]");
  if (rotate) {
    try {
      const result = await api("/api/settings", {method: "POST", body: JSON.stringify({rotate: true})});
      state.settingsToken = result.access_token || "";
      toast("Token rotated");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const remove = event.target.closest("[data-delete-inbox]");
  if (remove) {
    if (!(await confirmDialog({
      title: "Delete inbox note?",
      message: "This removes the note from inbox/. Files in context/ are untouched.",
      confirmLabel: "Delete",
      danger: true,
    }))) return true;
    try {
      await api("/api/inbox/delete", {method: "POST", body: JSON.stringify({name: remove.dataset.deleteInbox})});
      toast("Inbox note deleted");
      await load();
    } catch (err) {
      toast(err.message);
    }
    return true;
  }
  const acceptImprove = event.target.closest("[data-improve-accept]");
  if (acceptImprove) {
    if (!(await confirmDialog({
      title: "Accept improvement?",
      message: "Eval cases and prompts are applied immediately; code proposals are filed as a task.",
      confirmLabel: "Accept",
    }))) return true;
    try {
      const result = await api("/api/improve/accept", {method: "POST", body: JSON.stringify({name: acceptImprove.dataset.improveAccept})});
      toast("Accepted: " + (result.title || "") + " → " + (result.path || ""));
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const rejectImprove = event.target.closest("[data-improve-reject]");
  if (rejectImprove) {
    const reason = await promptDialog({
      title: "Reject improvement?",
      message: "Dismiss this proposed improvement. Optional reason:",
      placeholder: "Reason (optional)",
      confirmLabel: "Reject",
      allowEmpty: true,
    });
    if (reason === null) return true;
    try {
      await api("/api/improve/reject", {method: "POST", body: JSON.stringify({
        name: rejectImprove.dataset.improveReject,
        reason: reason.trim(),
      })});
      toast("Rejected");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const editImprove = event.target.closest("[data-improve-edit]");
  if (editImprove) {
    const name = editImprove.dataset.improveEdit;
    const item = (state.snap.improvements || []).find(i => i.name === name);
    const change = await promptDialog({
      title: "Edit proposed change",
      message: item ? item.title : "",
      value: item ? item.change : "",
      multiline: true,
      confirmLabel: "Save change",
    });
    if (change === null) return true;
    try {
      await api("/api/improve/edit", {method: "POST", body: JSON.stringify({name, change})});
      toast("Change updated");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const runOpen = event.target.closest("[data-run-open]");
  if (runOpen) { openRun(runOpen.dataset.runOpen); return true; }
  if (event.target.closest("[data-toggle-runs]")) {
    state.showAllRuns = !state.showAllRuns;
    render();
    return true;
  }
  const removeObject = event.target.closest("[data-delete-object]");
  if (removeObject) {
    const type = removeObject.dataset.deleteType;
    const id = removeObject.dataset.deleteObject;
    if (!(await confirmDialog({
      title: "Delete " + type + "?",
      message: "Remove " + objectTitle(type, id) + "? Git history keeps the previous versions.",
      confirmLabel: "Delete",
      danger: true,
    }))) return true;
    try {
      await api("/api/object/delete", {method: "POST", body: JSON.stringify({type, id})});
      toast("Deleted " + id);
      await closeReader(true);
      await load();
    } catch (err) {
      if (/still has/i.test(err.message) && (await confirmDialog({
        title: "Force delete " + type + "?",
        message: err.message + "\n\nDelete it anyway?",
        confirmLabel: "Delete anyway",
        danger: true,
      }))) {
        try {
          await api("/api/object/delete", {method: "POST", body: JSON.stringify({type, id, force: true})});
          toast("Deleted " + id);
          await closeReader(true);
          await load();
        } catch (forced) { toast(forced.message); }
      } else {
        toast(err.message);
      }
    }
    return true;
  }
  if (event.target.closest("[data-signout]")) {
    try {
      await api("/api/session/end", {method: "POST", body: "{}"});
      window.location.reload();
    } catch (err) { toast(err.message); }
    return true;
  }
  const fileRun = event.target.closest("[data-file-run]");  if (fileRun) {
    try {
      const result = await api("/api/run/file", {method: "POST", body: JSON.stringify({id: Number(fileRun.dataset.fileRun)})});
      toast("Filed " + result.id);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const exportTimeline = event.target.closest("[data-export-timeline]");
  if (exportTimeline) {
    try {
      const qs = new URLSearchParams();
      if (state.timelineKind) qs.set("kind", state.timelineKind);
      if (state.timelineRepo) qs.set("repo", state.timelineRepo);
      if (state.timelineSince) qs.set("since", state.timelineSince);
      if (state.timelineGlobal) qs.set("global", "1");
      const rows = await api("/api/context/timeline?" + qs.toString());
      const blob = new Blob([JSON.stringify(rows, null, 2)], {type: "application/json"});
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "stead-timeline.json";
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (err) { toast(err.message); }
    return true;
  }
  const uiThemeBtn = event.target.closest("[data-ui-theme]");
  if (uiThemeBtn) {
    const theme = uiThemeBtn.dataset.uiTheme;
    try {
      const role = (state.snap && state.snap.session_role) || "admin";
      const shared = !!(state.snap && state.snap.shared_server);
      applyTheme(theme);
      try { localStorage.setItem("stead_theme", theme); } catch { /* ignore storage errors */ }
      if (!shared || role === "admin") {
        await api("/api/settings/theme", {method: "POST", body: JSON.stringify({theme})});
      }
      if (state.snap) state.snap.ui_theme = theme;
      toast(`Theme set to ${theme}`);
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const graphBtn = event.target.closest("[data-load-graph]");
  if (graphBtn) {
    try {
      const id = graphBtn.dataset.loadGraph;
      const res = await api(`/api/context/graph?id=${encodeURIComponent(id)}&depth=2`);
      state.readerGraph = res;
      if (state.readerObj) renderReaderObject();
    } catch (err) { toast(err.message); }
    return true;
  }
  const uiModeBtn = event.target.closest("[data-ui-mode]");
  if (uiModeBtn) {
    const mode = uiModeBtn.dataset.uiMode;
    try {
      const role = (state.snap && state.snap.session_role) || "admin";
      const shared = !!(state.snap && state.snap.shared_server);
      try { localStorage.setItem("stead_ui_mode", mode); } catch { /* ignore storage errors */ }
      if (!shared || role === "admin") {
        await api("/api/settings/ui", {method: "POST", body: JSON.stringify({mode})});
      }
      if (state.snap) state.snap.ui_mode = mode;
      if (mode === "simplified" && !SIMPLIFIED_VIEWS.has(state.view)) {
        state.view = "repos";
        if (typeof history !== "undefined" && typeof location !== "undefined" && location.hash !== "#repos") {
          history.replaceState(null, "", "#repos");
        }
      }
      render();
      toast(`Switched to ${mode} view`);
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-doctor]")) {
    const out = document.getElementById("doctor-result");
    try {
      const driftEl = document.getElementById("doctor-drift") || document.querySelector("[data-doctor-drift]");
      const drift = Boolean(driftEl && driftEl.checked);
      const report = await api(drift ? "/api/doctor?drift=1" : "/api/doctor");
      if (out) out.innerHTML = renderDoctorReport(report);
    } catch (err) { if (out) out.textContent = err.message; toast(err.message); }
    return true;
  }
  const doctorSarifBtn = event.target.closest("[data-doctor-sarif]");
  if (doctorSarifBtn) {
    try {
      doctorSarifBtn.disabled = true;
      const driftEl = document.getElementById("doctor-drift") || document.querySelector("[data-doctor-drift]");
      const drift = Boolean(driftEl && driftEl.checked);
      const url = drift ? "/api/doctor?format=sarif&drift=1" : "/api/doctor?format=sarif";
      const res = await api(url);
      const sarifObj = (res && res.sarif) || res;
      state.lastSarif = sarifObj;
      await copyText(JSON.stringify(sarifObj, null, 2), "Doctor SARIF");
    } catch (err) { toast(err.message); }
    finally { doctorSarifBtn.disabled = false; }
    return true;
  }
  const doctorFixBtn = event.target.closest("[data-doctor-fix], [data-doctor-preview]");
  if (doctorFixBtn) {
    const dryRun = doctorFixBtn.hasAttribute("data-doctor-preview");
    try {
      const driftEl = document.getElementById("doctor-drift") || document.querySelector("[data-doctor-drift]");
      const drift = Boolean(driftEl && driftEl.checked);
      const result = await api("/api/doctor/fix", {
        method: "POST",
        body: JSON.stringify({dry_run: dryRun, drift}),
      });
      const fixed = result.fixed || [];
      const report = result.report || await api(drift ? "/api/doctor?drift=1" : "/api/doctor");
      toast(fixed.length
        ? (dryRun ? "Preview: " : "Fixed ") + fixed.length + " file(s)"
        : "No safe fixes needed");
      if (!dryRun && (fixed.length || result.reindexed)) await load();
      const out = document.getElementById("doctor-result");
      if (out) out.innerHTML = renderDoctorReport(report, { fixed, dryRun, reindexed: !!result.reindexed });
    } catch (err) {
      const out = document.getElementById("doctor-result");
      if (out) out.textContent = err.message;
      toast(err.message);
    }
    return true;
  }
  if (event.target.closest("[data-search-close]")) { clearSearch(); document.getElementById("q").focus(); return true; }
  if (event.target.closest("[data-metrics]")) {
    await loadMetrics();
    return true;
  }
  const mark = event.target.closest("[data-mark]");
  if (mark) {
    try {
      const incorrect = mark.dataset.correct !== "true";
      let rule = "";
      if (incorrect) {
        const res = await promptDialog({
          title: "Mark build incorrect",
          message: "Optional: what deterministic check would have caught this? (proposed to inbox as an anti-slop rule)",
          placeholder: "Leave blank to skip proposing a rule",
          multiline: true,
          confirmLabel: "Record verdict",
        });
        if (res === null) return true;
        rule = res;
      }
      await api("/api/metrics/mark", {method: "POST", body: JSON.stringify({
        record: mark.dataset.mark, correct: mark.dataset.correct === "true",
        rule,
      })});
      toast("Verdict recorded" + (rule ? " + rule proposed" : ""));
      await loadMetrics();
    } catch (err) { toast(err.message); }
    return true;
  }
  const monitor = event.target.closest("[data-monitor]");
  if (monitor) {
    if (monitor.dataset.monitor === "uninstall") {
      if (!(await confirmDialog({
        title: "Uninstall monitor schedule?",
        message: "Remove the installed monitor scheduled job from this machine.",
        confirmLabel: "Uninstall",
        danger: true,
      }))) return true;
      try {
        await api("/api/schedule", {method: "POST", body: JSON.stringify({action: "uninstall", job: "monitor"})});
        toast("Monitor schedule uninstalled");
      } catch (err) { toast(err.message); }
      return true;
    }
    const interval = (document.getElementById("schedule-interval") || {}).value || "";
    if (!interval) { toast("Pick an interval first"); return true; }
    const merge = Boolean(document.getElementById("monitor-merge") && document.getElementById("monitor-merge").checked);
    const install = monitor.dataset.monitor === "install";
    if (install && !(await confirmDialog({
      title: "Install monitor task?",
      message: "Install the " + interval + " monitor task? It syncs and builds + publishes watched specs on a schedule." + (merge ? " Merge is enabled for Deliver repos." : ""),
      confirmLabel: "Install",
      danger: merge,
    }))) return true;
    try {
      const result = await api("/api/schedule", {method: "POST", body: JSON.stringify({
        interval, watch: true, merge, install,
      })});
      if (install) { toast("Monitor task installed"); }
      else { state.scheduleText = result.text; render(); }
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-hook]")) {
    try {
      const result = await api("/api/hook", {method: "POST", body: JSON.stringify({create: true})});
      state.hookToken = result.token;
      toast("Copy the webhook token now");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-hook-revoke]")) {
    if (!(await confirmDialog({
      title: "Revoke webhook token?",
      message: "Disables POST /hook until you create a new token.",
      confirmLabel: "Revoke",
      danger: true,
    }))) return true;
    try {
      await api("/api/hook", {method: "POST", body: JSON.stringify({revoke: true})});
      state.hookToken = "";
      toast("Webhook token revoked");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const sched = event.target.closest("[data-schedule]");
  if (sched) {
    if (sched.dataset.schedule === "uninstall") {
      if (!(await confirmDialog({
        title: "Uninstall weekly schedule?",
        message: "Remove the installed weekly scheduled job from this machine.",
        confirmLabel: "Uninstall",
        danger: true,
      }))) return true;
      try {
        await api("/api/schedule", {method: "POST", body: JSON.stringify({action: "uninstall", job: "weekly"})});
        toast("Weekly schedule uninstalled");
      } catch (err) { toast(err.message); }
      return true;
    }
    const picker = document.getElementById("schedule-project");
    const project = picker ? picker.value : "";
    const watch = Boolean(document.getElementById("schedule-watch") && document.getElementById("schedule-watch").checked);
    const merge = Boolean(document.getElementById("schedule-merge") && document.getElementById("schedule-merge").checked);
    try {
      if (sched.dataset.schedule === "install") {
        await api("/api/schedule", {method: "POST", body: JSON.stringify({install: true, project, watch, merge})});
        toast("Weekly task installed");
      } else {
        const result = await api("/api/schedule", {method: "POST", body: JSON.stringify({project, watch, merge})});
        state.scheduleText = result.text;
        state.scheduleProject = project;
        render();
      }
    } catch (err) { toast(err.message); }
    return true;
  }
  const reset = event.target.closest("[data-account-reset]");
  if (reset) {
    try {
      const result = await api("/api/account/reset", {method: "POST", body: JSON.stringify({name: reset.dataset.accountReset})});
      state.accountPassword = result.password;
      state.accountName = result.name;
      toast("Password reset. Copy it now.");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const disableBtn = event.target.closest("[data-account-disable]");
  if (disableBtn) {
    try {
      const name = disableBtn.dataset.accountDisable;
      const disabled = disableBtn.dataset.disabled === "1";
      await api("/api/account/disable", {method: "POST", body: JSON.stringify({name, disabled})});
      toast(`Account ${name} ${disabled ? "disabled" : "enabled"}`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const delAcct = event.target.closest("[data-account-delete]");
  if (delAcct) {
    try {
      const name = delAcct.dataset.accountDelete;
      await api("/api/account/delete", {method: "POST", body: JSON.stringify({name})});
      toast(`Account ${name} deleted`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-sessions-load]")) {
    try {
      const res = await api("/api/account/sessions");
      state.sessions = res.sessions || [];
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const revokeOne = event.target.closest("[data-session-revoke]");
  if (revokeOne) {
    try {
      await api("/api/account/sessions/revoke", {method: "POST", body: JSON.stringify({id: revokeOne.dataset.sessionRevoke})});
      const res = await api("/api/account/sessions");
      state.sessions = res.sessions || [];
      toast("Session revoked");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-sessions-revoke-all]")) {
    try {
      const res = await api("/api/account/sessions/revoke", {method: "POST", body: JSON.stringify({all: true})});
      state.sessions = [];
      toast(`Revoked ${res.revoked || 0} session(s)`);
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const reposBtn = event.target.closest("[data-account-repos]");
  if (reposBtn) {
    const name = reposBtn.dataset.accountRepos;
    const current = reposBtn.dataset.currentRepos || "";
    const entered = window.prompt(`Allowed repo IDs for ${name} (comma-separated; blank = all repos):`, current);
    if (entered === null) return true;
    try {
      const repos = entered.split(",").map(s => s.trim()).filter(Boolean);
      await api("/api/account/repos", {method: "POST", body: JSON.stringify({name, repos})});
      toast(`Repo scope updated for ${name}`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-audit-load]")) {
    try {
      const res = await api("/api/audit?limit=50");
      state.auditEntries = res.entries || [];
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-mcp-config]")) {
    const clientEl = document.getElementById("mcp-client");
    const pubEl = document.getElementById("mcp-public-only");
    const wrEl = document.getElementById("mcp-allow-writes");
    const client = (clientEl && clientEl.value) || state.mcpClient || "claude-code";
    const publicOnly = Boolean(pubEl ? pubEl.checked : state.mcpPublicOnly);
    const allowWrites = Boolean(wrEl ? wrEl.checked : state.mcpAllowWrites);
    state.mcpClient = client;
    state.mcpPublicOnly = publicOnly;
    state.mcpAllowWrites = allowWrites;
    try {
      const qs = new URLSearchParams({
        client,
        public_only: publicOnly ? "1" : "0",
        allow_writes: allowWrites ? "1" : "0",
      });
      const res = await api("/api/mcp/config?" + qs.toString());
      state.mcpConfig = res;
      const out = document.getElementById("mcp-config-out");
      if (out) {
        out.hidden = false;
        out.textContent = res.snippet || "";
      }
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-mcp-copy]")) {
    if (state.mcpConfig && state.mcpConfig.snippet) {
      await copyText(state.mcpConfig.snippet, `${state.mcpConfig.client || "MCP"} config`);
    }
    return true;
  }
  if (event.target.closest("[data-mcp-check]")) {
    const pubEl = document.getElementById("mcp-public-only");
    const wrEl = document.getElementById("mcp-allow-writes");
    const publicOnly = Boolean(pubEl ? pubEl.checked : state.mcpPublicOnly);
    const allowWrites = Boolean(wrEl ? wrEl.checked : state.mcpAllowWrites);
    state.mcpPublicOnly = publicOnly;
    state.mcpAllowWrites = allowWrites;
    try {
      const res = await api("/api/mcp/check", {
        method: "POST",
        body: JSON.stringify({ public_only: publicOnly, allow_writes: allowWrites }),
      });
      state.mcpCheckResult = res;
      const msg = `${res.ok ? "OK" : "FAILED"} · protocol ${res.protocol_version} · ${res.tool_count} tools · ${res.resource_count} resources · ${res.doctor_checked} checked`;
      const out = document.getElementById("mcp-check-result");
      if (out) out.textContent = msg;
      toast(res.ok ? "MCP self-test passed" : "MCP self-test failed");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const upgPrev = event.target.closest("[data-upgrade-preview]");
  const upgApply = event.target.closest("[data-upgrade-apply]");
  if (upgPrev || upgApply) {
    try {
      const dryRun = !!upgPrev;
      const res = await api("/api/upgrade", {method: "POST", body: JSON.stringify({dry_run: dryRun})});
      const out = document.getElementById("upgrade-result");
      const msg = res.in_place
        ? "Workspace factories/ is already the bundled source checkout."
        : `${dryRun ? "Preview" : "Applied"}: ${(res.added || []).length} added, ${(res.updated || []).length} updated, ${(res.unchanged || []).length} unchanged.`;
      if (out) out.textContent = msg;
      toast(msg);
      if (!dryRun) await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-slop-load]")) {
    try {
      state.slopRules = await api("/api/slop/rules");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const removeSlop = event.target.closest("[data-slop-remove]");
  if (removeSlop) {
    try {
      const id = removeSlop.dataset.slopRemove;
      await api("/api/slop/rules/remove", {method: "POST", body: JSON.stringify({id})});
      state.slopRules = await api("/api/slop/rules").catch(() => null);
      toast("Removed anti-slop rule " + id);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const slopCheckBtn = event.target.closest("[data-slop-check]");
  const slopSarifBtn = event.target.closest("[data-slop-sarif]");
  if (slopCheckBtn || slopSarifBtn) {
    const cEl = document.getElementById("slop-check-contribution");
    const fEl = document.getElementById("slop-check-filename");
    const tEl = document.getElementById("slop-check-text");
    const rEl = document.getElementById("slop-check-repo");
    const dEl = document.getElementById("slop-check-diff");
    const sEl = document.getElementById("slop-check-staged");
    const contribution = (cEl && cEl.value) || "";
    const relPath = (fEl && fEl.value) || "snippet.py";
    const text = (tEl && tEl.value) || "";
    const repo = (rEl && rEl.value) || "";
    const diff = (dEl && dEl.value ? dEl.value.trim() : "");
    const staged = Boolean(sEl && sEl.checked);
    try {
      let body;
      if (contribution) {
        body = {contribution};
      } else if (repo) {
        body = {repo};
        if (diff) body.diff = diff;
        if (staged) body.staged = true;
      } else {
        body = {text, rel_path: relPath};
      }
      if (slopSarifBtn) {
        body.format = "sarif";
        const res = await api("/api/slop/check", {method: "POST", body: JSON.stringify(body)});
        const sarifObj = (res && res.sarif) || res;
        state.lastSarif = sarifObj;
        await copyText(JSON.stringify(sarifObj, null, 2), "Anti-slop SARIF");
      } else {
        state.slopCheckResult = await api("/api/slop/check", {method: "POST", body: JSON.stringify(body)});
        render();
      }
    } catch (err) { toast(err.message); }
    return true;
  }
  const nav = event.target.closest("[data-nav]");
  if (nav) {
    if (nav.dataset.settingsJump) state.settingsTab = nav.dataset.settingsJump;
    await go(nav.dataset.nav);
    return true;
  }
  const wikiOpen = event.target.closest("[data-wiki-open]");
  const wikiHeading = event.target.closest("[data-wiki-heading]");
  if (wikiHeading) {
    const targetEl = document.getElementById(wikiHeading.dataset.wikiHeading);
    if (targetEl && targetEl.scrollIntoView) targetEl.scrollIntoView({ behavior: "smooth", block: "start" });
    return true;
  }
  const cancelTaskBtn = event.target.closest("[data-cancel-task]");
  if (cancelTaskBtn) {
    try {
      await api("/api/task/cancel", { method: "POST", body: JSON.stringify({ id: cancelTaskBtn.dataset.cancelTask }) });
      toast("Task cancelled");
      await loadTasks();
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const inboxKindBtn = event.target.closest("[data-inbox-kind]");
  if (inboxKindBtn) {
    state.inboxKind = inboxKindBtn.dataset.inboxKind || "";
    render();
    return true;
  }
  if (event.target.closest("[data-wiki-search-clear]")) {
    state.wikiSearchQ = "";
    state.wikiSearchResults = null;
    render();
    return true;
  }
  const wikiEditSrc = event.target.closest("[data-wiki-edit-source]");
  if (wikiEditSrc) {
    const stype = wikiEditSrc.dataset.type;
    const sid = wikiEditSrc.dataset.id;
    await openReader(stype, sid);
    if (["project", "task", "document", "meeting"].includes(stype) && !isViewer()) {
      state.readerMode = "edit";
      renderReaderObject();
    }
    return true;
  }
  if (wikiOpen) { state.wikiSearchQ = ""; state.wikiSearchResults = null; await openWiki(wikiOpen.dataset.wikiOpen); return true; }
  if (event.target.closest("[data-wiki-picker]")) {
    state.wikiRepo = "";
    state.wiki = null;
    state.wikiPath = "";
    state.wikiPageData = null;
    state.wikiSearchQ = "";
    state.wikiSearchResults = null;
    syncWikiHash();
    render();
    return true;
  }
  const wikiPageBtn = event.target.closest("[data-wiki-page]");
  if (wikiPageBtn) { await openWikiPage(wikiPageBtn.dataset.wikiPage); return true; }
  if (event.target.closest("[data-wiki-home]")) {
    state.wikiPath = "";
    state.wikiPageData = null;
    syncWikiHash();
    render();
    return true;
  }
  if (event.target.closest("[data-wiki-arrange]")) {
    state.wikiArrange = !state.wikiArrange;
    render();
    return true;
  }
  if (event.target.closest("[data-wiki-request-open]")) {
    state.wikiRequestForm = true;
    render();
    return true;
  }
  if (event.target.closest("[data-wiki-request-cancel]")) {
    state.wikiRequestForm = false;
    render();
    return true;
  }
  const wikiMove = event.target.closest("[data-wiki-move]");
  if (wikiMove) {
    try {
      await api("/api/wiki/action", {method: "POST", body: JSON.stringify({
        action: "move", repo: state.wikiRepo, path: wikiMove.dataset.wikiMove,
        direction: wikiMove.dataset.dir,
      })});
      await openWiki(state.wikiRepo);
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiPin = event.target.closest("[data-wiki-pin]");
  if (wikiPin) {
    try {
      await api("/api/wiki/action", {method: "POST", body: JSON.stringify({
        action: "pin", repo: state.wikiRepo, path: wikiPin.dataset.wikiPin,
        pinned: wikiPin.dataset.pinned !== "1",
      })});
      await openWiki(state.wikiRepo);
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikiClose = event.target.closest("[data-wiki-close-request]");
  if (wikiClose) {
    if (!(await confirmDialog({
      title: "Mark request done?",
      message: "Closes this wiki change request.",
      confirmLabel: "Mark done",
    }))) return true;
    try {
      await api("/api/wiki/action", {method: "POST", body: JSON.stringify({
        action: "close_request", id: wikiClose.dataset.wikiCloseRequest,
      })});
      toast("Request closed");
      await openWikiPage(state.wikiPath);
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-mounts-refresh]")) {
    try {
      const res = await api("/api/context/mounts");
      state.mounts = res.mounts || [];
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const mountRemBtn = event.target.closest("[data-mount-remove]");
  if (mountRemBtn) {
    try {
      const repoId = mountRemBtn.dataset.mountRemove;
      await api("/api/context/unmount", {method: "POST", body: JSON.stringify({repo: repoId})});
      toast(`Unmounted ${repoId}`);
      try {
        const res = await api("/api/context/mounts");
        state.mounts = res.mounts || [];
      } catch {}
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.id === "welcome-continue") {
    state.welcomeInWizard = false;
    state.welcomeStep = 1;
    state.welcomeCodePath = "";
    state.welcomeRepoStatus = "";
    state.welcomeModelStatus = "";
    state.welcomeAgentSnippet = "";
    state.welcomeAgentHint = "";
    await load();
    return true;
  }
  if (event.target.id === "welcome-step-2") {
    state.welcomeStep = 2;
    render();
    return true;
  }
  if (event.target.id === "welcome-step-3") {
    state.welcomeStep = 3;
    render();
    return true;
  }
  if (event.target.id === "welcome-demo" || event.target.closest("[data-demo-seed]")) {
    try {
      await api("/api/demo/seed", {method: "POST", body: JSON.stringify({})});
      state.welcomeInWizard = false;
      state.welcomeStep = 1;
      state.welcomeCodePath = "";
      state.welcomeRepoStatus = "";
      state.welcomeModelStatus = "";
      state.welcomeAgentSnippet = "";
      state.welcomeAgentHint = "";
      toast("Demo workspace ready — explore Pipeline, Wiki, and Ctrl+K");
      await load();
      go("repos", { reposTab: "pipeline" });
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-demo-clear]")) {
    if (!(await confirmAction("Clear demo data?", "Removes only the sample demo files. Your own projects, tasks, and notes are kept.", "Clear demo data"))) return true;
    try {
      const res = await api("/api/demo/clear", {method: "POST", body: JSON.stringify({})});
      toast(`Cleared ${res.removed_count || 0} demo file(s)`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const localModelBtn = event.target.closest("[data-welcome-local-model]");
  if (localModelBtn) {
    try {
      const provider = localModelBtn.dataset.provider || "ollama";
      const name = localModelBtn.dataset.welcomeLocalModel;
      const base_url = localModelBtn.dataset.baseUrl || "";
      await api("/api/model", {method: "POST", body: JSON.stringify({provider, name, base_url})});
      let msg = `Connected ${provider}/${name}.`;
      try {
        const res = await api("/api/model/test", {method: "POST", body: JSON.stringify({})});
        msg += ` Test OK (${res.ms ?? res.latency_ms ?? 0} ms).`;
      } catch (testErr) {
        msg += ` Saved, test error: ${testErr.message}`;
      }
      state.welcomeModelStatus = msg;
      toast("Local model connected");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const harnessBtn = event.target.closest("[data-welcome-harness]");
  if (harnessBtn) {
    const repoId = state.welcomeRepoId || ((state.snap && state.snap.repos && state.snap.repos[0] && state.snap.repos[0].id) || "");
    if (!repoId) {
      toast("Create a project repo first");
      return true;
    }
    try {
      const executor = harnessBtn.dataset.welcomeHarness;
      await api("/api/repo", {method: "POST", body: JSON.stringify({id: repoId, executor})});
      state.welcomeModelStatus = "Bound " + repoId + " to CLI executor: " + executor + ".";
      toast("CLI agent bound");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const welcomeMcpBtn = event.target.closest("[data-welcome-mcp]");
  if (welcomeMcpBtn) {
    try {
      const client = welcomeMcpBtn.dataset.welcomeMcp;
      const res = await api("/api/mcp/config?client=" + encodeURIComponent(client));
      state.welcomeAgentSnippet = res.snippet || "";
      state.welcomeAgentHint = res.config_hint || "";
      try {
        if (state.welcomeAgentSnippet && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          await navigator.clipboard.writeText(state.welcomeAgentSnippet);
        }
      } catch {}
      state.welcomeModelStatus = "Generated " + client + " MCP config snippet.";
      toast("MCP snippet ready");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const welcomeAcpBtn = event.target.closest("[data-welcome-acp]");
  if (welcomeAcpBtn) {
    try {
      const client = welcomeAcpBtn.dataset.welcomeAcp;
      const res = await api("/api/acp/config?client=" + encodeURIComponent(client));
      state.welcomeAgentSnippet = res.snippet || "";
      state.welcomeAgentHint = res.config_hint || "";
      try {
        if (state.welcomeAgentSnippet && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          await navigator.clipboard.writeText(state.welcomeAgentSnippet);
        }
      } catch {}
      state.welcomeModelStatus = "Generated " + client + " ACP config snippet.";
      toast("ACP snippet ready");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-onboarding-dismiss]")) {
    if (typeof event.preventDefault === "function") event.preventDefault();
    try {
      await api("/api/settings/onboarding", {method: "POST", body: JSON.stringify({dismissed: true})});
      toast("Getting Started checklist dismissed (re-enable anytime in Settings)");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const onboardingToggle = event.target.closest("[data-onboarding-toggle]");
  if (onboardingToggle) {
    try {
      const dismissed = onboardingToggle.dataset.onboardingToggle === "dismiss";
      await api("/api/settings/onboarding", {method: "POST", body: JSON.stringify({dismissed})});
      toast(dismissed ? "Getting Started checklist hidden" : "Getting Started checklist shown");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const onboardingGo = event.target.closest("[data-onboarding-go]");
  if (onboardingGo) {
    const dest = onboardingGo.dataset.onboardingGo;
    if (dest === "repos") go("repos", { reposTab: "repos" });
    else if (dest === "pipeline") go("repos", { reposTab: "pipeline" });
    else if (dest === "wiki") go("wiki");
    else if (dest === "mcp") { state.settingsTab = "server"; go("settings"); }
    else if (dest === "models") { state.settingsTab = "models"; go("settings"); }
    else go("home");
    return true;
  }
  const wsDefaultBtn = event.target.closest("[data-workspace-default]");
  if (wsDefaultBtn) {
    try {
      const action = wsDefaultBtn.dataset.workspaceDefault;
      await api("/api/workspace/default", {method: "POST", body: JSON.stringify({action})});
      toast(action === "clear" ? "Cleared default workspace" : "Saved as default workspace");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wsOpenBtn = event.target.closest("[data-workspace-open]");
  if (wsOpenBtn) {
    try {
      const path = wsOpenBtn.dataset.workspaceOpen || "";
      const result = await api("/api/workspace/open", {
        method: "POST",
        body: JSON.stringify({path, save_default: true}),
      });
      state.welcomeInWizard = false;
      state.welcomeStep = 1;
      toast("Opened workspace: " + (result.root || path));
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const wikilinkBtn = event.target.closest("[data-wikilink]");
  if (wikilinkBtn) {
    const target = (wikilinkBtn.dataset.wikilink || "").trim().toLowerCase();
    const snap = state.snap || {};
    const pools = [
      ["document", snap.documents || []],
      ["contribution", snap.contributions || []],
      ["task", snap.tasks || []],
      ["project", snap.projects || []],
      ["repo", snap.repos || []],
      ["meeting", snap.meetings || []],
    ];
    for (const [otype, list] of pools) {
      const hit = list.find(item =>
        String(item.id || "").toLowerCase() === target
        || String(item.title || "").toLowerCase() === target
        || String(item.id || "").toLowerCase().endsWith("-" + target)
      );
      if (hit) {
        await openReader(otype, hit.id);
        return true;
      }
    }
    const qEl = document.getElementById("q");
    if (qEl) { qEl.value = wikilinkBtn.dataset.wikilink || ""; qEl.focus(); }
    toast(`No exact object for [[${wikilinkBtn.dataset.wikilink || ""}]] — press Enter to search`);
    return true;
  }
  const diffLayoutBtn = event.target.closest("[data-diff-layout]");
  if (diffLayoutBtn) {
    event.preventDefault();
    event.stopPropagation();
    state.diffLayout = diffLayoutBtn.dataset.diffLayout === "split" ? "split" : "unified";
    const cid = diffLayoutBtn.dataset.diffCid || "";
    const panel = diffLayoutBtn.closest("[data-diff-panel]");
    if (panel && cid && state.diffCache[cid]) renderDiffPanel(panel, state.diffCache[cid], cid);
    return true;
  }
  const diffViewedBox = event.target.closest("[data-diff-viewed]");
  if (diffViewedBox) {
    event.stopPropagation();
    const fp = diffViewedBox.dataset.diffViewed;
    if (diffViewedBox.checked) state.diffViewed.add(fp);
    else state.diffViewed.delete(fp);
    const cid = diffViewedBox.dataset.diffCid || "";
    const panel = diffViewedBox.closest("[data-diff-panel]");
    if (panel && cid && state.diffCache[cid]) renderDiffPanel(panel, state.diffCache[cid], cid);
    return true;
  }
  const mcpExportBtn = event.target.closest("[data-mcp-export]");
  if (mcpExportBtn) {
    try {
      const kind = mcpExportBtn.dataset.mcpExport || "agents";
      const qparam = (kind === "agents" || kind === "skill") ? `kind=${encodeURIComponent(kind)}` : `target=${encodeURIComponent(kind)}`;
      state.mcpExport = await api(`/api/mcp/export?${qparam}`);
      toast(`Generated ${state.mcpExport.filename || kind}`);
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  const mcpExportWriteBtn = event.target.closest("[data-mcp-export-write]");
  const mcpExportDriftBtn = event.target.closest("[data-mcp-export-drift]");
  if (mcpExportWriteBtn || mcpExportDriftBtn) {
    const repoEl = document.getElementById("mcp-export-repo");
    const targetEl = document.getElementById("mcp-export-target");
    const repo = (repoEl && repoEl.value) || "";
    const target = (targetEl && targetEl.value) || "all";
    if (!repo) { toast("Select a linked repository first"); return true; }
    const action = mcpExportWriteBtn ? "write" : "check_drift";
    const btn = mcpExportWriteBtn || mcpExportDriftBtn;
    try {
      btn.disabled = true;
      const res = await api("/api/mcp/export", {
        method: "POST",
        body: JSON.stringify({ repo, target, action }),
      });
      let msg = "";
      if (action === "write") {
        const written = Array.isArray(res.written) ? res.written : Object.keys(res.files || {});
        msg = `Wrote ${written.length} export file(s)${written.length ? ": " + written.join(", ") : ""}`;
      } else {
        const drifted = Array.isArray(res.drifted) ? res.drifted : [];
        const missing = Array.isArray(res.missing) ? res.missing : [];
        const inSync = Array.isArray(res.in_sync) ? res.in_sync : [];
        if (drifted.length || missing.length) {
          const parts = [];
          if (drifted.length) parts.push(`${drifted.length} drifted (${drifted.join(", ")})`);
          if (missing.length) parts.push(`${missing.length} missing (${missing.join(", ")})`);
          msg = `Export drift detected: ${parts.join("; ")}`;
        } else {
          msg = `All ${inSync.length || "checked"} export file(s) are up to date.`;
        }
      }
      state.mcpExportDrift = msg;
      const out = document.getElementById("mcp-export-drift-result");
      if (out) out.textContent = msg;
      toast(msg);
      render();
    } catch (err) { toast(err.message); }
    finally { btn.disabled = false; }
    return true;
  }
  const runProbeBtn = event.target.closest("[data-run-probe]");
  if (runProbeBtn) {
    try {
      runProbeBtn.disabled = true;
      state.probeResult = await api("/api/onboard/probe");
      toast("Local environment probe complete");
      render();
    } catch (err) { toast(err.message); }
    finally { runProbeBtn.disabled = false; }
    return true;
  }
  if (event.target.closest("[data-acp-check]")) {
    const pubEl = document.getElementById("mcp-public-only");
    const publicOnly = Boolean(pubEl ? pubEl.checked : state.mcpPublicOnly);
    try {
      const res = await api("/api/acp/check", {
        method: "POST",
        body: JSON.stringify({ public_only: publicOnly }),
      });
      state.acpCheckResult = res;
      toast(res.ok ? "ACP self-test passed" : "ACP self-test failed");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-context-bench]")) {
    try {
      const res = await api("/api/context/bench");
      state.contextBenchResult = res;
      toast(`Context bench: ${res.passed_count}/${res.total} passed`);
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-load-integrations]")) {
    try {
      const origin = (typeof window !== "undefined" && window.location && window.location.origin && window.location.origin !== "null")
        ? window.location.origin : "";
      state.integrationsData = await api(`/api/integrations?origin=${encodeURIComponent(origin)}`);
      toast("Loaded desktop quick-capture snippets");
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.id === "quick-capture-open") {
    openQuickCapture();
    return true;
  }
  if (event.target.id === "qc-cancel" || event.target.id === "qc-close") {
    const dlg = document.getElementById("modal");
    if (dlg && dlg.open) dlg.close();
    return true;
  }
  const tagBtn = event.target.closest("[data-tag-filter]");
  if (tagBtn) {
    event.stopPropagation();
    state.activeTag = tagBtn.dataset.tagFilter || "";
    render();
    return true;
  }
  if (event.target.closest("[data-tag-clear]")) {
    state.activeTag = "";
    render();
    return true;
  }
  const dlBtn = event.target.closest("[data-download-md]");
  if (dlBtn && state.readerObj && state.readerObj.data) {
    const filename = dlBtn.dataset.downloadMd || "note.md";
    const text = String(state.readerObj.data.body || "");
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`Downloaded ${filename}`);
    return true;
  }
  if (event.target.closest("[data-print-page]")) {
    if (typeof window !== "undefined" && typeof window.print === "function") window.print();
    return true;
  }
  const hooksPrevBtn = event.target.closest("[data-hooks-preview]");
  if (hooksPrevBtn) {
    try {
      const kind = hooksPrevBtn.dataset.hooksPreview || "github_action";
      if (!state.hooksSnippets) state.hooksSnippets = await api("/api/hooks/snippets");
      state.hooksActiveKind = kind;
      render();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-hooks-install]")) {
    try {
      const sel = document.getElementById("hooks-install-repo");
      const repo = sel ? sel.value : "";
      if (!repo) { toast("Select a linked repository first"); return true; }
      const res = await api("/api/hooks/install", {method: "POST", body: JSON.stringify({repo})});
      toast(`Installed pre-push hook -> ${res.hook_path}`);
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-embeddings-index]")) {
    try {
      const forceEl = document.getElementById("embeddings-force");
      const force = Boolean(forceEl && forceEl.checked);
      const res = await api("/api/embeddings/index", {method: "POST", body: JSON.stringify({force})});
      toast(`Indexed ${res.indexed || 0} object(s) (${res.skipped || 0} unchanged)`);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-notify-test]")) {
    try {
      const res = await api("/api/notify/test", {method: "POST", body: JSON.stringify({})});
      const del = (res.delivered || []).join(", ");
      toast(del ? `Test notification sent (${del})` : "No notification channels enabled yet");
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-notify-clear-webhook]")) {
    try {
      await api("/api/notify/config", {method: "POST", body: JSON.stringify({clear_webhook: true})});
      toast("Webhook cleared");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.id === "welcome-go-repos") { state.welcomeInWizard = false; await load(); go("repos", { reposTab: "repos" }); return true; }
  if (event.target.id === "welcome-go-settings") { state.welcomeInWizard = false; state.settingsTab = "models"; await load(); go("settings"); return true; }
  if (event.target.id === "close-reader") { closeReader(); return true; }
  const toggle = event.target.closest("[data-toggle-contrib]");
  if (toggle) { toggleContrib(toggle.dataset.toggleContrib); return true; }
  const open = event.target.closest("[data-open]");
  if (open && !event.target.closest("select")) openReader(open.dataset.type, open.dataset.id);
  return false;
}
