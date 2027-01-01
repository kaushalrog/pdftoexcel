// Single-run UI: upload -> poll progress -> show verdict/checks/yellow cells -> fix yellow cells -> one download.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let file = null;
  let jobId = null;

  const pick = (f) => {
    if (!f) return;
    if (!f.name.toLowerCase().endsWith(".pdf")) { $("dropText").textContent = "Please choose a PDF file"; return; }
    file = f;
    $("dropText").textContent = f.name;
    $("convertBtn").disabled = false;
  };
  $("fileInput").addEventListener("change", (e) => pick(e.target.files[0]));
  const drop = $("drop");
  ["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => pick(e.dataTransfer.files[0]));

  $("convertBtn").addEventListener("click", async () => {
    if (!file) return;
    $("convertBtn").disabled = true;
    ["resultCard", "errorCard"].forEach((id) => $(id).classList.add("hidden"));
    $("progressCard").classList.remove("hidden");
    $("progFile").textContent = file.name;
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch("/api/convert", { method: "POST", body: fd });
    if (!resp.ok) { showError((await resp.json()).detail || resp.statusText); return; }
    jobId = (await resp.json()).job_id;
    poll();
  });

  const showError = (msg) => {
    $("errorCard").classList.remove("hidden");
    $("errorMsg").textContent = msg;
    $("convertBtn").disabled = false;
  };

  const poll = async () => {
    const r = await fetch(`/api/status/${jobId}`);
    if (!r.ok) { showError("Lost track of the job"); return; }
    const job = await r.json();
    const p = job.progress || {};
    const pct = Math.round(p.percentage || 0);
    $("progBar").style.width = `${pct}%`;
    $("progPct").textContent = `${pct}%`;
    $("progMsg").textContent = p.message || "";
    if (job.status === "completed") { render(job.result); $("convertBtn").disabled = false; return; }
    if (job.status === "needs_approval") { renderApproval(job.result); return; }
    if (job.status === "failed") { showError(job.error || "unknown error"); return; }
    setTimeout(poll, 1000);
  };

  const renderApproval = (res) => {
    $("approvalCard").classList.remove("hidden");
    $("approvalSamples").innerHTML = Array.from({ length: res.samples || 0 }, (_, i) =>
      `<img src="/api/sample/${jobId}/${i}" alt="page ${i + 1}">`).join("");
    $("approveBtn").onclick = async () => {
      $("approveBtn").disabled = true;
      const r = await fetch(`/api/approve/${jobId}`, { method: "POST" });
      if (!r.ok) { showError((await r.json()).detail || r.statusText); return; }
      $("approvalCard").classList.add("hidden");
      poll();
    };
  };

  const saveCard = async (box) => {
    const inputs = [...box.querySelectorAll("input[data-col]")].filter((i) => i.value.trim() !== i.dataset.orig);
    const msg = box.querySelector(".msg");
    if (!inputs.length) { msg.textContent = "Type the value you see on the card, then save."; return; }
    const edits = inputs.map((i) => ({ page: +box.dataset.page, card: +box.dataset.card, column: i.dataset.col, value: i.value.trim() }));
    box.querySelector("button").disabled = true;
    msg.textContent = "Saving and re-checking...";
    const r = await fetch(`/api/edit/${jobId}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ edits }) });
    const body = await r.json();
    box.querySelector("button").disabled = false;
    if (!r.ok) {
      msg.textContent = (body.errors || []).map((e) => `${e.column}: ${e.error}`).join(" · ") || body.detail || "Not saved";
      msg.className = "msg err";
      return;
    }
    render(body.result);
  };

  const render = (res) => {
    $("resultCard").classList.remove("hidden");
    const v = $("verdict");
    v.textContent = res.verdict;
    v.className = `verdict ${res.verdict === "VERIFIED" ? "ok" : "bad"}`;
    $("resultFile").textContent = `${res.output_name} · ${res.timings_s.total}s`;
    $("downloadBtn").onclick = () => { window.location.href = `/api/download/${jobId}`; };
    const stats = [
      ["Rows", res.rows], ["Active", res.active], ["Deleted", res.deleted],
      ["Active M / F / TG", `${res.active_male} / ${res.active_female} / ${res.active_third}`],
      ["Blank Father Name on Father cards", res.blank_father_on_father_cards], ["Yellow cells", res.yellow_cells],
      ["Cleared by the agent", (res.agent || {}).cleared ?? "-"], ["Human-edited cells", res.human_edits ?? 0],
    ];
    $("stats").innerHTML = stats.map(([k, val]) => `<div><span>${esc(k)}</span><b>${esc(val)}</b></div>`).join("");
    $("checksBody").innerHTML = res.checks.map((c) =>
      `<tr><td>${esc(c.check)}</td><td>${esc(c.expected)}</td><td>${esc(c.extracted)}</td>` +
      `<td class="${c.result === "PASS" ? "pass" : (c.result === "FAIL" ? "fail" : "")}">${esc(c.result)}</td><td>${esc(c.note)}</td></tr>`).join("");
    $("unresolvedTitle").textContent = `Yellow cells (${res.unresolved.length})`;
    const byCard = new Map();
    res.unresolved.forEach((u) => {
      const k = `${u.page}_${u.card}`;
      if (!byCard.has(k)) byCard.set(k, { ...u, items: [] });
      byCard.get(k).items.push(u);
    });
    $("unresolved").innerHTML = [...byCard.values()].slice(0, 300).map((g) =>
      `<div class="u" data-page="${g.page}" data-card="${g.card}"><img loading="lazy" src="/api/card-image/${jobId}/${g.page}/${g.card}" alt="card">` +
      `<div class="fix"><div class="muted">Excel row ${g.row} · serial ${esc(g.serial || "?")} · page ${g.page} card ${g.card} · ${esc(g.status)}</div>` +
      g.items.map((u) => `<label><b>${esc(u.column)}</b> <span class="muted">${esc(u.reason)}</span>` +
        `<input class="y" data-col="${esc(u.column)}" data-orig="${esc(u.value)}" value="${esc(u.value)}" placeholder="type what the card shows"></label>`).join("") +
      `<div class="row"><button class="save">Save</button><span class="msg muted"></span></div>` +
      `</div></div>`).join("") + (byCard.size > 300 ? `<p class="muted">… ${byCard.size - 300} more cards listed in the Check sheet.</p>` : "");
    document.querySelectorAll("#unresolved .u").forEach((box) => {
      box.querySelector("button.save").onclick = () => saveCard(box);
    });
  };
})();
