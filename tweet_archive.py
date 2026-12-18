#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tweet_archive.py

本文・画像・動画をカレントの archive/ に保存。
メディアは実際にダウンロードして media/ フォルダに置く。
一回実行で取得〜デプロイまで全部やる。

使い方:
  python tweet_archive.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, unquote
from pathlib import Path
from tkinter import simpledialog, ttk
import tkinter as tk

DEFAULT_FOLDER = "未分類"
ROOT = Path.cwd()
URLS_PATH = ROOT / "urls.txt"
CATALOG_PATH = ROOT / "catalog.json"
ARCHIVE = ROOT / "archive"
MEDIA = ARCHIVE / "media"

def extract_id(text: str):
    s = (text or "").strip()
    m = re.search(r"/status/(\d+)", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d+", s):
        return s
    return None

def normalize_url(text: str):
    tid = extract_id(text)
    if not tid:
        return None
    s = text.strip()
    if s.startswith("http"):
        return s.split("?")[0].split("#")[0]
    return f"https://x.com/i/status/{tid}"

def parse_urls_txt(path: Path):
    if not path.exists():
        return []
    current = DEFAULT_FOLDER
    rows, seen = [], set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^#\s*folder\s*[:：]\s*(.+)$", line, re.I)
        if m:
            current = m.group(1).strip() or DEFAULT_FOLDER
            continue
        if line.startswith("#"):
            continue
        url = normalize_url(line)
        if not url:
            continue
        tid = extract_id(url)
        if not tid or tid in seen:
            continue
        seen.add(tid)
        rows.append((url, current))
    return rows

def load_catalog():
    if CATALOG_PATH.exists():
        try:
            data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
            folders = list(data.get("folders") or [DEFAULT_FOLDER])
            items = list(data.get("items") or [])
            if DEFAULT_FOLDER not in folders:
                folders.insert(0, DEFAULT_FOLDER)
            return folders, items
        except Exception:
            pass
    rows = parse_urls_txt(URLS_PATH)
    folders = [DEFAULT_FOLDER]
    items = []
    for url, folder in rows:
        if folder not in folders:
            folders.append(folder)
        items.append({"id": extract_id(url) or "", "url": url, "folder": folder})
    return folders, items

def write_urls_txt(items):
    by = {}
    for it in items:
        f = it.get("folder") or DEFAULT_FOLDER
        by.setdefault(f, []).append(it["url"])
    keys = sorted(k for k in by if k != DEFAULT_FOLDER)
    if DEFAULT_FOLDER in by:
        keys.append(DEFAULT_FOLDER)
    lines = ["# urls.txt — 自動更新", ""]
    for folder in keys:
        lines.append(f"# folder: {folder}")
        lines.extend(by[folder])
        lines.append("")
    URLS_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

def write_catalog(folders, items):
    CATALOG_PATH.write_text(
        json.dumps({"version": 1, "folders": folders, "items": items}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

def download_file(url: str, dest: Path):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            dest.write_bytes(r.read())
        return True
    except Exception as e:
        print(f"  DL失敗 {url}: {e}", flush=True)
        return False

def fetch_and_save_media(url: str, tid: str):
    """syndication で本文取得 + メディアを media/ に保存。
    動画は video_info.variants から mp4 を取る（サムネ JPG を動画扱いしない）。
    """
    api = f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&lang=ja&token=x"
    text = ""
    media_local = []
    try:
        req = urllib.request.Request(api, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode())
        if data.get("__typename") == "TweetTombstone":
            print(f"  削除済み or 非公開 {tid}", flush=True)
            return "", []
        text = data.get("text") or ""
        medias = data.get("mediaDetails") or data.get("photos") or []
        if not medias and isinstance(data.get("entities"), dict):
            medias = data["entities"].get("media") or []
        if not medias and isinstance(data.get("extended_entities"), dict):
            medias = data["extended_entities"].get("media") or []

        MEDIA.mkdir(parents=True, exist_ok=True)
        for idx, m in enumerate(medias):
            if not isinstance(m, dict):
                continue
            mtype = (m.get("type") or "photo").lower()
            thumb = m.get("media_url_https") or m.get("media_url") or m.get("url") or ""

            # ---- 動画 / GIF ----
            if mtype in ("video", "animated_gif"):
                vurl = ""
                variants = (m.get("video_info") or {}).get("variants") or []
                mp4s = [
                    v for v in variants
                    if isinstance(v, dict)
                    and v.get("content_type") == "video/mp4"
                    and v.get("url")
                ]
                if mp4s:
                    mp4s.sort(key=lambda x: x.get("bitrate") or 0, reverse=True)
                    vurl = mp4s[0]["url"]
                if not vurl:
                    # variants が無いときのフォールバック
                    for v in variants:
                        if isinstance(v, dict) and v.get("url") and ".mp4" in str(v.get("url")):
                            vurl = v["url"]
                            break
                if not vurl and thumb and ".mp4" in thumb:
                    vurl = thumb
                if not vurl:
                    print(f"  動画URLなし {tid} idx={idx}", flush=True)
                    # サムネだけでも残す
                    if thumb and "twimg.com" in thumb:
                        if "pbs.twimg.com" in thumb and "name=" not in thumb:
                            thumb = thumb + "?name=large"
                        media_local.append({"type": "image", "path": thumb, "url": thumb})
                    continue
                fname = f"{tid}_{idx}.mp4"
                dest = MEDIA / fname
                local_path = f"media/{fname}"
                if download_file(vurl, dest):
                    media_local.append({"type": "video", "path": local_path, "url": vurl})
                else:
                    # ローカル保存失敗でも CDN の mp4 を返す（Pages/APK 表示用）
                    media_local.append({"type": "video", "path": vurl, "url": vurl})
                continue

            # ---- 画像 ----
            murl = thumb
            if not murl or "twimg.com" not in murl:
                continue
            if "pbs.twimg.com" in murl and "name=" not in murl and "format=" not in murl:
                murl = murl + "?name=large"
            ext = ".jpg"
            if murl.endswith(".png") or "format=png" in murl:
                ext = ".png"
            elif murl.endswith(".gif") or "format=gif" in murl:
                ext = ".gif"
            fname = f"{tid}_{idx}{ext}"
            dest = MEDIA / fname
            if download_file(murl, dest):
                media_local.append({"type": "image", "path": f"media/{fname}", "url": murl})
            else:
                media_local.append({"type": "image", "path": murl, "url": murl})
    except Exception as e:
        print(f"  取得失敗 {tid}: {e}", flush=True)
    return text, media_local

# ==================== 完全版 VIEWER HTML（エクスプローラー風・正確版） ====================
VIEWER_HTML = r'''<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tweet Archive</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"MS UI Gothic","Segoe UI",Tahoma,sans-serif;background:#f0f0f0;color:#222;font-size:13px}
.toolbar{display:flex;align-items:center;gap:6px;padding:4px 8px;background:#e0e0e0;border-bottom:1px solid #bbb;position:sticky;top:0;z-index:50;flex-wrap:wrap}
.toolbar button{background:#fff;border:1px solid #999;padding:3px 10px;cursor:pointer;border-radius:2px;font-size:12px}
.toolbar button:hover{background:#e8f4ff}
.toolbar .title{font-weight:bold;margin-left:4px}
.container{display:flex;min-height:calc(100vh - 33px)}
.sidebar{width:240px;min-width:240px;background:#fff;border-right:1px solid #ccc;overflow:auto;position:sticky;top:33px;height:calc(100vh - 33px);padding:4px 0}
.sidebar .node{user-select:none}
.sidebar .row{display:flex;align-items:center;gap:4px;padding:3px 6px 3px 4px;cursor:pointer;white-space:nowrap}
.sidebar .row:hover{background:#e5f3ff}
.sidebar .row.active{background:#cce8ff}
.sidebar .row.drag-over{background:#b8e0ff;outline:1px dashed #39f}
.sidebar .row.dragging{opacity:0.4}
.sidebar .tri{width:16px;height:16px;display:inline-flex;align-items:center;justify-content:center;font-size:11px;color:#444;flex-shrink:0;cursor:pointer}
.sidebar .tri.hidden{visibility:hidden}
.sidebar img.icon{width:16px;height:16px;flex-shrink:0}
.sidebar .label{overflow:hidden;text-overflow:ellipsis;font-size:13px}
.sidebar .children{padding-left:16px}
.sidebar .add-btn{display:block;width:calc(100% - 12px);margin:6px 6px 2px;padding:4px;background:#f8f8f8;border:1px dashed #999;text-align:center;cursor:pointer;font-size:12px;border-radius:2px}
.sidebar .add-btn:hover{background:#e5f3ff;border-color:#66a}
.main{flex:1;padding:8px 10px;overflow:auto}
.timeline{max-width:480px}
.tweet{background:#fff;margin:0 0 8px 0;padding:8px 8px 8px 28px;border:1px solid #ccc;border-radius:3px;cursor:grab;position:relative}
.tweet:active{cursor:grabbing}
.tweet.dragging{opacity:0.45}
.tweet.selected{outline:2px solid #39f;background:#eef6ff}
.tweet .sel{position:absolute;top:8px;left:6px;width:16px;height:16px;z-index:2;margin:0;cursor:pointer}
.sidebar .row.selected{background:#ffd8d8}
.sidebar .row .fsel{margin:0 2px 0 0;flex-shrink:0;width:14px;height:14px;cursor:pointer}
.toolbar .hint{font-size:11px;color:#666;margin-left:6px}
.tweet .text{white-space:pre-wrap;line-height:1.4;font-size:13px;border:1px solid #ddd;padding:6px 8px;background:#fafafa;border-radius:2px;margin-bottom:6px}
.tweet .media{display:flex;flex-wrap:wrap;gap:4px}
.tweet .media img,.tweet .media video{max-width:100%;max-height:220px;border-radius:2px;border:1px solid #eee}
.ctx{position:fixed;background:#fff;border:1px solid #aaa;box-shadow:2px 2px 5px rgba(0,0,0,.25);z-index:100;display:none;min-width:170px}
.ctx div{padding:5px 14px;cursor:pointer;font-size:12px}
.ctx div:hover{background:#e5f3ff}
.ctx .sep{height:1px;background:#ddd;margin:2px 0;padding:0}
.ctx .disabled{color:#aaa;cursor:default}
.empty{color:#888;padding:16px;font-size:13px}
.pathbar{font-size:12px;color:#555;margin-bottom:6px;padding:2px 0}
@media (max-width:700px){
  .container{flex-direction:column}
  .sidebar{width:100%;min-width:0;height:auto;position:static;border-right:0;border-bottom:1px solid #ccc}
  .main{padding:6px}
  .timeline{max-width:100%}
}
body.app-mode .sidebar{display:none!important}
body.app-mode .container{display:block}
body.app-mode .main{padding:8px 10px;max-width:100%}
body.app-mode .timeline{max-width:100%}
body.app-mode .pathbar{font-size:13px;font-weight:600;padding:4px 0 8px}
body.app-mode .toolbar .title{display:none}
</style>
</head>
<body>
<div class="toolbar">
  <button onclick="location.reload()">↻ 更新</button>
  <button onclick="addTweet()">＋ ツイート追加</button>
  <button id="btnAddFolder" onclick="addFolder(currentPath)">＋ フォルダ</button>
  <button id="btnDelete" onclick="deleteSelected()" style="color:#a00">選択を削除</button>
  <button id="btnStructure" onclick="exportStructure()" title="urls.txt形式で表示">構造を表示</button>
  <span class="title">Tweet Archive</span>
</div>
<div class="container">
  <div class="sidebar" id="menu"></div>
  <div class="main">
    <div class="pathbar" id="pathbar"></div>
    <div class="timeline" id="content"></div>
  </div>
</div>
<div class="ctx" id="ctx"></div>

<script>
// __API_BASE__ は python がデプロイ時に書き換える（空ならローカル優先）
const API_BASE = "__API_BASE__";
const STORAGE_KEY = "tweet_archive_tree_v5";
const ASSIGN_KEY  = "tweet_archive_assign_v5";

let all = [];
let tree = { name: "root", open: true, children: [] };
let assignments = {};
let currentPath = "";
let dragType = null;
let dragId = null;
let _pollTimer = null;
let _lastStateHash = "";

const IS_APP = (function(){
  try {
    if (new URLSearchParams(location.search).get("app") === "1") return true;
  } catch(e){}
  return false;
})();
function applyAppChrome() {
  if (!IS_APP) return;
  if (document.body) document.body.classList.add("app-mode");
  const btnAddFolder = document.getElementById("btnAddFolder");
  const btnStructure = document.getElementById("btnStructure");
  const btnDelete = document.getElementById("btnDelete");
  if (btnAddFolder) btnAddFolder.style.display = "none";
  if (btnStructure) btnStructure.style.display = "none";
  if (btnDelete) btnDelete.textContent = "削除";
}
if (IS_APP && document.body) applyAppChrome();
if (IS_APP) {
  document.addEventListener("DOMContentLoaded", applyAppChrome);
}

function loadState() {
  try { const t = localStorage.getItem(STORAGE_KEY); if (t) tree = JSON.parse(t); } catch(e){}
  try { const a = localStorage.getItem(ASSIGN_KEY); if (a) assignments = JSON.parse(a); } catch(e){}
}
function saveState() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tree));
  localStorage.setItem(ASSIGN_KEY, JSON.stringify(assignments));
}

function collectFolderNames() {
  const names = new Set();
  function walk(n, p) {
    (n.children || []).forEach(function(c) {
      const path = p ? (p + "/" + c.name) : c.name;
      if (path) names.add(path);
      walk(c, path);
    });
  }
  try { if (tree) walk(tree, ""); } catch(e){}
  try {
    (all || []).forEach(function(it) {
      const f = (assignments && assignments[it.id]) || it.folder || "未分類";
      if (f) names.add(f);
    });
  } catch(e){}
  return Array.from(names).filter(Boolean).sort();
}

window.TweetArchive = {
  getFolders: function() {
    return JSON.stringify({
      folders: collectFolderNames(),
      current: currentPath || "",
      count: (all || []).length
    });
  },
  setFolder: function(path) {
    currentPath = path || "";
    try { renderMenu(); } catch(e){}
    try { render(); } catch(e){}
    return window.TweetArchive.getFolders();
  },
  reload: function() {
    return load(true);
  },
  /** APK からフォルダ削除 */
  deleteFolder: async function(path) {
    if (!path) return JSON.stringify({ ok: false, error: "path empty" });
    selectedFolders.clear();
    selectedTweets.clear();
    selectedFolders.add(path);
    await deleteSelected();
    return window.TweetArchive.getFolders();
  },
  deleteSelected: async function() {
    await deleteSelected();
    return window.TweetArchive.getFolders();
  }
};

// フォルダ構成を Worker / ローカルAPI に送る（他端末・APKと共有）
async function syncStateToServer() {
  if (!canFetchNow()) return;
  try {
    const body = {
      tree: tree,
      assignments: assignments,
      bookmarks: all.map(it => ({
        id: it.id,
        url: it.url,
        folder: assignments[it.id] || it.folder || "未分類",
        text: it.text || "",
        media: it.media || [],
      })),
    };
    const r = await fetch(apiUrl("/api/state"), {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) {
      console.warn("syncStateToServer failed", j);
    }
  } catch (e) {
    console.warn("syncStateToServer error", e);
  }
}

const selectedTweets = new Set();
const selectedFolders = new Set();

function toggleTweetSel(id, ev) {
  if (ev) ev.stopPropagation();
  if (selectedTweets.has(id)) selectedTweets.delete(id);
  else selectedTweets.add(id);
  const el = document.querySelector('.tweet[data-id="'+id+'"]');
  if (el) el.classList.toggle('selected', selectedTweets.has(id));
}

function toggleFolderSel(path, ev) {
  if (ev) { ev.preventDefault(); ev.stopPropagation(); }
  if (!path) return;
  if (selectedFolders.has(path)) selectedFolders.delete(path);
  else selectedFolders.add(path);
  renderMenu();
}

async function deleteSelected() {
  const ids = [...selectedTweets];
  let folders = [...selectedFolders].filter(p => p);
  // APK: チェックなしでフォルダ表示中に「削除」→ 現在フォルダを削除候補に
  if (!ids.length && !folders.length && IS_APP && currentPath) {
    if (!confirm("フォルダ「" + currentPath + "」を削除しますか？\n（中のツイートも消えます）")) return;
    folders = [currentPath];
  }
  if (!ids.length && !folders.length) {
    alert(IS_APP
      ? "削除するツイートにチェックを付けるか、フォルダを開いて「削除」を押してください。"
      : "削除するツイートまたはフォルダを選択してください。\n（チェックを付けます）");
    return;
  }
  let msg = "";
  if (ids.length) msg += "ツイート " + ids.length + " 件";
  if (folders.length) msg += (msg ? " / " : "") + "フォルダ " + folders.length + " 個";
  if (!confirm(msg + " を削除しますか？")) return;

  // 先にローカル反映（体感を速く）
  if (ids.length) {
    all = all.filter(it => !ids.includes(it.id));
    ids.forEach(id => { delete assignments[id]; });
  }
  folders.sort((a,b) => b.length - a.length); // 深い方から
  folders.forEach(path => {
    removeFolderNode(path);
    Object.keys(assignments).forEach(id => {
      const p = assignments[id];
      if (p === path || (p && p.startsWith(path + "/"))) {
        delete assignments[id];
        all = all.filter(it => it.id !== id);
      }
    });
    if (currentPath === path || (currentPath && currentPath.startsWith(path + "/"))) currentPath = "";
  });
  selectedTweets.clear();
  selectedFolders.clear();
  saveState();
  renderMenu();
  render();

  // サーバへ即通知
  if (canFetchNow()) {
    try {
      const r = await fetch(apiUrl("/api/delete"), {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ ids, folders }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || j.ok === false) {
        // fallback: full state sync
        await syncStateToServer();
      }
    } catch (e) {
      try { await syncStateToServer(); } catch (e2) {}
    }
  }
}

function removeFolderNode(path) {
  if (!path) return;
  const parts = path.split("/");
  const name = parts.pop();
  const parentPath = parts.join("/");
  const parent = findNode(parentPath);
  if (!parent || !parent.children) return;
  parent.children = parent.children.filter(c => c.name !== name);
}

function findNode(path) {
  if (!path) return tree;
  const parts = path.split("/");
  let node = tree;
  for (const p of parts) {
    if (!node.children) return null;
    node = node.children.find(c => c.name === p);
    if (!node) return null;
  }
  return node;
}

function hasChildren(node) {
  return !!(node && node.children && node.children.length > 0);
}

function stateHash(st) {
  try {
    const n = (st.bookmarks || all || []).length;
    const ids = (st.bookmarks || all || []).map(b => b.id).slice(0, 50).join(",");
    const folders = collectFolderNames().join("|");
    return n + ":" + ids + ":" + folders + ":" + (currentPath || "");
  } catch (e) { return String(Date.now()); }
}

async function applyServerState(st) {
  if (st.bookmarks) all = st.bookmarks;
  if (st.assignments) assignments = Object.assign({}, st.assignments || {});
  (all || []).forEach(it => {
    if (it.id && it.folder) assignments[it.id] = it.folder;
  });
  const names = new Set();
  (all || []).forEach(it => names.add(it.folder || "未分類"));
  Object.values(assignments || {}).forEach(f => names.add(f || "未分類"));
  const ensureInto = (root, parts) => {
    let node = root;
    parts.forEach(p => {
      if (!node.children) node.children = [];
      let ch = node.children.find(x => x.name === p);
      if (!ch) { ch = { name: p, open: true, children: [] }; node.children.push(ch); }
      node = ch;
    });
  };
  if (st.tree && st.tree.children) {
    tree = st.tree;
  } else if (!tree || !tree.children) {
    tree = { name: "root", open: true, children: [] };
  }
  [...names].filter(Boolean).forEach(n => {
    ensureInto(tree, String(n).split("/").filter(Boolean));
  });
  tree.open = true;
  saveState();
  renderMenu();
  render();
}

async function load(force) {
  // ローカルAPI or Worker の /api/state を優先（urls.txt と同期した最新）
  try {
    if (canFetchNow()) {
      const r = await fetch(apiUrl("/api/state") + "?" + Date.now(), { cache: "no-store" });
      if (r.ok) {
        const st = await r.json();
        const h = stateHash(st);
        if (!force && h === _lastStateHash) {
          return false;
        }
        _lastStateHash = h;
        await applyServerState(st);
        startStatePoll();
        return true;
      }
    }
  } catch (e) { console.warn("API state failed", e); }

  const r = await fetch("data/bookmarks.json?" + Date.now(), { cache: "no-store" });
  all = await r.json();
  loadState();
  (all || []).forEach(it => {
    if (it.id && !(it.id in assignments)) assignments[it.id] = it.folder || "未分類";
  });

  if (!tree.children || tree.children.length === 0) {
    const folders = [...new Set(all.map(x => x.folder || "未分類"))];
    tree.children = folders.map(f => ({ name: f, open: false, children: [] }));
    all.forEach(it => { if (it.id) assignments[it.id] = it.folder || "未分類"; });
    saveState();
  } else {
    all.forEach(it => {
      if (it.id && !(it.id in assignments)) assignments[it.id] = it.folder || "未分類";
    });
    saveState();
  }
  _lastStateHash = stateHash({});
  renderMenu();
  render();
  startStatePoll();
  return true;
}

/** 他端末の追加・削除を数秒で反映（遠距離でも Worker KV 経由で高速） */
function startStatePoll() {
  if (_pollTimer) return;
  if (!canFetchNow()) return;
  const interval = IS_APP ? 2500 : 4000;
  _pollTimer = setInterval(async () => {
    try {
      if (!canFetchNow()) return;
      const r = await fetch(apiUrl("/api/state") + "?" + Date.now(), { cache: "no-store" });
      if (!r.ok) return;
      const st = await r.json();
      const h = stateHash(st);
      if (h !== _lastStateHash) {
        _lastStateHash = h;
        await applyServerState(st);
      }
    } catch (e) {}
  }, interval);
}

function renderMenu() {
  const menu = document.getElementById("menu");
  menu.innerHTML = "";

  // 「すべて」は常にルート
  const allHas = hasChildren(tree);
  const allRow = createRow("", "すべて", true, tree.open, allHas);
  menu.appendChild(allRow);

  if (tree.open && allHas) {
    const childrenDiv = document.createElement("div");
    childrenDiv.className = "children";
    tree.children.forEach(child => {
      childrenDiv.appendChild(buildNode(child, child.name));
    });
    menu.appendChild(childrenDiv);
  }

  const add = document.createElement("div");
  add.className = "add-btn";
  add.textContent = "＋ フォルダ（トップ）";
  add.onclick = () => addFolder("");
  menu.appendChild(add);
}

function buildNode(node, path) {
  const wrap = document.createElement("div");
  wrap.className = "node";

  const has = hasChildren(node);
  const row = createRow(path, node.name, false, !!node.open, has);
  wrap.appendChild(row);

  // 子があるときだけ、かつ開いているときだけ子を描画
  if (has && node.open) {
    const ch = document.createElement("div");
    ch.className = "children";
    node.children.forEach(c => {
      ch.appendChild(buildNode(c, path + "/" + c.name));
    });
    wrap.appendChild(ch);
  }
  return wrap;
}

function createRow(path, label, isAll, isOpen, hasChild) {
  const row = document.createElement("div");
  row.className = "row" + (currentPath === path ? " active" : "");
  row.dataset.path = path;

  // ★ 子がいるときだけ三角形を表示。空なら非表示
  const tri = document.createElement("span");
  tri.className = "tri" + (hasChild ? "" : " hidden");
  tri.textContent = isOpen ? "▼" : "▶";
  if (hasChild) {
    tri.onclick = (e) => { e.stopPropagation(); toggleOpen(path); };
  }

  const img = document.createElement("img");
  img.className = "icon";
  img.src = "icon/folder.ico";
  img.onerror = () => { img.style.display = "none"; };

  const span = document.createElement("span");
  span.className = "label";
  span.textContent = label;

  if (!isAll) {
    const fsel = document.createElement("input");
    fsel.type = "checkbox";
    fsel.className = "fsel";
    fsel.checked = selectedFolders.has(path);
    fsel.onclick = (e) => toggleFolderSel(path, e);
    row.appendChild(fsel);
  }
  row.appendChild(tri);
  row.appendChild(img);
  row.appendChild(span);
  if (!isAll && selectedFolders.has(path)) row.classList.add("selected");

  row.onclick = (e) => {
    if (e.target && e.target.classList && e.target.classList.contains("fsel")) return;
    currentPath = path; renderMenu(); render();
  };

  row.oncontextmenu = (e) => {
    e.preventDefault(); e.stopPropagation();
    showCtx(e, path);
  };

  // フォルダをドラッグ可能（すべて以外）
  if (!isAll) {
    row.draggable = true;
    row.ondragstart = (e) => {
      dragType = "folder";
      dragId = path;
      row.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", path);
    };
    row.ondragend = () => {
      row.classList.remove("dragging");
      dragType = null; dragId = null;
    };
  }

  // ドロップ受け
  row.ondragover = (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    row.classList.add("drag-over");
  };
  row.ondragleave = () => row.classList.remove("drag-over");
  row.ondrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    row.classList.remove("drag-over");
    const targetPath = path;

    if (dragType === "tweet" && dragId) {
      // ツイート（ファイル）をフォルダへ
      assignments[dragId] = targetPath || "未分類";
      const tw = all.find(x => x.id === dragId);
      if (tw) tw.folder = targetPath || "未分類";
      saveState();
      syncStateToServer();
      render();
    } else if (dragType === "folder" && dragId) {
      // フォルダを別フォルダの中へ（エクスプローラーと同じ）
      moveFolder(dragId, targetPath);
    }
    dragType = null; dragId = null;
  };

  return row;
}

function toggleOpen(path) {
  if (path === "") {
    tree.open = !tree.open;
  } else {
    const node = findNode(path);
    if (node) node.open = !node.open;
  }
  saveState();
  renderMenu();
}

// フォルダを destPath の中に移動（エクスプローラーと同じ）
function moveFolder(srcPath, destPath) {
  if (!srcPath) return;
  // 自分自身や自分の子孫には入れない
  if (destPath === srcPath || (destPath && destPath.startsWith(srcPath + "/"))) {
    alert("自分の中には移動できません");
    return;
  }

  const srcParts = srcPath.split("/");
  const srcName = srcParts.pop();
  const srcParentPath = srcParts.join("/");
  const srcParent = findNode(srcParentPath);
  if (!srcParent || !srcParent.children) return;

  const node = srcParent.children.find(c => c.name === srcName);
  if (!node) return;

  const dest = findNode(destPath);
  if (!dest) return;
  if (!dest.children) dest.children = [];

  // 同名チェック
  if (dest.children.some(c => c.name === srcName)) {
    alert("移動先に同じ名前のフォルダがあります");
    return;
  }

  // 取り外して付け直す
  srcParent.children = srcParent.children.filter(c => c.name !== srcName);
  dest.children.push(node);
  dest.open = true;  // 移動先を開く

  const newPath = destPath ? destPath + "/" + srcName : srcName;

  // ツイートの割り当てパスを更新
  Object.keys(assignments).forEach(id => {
    const p = assignments[id];
    if (p === srcPath) assignments[id] = newPath;
    else if (p.startsWith(srcPath + "/")) assignments[id] = newPath + p.slice(srcPath.length);
  });

  if (currentPath === srcPath) currentPath = newPath;
  else if (currentPath.startsWith(srcPath + "/")) currentPath = newPath + currentPath.slice(srcPath.length);

  saveState();
  syncStateToServer();
  renderMenu();
  render();
}

function render() {
  const pathbar = document.getElementById("pathbar");
  pathbar.textContent = currentPath === "" ? "すべて" : currentPath;

  const content = document.getElementById("content");
  let items;
  if (currentPath === "") {
    // 「すべて」は全ツイート
    items = all.slice();
  } else {
    // そのフォルダ直下のツイートのみ（サブフォルダの中は出さない＝エクスプローラーと同じ）
    items = all.filter(it => {
      const p = assignments[it.id] || it.folder || "未分類";
      return p === currentPath;
    });
  }
  items = items.filter(it => (it.text && it.text.trim()) || (it.media && it.media.length));

  if (!items.length) {
    content.innerHTML = '<div class="empty">なし<br><small>「＋ ツイート追加」でURLを追加できます</small></div>';
    return;
  }

  content.innerHTML = items.map(it => {
    let media = "";
    (it.media || []).forEach(m => {
      let src = "";
      const u = m.url || "";
      const p = m.path || "";
      // リモートは http を優先。ローカルは相対 path も可
      if (u.startsWith("http")) src = u;
      else if (p.startsWith("http")) src = p;
      else if (isLocalApi() && p) src = p;
      else if (isLocalApi() && u) src = u;
      else return;
      if (m.type === "video") media += `<video src="${src}" controls preload="metadata" playsinline></video>`;
      else media += `<img src="${src}" loading="lazy" alt="" referrerpolicy="no-referrer">`;
    });
    const textHtml = (it.text && it.text.trim()) ? `<div class="text">${esc(it.text)}</div>` : "";
    const sel = selectedTweets.has(it.id) ? " selected" : "";
    const checked = selectedTweets.has(it.id) ? "checked" : "";
    return `<div class="tweet${sel}" draggable="true" data-id="${it.id}"
      ondragstart="onTweetDragStart(event,'${it.id}')"
      ondragend="onTweetDragEnd(event)">
      <input type="checkbox" class="sel" ${checked} onclick="toggleTweetSel('${it.id}', event)">
      ${textHtml}<div class="media">${media}</div></div>`;
  }).join("");
}

function onTweetDragStart(e, id) {
  dragType = "tweet";
  dragId = id;
  e.target.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
}
function onTweetDragEnd(e) {
  e.target.classList.remove("dragging");
  dragType = null; dragId = null;
}

function esc(s) {
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

function isLocalApi() {
  const h = location.hostname;
  return h === "localhost" || h === "127.0.0.1";
}
function apiUrl(path) {
  if (isLocalApi()) return path;
  if (API_BASE && API_BASE.indexOf("__") === -1) return API_BASE.replace(/\/$/, "") + path;
  return path;
}
function canFetchNow() {
  return isLocalApi() || (API_BASE && API_BASE.indexOf("__") === -1);
}

async function addTweet() {
  const url = prompt("追加するツイートのURL（またはID）:");
  if (!url || !url.trim()) return;
  const raw = url.trim();
  let tid = null;
  const m = raw.match(/\/status\/(\d+)/);
  if (m) tid = m[1];
  else if (/^\d+$/.test(raw)) tid = raw;
  if (!tid) { alert("有効なツイートURL/IDではありません"); return; }

  const folder = currentPath || "未分類";

  // 既にある場合はフォルダ移動だけ
  if (all.some(it => it.id === tid)) {
    assignments[tid] = folder;
    const it = all.find(x => x.id === tid);
    if (it) it.folder = folder;
    saveState();
    render();
    // ローカルなら urls.txt も更新
    if (isLocalApi()) {
      try {
        await fetch(apiUrl("/api/move"), {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({id: tid, folder: folder})
        });
      } catch(e) {}
    }
    alert("既にあるツイートを「" + folder + "」に移動しました");
    return;
  }

  // ★ ローカルAPIがあるとき → すぐ取得
  if (canFetchNow()) {
    try {
      const res = await fetch(apiUrl("/api/add"), {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({url: raw, folder: folder})
      });
      const data = await res.json();
      if (!data.ok) {
        alert("取得失敗: " + (data.error || "不明なエラー"));
        return;
      }
      const item = data.item;
      // media に CDN URL が無ければ path が http なら url にコピー
      if (item.media && item.media.length) {
        item.media = item.media.map(m => {
          const p = m.path || "";
          const u = m.url || "";
          if (!u && p.startsWith("http")) return Object.assign({}, m, {url: p});
          if (!p && u.startsWith("http")) return Object.assign({}, m, {path: u});
          return m;
        });
      }
      all = all.filter(x => x.id !== item.id);
      all.push(item);
      assignments[item.id] = folder;
      saveState();
      render();
      // Worker/他端末へ即共有（更新ボタン無しでも画像が出るように）
      try { await syncStateToServer(); } catch (e) {}
      alert("追加・取得完了");
      return;
    } catch (e) {
      alert("API接続失敗: " + e.message + "\\npython tweet_archive.py が起動しているか確認してください");
      return;
    }
  }

  // Pages（リモート）の場合は仮追加のみ（本文取得にはローカルが必要）
  const item = {
    id: tid,
    url: raw.startsWith("http") ? raw.split("?")[0] : "https://x.com/i/status/" + tid,
    folder: folder,
    text: "（未取得）\\n本文・画像をすぐ取るには http://localhost:8080 で開いて追加してください",
    media: []
  };
  all.push(item);
  assignments[tid] = folder;
  saveState();
  render();
  alert("API が未設定です。\\npython tweet_archive.py を一度実行して Worker をデプロイするか、localhost で追加してください。");
}

function showCtx(e, path) {
  const c = document.getElementById("ctx");
  c.innerHTML = "";
  const items = [
    { label: "この中に新しいフォルダ", action: () => addFolder(path) },
    { label: "この中にツイートを追加", action: () => { currentPath = path; addTweet(); } },
    { sep: true },
    { label: "名前変更", action: () => renameFolder(path), disabled: path === "" },
    { label: "削除", action: () => deleteFolder(path), disabled: path === "" },
  ];
  items.forEach(it => {
    if (it.sep) { const s = document.createElement("div"); s.className = "sep"; c.appendChild(s); return; }
    const d = document.createElement("div");
    d.textContent = it.label;
    if (it.disabled) d.className = "disabled";
    else d.onclick = () => { c.style.display = "none"; it.action(); };
    c.appendChild(d);
  });
  c.style.left = e.pageX + "px";
  c.style.top = e.pageY + "px";
  c.style.display = "block";
}
document.addEventListener("click", () => document.getElementById("ctx").style.display = "none");

function addFolder(parentPath) {
  const name = prompt("新しいフォルダ名:");
  if (!name || !name.trim()) return;
  const n = name.trim();
  if (n.includes("/")) { alert("「/」は使えません"); return; }

  const parent = findNode(parentPath);
  if (!parent) return;
  if (!parent.children) parent.children = [];
  if (parent.children.some(c => c.name === n)) { alert("同じ名前のフォルダがあります"); return; }

  parent.children.push({ name: n, open: false, children: [] });
  // 親を開く（子ができたので▶が出る）
  parent.open = true;
  saveState();
  syncStateToServer();
  renderMenu();
}

function deleteFolder(path) {
  if (!path) return;
  if (!confirm("「" + path + "」を削除しますか？\\n（中のツイートは「未分類」に移動）")) return;

  const parts = path.split("/");
  const name = parts.pop();
  const parentPath = parts.join("/");
  const parent = findNode(parentPath);
  if (!parent || !parent.children) return;
  parent.children = parent.children.filter(c => c.name !== name);

  Object.keys(assignments).forEach(id => {
    const p = assignments[id];
    if (p === path || p.startsWith(path + "/")) assignments[id] = "未分類";
  });
  if (currentPath === path || currentPath.startsWith(path + "/")) currentPath = "";
  saveState();
  syncStateToServer();
  renderMenu();
  render();
}

function renameFolder(path) {
  if (!path) return;
  const parts = path.split("/");
  const oldName = parts.pop();
  const parentPath = parts.join("/");
  const newName = prompt("新しい名前:", oldName);
  if (!newName || !newName.trim() || newName.trim() === oldName) return;
  const n = newName.trim();
  if (n.includes("/")) { alert("「/」は使えません"); return; }

  const parent = findNode(parentPath);
  if (!parent) return;
  const node = parent.children.find(c => c.name === oldName);
  if (!node) return;
  if (parent.children.some(c => c.name === n)) { alert("同じ名前があります"); return; }

  node.name = n;
  const newPath = parentPath ? parentPath + "/" + n : n;

  Object.keys(assignments).forEach(id => {
    const p = assignments[id];
    if (p === path) assignments[id] = newPath;
    else if (p.startsWith(path + "/")) assignments[id] = newPath + p.slice(path.length);
  });
  if (currentPath === path) currentPath = newPath;
  else if (currentPath.startsWith(path + "/")) currentPath = newPath + currentPath.slice(path.length);

  saveState();
  syncStateToServer();
  renderMenu();
  render();
}

function exportStructure() {
  let lines = ["# 現在のフォルダ構造（tree風）", ""];
  function walk(node, prefix, isLast, indent) {
    (node.children || []).forEach((c, i) => {
      const last = i === node.children.length - 1;
      const branch = last ? "└── " : "├── ";
      const p = prefix ? prefix + "/" + c.name : c.name;
      lines.push(indent + branch + c.name);
      const nextIndent = indent + (last ? "    " : "│   ");
      walk(c, p, last, nextIndent);
    });
  }
  lines.push("すべて");
  walk(tree, "", true, "");
  lines.push("");
  lines.push("# --- urls.txt 形式 ---");
  function walkUrls(node, prefix) {
    (node.children || []).forEach(c => {
      const p = prefix ? prefix + "/" + c.name : c.name;
      lines.push("# folder: " + p);
      all.filter(it => (assignments[it.id] || it.folder) === p)
         .forEach(t => lines.push(t.url));
      lines.push("");
      walkUrls(c, p);
    });
  }
  walkUrls(tree, "");
  const w = window.open("", "_blank");
  w.document.write("<pre style='font-family:consolas,monospace;font-size:13px'>" + lines.join("\\n").replace(/</g,"&lt;") + "</pre>");
}

load();
</script>
</body>
</html>
'''




def load_bookmarks():
    p = ARCHIVE / "data" / "bookmarks.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []

def save_bookmarks(items):
    data_dir = ARCHIVE / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "bookmarks.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (data_dir / "folders.json").write_text(
        json.dumps(sorted({it.get("folder") or DEFAULT_FOLDER for it in items}), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

def add_and_fetch_one(url_text: str, folder: str):
    """1件追加して本文・メディアを即取得。item dict を返す。失敗時は None"""
    url = normalize_url(url_text)
    if not url:
        return None, "URLが不正です"
    tid = extract_id(url) or ""
    folder = (folder or DEFAULT_FOLDER).strip() or DEFAULT_FOLDER

    # urls.txt / catalog 更新
    folders, items = load_catalog()
    if folder not in folders:
        folders.append(folder)
    items = [it for it in items if it.get("id") != tid]
    items.append({"id": tid, "url": url, "folder": folder})
    write_urls_txt(items)
    write_catalog(folders, items)

    # 本文・メディア取得
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    MEDIA.mkdir(parents=True, exist_ok=True)
    text, media = fetch_and_save_media(url, tid)
    item = {
        "id": tid,
        "url": url,
        "folder": folder,
        "text": text,
        "media": media,
    }

    # bookmarks.json 更新
    bookmarks = load_bookmarks()
    bookmarks = [b for b in bookmarks if b.get("id") != tid]
    bookmarks.append(item)
    save_bookmarks(bookmarks)

    # index.html が無ければ書く
    if not (ARCHIVE / "index.html").exists():
        (ARCHIVE / "index.html").write_text(inject_api_base(VIEWER_HTML), encoding="utf-8")
        icon_src = ROOT / "icon"
        icon_dst = ARCHIVE / "icon"
        if icon_src.exists() and not icon_dst.exists():
            shutil.copytree(icon_src, icon_dst)

    return item, None


class ArchiveHandler(SimpleHTTPRequestHandler):
    """archive/ を配信 + /api/add /api/move"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ARCHIVE), **kwargs)

    def log_message(self, fmt, *args):
        print(f"[http] {self.address_string()} {fmt % args}", flush=True)

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._cors()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self._json(200, {"ok": True, "service": "local"})
        if parsed.path == "/api/state":
            # urls.txt 基準の最新 bookmarks（重い再DLはしない）
            items = load_bookmarks()
            if not items:
                rows = parse_urls_txt(URLS_PATH)
                items = []
                for u, f in rows:
                    tid = extract_id(u) or ""
                    items.append({"id": tid, "url": u, "folder": f, "text": "", "media": []})
            # tree をフォルダ名から生成
            names = sorted({(it.get("folder") or DEFAULT_FOLDER) for it in items})
            tree = build_tree_from_folders(names) if "build_tree_from_folders" in globals() else {
                "name": "root", "open": True,
                "children": [{"name": n, "open": True, "children": []} for n in names],
            }
            assignments = {it["id"]: (it.get("folder") or DEFAULT_FOLDER) for it in items if it.get("id")}
            return self._json(200, {
                "bookmarks": items,
                "tree": tree,
                "assignments": assignments,
                "pc_online": True,
            })
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return self._json(400, {"ok": False, "error": "JSON不正"})

        if parsed.path == "/api/state":
            # フォルダ構成・割り当て・bookmarks をまとめて保存
            bookmarks = data.get("bookmarks")
            assignments = data.get("assignments") or {}
            if isinstance(bookmarks, list) and bookmarks:
                # folder を assignments 優先で正規化
                items = []
                folders = []
                for b in bookmarks:
                    tid = b.get("id") or extract_id(b.get("url") or "") or ""
                    folder = assignments.get(tid) or b.get("folder") or DEFAULT_FOLDER
                    url = b.get("url") or (f"https://x.com/i/status/{tid}" if tid else "")
                    if not tid or not url:
                        continue
                    items.append({"id": tid, "url": url, "folder": folder})
                    if folder not in folders:
                        folders.append(folder)
                if items:
                    write_urls_txt(items)
                    write_catalog(folders, items)
                # bookmarks.json は本文・media をなるべく維持
                old_b = {x.get("id"): x for x in load_bookmarks() if x.get("id")}
                merged = []
                for b in bookmarks:
                    tid = b.get("id") or ""
                    prev = old_b.get(tid) or {}
                    folder = assignments.get(tid) or b.get("folder") or prev.get("folder") or DEFAULT_FOLDER
                    merged.append({
                        "id": tid,
                        "url": b.get("url") or prev.get("url") or "",
                        "folder": folder,
                        "text": b.get("text") if b.get("text") is not None else prev.get("text") or "",
                        "media": b.get("media") if b.get("media") is not None else prev.get("media") or [],
                    })
                if merged:
                    save_bookmarks(merged)
            return self._json(200, {"ok": True})

        if parsed.path == "/api/delete":
            ids = set(str(x) for x in (data.get("ids") or []) if x)
            folders = [str(x) for x in (data.get("folders") or []) if x]
            folders = sorted(folders, key=len, reverse=True)

            def _delete_work(ids_set=ids, folder_list=folders):
                try:
                    folders_cat, items = load_catalog()
                    if ids_set:
                        items = [it for it in items if it.get("id") not in ids_set]
                    for fp in folder_list:
                        items = [it for it in items if not (
                            (it.get("folder") or "") == fp or (it.get("folder") or "").startswith(fp + "/")
                        )]
                    folders_cat = sorted({it.get("folder") or DEFAULT_FOLDER for it in items})
                    write_urls_txt(items)
                    write_catalog(folders_cat, items)
                    bookmarks = load_bookmarks()
                    if ids_set:
                        bookmarks = [b for b in bookmarks if b.get("id") not in ids_set]
                    for fp in folder_list:
                        bookmarks = [b for b in bookmarks if not (
                            (b.get("folder") or "") == fp or (b.get("folder") or "").startswith(fp + "/")
                        )]
                    save_bookmarks(bookmarks)
                    print(f"[api/delete] ids={len(ids_set)} folders={folder_list}", flush=True)
                    # Pages/APK 側にも反映
                    api = get_api_base()
                    if api:
                        try:
                            quick_push_cdn_to_worker(api, items)
                            print("[api/delete] Worker へ反映完了", flush=True)
                        except Exception as e:
                            print(f"[api/delete] Worker 反映失敗: {e}", flush=True)
                except Exception as e:
                    print(f"[api/delete] background error: {e}", flush=True)

            threading.Thread(target=_delete_work, daemon=True).start()
            return self._json(200, {"ok": True, "async": True})

        if parsed.path == "/api/add":
            url = (data.get("url") or "").strip()
            folder = (data.get("folder") or DEFAULT_FOLDER).strip()
            if not url:
                return self._json(400, {"ok": False, "error": "url が空"})
            print(f"[api/add] {url} -> {folder}", flush=True)
            item, err = add_and_fetch_one(url, folder)
            if err:
                return self._json(400, {"ok": False, "error": err})
            # Worker へ即反映（APK/Pages で更新なしに画像が出るように）
            def _push():
                api = get_api_base()
                if not api:
                    return
                try:
                    quick_push_cdn_to_worker(api)
                    print("[api/add] Worker へ反映完了", flush=True)
                except Exception as e:
                    print(f"[api/add] Worker 反映失敗: {e}", flush=True)
            threading.Thread(target=_push, daemon=True).start()
            return self._json(200, {"ok": True, "item": item})

        if parsed.path == "/api/move":
            tid = str(data.get("id") or "")
            folder = (data.get("folder") or DEFAULT_FOLDER).strip()
            if not tid:
                return self._json(400, {"ok": False, "error": "id が空"})
            folders, items = load_catalog()
            found = False
            for it in items:
                if it.get("id") == tid:
                    it["folder"] = folder
                    found = True
            if not found:
                return self._json(404, {"ok": False, "error": "見つかりません"})
            if folder not in folders:
                folders.append(folder)
            write_urls_txt(items)
            write_catalog(folders, items)
            bookmarks = load_bookmarks()
            for b in bookmarks:
                if b.get("id") == tid:
                    b["folder"] = folder
            save_bookmarks(bookmarks)
            return self._json(200, {"ok": True})

        return self._json(404, {"ok": False, "error": "unknown api"})



def find_cloudflared():
    w = shutil.which("cloudflared")
    if w:
        return w
    # Windows よくある場所
    for p in [
        Path(os.environ.get("ProgramFiles", r"C:\\Program Files")) / "cloudflared" / "cloudflared.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "cloudflared" / "cloudflared.exe",
        ROOT / "cloudflared.exe",
        ROOT / "cloudflared",
    ]:
        if p and Path(p).exists():
            return str(p)
    return None

def start_cloudflared_tunnel(local_port=8080):
    """quick tunnel を張り、公開 URL を返す（cloudflared が必要）"""
    bin_path = find_cloudflared()
    if not bin_path:
        print("cloudflared 未インストール → Pages から PC の urls.txt 直書きは不可", flush=True)
        print("  導入: https://developers.cloudflare.com/cloudflare-one/connections/connect-apps/install-and-setup/installation/", flush=True)
        print("  または: winget install Cloudflare.cloudflared", flush=True)
        return None
    cmd = [bin_path, "tunnel", "--url", f"http://127.0.0.1:{local_port}"]
    print(f"> {' '.join(cmd)}", flush=True)
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except Exception as e:
        print(f"cloudflared 起動失敗: {e}", flush=True)
        return None

    public_url = None
    import time
    deadline = time.time() + 45
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        print(f"[cloudflared] {line.rstrip()}", flush=True)
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
        if m:
            public_url = m.group(0)
            break
    if not public_url:
        print("トンネル URL を取得できませんでした", flush=True)
        return None
    print(f"=== トンネル URL: {public_url} ===", flush=True)
    return public_url, proc

def register_pc_with_worker(public_url: str):
    api_base = get_api_base()
    if not api_base:
        print("Worker URL 不明（api_base.txt なし）→ 登録スキップ", flush=True)
        return False
    try:
        req = urllib.request.Request(
            api_base.rstrip("/") + "/api/register_pc",
            data=json.dumps({"url": public_url}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "tweet-archive-py"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"PC 登録: {r.read().decode()[:200]}", flush=True)
        return True
    except Exception as e:
        print(f"PC 登録失敗: {e}", flush=True)
        return False


def media_needs_repair(media_list) -> bool:
    """動画なのに mp4 URL が無い／サムネだけのものを修復対象にする"""
    if not media_list:
        return False
    for m in media_list:
        if not isinstance(m, dict):
            continue
        t = (m.get("type") or "").lower()
        u = (m.get("url") or m.get("path") or "")
        if t == "video":
            # video なのに mp4 / video.twimg が無い
            if ".mp4" not in u and "video.twimg.com" not in u:
                return True
            if u.startswith("media/") and not (ARCHIVE / u).exists():
                return True
        # 拡張子 mp4 なのに type image なども直す
        if t != "video" and (".mp4" in u or "video.twimg.com" in u):
            return True
    return False


def repair_broken_media(push_worker: bool = True) -> int:
    """bookmarks 内の壊れた動画を syndication から取り直す"""
    bookmarks = load_bookmarks()
    if not bookmarks:
        return 0
    fixed = 0
    for b in bookmarks:
        tid = b.get("id") or extract_id(b.get("url") or "") or ""
        if not tid:
            continue
        media = b.get("media") or []
        need = media_needs_repair(media)
        # media が空で本文だけ、というケースは触らない（画像無しツイート）
        if not need:
            # 既存で type=video が無くても、再取得で video が取れるかは
            # 全件やると重いので need のみ
            continue
        print(f"[repair] 動画再取得 {tid}", flush=True)
        _text, new_media = fetch_and_save_media(b.get("url") or "", tid)
        if not new_media:
            # CDN だけでも試す
            cdn, t2 = fetch_cdn_media(tid)
            if cdn:
                new_media = cdn
            if t2 and not (b.get("text") or "").strip():
                b["text"] = t2
        if new_media:
            b["media"] = new_media
            if _text and not (b.get("text") or "").strip():
                b["text"] = _text
            fixed += 1
    if fixed:
        save_bookmarks(bookmarks)
        print(f"[repair] {fixed} 件のメディアを修復", flush=True)
        if push_worker:
            api = get_api_base()
            if api:
                try:
                    quick_push_cdn_to_worker(api, bookmarks)
                    print("[repair] Worker へ反映完了", flush=True)
                except Exception as e:
                    print(f"[repair] Worker 反映失敗: {e}", flush=True)
    return fixed


def start_local_server(port=8080):
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    (ARCHIVE / "data").mkdir(parents=True, exist_ok=True)
    # 毎回最新の VIEWER_HTML を書き出す（古い index.html が残るとフォルダ同期が効かない）
    (ARCHIVE / "index.html").write_text(inject_api_base(VIEWER_HTML), encoding="utf-8")
    # urls.txt にあるフォルダ・URL を bookmarks に反映（表示欠け防止）
    try:
        rows = parse_urls_txt(URLS_PATH)
        if rows:
            old_b = {x.get("id"): x for x in load_bookmarks() if x.get("id")}
            merged = []
            folders = []
            for u, f in rows:
                tid = extract_id(u) or ""
                if not tid:
                    continue
                prev = old_b.get(tid) or {}
                merged.append({
                    "id": tid,
                    "url": u,
                    "folder": f or DEFAULT_FOLDER,
                    "text": prev.get("text") or "",
                    "media": prev.get("media") or [],
                })
                if f not in folders:
                    folders.append(f)
            if merged:
                save_bookmarks(merged)
                print(f"bookmarks を urls.txt から同期: {len(merged)} 件", flush=True)
    except Exception as e:
        print(f"bookmarks 同期スキップ: {e}", flush=True)
    # 壊れている動画を再取得
    try:
        n = repair_broken_media(push_worker=True)
        if n:
            print(f"起動時: 動画 {n} 件を再取得", flush=True)
    except Exception as e:
        print(f"動画修復スキップ: {e}", flush=True)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), ArchiveHandler)
    except OSError as e:
        print(f"ポート {port} を使えません: {e}", flush=True)
        return None
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    print(f"=== ローカルサーバー起動: http://127.0.0.1:{port} ===", flush=True)
    print("ブラウザで上記を開いて「＋ ツイート追加」すると即取得されます", flush=True)
    return server


# ---------- Cloudflare Worker（Pages から即取得用） ----------
WORKER_DIR = ROOT / "worker"
API_BASE_FILE = ROOT / "api_base.txt"
WORKER_JS = 'export default {\n  async fetch(request, env, ctx) {\n    const url = new URL(request.url);\n    const cors = {\n      "Access-Control-Allow-Origin": "*",\n      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",\n      "Access-Control-Allow-Headers": "Content-Type",\n    };\n    if (request.method === "OPTIONS") {\n      return new Response(null, { status: 204, headers: cors });\n    }\n\n    const json = (obj, status = 200) =>\n      new Response(JSON.stringify(obj), {\n        status,\n        headers: { "Content-Type": "application/json; charset=utf-8", ...cors },\n      });\n\n    const kv = env.TWEET_ARCHIVE;\n    if (!kv) return json({ ok: false, error: "KV not bound" }, 500);\n\n    const getState = async () => {\n      const raw = await kv.get("state");\n      let st;\n      if (!raw) st = { bookmarks: [], tree: { name: "root", open: true, children: [] }, assignments: {} };\n      else {\n        try { st = JSON.parse(raw); } catch { st = { bookmarks: [], tree: { name: "root", open: true, children: [] }, assignments: {} }; }\n      }\n      st.pc_api_base = (await kv.get("pc_api_base")) || "";\n      st.pc_online = false;\n      if (st.pc_api_base) {\n        try {\n          const h = await fetch(st.pc_api_base.replace(/\\/$/, "") + "/api/health", {\n            signal: AbortSignal.timeout(2500),\n          });\n          st.pc_online = h.ok;\n        } catch { st.pc_online = false; }\n      }\n      return st;\n    };\n    const putState = async (st) => {\n      const copy = { ...st };\n      delete copy.pc_api_base;\n      delete copy.pc_online;\n      await kv.put("state", JSON.stringify(copy));\n    };\n\n    const extractId = (text) => {\n      const s = (text || "").trim();\n      const m = s.match(/\\/status\\/(\\d+)/);\n      if (m) return m[1];\n      if (/^\\d+$/.test(s)) return s;\n      return null;\n    };\n\n    const fetchTweet = async (tid) => {\n      const api = `https://cdn.syndication.twimg.com/tweet-result?id=${tid}&lang=ja&token=x`;\n      const r = await fetch(api, { headers: { "User-Agent": "Mozilla/5.0" } });\n      if (!r.ok) throw new Error("syndication HTTP " + r.status);\n      const data = await r.json();\n      if (data.__typename === "TweetTombstone") return { text: "", media: [] };\n      const text = data.text || "";\n      let medias = data.mediaDetails || data.photos || [];\n      if (!medias.length && data.entities && data.entities.media) medias = data.entities.media;\n      if (!medias.length && data.extended_entities && data.extended_entities.media) medias = data.extended_entities.media;\n      const media = [];\n      for (const m of medias) {\n        if (!m || typeof m !== "object") continue;\n        let murl = m.media_url_https || m.media_url || m.url || "";\n        const mtype = m.type || "photo";\n        if (mtype === "video" || mtype === "animated_gif") {\n          let vurl = murl;\n          const variants = (m.video_info && m.video_info.variants) || [];\n          const mp4s = variants.filter(v => v.content_type === "video/mp4" && v.url);\n          mp4s.sort((a,b) => (b.bitrate || 0) - (a.bitrate || 0));\n          if (mp4s.length) vurl = mp4s[0].url;\n          if (vurl) media.push({ type: "video", path: vurl, url: vurl });\n          continue;\n        }\n        if (!murl || (!murl.includes("pbs.twimg.com") && !murl.includes("twimg.com"))) continue;\n        if (murl.includes("pbs.twimg.com") && !murl.includes("name=") && !murl.includes("format=")) murl += "?name=large";\n        media.push({ type: "image", path: murl, url: murl });\n      }\n      return { text, media };\n    };\n\n    const proxyToPc = async (path, bodyObj) => {\n      const base = (await kv.get("pc_api_base")) || "";\n      if (!base) return null;\n      try {\n        const r = await fetch(base.replace(/\\/$/, "") + path, {\n          method: "POST",\n          headers: { "Content-Type": "application/json" },\n          body: JSON.stringify(bodyObj || {}),\n          signal: AbortSignal.timeout(120000),\n        });\n        const data = await r.json().catch(() => ({}));\n        if (!r.ok) return { ok: false, error: data.error || ("PC HTTP " + r.status), via: "pc" };\n        return { ...data, via: "pc" };\n      } catch (e) {\n        return { ok: false, error: String(e), via: "pc", offline: true };\n      }\n    };\n\n    try {\n      if (url.pathname === "/api/health" && request.method === "GET") {\n        return json({ ok: true, service: "worker" });\n      }\n\n      if (url.pathname === "/api/register_pc" && request.method === "POST") {\n        const body = await request.json();\n        const pc = (body.url || "").trim().replace(/\\/$/, "");\n        if (!pc.startsWith("http")) return json({ ok: false, error: "url invalid" }, 400);\n        await kv.put("pc_api_base", pc);\n        return json({ ok: true, pc_api_base: pc });\n      }\n\n      if (url.pathname === "/api/unregister_pc" && request.method === "POST") {\n        await kv.delete("pc_api_base");\n        return json({ ok: true });\n      }\n\n      if (url.pathname === "/api/state" && request.method === "GET") {\n        return json(await getState());\n      }\n\n      if (url.pathname === "/api/state" && request.method === "POST") {\n        const body = await request.json();\n        const st = await getState();\n        if (body.tree) st.tree = body.tree;\n        if (body.assignments) st.assignments = body.assignments;\n        if (body.bookmarks) st.bookmarks = body.bookmarks;\n        await putState(st);\n        return json({ ok: true });\n      }\n\n      if (url.pathname === "/api/add" && request.method === "POST") {\n        const body = await request.json();\n        const proxied = await proxyToPc("/api/add", body);\n        if (proxied && proxied.ok) {\n          try {\n            const st = await getState();\n            const item = proxied.item;\n            if (item) {\n              st.bookmarks = (st.bookmarks || []).filter((b) => b.id !== item.id);\n              st.bookmarks.push(item);\n              st.assignments = st.assignments || {};\n              st.assignments[item.id] = item.folder || body.folder || "未分類";\n              await putState(st);\n            }\n          } catch (e) {}\n          return json(proxied);\n        }\n        const raw = (body.url || "").trim();\n        const folder = (body.folder || "未分類").trim() || "未分類";\n        const tid = extractId(raw);\n        if (!tid) return json({ ok: false, error: "URL不正" }, 400);\n        const twUrl = raw.startsWith("http") ? raw.split("?")[0].split("#")[0] : `https://x.com/i/status/${tid}`;\n        const { text, media } = await fetchTweet(tid);\n        const item = { id: tid, url: twUrl, folder, text, media };\n        const st = await getState();\n        st.bookmarks = (st.bookmarks || []).filter((b) => b.id !== tid);\n        st.bookmarks.push(item);\n        st.assignments = st.assignments || {};\n        st.assignments[tid] = folder;\n        if (!st.tree) st.tree = { name: "root", open: true, children: [] };\n        const ensureFolder = (name) => {\n          const parts = String(name).split("/").filter(Boolean);\n          let node = st.tree;\n          for (const p of parts) {\n            if (!node.children) node.children = [];\n            let ch = node.children.find((x) => x.name === p);\n            if (!ch) { ch = { name: p, open: true, children: [] }; node.children.push(ch); }\n            node = ch;\n          }\n        };\n        ensureFolder(folder);\n        await putState(st);\n        return json({\n          ok: true,\n          item,\n          via: "worker",\n          warning: "PCオフラインのため urls.txt には未反映",\n        });\n      }\n\n      if (url.pathname === "/api/move" && request.method === "POST") {\n        const body = await request.json();\n        const proxied = await proxyToPc("/api/move", body);\n        if (proxied && proxied.ok) {\n          try {\n            const st = await getState();\n            const tid = String(body.id || "");\n            const folder = (body.folder || "未分類").trim() || "未分類";\n            for (const b of st.bookmarks || []) {\n              if (b.id === tid) b.folder = folder;\n            }\n            st.assignments = st.assignments || {};\n            st.assignments[tid] = folder;\n            await putState(st);\n          } catch (e) {}\n          return json(proxied);\n        }\n        const tid = String(body.id || "");\n        const folder = (body.folder || "未分類").trim() || "未分類";\n        if (!tid) return json({ ok: false, error: "id空" }, 400);\n        const st = await getState();\n        let found = false;\n        for (const b of st.bookmarks || []) {\n          if (b.id === tid) { b.folder = folder; found = true; }\n        }\n        if (!found) return json({ ok: false, error: "not found" }, 404);\n        st.assignments = st.assignments || {};\n        st.assignments[tid] = folder;\n        await putState(st);\n        return json({ ok: true, via: "worker" });\n      }\n\n      if (url.pathname === "/api/delete" && request.method === "POST") {\n        const body = await request.json();\n        const proxied = await proxyToPc("/api/delete", body);\n        if (proxied && proxied.ok) {\n          // still update KV for Pages\n        }\n        const ids = new Set((body.ids || []).map(String).filter(Boolean));\n        let folders = (body.folders || []).map(String).filter(Boolean);\n        folders.sort((a, b) => b.length - a.length);\n        const st = await getState();\n        st.bookmarks = (st.bookmarks || []).filter((b) => {\n          if (ids.has(String(b.id))) return false;\n          const f = b.folder || "";\n          for (const fp of folders) {\n            if (f === fp || f.startsWith(fp + "/")) return false;\n          }\n          return true;\n        });\n        st.assignments = st.assignments || {};\n        for (const id of ids) delete st.assignments[id];\n        for (const id of Object.keys(st.assignments)) {\n          const f = st.assignments[id] || "";\n          for (const fp of folders) {\n            if (f === fp || f.startsWith(fp + "/")) {\n              delete st.assignments[id];\n              break;\n            }\n          }\n        }\n        const removeFromTree = (node, parts) => {\n          if (!parts.length || !node.children) return;\n          if (parts.length === 1) {\n            node.children = node.children.filter((c) => c.name !== parts[0]);\n            return;\n          }\n          const ch = (node.children || []).find((c) => c.name === parts[0]);\n          if (ch) removeFromTree(ch, parts.slice(1));\n        };\n        if (!st.tree) st.tree = { name: "root", open: true, children: [] };\n        for (const fp of folders) {\n          removeFromTree(st.tree, fp.split("/").filter(Boolean));\n        }\n        await putState(st);\n        return json({ ok: true, deleted_ids: [...ids], deleted_folders: folders, via: (proxied && proxied.ok) ? "pc+worker" : "worker" });\n      }\n\n      if (url.pathname === "/api/sync" && request.method === "POST") {\n        const body = await request.json();\n        const st = await getState();\n        if (Array.isArray(body.bookmarks)) st.bookmarks = body.bookmarks;\n        if (body.tree) st.tree = body.tree;\n        if (body.assignments) st.assignments = body.assignments;\n        await putState(st);\n        return json({ ok: true, count: (st.bookmarks || []).length });\n      }\n\n      return json({ ok: false, error: "not found", path: url.pathname }, 404);\n    } catch (e) {\n      return json({ ok: false, error: String(e) }, 500);\n    }\n  },\n};\n'
def write_worker_files(kv_id: str = "REPLACE_ME"):
    WORKER_DIR.mkdir(parents=True, exist_ok=True)
    (WORKER_DIR / "worker.js").write_text(WORKER_JS.strip() + "\n", encoding="utf-8")
    toml = (
        'name = "tweet-archive-api"\n'
        'main = "worker.js"\n'
        'compatibility_date = "2024-11-01"\n\n'
        '[vars]\n'
        'GITHUB_REPO = "ghostvillager/TweetArchive"\n'
        'GITHUB_PATH = "urls.txt"\n'
        'GITHUB_BRANCH = "main"\n\n'
        '[[kv_namespaces]]\n'
        'binding = "TWEET_ARCHIVE"\n'
        f'id = "{kv_id}"\n'
    )
    (WORKER_DIR / "wrangler.toml").write_text(toml, encoding="utf-8")


def setup_github_secret(base):
    """github_token.txt があれば Worker に GITHUB_TOKEN を入れる"""
    token_file = ROOT / "github_token.txt"
    if not token_file.exists():
        print("github_token.txt なし → Pages から GitHub urls.txt への書き込みはスキップ", flush=True)
        print("  用意する場合: GitHub PAT を github_token.txt に1行で保存して再実行", flush=True)
        return False
    token = token_file.read_text(encoding="utf-8").strip()
    if not token:
        return False
    # wrangler secret put は対話なのでパイプで渡す
    cmd = base + ["secret", "put", "GITHUB_TOKEN", "--name", "tweet-archive-api"]
    # 新しい wrangler は cwd=worker で
    print("> wrangler secret put GITHUB_TOKEN", flush=True)
    try:
        r = subprocess.run(
            base + ["secret", "put", "GITHUB_TOKEN"],
            cwd=str(WORKER_DIR),
            input=token + "\n",
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        print(r.stdout or "", flush=True)
        print(r.stderr or "", flush=True)
        # リポジトリ名も var として toml に書く
        return r.returncode == 0
    except Exception as e:
        print(f"secret 設定失敗: {e}", flush=True)
        return False

def run_cmd(base, args, cwd=None):
    cmd = base + args
    print(f"> {' '.join(cmd)}", flush=True)
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.stdout:
            print(r.stdout, flush=True)
        if r.stderr:
            print(r.stderr, flush=True)
        return r.returncode == 0, (r.stdout or "") + "\n" + (r.stderr or "")
    except Exception as e:
        print(f"実行エラー: {e}", flush=True)
        return False, str(e)

def ensure_kv_namespace(base):
    import re as _re
    ok, out = run_cmd(base, ["kv", "namespace", "list"])
    for line in out.splitlines():
        if "tweet-archive" in line.lower():
            m = _re.search(r'([0-9a-f]{32})', line, _re.I)
            if m:
                print(f"既存 KV 使用: {m.group(1)}", flush=True)
                return m.group(1)
    try:
        # list が JSON の場合
        text = out.strip()
        if "[" in text:
            data = json.loads(text[text.index("["):])
            if isinstance(data, list):
                for ns in data:
                    title = str(ns.get("title", ""))
                    if "tweet-archive" in title.lower():
                        return ns.get("id")
    except Exception:
        pass
    ok, out = run_cmd(base, ["kv", "namespace", "create", "tweet-archive"])
    m = _re.search(r'id\s*=\s*"([0-9a-f]{32})"', out, _re.I)
    if not m:
        m = _re.search(r'([0-9a-f]{32})', out, _re.I)
    if m:
        print(f"KV 作成: {m.group(1)}", flush=True)
        return m.group(1)
    print("KV ID を自動取得できませんでした", flush=True)
    return None

def deploy_worker_and_get_url():
    base = find_wrangler()
    if not base:
        print("wrangler なし。Worker スキップ", flush=True)
        return None
    print("=== Worker 用 KV / デプロイ ===", flush=True)
    run_cmd(base, ["login"])
    kv_id = ensure_kv_namespace(base)
    if not kv_id:
        write_worker_files("REPLACE_ME")
        print("KV 作成失敗。Cloudflare ダッシュボードで KV を作成し worker/wrangler.toml の id を埋めて再実行", flush=True)
        return None
    write_worker_files(kv_id)
    ok, out = run_cmd(base, ["deploy"], cwd=str(WORKER_DIR))
    if not ok:
        print("Worker デプロイ失敗", flush=True)
        return None
    setup_github_secret(base)
    import re as _re
    m = _re.search(r'https://[a-z0-9.-]+\.workers\.dev', out, _re.I)
    if m:
        url = m.group(0).rstrip("/")
        API_BASE_FILE.write_text(url + "\n", encoding="utf-8")
        print(f"=== Worker URL: {url} ===", flush=True)
        return url
    if API_BASE_FILE.exists():
        return API_BASE_FILE.read_text(encoding="utf-8").strip()
    print("Worker URL 検出失敗。api_base.txt に URL を書いて再実行可", flush=True)
    return None

def get_api_base():
    if API_BASE_FILE.exists():
        u = API_BASE_FILE.read_text(encoding="utf-8").strip()
        if u.startswith("http"):
            return u
    return ""


def pull_and_merge_from_worker(api_base: str):
    """Worker(KV) の追加分を urls.txt / catalog に取り込む"""
    if not api_base:
        return 0, 0
    try:
        req = urllib.request.Request(
            api_base.rstrip("/") + "/api/state",
            headers={"User-Agent": "tweet-archive-py"},
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            st = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"Worker からの取得失敗: {e}", flush=True)
        return 0, 0

    remote_items = st.get("bookmarks") or []
    if not remote_items:
        print("Worker に bookmarks なし", flush=True)
        return 0, 0

    folders, local_items = load_catalog()
    by_id = {it.get("id"): it for it in local_items if it.get("id")}
    added = 0
    updated = 0
    for rit in remote_items:
        tid = rit.get("id") or extract_id(rit.get("url") or "")
        if not tid:
            continue
        folder = rit.get("folder") or DEFAULT_FOLDER
        url = rit.get("url") or f"https://x.com/i/status/{tid}"
        if folder not in folders:
            folders.append(folder)
        if tid in by_id:
            if by_id[tid].get("folder") != folder:
                by_id[tid]["folder"] = folder
                updated += 1
        else:
            local_items.append({"id": tid, "url": url, "folder": folder})
            by_id[tid] = local_items[-1]
            added += 1

    write_urls_txt(local_items)
    write_catalog(folders, local_items)
    print(f"Worker → urls.txt 反映: 追加 {added} / フォルダ更新 {updated}", flush=True)
    return added, updated


def _has_local_media(media_list) -> bool:
    if not media_list:
        return False
    for m in media_list:
        p = (m.get("path") or m.get("url") or "")
        if p.startswith("media/"):
            if (ARCHIVE / p).exists():
                return True
        elif p.startswith("http"):
            # CDN だけの場合は「未ダウンロード」扱い
            continue
    return False


def ensure_local_media_from_urls():
    """urls.txt 全件について、ローカルに本文/media が無ければ syndication で取得して保存"""
    rows = parse_urls_txt(URLS_PATH)
    if not rows:
        return
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    MEDIA.mkdir(parents=True, exist_ok=True)
    bookmarks = load_bookmarks()
    by_id = {b.get("id"): b for b in bookmarks if b.get("id")}
    changed = 0
    for i, (url, folder) in enumerate(rows, 1):
        tid = extract_id(url) or ""
        if not tid:
            continue
        existing = by_id.get(tid)
        need = (
            existing is None
            or not (existing.get("text") or "").strip()
            or not _has_local_media(existing.get("media") or [])
        )
        # テキストはあるが画像がCDNのみ／無し → 再取得
        if existing and (existing.get("text") or "").strip():
            medias = existing.get("media") or []
            if medias and _has_local_media(medias):
                need = False
            elif not medias:
                # 画像無しツイートの可能性 → テキストあればスキップ可だが
                # 一度もローカル取得していない場合は再取得
                if existing.get("_local_fetched"):
                    need = False
        if not need:
            continue
        print(f"  [取得] {tid} ({folder})", flush=True)
        text, media = fetch_and_save_media(url, tid)
        item = {
            "id": tid,
            "url": url,
            "folder": folder,
            "text": text,
            "media": media,
            "_local_fetched": True,
        }
        by_id[tid] = item
        changed += 1
    if changed:
        # folder は urls 優先で既に by_id に入っている
        items = list(by_id.values())
        # urls 順に寄せる
        ordered = []
        seen = set()
        for url, folder in rows:
            tid = extract_id(url) or ""
            if tid in by_id and tid not in seen:
                it = dict(by_id[tid])
                it["folder"] = folder
                it.pop("_local_fetched", None)
                ordered.append(it)
                seen.add(tid)
        for tid, it in by_id.items():
            if tid not in seen:
                x = dict(it)
                x.pop("_local_fetched", None)
                ordered.append(x)
        save_bookmarks(ordered)
        print(f"ローカル取得完了: {changed} 件（画像は archive/media/）", flush=True)
    else:
        print("追加取得なし（すべてローカル済み）", flush=True)

def inject_api_base(html: str) -> str:

    return html.replace("__API_BASE__", get_api_base())

def build_tree_from_folders(folder_names):
    """フラットなフォルダ名リストからツリーを作る（'親/子' も階層化）"""
    root = {"name": "root", "open": True, "children": []}

    def ensure_path(parts):
        node = root
        for p in parts:
            if not p:
                continue
            if "children" not in node or node["children"] is None:
                node["children"] = []
            found = None
            for ch in node["children"]:
                if ch.get("name") == p:
                    found = ch
                    break
            if not found:
                found = {"name": p, "open": True, "children": []}
                node["children"].append(found)
            node = found
        return node

    for name in sorted(set(folder_names)):
        name = (name or DEFAULT_FOLDER).strip() or DEFAULT_FOLDER
        parts = [x for x in name.replace("\\", "/").split("/") if x]
        ensure_path(parts)
    return root


def fetch_cdn_media(tid: str):
    """ディスク保存なしで syndication から CDN メディアURLだけ取る（Pages表示用）"""
    if not tid:
        return [], ""
    api = f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&lang=ja&token=x"
    try:
        req = urllib.request.Request(api, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode())
        if data.get("__typename") == "TweetTombstone":
            return [], ""
        text = data.get("text") or ""
        medias = data.get("mediaDetails") or data.get("photos") or []
        if not medias and isinstance(data.get("entities"), dict):
            medias = data["entities"].get("media") or []
        if not medias and isinstance(data.get("extended_entities"), dict):
            medias = data["extended_entities"].get("media") or []
        out = []
        for m in medias:
            if not isinstance(m, dict):
                continue
            mtype = (m.get("type") or "photo").lower()
            thumb = m.get("media_url_https") or m.get("media_url") or m.get("url") or ""
            if mtype in ("video", "animated_gif"):
                vurl = ""
                variants = (m.get("video_info") or {}).get("variants") or []
                mp4s = [
                    v for v in variants
                    if isinstance(v, dict)
                    and v.get("content_type") == "video/mp4"
                    and v.get("url")
                ]
                if mp4s:
                    mp4s.sort(key=lambda x: x.get("bitrate") or 0, reverse=True)
                    vurl = mp4s[0]["url"]
                if not vurl:
                    for v in variants:
                        if isinstance(v, dict) and v.get("url") and ".mp4" in str(v.get("url")):
                            vurl = v["url"]
                            break
                if vurl:
                    out.append({"type": "video", "path": vurl, "url": vurl})
                elif thumb:
                    out.append({"type": "image", "path": thumb, "url": thumb})
                continue
            murl = thumb
            if not murl or "twimg.com" not in murl:
                continue
            if "pbs.twimg.com" in murl and "name=" not in murl and "format=" not in murl:
                murl = murl + "?name=large"
            out.append({"type": "image", "path": murl, "url": murl})
        return out, text
    except Exception as e:
        print(f"  CDN media 取得失敗 {tid}: {e}", flush=True)
        return [], ""


def bookmarks_for_worker(items):
    """Worker/Pages 向け: media を必ず https の CDN URL にする"""
    out = []
    for it in items:
        tid = it.get("id") or extract_id(it.get("url") or "") or ""
        folder = it.get("folder") or DEFAULT_FOLDER
        url = it.get("url") or (f"https://x.com/i/status/{tid}" if tid else "")
        text = it.get("text") or ""
        media = it.get("media") or []
        # すでに http の media があるか
        http_media = []
        for m in media:
            p = (m.get("path") or m.get("url") or "")
            if p.startswith("http"):
                http_media.append({"type": m.get("type") or "image", "path": p, "url": p})
        if not http_media and tid:
            cdn, t2 = fetch_cdn_media(tid)
            if cdn:
                http_media = cdn
            if (not text or text.startswith("（未取得）")) and t2:
                text = t2
        out.append({
            "id": tid,
            "url": url,
            "folder": folder,
            "text": text,
            "media": http_media,
        })
    return out



def quick_push_cdn_to_worker(api_base: str, items=None):
    """本文・フォルダに加え、画像は CDN URL 付きで Worker を更新（高速）"""
    if not api_base:
        return
    if items is None:
        items = load_bookmarks()
        if not items:
            rows = parse_urls_txt(URLS_PATH)
            items = [{"id": extract_id(u) or "", "url": u, "folder": f, "text": "", "media": []} for u, f in rows]
    # ローカル bookmarks の text を優先マージ
    local_b = {b.get("id"): b for b in load_bookmarks() if b.get("id")}
    merged = []
    for it in items:
        tid = it.get("id") or extract_id(it.get("url") or "") or ""
        prev = local_b.get(tid) or {}
        merged.append({
            "id": tid,
            "url": it.get("url") or prev.get("url") or "",
            "folder": it.get("folder") or prev.get("folder") or DEFAULT_FOLDER,
            "text": prev.get("text") or it.get("text") or "",
            "media": prev.get("media") or it.get("media") or [],
        })
    remote_items = bookmarks_for_worker(merged)
    folder_set = {it.get("folder") or DEFAULT_FOLDER for it in remote_items}
    assignments = {it["id"]: it.get("folder") or DEFAULT_FOLDER for it in remote_items if it.get("id")}
    tree = build_tree_from_folders(folder_set)
    payload = {"bookmarks": remote_items, "tree": tree, "assignments": assignments}
    req = urllib.request.Request(
        api_base.rstrip("/") + "/api/sync",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "tweet-archive-py"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        print(f"Worker CDN同期: {r.read().decode()[:180]}", flush=True)
        n_img = sum(1 for it in remote_items if it.get("media"))
        print(f"  items={len(remote_items)} with_media={n_img}", flush=True)


def sync_bookmarks_to_worker(api_base: str):
    """urls.txt / bookmarks のフォルダ構造ごと Worker に載せる"""
    if not api_base:
        return
    items = load_bookmarks()
    if not items:
        rows = parse_urls_txt(URLS_PATH)
        items = []
        for u, f in rows:
            tid = extract_id(u) or ""
            text, media = "", []
            # 既に archive にあれば使う（再取得はしない）
            items.append({"id": tid, "url": u, "folder": f, "text": text, "media": media})
        # bookmarks.json を優先して読み直し
        items2 = load_bookmarks()
        if items2:
            items = items2

    # urls.txt からもフォルダ一覧を拾う
    rows = parse_urls_txt(URLS_PATH)
    folder_set = set()
    assignments = {}
    for u, f in rows:
        f = f or DEFAULT_FOLDER
        folder_set.add(f)
        tid = extract_id(u) or ""
        if tid:
            assignments[tid] = f
    for it in items:
        f = it.get("folder") or DEFAULT_FOLDER
        folder_set.add(f)
        tid = it.get("id") or ""
        if tid:
            assignments[tid] = f
            it["folder"] = f

    tree = build_tree_from_folders(folder_set)
    remote_items = bookmarks_for_worker(items)
    payload = {
        "bookmarks": remote_items,
        "tree": tree,
        "assignments": assignments,
    }
    try:
        req = urllib.request.Request(
            api_base.rstrip("/") + "/api/sync",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "tweet-archive-py"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            print(f"Worker 同期: {r.read().decode()[:300]}", flush=True)
            print(f"  folders={len(folder_set)} bookmarks={len(items)}", flush=True)
    except Exception as e:
        print(f"Worker 同期失敗（後で Pages から追加可）: {e}", flush=True)


def find_wrangler():
    w = shutil.which("wrangler")
    if w:
        return [w]
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        for name in ("wrangler.cmd", "wrangler"):
            c = Path(appdata) / "npm" / name
            if c.exists():
                return [str(c)]
    if shutil.which("npx"):
        return ["npx", "--yes", "wrangler"]
    return None

def run_wrangler(cmd_args):
    print(f"> {' '.join(cmd_args)}", flush=True)
    try:
        result = subprocess.run(cmd_args, check=False)
        return result.returncode == 0
    except Exception as e:
        print(f"実行エラー: {e}", flush=True)
        return False

def do_fetch_and_deploy():
    print("=== Worker (Pages即取得) 準備 ===", flush=True)
    api_base = deploy_worker_and_get_url()
    if api_base:
        print(f"API_BASE = {api_base}", flush=True)
        print("=== Worker → urls.txt 取り込み ===", flush=True)
        pull_and_merge_from_worker(api_base)
    else:
        print("Worker 未設定。ローカル http://127.0.0.1:8080 では即取得できます", flush=True)

    print("=== 取得開始 ===", flush=True)
    rows = parse_urls_txt(URLS_PATH)
    if not rows:
        print("urls.txt にURLがありません", flush=True)
        return False
    print(f"対象: {len(rows)} 件", flush=True)

    ARCHIVE.mkdir(parents=True, exist_ok=True)
    data_dir = ARCHIVE / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    MEDIA.mkdir(parents=True, exist_ok=True)

    items = []
    for i, (url, folder) in enumerate(rows, 1):
        tid = extract_id(url) or ""
        print(f"[{i}/{len(rows)}] {tid}", flush=True)
        text, media = fetch_and_save_media(url, tid)
        items.append({
            "id": tid,
            "url": url,
            "folder": folder,
            "text": text,
            "media": media,
        })

    (data_dir / "bookmarks.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (data_dir / "folders.json").write_text(
        json.dumps(sorted({it["folder"] for it in items}), ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    (ARCHIVE / "index.html").write_text(inject_api_base(VIEWER_HTML), encoding="utf-8")

    # icon フォルダをコピー
    icon_src = ROOT / "icon"
    icon_dst = ARCHIVE / "icon"
    if icon_src.exists():
        if icon_dst.exists():
            shutil.rmtree(icon_dst)
        shutil.copytree(icon_src, icon_dst)
        print("icon/ をコピー", flush=True)
    print("archive/ 生成完了（メディアも保存）", flush=True)

    # Worker に同期（Pages 側で同じデータを見られるように）
    api_base = get_api_base()
    if api_base:
        print("=== Worker へ CDN画像つき同期 ===", flush=True)
        try:
            quick_push_cdn_to_worker(api_base)
        except Exception as e:
            print(f"quick_push失敗、fallback: {e}", flush=True)
            sync_bookmarks_to_worker(api_base)

    print("=== wrangler を探しています ===", flush=True)
    base = find_wrangler()
    if not base:
        print("wrangler が見つかりませんでした。ローカルの archive/ は生成済みです。", flush=True)
        return False
    print(f"使用: {' '.join(base)}", flush=True)

    print("=== wrangler login ===", flush=True)
    run_wrangler(base + ["login"])

    print("=== デプロイ ===", flush=True)
    ok = run_wrangler(base + [
        "pages", "deploy", "archive",
        "--project-name", "my-tweet-archive-cgv",
        "--commit-dirty=true"
    ])
    if ok:
        print("=== デプロイ完了 ===", flush=True)
        print("https://my-tweet-archive-cgv.pages.dev", flush=True)
    else:
        print("=== デプロイ失敗 ===", flush=True)
    return ok

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Tweet Archive")
        self.geometry("780x560")
        self.folders, self.items = load_catalog()
        if not self.folders:
            self.folders = [DEFAULT_FOLDER]

        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="フォルダ").pack(side="left")
        self.folder_var = tk.StringVar(value=self.folders[0])
        self.folder_combo = ttk.Combobox(
            top, textvariable=self.folder_var, values=self.folders, state="readonly", width=32
        )
        self.folder_combo.pack(side="left", padx=8)
        ttk.Button(top, text="フォルダ追加", command=self.add_folder).pack(side="left")

        mid = ttk.Frame(self, padding=10)
        mid.pack(fill="x")
        self.url_var = tk.StringVar()
        entry = ttk.Entry(mid, textvariable=self.url_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda e: self.add_url())
        ttk.Button(mid, text="URL追加", command=self.add_url).pack(side="left", padx=8)

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(body, columns=("folder", "url"), show="headings")
        self.tree.heading("folder", text="フォルダ")
        self.tree.heading("url", text="URL")
        self.tree.column("folder", width=160, stretch=False)
        self.tree.pack(fill="both", expand=True)

        bottom = ttk.Frame(self, padding=10)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="削除", command=self.delete_selected).pack(side="left")
        ttk.Button(bottom, text="保存", command=self.save).pack(side="left", padx=8)
        self.status = ttk.Label(bottom, text="起動中...")
        self.status.pack(side="left")

        self.refresh_list()
        self.auto_save()
        # ローカルサーバー起動（ブラウザから即取得できるように）
        self.server = start_local_server(8080)
        self.tunnel_proc = None
        if self.server:
            self.status.configure(text="http://127.0.0.1:8080 で即取得可")
            try:
                import webbrowser
                webbrowser.open("http://127.0.0.1:8080")
            except Exception:
                pass
            # Pages から urls.txt 直書き用トンネル
            def _tunnel():
                result = start_cloudflared_tunnel(8080)
                if not result:
                    return
                public_url, proc = result
                self.tunnel_proc = proc
                register_pc_with_worker(public_url)
                self.after(0, lambda: self.status.configure(
                    text="Pages連携ON " + public_url[:40]
                ))
            threading.Thread(target=_tunnel, daemon=True).start()
        self.after(500, self.auto_do_all)
        self.after(2000, self.poll_worker_sync)
        def _boot_cdn():
            api = get_api_base()
            if not api:
                return
            try:
                print("=== 起動時 Worker へ画像URL同期 ===", flush=True)
                quick_push_cdn_to_worker(api)
            except Exception as e:
                print(f"起動時CDN同期: {e}", flush=True)
        threading.Thread(target=_boot_cdn, daemon=True).start()

    def refresh_list(self):
        self.tree.delete(*self.tree.get_children())
        for it in reversed(self.items):
            self.tree.insert("", "end", values=(it.get("folder") or DEFAULT_FOLDER, it["url"]))

    def auto_save(self):
        write_urls_txt(self.items)
        write_catalog(self.folders, self.items)
        self.status.configure(text=f"保存済 {len(self.items)}件")
        # Pages/APK へ反映（裏で）
        self.push_to_worker_async()

    def save(self):
        self.auto_save()

    def push_to_worker_async(self):
        def work():
            api = get_api_base()
            if not api:
                return
            try:
                quick_push_cdn_to_worker(api, list(self.items))
                print("[GUI] Worker へ反映完了", flush=True)
            except Exception as e:
                print(f"[GUI] Worker 反映失敗: {e}", flush=True)
        threading.Thread(target=work, daemon=True).start()


    def poll_worker_sync(self):
        """Pages/Worker → urls.txt / GUI を高速同期（重い画像DLはしない）"""
        def work():
            api = get_api_base()
            if not api:
                self.after(8000, self.poll_worker_sync)
                return
            try:
                before = {(it.get("id"), it.get("folder")) for it in self.items}
                result = pull_and_merge_from_worker(api)
                folders, items = load_catalog()
                after = {(it.get("id"), it.get("folder")) for it in items}
                changed = before != after
                # 新規分だけ CDN URL を Worker に載せる（Pages画像用）
                if changed:
                    try:
                        quick_push_cdn_to_worker(api, items)
                    except Exception as e:
                        print(f"CDN push: {e}", flush=True)
                def apply():
                    self.folders = folders or self.folders
                    self.items = items
                    try:
                        self.folder_combo["values"] = self.folders
                    except Exception:
                        pass
                    self.refresh_list()
                    if changed:
                        self.status.configure(text=f"同期OK {len(self.items)}件")
                    self.after(5000, self.poll_worker_sync)
                self.after(0, apply)
            except Exception as e:
                print(f"poll_worker_sync: {e}", flush=True)
                self.after(8000, self.poll_worker_sync)
        threading.Thread(target=work, daemon=True).start()


    def add_folder(self):
        name = simpledialog.askstring("フォルダ追加", "名前:", parent=self)
        if name and name.strip() and name.strip() not in self.folders:
            self.folders.append(name.strip())
            self.folder_combo["values"] = self.folders
            self.folder_var.set(name.strip())
            self.auto_save()

    def add_url(self):
        raw = self.url_var.get().strip()
        if not raw:
            return
        added = 0
        for line in raw.replace(",", "\n").splitlines():
            url = normalize_url(line.strip())
            if not url:
                continue
            tid = extract_id(url) or ""
            folder = self.folder_var.get() or DEFAULT_FOLDER
            self.items = [it for it in self.items if it.get("id") != tid]
            self.items.append({"id": tid, "url": url, "folder": folder})
            added += 1
        if added:
            self.url_var.set("")
            self.refresh_list()
            self.auto_save()

    def delete_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        values = self.tree.item(sel[0], "values")
        if values:
            url = values[1]
            self.items = [it for it in self.items if it["url"] != url]
            self.refresh_list()
            self.auto_save()  # Worker へも push_to_worker_async

    def auto_do_all(self):
        self.status.configure(text="自動実行中...")
        def worker():
            ok = do_fetch_and_deploy()
            self.after(0, lambda: self.status.configure(
                text="配信完了" if ok else "配信失敗（cmd確認）"
            ))
        threading.Thread(target=worker, daemon=True).start()

def main():
    print("=== Tweet Archive 起動 ===", flush=True)
    App().mainloop()

if __name__ == "__main__":
    main()
