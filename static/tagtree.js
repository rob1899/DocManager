"use strict";
// Hierarchical tag tree ("a:b:c") in the sidebar with a filter box, plus the tag suggestions.

function buildTree(tags) {
  const root = { children: new Map() };
  for (const t of tags) {
    let node = root, path = "";
    for (const part of t.name.split(":")) {
      path = path ? path + ":" + part : part;
      const key = part.toLowerCase();
      if (!node.children.has(key)) node.children.set(key, { label: part, full: path, tag: null, children: new Map() });
      node = node.children.get(key);
    }
    node.tag = t;
  }
  return root;
}

// Toggle a tag in the filter. A document lives in exactly one folder, so only one hierarchical
// location tag can be active: choosing another one switches instead of adding.
// Any change of the filter also clears the document selection (the list changes underneath it).
function toggleFilterTag(tag) {
  if (state.tagIds.has(tag.id)) {
    state.tagIds.delete(tag.id);
  } else {
    if (tag.kind === "location") {
      for (const t of state.tags) if (t.kind === "location") state.tagIds.delete(t.id);
    }
    state.tagIds.add(tag.id);
  }
  state.selected.clear();
}

function nodeMatches(node, q) {
  if (node.full.toLowerCase().includes(q)) return true;
  for (const c of node.children.values()) if (nodeMatches(c, q)) return true;
  return false;
}

function renderNode(node, depth, q, out) {
  if (q && !nodeMatches(node, q)) return;
  const hasKids = node.children.size > 0;
  const open = q ? true : state.expanded.has(node.full);
  const row = el("div", { className: "node" + (node.tag && state.tagIds.has(node.tag.id) ? " on" : "") +
                                    (node.tag ? "" : " virtual"), title: node.full });
  row.style.paddingLeft = 4 + depth * 14 + "px";
  const caret = el("span", { className: "caret", textContent: hasKids ? (open ? "▾" : "▸") : "" });
  caret.onclick = (e) => {
    e.stopPropagation();
    if (!hasKids) return;
    state.expanded.has(node.full) ? state.expanded.delete(node.full) : state.expanded.add(node.full);
    renderTagTree();
  };
  row.append(caret);
  if (node.tag) {
    const dot = el("span", { className: "dot" });
    dot.style.background = node.tag.color;
    row.append(dot);
  }
  row.append(el("span", { className: "label", textContent: node.label }));
  if (node.tag) row.append(el("span", { className: "cnt", textContent: node.tag.count }));
  row.onclick = () => {
    if (!node.tag) {  // grouping node such as "fileyear": opens/closes the sub-tags
      state.expanded.has(node.full) ? state.expanded.delete(node.full) : state.expanded.add(node.full);
      renderTagTree();
      return;
    }
    toggleFilterTag(node.tag);
    if (hasKids) state.expanded.add(node.full);  // selecting a parent reveals its sub-tags
    renderTagTree();
    loadDocuments();
  };
  out.append(row);
  if (hasKids && open) {
    const kids = [...node.children.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
    if (node.full.startsWith("fileyear") || node.full.startsWith("docyear")) kids.reverse(); // newest year first
    for (const c of kids) renderNode(c, depth + 1, q, out);
  }
}

function renderTagTree() {
  const q = state.tagQuery.trim().toLowerCase();
  const sel = $("tag-selected");
  sel.replaceChildren(...state.tags.filter((t) => state.tagIds.has(t.id)).map((t) =>
    chip(t, () => { state.tagIds.delete(t.id); state.selected.clear(); renderTagTree(); loadDocuments(); })));
  const box = $("tag-tree");
  box.replaceChildren();
  if (!state.tags.length) box.append(el("span", { className: "badge", textContent: "No tags yet" }));
  const top = [...buildTree(state.tags).children.values()].sort((a, b) => {
    const rank = (n) => (n.full === "fileyear" || n.full === "docyear" ? 1 : 0); // user tags first
    return rank(a) - rank(b) || a.label.localeCompare(b.label);
  });
  for (const n of top) renderNode(n, 0, q, box);
  if (q && !box.children.length) box.append(el("span", { className: "badge", textContent: "No matching tags" }));
}

function renderTagOptions() {
  $("tag-options").replaceChildren(...state.tags.filter((t) => t.kind === "user")
    .map((t) => el("option", { value: t.name })));
}

$("tag-search").oninput = (e) => { state.tagQuery = e.target.value; renderTagTree(); };
