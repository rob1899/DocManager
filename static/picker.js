"use strict";
// Folder picker: browses the folders of the machine running the server (via /api/fs/list),
// lets you tick several folders (the selection survives navigation) and adds them as scan folders.

const picker = { path: "", parent: null, selected: new Set() };

// Returns true if the folder could be listed; on failure the current folder stays shown.
async function pickerLoad(path) {
  $("pick-msg").textContent = "";
  let r;
  try {
    r = await api("/api/fs/list?path=" + encodeURIComponent(path));
  } catch (e) {
    $("pick-msg").textContent = "Error: " + e.message;
    $("pick-path").value = picker.path;
    return false;
  }
  picker.path = r.path;
  picker.parent = r.parent;
  $("pick-path").value = r.path;
  $("pick-up").disabled = r.parent === null;
  const box = $("pick-list");
  box.replaceChildren();
  if (!r.dirs.length) box.append(el("span", { className: "badge", textContent: "No sub-folders" }));
  for (const d of r.dirs) {
    const cb = el("input", { type: "checkbox", checked: picker.selected.has(d.path) });
    cb.onchange = () => {
      if (cb.checked) picker.selected.add(d.path); else picker.selected.delete(d.path);
      pickerCount();
    };
    const name = el("a", { className: "pick-name", textContent: d.name, title: "Open folder", href: "#" });
    name.onclick = (ev) => { ev.preventDefault(); pickerLoad(d.path); };
    box.append(el("div", { className: "pick-item" }, cb, name));
  }
  pickerCount();
  return true;
}

function pickerCount() {
  const n = picker.selected.size;
  $("pick-count").textContent = n ? `${n} folder${n === 1 ? "" : "s"} selected` : "";
  $("pick-add").disabled = n === 0;
}

$("src-browse").onclick = async () => {
  picker.selected.clear();
  picker.path = "";
  $("picker").showModal();
  const typed = $("src-root").value.trim();
  if (!typed || !(await pickerLoad(typed))) await pickerLoad("");  // invalid path: show the drives
};
$("pick-up").onclick = () => pickerLoad(picker.parent || "");
$("pick-path").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); pickerLoad($("pick-path").value.trim()); } };
$("pick-clear").onclick = () => {
  picker.selected.clear();
  for (const cb of $("pick-list").querySelectorAll("input")) cb.checked = false;
  pickerCount();
};
$("pick-cancel").onclick = () => $("picker").close();
$("pick-add").onclick = async () => {
  try {
    const r = await api("/api/sources/bulk", { method: "POST", body: { roots: [...picker.selected] } });
    $("picker").close();
    const skipped = r.skipped.length ? `, ${r.skipped.length} skipped (${r.skipped[0].reason.toLowerCase()})` : "";
    $("settings-msg").textContent = `${r.added.length} folder(s) added${skipped}. They are ticked below: use 'Scan selected only'.`;
    await renderSources(new Set(r.added.map((a) => a.id)));
  } catch (e) { $("pick-msg").textContent = "Error: " + e.message; }
};
