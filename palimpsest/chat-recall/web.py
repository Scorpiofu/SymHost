#!/usr/bin/env python3
"""Zero-dependency local web viewer for chat-recall (stdlib HTTP + SQLite FTS5)."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import recall

PRIMARY_SOURCES = (
    "grok_build",
    "codex",
    "claude_code",
    "antigravity",
    "memory_md",
)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_SEARCH_LIMIT = 100
MAX_CONVERSATION_LIMIT = 500
DEFAULT_SEARCH_LIMIT = 40
DEFAULT_CONVERSATION_LIMIT = 200

DASHBOARD_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><rect width='16' height='16' rx='4' fill='%230071e3'/></svg>">
<title>Chat Recall · 本地记忆检索</title>
<style>
:root {
  --bg: #f5f5f7;
  --card: #ffffff;
  --ink: #1d1d1f;
  --secondary: #424245;
  --muted: #6e6e73;
  --subtle: #86868b;
  --line: #e5e5ea;
  --blue: #0071e3;
  --blue-soft: rgba(0, 113, 227, 0.10);
  --user-bg: #eef5ff;
  --assistant-bg: #f7f7f8;
  --hit: #fff4cc;
  --pass: #248a3d;
  --pass-bg: rgba(36, 138, 61, 0.09);
  --danger: #d70015;
  --radius: 18px;
  --shadow: 0 2px 14px rgba(0, 0, 0, 0.035), 0 0 1px rgba(0, 0, 0, 0.06);
  --font: "Source Han Sans SC", "思源黑体", "Noto Sans CJK SC", "PingFang SC", -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body {
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font);
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
  min-height: 100%;
}
button, input, select { font-family: inherit; }
.tnum { font-variant-numeric: tabular-nums; font-feature-settings: "tnum" 1; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 30;
  background: rgba(245, 245, 247, 0.86);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}
.topbar-inner {
  max-width: 1280px;
  margin: 0 auto;
  padding: 14px 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.brand { display: flex; align-items: center; gap: 12px; }
.brand-mark {
  width: 10px;
  height: 22px;
  border-radius: 3px;
  background: linear-gradient(180deg, #d97757 0%, #0071e3 52%, #1d1d1f 100%);
}
.brand-title { font-size: 18px; font-weight: 700; letter-spacing: -0.01em; }
.brand-sub { font-size: 12px; color: var(--muted); margin-top: 1px; }
.local-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--pass);
  background: var(--pass-bg);
  padding: 4px 10px;
  border-radius: 980px;
}
.local-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--pass); }
.primary-btn {
  border: 0;
  background: var(--blue);
  color: #ffffff;
  font-size: 13px;
  font-weight: 600;
  padding: 8px 16px;
  border-radius: 980px;
  cursor: pointer;
  white-space: nowrap;
}
.primary-btn:hover { opacity: 0.9; }
.primary-btn:disabled { opacity: 0.55; cursor: wait; }
.ghost-btn {
  border: 1px solid rgba(0, 0, 0, 0.10);
  background: var(--card);
  color: var(--ink);
  font-size: 13px;
  font-weight: 600;
  padding: 7px 12px;
  border-radius: 10px;
  cursor: pointer;
}
.container { max-width: 1280px; margin: 0 auto; padding: 22px 24px 40px; }
.stats {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.stat-card {
  background: var(--card);
  border-radius: 16px;
  padding: 14px 14px 12px;
  box-shadow: var(--shadow);
  min-width: 0;
}
.stat-label { font-size: 12px; font-weight: 600; color: var(--muted); }
.stat-value {
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.03em;
  margin-top: 6px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.stat-sub { font-size: 11px; color: var(--subtle); margin-top: 4px; }
.toolbar {
  background: var(--card);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 14px;
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) repeat(3, minmax(120px, 0.5fr));
  gap: 10px;
  margin-bottom: 16px;
}
.search-input, .filter-select {
  width: 100%;
  border: 1px solid var(--line);
  background: #fbfbfd;
  color: var(--ink);
  border-radius: 12px;
  padding: 10px 12px;
  font-size: 14px;
  outline: none;
}
.search-input:focus, .filter-select:focus {
  border-color: rgba(0, 113, 227, 0.45);
  box-shadow: 0 0 0 4px var(--blue-soft);
  background: #fff;
}
.workspace {
  display: grid;
  grid-template-columns: minmax(280px, 0.92fr) minmax(0, 1.28fr);
  gap: 16px;
  min-height: 62vh;
}
.pane {
  background: var(--card);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  min-height: 62vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.pane-head {
  padding: 16px 18px 12px;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.pane-title { font-size: 15px; font-weight: 700; }
.pane-meta { font-size: 12px; color: var(--muted); }
.list, .detail-body { overflow: auto; flex: 1; }
.conv-item, .hit-item {
  width: 100%;
  text-align: left;
  border: 0;
  background: transparent;
  padding: 13px 18px;
  cursor: pointer;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}
.conv-item:hover, .hit-item:hover { background: #f7f8fa; }
.conv-item.active, .hit-item.active { background: var(--blue-soft); }
.item-top {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: baseline;
}
.item-title {
  font-size: 14px;
  font-weight: 650;
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.item-time { font-size: 11px; color: var(--subtle); white-space: nowrap; }
.item-meta, .item-snippet {
  font-size: 12px;
  color: var(--muted);
  margin-top: 5px;
  line-height: 1.45;
}
.item-snippet { color: var(--secondary); }
.badge {
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 650;
  color: var(--blue);
  background: var(--blue-soft);
  border-radius: 980px;
  padding: 2px 8px;
  margin-right: 6px;
}
.detail-empty, .list-empty {
  padding: 48px 24px;
  text-align: center;
  color: var(--muted);
  font-size: 14px;
  line-height: 1.6;
}
.detail-head-main { min-width: 0; }
.detail-title {
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.35;
}
.detail-meta { margin-top: 6px; font-size: 12px; color: var(--muted); }
.msg {
  margin: 14px 18px;
  padding: 12px 14px;
  border-radius: 14px;
  background: var(--assistant-bg);
}
.msg.user { background: var(--user-bg); }
.msg.hit { outline: 2px solid #f5c518; background: var(--hit); }
.msg-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 8px;
}
.msg-role { font-weight: 700; color: var(--secondary); }
.msg.user .msg-role { color: var(--blue); }
.msg-body {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 14px;
  line-height: 1.65;
  color: var(--ink);
}
.msg-body mark {
  background: #ffe08a;
  color: inherit;
  padding: 0 1px;
  border-radius: 3px;
}
.toast {
  position: fixed;
  right: 20px;
  bottom: 20px;
  background: var(--ink);
  color: #fff;
  padding: 10px 14px;
  border-radius: 12px;
  font-size: 13px;
  display: none;
  z-index: 50;
}
.toast.show { display: block; }
.back-btn { display: none; }
@media (max-width: 1060px) {
  .stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .toolbar { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 860px) {
  .topbar-inner { flex-wrap: nowrap; padding: 10px 14px; }
  .brand-sub { display: none; }
  .brand-title { font-size: 16px; }
  .container { padding: 12px 14px 24px; }
  .stats {
    display: flex;
    overflow-x: auto;
    gap: 8px;
    padding-bottom: 2px;
    margin-bottom: 12px;
    -webkit-overflow-scrolling: touch;
  }
  .stat-card {
    min-width: 104px;
    padding: 10px 12px;
    border-radius: 14px;
    flex: 0 0 auto;
  }
  .stat-value { font-size: 20px; margin-top: 4px; }
  .toolbar { grid-template-columns: 1fr 1fr; padding: 10px; gap: 8px; }
  .search-input { grid-column: 1 / -1; }
  .workspace { grid-template-columns: 1fr; min-height: 52vh; }
  .pane { min-height: 52vh; }
  .workspace.show-detail .list-pane { display: none; }
  .workspace:not(.show-detail) .detail-pane { display: none; }
  body.detail-open .stats,
  body.detail-open .toolbar { display: none; }
  .back-btn { display: inline-flex; margin-bottom: 8px; }
}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true"></div>
      <div>
        <div class="brand-title">Chat Recall</div>
        <div class="brand-sub">本地 SQLite FTS5 记忆浏览器</div>
      </div>
      <span class="local-pill"><span class="local-dot"></span>仅本机</span>
    </div>
    <button class="primary-btn" id="btn-sync" type="button">立即同步 (Sync)</button>
  </div>
</header>
<main class="container">
  <section class="stats" id="stats"></section>
  <section class="toolbar">
    <input class="search-input" id="q" type="search" placeholder="即时全文检索，支持中文 / English / 空格多词" autocomplete="off">
    <select class="filter-select" id="source">
      <option value="all">全部来源</option>
      <option value="grok_build">grok_build</option>
      <option value="codex">codex</option>
      <option value="claude_code">claude_code</option>
      <option value="antigravity">antigravity</option>
      <option value="memory_md">memory_md</option>
    </select>
    <select class="filter-select" id="role">
      <option value="all">全部角色</option>
      <option value="user">user</option>
      <option value="assistant">assistant</option>
    </select>
    <select class="filter-select" id="workspace">
      <option value="all">全部工作区</option>
    </select>
  </section>
  <section class="workspace" id="workspace-layout">
    <div class="pane list-pane">
      <div class="pane-head">
        <div class="pane-title" id="list-title">会话</div>
        <div class="pane-meta tnum" id="list-meta">按最近时间排序</div>
      </div>
      <div class="list" id="list"></div>
    </div>
    <div class="pane detail-pane">
      <div class="pane-head">
        <div class="detail-head-main">
          <button class="ghost-btn back-btn" id="btn-back" type="button">返回列表</button>
          <div class="detail-title" id="detail-title">选择一条会话</div>
          <div class="detail-meta" id="detail-meta">从左侧打开对话，或先检索再跳到命中消息。</div>
        </div>
      </div>
      <div class="detail-body" id="detail"></div>
    </div>
  </section>
</main>
<div class="toast" id="toast"></div>
<script>
const SOURCE_LABELS = {
  grok_build: "Grok Build",
  codex: "Codex",
  claude_code: "Claude Code",
  antigravity: "Antigravity",
  memory_md: "Markdown 记忆",
  metabot: "MetaBot",
  claude_export: "Claude 导出",
  palimpsest: "留白"
};
const state = {
  stats: null,
  conversations: [],
  hits: [],
  selectedId: "",
  highlightId: null,
  query: "",
  source: "all",
  role: "all",
  workspace: "all",
  searchTimer: 0,
  searchSeq: 0
};

function $(id) { return document.getElementById(id); }
function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
function sourceLabel(source) {
  return SOURCE_LABELS[source] || source || "未知来源";
}
function highlightHtml(text, terms) {
  const raw = String(text == null ? "" : text);
  const needles = (terms || []).map(t => String(t || "")).filter(Boolean)
    .sort((a, b) => b.length - a.length);
  if (!needles.length) return escapeHtml(raw);
  const lower = raw.toLowerCase();
  const marks = new Array(raw.length).fill(false);
  needles.forEach(term => {
    const needle = term.toLowerCase();
    let from = 0;
    while (from < lower.length) {
      const idx = lower.indexOf(needle, from);
      if (idx === -1) break;
      for (let i = 0; i < needle.length; i++) marks[idx + i] = true;
      from = idx + Math.max(needle.length, 1);
    }
  });
  let html = "";
  let i = 0;
  while (i < raw.length) {
    const on = marks[i];
    let j = i + 1;
    while (j < raw.length && marks[j] === on) j++;
    const chunk = escapeHtml(raw.slice(i, j));
    html += on ? "<mark>" + chunk + "</mark>" : chunk;
    i = j;
  }
  return html;
}
function queryTerms(query) {
  return String(query || "").trim().split(/\s+/).filter(Boolean);
}
function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), 2400);
}
async function api(path, options) {
  const opts = Object.assign({ headers: {} }, options || {});
  opts.headers = Object.assign({ "Accept": "application/json" }, opts.headers || {});
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({ ok: false, error: "响应不是 JSON" }));
  if (!res.ok) {
    const err = new Error(data.error || ("HTTP " + res.status));
    err.status = res.status;
    err.payload = data;
    throw err;
  }
  return data;
}
function currentFilters() {
  const params = new URLSearchParams();
  if (state.source !== "all") params.set("source", state.source);
  if (state.role !== "all") params.set("role", state.role);
  if (state.workspace !== "all") params.set("workspace", state.workspace);
  return params;
}
function renderStats(stats) {
  const bySource = {};
  (stats.sources || []).forEach(item => { bySource[item.source] = item; });
  const cards = [
    { label: "消息", value: stats.total_messages || 0, sub: (stats.db_size_mb || 0) + " MB" },
    { label: "会话", value: stats.total_conversations || 0, sub: "跨来源合计" }
  ];
  ["grok_build", "codex", "claude_code", "antigravity", "memory_md"].forEach(source => {
    const item = bySource[source] || { messages: 0, conversations: 0 };
    cards.push({
      label: source,
      value: item.messages || 0,
      sub: (item.conversations || 0) + " 个会话"
    });
  });
  $("stats").innerHTML = cards.map(card => (
    '<article class="stat-card">' +
      '<div class="stat-label">' + escapeHtml(card.label) + "</div>" +
      '<div class="stat-value tnum">' + escapeHtml(card.value) + "</div>" +
      '<div class="stat-sub">' + escapeHtml(card.sub) + "</div>" +
    "</article>"
  )).join("");
  const select = $("workspace");
  const current = state.workspace;
  const options = ['<option value="all">全部工作区</option>'].concat(
    (stats.workspaces || []).map(name =>
      '<option value="' + escapeHtml(name) + '">' + escapeHtml(name) + "</option>"
    )
  );
  select.innerHTML = options.join("");
  select.value = (stats.workspaces || []).includes(current) ? current : "all";
  state.workspace = select.value;
}
function renderList() {
  const list = $("list");
  const searching = Boolean(state.query.trim());
  $("list-title").textContent = searching ? "检索命中" : "会话";
  $("list-meta").textContent = searching
    ? (state.hits.length + " 条 · " + ((state.lastElapsed != null) ? state.lastElapsed + " ms" : ""))
    : (state.conversations.length + " 个 · 按最近时间排序");
  if (searching) {
    if (!state.hits.length) {
      list.innerHTML = '<div class="list-empty">没有命中。换个关键词，或先点「立即同步」。</div>';
      return;
    }
    list.innerHTML = state.hits.map(hit => (
      '<button class="hit-item' + (hit.conversation_id === state.selectedId ? " active" : "") +
        '" type="button" data-conv="' + escapeHtml(hit.conversation_id) +
        '" data-msg="' + escapeHtml(hit.id) + '">' +
        '<div class="item-top"><div class="item-title">' + escapeHtml(hit.title || hit.conv_id) + "</div>" +
        '<div class="item-time tnum">' + escapeHtml(hit.created_at || "") + "</div></div>" +
        '<div class="item-meta"><span class="badge">' + escapeHtml(hit.source) + "</span>" +
        escapeHtml(hit.role) + (hit.workspace ? " · " + escapeHtml(hit.workspace) : "") + "</div>" +
        '<div class="item-snippet">' + highlightHtml(hit.snippet || "", queryTerms(state.query)) + "</div>" +
      "</button>"
    )).join("");
    return;
  }
  if (!state.conversations.length) {
    list.innerHTML = '<div class="list-empty">还没有会话。点右上角「立即同步」扫描本机对话。</div>';
    return;
  }
  list.innerHTML = state.conversations.map(conv => (
    '<button class="conv-item' + (conv.id === state.selectedId ? " active" : "") +
      '" type="button" data-conv="' + escapeHtml(conv.id) + '">' +
      '<div class="item-top"><div class="item-title">' + escapeHtml(conv.title || conv.conv_id) + "</div>" +
      '<div class="item-time tnum">' + escapeHtml(conv.last_at || "") + "</div></div>" +
      '<div class="item-meta"><span class="badge">' + escapeHtml(conv.source) + "</span>" +
      escapeHtml(conv.message_count) + " 条" +
      (conv.workspace ? " · " + escapeHtml(conv.workspace) : "") + "</div>" +
      '<div class="item-snippet">' + escapeHtml(conv.preview || "") + "</div>" +
    "</button>"
  )).join("");
}
function renderDetail(payload) {
  const detail = $("detail");
  if (!payload) {
    $("detail-title").textContent = "选择一条会话";
    $("detail-meta").textContent = "从左侧打开对话，或先检索再跳到命中消息。";
    detail.innerHTML = '<div class="detail-empty">右侧会按时间顺序展示用户与助手原话。</div>';
    return;
  }
  $("detail-title").textContent = payload.title || payload.conv_id;
  $("detail-meta").textContent = [
    payload.source,
    payload.workspace || "",
    payload.conv_id,
    (payload.messages || []).length + " 条消息"
  ].filter(Boolean).join(" · ");
  const terms = queryTerms(state.query);
  detail.innerHTML = (payload.messages || []).map(msg => {
    const roleClass = msg.role === "user" ? "user" : "assistant";
    const hitClass = state.highlightId && Number(msg.id) === Number(state.highlightId) ? " hit" : "";
    return (
      '<article class="msg ' + roleClass + hitClass + '" id="msg-' + escapeHtml(msg.id) + '">' +
        '<div class="msg-head"><span class="msg-role">' + escapeHtml(msg.role) + "</span>" +
        '<span class="tnum">' + escapeHtml(msg.created_at || "") + " · step " + escapeHtml(msg.step_index) + "</span></div>" +
        '<div class="msg-body">' + highlightHtml(msg.content || "", terms) + "</div>" +
      "</article>"
    );
  }).join("") || '<div class="detail-empty">这条会话没有可展示的消息。</div>';
  if (state.highlightId) {
    const target = document.getElementById("msg-" + state.highlightId);
    if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
  }
}
async function loadStats() {
  const stats = await api("/api/stats");
  state.stats = stats;
  renderStats(stats);
}
async function loadConversations() {
  const params = currentFilters();
  params.set("limit", "200");
  const data = await api("/api/conversations?" + params.toString());
  state.conversations = data.conversations || [];
  if (!state.query.trim()) renderList();
}
async function runSearch() {
  const q = state.query.trim();
  if (!q) {
    state.hits = [];
    await loadConversations();
    renderList();
    return;
  }
  const seq = ++state.searchSeq;
  const params = currentFilters();
  params.set("q", q);
  params.set("limit", "40");
  const data = await api("/api/search?" + params.toString());
  if (seq !== state.searchSeq) return;
  state.hits = data.results || [];
  state.lastElapsed = data.elapsed_ms;
  renderList();
}
async function openConversation(conversationId, messageId) {
  state.selectedId = conversationId;
  state.highlightId = messageId || null;
  $("workspace-layout").classList.add("show-detail");
  document.body.classList.add("detail-open");
  renderList();
  const data = await api("/api/conversations/" + encodeURIComponent(conversationId));
  renderDetail(data);
}
async function refreshAll() {
  await loadStats();
  if (state.query.trim()) await runSearch();
  else await loadConversations();
  if (state.selectedId) {
    try { await openConversation(state.selectedId, state.highlightId); }
    catch (err) { renderDetail(null); }
  } else {
    renderDetail(null);
  }
}
$("list").addEventListener("click", event => {
  const btn = event.target.closest("[data-conv]");
  if (!btn) return;
  openConversation(btn.getAttribute("data-conv"), btn.getAttribute("data-msg"));
});
$("btn-back").addEventListener("click", () => {
  $("workspace-layout").classList.remove("show-detail");
  document.body.classList.remove("detail-open");
});
$("q").addEventListener("input", () => {
  state.query = $("q").value;
  clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(() => { runSearch().catch(err => toast(err.message)); }, 140);
});
["source", "role", "workspace"].forEach(id => {
  $(id).addEventListener("change", () => {
    state.source = $("source").value;
    state.role = $("role").value;
    state.workspace = $("workspace").value;
    refreshAll().catch(err => toast(err.message));
  });
});
$("btn-sync").addEventListener("click", async () => {
  const btn = $("btn-sync");
  btn.disabled = true;
  btn.textContent = "同步中…";
  try {
    const data = await api("/api/sync", {
      method: "POST",
      headers: { "X-Recall-Request": "1", "Content-Type": "application/json" },
      body: "{}"
    });
    toast("同步完成 · " + (data.total_messages || 0) + " 条消息");
    await refreshAll();
  } catch (err) {
    toast(err.message || "同步失败");
  } finally {
    btn.disabled = false;
    btn.textContent = "立即同步 (Sync)";
  }
});
document.addEventListener("keydown", event => {
  if (event.key === "/" && document.activeElement !== $("q")) {
    event.preventDefault();
    $("q").focus();
  }
});
refreshAll().catch(err => toast(err.message || "加载失败"));
</script>
</body>
</html>
"""


