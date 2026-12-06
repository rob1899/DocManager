"use strict";
// Settings dialog events and application start-up.

$("open-settings").onclick = async () => {
  state.settings = await api("/api/settings");
  fillSettingsForm();
  renderTagAdmin();
  await renderSources();
  $("settings-msg").textContent = "";
  $("tess-result").textContent = "";
  $("settings").showModal();
};

$("root-add").onclick = () => addRootRow();

// Saves the form first so the backup uses the folders currently typed in.
$("backup-now").onclick = async () => {
  $("backup-now").disabled = true;
  $("backup-msg").textContent = "Backing up…";
  try {
    state.settings = await api("/api/settings", { method: "PUT", body: collectSettings() });
    const r = await api("/api/backup/run", { method: "POST" });
    state.settings = await api("/api/settings");
    $("backup-msg").textContent = `Done: ${r.files.length} cop${r.files.length === 1 ? "y" : "ies"} written` +
      (r.errors.length ? " - " + r.errors.join("; ") : "");
    $("backup-msg").title = r.files.join("\n");
  } catch (e) { $("backup-msg").textContent = "Error: " + e.message; }
  $("backup-now").disabled = false;
};

$("save-settings").onclick = async () => {
  $("save-settings").disabled = true;
  try {
    state.settings = await api("/api/settings", { method: "PUT", body: collectSettings() });
    applyTheme(state.settings["ui.theme"]);
    fillSettingsForm();
    await refreshAll();  // location labels / colors may have changed
    $("settings-msg").textContent = "Saved";
  } catch (e) { $("settings-msg").textContent = "Error: " + e.message; }
  $("save-settings").disabled = false;
};

$("src-add").onclick = async () => {
  try {
    const root = $("src-root").value.trim();
    await api("/api/sources", { method: "POST", body: { name: $("src-name").value.trim() || root, root } });
    $("src-name").value = "";
    $("src-root").value = "";
    $("settings-msg").textContent = "Folder added - run 'Scan now' to index it";
    await renderSources();
  } catch (e) { $("settings-msg").textContent = "Error: " + e.message; }
};

function setAllPicks(on) {
  for (const cb of document.querySelectorAll("#src-list .src-pick")) {
    cb.checked = on;
    if (on) scanPick.add(Number(cb.dataset.id)); else scanPick.delete(Number(cb.dataset.id));
  }
}
$("src-pick-all").onclick = () => setAllPicks(true);
$("src-pick-none").onclick = () => setAllPicks(false);

$("src-scan-sel").onclick = async () => {
  if (!scanPick.size) { $("settings-msg").textContent = "Tick at least one folder first"; return; }
  try {
    const r = await api("/api/scan", { method: "POST", body: { source_ids: [...scanPick] } });
    if (!r.started) { $("settings-msg").textContent = "A scan is already running"; return; }
  } catch (e) { $("settings-msg").textContent = "Error: " + e.message; return; }
  $("settings-msg").textContent = `Scanning ${scanPick.size} folder(s) - progress is shown in the status bar`;
  pollScan();
};

$("new-tag-add").onclick = async () => {
  try {
    await api("/api/tags", { method: "POST", body: { name: $("new-tag-name").value, color: $("new-tag-color").value } });
    $("new-tag-name").value = "";
    $("settings-msg").textContent = "";
    await loadTags();
    renderTagAdmin();
  } catch (e) { $("settings-msg").textContent = "Error: " + e.message; }
};

$("tess-check").onclick = async () => {
  try {
    // Save the typed path first so the check uses what is in the field.
    await api("/api/settings", { method: "PUT", body: {
      "ocr.tesseract_path": $("set-tess").value.trim(), "ocr.languages": splitList($("set-langs").value) } });
    const r = await api("/api/ocr/check");
    $("tess-result").textContent = !r.found ? "Tesseract not found at that path"
      : `${r.version} - languages: ${r.languages.join(", ")}` +
        (r.missing_languages.length ? ` - MISSING: ${r.missing_languages.join(", ")}` : " - all required languages present");
  } catch (e) { $("tess-result").textContent = "Error: " + e.message; }
};

(async function init() {
  try {
    state.settings = await api("/api/settings");
    applyTheme(state.settings["ui.theme"]);
    setLogic(state.settings["tags.filter_logic"] === "or" ? "or" : "and");
    await refreshAll();
    pollScan(true);  // shows the progress / result of the daily auto scan, if there was one
  } catch (e) { setStatus("Error: " + e.message); }
})();
