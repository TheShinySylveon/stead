// Pipeline, build, review, model, eval, factory, and maintenance click handlers.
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
    const steerEl = detail.querySelector('[data-build-options] [name="steer"]');
    if (steerEl && steerEl.value && steerEl.value.trim()) payload.steer = steerEl.value.trim();
    if (chk("resume")) payload.resume = true;
    if (chk("retry")) payload.retry = true;
    if (chk("wait")) payload.wait = true;
    const incProof = detail.querySelector("[data-include-proof]");
    if (incProof && incProof.checked) payload.include_proof = true;
  }
  return Object.assign(payload, overrides);
}

async function handlePipelineClick(event) {
  const recoverySettings = event.target.closest("[data-recovery-settings]");
  if (recoverySettings) {
    state.settingsTab = recoverySettings.dataset.recoverySettings || "models";
    await go("settings");
    return true;
  }
  const recoveryClearLock = event.target.closest("[data-recovery-clear-lock]");
  if (recoveryClearLock) {
    const cid = recoveryClearLock.dataset.recoveryClearLock;
    if (!(await confirmDialog({
      title: "Clear stale build lock?",
      message: "Remove a stale checkout build lock so you can retry the build? Only do this if no build is currently running.",
      confirmLabel: "Clear lock",
      danger: true,
    }))) return true;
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
    return true;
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
    }))) return true;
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
    return true;
  }
  const diffJump = event.target.closest("[data-diff-jump]");
  if (diffJump) {
    event.preventDefault();
    event.stopPropagation();
    const file = diffJump.dataset.diffJump || "";
    const panel = diffJump.closest("[data-diff-panel]");
    if (panel && file) {
      const groups = panel.querySelectorAll("[data-diff-file]");
      for (const g of groups) {
        if (g.dataset && g.dataset.diffFile === file) {
          g.open = true;
          if (typeof g.scrollIntoView === "function") {
            g.scrollIntoView({ behavior: "smooth", block: "nearest" });
          }
          break;
        }
      }
    }
    return true;
  }
  const addDiffNote = event.target.closest("[data-add-diff-note]");
  if (addDiffNote) {
    event.preventDefault();
    event.stopPropagation();
    const cid = addDiffNote.dataset.addDiffNote;
    const panel = addDiffNote.closest("[data-diff-panel]");
    let path = (addDiffNote.dataset.path || "").trim();
    let line = Number(addDiffNote.dataset.line || 0);
    let body = "";
    if (path && line >= 1) {
      const entered = await promptDialog({
        title: "Add local review note",
        message: `${path}:${line}`,
        placeholder: "Describe what should change on this line",
        multiline: true,
        confirmLabel: "Add note",
      });
      if (entered === null) return true;
      body = String(entered || "").trim();
    } else {
      const pathEl = panel && panel.querySelector("[data-diff-note-path]");
      const lineEl = panel && panel.querySelector("[data-diff-note-line]");
      const bodyEl = panel && panel.querySelector("[data-diff-note-body]");
      path = (pathEl && pathEl.value || "").trim();
      line = Number((lineEl && lineEl.value) || 1);
      body = (bodyEl && bodyEl.value || "").trim();
      if (!body && path) {
        const entered = await promptDialog({
          title: "Add local review note",
          message: `${path}:${line >= 1 ? line : 1}`,
          placeholder: "Describe what should change on this line",
          multiline: true,
          confirmLabel: "Add note",
        });
        if (entered === null) return true;
        body = String(entered || "").trim();
      }
    }
    if (!path) {
      toast("File path is required");
      return true;
    }
    if (!Number.isInteger(line) || line < 1) {
      toast("Line number must be >= 1");
      return true;
    }
    if (!body) {
      toast("Review note body is required");
      return true;
    }
    try {
      addDiffNote.disabled = true;
      await api("/api/review-note/add", {
        method: "POST",
        body: JSON.stringify({ contribution: cid, path, line, body }),
      });
      if (panel) {
        const info = await api("/api/build/diff?contribution=" + encodeURIComponent(cid));
        renderDiffPanel(panel, info, cid);
        panel.dataset.loaded = "1";
      }
      toast("Local review note added");
    } catch (err) {
      toast(err.message);
    } finally {
      addDiffNote.disabled = false;
    }
    return true;
  }
  const delDiffNote = event.target.closest("[data-delete-diff-note]");
  if (delDiffNote) {
    event.preventDefault();
    event.stopPropagation();
    const cid = delDiffNote.dataset.deleteDiffNote;
    const noteId = delDiffNote.dataset.noteId || "";
    const panel = delDiffNote.closest("[data-diff-panel]");
    try {
      delDiffNote.disabled = true;
      await api("/api/review-note/clear", {
        method: "POST",
        body: JSON.stringify({ contribution: cid, id: noteId }),
      });
      if (panel) {
        const info = await api("/api/build/diff?contribution=" + encodeURIComponent(cid));
        renderDiffPanel(panel, info, cid);
        panel.dataset.loaded = "1";
      }
      toast("Local review note removed");
    } catch (err) {
      toast(err.message);
    } finally {
      delDiffNote.disabled = false;
    }
    return true;
  }
  const addrLocal = event.target.closest("[data-address-local]");
  if (addrLocal) {
    event.preventDefault();
    event.stopPropagation();
    const cid = addrLocal.dataset.addressLocal;
    const panel = addrLocal.closest("[data-diff-panel]");
    try {
      addrLocal.disabled = true;
      const result = await awaitTask(
        "/api/address",
        { contribution: cid, local: true, no_push: true },
        "Address local review notes",
        logFor(addrLocal),
      );
      const where = result && result.branch ? "Committed on " + result.branch : "Local notes addressed";
      state.results[cid] = {
        ok: true,
        text: where + " (local)." + (result && result.files && result.files.length ? " Files: " + result.files.join(", ") : ""),
        addressSummary: result || null,
      };
      if (panel) {
        const info = await api("/api/build/diff?contribution=" + encodeURIComponent(cid));
        renderDiffPanel(panel, info, cid);
        panel.dataset.loaded = "1";
      }
      toast(where);
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      addrLocal.disabled = false;
    }
    return true;
  }
  const diffRefresh = event.target.closest("[data-diff-refresh]");
  if (diffRefresh) {
    event.preventDefault();
    event.stopPropagation();
    const cid = diffRefresh.dataset.diffRefresh;
    const panel = diffRefresh.closest("[data-diff-panel]");
    if (!panel) return true;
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
    return true;
  }
  const walkthroughFileBtn = event.target.closest("[data-walkthrough-file]");
  if (walkthroughFileBtn) {
    const targetFile = walkthroughFileBtn.dataset.walkthroughFile;
    const detail = walkthroughFileBtn.closest(".contrib-detail");
    const panel = detail && detail.querySelector("[data-diff-panel]");
    if (panel && targetFile) {
      if (panel.hidden || panel.dataset.loaded !== "1") {
        const diffBtn = detail && detail.querySelector("[data-build-diff]");
        if (diffBtn && typeof diffBtn.click === "function") {
          diffBtn.click();
        }
      }
      const focusDiffFile = () => {
        const group = Array.from(panel.querySelectorAll("[data-diff-file]"))
          .find(el => el.dataset.diffFile === targetFile);
        if (!group) return false;
        group.open = true;
        group.classList.add("is-flash");
        if (typeof group.scrollIntoView === "function") {
          group.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
        setTimeout(() => group.classList.remove("is-flash"), 1400);
        return true;
      };
      if (!focusDiffFile()) setTimeout(focusDiffFile, 350);
    }
    return true;
  }
  const collapseViewedBtn = event.target.closest("[data-diff-collapse-viewed]");
  if (collapseViewedBtn) {
    const panel = collapseViewedBtn.closest("[data-diff-panel]");
    if (panel) {
      panel.querySelectorAll("[data-diff-file]").forEach(el => {
        if (state.diffViewed && state.diffViewed.has(el.dataset.diffFile)) el.open = false;
      });
    }
    return true;
  }
  const expandAllBtn = event.target.closest("[data-diff-expand-all]");
  if (expandAllBtn) {
    const panel = expandAllBtn.closest("[data-diff-panel]");
    if (panel) {
      panel.querySelectorAll("[data-diff-file]").forEach(el => { el.open = true; });
    }
    return true;
  }
  const bundlePresetBtn = event.target.closest("[data-bundle-preset]");
  if (bundlePresetBtn) {
    const cid = bundlePresetBtn.dataset.bundleCid || (state.readerObj && state.readerObj.id) || "";
    const budget = Number(bundlePresetBtn.dataset.bundlePreset || "12000");
    const form = document.getElementById("bundle-inspector-form");
    const privEl = form && form.querySelector('[name="include_private"]');
    const includePrivate = Boolean(privEl && privEl.checked);
    if (cid) await openBundleInspector(cid, { budget, includePrivate });
    return true;
  }
  const diffBtn = event.target.closest("[data-build-diff]");
  if (diffBtn) {
    const cid = diffBtn.dataset.buildDiff;
    const detail = diffBtn.closest(".contrib-detail");
    const panel = detail && detail.querySelector("[data-diff-panel]");
    if (!panel) return true;
    if (!panel.hidden && panel.dataset.loaded === "1") {
      panel.hidden = true;
      diffBtn.textContent = "View diff";
      return true;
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
    return true;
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
    }))) return true;
    try {
      lockRemove.disabled = true;
      await api("/api/build/lock/remove", {method: "POST", body: JSON.stringify({contribution: cid, force: live})});
      toast("Build lock removed");
      const holder = lockRemove.closest("[data-build-lock]");
      const info = await api("/api/build/lock?contribution=" + encodeURIComponent(cid));
      if (holder) renderBuildLock(holder, cid, info);
    } catch (err) { toast(err.message); }
    finally { lockRemove.disabled = false; }
    return true;
  }
  const draftAll = event.target.closest("[data-draft-all]");
  if (draftAll) {
    if (state.draftAllBusy) return true;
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
    return true;
  }
  const sync = event.target.closest("[data-sync]");
  if (sync) {
    try {
      sync.disabled = true;
      const scope = ((document.getElementById("sync-scope") || {}).value || "")
        .split(",").map(s => s.trim()).filter(Boolean);
      const digest = Boolean(document.getElementById("sync-digest") && document.getElementById("sync-digest").checked);
      const inboundPrs = Boolean(document.getElementById("sync-inbound-prs") && document.getElementById("sync-inbound-prs").checked);
      const body = {offline: sync.dataset.sync === "1"};
      if (digest) body.digest = true;
      if (inboundPrs) body.inbound_prs = true;
      if (scope.length) { body.repos = scope; body.remember = true; }
      await api("/api/sync", {method: "POST", body: JSON.stringify(body)});
      toast(sync.dataset.sync === "1" ? "Re-indexed local cache" : "GitHub cache refreshed");
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      sync.disabled = false;
    }
    return true;
  }
  const prTriageBtn = event.target.closest("[data-pr-triage]");
  if (prTriageBtn) {
    const repoId = prTriageBtn.dataset.prTriage;
    const panel = showReaderPanel("Inbound PR triage");
    state.readerObj = { type: "pr-triage", id: repoId };
    panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">Loading PR triage…</h1><button type="button" class="quiet" id="close-reader">Close</button></div>`;
    try {
      prTriageBtn.disabled = true;
      const report = await api("/api/pr-triage?repo=" + encodeURIComponent(repoId));
      panel.innerHTML = renderPrTriageDrawer(report);
      panel.setAttribute("aria-labelledby", "reader-title");
    } catch (err) {
      panel.innerHTML = `<div class="drawer-head"><h1 id="reader-title">PR Triage Error</h1><button type="button" class="quiet" id="close-reader">Close</button></div><p>${esc(err.message)}</p>`;
      toast(err.message);
    } finally {
      prTriageBtn.disabled = false;
    }
    return true;
  }
  const syncTrackerBtn = event.target.closest("[data-sync-tracker]");
  if (syncTrackerBtn) {
    try {
      syncTrackerBtn.disabled = true;
      const body = state.pipelineRepo ? {repo: state.pipelineRepo} : {};
      const res = await api("/api/sync/tracker", {method: "POST", body: JSON.stringify(body)});
      toast(`Tracker sync: ${res.fetched || 0} fetched (${res.new || 0} new, ${res.updated || 0} updated)`);
      await load();
    } catch (err) {
      toast(err.message);
    } finally {
      syncTrackerBtn.disabled = false;
    }
    return true;
  }
  const approveSpec = event.target.closest("[data-approve-spec]");
  if (approveSpec) {
    if (!(await confirmDialog({
      title: "Approve spec?",
      message: "Approve this spec body for building? Any later edit will need re-approval.",
      confirmLabel: "Approve spec",
    }))) return true;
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
    return true;
  }
  const rejectSpecBtn = event.target.closest("[data-spec-reject]");
  if (rejectSpecBtn) {
    const cid = rejectSpecBtn.dataset.specReject;
    const title = rejectSpecBtn.dataset.title || cid;
    const reason = await promptDialog({
      title: "Reject spec & remember dead-end",
      message: `Why is "${title}" rejected? Clears approval and records a private dead-end memory.`,
      placeholder: "Reason for rejection (required)",
      multiline: true,
      confirmLabel: "Reject & remember",
    });
    if (reason === null) return true;
    const trimmed = String(reason || "").trim();
    if (!trimmed) {
      toast("Rejection reason is required");
      return true;
    }
    try {
      rejectSpecBtn.disabled = true;
      const res = await api("/api/spec/reject", {
        method: "POST",
        body: JSON.stringify({contribution: cid, reason: trimmed}),
      });
      state.results[cid] = {
        ok: true,
        text: "Rejected and remembered dead-end: " + (res.path || res.document_id || ""),
      };
      toast("Saved dead-end memory: " + (res.document_id || ""));
      await load();
      const reader = document.getElementById("reader");
      if (reader && reader.open && state.readerObj && state.readerObj.type === "contribution") {
        await openReader("contribution", cid);
      }
    } catch (err) {
      toast(err.message);
    } finally {
      rejectSpecBtn.disabled = false;
    }
    return true;
  }
  const splitSpecBtn = event.target.closest("[data-spec-split]");
  if (splitSpecBtn) {
    const cid = splitSpecBtn.dataset.specSplit;
    const title = splitSpecBtn.dataset.title || cid;
    const rawMax = await promptDialog({
      title: "Split spec into slices",
      message: `Split "${title}" into sequential dependency-linked slices (2-6).`,
      value: "4",
      confirmLabel: "Split into slices",
    });
    if (rawMax === null) return true;
    const maxSlices = Number(String(rawMax || "4").trim());
    if (!Number.isInteger(maxSlices) || maxSlices < 2 || maxSlices > 6) {
      toast("Max slices must be an integer from 2 to 6");
      return true;
    }
    try {
      splitSpecBtn.disabled = true;
      const detail = splitSpecBtn.closest(".contrib-detail");
      const splitPayload = {contribution: cid, max_slices: maxSlices};
      if (detail) {
        const dagEl = detail.querySelector("[data-split-dag]");
        const stackEl = detail.querySelector("[data-split-stack]");
        splitPayload.dag = !!dagEl?.checked;
        splitPayload.stack = !!stackEl?.checked;
      }
      const res = await api("/api/spec/split", {
        method: "POST",
        body: JSON.stringify(splitPayload),
      });
      const count = Array.isArray(res.slices) ? res.slices.length : 0;
      state.results[cid] = {
        ok: true,
        text: `Split into ${count} slice(s): ` + (res.slices || []).map(s => s.id).join(", "),
      };
      toast(`Split into ${count} slices`);
      await load();
      const reader = document.getElementById("reader");
      if (reader && reader.open && state.readerObj && state.readerObj.type === "contribution") {
        await openReader("contribution", cid);
      }
    } catch (err) {
      toast(err.message);
    } finally {
      splitSpecBtn.disabled = false;
    }
    return true;
  }
  const approveBuild = event.target.closest("[data-approve-and-build]");
  if (approveBuild) {
    const id = approveBuild.dataset.approveAndBuild;
    const title = approveBuild.dataset.title || id;
    if (!(await confirmDialog({
      title: "Approve spec and start build?",
      message: "Approve " + title + " (binding its current body hash) and immediately start a model build? It plans, runs checks, and commits to a branch. It opens a pull request only if this repo is set to auto-publish — otherwise use Publish.",
      confirmLabel: "Approve & Build",
    }))) return true;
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
    return true;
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
        }))) return true;
        const approved = await api("/api/spec/approve", {method: "POST", body: JSON.stringify({contribution: id})});
        toast(approved && approved.warning ? "Spec approved (" + approved.warning + ")" : "Spec approved");
      } else if (act === "build") {
        if (!(await confirmDialog({
          title: "Start model build?",
          message: "Build " + title + " with the model? It plans, runs checks, and commits to a branch. It opens a pull request only if this repo is set to auto-publish — otherwise use Publish.",
          confirmLabel: "Start build",
        }))) return true;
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
        const detail = actionBtn.closest(".contrib-detail");
        const includeProof = Boolean(detail && detail.querySelector("[data-include-proof]") && detail.querySelector("[data-include-proof]").checked);
        if (!(await confirmDialog({
          title: "Publish pull request?",
          message: "This pushes an isolated branch and opens a PR on GitHub. It never merges.",
          confirmLabel: "Publish PR",
        }))) return true;
        const pubPayload = {contribution: id, confirm: true};
        if (includeProof) pubPayload.include_proof = true;
        const published = await api("/api/factory/publish", {method: "POST", body: JSON.stringify(pubPayload)});
        state.results[id] = { ok: true, text: "Pull request opened" + (published && published.url ? ": " + published.url : ".") };
        toast("Published");
      } else if (act === "comment") {
        if (!(await confirmDialog({
          title: "Post GitHub comment?",
          message: "Post a comment on the issue linking the pull request?",
          confirmLabel: "Post comment",
        }))) return true;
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
        }))) return true;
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
        }))) return true;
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
    return true;
  }
  const previewBundleBtn = event.target.closest("[data-preview-bundle]");
  if (previewBundleBtn) {
    const cid = previewBundleBtn.dataset.previewBundle;
    try {
      previewBundleBtn.disabled = true;
      await openBundleInspector(cid);
    } finally { previewBundleBtn.disabled = false; }
    return true;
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
      }))) return true;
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
    return true;
  }
  const repairBtn = event.target.closest("[data-repair-ci]");
  if (repairBtn) {
    const cid = repairBtn.dataset.repairCi;
    const detail = repairBtn.closest(".contrib-detail") || (slotFor(cid) && slotFor(cid).querySelector(".contrib-detail"));
    const noPush = Boolean(detail && detail.querySelector("[data-no-push]") && detail.querySelector("[data-no-push]").checked);
    const cardFlaky = repairBtn.parentElement && repairBtn.parentElement.querySelector("[data-flaky-retries], [name='flaky_retries']");
    const detailFlaky = detail && detail.querySelector("[data-flaky-retries], [name='flaky_retries']");
    const rawFlaky = (cardFlaky && cardFlaky.value !== undefined && cardFlaky.value !== "")
      ? cardFlaky.value
      : (detailFlaky && detailFlaky.value !== undefined && detailFlaky.value !== "" ? detailFlaky.value : "");
    if (!(await confirmDialog({
      title: "Repair failing CI?",
      message: noPush
        ? "Fetch failing CI logs and run a resumable local repair build (without pushing)?"
        : "Fetch failing GitHub Actions logs, run a resumable repair build, and push fixes to the PR branch?",
      confirmLabel: "Repair CI",
    }))) return true;
    try {
      repairBtn.disabled = true;
      const payload = noPush ? {contribution: cid, no_push: true} : {contribution: cid, push: true, confirm: true};
      if (rawFlaky !== "") payload.flaky_retries = Math.max(0, Number(rawFlaky));
      const repRes = await awaitTask("/api/repair", payload, "CI repair");
      toast(repRes && repRes.flaky_quarantined ? "CI failure quarantined as flaky (no model repair needed)" : "CI repair finished");
      await load();
    } catch (err) { toast(err.message); }
    finally { repairBtn.disabled = false; }
    return true;
  }
  const detectChecks = event.target.closest("[data-detect-checks]");
  if (detectChecks) {
    const repoId = detectChecks.dataset.detectChecks;
    try {
      detectChecks.disabled = true;
      const res = await api("/api/repo/detect-checks", {method: "POST", body: JSON.stringify({repo: repoId})});
      if (!res.detected) { toast("No standard test runner detected: " + (res.reason || "")); return true; }
      const setupHint = res.suggested_worktree_setup ? `\nSuggested worktree_setup: ${res.suggested_worktree_setup}` : "";
      if (await confirmDialog({
        title: "Apply detected check command?",
        message: `Detected ${res.stack} (${res.reason}): ${res.command}${setupHint}`,
        confirmLabel: "Save checks",
      })) {
        await api("/api/repo", {method: "POST", body: JSON.stringify({id: repoId, checks: res.command})});
        toast("Saved checks: " + res.command);
        await load();
      }
    } catch (err) { toast(err.message); }
    finally { detectChecks.disabled = false; }
    return true;
  }
  const stackStatusBtn = event.target.closest("[data-stack-status]");
  if (stackStatusBtn) {
    const repoId = stackStatusBtn.dataset.stackStatus;
    try {
      stackStatusBtn.disabled = true;
      const res = await api("/api/stack", {
        method: "POST",
        body: JSON.stringify({ action: "status", repo: repoId }),
      });
      if (!state.stackResult) state.stackResult = {};
      state.stackResult[repoId] = { mode: "status", ...res };
      const count = res.count != null ? res.count : Object.keys(res.nodes || {}).length;
      toast(`Stack status: ${count} slice(s)`);
      render();
    } catch (err) { toast(err.message); }
    finally { stackStatusBtn.disabled = false; }
    return true;
  }
  const stackRestackBtn = event.target.closest("[data-stack-restack]");
  if (stackRestackBtn) {
    const repoId = stackRestackBtn.dataset.stackRestack;
    if (!(await confirmDialog({
      title: "Restack local branches?",
      message: "Topologically rebase stacked local build branches onto their updated parent branches. Never force-pushes; aborts cleanly on conflicts.",
      confirmLabel: "Restack branches",
    }))) return true;
    try {
      stackRestackBtn.disabled = true;
      const res = await api("/api/stack", {
        method: "POST",
        body: JSON.stringify({ action: "restack", repo: repoId }),
      });
      if (!state.stackResult) state.stackResult = {};
      state.stackResult[repoId] = { mode: "restack", ...res };
      const rebased = (res.rebased || []).length;
      const conflicts = (res.conflicts || []).length;
      toast(conflicts
        ? `Restack finished with ${conflicts} conflict(s) (${rebased} rebased)`
        : `Restacked ${rebased} branch(es)`);
      render();
    } catch (err) { toast(err.message); }
    finally { stackRestackBtn.disabled = false; }
    return true;
  }
  const backupBtn = event.target.closest("[data-backup-create]");
  if (backupBtn) {
    try {
      backupBtn.disabled = true;
      const includePrivate = document.getElementById("backup-private") ? document.getElementById("backup-private").checked : true;
      const encrypt = Boolean(document.getElementById("backup-encrypt") && document.getElementById("backup-encrypt").checked);
      const includePrivateConfig = Boolean(document.getElementById("backup-include-config") && document.getElementById("backup-include-config").checked);
      const envEl = document.getElementById("backup-passphrase-env");
      const passphraseEnv = (envEl && envEl.value ? envEl.value.trim() : "") || "STEAD_BACKUP_PASSPHRASE";
      const res = await api("/api/backup", {
        method: "POST",
        body: JSON.stringify({
          include_private: includePrivate,
          encrypt,
          passphrase_env: passphraseEnv,
          include_private_config: includePrivateConfig,
        }),
      });
      const msg = `Backup saved: ${res.path} (${res.file_count} file(s), ${formatBytes(res.bytes)})`;
      state.backupResult = msg;
      const out = document.getElementById("backup-result");
      if (out) out.textContent = msg;
      toast("Backup created");
      await load();
    } catch (err) { toast(err.message); }
    finally { backupBtn.disabled = false; }
    return true;
  }
  const gcPrev = event.target.closest("[data-gc-preview]");
  const gcApply = event.target.closest("[data-gc-apply]");
  if (gcPrev || gcApply) {
    const rawDays = (document.getElementById("gc-days")?.value ?? "").trim();
    const rawKeep = (document.getElementById("gc-keep")?.value ?? "").trim();
    const factory = (document.getElementById("gc-factory")?.value ?? "").trim();
    const orphansEl = document.getElementById("gc-orphans");
    const pruneOrphans = orphansEl ? Boolean(orphansEl.checked) : true;
    if (!rawDays || !rawKeep) {
      toast("Enter non-negative whole numbers for days and keep newest.");
      return true;
    }
    const days = Number(rawDays);
    const keep = Number(rawKeep);
    if (!Number.isInteger(days) || days < 0 || !Number.isInteger(keep) || keep < 0) {
      toast("Days and keep newest must be non-negative whole numbers.");
      return true;
    }
    const dryRun = Boolean(gcPrev);
    if (!dryRun) {
      const scope = factory ? ` for ${factory}` : "";
      const orphanScope = pruneOrphans && !factory ? " and orphaned private/ sidecars" : "";
      if (!(await confirmDialog({
        title: "Prune old factory run logs?",
        message: `Delete run folders${scope} older than ${days} day(s) beyond the newest ${keep} per factory${orphanScope}? context/ markdown and metrics are never touched.`,
        confirmLabel: "Prune runs",
        danger: true,
      }))) return true;
    }
    const btn = gcPrev || gcApply;
    try {
      btn.disabled = true;
      const res = await api("/api/gc", {
        method: "POST",
        body: JSON.stringify({older_than_days: days, keep_last: keep, factory, prune_orphans: pruneOrphans, dry_run: dryRun, confirm: !dryRun}),
      });
      const kb = (res.bytes_reclaimed / 1024).toFixed(1);
      const verb = dryRun ? "Would prune" : "Pruned";
      const orphanSuffix = res.orphans_pruned ? ` [${res.orphans_pruned} orphaned sidecar(s)]` : "";
      const msg = `${verb} ${res.pruned_count} run artifact(s)${orphanSuffix} (${kb} KiB); kept ${res.kept_count}.`;
      const out = document.getElementById("gc-result");
      if (out) out.textContent = msg;
      toast(msg);
    } catch (err) { toast(err.message); }
    finally { btn.disabled = false; }
    return true;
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
    if (dir === null) return true;
    try {
      pubStead.disabled = true;
      const body = {repo: pubStead.dataset.publishStead};
      if (dir.trim()) body.dir = dir.trim();
      const result = await api("/api/context/publish", {method: "POST", body: JSON.stringify(body)});
      toast(`Published .stead/ (${result.specs} specs, ${result.docs} docs)`);
    } catch (err) { toast(err.message); }
    finally { pubStead.disabled = false; }
    return true;
  }
  const fileIssueBtn = event.target.closest("[data-file-issue]");
  if (fileIssueBtn) {
    const cid = fileIssueBtn.dataset.fileIssue;
    const title = fileIssueBtn.dataset.title || cid;
    if (!(await confirmDialog({
      title: "File issue upstream?",
      message: `Create a public GitHub issue for "${title}" using gh? Requires allow_issue_file: true on the repo.`,
      confirmLabel: "File issue",
    }))) return true;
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
    return true;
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
    return true;
  }
  const testQualityBtn = event.target.closest("[data-test-quality]");
  if (testQualityBtn) {
    try {
      testQualityBtn.disabled = true;
      const cid = testQualityBtn.dataset.testQuality;
      const res = await api("/api/test-quality", {method: "POST", body: JSON.stringify({contribution: cid})});
      const count = Array.isArray(res && res.findings) ? res.findings.length : 0;
      const detail = testQualityBtn.closest(".contrib-detail");
      const msg = res && res.ok
        ? "Test quality: ok (meaningful assertions)"
        : `Test quality: ${count} finding(s) — ` + (res.findings || []).map(f => `[${f.rule}] ${f.path}${f.function ? "::" + f.function : ""}`).join(", ");
      state.results[cid] = {ok: Boolean(res && res.ok), text: msg};
      if (detail) {
        const slot = detail.querySelector("[data-review-slot]");
        if (slot) {
          slot.innerHTML = `<div class="result-note ${res && res.ok ? "ok" : "bad"}" data-test-quality-result role="status">${esc(msg)}</div>`;
        }
      }
      toast(msg);
    } catch (err) { toast(err.message); }
    finally { testQualityBtn.disabled = false; }
    return true;
  }
  const testQualitySarifBtn = event.target.closest("[data-test-quality-sarif]");
  if (testQualitySarifBtn) {
    try {
      testQualitySarifBtn.disabled = true;
      const cid = testQualitySarifBtn.dataset.testQualitySarif;
      const res = await api("/api/test-quality", {
        method: "POST",
        body: JSON.stringify({ contribution: cid, format: "sarif" }),
      });
      const sarifObj = (res && res.sarif) || res;
      state.lastSarif = sarifObj;
      await copyText(JSON.stringify(sarifObj, null, 2), "Test quality SARIF");
    } catch (err) { toast(err.message); }
    finally { testQualitySarifBtn.disabled = false; }
    return true;
  }
  const reviewBtn = event.target.closest("[data-review]");
  if (reviewBtn) {
    try {
      reviewBtn.disabled = true;
      const cid = reviewBtn.dataset.review;
      const detail = reviewBtn.closest(".contrib-detail");
      const reqIndep = Boolean(detail && detail.querySelector("[data-review-independent]") && detail.querySelector("[data-review-independent]").checked);
      const payload = {contribution: cid};
      if (reqIndep) payload.require_independent = true;
      const result = await awaitTask("/api/review", payload, "Review", logFor(reviewBtn));
      state.results[cid] = {
        ok: Boolean(result && result.verdict === "approve"),
        text: (result && result.reason) || "Review finished",
        reviewResult: result || null,
      };
      const reviewSlot = detail && detail.querySelector("[data-review-slot]");
      if (reviewSlot && result) reviewSlot.innerHTML = renderReviewResult(result);
      const crit = Array.isArray(result && result.criteria) ? result.criteria : [];
      const metCount = crit.filter(c => c && c.status === "met").length;
      const critSuffix = crit.length ? ` (${metCount}/${crit.length} criteria met)` : "";
      const staticCount = Array.isArray(result && result.static_findings) ? result.static_findings.length : 0;
      const staticSuffix = staticCount ? ` · ${staticCount} static finding(s)` : "";
      toast((result && result.verdict ? result.verdict + critSuffix + staticSuffix + ": " : "") +
            ((result && result.reason) || "Review finished"));
    } catch (err) { toast(err.message); }
    finally { reviewBtn.disabled = false; }
    return true;
  }
  const steerBtn = event.target.closest("[data-steer-build]");
  if (steerBtn) {
    const cid = steerBtn.dataset.steerBuild;
    const detail = steerBtn.closest(".contrib-detail");
    const inlineSteerEl = detail && detail.querySelector('[data-build-options] [name="steer"]');
    let note = inlineSteerEl && inlineSteerEl.value ? inlineSteerEl.value.trim() : "";
    if (!note) {
      const entered = await promptDialog({
        title: "Steer running build",
        message: "Send a trusted human amendment to inject at the next build step:",
        placeholder: "e.g. Keep backward compatibility with v1 callers",
        multiline: true,
        confirmLabel: "Send steer",
      });
      if (entered === null) return true;
      note = String(entered || "").trim();
    }
    if (!note) {
      toast("Steer note is required");
      return true;
    }
    try {
      steerBtn.disabled = true;
      const res = await api("/api/build/steer", {
        method: "POST",
        body: JSON.stringify({ contribution: cid, note }),
      });
      if (inlineSteerEl) inlineSteerEl.value = "";
      const pendingCount = res && res.pending_count != null ? Number(res.pending_count) : 1;
      const receipt = {
        contribution: cid,
        pending_count: pendingCount,
        consumed_count: 0,
        latest: { id: (res && res.steer_id) || "", note, consumed: false },
      };
      state.steerReceipts[cid] = receipt;
      document.querySelectorAll("[data-steer-receipt]").forEach(slot => {
        if (slot.dataset.steerReceipt === cid) {
          slot.outerHTML = renderSteerReceipt(receipt, cid);
        }
      });
      toast(`Steer queued (pending=${pendingCount})`);
      const logEl = logFor(steerBtn);
      if (logEl) {
        logEl.hidden = false;
        logEl.textContent += (logEl.textContent ? "\n" : "") + `[steer] queued: ${note}`;
      }
    } catch (err) {
      toast(err.message);
    } finally {
      steerBtn.disabled = false;
    }
    return true;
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
    return true;
  }
  const factoryDelete = event.target.closest("[data-factory-delete]");
  if (factoryDelete) {
    const name = factoryDelete.dataset.factoryDelete;
    if (!(await confirmDialog({
      title: "Delete factory " + name + "?",
      message: "This removes its definition, prompts, and evals.",
      confirmLabel: "Delete factory",
      danger: true,
    }))) return true;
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
    return true;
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
    return true;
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
    return true;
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
    return true;
  }
  const modelList = event.target.closest("[data-model-list]");
  if (modelList) {
    const out = document.getElementById("model-test-result");
    try {
      const r = await api("/api/model/list", {method: "POST", body: "{}"});
      if (out) out.textContent = r.models.length ? r.models.join(", ") : "(no models)";
    } catch (err) { if (out) out.textContent = err.message; toast(err.message); }
    return true;
  }
  const modelEdit = event.target.closest("[data-model-edit]");
  if (modelEdit) {
    const name = modelEdit.dataset.modelEdit;
    const p = ((state.snap.model_profiles || {}).profiles || {})[name];
    const form = document.getElementById("add-model");
    if (form && p) {
      const fold = document.getElementById("add-model-fold");
      if (fold) fold.open = true;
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
    return true;
  }
  const modelRemove = event.target.closest("[data-model-remove]");
  if (modelRemove) {
    if (!(await confirmDialog({
      title: "Remove model profile?",
      message: "Remove the saved profile " + modelRemove.dataset.modelRemove + "?",
      confirmLabel: "Remove",
      danger: true,
    }))) return true;
    try {
      await api("/api/model/remove", {method: "POST", body: JSON.stringify({profile: modelRemove.dataset.modelRemove})});
      toast("Profile removed");
      await load();
    } catch (err) { toast(err.message); }
    return true;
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
    return true;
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
    return true;
  }
  const evalClose = event.target.closest("[data-eval-close]");
  if (evalClose) {
    delete state.evals[evalClose.dataset.evalClose];
    render();
    return true;
  }
  if (event.target.closest("[data-watch]")) {
    try {
      const result = await api("/api/factory/watch", {method: "POST", body: "{}"});
      toast("assembled " + result.ran.length + ", skipped " + result.skipped.length);
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const watchBuildBtn = event.target.closest("[data-watch-build]");
  if (watchBuildBtn) {
    if (state.watchBuildBusy) return true;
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
    }))) return true;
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
    return true;
  }
  if (event.target.closest("[data-init]")) {
    try {
      await api("/api/init", {method: "POST", body: "{}"});
      toast("Index rebuilt");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  const syncCtx = event.target.closest("[data-sync-context]");
  if (syncCtx) {
    const push = syncCtx.dataset.syncContext === "1";
    if (push && !(await confirmDialog({
      title: "Sync and push context?",
      message: "Commits changes under context/ and inbox/ only, pulls with rebase, and pushes to the git remote.",
      confirmLabel: "Sync & push",
    }))) return true;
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
    return true;
  }
  if (event.target.closest("[data-init-reset]")) {
    if (!(await confirmDialog({
      title: "Reset index and runs?",
      message: "This drops all logged runs and resets prompt promotions to the highest version. Markdown notes in context/ are unchanged.",
      confirmLabel: "Reset state.db",
      danger: true,
    }))) return true;
    try {
      await api("/api/init", {method: "POST", body: JSON.stringify({reset: true})});
      toast("Index and runs reset");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  if (event.target.closest("[data-stop]") || event.target.closest("[data-start]")) {
    const stopping = !!event.target.closest("[data-stop]");
    try {
      const result = await api("/api/factory/" + (stopping ? "stop" : "start"),
        {method: "POST", body: "{}"});
      toast(result.stopped ? "Builds stopped" : "Builds resumed");
      await load();
    } catch (err) { toast(err.message); }
    return true;
  }
  return false;
}
