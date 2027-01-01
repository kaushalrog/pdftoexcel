// Single-run UI: upload -> poll progress -> show verdict/checks/yellow cells -> one download.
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
    if (job.status === "failed") { showError(job.error || "unknown error"); return; }
    setTimeout(poll, 1000);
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
      `<div class="u"><img loading="lazy" src="/api/card-image/${jobId}/${g.page}/${g.card}" alt="card">` +
      `<div><div class="muted">Excel row ${g.row} · serial ${esc(g.serial || "?")} · page ${g.page} card ${g.card} · ${esc(g.status)}</div>` +
      g.items.map((u) => `<div><b>${esc(u.column)}</b>: <span class="y">${esc(u.value) || "(blank)"}</span> <span class="muted">${esc(u.reason)}</span></div>`).join("") +
      `</div></div>`).join("") + (byCard.size > 300 ? `<p class="muted">… ${byCard.size - 300} more cards listed in the Check sheet.</p>` : "");
  };
})();