def _ensure_db(db_path: str) -> None:
    if not os.path.exists(db_path):
        conn = recall.init_db(db_path)
        conn.close()


def _open_ro(db_path: str) -> sqlite3.Connection:
    _ensure_db(db_path)
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10.0)


def _hostname_from_host_header(value: str) -> str:
    host = (value or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end != -1 else host.strip("[]")
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def _is_local_hostname(name: str) -> bool:
    return (name or "").strip().lower().strip("[]") in LOCAL_HOSTS


def collect_stats(db_path: str) -> dict[str, Any]:
    conn = _open_ro(db_path)
    try:
        by_source = conn.execute(
            """
            SELECT source, count(*), count(DISTINCT conv_id), min(NULLIF(created_at, '')), max(created_at)
            FROM messages GROUP BY source ORDER BY count(*) DESC
            """
        ).fetchall()
        total_messages = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        total_conversations = conn.execute(
            "SELECT count(DISTINCT source || ':' || conv_id) FROM messages"
        ).fetchone()[0]
        titles = [row[0] for row in conn.execute("SELECT DISTINCT title FROM messages").fetchall()]
    finally:
        conn.close()
    try:
        db_mb = round(os.path.getsize(db_path) / (1024 * 1024), 2) if os.path.exists(db_path) else 0.0
    except OSError:
        db_mb = 0.0
    workspaces = sorted(
        {recall.workspace_from_title(title) for title in titles if recall.workspace_from_title(title)}
    )
    sources = [
        {
            "source": src,
            "messages": cnt,
            "conversations": convs,
            "min_time": min_t or "",
            "max_time": max_t or "",
        }
        for src, cnt, convs, min_t, max_t in by_source
    ]
    known = {item["source"] for item in sources}
    for src in PRIMARY_SOURCES:
        if src not in known:
            sources.append(
                {
                    "source": src,
                    "messages": 0,
                    "conversations": 0,
                    "min_time": "",
                    "max_time": "",
                }
            )
    return {
        "ok": True,
        "db_path": db_path,
        "db_size_mb": db_mb,
        "total_messages": total_messages,
        "total_conversations": total_conversations,
        "sources": sources,
        "workspaces": workspaces,
    }


def _conversation_filters(
    source: str | None, workspace: str | None, role: str | None
) -> tuple[list[str], list[Any]]:
    where: list[str] = ["1=1"]
    params: list[Any] = []
    if source and source != "all":
        sources = recall._normalize_source_filters(source)
        where.append(f"source IN ({','.join('?' for _ in sources)})")
        params.extend(sources)
    if role and role != "all":
        where.append("role = ?")
        params.append(role)
    if workspace and workspace != "all":
        escaped = recall._like_escape(workspace)
        where.append("(title = ? OR title LIKE ? ESCAPE '\\')")
        params.extend([f"[{workspace}]", f"[{escaped}]%"])
    return where, params


def list_conversations(
    db_path: str,
    source: str | None = None,
    workspace: str | None = None,
    role: str | None = None,
    limit: int = DEFAULT_CONVERSATION_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    limit = max(1, min(int(limit or DEFAULT_CONVERSATION_LIMIT), MAX_CONVERSATION_LIMIT))
    offset = max(0, int(offset or 0))
    where, params = _conversation_filters(source, workspace, role)
    conn = _open_ro(db_path)
    try:
        rows = conn.execute(
            f"""
            SELECT source, conv_id, MAX(title) AS title, COUNT(*) AS message_count,
                   MAX(created_at) AS last_at, MIN(created_at) AS first_at
            FROM messages
            WHERE {' AND '.join(where)}
            GROUP BY source, conv_id
            ORDER BY MAX(created_at) DESC, source ASC, conv_id ASC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        preview_rows = conn.execute(
            """
            SELECT m.source, m.conv_id, m.content
            FROM messages m
            JOIN (
                SELECT source, conv_id, MAX(id) AS max_id
                FROM messages
                GROUP BY source, conv_id
            ) latest ON m.id = latest.max_id
            """
        ).fetchall()
    finally:
        conn.close()
    previews = {(src, cid): content for src, cid, content in preview_rows}
    conversations = []
    for src, cid, title, count, last_at, first_at in rows:
        item_workspace = recall.workspace_from_title(title or "")
        if workspace and workspace != "all" and item_workspace != workspace:
            continue
        preview = previews.get((src, cid), "") or ""
        preview = " ".join(preview.split())
        if len(preview) > 140:
            preview = preview[:140] + "…"
        conversations.append(
            {
                "id": recall.make_conversation_id(src, cid),
                "source": src,
                "conv_id": cid,
                "title": title or "",
                "workspace": item_workspace,
                "message_count": count,
                "last_at": last_at or "",
                "first_at": first_at or "",
                "preview": preview,
            }
        )
    return {"ok": True, "count": len(conversations), "conversations": conversations}


def get_conversation(
    db_path: str, raw_id: str, source: str | None = None
) -> dict[str, Any] | None:
    parsed_source, conv_id = recall.parse_conversation_id(raw_id, source=source)
    conn = _open_ro(db_path)
    try:
        if parsed_source:
            rows = conn.execute(
                """
                SELECT id, source, conv_id, title, role, step_index, created_at, content
                FROM messages
                WHERE source = ? AND conv_id = ?
                ORDER BY step_index ASC, id ASC
                """,
                (parsed_source, conv_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, source, conv_id, title, role, step_index, created_at, content
                FROM messages
                WHERE conv_id = ?
                ORDER BY source ASC, step_index ASC, id ASC
                """,
                (conv_id,),
            ).fetchall()
            sources = {row[1] for row in rows}
            if len(sources) > 1:
                return {
                    "ok": False,
                    "error": "ambiguous_conversation",
                    "sources": sorted(sources),
                }
    finally:
        conn.close()
    if not rows:
        return None
    first = rows[0]
    title = first[3] or ""
    return {
        "ok": True,
        "id": recall.make_conversation_id(first[1], first[2]),
        "source": first[1],
        "conv_id": first[2],
        "title": title,
        "workspace": recall.workspace_from_title(title),
        "messages": [
            {
                "id": mid,
                "source": src,
                "conv_id": cid,
                "title": msg_title,
                "role": role,
                "step_index": step_index,
                "created_at": created_at,
                "content": content,
            }
            for mid, src, cid, msg_title, role, step_index, created_at, content in rows
        ],
    }


def search_web(
    db_path: str,
    query: str,
    source: str | None = None,
    role: str | None = None,
    workspace: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> dict[str, Any]:
    limit = max(1, min(int(limit or DEFAULT_SEARCH_LIMIT), MAX_SEARCH_LIMIT))
    payload = recall.search_index(
        db_path,
        query,
        source=None if not source or source == "all" else source,
        role=None if not role or role == "all" else role,
        workspace=None if not workspace or workspace == "all" else workspace,
        limit=limit,
        recent=True,
        include_memory=True,
    )
    payload["ok"] = payload.get("error") != "empty_query"
    return payload


class RecallWebApp:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._sync_lock = threading.Lock()

    def sync(self) -> dict[str, Any]:
        with self._sync_lock:
            summary = recall.run_sync(self.db_path, force=False, quiet=True)
        stats = collect_stats(self.db_path)
        stats["sync"] = summary
        stats["elapsed_ms"] = summary.get("elapsed_ms")
        return stats


def make_handler(app: RecallWebApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ChatRecallWeb/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'",
            )
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, "application/json; charset=utf-8", body)

        def _reject_nonlocal(self) -> bool:
            host = _hostname_from_host_header(self.headers.get("Host", ""))
            if host and not _is_local_hostname(host):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "localhost_only"})
                return True
            return False

        def _origin_allowed(self) -> bool:
            origin = self.headers.get("Origin")
            if origin:
                parsed = urllib.parse.urlparse(origin)
                if not _is_local_hostname(parsed.hostname or ""):
                    return False
            referer = self.headers.get("Referer")
            if referer:
                parsed = urllib.parse.urlparse(referer)
                if parsed.hostname and not _is_local_hostname(parsed.hostname):
                    return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if self._reject_nonlocal():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, "text/html; charset=utf-8", DASHBOARD_HTML.encode("utf-8"))
                return
            if path == "/favicon.ico":
                self._send(HTTPStatus.NO_CONTENT, "image/x-icon", b"")
                return
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "service": "chat-recall"})
                return
            if path == "/api/stats":
                self._send_json(HTTPStatus.OK, collect_stats(app.db_path))
                return
            if path == "/api/conversations":
                try:
                    limit = int((qs.get("limit") or [str(DEFAULT_CONVERSATION_LIMIT)])[0])
                    offset = int((qs.get("offset") or ["0"])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_limit"})
                    return
                payload = list_conversations(
                    app.db_path,
                    source=(qs.get("source") or [None])[0],
                    workspace=(qs.get("workspace") or [None])[0],
                    role=(qs.get("role") or [None])[0],
                    limit=limit,
                    offset=offset,
                )
                self._send_json(HTTPStatus.OK, payload)
                return
            if path.startswith("/api/conversations/"):
                raw_id = urllib.parse.unquote(path[len("/api/conversations/") :])
                payload = get_conversation(
                    app.db_path, raw_id, source=(qs.get("source") or [None])[0]
                )
                if payload is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})
                    return
                if payload.get("ok") is False:
                    self._send_json(HTTPStatus.CONFLICT, payload)
                    return
                self._send_json(HTTPStatus.OK, payload)
                return
            if path == "/api/search":
                query = (qs.get("q") or qs.get("query") or [""])[0]
                if not str(query).strip():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "empty_query"})
                    return
                try:
                    limit = int((qs.get("limit") or [str(DEFAULT_SEARCH_LIMIT)])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_limit"})
                    return
                payload = search_web(
                    app.db_path,
                    query,
                    source=(qs.get("source") or [None])[0],
                    role=(qs.get("role") or [None])[0],
                    workspace=(qs.get("workspace") or [None])[0],
                    limit=limit,
                )
                self._send_json(HTTPStatus.OK, payload)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if self._reject_nonlocal():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/sync":
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})
                return
            if not self._origin_allowed():
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "origin_forbidden"})
                return
            if self.headers.get("X-Recall-Request") != "1":
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "csrf_header_required"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > 4096:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "too_large"})
                return
            if length:
                self.rfile.read(length)
            try:
                payload = app.sync()
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )
                return
            self._send_json(HTTPStatus.OK, payload)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "cors_disabled"})

    return Handler


def create_http_server(host: str, port: int, app: RecallWebApp) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(app))


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8796) -> None:
    _ensure_db(db_path)
    app = RecallWebApp(db_path)
    server = create_http_server(host, port, app)
    url = f"http://{host}:{port}"
    print(f"Chat Recall Web 已启动: {url}  （数据库: {db_path}）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWeb 浏览器已停止。")
    finally:
        server.server_close()
