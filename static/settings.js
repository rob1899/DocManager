"use strict";
// Settings dialog rendering: scan folders, location labels, tag administration and the form.

function applyTheme(t) { document.documentElement.dataset.theme = t === "light" ? "light" : "dark"; }
const splitList = (v) => v.split(",").map((x) => x.trim()).filter(Boolean);

// Tick state for "Scan selected only"; `preselect` (a Set of ids) ticks newly added folders.
const scanPick = new Set();

async function renderSources(preselect = null) {
  const box = $("src-list");
  box.replaceChildren();
  const sources = await api("/api/sources");
  if (preselect) { scanPick.clear(); preselect.forEach((id) => scanPick.add(id)); }
  for (const id of [...scanPick]) if (!sources.some((s) => s.id === id)) scanPick.delete(id);
  if (!sources.length) box.append(el("span", { className: "badge", textContent: "No folders yet" }));
  for (const s of sources) {
    const pick = el("input", { type: "checkbox", className: "src-pick", checked: scanPick.has(s.id),
                               title: "Include in 'Scan selected only'" });
    pick.dataset.id = s.id;
    pick.onchange = () => { if (pick.checked) scanPick.add(s.id); else scanPick.delete(s.id); };
    const en = el("input", { type: "checkbox", checked: !!s.enabled, title: "Enabled for 'Scan now' and the daily scan" });
    en.onchange = () => api(`/api/sources/${s.id}`, { method: "PATCH", body: { enabled: en.checked } });
    const rm = el("button", { className: "ghost small", textContent: "Remove" });
    rm.onclick = async () => {
      if (!confirm(`Remove "${s.name}" from the index? Files on disk are not touched.`)) return;
      await api(`/api/sources/${s.id}`, { method: "DELETE" });
      await renderSources();
      await refreshAll();
    };
    box.append(el("div", { className: "src-item" }, pick, en, el("b", { textContent: s.name }),
                 el("span", { className: "root", textContent: s.root }), rm));
  }
}

function addRootRow(label = "", path = "") {
  const row = el("div", { className: "root-item" },
    el("input", { className: "label", placeholder: "Label", value: label, size: 14 }),
    el("input", { className: "path", placeholder: "C:\\Users\\you\\OneDrive", value: path }));
  row.append(el("button", { className: "ghost small", textContent: "Remove", onclick: () => row.remove() }));
  $("roots-list").append(row);
}

function readRoots() {
  return [...$("roots-list").children].map((r) => ({
    label: r.querySelector(".label").value.trim(), path: r.querySelector(".path").value.trim() }))
    .filter((r) => r.label || r.path);
}

function renderTagAdmin() {
  const box = $("tag-admin");
  box.replaceChildren();
  for (const t of state.tags.filter((x) => x.kind === "user")) {  // automatic tags are managed via colors below
    const name = el("input", { type: "text", value: t.name });
    const color = el("input", { type: "color", value: t.color });
    const save = el("button", { className: "ghost small", textContent: "Save" });
    save.onclick = async () => {
      try {
        await api(`/api/tags/${t.id}`, { method: "PATCH", body: { color: color.value, name: name.value } });
        $("settings-msg").textContent = "";
        await refreshAll();
        renderTagAdmin();
      } catch (e) { $("settings-msg").textContent = "Error: " + e.message; }
    };
    const del = el("button", { className: "ghost small", textContent: "Delete" });
    del.onclick = async () => {
      if (!confirm(`Delete tag "${t.name}"? It will be removed from ${t.count} documents.`)) return;
      await api(`/api/tags/${t.id}`, { method: "DELETE" });
      await refreshAll();
      renderTagAdmin();
    };
    box.append(el("div", { className: "tag-item" }, color, name,
                 el("span", { className: "badge", textContent: String(t.count) }), save, del));
  }
  if (!box.children.length) box.append(el("span", { className: "badge", textContent: "No custom tags yet" }));
}

function fillSettingsForm() {
  const s = state.settings;
  $("set-auto").checked = !!s["scan.auto_daily"];
  $("set-logic").value = s["tags.filter_logic"];
  $("set-ext").value = s["scan.extensions"].join(", ");
  $("set-pdf").value = s["viewer.pdf_path"];
  $("set-tess").value = s["ocr.tesseract_path"];
  $("set-langs").value = s["ocr.languages"].join(", ");
  $("set-ocr-enabled").checked = !!s["ocr.enabled"];
  $("set-ocr-auto").checked = !!s["ocr.auto_after_scan"];
  $("set-ocr-autoext").value = s["ocr.auto_extensions"].join(", ");
  $("set-ocr-dl").checked = !!s["ocr.download_placeholders"];
  $("set-ocr-dpi").value = s["ocr.dpi"];
  $("set-ocr-pages").value = s["ocr.max_pages"];
  $("set-ocr-temp").value = s["ocr.temp_dir"];
  $("set-backup-local").value = s["backup.local_dir"];
  $("set-backup-gdrive").value = s["backup.gdrive_folder"];
  $("set-retention").value = s["backup.retention"];
  $("set-backup-auto").checked = !!s["backup.auto_after_scan"];
  $("backup-msg").textContent = s["backup.last"] ? "Last backup: " + s["backup.last"] : "No backup yet";
  $("set-theme").value = s["ui.theme"];
  $("set-fileyear-color").value = s["tags.fileyear_color"];
  $("set-docyear-color").value = s["tags.docyear_color"];
  $("set-location-color").value = s["tags.location_color"];
  $("roots-list").replaceChildren();
  s["location.roots"].forEach((r) => addRootRow(r.label, r.path));
}

function collectSettings() {
  const exts = splitList($("set-ext").value).map((e) => (e.startsWith(".") ? e : "." + e).toLowerCase());
  return {
    "scan.auto_daily": $("set-auto").checked,
    "tags.filter_logic": $("set-logic").value,
    "scan.extensions": exts,
    "location.roots": readRoots(),
    "viewer.pdf_path": $("set-pdf").value.trim(),
    "ocr.tesseract_path": $("set-tess").value.trim(),
    "ocr.languages": splitList($("set-langs").value),
    "ocr.enabled": $("set-ocr-enabled").checked,
    "ocr.auto_after_scan": $("set-ocr-auto").checked,
    "ocr.auto_extensions": splitList($("set-ocr-autoext").value).map((e) => (e.startsWith(".") ? e : "." + e).toLowerCase()),
    "ocr.download_placeholders": $("set-ocr-dl").checked,
    "ocr.dpi": parseInt($("set-ocr-dpi").value, 10) || 300,
    "ocr.max_pages": Math.max(1, parseInt($("set-ocr-pages").value, 10) || 200),
    "ocr.temp_dir": $("set-ocr-temp").value.trim(),
    "backup.local_dir": $("set-backup-local").value.trim(),
    "backup.gdrive_folder": $("set-backup-gdrive").value.trim(),
    "backup.retention": Math.max(1, parseInt($("set-retention").value, 10) || 7),
    "backup.auto_after_scan": $("set-backup-auto").checked,
    "ui.theme": $("set-theme").value,
    "tags.fileyear_color": $("set-fileyear-color").value,
    "tags.docyear_color": $("set-docyear-color").value,
    "tags.location_color": $("set-location-color").value,
  };
}
