function buildPayloadFrom(el, id, overrides = {}) {
  const payload = {contribution: id};
  const detail = el && el.closest ? el.closest(".contrib-detail") : null;
  if (detail) {
    const opt = (name) => {
      const input = detail.querySelector('[data-build-options] [name="' + name + '"]');
      return input && input.value !== "" ? Number(input.value) : undefined;
    };
    const chk = (name) => {
      const input = detail.querySelector('[data-build-options] [name="' + name + '"]');
      return !!(input && input.checked);
    };
    const mm = opt("max_minutes"); if (mm) payload.max_minutes = mm;
    const ms = opt("max_steps"); if (ms) payload.max_steps = ms;
    // 0 means "off" for tokens/cost and must reach the server; only an empty field is omitted.
    const mt = opt("max_tokens"); if (mt !== undefined) payload.max_tokens = mt;
    const mc = opt("max_cost"); if (mc !== undefined) payload.max_cost = mc;
    const wm = opt("wait_minutes"); if (wm) payload.wait_minutes = wm;
    const rr = opt("repair_rounds"); if (rr !== undefined) payload.repair_rounds = rr;
    const reachEl = detail.querySelector('[data-build-options] [name="reach"]');
    if (reachEl && reachEl.value) payload.reach = reachEl.value;
    if (chk("resume")) payload.resume = true;
    if (chk("retry")) payload.retry = true;
    if (chk("wait")) payload.wait = true;
  }
  return Object.assign(payload, overrides);
}

