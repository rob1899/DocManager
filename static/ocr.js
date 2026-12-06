"use strict";
// OCR panel: counts, live progress of the background worker, start / stop / retry.

let ocrTimer = null;
let ocrWasRunning = false;
let ocrLastProcessed = -1;

function renderOcr(s) {
  const c = s.counts, t = s.text, tc = t.counts;
  const busy = s.running || t.running;
  $("ocr-counts").replaceChildren(
    el("div", { textContent: `Text: ${tc.done} read · ${tc.pending} pending · ${tc.failed} failed`,
                title: "Text stored in the file (PDF text layer, Word, Excel, text): no Tesseract needed" }),
    el("div", { textContent: `OCR: ${c.done} done · ${c.pending} pending · ${c.failed} failed`,
                title: "Tesseract: scanned PDF pages and images. Images only when you select them." }));
  const parts = [];
  if (t.running) {
    parts.push(t.stopping ? "Stopping…" : `Reading text: ${t.current || "…"} (${t.processed} this run)`);
  } else if (s.running) {
    parts.push(s.stopping ? "Stopping…" : `OCR: ${s.current || "…"} (${s.processed} this run)`);
  } else if (s.finished_at || t.finished_at) {
    parts.push(`Last run: ${t.done} texts read, ${s.ocr_done} OCR'd, ${t.failed + s.failed} failed`);
  }
  if (s.error) parts.push("⚠ " + s.error);
  if (s.waiting_for_tesseract) parts.push(`${s.waiting_for_tesseract} files wait for Tesseract`);
  const cloud = s.left_cloud + t.left_cloud;
  if (cloud) parts.push(`${cloud} cloud files skipped (not downloaded)`);
  $("ocr-state").replaceChildren(...parts.map((p) => el("div", { textContent: p })));
  $("ocr-start").hidden = busy;
  $("ocr-stop").hidden = !busy;
  $("ocr-stop").disabled = s.stopping || t.stopping;
  $("ocr-retry").hidden = busy || c.failed + tc.failed === 0;
}

async function refreshOcr() {
  try {
    const s = await api("/api/ocr/status");
    renderOcr(s);
    // live: show new OCR badges / snippets while the worker runs, and once more when it finishes
    const busy = s.running || s.text.running;
    const progress = s.processed + s.text.processed;
    if (busy ? progress !== ocrLastProcessed : ocrWasRunning) await loadDocuments(false, true);
    ocrLastProcessed = busy ? progress : -1;
    ocrWasRunning = busy;
    clearTimeout(ocrTimer);
    ocrTimer = setTimeout(refreshOcr, busy ? 2000 : 15000);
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
