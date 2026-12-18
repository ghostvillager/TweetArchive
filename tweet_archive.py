#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tweet_archive.py

本文・画像・動画をカレントの archive/ に保存。
メディアは実際にダウンロードして media/ フォルダに置く。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.request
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
    """syndication で本文取得 + メディアを media/ に保存"""
    api = f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&lang=ja&token=x"
    text = ""
    media_local = []
    try:
        req = urllib.request.Request(api, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        if data.get("__typename") == "TweetTombstone":
            print(f"  削除済み or 非公開 {tid}", flush=True)
            return "", []
        text = data.get("text") or ""
        medias = data.get("mediaDetails") or data.get("photos") or []

        MEDIA.mkdir(parents=True, exist_ok=True)
        for idx, m in enumerate(medias):
            if not isinstance(m, dict):
                continue
            murl = m.get("media_url_https") or m.get("url") or ""
            if not murl or "pbs.twimg.com" not in murl:
                continue
            # 大きいサイズを優先
            if "?format=" not in murl and "name=" not in murl:
                murl = murl + "?name=large"
            ext = ".jpg"
            mtype = m.get("type") or "photo"
            if mtype == "video" or murl.endswith(".mp4"):
                ext = ".mp4"
            elif murl.endswith(".png"):
                ext = ".png"
            elif murl.endswith(".gif"):
                ext = ".gif"
            fname = f"{tid}_{idx}{ext}"
            dest = MEDIA / fname
            if download_file(murl, dest):
                media_local.append({
                    "type": "video" if ext == ".mp4" else "image",
                    "path": f"media/{fname}",
                })
    except Exception as e:
        print(f"  取得失敗 {tid}: {e}", flush=True)
    return text, media_local

VIEWER_HTML = r"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Tweet Archive</title>
<style>
*{box-sizing:border-box}
body{font-family:"Segoe UI",Tahoma,sans-serif;margin:0;background:#f0f0f0;color:#222}
.toolbar{display:flex;align-items:center;gap:8px;padding:4px 8px;background:#e0e0e0;border-bottom:1px solid #bbb;position:sticky;top:0;z-index:30}
.toolbar button{background:#fff;border:1px solid #999;padding:3px 10px;cursor:pointer;border-radius:2px;font-size:13px}
.container{display:flex}
.sidebar{width:180px;min-width:180px;background:#fff;border-right:1px solid #ccc;height:calc(100vh - 33px);overflow:auto;position:sticky;top:33px;padding:4px 0}
.sidebar .item{display:flex;align-items:center;gap:4px;padding:3px 8px;cursor:pointer;font-size:13px;user-select:none}
.sidebar .item:hover{background:#e5f3ff}
.sidebar .item.active{background:#cce8ff}
.sidebar img{width:16px;height:16px}
.tri{width:12px;display:inline-block;font-size:10px;color:#666}
.main{flex:1;padding:8px 8px 8px 12px}
.timeline{width:100%;max-width:520px}
.tweet{background:#fff;margin:0 0 8px 0;padding:8px;border:1px solid #ccc;border-radius:3px}
.tweet .text{white-space:pre-wrap;line-height:1.35;font-size:13px;border:1px solid #e0e0e0;padding:6px;background:#fafafa;border-radius:2px;margin-bottom:6px}
.media{display:flex;flex-wrap:wrap;gap:4px}
.media img,.media video{max-width:100%;max-height:240px;border-radius:2px}
.ctx{position:fixed;background:#fff;border:1px solid #aaa;box-shadow:2px 2px 4px rgba(0,0,0,.2);z-index:100;display:none;min-width:140px}
.ctx div{padding:4px 12px;cursor:pointer;font-size:13px}
.ctx div:hover{background:#e5f3ff}
@media (max-width:700px){
  .container{flex-direction:column}
  .sidebar{width:100%;min-width:0;height:auto;position:static;display:flex;overflow-x:auto;border-right:0;border-bottom:1px solid #ccc}
  .main{padding:6px}
  .timeline{max-width:100%}
}
</style></head>
<body>
<div class="toolbar">
  <button onclick="location.reload()">↻ 更新</button>
  <span style="margin-left:6px;font-weight:bold">Tweet Archive</span>
</div>
<div class="container">
  <div class="sidebar" id="menu" oncontextmenu="showCtx(event)"></div>
  <div class="main">
    <div class="timeline" id="content"></div>
  </div>
</div>
<div class="ctx" id="ctx">
  <div onclick="alert('フォルダ追加はPCの tweet_archive.py で行ってください')">新しいフォルダ</div>
  <div onclick="alert('削除はPC側で')">削除</div>
  <div onclick="alert('コピー')">コピー</div>
  <div onclick="alert('貼り付け')">貼り付け</div>
</div>
<script>
let all=[],current="all";
async function load(){
  const r=await fetch("data/bookmarks.json?"+Date.now());
  all=await r.json();
  const fs=["all",...new Set(all.map(x=>x.folder||"未分類"))];
  const menu=document.getElementById("menu");
  menu.innerHTML="";
  fs.forEach(f=>{
    const div=document.createElement("div");
    div.className="item";
    div.innerHTML=`<span class="tri">▶</span><img src="icon/folder.ico" onerror="this.style.display=\'none\'"> <span>${f==="all"?"すべて":f}</span>`;
    div.onclick=()=>{current=f;render()};
    menu.appendChild(div);
  });
  render();
}
function render(){
  document.querySelectorAll(".sidebar .item").forEach(el=>{
    const name=el.querySelectorAll("span")[1].textContent;
    el.classList.toggle("active",(name==="すべて"&&current==="all")||name===current);
  });
  const content=document.getElementById("content");
  const items=current==="all"?all:all.filter(x=>(x.folder||"未分類")===current);
  const valid=items.filter(it=>(it.text&&it.text.trim())||(it.media&&it.media.length));
  content.innerHTML=valid.map(it=>{
    let media="";
    (it.media||[]).forEach(m=>{
      if(m.type==="video") media+=`<video src="${m.path}" controls style="max-width:100%"></video>`;
      else media+=`<img src="${m.path}" loading="lazy">`;
    });
    const textHtml=it.text?`<div class="text">${it.text.replace(/</g,"<")}</div>`:"";
    return `<div class="tweet">${textHtml}<div class="media">${media}</div></div>`;
  }).join("")||"<p style='color:#888;padding:12px'>なし</p>";
}
function showCtx(e){
  e.preventDefault();
  const c=document.getElementById("ctx");
  c.style.left=e.pageX+"px";
  c.style.top=e.pageY+"px";
  c.style.display="block";
}
document.addEventListener("click",()=>document.getElementById("ctx").style.display="none");
load();
</script></body></html>"""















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

    (data_dir / "bookmarks.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    (data_dir / "folders.json").write_text(json.dumps(sorted({it["folder"] for it in items}), ensure_ascii=False, indent=2), encoding="utf-8")
    (ARCHIVE / "index.html").write_text(VIEWER_HTML, encoding="utf-8")
    # icon フォルダをコピー
    icon_src = ROOT / "icon"
    icon_dst = ARCHIVE / "icon"
    if icon_src.exists():
        if icon_dst.exists():
            shutil.rmtree(icon_dst)
        shutil.copytree(icon_src, icon_dst)
        print("icon/ をコピー", flush=True)
    print("archive/ 生成完了（メディアも保存）", flush=True)

    print("=== wrangler を探しています ===", flush=True)
    base = find_wrangler()
    if not base:
        print("wrangler が見つかりませんでした。", flush=True)
        return False
    print(f"使用: {' '.join(base)}", flush=True)

    print("=== wrangler login ===", flush=True)
    run_wrangler(base + ["login"])

    print("=== デプロイ ===", flush=True)
    ok = run_wrangler(base + ["pages", "deploy", "archive", "--project-name", "my-tweet-archive-cgv", "--commit-dirty=true"])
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
        self.folder_combo = ttk.Combobox(top, textvariable=self.folder_var, values=self.folders, state="readonly", width=32)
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
        self.after(500, self.auto_do_all)

    def refresh_list(self):
        self.tree.delete(*self.tree.get_children())
        for it in reversed(self.items):
            self.tree.insert("", "end", values=(it.get("folder") or DEFAULT_FOLDER, it["url"]))

    def auto_save(self):
        write_urls_txt(self.items)
        write_catalog(self.folders, self.items)
        self.status.configure(text=f"保存済 {len(self.items)}件")

    def save(self):
        self.auto_save()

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
            self.auto_save()

    def auto_do_all(self):
        self.status.configure(text="自動実行中...")
        def worker():
            ok = do_fetch_and_deploy()
            self.after(0, lambda: self.status.configure(text="配信完了" if ok else "配信失敗（cmd確認）"))
        threading.Thread(target=worker, daemon=True).start()

def main():
    print("=== Tweet Archive 起動 ===", flush=True)
    App().mainloop()

if __name__ == "__main__":
    main()
