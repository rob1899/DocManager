"use strict";
// Core: shared state, helpers, data loading and scan polling. Loaded first.
const $ = (id) => document.getElementById(id);
const MARK_START = "\u0001", MARK_END = "\u0002";
const PAGE = 100;

const state = {
  tab: "all", q: "", tagIds: new Set(), logic: "and", sort: "relevance", desc: true,
  since: 7, items: [], total: 0, selected: new Set(), lastClicked: null,
  tags: [], settings: {}, expanded: new Set(), tagQuery: "",
};

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts, body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const detail = (await res.json()).detail;
      msg = typeof detail === "string" ? detail : JSON.stringify(detail);
    } catch (_) { /* keep statusText */ }
    throw new Error(msg);
  }
  return res.json();
}

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  for (const c of children) e.append(c);
  return e;
}

// Text color (white or near-black) with the better WCAG contrast against a #rrggbb background.
function textOn(hex) {
  const lin = (i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  const lum = 0.2126 * lin(1) + 0.7152 * lin(3) + 0.0722 * lin(5);
  const DARK_LUM = 0.01;  // luminance of #111827
  return (1.05 / (lum + 0.05) >= (lum + 0.05) / (DARK_LUM + 0.05)) ? "#ffffff" : "#111827";
}

// Short text shown on a chip; the full name stays available as tooltip.
//   fileyear:2024 / docyear:2024      -> 2024
//   OD:Ramiere 7:Rechnungen:2024      -> OD…2024   (root label + last folder, only if > 2 levels)
function shortTagName(tag) {
  const parts = tag.name.split(":");
  if (tag.kind === "fileyear" || tag.kind === "docyear") return parts[parts.length - 1];
  if (tag.kind === "location" && parts.length > 2) return parts[0] + "…" + parts[parts.length - 1];
  return tag.name;
}

function chip(tag, onRemove) {
  const c = el("span", { className: "chip", title: tag.name });
  c.style.background = tag.color;
  c.style.color = textOn(tag.color);
  c.append(shortTagName(tag));
  if (onRemove) {
    c.append(el("span", { className: "x", textContent: "×", title: "Remove from filter",
                          onclick: (e) => { e.stopPropagation(); onRemove(); } }));
  }
  return c;
}

function fmtSize(n) {
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(0) + " KB";
  return (n / 1048576).toFixed(1) + " MB";
}
const fmtDate = (s) => (s ? s.slice(0, 10) : "–");
const setStatus = (msg) => { $("status").textContent = msg; $("status").title = msg; };

// Snippets contain marker characters around matches; build DOM nodes, never innerHTML.
function snippetNode(text) {
  const box = el("div", { className: "snippet" });
  let inMark = false;
  for (const part of text.split(/([\u0001\u0002])/)) {
    if (part === MARK_START) inMark = true;
    else if (part === MARK_END) inMark = false;
    else if (part) box.append(inMark ? el("mark", { textContent: part }) : document.createTextNode(part));
  }
  return box;
}

let loadSeq = 0;
// keep=true: silent refresh for live updates; reloads everything shown so far (incl. "Load more" pages).
async function loadDocuments(append = false, keep = false) {
  const seq = ++loadSeq;
  const p = new URLSearchParams({ q: state.q, logic: state.logic,
                                  limit: keep ? Math.max(PAGE, state.items.length) : PAGE,
                                  offset: append ? state.items.length : 0,
                                  sort: state.sort, desc: state.desc });
  if (state.tagIds.size) p.set("tag_ids", [...state.tagIds].join(","));
  if (state.tab === "deleted") p.set("status", "deleted");
  if (state.tab === "recent") {
    p.set("since_days", state.since);
    if (state.sort === "relevance" && !state.q) p.set("sort", "first_seen");
  }
  try {
    const data = await api("/api/documents?" + p);
    if (seq !== loadSeq) return; // a newer request superseded this one
    state.items = append ? state.items.concat(data.items) : data.items;
    state.total = data.total;
    renderList();
  } catch (e) { setStatus("Error: " + e.message); }
}

async function loadTags() {
  state.tags = await api("/api/tags");
  for (const id of [...state.tagIds]) if (!state.tags.some((t) => t.id === id)) state.tagIds.delete(id);
  renderTagTree();
  renderTagOptions();
}

const refreshAll = () => Promise.all([loadTags(), loadDocuments()]);

function describeScan(results) {
  return Object.entries(results || {}).map(([n, r]) => r.error ? `${n}: ${r.error}`
    : `${n.split(/[\\/]/).pop()}: ${r.new} new, ${r.moved} moved, ${r.deleted} deleted`).join(" | ");
}

let polling = false;
// initial=true (page load): only report a scan that is running or that the daily auto scan ran.
async function pollScan(initial = false) {
  if (polling) return;
  polling = true;
  $("scan").disabled = true;
  let ticks = 0;
  try {
    for (;;) {
      const s = await api("/api/scan/status");
      if (initial && !s.running && !(s.trigger === "auto" && s.finished_at)) break;
      initial = false;
      if (!s.running) {
        setStatus(s.error ? "Scan failed: " + s.error
                          : (s.trigger === "auto" ? "Daily scan done: " : "Scan done: ") +
                            (describeScan(s.results) || "no scan folders configured (see Settings)"));
        await refreshAll();
        break;
      }
      setStatus(`${s.trigger === "auto" ? "Daily scan" : "Scan"} running… (new files appear as they are indexed)`);
      await new Promise((r) => setTimeout(r, 1000));
      if (++ticks % 3 === 0) await Promise.all([loadTags(), loadDocuments(false, true)]);  // live update
    }
  } catch (e) { setStatus("Error: " + e.message); }
  polling = false;
  $("scan").disabled = false;
}
