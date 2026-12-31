/**
 * Electoral Roll Converter Studio Client:
 * Single & Batch PDF Intake, Real-Time Stage Progress, Split-Pane Card Review,
 * Reconciliation Checkpoints & Page Audit Inspector, and Operator Session Controls.
 */

document.addEventListener("DOMContentLoaded", () => {
  const dropzone = document.getElementById("pdfDropzone");
  const fileInput = document.getElementById("pdfFileInput");
  const dropzonePrompt = document.getElementById("dropzonePrompt");
  const selectedFileCard = document.getElementById("selectedFileCard");
  const fileNameDisplay = document.getElementById("fileNameDisplay");
  const fileSizeDisplay = document.getElementById("fileSizeDisplay");
  const selectedQueueList = document.getElementById("selectedQueueList");
  const removeFileBtn = document.getElementById("removeFileBtn");
  const startProcessBtn = document.getElementById("startProcessBtn");

  const idlePlaceholder = document.getElementById("idlePlaceholder");
  const processingState = document.getElementById("processingState");
  const completedState = document.getElementById("completedState");
  const batchQueuePanel = document.getElementById("batchQueuePanel");
  const batchQueueBody = document.getElementById("batchQueueBody");
  const batchProgressTag = document.getElementById("batchProgressTag");
  const tableSection = document.getElementById("tableSection");

  const currentStageBadge = document.getElementById("currentStageBadge");
  const progressPercentDisplay = document.getElementById("progressPercentDisplay");
  const progressMessageDisplay = document.getElementById("progressMessageDisplay");
  const progressBarFill = document.getElementById("progressBarFill");
  const stageStepper = document.getElementById("stageStepper");

  const completionBanner = document.getElementById("completionBanner");
  const verdictMetaLine = document.getElementById("verdictMetaLine");
  const bannerTitleText = document.getElementById("bannerTitleText");
  const bannerSubtitleText = document.getElementById("bannerSubtitleText");
  const langEngineChip = document.getElementById("langEngineChip");
  const metricTotalElectors = document.getElementById("metricTotalElectors");
  const metricGenderBreakdown = document.getElementById("metricGenderBreakdown");
  const metricSummaryExpected = document.getElementById("metricSummaryExpected");
  const metricFlagged = document.getElementById("metricFlagged");
  const metricDeleted = document.getElementById("metricDeleted");
  const metricStep2Summary = document.getElementById("metricStep2Summary");

  const reverseVerifyBtn = document.getElementById("reverseVerifyBtn");
  const downloadVerifiedBtn = document.getElementById("downloadVerifiedBtn");
  const downloadVotersBtn = document.getElementById("downloadVotersBtn");
  const downloadReportBtn = document.getElementById("downloadReportBtn");
  const downloadBundleBtn = document.getElementById("downloadBundleBtn");
  const downloadBatchZipBtn = document.getElementById("downloadBatchZipBtn");

  const recentJobsPanel = document.getElementById("recentJobsPanel");
  const recentJobsList = document.getElementById("recentJobsList");
  const recentJobsIdle = document.getElementById("recentJobsIdle");
  const recentJobsIdleList = document.getElementById("recentJobsIdleList");

  const activeFileNameLabel = document.getElementById("activeFileNameLabel");
  const saveEditedBtn = document.getElementById("saveEditedBtn");
  const tableSearchInput = document.getElementById("tableSearchInput");
  const votersTableBody = document.getElementById("votersTableBody");
  const tableFooterInfo = document.getElementById("tableFooterInfo");
  const filterTabs = document.querySelectorAll(".filter-tab[data-filter]");
  const viewTabs = document.querySelectorAll(".view-tab[data-view]");
  const recordsViewPane = document.getElementById("recordsViewPane");
  const auditViewPane = document.getElementById("auditViewPane");
  const nextFlaggedBtn = document.getElementById("nextFlaggedBtn");

  const countAll = document.getElementById("countAll");
  const countFlagged = document.getElementById("countFlagged");
  const countDeleted = document.getElementById("countDeleted");
  const countOk = document.getElementById("countOk");

  const inspectorEmptyHint = document.getElementById("inspectorEmptyHint");
  const cardInspectorBox = document.getElementById("cardInspectorBox");
  const inspectorCardImg = document.getElementById("inspectorCardImg");
  const inspectorTitle = document.getElementById("inspectorTitle");
  const inspectorReason = document.getElementById("inspectorReason");
  const inspectorReadings = document.getElementById("inspectorReadings");
  const markOkBtn = document.getElementById("markOkBtn");
  const markReviewBtn = document.getElementById("markReviewBtn");
  const markDeletedBtn = document.getElementById("markDeletedBtn");
  const zoomButtons = document.querySelectorAll(".zoom-btn[data-zoom]");

  const checkpointsTableBody = document.getElementById("checkpointsTableBody");
  const summaryCompareBody = document.getElementById("summaryCompareBody");
  const pageAuditTableBody = document.getElementById("pageAuditTableBody");

  const authStatusBtn = document.getElementById("authStatusBtn");
  const authStatusLabel = document.getElementById("authStatusLabel");
  const authModal = document.getElementById("authModal");
  const closeAuthModalBtn = document.getElementById("closeAuthModalBtn");
  const authLoginForm = document.getElementById("authLoginForm");
  const authUsernameInput = document.getElementById("authUsernameInput");
  const authPasswordInput = document.getElementById("authPasswordInput");
  const authLogoutBtn = document.getElementById("authLogoutBtn");
  const toastContainer = document.getElementById("toastContainer");

  let selectedFiles = [];
  let activeJobId = null;
  let pollInterval = null;
  let allRecords = [];
  let selectedCardId = null;
  let currentFilter = "all";
  let searchTerm = "";
  let authToken = localStorage.getItem("er_auth_token") || "";

  function escapeHtml(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, variant = "info") {
    if (!toastContainer) return;
    const el = document.createElement("div");
    el.className = `toast ${variant === "error" ? "toast-error" : variant === "success" ? "toast-success" : ""}`;
    el.textContent = msg;
    toastContainer.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function authHeaders() {
    return authToken ? { Authorization: `Bearer ${authToken}` } : {};
  }

  async function refreshAuthStatus() {
    try {
      const resp = await fetch("/api/auth/me", { headers: authHeaders() });
      if (!resp.ok) {
        authStatusLabel.textContent = "Sign In Required";
        authLogoutBtn.classList.add("hidden");
        return;
      }
      const data = await resp.json();
      const user = data.user || {};
      const label = data.auth_enforced
        ? `${user.username || "user"} (${user.role || "viewer"})`
        : `${user.username || "Open Session"} (${data.auth_enforced ? "Enforced" : "Local Mode"})`;
      authStatusLabel.textContent = label;
      if (authToken && user.username && user.username !== "anonymous") {
        authLogoutBtn.classList.remove("hidden");
      } else {
        authLogoutBtn.classList.add("hidden");
      }
    } catch (_) {}
  }

  authStatusBtn.addEventListener("click", () => authModal.classList.remove("hidden"));
  closeAuthModalBtn.addEventListener("click", () => authModal.classList.add("hidden"));

  authLoginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: authUsernameInput.value.trim(),
          password: authPasswordInput.value,
        }),
      });
      if (!resp.ok) {
        showToast("Invalid username or password.", "error");
        return;
      }
      const data = await resp.json();
      authToken = data.token || "";
      localStorage.setItem("er_auth_token", authToken);
      authPasswordInput.value = "";
      authModal.classList.add("hidden");
      showToast(`Signed in as ${data.username} (${data.role})`, "success");
      refreshAuthStatus();
    } catch (err) {
      showToast(`Sign-in error: ${err.message}`, "error");
    }
  });

  authLogoutBtn.addEventListener("click", async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST", headers: authHeaders() });
    } catch (_) {}
    authToken = "";
    localStorage.removeItem("er_auth_token");
    authModal.classList.add("hidden");
    showToast("Signed out.");
    refreshAuthStatus();
  });

  dropzone.addEventListener("click", () => {
    if (selectedFiles.length === 0) fileInput.click();
  });
  dropzone.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && selectedFiles.length === 0) {
      e.preventDefault();
      fileInput.click();
    }
  });

  fileInput.addEventListener("change", (e) => {
    if (e.target.files.length > 0) handleFilesSelected(Array.from(e.target.files));
  });

  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag-over");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag-over"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag-over");
    if (e.dataTransfer.files.length > 0) handleFilesSelected(Array.from(e.dataTransfer.files));
  });

  removeFileBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    clearFileSelection();
  });

  function clearFileSelection() {
    selectedFiles = [];
    fileInput.value = "";
    dropzonePrompt.classList.remove("hidden");
    selectedFileCard.classList.add("hidden");
    selectedQueueList.classList.add("hidden");
    selectedQueueList.innerHTML = "";
    startProcessBtn.disabled = true;
  }

  function handleFilesSelected(files) {
    const valid = files.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (valid.length === 0) {
      showToast("Only PDF files are accepted.", "error");
      return;
    }
    selectedFiles = valid;
    const totalMb = valid.reduce((acc, f) => acc + f.size, 0) / (1024 * 1024);
    fileNameDisplay.textContent = valid.length === 1 ? valid[0].name : `${valid.length} Electoral Roll PDFs queued`;
    fileSizeDisplay.textContent = `${totalMb.toFixed(2)} MB total`;
    dropzonePrompt.classList.add("hidden");
    selectedFileCard.classList.remove("hidden");

    if (valid.length > 1) {
      selectedQueueList.innerHTML = valid
        .map((f) => `<div class="selected-queue-item"><span>${escapeHtml(f.name)}</span><span class="mono">${(f.size / (1024 * 1024)).toFixed(2)} MB</span></div>`)
        .join("");
      selectedQueueList.classList.remove("hidden");
    } else {
      selectedQueueList.classList.add("hidden");
    }
    startProcessBtn.disabled = false;
  }

  function updateStageStepper(stageText) {
    const upper = String(stageText || "").toUpperCase();
    const steps = Array.from(stageStepper.querySelectorAll("span[data-stage]"));
    const agentMap = { AGENT_STEP1: 0, AGENT_STEP2: 1, AGENT_STEP3: 2, AGENT_STEP4: 3, AGENT_STEP5: 4, COMPLETED: 4 };
    let activeIdx = 0;
    if (Object.prototype.hasOwnProperty.call(agentMap, upper)) {
      activeIdx = agentMap[upper];
    } else {
      steps.forEach((el, idx) => {
        if (upper.includes(el.getAttribute("data-stage"))) activeIdx = idx;
      });
    }
    steps.forEach((el, idx) => {
      el.classList.toggle("step-done", idx < activeIdx);
      el.classList.toggle("step-active", idx === activeIdx);
    });
  }

  startProcessBtn.addEventListener("click", async () => {
    if (selectedFiles.length === 0) return;
    startProcessBtn.disabled = true;
    idlePlaceholder.classList.add("hidden");
    completedState.classList.add("hidden");
    tableSection.classList.add("hidden");
    processingState.classList.remove("hidden");
    batchQueuePanel.classList.add("hidden");
    downloadBatchZipBtn.classList.add("hidden");

    try {
      if (selectedFiles.length === 1) {
        const formData = new FormData();
        formData.append("file", selectedFiles[0]);
        const resp = await fetch("/api/convert", { method: "POST", body: formData });
        if (!resp.ok) throw new Error("Single PDF upload failed");
        const data = await resp.json();
        activeJobId = data.job_id;
        pollSingleJob(activeJobId);
      } else {
        const formData = new FormData();
        selectedFiles.forEach((f) => formData.append("files", f));
        const resp = await fetch("/api/convert-batch", { method: "POST", body: formData });
        if (!resp.ok) throw new Error("Batch upload failed");
        const data = await resp.json();
        batchQueuePanel.classList.remove("hidden");
        pollBatch(data.batch_id);
      }
    } catch (err) {
      showToast(err.message, "error");
      startProcessBtn.disabled = false;
      processingState.classList.add("hidden");
      idlePlaceholder.classList.remove("hidden");
    }
  });

  function pollSingleJob(jobId) {
    if (pollInterval) clearInterval(pollInterval);
    pollInterval = setInterval(async () => {
      const res = await fetch(`/api/status/${jobId}`);
      if (!res.ok) return;
      const job = await res.json();
      const prog = job.progress || {};
      const stage = prog.stage || "PROCESSING";
      currentStageBadge.textContent = stage;
      progressPercentDisplay.textContent = `${Math.round(prog.percentage || 0)}%`;
      progressBarFill.style.width = `${prog.percentage || 0}%`;
      progressMessageDisplay.textContent = prog.message || "";
      updateStageStepper(stage);

      if (job.status === "completed") {
        clearInterval(pollInterval);
        startProcessBtn.disabled = false;
        if (job.error) {
          showToast(job.error, "error");
        } else {
          showToast(`Completed ${job.filename}`, "success");
        }
        loadJobIntoReview(job);
      } else if (job.status === "failed") {
        clearInterval(pollInterval);
        startProcessBtn.disabled = false;
        showToast(`Extraction failed: ${job.error}`, "error");
      }
    }, 1000);
  }

  function pollBatch(batchId) {
    if (pollInterval) clearInterval(pollInterval);
    pollInterval = setInterval(async () => {
      const res = await fetch(`/api/batch/${batchId}`);
      if (!res.ok) return;
      const batch = await res.json();
      const items = batch.items || [];
      const doneCnt = items.filter((i) => i.status === "completed" || i.status === "failed").length;
      const pct = items.length ? Math.round((doneCnt / items.length) * 100) : 0;

      currentStageBadge.textContent = "BATCH";
      progressPercentDisplay.textContent = `${pct}%`;
      progressBarFill.style.width = `${pct}%`;
      progressMessageDisplay.textContent = `Processed ${doneCnt} of ${items.length} PDFs...`;
      batchProgressTag.textContent = `${doneCnt}/${items.length} done`;
      renderBatchTable(items);

      if (batch.status === "completed") {
        clearInterval(pollInterval);
        startProcessBtn.disabled = false;
        processingState.classList.add("hidden");
        completedState.classList.remove("hidden");
        downloadBatchZipBtn.classList.remove("hidden");
        downloadBatchZipBtn.onclick = () => {
          window.location.href = `/api/batch-download/${batchId}`;
        };
        showToast(`Batch finished (${items.length} PDFs)`, "success");
        const firstOk = items.find((i) => i.status === "completed");
        if (firstOk) openBatchJob(firstOk.job_id);
      }
    }, 1200);
  }

  function renderBatchTable(items) {
    batchQueueBody.innerHTML = items.map((it) => {
      const vCls = it.verification_status === "VERIFIED" ? "badge-active" : (it.verification_status === "NOT VERIFIED" ? "badge-del" : "badge-mod");
      const verBadge = it.verification_status
        ? `<span class="badge-status ${vCls}">${escapeHtml(it.verification_status)}</span>`
        : "-";
      const actions = it.status === "completed"
        ? `<button type="button" class="filter-tab" onclick="window.__openJob('${escapeHtml(it.job_id)}')">Inspect</button>
           <a class="filter-tab" href="/api/download/${escapeHtml(it.job_id)}/voters" style="text-decoration:none;">voters.xlsx</a>
           <a class="filter-tab" href="/api/download/${escapeHtml(it.job_id)}/report" style="text-decoration:none;">report.xlsx</a>`
        : `<span class="card-desc">${escapeHtml(it.progress?.message || it.status)}</span>`;
      return `
        <tr>
          <td><strong>${escapeHtml(it.filename)}</strong></td>
          <td class="mono">${escapeHtml(it.status)} (${Math.round(it.progress?.percentage || 0)}%)</td>
          <td>${verBadge}</td>
          <td class="cell-center mono">${it.valid_records_count || 0}</td>
          <td class="cell-center mono">${it.flagged_count || 0}</td>
          <td>${actions}</td>
        </tr>`;
    }).join("");
  }

  async function refreshRecentJobs() {
    try {
      const resp = await fetch("/api/jobs");
      if (!resp.ok) return;
      const data = await resp.json();
      const items = data.jobs || [];
      const renderInto = (wrap, container) => {
        if (!wrap || !container) return;
        if (!items.length) {
          wrap.classList.add("hidden");
          return;
        }
        wrap.classList.remove("hidden");
        container.innerHTML = "";
        items.slice(0, 8).forEach((it) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `filter-tab ${it.job_id === activeJobId ? "active" : ""}`;
          btn.textContent = `${it.filename} · ${it.verification_status || it.status}`;
          btn.onclick = () => openBatchJob(it.job_id);
          container.appendChild(btn);
        });
      };
      renderInto(recentJobsPanel, recentJobsList);
      renderInto(recentJobsIdle, recentJobsIdleList);
    } catch (_) {}
  }

  window.__openJob = openBatchJob;

  async function openBatchJob(jobId) {
    const res = await fetch(`/api/status/${jobId}`);
    if (!res.ok) return;
    const job = await res.json();
    loadJobIntoReview(job);
  }

  function loadJobIntoReview(job) {
    activeJobId = job.job_id;
    idlePlaceholder.classList.add("hidden");
    processingState.classList.add("hidden");
    completedState.classList.remove("hidden");
    tableSection.classList.remove("hidden");
    activeFileNameLabel.textContent = job.filename;

    const res = job.result || {};
    const ext = res.extracted_totals || {};
    const sc = res.summary_counts || {};
    const rv = res.reverification_summary || {};
    const pagesInv = res.pages_involved || [];
    const status = res.verification_status || "UNKNOWN";

    completionBanner.classList.remove("verdict-ok", "verdict-fail", "verdict-warn");
    if (status === "VERIFIED") completionBanner.classList.add("verdict-ok");
    else if (status === "NOT VERIFIED") completionBanner.classList.add("verdict-fail");
    else completionBanner.classList.add("verdict-warn");

    const ag = res.agent_summary || {};
    const step2Note = ag.active_rows != null
      ? `Reverse Agent: ${res.agent_changes_count || 0} changes logged, Missing ${ag.missing_rows_before ?? 0}->${ag.missing_rows_after ?? 0}, Blanks ${ag.blank_cells_before ?? 0}->${ag.blank_cells_after ?? 0}.`
      : (rv.total_rows_checked != null
        ? `Step 2: ${rv.filled_on_reverification || 0} filled, ${rv.replaced_on_reverification || 0} replaced, ${rv.blank_cells_remaining || 0} blank remaining.`
        : "");

    verdictMetaLine.textContent = `${res.total_cards_detected || 0} cards localized across PDF`;
    bannerTitleText.textContent = `Reconciliation: ${status}`;
    bannerSubtitleText.textContent = `${pagesInv.length ? `Pages requiring attention: ${pagesInv.join(", ")}.` : "All card closure, serial continuity, and summary counts passed."} ${step2Note}`.trim();
    langEngineChip.textContent = `${String(res.detected_language || "eng").toUpperCase()} · ${res.ocr_engines || "Dual OCR"}`;

    metricTotalElectors.textContent = res.valid_records_count || 0;
    metricGenderBreakdown.textContent = `${ext.net_male || 0} / ${ext.net_female || 0} / ${ext.net_third_gender || 0}`;
    metricSummaryExpected.textContent = sc.net_total != null
      ? `Summary Expected: ${sc.net_male}/${sc.net_female}/${sc.net_third} (Net ${sc.net_total})`
      : "Summary counts unavailable";
    metricStep2Summary.textContent = ag.active_rows != null
      ? `Agent Updated: ${res.agent_changes_count || 0} · Missing: ${ag.missing_rows_after ?? 0}`
      : (rv.total_rows_checked != null
        ? `Updated: ${(rv.filled_on_reverification || 0) + (rv.replaced_on_reverification || 0)} · Blank: ${rv.blank_cells_remaining || 0}`
        : "Exported active rows");
    metricFlagged.textContent = res.flagged_count || 0;
    metricDeleted.textContent = res.deleted_count || 0;

    downloadVotersBtn.onclick = () => { window.location.href = `/api/download/${job.job_id}/voters`; };
    downloadReportBtn.onclick = () => { window.location.href = `/api/download/${job.job_id}/report`; };
    downloadBundleBtn.classList.remove("hidden");
    downloadBundleBtn.onclick = () => { window.location.href = `/api/download/${job.job_id}/bundle`; };

    if (res.voters_verified_file) {
      downloadVerifiedBtn.classList.remove("hidden");
      downloadVerifiedBtn.onclick = () => { window.location.href = `/api/download/${job.job_id}/voters_verified`; };
    } else {
      downloadVerifiedBtn.classList.add("hidden");
    }

    reverseVerifyBtn.onclick = async () => {
      if (!activeJobId) return;
      reverseVerifyBtn.disabled = true;
      completedState.classList.add("hidden");
      tableSection.classList.add("hidden");
      processingState.classList.remove("hidden");
      currentStageBadge.textContent = "AGENT_STEP1";
      progressPercentDisplay.textContent = "10%";
      progressBarFill.style.width = "10%";
      progressMessageDisplay.textContent = "Starting Reverse Cross-Verification Agent...";
      try {
        const resp = await fetch(`/api/reverse-verify/${activeJobId}`, { method: "POST" });
        if (!resp.ok) throw new Error("Failed to start reverse cross-verification");
        pollSingleJob(activeJobId);
      } catch (err) {
        showToast(err.message, "error");
        processingState.classList.add("hidden");
        completedState.classList.remove("hidden");
      } finally {
        reverseVerifyBtn.disabled = false;
      }
    };

    refreshRecentJobs();
    renderAuditPane(res);

    allRecords = res.records || [];
    selectedCardId = null;
    cardInspectorBox.classList.add("hidden");
    inspectorEmptyHint.classList.remove("hidden");
    updateFilterCounts();
    renderTable();
  }

  function renderAuditPane(res) {
    const cps = res.checkpoints || [];
    checkpointsTableBody.innerHTML = cps.length
      ? cps.map((cp) => {
          const passed = cp.passed === true || String(cp.status).toUpperCase() === "PASS";
          const cls = passed ? "badge-active" : "badge-del";
          const lbl = passed ? "PASS" : "FAIL";
          const pgs = Array.isArray(cp.pages_involved) && cp.pages_involved.length ? cp.pages_involved.join(", ") : "-";
          return `<tr>
            <td><strong>${escapeHtml(cp.name || cp.check_name || "")}</strong></td>
            <td><span class="badge-status ${cls}">${lbl}</span></td>
            <td>${escapeHtml(cp.details || "")}</td>
            <td class="mono">${escapeHtml(pgs)}</td>
          </tr>`;
        }).join("")
      : `<tr><td colspan="4" class="cell-center">No reconciliation checkpoints reported.</td></tr>`;

    const sc = res.summary_counts || {};
    const ext = res.extracted_totals || {};
    const pairs = [
      ["Mother Roll Total", sc.mother_roll_total, ext.mother_roll_total],
      ["Additions Total", sc.additions_total, ext.additions_total],
      ["Deletions Total", sc.deletions_total, ext.deletions_total],
      ["Net Male", sc.net_male, ext.net_male],
      ["Net Female", sc.net_female, ext.net_female],
      ["Net Third Gender", sc.net_third, ext.net_third_gender],
      ["Net Total Electors", sc.net_total, ext.net_total],
    ];
    summaryCompareBody.innerHTML = pairs.map(([label, exp, got]) => {
      const ok = exp != null && got != null && Number(exp) === Number(got);
      const badge = exp == null ? `<span class="badge-status badge-mod">N/A</span>` : `<span class="badge-status ${ok ? "badge-active" : "badge-del"}">${ok ? "PASS" : "DIFF"}</span>`;
      return `<tr>
        <td>${escapeHtml(label)}</td>
        <td class="cell-center mono">${exp != null ? exp : "-"}</td>
        <td class="cell-center mono">${got != null ? got : "-"}</td>
        <td>${badge}</td>
      </tr>`;
    }).join("");

    const plogs = res.page_logs || [];
    pageAuditTableBody.innerHTML = plogs.length
      ? plogs.map((p) => `<tr>
          <td class="cell-center mono">${p.page_no}</td>
          <td>${escapeHtml(p.page_type || "")}</td>
          <td class="cell-center mono">${p.card_count ?? 0}</td>
          <td class="cell-center mono">${p.skew_angle != null ? Number(p.skew_angle).toFixed(2) : "0.00"}</td>
          <td>${escapeHtml(p.error_or_note || "")}</td>
        </tr>`).join("")
      : `<tr><td colspan="5" class="cell-center">No page logs recorded.</td></tr>`;
  }

  function updateFilterCounts() {
    countAll.textContent = allRecords.length;
    countFlagged.textContent = allRecords.filter((r) => r.status === "REVIEW" || r.review_reason).length;
    countDeleted.textContent = allRecords.filter((r) => r.status === "DELETED").length;
    countOk.textContent = allRecords.filter((r) => r.status === "OK").length;
  }

  function selectCardForInspector(rec) {
    selectedCardId = rec.card_id;
    inspectorEmptyHint.classList.add("hidden");
    cardInspectorBox.classList.remove("hidden");
    inspectorCardImg.src = `/api/card-image/${activeJobId}/${encodeURIComponent(rec.card_id)}`;
    inspectorTitle.textContent = `Page ${rec.page} · Card ${rec.card} · Serial ${rec.serial_no} · ${rec.voter_id || "NO EPIC"}`;
    const hasFlags = Boolean(rec.review_reason);
    inspectorReason.classList.toggle("has-flags", hasFlags);
    inspectorReason.textContent = hasFlags ? `Flags: ${rec.review_reason}` : `Status: ${rec.status} — no validation flags`;

    const dcols = rec.doubtful_cols || {};
    const lines = Object.values(dcols).map((dc) => `${dc.column}: ${dc.readings}`);
    inspectorReadings.textContent = lines.length ? lines.join("\n") : "";

    votersTableBody.querySelectorAll("tr").forEach((tr) => {
      tr.classList.toggle("row-selected", tr.getAttribute("data-card-id") === rec.card_id);
    });
  }

  function setActiveRecordStatus(newStatus) {
    if (!selectedCardId) return;
    const rec = allRecords.find((r) => r.card_id === selectedCardId);
    if (!rec) return;
    rec.status = newStatus;
    if (newStatus === "OK") rec.review_reason = "";
    selectCardForInspector(rec);
    updateFilterCounts();
    renderTable();
  }

  markOkBtn.addEventListener("click", () => setActiveRecordStatus("OK"));
  markReviewBtn.addEventListener("click", () => setActiveRecordStatus("REVIEW"));
  markDeletedBtn.addEventListener("click", () => setActiveRecordStatus("DELETED"));

  zoomButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      zoomButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const scale = btn.getAttribute("data-zoom") || "1";
      inspectorCardImg.style.transform = scale === "1" ? "none" : `scale(${scale})`;
    });
  });

  nextFlaggedBtn.addEventListener("click", () => {
    const flagged = allRecords.filter((r) => r.status === "REVIEW" || r.review_reason);
    if (!flagged.length) {
      showToast("No unresolved flagged rows remaining.");
      return;
    }
    const idx = flagged.findIndex((r) => r.card_id === selectedCardId);
    const next = flagged[(idx + 1) % flagged.length];
    selectCardForInspector(next);
    const targetRow = votersTableBody.querySelector(`tr[data-card-id="${CSS.escape(next.card_id)}"]`);
    if (targetRow) targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  function renderTable() {
    votersTableBody.innerHTML = "";
    const filtered = allRecords.filter((r) => {
      if (currentFilter === "flagged" && !(r.status === "REVIEW" || r.review_reason)) return false;
      if (currentFilter === "deleted" && r.status !== "DELETED") return false;
      if (currentFilter === "ok" && r.status !== "OK") return false;
      if (searchTerm) {
        const blob = `${r.serial_no} ${r.voter_id} ${r.name} ${r.father_name} ${r.house_no} ${r.relation_name} ${r.review_reason}`.toLowerCase();
        if (!blob.includes(searchTerm.toLowerCase())) return false;
      }
      return true;
    });

    tableFooterInfo.textContent = `Showing ${filtered.length} of ${allRecords.length} extracted cards`;

    if (filtered.length === 0) {
      votersTableBody.innerHTML = `<tr><td colspan="13" style="text-align:center; padding:28px; color:var(--text-muted);">No matching records for the current filter.</td></tr>`;
      return;
    }

    filtered.forEach((r) => {
      const tr = document.createElement("tr");
      tr.setAttribute("data-card-id", r.card_id);
      if (r.card_id === selectedCardId) tr.classList.add("row-selected");
      if (r.status === "DELETED") tr.classList.add("row-deleted");
      else if (r.status === "REVIEW" || r.review_reason) tr.classList.add("row-flagged");

      const badgeCls = r.status === "OK" ? "badge-active" : (r.status === "DELETED" ? "badge-del" : "badge-mod");
      const dcols = r.doubtful_cols || {};
      const cellAttr = (f, extraCls = "") => {
        const dc = dcols[f];
        const clsList = [extraCls, dc ? "cell-flagged" : ""].filter(Boolean).join(" ");
        const tip = dc && dc.readings ? ` title="${escapeHtml(dc.readings)}"` : "";
        return `${clsList ? `class="${clsList}"` : ""}${tip}`;
      };

      tr.innerHTML = `
        <td class="cell-center"><button type="button" class="filter-tab view-card-btn" data-id="${escapeHtml(r.card_id)}">Card ${r.card}</button></td>
        <td contenteditable="true" data-field="serial_no" data-id="${escapeHtml(r.card_id)}" ${cellAttr("serial_no", "cell-center mono")}>${escapeHtml(r.serial_no)}</td>
        <td contenteditable="true" data-field="voter_id" data-id="${escapeHtml(r.card_id)}" ${cellAttr("voter_id", "cell-epic")}>${escapeHtml(r.voter_id)}</td>
        <td contenteditable="true" data-field="name" data-id="${escapeHtml(r.card_id)}" ${cellAttr("name")}>${escapeHtml(r.name)}</td>
        <td contenteditable="true" data-field="father_name" data-id="${escapeHtml(r.card_id)}" ${cellAttr("father_name")}>${escapeHtml(r.father_name)}</td>
        <td contenteditable="true" data-field="house_no" data-id="${escapeHtml(r.card_id)}" ${cellAttr("house_no", "mono")}>${escapeHtml(r.house_no)}</td>
        <td contenteditable="true" data-field="age" data-id="${escapeHtml(r.card_id)}" ${cellAttr("age", "cell-center mono")}>${escapeHtml(r.age)}</td>
        <td contenteditable="true" data-field="gender" data-id="${escapeHtml(r.card_id)}" ${cellAttr("gender", "cell-center")}>${escapeHtml(r.gender)}</td>
        <td class="cell-center" contenteditable="true" data-field="relation_type" data-id="${escapeHtml(r.card_id)}">${escapeHtml(r.relation_type)}</td>
        <td contenteditable="true" data-field="relation_name" data-id="${escapeHtml(r.card_id)}">${escapeHtml(r.relation_name)}</td>
        <td class="cell-center"><span class="badge-status ${badgeCls}">${escapeHtml(r.status)}</span></td>
        <td contenteditable="true" data-field="review_reason" data-id="${escapeHtml(r.card_id)}" style="color:var(--amber);">${escapeHtml(r.review_reason)}</td>
        <td class="cell-center mono">${escapeHtml(r.page)}</td>
      `;
      votersTableBody.appendChild(tr);
    });

    votersTableBody.querySelectorAll(".view-card-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const rec = allRecords.find((item) => item.card_id === btn.getAttribute("data-id"));
        if (rec) selectCardForInspector(rec);
      });
    });

    votersTableBody.querySelectorAll("td[contenteditable='true']").forEach((cell) => {
      cell.addEventListener("focus", (e) => {
        const rec = allRecords.find((item) => item.card_id === e.target.getAttribute("data-id"));
        if (rec) selectCardForInspector(rec);
      });
      cell.addEventListener("blur", (e) => {
        const field = e.target.getAttribute("data-field");
        const cid = e.target.getAttribute("data-id");
        const rec = allRecords.find((item) => item.card_id === cid);
        if (rec) {
          rec[field] = e.target.innerText.trim();
          if (field === "relation_type" || field === "relation_name") {
            rec.father_name = rec.relation_type === "Father" ? rec.relation_name : "";
          } else if (field === "father_name" && (!rec.relation_type || rec.relation_type === "Father")) {
            rec.relation_type = "Father";
            rec.relation_name = rec.father_name;
          }
        }
      });
    });
  }

  filterTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      filterTabs.forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      currentFilter = tab.getAttribute("data-filter");
      renderTable();
    });
  });

  viewTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      viewTabs.forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      const target = tab.getAttribute("data-view");
      recordsViewPane.classList.toggle("hidden", target !== "records");
      auditViewPane.classList.toggle("hidden", target !== "audit");
    });
  });

  tableSearchInput.addEventListener("input", (e) => {
    searchTerm = e.target.value;
    renderTable();
  });

  saveEditedBtn.addEventListener("click", async () => {
    if (!activeJobId || allRecords.length === 0) return;
    saveEditedBtn.disabled = true;
    saveEditedBtn.textContent = "Saving & Re-Reconciling...";
    try {
      const resp = await fetch(`/api/save-edited/${activeJobId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ records: allRecords }),
      });
      if (!resp.ok) throw new Error("Save failed");
      const data = await resp.json();
      bannerTitleText.textContent = `Reconciliation: ${data.verification_status}`;
      completionBanner.classList.remove("verdict-ok", "verdict-fail", "verdict-warn");
      completionBanner.classList.add(data.verification_status === "VERIFIED" ? "verdict-ok" : "verdict-fail");
      showToast(`Saved (${data.verification_status}) — downloading updated workbook.`, "success");
      window.location.href = data.download_url;
    } catch (err) {
      showToast(`Save error: ${err.message}`, "error");
    } finally {
      saveEditedBtn.disabled = false;
      saveEditedBtn.textContent = "Save & Export Updated Excel";
    }
  });

  refreshAuthStatus();
  refreshRecentJobs();
});
