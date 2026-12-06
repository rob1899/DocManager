"use strict";
// Compact document list: one row per document, tags inline, button to open the external viewer.

// Location tags are hierarchical and every ancestor is attached, so show only the deepest one.
function visibleTags(d) {
  const names = d.tags.map((t) => t.name);
  return d.tags.filter((t) => t.kind !== "location" ||
    !names.some((n) => n !== t.name && n.startsWith(t.name + ":")));
}

async function openDocument(id, btn) {
  btn.disabled = true;
  try {
    await api(`/api/documents/${id}/open`, { method: "POST" });
    setStatus("Opened in viewer");
  } catch (e) { setStatus("Error: " + e.message); }
  btn.disabled = false;
}

function renderList() {
  const list = $("list");
  list.replaceChildren();
  $("total").textContent = state.total + " document" + (state.total === 1 ? "" : "s");
  if (!state.items.length) list.append(el("div", { className: "badge", textContent: "No documents found" }));
  for (const d of state.items) {
    const cb = el("input", { type: "checkbox", checked: state.selected.has(d.id) });
    cb.onclick = (e) => { e.stopPropagation(); toggleSelect(d.id, e.shiftKey); };
    const line = el("div", { className: "line" }, el("span", { className: "name", textContent: d.name, title: d.path }));
    if (d.status === "deleted") line.append(el("span", { className: "badge del", textContent: "deleted" }));
    if (d.text_status === "pending") {
      line.append(el("span", { className: "badge", textContent: "text pending" }));
    } else if (d.ocr_status === "pending" && /\.(pdf|png|jpe?g|tiff?)$/i.test(d.name)) {
      line.append(el("span", { className: "badge", textContent: "OCR pending" }));
    } else if (d.ocr_status === "failed") {
      line.append(el("span", { className: "badge del", textContent: "OCR failed", title: d.ocr_note || "" }));
    } else if (d.ocr_status === "done") {
      line.append(el("span", { className: "badge", textContent: "OCR", title: d.ocr_note || "" }));
    }
    line.append(el("span", { className: "tags" }, ...visibleTags(d).map((t) => chip(t))));
    const main = el("div", { className: "main" }, line);
    if (d.snippet) main.append(snippetNode(d.snippet));
    const meta = el("div", { className: "meta", textContent: `${fmtDate(d.modified_at)} · ${fmtSize(d.size)}`,
                             title: "Modified · size" });
    const open = el("button", { className: "ghost small", textContent: "Open", title: d.path });
    open.disabled = d.status === "deleted";
    open.onclick = () => openDocument(d.id, open);
    list.append(el("div", { className: "doc" }, cb, main, meta, open));
  }
  $("more").hidden = state.items.length >= state.total;
  $("select-all").checked = state.items.length > 0 && state.items.every((d) => state.selected.has(d.id));
  renderBatchBar();
}

function renderBatchBar() {
  const n = state.selected.size;
  $("batchbar").hidden = n === 0;
  $("sel-count").textContent = n + " selected";
}

function toggleSelect(id, range) {
  if (range && state.lastClicked !== null) {
    const ids = state.items.map((d) => d.id);
    const [a, b] = [ids.indexOf(state.lastClicked), ids.indexOf(id)].sort((x, y) => x - y);
    if (a >= 0 && b >= 0) ids.slice(a, b + 1).forEach((i) => state.selected.add(i));
  } else {
    state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
  }
  state.lastClicked = id;
  renderList();
}
