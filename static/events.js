"use strict";
// Event wiring for search, tabs, filters, batch tagging and scanning.

let debounce;
$("q").oninput = (e) => {
  clearTimeout(debounce);
  debounce = setTimeout(() => { state.q = e.target.value.trim(); loadDocuments(); }, 250);
};

document.querySelectorAll(".tab").forEach((b) => {
  b.onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    state.tab = b.dataset.tab;
    $("recent-range").hidden = state.tab !== "recent";
    state.selected.clear();
    loadDocuments();
  };
});

function setLogic(l) {
  state.logic = l;
  $("logic-and").classList.toggle("active", l === "and");
  $("logic-or").classList.toggle("active", l === "or");
}
$("logic-and").onclick = () => { setLogic("and"); loadDocuments(); };
$("logic-or").onclick = () => { setLogic("or"); loadDocuments(); };
$("clear-tags").onclick = () => { state.tagIds.clear(); state.selected.clear(); renderTagTree(); loadDocuments(); };
$("since").onchange = (e) => { state.since = Number(e.target.value); loadDocuments(); };
$("sort").onchange = (e) => { state.sort = e.target.value; loadDocuments(); };
$("sort-dir").onclick = () => {
  state.desc = !state.desc;
  $("sort-dir").textContent = state.desc ? "Descending" : "Ascending";
  loadDocuments();
};
$("more").onclick = () => loadDocuments(true);
$("select-all").onchange = (e) => {
  state.items.forEach((d) => (e.target.checked ? state.selected.add(d.id) : state.selected.delete(d.id)));
  renderList();
};
$("batch-clear").onclick = () => { state.selected.clear(); renderList(); };

// Add: the typed tag is created when it does not exist yet (use ':' for sub-tags).
async function batchAdd() {
  const name = $("batch-tag").value.trim();
  if (!name || !state.selected.size) return;
  try {
    const r = await api("/api/tags/add-by-name", { method: "POST",
      body: { document_ids: [...state.selected], name } });
    setStatus(`${r.created ? "Created tag and tagged" : "Tagged"} ${r.documents} documents with "${name}"`);
    $("batch-tag").value = "";
    state.selected.clear();  // the tag was applied: start the next batch from scratch
    await refreshAll();
  } catch (e) { setStatus("Error: " + e.message); }
}

// Remove: only existing tags make sense here.
async function batchRemove() {
  const name = $("batch-tag").value.trim().toLowerCase();
  if (!name || !state.selected.size) return;
  const tag = state.tags.find((t) => t.name.toLowerCase() === name);
  if (!tag) { setStatus(`No tag named "${$("batch-tag").value.trim()}"`); return; }
  try {
    const r = await api("/api/tags/batch", { method: "POST",
      body: { document_ids: [...state.selected], remove: [tag.id] } });
    setStatus(`Removed "${tag.name}" from ${r.removed} documents`);
    $("batch-tag").value = "";
    state.selected.clear();
    await refreshAll();
  } catch (e) { setStatus("Error: " + e.message); }
}
// On demand: queue the selected files (any type, any state) and start the worker.
$("batch-ocr").onclick = async () => {
  if (!state.selected.size) return;
  try {
    const r = await api("/api/ocr/requeue", { method: "POST", body: { document_ids: [...state.selected] } });
    setStatus(r.result === "disabled" ? "OCR is disabled in Settings"
      : `${r.requeued} documents queued for OCR` + (r.result === "already_running" ? " (worker already running: they are picked up next run)" : ""));
    state.selected.clear();
    await refreshAll();
    if (typeof refreshOcr === "function") refreshOcr();
  } catch (e) { setStatus("Error: " + e.message); }
};
$("batch-add").onclick = batchAdd;
$("batch-remove").onclick = batchRemove;
$("batch-tag").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); batchAdd(); } };

$("scan").onclick = async () => {
  try {
    const r = await api("/api/scan", { method: "POST" });
    if (!r.started) setStatus("A scan is already running");
  } catch (e) { setStatus("Error: " + e.message); return; }
  pollScan();
};
