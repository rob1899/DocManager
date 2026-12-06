"use strict";
// OCR panel: counts, live progress of the background worker, start / stop / retry.

let ocrTimer = null;
let ocrWasRunning = false;
let ocrLastProcessed = -1;

function renderOcr(s) {
  const c = s.counts;
  $("ocr-counts").textContent =
    `${c.done} OCR'd · ${c.skipped} text/other · ${c.pending} pending · ${c.failed} failed`;
  const parts = [];
  if (s.running) {
    parts.push(s.stopping ? "Stopping…" : `Working: ${s.current || "…"} (${s.processed} done this run)`);
  } else if (s.finished_at) {
    parts.push(`Last run: ${s.ocr_done} OCR'd, ${s.skipped} read directly, ${s.failed} failed`);
  }
  if (s.error) parts.push("⚠ " + s.error);
  if (s.waiting_for_tesseract) parts.push(`${s.waiting_for_tesseract} files wait for Tesseract`);
  if (s.left_cloud) parts.push(`${s.left_cloud} cloud files skipped (not downloaded)`);
  $("ocr-state").replaceChildren(...parts.map((p) => el("div", { textContent: p })));
  $("ocr-start").hidden = s.running;
  $("ocr-stop").hidden = !s.running;
  $("ocr-stop").disabled = s.stopping;
  $("ocr-retry").hidden = s.running || c.failed === 0;
}

async function refreshOcr() {
  try {
    const s = await api("/api/ocr/status");
    renderOcr(s);
    // live: show new OCR badges / snippets while the worker runs, and once more when it finishes
    if (s.running ? s.processed !== ocrLastProcessed : ocrWasRunning) await loadDocuments(false, true);
    ocrLastProcessed = s.running ? s.processed : -1;
    ocrWasRunning = s.running;
    clearTimeout(ocrTimer);
    ocrTimer = setTimeout(refreshOcr, s.running ? 2000 : 15000);
  } catch (e) {
    clearTimeout(ocrTimer);
    ocrTimer = setTimeout(refreshOcr, 15000);
  }
}

$("ocr-start").onclick = async () => {
  try {
    const r = await api("/api/ocr/start", { method: "POST" });
    if (r.result === "disabled") setStatus("OCR is disabled in Settings");
    else if (r.result === "already_running") setStatus("OCR is already running");
  } catch (e) { setStatus("Error: " + e.message); }
  refreshOcr();
};
$("ocr-stop").onclick = async () => { await api("/api/ocr/stop", { method: "POST" }); refreshOcr(); };
$("ocr-retry").onclick = async () => {
  try {
    const r = await api("/api/ocr/requeue", { method: "POST", body: {} });
    setStatus(`${r.requeued} failed documents queued again`);
  } catch (e) { setStatus("Error: " + e.message); }
  await loadDocuments();
  refreshOcr();
};

refreshOcr();
