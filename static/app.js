/**
 * Electoral Roll Studio Client: Single & Batch Upload, Reconciliation View,
 * Side-by-Side Card Image Review Screen, and Excel Export.
 */

document.addEventListener("DOMContentLoaded", () => {
  const dropzone = document.getElementById("pdfDropzone");
  const fileInput = document.getElementById("pdfFileInput");
  const dropzonePrompt = document.getElementById("dropzonePrompt");
  const selectedFileCard = document.getElementById("selectedFileCard");
  const fileNameDisplay = document.getElementById("fileNameDisplay");
  const fileSizeDisplay = document.getElementById("fileSizeDisplay");
  const removeFileBtn = document.getElementById("removeFileBtn");
  const startProcessBtn = document.getElementById("startProcessBtn");

  const idlePlaceholder = document.getElementById("idlePlaceholder");
  const processingState = document.getElementById("processingState");
  const completedState = document.getElementById("completedState");
  const batchQueuePanel = document.getElementById("batchQueuePanel");
  const batchQueueBody = document.getElementById("batchQueueBody");
  const tableSection = document.getElementById("tableSection");

  const currentStageBadge = document.getElementById("currentStageBadge");
  const progressPercentDisplay = document.getElementById("progressPercentDisplay");
  const progressMessageDisplay = document.getElementById("progressMessageDisplay");
  const progressBarFill = document.getElementById("progressBarFill");

  const bannerTitleText = document.getElementById("bannerTitleText");
  const bannerSubtitleText = document.getElementById("bannerSubtitleText");
  const metricTotalElectors = document.getElementById("metricTotalElectors");
  const metricGenderBreakdown = document.getElementById("metricGenderBreakdown");
  const metricSummaryExpected = document.getElementById("metricSummaryExpected");
  const metricFlagged = document.getElementById("metricFlagged");
  const metricDeleted = document.getElementById("metricDeleted");

  const downloadVotersBtn = document.getElementById("downloadVotersBtn");
  const downloadReportBtn = document.getElementById("downloadReportBtn");
  const downloadBundleBtn = document.getElementById("downloadBundleBtn");
  const downloadBatchZipBtn = document.getElementById("downloadBatchZipBtn");
  const recentJobsPanel = document.getElementById("recentJobsPanel");
  const recentJobsList = document.getElementById("recentJobsList");
  const metricStep2Summary = document.getElementById("metricStep2Summary");
  const inspectorReadings = document.getElementById("inspectorReadings");
  const saveEditedBtn = document.getElementById("saveEditedBtn");
  const activeFileNameLabel = document.getElementById("activeFileNameLabel");

  const cardInspectorBox = document.getElementById("cardInspectorBox");
  const inspectorCardImg = document.getElementById("inspectorCardImg");
  const inspectorTitle = document.getElementById("inspectorTitle");
  const inspectorReason = document.getElementById("inspectorReason");
  const markOkBtn = document.getElementById("markOkBtn");
  const markReviewBtn = document.getElementById("markReviewBtn");
  const markDeletedBtn = document.getElementById("markDeletedBtn");

  const tableSearchInput = document.getElementById("tableSearchInput");
  const votersTableBody = document.getElementById("votersTableBody");
  const tableFooterInfo = document.getElementById("tableFooterInfo");
  const filterTabs = document.querySelectorAll(".filter-tab[data-filter]");
  const countAll = document.getElementById("countAll");
  const countFlagged = document.getElementById("countFlagged");
  const countDeleted = document.getElementById("countDeleted");
  const countOk = document.getElementById("countOk");

  let selectedFiles = [];
  let activeJobId = null;
  let activeBatchId = null;
  let pollInterval = null;
  let allRecords = [];
  let selectedCardId = null;
  let currentFilter = "all";
  let searchTerm = "";

  dropzone.addEventListener("click", () => {
    if (selectedFiles.length === 0) fileInput.click();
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
    selectedFiles = [];
    fileInput.value = "";
    dropzonePrompt.classList.remove("hidden");
    selectedFileCard.classList.add("hidden");
    startProcessBtn.disabled = true;
  });

  function handleFilesSelected(files) {
    const valid = files.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (valid.length === 0) {
      alert("Please select PDF files.");
      return;
    }
    selectedFiles = valid;
    const totalMb = valid.reduce((acc, f) => acc + f.size, 0) / (1024 * 1024);
    fileNameDisplay.textContent = valid.length === 1 ? valid[0].name : `${valid.length} PDF files selected`;
    fileSizeDisplay.textContent = `${totalMb.toFixed(2)} MB total`;
    dropzonePrompt.classList.add("hidden");
    selectedFileCard.classList.remove("hidden");
    startProcessBtn.disabled = false;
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

    if (selectedFiles.length === 1) {
      const formData = new FormData();
      formData.append("file", selectedFiles[0]);
      const resp = await fetch("/api/convert", { method: "POST", body: formData });
      if (!resp.ok) {
        alert("Upload failed");
        startProcessBtn.disabled = false;
        return;
      }
      const data = await resp.json();
      activeJobId = data.job_id;
      activeBatchId = null;
      pollSingleJob(activeJobId);
    } else {
      const formData = new FormData();
      selectedFiles.forEach((f) => formData.append("files", f));
      const resp = await fetch("/api/convert-batch", { method: "POST", body: formData });
      if (!resp.ok) {
        alert("Batch upload failed");
        startProcessBtn.disabled = false;
        return;
      }
      const data = await resp.json();
      activeBatchId = data.batch_id;
      batchQueuePanel.classList.remove("hidden");
      pollBatch(activeBatchId);
    }
  });

  function pollSingleJob(jobId) {
    if (pollInterval) clearInterval(pollInterval);
    pollInterval = setInterval(async () => {
      const res = await fetch(`/api/status/${jobId}`);
      if (!res.ok) return;
      const job = await res.json();
      const prog = job.progress || {};
      currentStageBadge.textContent = prog.stage || "PROCESSING";
      progressPercentDisplay.textContent = `${Math.round(prog.percentage || 0)}%`;
      progressBarFill.style.width = `${prog.percentage || 0}%`;
      progressMessageDisplay.textContent = prog.message || "";

      if (job.status === "completed") {
        clearInterval(pollInterval);
        startProcessBtn.disabled = false;
        loadJobIntoReview(job);
      } else if (job.status === "failed") {
        clearInterval(pollInterval);
        startProcessBtn.disabled = false;
        alert(`Extraction failed: ${job.error}`);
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
      progressMessageDisplay.textContent = `Completed ${doneCnt} of ${items.length} PDFs...`;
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
        const firstOk = items.find((i) => i.status === "completed");
        if (firstOk) openBatchJob(firstOk.job_id);
      }
    }, 1200);
  }

  function renderBatchTable(items) {
    batchQueueBody.innerHTML = "";
    items.forEach((it) => {
      const tr = document.createElement("tr");
      const verBadge = it.verification_status
        ? `<span class="badge-status ${it.verification_status === "VERIFIED" ? "badge-active" : "badge-mod"}">${it.verification_status}</span>`
        : "-";
      const actions = it.status === "completed"
        ? `<button type="button" class="filter-tab" onclick="window.__openJob('${it.job_id}')">Review</button>
           <a class="filter-tab" href="/api/download/${it.job_id}/voters" style="text-decoration:none;">voters</a>
           <a class="filter-tab" href="/api/download/${it.job_id}/report" style="text-decoration:none;">report</a>`
        : (it.progress?.message || it.status);
      tr.innerHTML = `
        <td>${it.filename}</td>
        <td>${it.status} (${Math.round(it.progress?.percentage || 0)}%)</td>
        <td>${verBadge}</td>
        <td>${it.valid_records_count || 0}</td>
        <td>${it.flagged_count || 0}</td>
        <td>${actions}</td>
      `;
      batchQueueBody.appendChild(tr);
    });
  }

  async function refreshRecentJobs() {
    try {
      const resp = await fetch("/api/jobs");
      if (!resp.ok) return;
      const data = await resp.json();
      const items = data.jobs || [];
      if (!items.length || !recentJobsPanel || !recentJobsList) return;
      recentJobsPanel.classList.remove("hidden");
      recentJobsList.innerHTML = "";
      items.slice(0, 8).forEach((it) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "filter-tab";
        btn.textContent = `${it.filename} (${it.status === "completed" ? (it.verification_status || "DONE") : it.status})`;
        btn.onclick = () => openBatchJob(it.job_id);
        recentJobsList.appendChild(btn);
      });
    } catch (_) {}
  }

  refreshRecentJobs();

  window.__openJob = openBatchJob;

  async function openBatchJob(jobId) {
    const res = await fetch(`/api/status/${jobId}`);
    if (!res.ok) return;
    const job = await res.json();
    loadJobIntoReview(job);
  }

  function loadJobIntoReview(job) {
    activeJobId = job.job_id;
    processingState.classList.add("hidden");
    completedState.classList.remove("hidden");
    tableSection.classList.remove("hidden");
    activeFileNameLabel.textContent = job.filename;

    const res = job.result || {};
    const ext = res.extracted_totals || {};
    const sc = res.summary_counts || {};
    const rv = res.reverification_summary || {};
    const pagesInv = res.pages_involved || [];

    const step2Note = rv.total_rows_checked != null
      ? ` · Step 2: ${rv.filled_on_reverification || 0} filled, ${rv.replaced_on_reverification || 0} replaced, ${rv.flagged_cells_count || 0} yellow, ${rv.blank_cells_remaining || 0} blank`
      : "";

    bannerTitleText.textContent = `Reconciliation: ${res.verification_status || "UNKNOWN"}`;
    bannerTitleText.style.color = res.verification_status === "VERIFIED" ? "#34D399" : "#F87171";
    bannerSubtitleText.textContent = (pagesInv.length
      ? `Pages with issues: ${pagesInv.join(", ")}`
      : "All page closure, serial sequence (1..N), and Summary counts matched.") + step2Note;

    metricTotalElectors.textContent = res.valid_records_count || 0;
    metricGenderBreakdown.textContent = `${ext.net_male || 0} / ${ext.net_female || 0} / ${ext.net_third_gender || 0}`;
    metricSummaryExpected.textContent = sc.net_total != null
      ? `Summary Net: ${sc.net_male}/${sc.net_female}/${sc.net_third} (Total ${sc.net_total})`
      : "Summary not parsed";
    if (metricStep2Summary) {
      metricStep2Summary.textContent = rv.total_rows_checked != null
        ? `Fixed: ${(rv.filled_on_reverification || 0) + (rv.replaced_on_reverification || 0)} | Blank: ${rv.blank_cells_remaining || 0}`
        : "voters.xlsx rows";
    }
    metricFlagged.textContent = res.flagged_count || 0;
    metricDeleted.textContent = res.deleted_count || 0;

    downloadVotersBtn.onclick = () => {
      window.location.href = `/api/download/${job.job_id}/voters`;
    };
    if (downloadReportBtn) {
      downloadReportBtn.onclick = () => {
        window.location.href = `/api/download/${job.job_id}/report`;
      };
    }
    if (downloadBundleBtn) {
      downloadBundleBtn.classList.remove("hidden");
      downloadBundleBtn.onclick = () => {
        window.location.href = `/api/download/${job.job_id}/bundle`;
      };
    }
    refreshRecentJobs();

    allRecords = res.records || [];
    selectedCardId = null;
    cardInspectorBox.classList.add("hidden");
    updateFilterCounts();
    renderTable();
  }

  function updateFilterCounts() {
    countAll.textContent = allRecords.length;
    countFlagged.textContent = allRecords.filter((r) => r.status === "REVIEW" || r.review_reason).length;
    countDeleted.textContent = allRecords.filter((r) => r.status === "DELETED").length;
    countOk.textContent = allRecords.filter((r) => r.status === "OK").length;
  }

  function selectCardForInspector(rec) {
    selectedCardId = rec.card_id;
    cardInspectorBox.classList.remove("hidden");
    inspectorCardImg.src = `/api/card-image/${activeJobId}/${encodeURIComponent(rec.card_id)}`;
    inspectorTitle.textContent = `Page ${rec.page}, Card ${rec.card} · Serial ${rec.serial_no} · ${rec.voter_id}`;
    inspectorReason.textContent = rec.review_reason ? `Flags: ${rec.review_reason}` : `Status: ${rec.status} (no flags)`;
    if (inspectorReadings) {
      const dcols = rec.doubtful_cols || {};
      const lines = Object.values(dcols).map((dc) => `${dc.column}: ${dc.readings}`);
      inspectorReadings.textContent = lines.length ? lines.join("\n") : "";
    }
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

    tableFooterInfo.textContent = `Showing ${filtered.length} of ${allRecords.length} rows`;

    if (filtered.length === 0) {
      votersTableBody.innerHTML = `<tr><td colspan="13" style="text-align:center; padding:24px; color:var(--text-muted);">No matching records.</td></tr>`;
      return;
    }

    filtered.forEach((r) => {
      const tr = document.createElement("tr");
      if (r.status === "DELETED") tr.style.background = "rgba(239,68,68,0.10)";
      else if (r.status === "REVIEW" || r.review_reason) tr.classList.add("row-flagged");

      const badgeCls = r.status === "OK" ? "badge-active" : "badge-mod";
      const dcols = r.doubtful_cols || {};
      const hl = (f) => dcols[f] ? 'style="background:rgba(250,204,21,0.28); border:1px solid #FACC15;" title="' + (dcols[f].readings || "").replace(/"/g, "&quot;") + '"' : "";
      tr.innerHTML = `
        <td class="cell-center"><button type="button" class="filter-tab view-card-btn" data-id="${r.card_id}">Card ${r.card}</button></td>
        <td class="cell-center" contenteditable="true" data-field="serial_no" data-id="${r.card_id}" ${hl("serial_no")}>${r.serial_no ?? ""}</td>
        <td contenteditable="true" data-field="voter_id" data-id="${r.card_id}" ${hl("voter_id") || 'style="font-weight:600; color:#60A5FA;"'}>${r.voter_id ?? ""}</td>
        <td contenteditable="true" data-field="name" data-id="${r.card_id}" ${hl("name") || 'style="font-weight:600;"'}>${r.name ?? ""}</td>
        <td contenteditable="true" data-field="father_name" data-id="${r.card_id}" ${hl("father_name")}>${r.father_name ?? ""}</td>
        <td contenteditable="true" data-field="house_no" data-id="${r.card_id}" ${hl("house_no")}>${r.house_no ?? ""}</td>
        <td class="cell-center" contenteditable="true" data-field="age" data-id="${r.card_id}" ${hl("age")}>${r.age ?? ""}</td>
        <td class="cell-center" contenteditable="true" data-field="gender" data-id="${r.card_id}" ${hl("gender")}>${r.gender ?? ""}</td>
        <td class="cell-center" contenteditable="true" data-field="relation_type" data-id="${r.card_id}">${r.relation_type ?? ""}</td>
        <td contenteditable="true" data-field="relation_name" data-id="${r.card_id}">${r.relation_name ?? ""}</td>
        <td class="cell-center"><span class="badge-status ${badgeCls}">${r.status}</span></td>
        <td contenteditable="true" data-field="review_reason" data-id="${r.card_id}" style="color:#FBBF24;">${r.review_reason ?? ""}</td>
        <td class="cell-center">${r.page ?? ""}</td>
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

  tableSearchInput.addEventListener("input", (e) => {
    searchTerm = e.target.value;
    renderTable();
  });

  saveEditedBtn.addEventListener("click", async () => {
    if (!activeJobId || allRecords.length === 0) return;
    saveEditedBtn.disabled = true;
    saveEditedBtn.textContent = "Saving...";
    try {
      const resp = await fetch(`/api/save-edited/${activeJobId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ records: allRecords }),
      });
      if (!resp.ok) throw new Error("Save failed");
      const data = await resp.json();
      bannerTitleText.textContent = `Reconciliation: ${data.verification_status}`;
      window.location.href = data.download_url;
    } catch (err) {
      alert(`Save error: ${err.message}`);
    } finally {
      saveEditedBtn.disabled = false;
      saveEditedBtn.textContent = "Save & Export Updated Excel";
    }
  });
});
