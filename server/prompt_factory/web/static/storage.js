/* Moving where Forge keeps things: the Storage pane (owner), the folder picker,
 * and the "moving files" window that EVERY signed-in page shows.
 *
 * The server is the single source of truth. Each page asks /api/storage/status
 * (tiny) and draws the window from that, so after F5 the window is back at once
 * and everybody sees the same thing. No page remembers anything itself.
 */
(function () {
  "use strict";

  const $ = (s, r) => (r || document).querySelector(s);
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const toast = (m, kind) => { try { skToast(m, kind); } catch (_) { alert(m); } };

  async function call(path, opts) {
    const r = await fetch(path, {
      headers: { "Content-Type": "application/json" }, ...(opts || {}),
    });
    const text = await r.text();
    let data;
    try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { detail: text }; }
    if (!r.ok) {
      const msg = data.detail || data.error || r.statusText;
      const e = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      e.status = r.status;
      throw e;
    }
    return data;
  }
  const post = (p, b) => call(p, { method: "POST", body: JSON.stringify(b || {}) });

  // ── formatting ─────────────────────────────────────────────────────
  function gb(n) {
    if (n == null) return "?";
    if (n >= 1e12) return (n / 1e12).toFixed(2) + " TB";
    if (n >= 1e9) return (n / 1e9).toFixed(1) + " GB";
    if (n >= 1e6) return (n / 1e6).toFixed(0) + " MB";
    return Math.max(0, Math.round(n / 1e3)) + " KB";
  }
  function eta(s) {
    if (s == null || !isFinite(s)) return "";
    if (s < 60) return "less than a minute left";
    if (s < 3600) return "about " + Math.round(s / 60) + " min left";
    return "about " + (s / 3600).toFixed(1) + " h left";
  }
  const num = (n) => Number(n || 0).toLocaleString();

  /* Thousands of small files take far longer than their bytes suggest, so progress and the time
   * left are measured as "work": bytes at ~100 MB/s plus ~15 ms per file (same as the server). */
  const work = (b, f) => (b || 0) / 1e8 + (f || 0) * 0.015;

  function progressOf(st) {
    let pct = st.percent || 0;
    let etaS = st.eta_s;
    if (st.active && st.phase === "copying") {
      const total = Math.max(1e-9, work(st.bytes_total, st.files_total));
      const done = work(st.bytes_done, st.files_done);
      pct = Math.max(pct, 3 + 87 * Math.min(1, done / total));
      const now = Date.now() / 1000;
      if (st.id !== sampleJob) { sampleJob = st.id; samples = []; }
      samples.push([now, done]);
      while (samples.length > 2 && now - samples[0][0] > 15) samples.shift();
      const dt = now - samples[0][0];
      const rate = dt > 2 ? (done - samples[0][1]) / dt : 0;
      etaS = rate > 1e-6 ? Math.round(Math.max(0, total - done) / rate) : null;
    }
    return { pct, etaS };
  }
  // ═══════════════════ THE PROGRESS WINDOW (everyone) ═══════════════════
  let overlay = null;
  let samples = [];                // [time, work done] while a move runs, for a steady time-left figure
  let sampleJob = "";
  let last = null;
  let timer = null;
  let failedPolls = 0;

  function buildOverlay() {
    const o = el("div", "sf-ov");
    o.id = "sfOverlay";
    o.hidden = true;
    o.setAttribute("role", "alertdialog");
    o.setAttribute("aria-live", "polite");
    o.innerHTML =
      '<div class="sf-card">' +
      '  <img class="sf-chibi" src="/static/img/mascot_working.webp" alt="" onerror="this.remove()">' +
      '  <div class="sf-titlerow">' +
      '    <img class="sf-sigil" src="/static/img/evolve_sigil.webp" alt="" onerror="this.remove()">' +
      '    <div><div class="sf-title" id="sfTitle">Moving files…</div>' +
      '    <div class="sf-sub" id="sfSub"></div></div>' +
      '  </div>' +
      '  <div class="sf-bar"><i id="sfBar"></i></div>' +
      '  <div class="sf-pct" id="sfPct"></div>' +
      '  <div class="sf-stats" id="sfStats"></div>' +
      '  <div class="sf-owner" id="sfOwner" hidden></div>' +
      '  <ul class="sf-notes" id="sfNotes" hidden></ul>' +
      '  <div class="sf-note">Forge is busy and paused. Please wait, you do not need to do anything.</div>' +
      '  <div class="sf-actions" id="sfActions"></div>' +
      '</div>';
    document.body.appendChild(o);
    return o;
  }

  function renderOverlay(st) {
    if (!overlay) overlay = buildOverlay();
    const finished = !st.active;
    overlay.classList.toggle("sf-done", finished && st.phase === "done");
    overlay.classList.toggle("sf-bad", finished && (st.failed || st.cancelled));
    $("#sfTitle", overlay).textContent = finished
      ? (st.phase === "done" ? "All done" : st.cancelled ? "Move cancelled" : "The move stopped")
      : (st.label ? "Moving: " + st.label : "Moving files…");
    $("#sfSub", overlay).textContent = finished ? (st.message || "") : (st.title || st.message || "");
    const prog = progressOf(st);
    $("#sfBar", overlay).style.width = Math.max(2, Math.min(100, prog.pct)) + "%";
    $("#sfPct", overlay).textContent = prog.pct.toFixed(0) + "%";
    const bits = [];
    if (st.bytes_total) bits.push(gb(st.bytes_done || 0) + " of " + gb(st.bytes_total));
    if (st.files_total) bits.push(num(st.files_done) + " / " + num(st.files_total) + " files");
    if (st.active && st.speed_bps > 1e5) bits.push((st.speed_bps / 1e6).toFixed(0) + " MB/s");
    if (st.active && prog.etaS != null) bits.push(eta(prog.etaS));
    else if (st.active && st.phase === "copying") bits.push("working out the time left…");
    $("#sfStats", overlay).textContent = bits.join("  ·  ");
    const own = $("#sfOwner", overlay);
    if (st.owner && (st.src || st.dst)) {
      own.hidden = false;
      own.textContent = "";
      own.append(el("div", null, "From  " + (st.src || "")), el("div", null, "To      " + (st.dst || "")));
      if (st.active && st.current) own.append(el("div", "sf-cur", st.current));
      if (st.error && st.failed) own.append(el("div", "sf-err", st.error));
    } else {
      own.hidden = true;
    }
    const notes = $("#sfNotes", overlay);
    const list = (st.owner && finished && st.notes) ? st.notes : [];
    notes.hidden = !list.length;
    notes.textContent = "";
    list.forEach((n) => notes.appendChild(el("li", null, n)));
    $(".sf-note", overlay).hidden = finished;
    const acts = $("#sfActions", overlay);
    acts.textContent = "";
    if (st.owner && st.active && st.can_cancel) {
      const b = el("button", "danger", "Cancel the move");
      b.onclick = async () => {
        if (!confirm("Cancel the move? Nothing is changed; the old place stays as it is.")) return;
        try { await post("/api/storage/cancel"); } catch (e) { toast(e.message); }
      };
      acts.appendChild(b);
    }
    if (st.owner && finished) {
      const b = el("button", "primary", "Close");
      b.onclick = async () => {
        try { await post("/api/storage/dismiss"); } catch (_) {}
        overlay.hidden = true;
        document.body.classList.remove("sf-moving");
        poll();
        if (window.sfStorageRefresh) window.sfStorageRefresh();
      };
      acts.appendChild(b);
    }
    overlay.hidden = false;
    document.body.classList.add("sf-moving");
  }

  async function poll() {
    clearTimeout(timer);
    let delay = 20000;
    try {
      const st = await call("/api/storage/status");
      failedPolls = 0;
      const wasShown = last && last.show;
      last = st;
      if (st.show) {
        renderOverlay(st);
        delay = 1000;
      } else {
        if (overlay) overlay.hidden = true;
        document.body.classList.remove("sf-moving");
        if (wasShown && window.sfStorageRefresh) window.sfStorageRefresh();
      }
      if (st.active) delay = 1000;
    } catch (e) {
      failedPolls += 1;
      if (e.status === 401) return;                  // signed out: the login redirect handles it
      delay = last && last.show ? 2000 : 20000;      // Forge restarting: keep trying quickly
      if (overlay && !overlay.hidden && failedPolls > 2) {
        $("#sfSub", overlay).textContent = "Waiting for Forge to answer…";
      }
    }
    timer = setTimeout(poll, delay);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) poll();                    // a hidden tab asks nothing; wake up at once
  });
  function startPolling() {
    poll();
    // a hidden tab should not ask at all
    setInterval(() => { if (document.hidden) clearTimeout(timer); }, 5000);
  }

  // ═══════════════════ THE FOLDER PICKER (owner) ═══════════════════
  const looksLikePath = (v) => /^[A-Za-z]:[\\/]/.test(v) || /^[A-Za-z]:$/.test(v) || v.startsWith("\\\\") || v.startsWith("/");

  function pickFolder(startPath, title) {
    return new Promise((resolve) => {
      const m = el("div", "sf-modal");
      const box = el("div", "sf-box");
      m.appendChild(box);
      box.appendChild(el("h3", null, title || "Pick a folder"));
      const crumb = el("div", "sf-crumb");
      const filter = el("input", "sf-filter");
      filter.type = "search";
      filter.placeholder = "Type to filter this list… or paste a full path and press Enter";
      filter.autocomplete = "off";
      filter.spellcheck = false;
      const count = el("div", "sf-count");
      const list = el("div", "sf-list");
      const info = el("div", "sf-picked");
      const foot = el("div", "sf-foot");
      const bNew = el("button", null, "📁 New folder");
      const bOk = el("button", "primary", "Use this folder");
      const bNo = el("button", null, "Cancel");
      foot.append(bNew, el("span", "sf-grow"), bNo, bOk);
      box.append(crumb, filter, count, list, info, foot);
      document.body.appendChild(m);
      let cur = "";
      let rows = [];                     // what the current view lists: {ico, name, meta, path}

      const close = (v) => { m.remove(); document.removeEventListener("keydown", onKey); resolve(v); };
      const onKey = (e) => { if (e.key === "Escape" && document.activeElement !== filter) close(null); };
      document.addEventListener("keydown", onKey);
      bNo.onclick = () => close(null);
      m.addEventListener("mousedown", (e) => { if (e.target === m) close(null); });
      bOk.onclick = () => { if (cur) close(cur); };
      bNew.onclick = async () => {
        if (!cur) { toast("Open a drive first"); return; }
        const name = prompt("Name for the new folder:");
        if (!name) return;
        try { const r = await post("/api/storage/mkdir", { parent: cur, name }); await open(r.path); }
        catch (e) { toast(e.message); }
      };

      // ── the filter box: narrows the list as you type; Enter opens the first match, or goes to a pasted path ──
      const shown = () => {
        const q = filter.value.trim().toLowerCase();
        return q && !looksLikePath(filter.value.trim()) ? rows.filter((r) => r.name.toLowerCase().includes(q)) : rows;
      };
      function render() {
        const vis = shown();
        list.textContent = "";
        vis.forEach((r) => {
          const row = el("div", "sf-row");
          row.append(el("span", "sf-ico", r.ico), el("span", "sf-name", r.name));
          if (r.meta) row.append(el("span", "sf-meta", r.meta));
          row.onclick = () => open(r.path);
          list.appendChild(row);
        });
        const q = filter.value.trim();
        if (!rows.length) {
          list.appendChild(el("div", "sf-empty", cur ? "No folders here. Use “New folder”, or use this one." : "No drives found."));
        } else if (!vis.length) {
          list.appendChild(el("div", "sf-empty", "Nothing matches “" + q + "”."));
        }
        count.textContent = rows.length > 6 ? (q && !looksLikePath(q) ? vis.length + " of " + rows.length + " match" : rows.length + " folders") : "";
        const firstRow = list.querySelector(".sf-row");
        list.querySelectorAll(".sf-row").forEach((r) => r.classList.remove("sf-first"));
        if (q && firstRow && !looksLikePath(q)) firstRow.classList.add("sf-first");
      }
      filter.addEventListener("input", render);
      filter.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          const v = filter.value.trim();
          if (!v) return;
          if (looksLikePath(v)) { open(v); return; }
          const first = shown()[0];
          if (first) open(first.path);
        } else if (e.key === "Escape") {
          e.preventDefault();
          if (filter.value) { filter.value = ""; render(); } else { close(null); }
        }
      });

      async function open(path) {
        let d;
        try { d = await call("/api/storage/browse?path=" + encodeURIComponent(path || "")); }
        catch (e) { toast(e.message); return; }
        cur = d.path || "";
        filter.value = "";
        crumb.textContent = "";
        const up = el("button", "sf-up", "⬆ Up");
        up.disabled = !cur;
        up.onclick = () => open(d.parent || "");
        const home = el("button", "sf-up", "💾 Drives");
        home.onclick = () => open("");
        crumb.append(home, up, el("span", "sf-path", cur || "This PC"));
        if (!cur) {
          rows = (d.drives || []).map((dr) => ({
            ico: dr.kind === "removable" ? "🔌" : dr.kind === "network" ? "🌐" : "💾",
            name: dr.name, path: dr.path,
            meta: dr.kind === "network" ? "network (slow)" :
              (dr.free != null ? gb(dr.free) + " free of " + gb(dr.total) : "") + (dr.kind === "removable" ? "  ·  removable" : ""),
          }));
          info.textContent = "Pick a drive, then a folder on it.";
          bOk.disabled = true; bNew.disabled = true;
        } else {
          rows = (d.folders || []).map((f) => ({ ico: f.link ? "🔗" : "📁", name: f.name, path: f.path, meta: "" }));
          const wholeDrive = /^[A-Za-z]:[\\/]?$/.test(cur) || cur === "/";
          info.textContent = wholeDrive
            ? "This is the whole drive. Open a folder, or press “New folder” to make one, then use that."
            : "Selected: " + cur + (d.free != null ? "   ·   " + gb(d.free) + " free on this drive" : "");
          bOk.disabled = wholeDrive; bNew.disabled = false;
        }
        render();
        filter.focus();
      }
      open(startPath || "");
    });
  }

  // ═══════════════════ ASK, THEN GO ═══════════════════
  function confirmMove(target, pf) {
    return new Promise((resolve) => {
      const m = el("div", "sf-modal");
      const box = el("div", "sf-box sf-confirm");
      m.appendChild(box);
      box.appendChild(el("h3", null, "Move " + target.label.toLowerCase() + "?"));
      const grid = el("div", "sf-grid");
      const rowOf = (k, v) => { grid.append(el("div", "sf-k", k), el("div", "sf-v", v)); };
      rowOf("From", pf.src);
      rowOf("To", pf.dst);
      rowOf("Size", gb(pf.bytes) + "  ·  " + num(pf.files) + " files");
      if (pf.free != null) rowOf("Room there", gb(pf.free) + " free");
      rowOf("How", pf.nested ? "Instant: moved into the new folder, nothing is copied"
        : pf.merge ? "Added to what is already there (nothing is overwritten), then every file is checked"
        : pf.same_volume ? "Same drive: instant, nothing is copied" : "Copy, then check every file");
      box.appendChild(grid);
      (pf.errors || []).forEach((e) => box.appendChild(el("div", "sf-bad-line", "⛔ " + e)));
      (pf.warnings || []).forEach((w) => box.appendChild(el("div", "sf-warn-line", "⚠ " + w)));
      const del = el("label", "sf-chk");
      const cDel = el("input"); cDel.type = "checkbox"; cDel.checked = true;
      del.append(cDel, document.createTextNode(" Delete the old copy once everything is checked (frees the space)"));
      const lnk = el("label", "sf-chk");
      const cLnk = el("input"); cLnk.type = "checkbox"; cLnk.checked = !!pf.default_link;
      lnk.append(cLnk, document.createTextNode(" Leave a link at the old place, so old paths keep working"));
      if (!pf.nested) box.append(del, lnk);
      box.appendChild(el("div", "sf-safe",
        "Nothing is deleted until the new copy has been checked. If anything goes wrong the old place stays exactly as it is."));
      const foot = el("div", "sf-foot");
      const bNo = el("button", null, "Cancel");
      const bGo = el("button", "primary", "Start moving");
      bGo.disabled = !pf.ok;
      foot.append(el("span", "sf-grow"), bNo, bGo);
      box.appendChild(foot);
      document.body.appendChild(m);
      const close = (v) => { m.remove(); resolve(v); };
      bNo.onclick = () => close(null);
      bGo.onclick = () => close({ delete_old: !pf.nested && cDel.checked, leave_link: !pf.nested && cLnk.checked });
    });
  }

  async function startMove(target, dest, opts) {
    try {
      await post("/api/storage/start", { target: target.key, dest, ...(opts || {}) });
    } catch (e) { toast(e.message, "bad"); return; }
    poll();
  }

  async function changeLocation(target) {
    const dest = await pickFolder(target.path ? target.path : "", "Where should the " + target.label.toLowerCase() + " live?");
    if (!dest) return;
    let pf;
    try { pf = await post("/api/storage/preflight", { target: target.key, dest }); }
    catch (e) { toast(e.message, "bad"); return; }
    const opts = await confirmMove(target, pf);
    if (!opts) return;
    startMove(target, pf.dst, opts);
  }

  // ═══════════════════ THE STORAGE PANE (owner) ═══════════════════
  let paneTimer = null;

  async function loadPane() {
    const pane = $("#vault-storage");
    if (!pane) return;
    let d;
    try { d = await call("/api/storage/targets"); }
    catch (e) { pane.textContent = e.message; return; }
    clearTimeout(paneTimer);
    pane.textContent = "";
    const head = el("div", "scene-box vault-box");
    head.append(el("h3", "vault-h", "🗄 Storage"),
      el("p", "hint", "Move where Forge keeps its files. Forge copies everything, checks it, then switches over by itself. " +
        "Everyone sees a progress window while it happens, and the queue is held."));
    pane.appendChild(head);
    const st = d.state || {};
    if (!st.active && st.show && (st.failed || st.cancelled)) {
      const warn = el("div", "scene-box vault-box sf-lastbad");
      warn.append(el("b", null, st.cancelled ? "The last move was cancelled" : "The last move did not finish"),
        el("div", null, st.message || ""), el("div", "sf-muted", (st.src || "") + "  →  " + (st.dst || "")));
      const again = el("button", "primary", "Run it again (carries on where it stopped)");
      again.onclick = () => {
        const t = (d.targets || []).find((x) => x.key === st.target);
        if (t) startMove(t, st.dst, { delete_old: !!st.delete_old, leave_link: !!st.leave_link });
      };
      warn.appendChild(again);
      pane.appendChild(warn);
    }
    let measuring = false;
    (d.targets || []).forEach((t) => {
      if (t.measuring) measuring = true;
      const card = el("div", "scene-box vault-box sf-target");
      const top = el("div", "sf-ttop");
      top.append(el("b", "sf-tname", t.label), el("span", "sf-grow"));
      const btn = el("button", "primary", "Move…");
      btn.onclick = () => changeLocation(t);
      top.appendChild(btn);
      card.append(top, el("div", "sf-muted", t.blurb), el("div", "sf-tpath", t.path));
      const meta = [];
      meta.push(t.measuring ? "measuring…" : (t.bytes != null ? gb(t.bytes) + "  ·  " + num(t.files) + " files" : "size unknown"));
      if (t.free != null) meta.push(t.drive + " " + gb(t.free) + " free of " + gb(t.total));
      if (t.kind === "removable") meta.push("removable drive");
      if (t.is_link) meta.push("this path is a link");
      if (!t.exists) meta.push("folder missing");
      card.appendChild(el("div", "sf-tmeta", meta.join("   ·   ")));
      pane.appendChild(card);
    });
    if (measuring) paneTimer = setTimeout(loadPane, 2500);     // sizes are worked out in the background
  }
  window.sfStorageRefresh = () => { if ($("#vault-storage") && $("#vault-storage").classList.contains("active")) loadPane(); };

  async function initOwner() {
    let me;
    try { me = await call("/api/auth/me"); } catch (_) { return; }
    if (me.role !== "owner") return;
    try { await call("/api/storage/status"); }
    catch (e) { if (e.status === 404) return; }       // an older server without these routes: stay hidden
    const rail = $("#railStorage");
    if (rail) {
      rail.style.display = "";
      rail.addEventListener("click", loadPane);
    }
    try { if (localStorage.getItem("pf_vault_pane") === "storage") loadPane(); } catch (_) {}
  }

  function init() {
    startPolling();
    initOwner();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