document.addEventListener("input", (event) => {
  if (event.target.closest("#save-object, #reader #save-spec") && (event.target.tagName === "TEXTAREA" || event.target.tagName === "INPUT")) {
    setReaderDirty(true);
  }
});
// Unsaved-changes guard when Esc is pressed inside #reader, plus Safari light-dismiss fallback.
document.getElementById("reader").addEventListener("cancel", (event) => {
  if (state.dirty) {
    event.preventDefault();
    const notice = document.getElementById("reader-dirty-msg");
    if (notice) notice.classList.add("visible");
    closeReader(false);
  }
});
document.getElementById("reader").addEventListener("close", () => {
  setReaderDirty(false);
  state.readerObj = null;
  state.readerMode = "read";
  if (state.lastFocus && state.lastFocus.isConnected && typeof state.lastFocus.focus === "function") {
    try { state.lastFocus.focus({ preventScroll: true }); } catch {}
  }
  state.lastFocus = null;
});
if (!("closedBy" in HTMLDialogElement.prototype)) {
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

document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  document.getElementById("content").focus();
});
document.body.addEventListener("toggle", (event) => {
  const det = event.target;
  if (det && det.tagName === "DETAILS" && det.dataset.discloseKey) {
    if (det.open) state.openDetails.add(det.dataset.discloseKey);
    else state.openDetails.delete(det.dataset.discloseKey);
  }
}, true);
document.body.addEventListener("click", async (event) => {
  if (event.target.closest("#palette-open")) {
    openPalette();
    return;
  }
  const palItem = event.target.closest("[data-palette-idx]");
  if (palItem) {
    const item = (state._paletteItems || [])[Number(palItem.dataset.paletteIdx)];
    document.getElementById("palette").close();
    if (item && item.run) await item.run();
    return;
  }
  if (event.target.closest("#toast-undo")) {
    const fn = toast._undo;
    hideToast();
    try {
      if (fn) await fn();
    } catch (err) {
      toast("Undo failed: " + err.message);
    }
    return;
  }
  if (event.target.closest("#nav-toggle")) {
    const sidebar = document.getElementById("sidebar");
    setMobileNav(!(sidebar && sidebar.classList.contains("nav-open")));
    return;
  }
  if (event.target.closest("#toast-close")) {
    hideToast();
    return;
  }
  const pipeRepo = event.target.closest("[data-pipeline-repo]");
  if (pipeRepo) {
    state.pipelineRepo = pipeRepo.dataset.pipelineRepo;
    render();
    return;
  }
  if (event.target.closest("[data-wiki-focus]")) {
    state.wikiFocus = !state.wikiFocus;
    render();
    return;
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
      const writeEl = form.querySelector("[data-editor-write]");
      const prevEl = form.querySelector("[data-editor-preview]");
      if (writeEl) writeEl.hidden = tab !== "write";
      if (prevEl) {
        prevEl.hidden = tab !== "preview";
        if (tab === "preview") {
          const ta = form.querySelector('textarea[name="body"]');
          prevEl.innerHTML = renderMarkdown((ta && ta.value) || "_Nothing to preview._");
        }
      }
      readerTab.focus();
    }
    return;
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
    return;
  }
  const copyBtn = event.target.closest("[data-copy]");
  if (copyBtn) {
    await copyText(copyBtn.dataset.copy, copyBtn.dataset.copyLabel);
    return;
  }
  const copyAddrBtn = event.target.closest("[data-copy-address-json]");
  if (copyAddrBtn) {
    await copyText(copyAddrBtn.dataset.copyAddressJson, "Address summary JSON");
    return;
  }
  const copyCliBtn = event.target.closest("[data-copy-cli]");
  if (copyCliBtn) {
    await copyText(copyCliBtn.dataset.copyCli, copyCliBtn.dataset.copyLabel || "CLI command");
    return;
  }
  const recoverySettings = event.target.closest("[data-recovery-settings]");
  if (recoverySettings) {
    state.settingsTab = recoverySettings.dataset.recoverySettings || "models";
    await go("settings");
    return;
  }
  const recoveryClearLock = event.target.closest("[data-recovery-clear-lock]");
  if (recoveryClearLock) {
    const cid = recoveryClearLock.dataset.recoveryClearLock;
    if (!(await confirmDialog({
      title: "Clear stale build lock?",
      message: "Remove a stale checkout build lock so you can retry the build? Only do this if no build is currently running.",
      confirmLabel: "Clear lock",
      danger: true,
    }))) return;
    try {
      recoveryClearLock.disabled = true;
      await api("/api/build/lock/remove", {method: "POST", body: JSON.stringify({contribution: cid, force: false})});
      toast("Build lock cleared — ready to retry");
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      recoveryClearLock.disabled = false;
    }
    return;
  }
  const recoveryBuild = event.target.closest("[data-recovery-retry], [data-recovery-resume]");
  if (recoveryBuild) {
    const isRetry = recoveryBuild.hasAttribute("data-recovery-retry");
    const cid = isRetry ? recoveryBuild.dataset.recoveryRetry : recoveryBuild.dataset.recoveryResume;
    const title = recoveryBuild.dataset.title || cid;
    if (!(await confirmDialog({
      title: isRetry ? "Retry build?" : "Resume build?",
      message: (isRetry ? "Retry building " : "Resume building ") + title +
        " with the model? It plans, runs checks, and commits to a branch. " +
        "It opens a pull request only if this repo is set to auto-publish — otherwise use Publish.",
      confirmLabel: isRetry ? "Retry build" : "Resume build",
    }))) return;
    try {
      recoveryBuild.disabled = true;
      const payload = buildPayloadFrom(recoveryBuild, cid, isRetry ? {retry: true} : {resume: true});
      const result = await awaitTask("/api/build", payload, isRetry ? "Retry build" : "Resume build", logFor(recoveryBuild));
      const where = result && result.branch ? "Built on " + result.branch : "Build finished";
      state.results[cid] = { ok: true, text: result && result.published
        ? where + ". Pull request opened" + (result.pr_url ? ": " + result.pr_url : ".")
        : where + " (committed). No pull request was opened — use Publish to open one." };
      toast(where);
      await load();
      await closeReader(true);
    } catch (err) {
      toast(err.message);
      try {
        await load();
        const reader = document.getElementById("reader");
        if (reader && reader.open && state.readerObj && state.readerObj.type === "contribution") {
          await openReader(state.readerObj.type, state.readerObj.id);
        }
      } catch {}
    } finally {
      recoveryBuild.disabled = false;
    }
    return;
  }
  const settingsTab = event.target.closest("[data-settings-tab]");
  if (settingsTab) {
    state.settingsTab = settingsTab.dataset.settingsTab;
    render();
    const active = document.querySelector(`[data-settings-tab="${state.settingsTab}"]`);
    if (active) active.focus();
    return;
  }
  const reposTab = event.target.closest("[data-repos-tab]");
  if (reposTab) {
    state.reposTab = reposTab.dataset.reposTab;
    render();
    const active = document.querySelector(`[data-repos-tab="${state.reposTab}"]`);
    if (active) active.focus();
    return;
  }
  const repoSettingsBtn = event.target.closest("[data-repo-settings]");
  if (repoSettingsBtn) {
    openRepoSettings(repoSettingsBtn.dataset.repoSettings);
    return;
  }
  if (event.target.closest("[data-reader-edit]")) {
    state.readerMode = "edit";
    renderReaderObject();
    return;
  }
  if (event.target.closest("[data-reader-cancel]")) {
    if (state.dirty) {
      const ok = await confirmDialog({ title: "Discard unsaved changes?", message: "Your edits haven't been saved yet.", confirmLabel: "Discard", danger: true });
      if (!ok) return;
    }
    setReaderDirty(false);
    state.readerMode = "read";
    renderReaderObject();
    return;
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
    return;
  }
  const diffRefresh = event.target.closest("[data-diff-refresh]");
  if (diffRefresh) {
    event.preventDefault();
    event.stopPropagation();
    const cid = diffRefresh.dataset.diffRefresh;
    const panel = diffRefresh.closest("[data-diff-panel]");
    if (!panel) return;
    try {
      diffRefresh.disabled = true;
      const info = await api("/api/build/diff?contribution=" + encodeURIComponent(cid));
      renderDiffPanel(panel, info, cid);
      panel.dataset.loaded = "1";
      toast("Diff refreshed");
    } catch (err) {
      toast(err.message);
    } finally {
      diffRefresh.disabled = false;
    }
    return;
  }
  const diffBtn = event.target.closest("[data-build-diff]");
  if (diffBtn) {
    const cid = diffBtn.dataset.buildDiff;
    const detail = diffBtn.closest(".contrib-detail");
    const panel = detail && detail.querySelector("[data-diff-panel]");
    if (!panel) return;
    if (!panel.hidden && panel.dataset.loaded === "1") {
      panel.hidden = true;
      diffBtn.textContent = "View diff";
      return;
    }
    try {
      diffBtn.disabled = true;
      panel.hidden = false;
      panel.innerHTML = `<p class="meta" style="padding:8px 12px;margin:0">Loading diff…</p>`;
      const info = await api("/api/build/diff?contribution=" + encodeURIComponent(cid));
      renderDiffPanel(panel, info, cid);
      panel.dataset.loaded = "1";
      diffBtn.textContent = "Hide diff";
    } catch (err) {
      panel.dataset.loaded = "";
      panel.innerHTML = `<div class="result-note bad" style="margin:8px">${esc(err.message)}</div>`;
      toast(err.message);
    } finally {
      diffBtn.disabled = false;
    }
    return;
  }
  const lockRemove = event.target.closest("[data-lock-remove]");
  if (lockRemove) {
    const cid = lockRemove.dataset.lockRemove;
    const live = lockRemove.dataset.live === "1";
    if (!(await confirmDialog({
      title: "Remove build lock?",
      message: live
        ? "A build process may still be running (the lock's PID is alive). Remove the lock anyway? Only do this if you are sure no build is running."
        : "Remove the build lock? Only do this if no build is running.",
      confirmLabel: "Remove lock",
      danger: true,
    }))) return;
    try {
      lockRemove.disabled = true;
      await api("/api/build/lock/remove", {method: "POST", body: JSON.stringify({contribution: cid, force: live})});
      toast("Build lock removed");
      const holder = lockRemove.closest("[data-build-lock]");
      const info = await api("/api/build/lock?contribution=" + encodeURIComponent(cid));
      if (holder) renderBuildLock(holder, cid, info);
    } catch (err) { toast(err.message); }
    finally { lockRemove.disabled = false; }
    return;
  }
  const verdict = event.target.closest("[data-verdict]");
  if (verdict) {
    try {
      const note = verdict.parentElement && verdict.parentElement.querySelector("[data-run-note]");
      const runId = Number(verdict.dataset.run);
      await api("/api/run/verdict", {method: "POST", body: JSON.stringify({
        id: runId, verdict: verdict.dataset.verdict, output: note ? note.value : "",
      })});
      toast(verdict.dataset.verdict === "approved" ? "Run approved" : "Run rejected");
      await load();
      if (document.getElementById("reader").open && state.readerObj && state.readerObj.type === "run") {
        await openRun(runId);
      }
    } catch (err) {
      toast(err.message);
    }
    return;
  }
  const draftAll = event.target.closest("[data-draft-all]");
  if (draftAll) {
    if (state.draftAllBusy) return;
    try {
      state.draftAllBusy = true;
      state.globalActivity = "Drafting specs with the model…";
      render();
      const result = await awaitTask("/api/spec/draft-all", {}, "Draft all specs");
      const drafted = result.drafted || [];
      const skipped = result.skipped || [];
      const summary = `Drafted ${drafted.length}; skipped ${skipped.length}.`;
      toast(skipped.length ? `${summary} ${skipped.map(item => `${item.id}: ${item.reason}`).join("; ")}` : summary);
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      state.draftAllBusy = false;
      state.globalActivity = "";
      render();
    }
    return;
  }
  const sync = event.target.closest("[data-sync]");
  if (sync) {
    try {
      sync.disabled = true;
      const scope = ((document.getElementById("sync-scope") || {}).value || "")
        .split(",").map(s => s.trim()).filter(Boolean);
      const digest = Boolean(document.getElementById("sync-digest") && document.getElementById("sync-digest").checked);
      const body = {offline: sync.dataset.sync === "1"};
      if (digest) body.digest = true;
      if (scope.length) { body.repos = scope; body.remember = true; }
      await api("/api/sync", {method: "POST", body: JSON.stringify(body)});
      toast(sync.dataset.sync === "1" ? "Re-indexed local cache" : "GitHub cache refreshed");
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      sync.disabled = false;
    }
    return;
  }
  const deploy = event.target.closest("[data-deploy]");
  if (deploy) {
    try {
      const result = await api("/api/settings", {method: "POST", body: JSON.stringify({deployment: deploy.dataset.deploy})});
      state.settingsToken = result.access_token || "";
      toast(result.deployment === "multi" ? "Shared server selected" : "This computer selected");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const rotate = event.target.closest("[data-rotate-token]");
  if (rotate) {
    try {
      const result = await api("/api/settings", {method: "POST", body: JSON.stringify({rotate: true})});
      state.settingsToken = result.access_token || "";
      toast("Token rotated");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const remove = event.target.closest("[data-delete-inbox]");
  if (remove) {
    if (!(await confirmDialog({
      title: "Delete inbox note?",
      message: "This removes the note from inbox/. Files in context/ are untouched.",
      confirmLabel: "Delete",
      danger: true,
    }))) return;
    try {
      await api("/api/inbox/delete", {method: "POST", body: JSON.stringify({name: remove.dataset.deleteInbox})});
      toast("Inbox note deleted");
      await load();
    } catch (err) {
      toast(err.message);
    }
    return;
  }
  const acceptImprove = event.target.closest("[data-improve-accept]");
  if (acceptImprove) {
    if (!(await confirmDialog({
      title: "Accept improvement?",
      message: "Eval cases and prompts are applied immediately; code proposals are filed as a task.",
      confirmLabel: "Accept",
    }))) return;
    try {
      const result = await api("/api/improve/accept", {method: "POST", body: JSON.stringify({name: acceptImprove.dataset.improveAccept})});
      toast("Accepted: " + (result.title || "") + " → " + (result.path || ""));
      await load();
    } catch (err) { toast(err.message); }
    return;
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
    if (reason === null) return;
    try {
      await api("/api/improve/reject", {method: "POST", body: JSON.stringify({
        name: rejectImprove.dataset.improveReject,
        reason: reason.trim(),
      })});
      toast("Rejected");
      await load();
    } catch (err) { toast(err.message); }
    return;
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
    if (change === null) return;
    try {
      await api("/api/improve/edit", {method: "POST", body: JSON.stringify({name, change})});
      toast("Change updated");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const runOpen = event.target.closest("[data-run-open]");
  if (runOpen) { openRun(runOpen.dataset.runOpen); return; }
  if (event.target.closest("[data-toggle-runs]")) {
    state.showAllRuns = !state.showAllRuns;
    render();
    return;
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
    }))) return;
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
    return;
  }
  if (event.target.closest("[data-signout]")) {
    try {
      await api("/api/session/end", {method: "POST", body: "{}"});
      window.location.reload();
    } catch (err) { toast(err.message); }
    return;
  }
  const fileRun = event.target.closest("[data-file-run]");  if (fileRun) {
    try {
      const result = await api("/api/run/file", {method: "POST", body: JSON.stringify({id: Number(fileRun.dataset.fileRun)})});
      toast("Filed " + result.id);
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const approveSpec = event.target.closest("[data-approve-spec]");
  if (approveSpec) {
    if (!(await confirmDialog({
      title: "Approve spec?",
      message: "Approve this spec body for building? Any later edit will need re-approval.",
      confirmLabel: "Approve spec",
    }))) return;
    try {
      const targetId = approveSpec.dataset.approveSpec;
      const result = await api("/api/spec/approve", {method: "POST", body: JSON.stringify({
        contribution: targetId,
      })});
      toast("Spec approved (" + result.sha.slice(0, 12) + "…)");
      const inDrawer = document.getElementById("reader").open && state.readerObj && state.readerObj.type === "contribution";
      await load();
      if (inDrawer) await openReader("contribution", targetId);
    } catch (err) { toast(err.message); }
    return;
  }
  const approveBuild = event.target.closest("[data-approve-and-build]");
  if (approveBuild) {
    const id = approveBuild.dataset.approveAndBuild;
    const title = approveBuild.dataset.title || id;
    if (!(await confirmDialog({
      title: "Approve spec and start build?",
      message: "Approve " + title + " (binding its current body hash) and immediately start a model build? It plans, runs checks, and commits to a branch. It opens a pull request only if this repo is set to auto-publish — otherwise use Publish.",
      confirmLabel: "Approve & Build",
    }))) return;
    try {
      approveBuild.disabled = true;
      const payload = buildPayloadFrom(approveBuild, id, {build: true});
      if (payload.publish || payload.merge) payload.confirm = true;
      const result = await awaitTask("/api/spec/approve", payload, "Approve & Build", logFor(approveBuild));
      const where = result && result.branch ? "Built on " + result.branch : "Build finished";
      if (result && result.published) {
        state.results[id] = { ok: true, text: where + ". Pull request opened" + (result.pr_url ? ": " + result.pr_url : ".") };
        toast("Built and published");
      } else {
        state.results[id] = { ok: true, text: where + " (committed). No pull request was opened — use Publish to open one." };
        toast(where);
      }
      await load();
      await closeReader(true);
    } catch (err) {
      toast(err.message);
    } finally {
      approveBuild.disabled = false;
    }
    return;
  }
  const actionBtn = event.target.closest("[data-action]");
  if (actionBtn) {
    const id = actionBtn.dataset.id;
    const title = actionBtn.dataset.title || id;
    const act = actionBtn.dataset.action;
    try {
      actionBtn.disabled = true;
      if (act === "draft" || act === "redraft") {
        await awaitTask("/api/spec/draft", {contribution: id, redraft: act === "redraft"}, act === "redraft" ? "Redraft spec" : "Draft spec", logFor(actionBtn));
        toast(act === "redraft" ? "Redrafted. Re-approve before building." : "Drafted. Now approve it.");
      } else if (act === "approve") {
        if (!(await confirmDialog({
          title: "Approve spec?",
          message: "Approve this spec body for building? Any later edit needs re-approval.",
          confirmLabel: "Approve",
        }))) return;
        const approved = await api("/api/spec/approve", {method: "POST", body: JSON.stringify({contribution: id})});
        toast(approved && approved.warning ? "Spec approved (" + approved.warning + ")" : "Spec approved");
      } else if (act === "build") {
        if (!(await confirmDialog({
          title: "Start model build?",
          message: "Build " + title + " with the model? It plans, runs checks, and commits to a branch. It opens a pull request only if this repo is set to auto-publish — otherwise use Publish.",
          confirmLabel: "Start build",
        }))) return;
        const payload = buildPayloadFrom(actionBtn, id);
        const result = await awaitTask("/api/build", payload, "Build", logFor(actionBtn));
        const where = result && result.branch ? "Built on " + result.branch : "Build finished";
        if (result && result.published) {
          state.results[id] = { ok: true, text: where + ". Pull request opened" + (result.pr_url ? ": " + result.pr_url : ".") };
          toast("Built and published");
        } else {
          state.results[id] = { ok: true, text: where + " (committed). No pull request was opened — use Publish to open one." };
          toast(where);
        }
      } else if (act === "publish") {
        if (!(await confirmDialog({
          title: "Publish pull request?",
          message: "This pushes an isolated branch and opens a PR on GitHub. It never merges.",
          confirmLabel: "Publish PR",
        }))) return;
        const published = await api("/api/factory/publish", {method: "POST", body: JSON.stringify({contribution: id, confirm: true})});
        state.results[id] = { ok: true, text: "Pull request opened" + (published && published.url ? ": " + published.url : ".") };
        toast("Published");
      } else if (act === "comment") {
        if (!(await confirmDialog({
          title: "Post GitHub comment?",
          message: "Post a comment on the issue linking the pull request?",
          confirmLabel: "Post comment",
        }))) return;
        const commented = await api("/api/factory/comment", {method: "POST", body: JSON.stringify({contribution: id, confirm: true})});
        toast(commented && commented.skipped ? "Comment skipped: " + (commented.reason || "no upstream issue") : "Commented");
      } else if (act === "address") {
        const detail = actionBtn.closest(".contrib-detail");
        const noPush = Boolean(detail && detail.querySelector("[data-no-push]") && detail.querySelector("[data-no-push]").checked);
        if (!(await confirmDialog({
          title: "Address review comments?",
          message: noPush
            ? "Reads the PR review comments, fixes the code, and commits locally (without pushing)."
            : "Reads the PR review comments, fixes the code, commits, and pushes to the PR branch.",
          confirmLabel: "Address review",
        }))) return;
        const payload = noPush ? {contribution: id, no_push: true} : {contribution: id, confirm: true};
        const result = await awaitTask("/api/review/address", payload, "Address review", logFor(actionBtn));
        const where = result && result.branch ? "Committed on " + result.branch : "Review addressed";
        state.results[id] = {
          ok: true,
          text: where + (result && result.pushed ? " and pushed." : " (not pushed).") + (result && result.files && result.files.length ? " Files: " + result.files.join(", ") : ""),
          addressSummary: result || null,
        };
        toast(where);
      } else if (act === "merge") {
        if (!(await confirmDialog({
          title: "Merge pull request?",
          message: "Merges only when the repo ceiling is Deliver (merge) and checks are green.",
          confirmLabel: "Merge PR",
          danger: true,
        }))) return;
        const cleanup = await confirmDialog({
          title: "Clean up local build branch?",
          message: "Delete the local build branch after merging (only if it matches the merged commit)?",
          confirmLabel: "Delete branch after merge",
        });
        const merged = await api("/api/factory/merge", {
          method: "POST", body: JSON.stringify({contribution: id, confirm: true, cleanup}),
        });
        toast(merged.cleaned_branch ? `Merged & deleted ${merged.cleaned_branch}` : "Merged");
      }
      await load();
      await closeReader(true);
    } catch (err) {
      toast(err.message);
      if (act === "build" && /holds the lock/i.test(String(err.message || ""))) {
        if (await confirmDialog({
          title: "Remove stale build lock?",
          message: "Another build holds the lock for this checkout. Remove it? Only do this if no build is running.",
          confirmLabel: "Remove lock",
          danger: true,
        })) {
          try {
            await api("/api/build/lock/remove", {method: "POST", body: JSON.stringify({contribution: id, force: true})});
            toast("Build lock removed — try Build again.");
          } catch (e2) { toast(e2.message); }
        }
      }
    }
    finally { actionBtn.disabled = false; }
    return;
  }
  const draftSpec = event.target.closest("[data-draft-spec]");
  if (draftSpec) {
    try {
      draftSpec.disabled = true;
      const result = await awaitTask("/api/spec/draft",
        {contribution: draftSpec.dataset.draftSpec}, "Draft spec", logFor(draftSpec));
      toast("Drafted " + (result && result.id) + ". Review and approve it.");
      await closeReader(true);
      await load();
    } catch (err) { toast(err.message); }
    finally { draftSpec.disabled = false; }
    return;
  }
  const exportTimeline = event.target.closest("[data-export-timeline]");
  if (exportTimeline) {
    try {
      const qs = new URLSearchParams();
      if (state.timelineKind) qs.set("kind", state.timelineKind);
      if (state.timelineRepo) qs.set("repo", state.timelineRepo);
      if (state.timelineSince) qs.set("since", state.timelineSince);
      const rows = await api("/api/context/timeline?" + qs.toString());
      const blob = new Blob([JSON.stringify(rows, null, 2)], {type: "application/json"});
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "stead-timeline.json";
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (err) { toast(err.message); }
    return;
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
      }
      render();
      toast(`Switched to ${mode} view`);
    } catch (err) { toast(err.message); }
    return;
  }
  const previewBundleBtn = event.target.closest("[data-preview-bundle]");
  if (previewBundleBtn) {
    const cid = previewBundleBtn.dataset.previewBundle;
    const rawBudget = await promptDialog({
      title: "Context bundle budget",
      message: "Maximum characters for the assembled bundle (optional: append ',private' to include private docs on OSS repos).",
      value: "12000",
      confirmLabel: "Assemble bundle",
    });
    if (rawBudget === null) return;
    const parts = rawBudget.split(",").map(s => s.trim());
    const budget = Number(parts[0] || "12000");
    if (!Number.isInteger(budget) || budget < 200) { toast("Budget must be an integer >= 200"); return; }
    const includePrivate = parts.slice(1).some(p => p.toLowerCase() === "private");
    try {
      previewBundleBtn.disabled = true;
      const qs = `contribution=${encodeURIComponent(cid)}&budget=${encodeURIComponent(budget)}&include_private=${includePrivate ? "1" : "0"}`;
      const res = await api("/api/context/bundle?" + qs);
      const summary = `${res.mandatory_count} mandatory, ${res.relevant_count} relevant (${res.used_chars}/${res.budget} chars):\n\n` + (res.markdown || "");
      await promptDialog({
        title: `Context bundle (${res.used_chars}/${res.budget} chars)`,
        message: (res.items || []).map(i => `${i.id} [${i.tier}]`).join(", "),
        value: summary,
        multiline: true,
        confirmLabel: "Close",
      });
    } catch (err) { toast(err.message); }
    finally { previewBundleBtn.disabled = false; }
    return;
  }
  const compactPrev = event.target.closest("[data-compact-preview]");
  const compactApply = event.target.closest("[data-compact-apply]");
  if (compactPrev || compactApply) {
    const quarter = (document.getElementById("compact-quarter")?.value ?? "").trim();
    const includePrivate = Boolean(document.getElementById("compact-private")?.checked);
    const generate = Boolean(document.getElementById("compact-generate")?.checked);
    const dryRun = Boolean(compactPrev);
    if (!dryRun) {
      if (!(await confirmDialog({
        title: "Write quarterly history summary?",
        message: `Compact ${quarter} events from history/events.jsonl into history/${quarter}.md?`,
        confirmLabel: "Write summary",
      }))) return;
    }
    const btn = compactPrev || compactApply;
    try {
      btn.disabled = true;
      const res = await api("/api/context/compact", {
        method: "POST",
        body: JSON.stringify({quarter, dry_run: dryRun, include_private: includePrivate, generate, confirm: !dryRun}),
      });
      const verb = dryRun ? "Previewed" : "Wrote";
      const msg = `${verb} ${res.path} (${res.event_count} event(s)).`;
      const out = document.getElementById("compact-result");
      if (out) out.textContent = msg;
      const pre = document.getElementById("compact-preview");
      if (pre) { pre.textContent = res.markdown || ""; pre.hidden = !res.markdown; }
      toast(msg);
    } catch (err) { toast(err.message); }
    finally { btn.disabled = false; }
    return;
  }
  const repairBtn = event.target.closest("[data-repair-ci]");
  if (repairBtn) {
    const cid = repairBtn.dataset.repairCi;
    const detail = repairBtn.closest(".contrib-detail") || (slotFor(cid) && slotFor(cid).querySelector(".contrib-detail"));
    const noPush = Boolean(detail && detail.querySelector("[data-no-push]") && detail.querySelector("[data-no-push]").checked);
    if (!(await confirmDialog({
      title: "Repair failing CI?",
      message: noPush
        ? "Fetch failing CI logs and run a resumable local repair build (without pushing)?"
        : "Fetch failing GitHub Actions logs, run a resumable repair build, and push fixes to the PR branch?",
      confirmLabel: "Repair CI",
    }))) return;
    try {
      repairBtn.disabled = true;
      const payload = noPush ? {contribution: cid, no_push: true} : {contribution: cid, push: true, confirm: true};
      await awaitTask("/api/repair", payload, "CI repair");
      toast("CI repair finished");
      await load();
    } catch (err) { toast(err.message); }
    finally { repairBtn.disabled = false; }
    return;
  }
  const detectChecks = event.target.closest("[data-detect-checks]");
  if (detectChecks) {
    const repoId = detectChecks.dataset.detectChecks;
    try {
      detectChecks.disabled = true;
      const res = await api("/api/repo/detect-checks", {method: "POST", body: JSON.stringify({repo: repoId})});
      if (!res.detected) { toast("No standard test runner detected: " + (res.reason || "")); return; }
      if (await confirmDialog({
        title: "Apply detected check command?",
        message: `Detected ${res.stack} (${res.reason}): ${res.command}`,
        confirmLabel: "Save checks",
      })) {
        await api("/api/repo", {method: "POST", body: JSON.stringify({id: repoId, checks: res.command})});
        toast("Saved checks: " + res.command);
        await load();
      }
    } catch (err) { toast(err.message); }
    finally { detectChecks.disabled = false; }
    return;
  }
  const backupBtn = event.target.closest("[data-backup-create]");
  if (backupBtn) {
    try {
      backupBtn.disabled = true;
      const includePrivate = document.getElementById("backup-private") ? document.getElementById("backup-private").checked : true;
      const res = await api("/api/backup", {method: "POST", body: JSON.stringify({include_private: includePrivate})});
      const out = document.getElementById("backup-result");
      const msg = `Backup saved: ${res.path} (${res.file_count} file(s), ${formatBytes(res.bytes)})`;
      if (out) out.textContent = msg;
      toast("Backup created");
    } catch (err) { toast(err.message); }
    finally { backupBtn.disabled = false; }
    return;
  }
  const gcPrev = event.target.closest("[data-gc-preview]");
  const gcApply = event.target.closest("[data-gc-apply]");
  if (gcPrev || gcApply) {
    const rawDays = (document.getElementById("gc-days")?.value ?? "").trim();
    const rawKeep = (document.getElementById("gc-keep")?.value ?? "").trim();
    const factory = (document.getElementById("gc-factory")?.value ?? "").trim();
    if (!rawDays || !rawKeep) {
      toast("Enter non-negative whole numbers for days and keep newest.");
      return;
    }
    const days = Number(rawDays);
    const keep = Number(rawKeep);
    if (!Number.isInteger(days) || days < 0 || !Number.isInteger(keep) || keep < 0) {
      toast("Days and keep newest must be non-negative whole numbers.");
      return;
    }
    const dryRun = Boolean(gcPrev);
    if (!dryRun) {
      const scope = factory ? ` for ${factory}` : "";
      if (!(await confirmDialog({
        title: "Prune old factory run logs?",
        message: `Delete run folders${scope} older than ${days} day(s) beyond the newest ${keep} per factory? context/ markdown and metrics are never touched.`,
        confirmLabel: "Prune runs",
        danger: true,
      }))) return;
    }
    const btn = gcPrev || gcApply;
    try {
      btn.disabled = true;
      const res = await api("/api/gc", {
        method: "POST",
        body: JSON.stringify({older_than_days: days, keep_last: keep, factory, dry_run: dryRun, confirm: !dryRun}),
      });
      const kb = (res.bytes_reclaimed / 1024).toFixed(1);
      const verb = dryRun ? "Would prune" : "Pruned";
      const msg = `${verb} ${res.pruned_count} run artifact(s) (${kb} KiB); kept ${res.kept_count}.`;
      const out = document.getElementById("gc-result");
      if (out) out.textContent = msg;
      toast(msg);
    } catch (err) { toast(err.message); }
    finally { btn.disabled = false; }
    return;
  }
  const pubStead = event.target.closest("[data-publish-stead]");
  if (pubStead) {
    const dir = await promptDialog({
      title: "Publish .stead/ context",
      message: "Optional target directory (leave blank to export into the repo's code_path/.stead/).",
      placeholder: "Optional target directory",
      confirmLabel: "Publish",
      allowEmpty: true,
    });
    if (dir === null) return;
    try {
      pubStead.disabled = true;
      const body = {repo: pubStead.dataset.publishStead};
      if (dir.trim()) body.dir = dir.trim();
      const result = await api("/api/context/publish", {method: "POST", body: JSON.stringify(body)});
      toast(`Published .stead/ (${result.specs} specs, ${result.docs} docs)`);
    } catch (err) { toast(err.message); }
    finally { pubStead.disabled = false; }
    return;
  }
  const fileIssueBtn = event.target.closest("[data-file-issue]");
  if (fileIssueBtn) {
    const cid = fileIssueBtn.dataset.fileIssue;
    const title = fileIssueBtn.dataset.title || cid;
    if (!(await confirmDialog({
      title: "File issue upstream?",
      message: `Create a public GitHub issue for "${title}" using gh? Requires allow_issue_file: true on the repo.`,
      confirmLabel: "File issue",
    }))) return;
    try {
      fileIssueBtn.disabled = true;
      const lblInput = fileIssueBtn.parentElement && fileIssueBtn.parentElement.querySelector("[data-file-issue-labels]");
      const labels = lblInput && lblInput.value.trim()
        ? lblInput.value.split(",").map(s => s.trim()).filter(Boolean) : [];
      const result = await api("/api/contribution/file", {
        method: "POST",
        body: JSON.stringify({contribution: cid, confirm: "file_issue", labels}),
      });
      toast(`Filed #${result.number}: ${result.url}`);
      await load();
    } catch (err) { toast(err.message); }
    finally { fileIssueBtn.disabled = false; }
    return;
  }
  const runAcc = event.target.closest("[data-run-acceptance]");
  if (runAcc) {
    try {
      runAcc.disabled = true;
      const box = runAcc.closest(".fields");
      const pathInput = box && box.querySelector("[data-acceptance-path]");
      const payload = {contribution: runAcc.dataset.runAcceptance};
      if (pathInput && pathInput.value.trim()) payload.path = pathInput.value.trim();
      const res = await api("/api/spec/acceptance", {method: "POST", body: JSON.stringify(payload)});
      toast(res.ok ? "Acceptance passed (" + res.mode + ")" : "Acceptance failed: " + (res.output || "").slice(0, 120));
    } catch (err) { toast(err.message); }
    finally { runAcc.disabled = false; }
    return;
  }
  const reviewBtn = event.target.closest("[data-review]");
  if (reviewBtn) {
    try {
      reviewBtn.disabled = true;
      const detail = reviewBtn.closest(".contrib-detail");
      const reqIndep = Boolean(detail && detail.querySelector("[data-review-independent]") && detail.querySelector("[data-review-independent]").checked);
      const payload = {contribution: reviewBtn.dataset.review};
      if (reqIndep) payload.require_independent = true;
      const result = await awaitTask("/api/review", payload, "Review", logFor(reviewBtn));
      const crit = Array.isArray(result && result.criteria) ? result.criteria : [];
      const metCount = crit.filter(c => c && c.status === "met").length;
      const critSuffix = crit.length ? ` (${metCount}/${crit.length} criteria met)` : "";
      const staticCount = Array.isArray(result && result.static_findings) ? result.static_findings.length : 0;
      const staticSuffix = staticCount ? ` · ${staticCount} static finding(s)` : "";
      toast((result && result.verdict ? result.verdict + critSuffix + staticSuffix + ": " : "") +
            ((result && result.reason) || "Review finished"));
    } catch (err) { toast(err.message); }
    finally { reviewBtn.disabled = false; }
    return;
  }
  const assembleBtn = event.target.closest("[data-assemble]");
  if (assembleBtn) {
    try {
      assembleBtn.disabled = true;
      const detail = assembleBtn.closest(".contrib-detail");
      const reachEl = detail && detail.querySelector('[data-build-options] [name="reach"]');
      const payload = {factory: "feature-builder", contribution: assembleBtn.dataset.assemble};
      if (reachEl && reachEl.value) payload.reach = reachEl.value;
      const result = await api("/api/factory/run", {method: "POST", body: JSON.stringify(payload)});
      toast(result.generated ? "Draft " + result.output_path : "Shadow run " + result.run_id + " · " + result.run_dir);
      await load();
    } catch (err) { toast(err.message); }
    finally { assembleBtn.disabled = false; }
    return;
  }
  const factoryDelete = event.target.closest("[data-factory-delete]");
  if (factoryDelete) {
    const name = factoryDelete.dataset.factoryDelete;
    if (!(await confirmDialog({
      title: "Delete factory " + name + "?",
      message: "This removes its definition, prompts, and evals.",
      confirmLabel: "Delete factory",
      danger: true,
    }))) return;
    try {
      factoryDelete.disabled = true;
      try {
        await api("/api/factory/delete", {method: "POST", body: JSON.stringify({name})});
      } catch (err) {
        if (!(await confirmDialog({
          title: "Force delete factory?",
          message: err.message + "\n\nForce delete anyway?",
          confirmLabel: "Force delete",
          danger: true,
        }))) throw err;
        await api("/api/factory/delete", {method: "POST", body: JSON.stringify({name, force: true})});
      }
      toast("Deleted factory " + name);
      await load();
    } catch (err) { toast(err.message); }
    finally { factoryDelete.disabled = false; }
    return;
  }
  const publishBtn = event.target.closest("[data-publish]");
  if (publishBtn) {
    if (!(await confirmDialog({
      title: "Publish pull request?",
      message: "This pushes a branch and opens a PR on GitHub.",
      confirmLabel: "Publish PR",
    }))) return;
    try {
      const result = await api("/api/factory/publish", {method: "POST", body: JSON.stringify({
        contribution: publishBtn.dataset.publish, confirm: true,
      })});
      toast("Published " + (result.url || ""));
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const mergeBtn = event.target.closest("[data-merge]");
  if (mergeBtn) {
    if (!(await confirmDialog({
      title: "Merge pull request?",
      message: "Merges only when the repo ceiling is Deliver (merge) and the checks are green.",
      confirmLabel: "Merge PR",
      danger: true,
    }))) return;
    try {
      const result = await api("/api/factory/merge", {method: "POST", body: JSON.stringify({
        contribution: mergeBtn.dataset.merge, confirm: true,
      })});
      toast("Merged " + (result.url || ""));
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const commentBtn = event.target.closest("[data-comment]");
  if (commentBtn) {
    if (!(await confirmDialog({
      title: "Post GitHub comment?",
      message: "Post a comment on the issue linking the PR?",
      confirmLabel: "Post comment",
    }))) return;
    try {
      const result = await api("/api/factory/comment", {method: "POST", body: JSON.stringify({
        contribution: commentBtn.dataset.comment, confirm: true,
      })});
      toast(result.skipped ? "Comment skipped: " + (result.reason || "no upstream issue") : "Comment " + (result.updated ? "updated" : "created"));
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const modelTest = event.target.closest("[data-model-test]");
  if (modelTest) {
    const out = document.getElementById("model-test-result");
    if (out) out.textContent = "Testing…";
    try {
      const r = await api("/api/model/test", {method: "POST", body: "{}"});
      if (out) out.textContent = "ok · " + r.name + " · " + r.ms + " ms · reply: " + r.reply;
      toast("Model works");
    } catch (err) { if (out) out.textContent = err.message; toast(err.message); }
    return;
  }
  const benchHist = event.target.closest("[data-model-bench-history]");
  if (benchHist) {
    benchHist.disabled = true;
    try {
      const r = await api("/api/model/bench/history");
      state.benchHistory = r;
      render();
      if (!(r.comparison || []).length) toast("No model benchmark history yet");
    } catch (err) { toast(err.message); }
    finally { benchHist.disabled = false; }
    return;
  }
  const modelBench = event.target.closest("[data-model-bench]");
  if (modelBench) {
    const out = document.getElementById("model-test-result");
    if (out) out.textContent = "Benchmarking model readiness…";
    modelBench.disabled = true;
    try {
      const roleEl = document.getElementById("model-bench-role");
      const suiteEl = document.getElementById("model-bench-suite");
      const timeoutEl = document.getElementById("model-bench-timeout");
      const body = {
        role: (roleEl && roleEl.value) || "build",
        suite: (suiteEl && suiteEl.value) || "all",
        async: true,
      };
      const rawTimeout = timeoutEl ? timeoutEl.value.trim() : "";
      if (rawTimeout) body.timeout = rawTimeout;
      const r = await awaitTask("/api/model/bench", body, "Model benchmark");
      try { state.benchHistory = await api("/api/model/bench/history"); } catch {}
      render();
      const outNow = document.getElementById("model-test-result");
      if (outNow && r) {
        const verdict = r.ready ? "READY" : "NOT READY";
        const rows = (r.checks || []).map(c =>
          `<div style="margin-top:2px"><strong>${c.passed ? "PASS" : "FAIL"}</strong> · ${esc(c.label || c.id)} (${c.ms} ms) — ${esc(c.detail || "")}</div>`
        ).join("");
        outNow.innerHTML = `<div><strong>${verdict}</strong> · ${esc(r.model || r.role)} (${r.passed}/${r.total} passed)</div>${rows}`;
      }
      toast(r && r.ready ? "Model is ready for builds" : "Model failed readiness checks");
    } catch (err) { if (out) out.textContent = err.message; toast(err.message); }
    finally { modelBench.disabled = false; }
    return;
  }
  const modelList = event.target.closest("[data-model-list]");
  if (modelList) {
    const out = document.getElementById("model-test-result");
    try {
      const r = await api("/api/model/list", {method: "POST", body: "{}"});
      if (out) out.textContent = r.models.length ? r.models.join(", ") : "(no models)";
    } catch (err) { if (out) out.textContent = err.message; toast(err.message); }
    return;
  }
  const modelEdit = event.target.closest("[data-model-edit]");
  if (modelEdit) {
    const name = modelEdit.dataset.modelEdit;
    const p = ((state.snap.model_profiles || {}).profiles || {})[name];
    const form = document.getElementById("add-model");
    if (form && p) {
      form.querySelector('[name="profile"]').value = name;
      form.querySelector('[name="provider"]').value = p.provider || "";
      form.querySelector('[name="name"]').value = p.name || "";
      form.querySelector('[name="base_url"]').value = p.base_url || "";
      form.querySelector('[name="api_key_env"]').value = p.key_env || "";
      form.querySelector('[name="call_timeout"]').value = p.call_timeout || "";
      form.querySelector('[name="context"]').value = p.context || "";
      const ip = form.querySelector('[name="input_price"]');
      if (ip) ip.value = p.input_price_per_mtok != null ? String(p.input_price_per_mtok) : "";
      const op = form.querySelector('[name="output_price"]');
      if (op) op.value = p.output_price_per_mtok != null ? String(p.output_price_per_mtok) : "";
      const mt = form.querySelector('[name="max_tokens"]');
      if (mt) mt.value = p.max_tokens ? String(p.max_tokens) : "";
      const pc = form.querySelector('[name="prompt_caching"]');
      if (pc) pc.checked = Boolean(p.prompt_caching);
      form.querySelector('[name="api_key"]').value = "";
      form.querySelector('[name="name"]').focus();
    }
    return;
  }
  const modelRemove = event.target.closest("[data-model-remove]");
  if (modelRemove) {
    if (!(await confirmDialog({
      title: "Remove model profile?",
      message: "Remove the saved profile " + modelRemove.dataset.modelRemove + "?",
      confirmLabel: "Remove",
      danger: true,
    }))) return;
    try {
      await api("/api/model/remove", {method: "POST", body: JSON.stringify({profile: modelRemove.dataset.modelRemove})});
      toast("Profile removed");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const evals = event.target.closest("[data-evals]");
  if (evals) {
    try {
      const form = evals.closest("[data-promote]");
      const version = form && form.querySelector("select") ? form.querySelector("select").value : "";
      const result = await api("/api/eval/status", {method: "POST", body: JSON.stringify({
        factory: evals.dataset.evals, version,
      })});
      state.evals[evals.dataset.evals] = result;
      render();
    } catch (err) { toast(err.message); }
    return;
  }
  const evalReplay = event.target.closest("[data-eval-replay]");
  if (evalReplay) {
    try {
      evalReplay.disabled = true;
      const factory = evalReplay.dataset.evalReplay;
      const live = !!(document.getElementById("eval-replay-live") && document.getElementById("eval-replay-live").checked);
      const role = (document.getElementById("eval-replay-role") && document.getElementById("eval-replay-role").value) || "build";
      const result = live
        ? await awaitTask("/api/eval/replay", {factory, live, role, async: true}, "Live pipeline replay")
        : await api("/api/eval/replay", {method: "POST", body: JSON.stringify({factory, live, role})});
      if (state.evals[factory]) state.evals[factory].pipeline = result;
      toast(`Pipeline evals: ${result.passed}/${result.total} passed`);
      render();
    } catch (err) { toast(err.message); }
    finally { evalReplay.disabled = false; }
    return;
  }
  const evalClose = event.target.closest("[data-eval-close]");
  if (evalClose) {
    delete state.evals[evalClose.dataset.evalClose];
    render();
    return;
  }
  if (event.target.closest("[data-watch]")) {
    try {
      const result = await api("/api/factory/watch", {method: "POST", body: "{}"});
      toast("assembled " + result.ran.length + ", skipped " + result.skipped.length);
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const watchBuildBtn = event.target.closest("[data-watch-build]");
  if (watchBuildBtn) {
    if (state.watchBuildBusy) return;
    const wantPublish = Boolean(document.getElementById("watch-publish")?.checked);
    const wantMerge = Boolean(document.getElementById("watch-merge")?.checked);
    const suffix = wantMerge
      ? " Will also publish PRs and merge when a repo's ceiling is Deliver and gates pass."
      : wantPublish
        ? " Will also publish PRs for repos whose ceiling allows it."
        : " Publish and merge stay separate actions.";
    if (!(await confirmDialog({
      title: "Build all watched specs?",
      message: "Each build stays within its repo's autonomy ceiling and commits locally." + suffix,
      confirmLabel: "Watch and build",
      danger: wantMerge,
    }))) return;
    const rawWorkers = (document.getElementById("watch-workers")?.value ?? "1").trim();
    const workers = Math.max(1, Math.min(8, Number(rawWorkers) || 1));
    try {
      state.watchBuildBusy = true;
      state.globalActivity = "Running watched builds…";
      render();
      const body = { build: true, workers, async: true };
      if (wantPublish) { body.publish = true; body.confirm = true; }
      if (wantMerge) { body.merge = true; body.confirm = true; }
      const result = await awaitTask(
        "/api/factory/watch",
        body,
        "Watched builds",
      );
      const ran = (result && result.ran) ? result.ran.length : 0;
      const skipped = (result && result.skipped) ? result.skipped.length : 0;
      toast("built " + ran + ", skipped " + skipped);
      await load();
    } catch (err) { toast(err.message); }
    finally {
      state.watchBuildBusy = false;
      state.globalActivity = "";
      render();
    }
    return;
  }
  if (event.target.closest("[data-init]")) {
    try {
      await api("/api/init", {method: "POST", body: "{}"});
      toast("Index rebuilt");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const syncCtx = event.target.closest("[data-sync-context]");
  if (syncCtx) {
    const push = syncCtx.dataset.syncContext === "1";
    if (push && !(await confirmDialog({
      title: "Sync and push context?",
      message: "Commits changes under context/ and inbox/ only, pulls with rebase, and pushes to the git remote.",
      confirmLabel: "Sync & push",
    }))) return;
    syncCtx.disabled = true;
    const out = document.getElementById("context-sync-result");
    const msgEl = document.getElementById("context-sync-message");
    const message = msgEl ? msgEl.value.trim() : "";
    try {
      const res = await api("/api/sync/context", {
        method: "POST",
        body: JSON.stringify({push, confirm: push, message}),
      });
      if (res.committed && msgEl) msgEl.value = "";
      const parts = [];
      if (res.committed) {
        const n = (res.files || []).length;
        parts.push("committed " + n + " file" + (n === 1 ? "" : "s") + (res.commit ? " (" + res.commit + ")" : ""));
      } else {
        parts.push("no local context changes");
      }
      if (res.remote) {
        if (res.pulled) parts.push("pulled");
        if (res.pushed) parts.push("pushed");
      } else {
        parts.push("local only (no remote)");
      }
      const summary = "Context sync: " + parts.join(", ");
      if (out) out.textContent = summary;
      toast(summary);
      await load();
    } catch (err) {
      if (out) out.textContent = err.message;
      toast(err.message);
    } finally {
      syncCtx.disabled = false;
    }
    return;
  }
  if (event.target.closest("[data-init-reset]")) {
    if (!(await confirmDialog({
      title: "Reset index and runs?",
      message: "This drops all logged runs and resets prompt promotions to the highest version. Markdown notes in context/ are unchanged.",
      confirmLabel: "Reset state.db",
      danger: true,
    }))) return;
    try {
      await api("/api/init", {method: "POST", body: JSON.stringify({reset: true})});
      toast("Index and runs reset");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  if (event.target.closest("[data-stop]") || event.target.closest("[data-start]")) {
    const stopping = !!event.target.closest("[data-stop]");
    try {
      const result = await api("/api/factory/" + (stopping ? "stop" : "start"),
        {method: "POST", body: "{}"});
      toast(result.stopped ? "Builds stopped" : "Builds resumed");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  if (event.target.closest("[data-doctor]")) {
    const out = document.getElementById("doctor-result");
    try {
      const report = await api("/api/doctor");
      if (out) out.innerHTML = renderDoctorReport(report);
    } catch (err) { if (out) out.textContent = err.message; toast(err.message); }
    return;
  }
  const doctorFixBtn = event.target.closest("[data-doctor-fix], [data-doctor-preview]");
  if (doctorFixBtn) {
    const dryRun = doctorFixBtn.hasAttribute("data-doctor-preview");
    try {
      const result = await api("/api/doctor/fix", {
        method: "POST",
        body: JSON.stringify({dry_run: dryRun}),
      });
      const fixed = result.fixed || [];
      const report = result.report || await api("/api/doctor");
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
    return;
  }
  if (event.target.closest("[data-search-close]")) { clearSearch(); document.getElementById("q").focus(); return; }
  if (event.target.closest("[data-metrics]")) {
    await loadMetrics();
    return;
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
        if (res === null) return;
        rule = res;
      }
      await api("/api/metrics/mark", {method: "POST", body: JSON.stringify({
        record: mark.dataset.mark, correct: mark.dataset.correct === "true",
        rule,
      })});
      toast("Verdict recorded" + (rule ? " + rule proposed" : ""));
      await loadMetrics();
    } catch (err) { toast(err.message); }
    return;
  }
  const monitor = event.target.closest("[data-monitor]");
  if (monitor) {
    const interval = (document.getElementById("schedule-interval") || {}).value || "";
    if (!interval) { toast("Pick an interval first"); return; }
    const merge = Boolean(document.getElementById("monitor-merge") && document.getElementById("monitor-merge").checked);
    const install = monitor.dataset.monitor === "install";
    if (install && !(await confirmDialog({
      title: "Install monitor task?",
      message: "Install the " + interval + " monitor task? It syncs and builds + publishes watched specs on a schedule." + (merge ? " Merge is enabled for Deliver repos." : ""),
      confirmLabel: "Install",
      danger: merge,
    }))) return;
    try {
      const result = await api("/api/schedule", {method: "POST", body: JSON.stringify({
        interval, watch: true, merge, install,
      })});
      if (install) { toast("Monitor task installed"); }
      else { state.scheduleText = result.text; render(); }
    } catch (err) { toast(err.message); }
    return;
  }
  if (event.target.closest("[data-hook]")) {
    try {
      const result = await api("/api/hook", {method: "POST", body: JSON.stringify({create: true})});
      state.hookToken = result.token;
      toast("Copy the webhook token now");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  if (event.target.closest("[data-hook-revoke]")) {
    if (!(await confirmDialog({
      title: "Revoke webhook token?",
      message: "Disables POST /hook until you create a new token.",
      confirmLabel: "Revoke",
      danger: true,
    }))) return;
    try {
      await api("/api/hook", {method: "POST", body: JSON.stringify({revoke: true})});
      state.hookToken = "";
      toast("Webhook token revoked");
      await load();
    } catch (err) { toast(err.message); }
    return;
  }
  const sched = event.target.closest("[data-schedule]");
  if (sched) {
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
    return;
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
    return;
  }
  const nav = event.target.closest("[data-nav]");
  if (nav) {
    if (nav.dataset.settingsJump) state.settingsTab = nav.dataset.settingsJump;
    await go(nav.dataset.nav);
    return;
  }
  const wikiOpen = event.target.closest("[data-wiki-open]");
  const wikiHeading = event.target.closest("[data-wiki-heading]");
  if (wikiHeading) {
    const targetEl = document.getElementById(wikiHeading.dataset.wikiHeading);
    if (targetEl && targetEl.scrollIntoView) targetEl.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  const cancelTaskBtn = event.target.closest("[data-cancel-task]");
  if (cancelTaskBtn) {
    try {
      await api("/api/task/cancel", { method: "POST", body: JSON.stringify({ id: cancelTaskBtn.dataset.cancelTask }) });
      toast("Task cancelled");
      await loadTasks();
      render();
    } catch (err) { toast(err.message); }
    return;
  }
  const inboxKindBtn = event.target.closest("[data-inbox-kind]");
  if (inboxKindBtn) {
    state.inboxKind = inboxKindBtn.dataset.inboxKind || "";
    render();
    return;
  }
  if (event.target.closest("[data-wiki-search-clear]")) {
    state.wikiSearchQ = "";
    state.wikiSearchResults = null;
    render();
    return;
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
    return;
  }
  if (wikiOpen) { state.wikiSearchQ = ""; state.wikiSearchResults = null; await openWiki(wikiOpen.dataset.wikiOpen); return; }
  if (event.target.closest("[data-wiki-picker]")) {
    state.wikiRepo = "";
    state.wiki = null;
    state.wikiPath = "";
    state.wikiPageData = null;
    state.wikiSearchQ = "";
    state.wikiSearchResults = null;
    syncWikiHash();
    render();
    return;
  }
  const wikiPageBtn = event.target.closest("[data-wiki-page]");
  if (wikiPageBtn) { await openWikiPage(wikiPageBtn.dataset.wikiPage); return; }
  if (event.target.closest("[data-wiki-home]")) {
    state.wikiPath = "";
    state.wikiPageData = null;
    syncWikiHash();
    render();
    return;
  }
  if (event.target.closest("[data-wiki-arrange]")) {
    state.wikiArrange = !state.wikiArrange;
    render();
    return;
  }
  if (event.target.closest("[data-wiki-request-open]")) {
    state.wikiRequestForm = true;
    render();
    return;
  }
  if (event.target.closest("[data-wiki-request-cancel]")) {
    state.wikiRequestForm = false;
    render();
    return;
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
    return;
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
    return;
  }
  const wikiClose = event.target.closest("[data-wiki-close-request]");
  if (wikiClose) {
    if (!(await confirmDialog({
      title: "Mark request done?",
      message: "Closes this wiki change request.",
      confirmLabel: "Mark done",
    }))) return;
    try {
      await api("/api/wiki/action", {method: "POST", body: JSON.stringify({
        action: "close_request", id: wikiClose.dataset.wikiCloseRequest,
      })});
      toast("Request closed");
      await openWikiPage(state.wikiPath);
    } catch (err) { toast(err.message); }
    return;
  }
  if (event.target.id === "welcome-continue") { await load(); return; }
  if (event.target.id === "welcome-go-repos") { await load(); go("repos", { reposTab: "repos" }); return; }
  if (event.target.id === "welcome-go-settings") { state.settingsTab = "models"; await load(); go("settings"); return; }
  if (event.target.id === "close-reader") { closeReader(); return; }
  const toggle = event.target.closest("[data-toggle-contrib]");
  if (toggle) { toggleContrib(toggle.dataset.toggleContrib); return; }
  const open = event.target.closest("[data-open]");
  if (open && !event.target.closest("select")) openReader(open.dataset.type, open.dataset.id);
});
async function fetchTimeline() {
  const qs = new URLSearchParams();
  if (state.timelineKind) qs.set("kind", state.timelineKind);
  if (state.timelineRepo) qs.set("repo", state.timelineRepo);
  if (state.timelineSince) qs.set("since", state.timelineSince);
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
document.body.addEventListener("change", async (event) => {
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
  const roleSel = event.target.closest("[data-account-role]");
  if (roleSel) {
    try {
      await api("/api/account/role", {method: "POST", body: JSON.stringify({name: roleSel.dataset.accountRole, role: roleSel.value})});
      toast(`Role for ${roleSel.dataset.accountRole} set to ${roleSel.value}`);
      await load();
    } catch (err) { toast(err.message); }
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
      const value = field === "trust_checks" && repo.value === "off" ? "" : repo.value;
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
      const labels = {code_path: "Code path", default_branch: "Default branch", url: "Repo URL", notes: "Notes"};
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
});
document.body.addEventListener("submit", async (event) => {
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
    || form.id === "save-object" || form.id === "save-body" || form.id === "save-title" || form.id === "save-spec"
    || form.id === "add-spec" || form.id === "onboard" || form.id === "welcome"
    || form.id === "add-actor" || form.id === "use-actor" || form.id === "add-account" || form.id === "set-model" || form.id === "set-factory"
    || form.id === "add-model"
    || form.id === "new-factory" || form.id === "log-run" || form.id === "import-inbox" || form.dataset.promote
    || form.id === "wiki-request" || form.id === "wiki-search"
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
        title: data.title, url: data.url, deployment: data.deployment || "single",
      })});
      if (result.access_token) {
        document.getElementById("main").innerHTML = `<div class="welcome">
          <h2>Shared server</h2>
          <p>${esc(result.next || "")}</p>
          <p><strong>${esc(result.access_token)}</strong></p>
          <p class="meta">Copy it now. It will not be shown again. This window stays on this computer until you start Docker.</p>
          <button type="button" class="primary" id="welcome-continue">Continue on this computer</button>
        </div>`;
        return;
      }
      toast("Project created");
      document.getElementById("main").innerHTML = renderWelcomeNextSteps(data.title);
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
    } else if (form.id === "use-actor") {
      await api("/api/actor/use", {method: "POST", body: JSON.stringify({id: data.id})});
      toast("Writing as " + data.id);
    } else if (form.id === "add-account") {
      const result = await api("/api/account", {method: "POST", body: JSON.stringify({name: data.name, actor: data.actor, role: data.role || "editor"})});
      state.accountPassword = result.password || "";
      state.accountName = result.name || data.name;
      toast("Sign-in added. Copy the password.");
      form.reset();
    } else if (form.id === "add-actor") {
      await api("/api/actor", {method: "POST", body: JSON.stringify(data)});
      toast("Actor added");
      form.reset();
    } else if (form.id === "new-factory") {
      const result = await api("/api/factory/new", {method: "POST", body: JSON.stringify({name: data.name, title: data.title})});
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
      state.wikiSearchQ = q;
      if (!q) {
        state.wikiSearchResults = null;
      } else {
        state.wikiSearchResults = await api(
          "/api/search?q=" + encodeURIComponent(q) + "&repo=" + encodeURIComponent(state.wikiRepo || ""),
        );
      }
      render();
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
      if (data.title && data.title !== form.dataset.origTitle) {
        await api("/api/title", {method: "POST", body: JSON.stringify({
          type: form.dataset.type, id: form.dataset.id, title: data.title,
        })});
      }
      await api("/api/object/body", {method: "POST", body: JSON.stringify({
        type: form.dataset.type, id: form.dataset.id, body: data.body,
      })});
      setReaderDirty(false);
      toast("Saved");
      await load();
      await openReader(form.dataset.type, form.dataset.id);
      return;
    } else if (form.id === "save-title") {
      await api("/api/title", {method: "POST", body: JSON.stringify({
        type: form.dataset.type, id: form.dataset.id, title: data.title,
      })});
      toast("Renamed");
      await load();
      await openReader(form.dataset.type, form.dataset.id);
      return;
    } else if (form.id === "save-spec") {
      await api("/api/contribution/body", {method: "POST", body: JSON.stringify({
        id: form.dataset.id, body: data.body,
      })});
      setReaderDirty(false);
      toast("Public spec saved");
      const inDrawer = document.getElementById("reader").open;
      await load();
      if (inDrawer) await openReader("contribution", form.dataset.id);
      return;
    } else if (form.id === "save-body") {
      await api("/api/object/body", {method: "POST", body: JSON.stringify({
        type: form.dataset.type, id: form.dataset.id, body: data.body,
      })});
      toast("Note saved");
      await load();
      await openReader(form.dataset.type, form.dataset.id);
      return;
    } else if (form.dataset.triage) {
      await api("/api/inbox/triage", {method: "POST", body: JSON.stringify({
        name: form.dataset.triage, type: data.type, project: data.project, title: data.title,
      })});
      toast("Filed into context");
    } else if (form.id === "capture") {
      await api("/api/capture", {method: "POST", body: JSON.stringify(data)});
      toast("Dropped in inbox");
      form.reset();
    } else {
      const payload = {factory: form.dataset.factory};
      if (form.dataset.needs === "project") payload.project = data.project;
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
});
document.getElementById("q").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); runSearch(event.target.value.trim()); }
  if (event.key === "Escape" && event.target.value) {
    event.stopPropagation();
    event.target.value = ""; state.q = ""; clearSearch(); render();
  }
});
document.getElementById("q").addEventListener("input", (event) => {
  state.q = event.target.value.trim().toLowerCase();
  render();
});
document.getElementById("palette").addEventListener("input", (event) => {
  if (event.target.id === "palette-input") {
    state.paletteQ = event.target.value;
    state.paletteIdx = 0;
    renderPaletteList();
    if (typeof schedulePaletteSearch === "function") schedulePaletteSearch(state.paletteQ);
  }
});
document.getElementById("palette").addEventListener("keydown", async (event) => {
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
let _dragTask = null;
document.body.addEventListener("dragstart", (event) => {
  const card = event.target.closest && event.target.closest("[data-task-drag]");
  if (!card) return;
  _dragTask = { id: card.dataset.taskDrag, prev: card.dataset.taskStatus || "" };
  card.classList.add("dragging");
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", _dragTask.id);
  }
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
    const form = event.target.closest && event.target.closest("#save-object, #save-spec");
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
    if (next !== idx) {
      event.preventDefault();
      tabs[next].click();
    }
    return;
  }
  const inField = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
  const modalOpen = document.getElementById("reader").open || document.getElementById("modal").open || document.getElementById("palette").open;
  if (event.key === "?" && !inField && !modalOpen) {
    event.preventDefault();
    openShortcuts();
    return;
  }
  if (event.key === "/" && document.activeElement.id !== "q" && !inField && !modalOpen) {
    event.preventDefault();
    document.getElementById("q").focus();
  }
});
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
if (!location.hash) history.replaceState(null, "", "#home");
load().catch(err => {
  document.getElementById("main").innerHTML = `<div class="empty">${esc(err.message)}</div>`;
});
