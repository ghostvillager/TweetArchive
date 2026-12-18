export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const cors = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
    };
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }

    const json = (obj, status = 200) =>
      new Response(JSON.stringify(obj), {
        status,
        headers: { "Content-Type": "application/json; charset=utf-8", ...cors },
      });

    const kv = env.TWEET_ARCHIVE;
    if (!kv) return json({ ok: false, error: "KV not bound" }, 500);

    const getState = async () => {
      const raw = await kv.get("state");
      let st;
      if (!raw) st = { bookmarks: [], tree: { name: "root", open: true, children: [] }, assignments: {} };
      else {
        try { st = JSON.parse(raw); } catch { st = { bookmarks: [], tree: { name: "root", open: true, children: [] }, assignments: {} }; }
      }
      st.pc_api_base = (await kv.get("pc_api_base")) || "";
      st.pc_online = false;
      if (st.pc_api_base) {
        try {
          const h = await fetch(st.pc_api_base.replace(/\/$/, "") + "/api/health", {
            signal: AbortSignal.timeout(2500),
          });
          st.pc_online = h.ok;
        } catch { st.pc_online = false; }
      }
      return st;
    };
    const putState = async (st) => {
      const copy = { ...st };
      delete copy.pc_api_base;
      delete copy.pc_online;
      await kv.put("state", JSON.stringify(copy));
    };

    const extractId = (text) => {
      const s = (text || "").trim();
      const m = s.match(/\/status\/(\d+)/);
      if (m) return m[1];
      if (/^\d+$/.test(s)) return s;
      return null;
    };

    const fetchTweet = async (tid) => {
      const api = `https://cdn.syndication.twimg.com/tweet-result?id=${tid}&lang=ja&token=x`;
      const r = await fetch(api, { headers: { "User-Agent": "Mozilla/5.0" } });
      if (!r.ok) throw new Error("syndication HTTP " + r.status);
      const data = await r.json();
      if (data.__typename === "TweetTombstone") return { text: "", media: [] };
      const text = data.text || "";
      let medias = data.mediaDetails || data.photos || [];
      if (!medias.length && data.entities && data.entities.media) medias = data.entities.media;
      if (!medias.length && data.extended_entities && data.extended_entities.media) medias = data.extended_entities.media;
      const media = [];
      for (const m of medias) {
        if (!m || typeof m !== "object") continue;
        let murl = m.media_url_https || m.media_url || m.url || "";
        const mtype = m.type || "photo";
        if (mtype === "video" || mtype === "animated_gif") {
          let vurl = murl;
          const variants = (m.video_info && m.video_info.variants) || [];
          const mp4s = variants.filter(v => v.content_type === "video/mp4" && v.url);
          mp4s.sort((a,b) => (b.bitrate || 0) - (a.bitrate || 0));
          if (mp4s.length) vurl = mp4s[0].url;
          if (vurl) media.push({ type: "video", path: vurl, url: vurl });
          continue;
        }
        if (!murl || (!murl.includes("pbs.twimg.com") && !murl.includes("twimg.com"))) continue;
        if (murl.includes("pbs.twimg.com") && !murl.includes("name=") && !murl.includes("format=")) murl += "?name=large";
        media.push({ type: "image", path: murl, url: murl });
      }
      return { text, media };
    };

    const proxyToPc = async (path, bodyObj) => {
      const base = (await kv.get("pc_api_base")) || "";
      if (!base) return null;
      try {
        const r = await fetch(base.replace(/\/$/, "") + path, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(bodyObj || {}),
          signal: AbortSignal.timeout(120000),
        });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) return { ok: false, error: data.error || ("PC HTTP " + r.status), via: "pc" };
        return { ...data, via: "pc" };
      } catch (e) {
        return { ok: false, error: String(e), via: "pc", offline: true };
      }
    };

    try {
      if (url.pathname === "/api/health" && request.method === "GET") {
        return json({ ok: true, service: "worker" });
      }

      if (url.pathname === "/api/register_pc" && request.method === "POST") {
        const body = await request.json();
        const pc = (body.url || "").trim().replace(/\/$/, "");
        if (!pc.startsWith("http")) return json({ ok: false, error: "url invalid" }, 400);
        await kv.put("pc_api_base", pc);
        return json({ ok: true, pc_api_base: pc });
      }

      if (url.pathname === "/api/unregister_pc" && request.method === "POST") {
        await kv.delete("pc_api_base");
        return json({ ok: true });
      }

      if (url.pathname === "/api/state" && request.method === "GET") {
        return json(await getState());
      }

      if (url.pathname === "/api/state" && request.method === "POST") {
        const body = await request.json();
        const st = await getState();
        if (body.tree) st.tree = body.tree;
        if (body.assignments) st.assignments = body.assignments;
        if (body.bookmarks) st.bookmarks = body.bookmarks;
        await putState(st);
        return json({ ok: true });
      }

      if (url.pathname === "/api/add" && request.method === "POST") {
        const body = await request.json();
        const proxied = await proxyToPc("/api/add", body);
        if (proxied && proxied.ok) {
          try {
            const st = await getState();
            const item = proxied.item;
            if (item) {
              st.bookmarks = (st.bookmarks || []).filter((b) => b.id !== item.id);
              st.bookmarks.push(item);
              st.assignments = st.assignments || {};
              st.assignments[item.id] = item.folder || body.folder || "未分類";
              await putState(st);
            }
          } catch (e) {}
          return json(proxied);
        }
        const raw = (body.url || "").trim();
        const folder = (body.folder || "未分類").trim() || "未分類";
        const tid = extractId(raw);
        if (!tid) return json({ ok: false, error: "URL不正" }, 400);
        const twUrl = raw.startsWith("http") ? raw.split("?")[0].split("#")[0] : `https://x.com/i/status/${tid}`;
        const { text, media } = await fetchTweet(tid);
        const item = { id: tid, url: twUrl, folder, text, media };
        const st = await getState();
        st.bookmarks = (st.bookmarks || []).filter((b) => b.id !== tid);
        st.bookmarks.push(item);
        st.assignments = st.assignments || {};
        st.assignments[tid] = folder;
        if (!st.tree) st.tree = { name: "root", open: true, children: [] };
        const ensureFolder = (name) => {
          const parts = String(name).split("/").filter(Boolean);
          let node = st.tree;
          for (const p of parts) {
            if (!node.children) node.children = [];
            let ch = node.children.find((x) => x.name === p);
            if (!ch) { ch = { name: p, open: true, children: [] }; node.children.push(ch); }
            node = ch;
          }
        };
        ensureFolder(folder);
        await putState(st);
        return json({
          ok: true,
          item,
          via: "worker",
          warning: "PCオフラインのため urls.txt には未反映",
        });
      }

      if (url.pathname === "/api/move" && request.method === "POST") {
        const body = await request.json();
        const proxied = await proxyToPc("/api/move", body);
        if (proxied && proxied.ok) {
          try {
            const st = await getState();
            const tid = String(body.id || "");
            const folder = (body.folder || "未分類").trim() || "未分類";
            for (const b of st.bookmarks || []) {
              if (b.id === tid) b.folder = folder;
            }
            st.assignments = st.assignments || {};
            st.assignments[tid] = folder;
            await putState(st);
          } catch (e) {}
          return json(proxied);
        }
        const tid = String(body.id || "");
        const folder = (body.folder || "未分類").trim() || "未分類";
        if (!tid) return json({ ok: false, error: "id空" }, 400);
        const st = await getState();
        let found = false;
        for (const b of st.bookmarks || []) {
          if (b.id === tid) { b.folder = folder; found = true; }
        }
        if (!found) return json({ ok: false, error: "not found" }, 404);
        st.assignments = st.assignments || {};
        st.assignments[tid] = folder;
        await putState(st);
        return json({ ok: true, via: "worker" });
      }

      if (url.pathname === "/api/delete" && request.method === "POST") {
        const body = await request.json();
        const proxied = await proxyToPc("/api/delete", body);
        if (proxied && proxied.ok) {
          // still update KV for Pages
        }
        const ids = new Set((body.ids || []).map(String).filter(Boolean));
        let folders = (body.folders || []).map(String).filter(Boolean);
        folders.sort((a, b) => b.length - a.length);
        const st = await getState();
        st.bookmarks = (st.bookmarks || []).filter((b) => {
          if (ids.has(String(b.id))) return false;
          const f = b.folder || "";
          for (const fp of folders) {
            if (f === fp || f.startsWith(fp + "/")) return false;
          }
          return true;
        });
        st.assignments = st.assignments || {};
        for (const id of ids) delete st.assignments[id];
        for (const id of Object.keys(st.assignments)) {
          const f = st.assignments[id] || "";
          for (const fp of folders) {
            if (f === fp || f.startsWith(fp + "/")) {
              delete st.assignments[id];
              break;
            }
          }
        }
        const removeFromTree = (node, parts) => {
          if (!parts.length || !node.children) return;
          if (parts.length === 1) {
            node.children = node.children.filter((c) => c.name !== parts[0]);
            return;
          }
          const ch = (node.children || []).find((c) => c.name === parts[0]);
          if (ch) removeFromTree(ch, parts.slice(1));
        };
        if (!st.tree) st.tree = { name: "root", open: true, children: [] };
        for (const fp of folders) {
          removeFromTree(st.tree, fp.split("/").filter(Boolean));
        }
        await putState(st);
        return json({ ok: true, deleted_ids: [...ids], deleted_folders: folders, via: (proxied && proxied.ok) ? "pc+worker" : "worker" });
      }

      if (url.pathname === "/api/sync" && request.method === "POST") {
        const body = await request.json();
        const st = await getState();
        if (Array.isArray(body.bookmarks)) st.bookmarks = body.bookmarks;
        if (body.tree) st.tree = body.tree;
        if (body.assignments) st.assignments = body.assignments;
        await putState(st);
        return json({ ok: true, count: (st.bookmarks || []).length });
      }

      return json({ ok: false, error: "not found", path: url.pathname }, 404);
    } catch (e) {
      return json({ ok: false, error: String(e) }, 500);
    }
  },
};
