/* Multi-user layer: who am I, what may I see, the Shared tab, the People panel.
 *
 * Loaded after app.js and uses its helpers ($, $$, api, escapeHtml, skToast,
 * galleryItems, selected, _lbCurrentItem). The server decides what is allowed;
 * this file only hides what would be refused anyway and adds the new screens.
 * If it cannot reach the server it hides EVERYTHING (see lockDown) — the page
 * ships with the owner UI visible, so failing open would show owner controls.
 */
(function () {
  "use strict";

  let ME = null;
  const esc = (s) => (typeof escapeHtml === "function" ? escapeHtml(String(s ?? ""))
    : String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])));
  const toast = (m, kind) => { try { skToast(m, kind); } catch (_) { alert(m); } };
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "");
  const isOwner = () => ME && ME.role === "owner";

  async function call(path, opts) {
    return api(path, opts);
  }
  const post = (path, body) => call(path, { method: "POST", body: JSON.stringify(body || {}) });
  const put = (path, body) => call(path, { method: "PUT", body: JSON.stringify(body || {}) });

  // ── start-up ────────────────────────────────────────────────────────
  async function init() {
    // One retry first: a single blip should not blank the page.
    try { ME = await call("/api/auth/me"); } catch (_) {
      await new Promise((r) => setTimeout(r, 1500));
      try { ME = await call("/api/auth/me"); } catch (__) { lockDown(); return; }
    }
    document.body.dataset.role = ME.role;
    // These stay hidden until the server answers /api/auth/me (older servers don't).
    const shTab = $("#tabBtnShared"); if (shTab) shTab.style.display = "";
    const peopleRail = $("#railPeople"); if (peopleRail && ME.role === "owner") peopleRail.style.display = "";
    wireUsersHeaderBtn();
    applyTabs();
    buildWhoChip();
    buildViewAsBanner();
    wireSharedTab();
    wireShareButtons();
    if (isOwner()) wirePeoplePane();
    else {
      const rail = document.getElementById("railPeople");
      if (rail) rail.style.display = "none";
    }
    pollInbox();
    setInterval(pollInbox, 60000);
    if (!isOwner()) queueBusyNote();
  }

  /* The server did not say who this is — normally because the Forge is
     unreachable (VPN down, server restarting) while a cached page shell is
     still on screen. Everything ships VISIBLE in index.html and applyTabs()
     hides whatever the account may not have, so bailing out of init() used to
     leave the full OWNER UI showing to whoever was sitting there. Fail closed
     instead: take it all off the page and say why. */
  function lockDown() {
    document.body.dataset.role = "unknown";
    ["#btnRestartPf", "#btnRestartComfy", "#btnScan", "#btnLlmStart", "#btnLlmStop", "#llmDot",
     "#llmLabel", "#pfStarted", "#btnUsersHdr", "#railPeople"]
      .forEach((sel) => { const el = $(sel); if (el) el.style.display = "none"; });
    try { $$(".tabs button").forEach((b) => { b.style.display = "none"; }); } catch (_) {}
    if (document.getElementById("muOffline")) return;
    const d = document.createElement("div");
    d.id = "muOffline";
    d.className = "mu-offline";
    d.innerHTML =
      '<strong>The Forge did not answer.</strong><br>This page could not check ' +
      'who you are, so nothing is shown. Check your connection, then ' +
      '<button type="button" id="muOfflineReload">reload</button>.';
    document.body.appendChild(d);
    const rb = document.getElementById("muOfflineReload");
    if (rb) rb.onclick = () => location.reload();
  }

  // ── tabs and buttons this account may use ───────────────────────────
  function applyTabs() {
    const allowed = ME.tabs || ["*"];
    const all = allowed.includes("*");
    if (!all) {
      $$(".tabs button").forEach((b) => {
        const t = b.dataset.tab;
        b.style.display = allowed.includes(t) ? "" : "none";
      });
      // owner-only header controls
      ["#btnRestartPf", "#btnRestartComfy", "#btnScan", "#btnLlmStart", "#btnLlmStop", "#llmDot", "#llmLabel", "#pfStarted"]
        .forEach((sel) => { const el = $(sel); if (el) el.style.display = "none"; });
      const act = document.querySelector(".tabs button.active");
      if (!act || act.style.display === "none") {
        const first = allowed.find((t) => document.querySelector(`.tabs button[data-tab="${t}"]`));
        const b = first && document.querySelector(`.tabs button[data-tab="${first}"]`);
        if (b) b.click();
      }
    }
  }

  // ── "who am I" chip ─────────────────────────────────────────────────
  function buildWhoChip() {
    const host = document.querySelector("header.top .status") || document.querySelector("header.top");
    if (!host) return;
    const wrap = document.createElement("span");
    wrap.className = "mu-who";
    wrap.innerHTML =
      `<button type="button" class="mu-who-btn" id="muWhoBtn" title="Your account">` +
      `👤 ${esc(ME.username)} <span class="mu-role mu-role-${esc(ME.role)}">${esc(ME.role)}</span> ▾</button>` +
      `<div class="mu-menu" id="muMenu" hidden></div>`;
    host.appendChild(wrap);
    const menu = wrap.querySelector("#muMenu");
    const items = [];
    items.push(`<button type="button" data-act="pw">Change my password</button>`);
    items.push(`<button type="button" data-act="out">Sign out</button>`);
    menu.innerHTML = items.join("");
    /* header.top is overflow:hidden, so a menu parked inside it gets sliced off
       at the header's bottom edge and reads as hiding behind the tab strip.
       Park it on <body> instead and pin it under the chip on every open. */
    document.body.appendChild(menu);
    menu.classList.add("mu-menu-float");
    const placeMenu = () => {
      const r = wrap.querySelector("#muWhoBtn").getBoundingClientRect();
      menu.style.top = (r.bottom + 4) + "px";
      menu.style.left = Math.max(8, Math.min(r.right - menu.offsetWidth,
                                 window.innerWidth - menu.offsetWidth - 8)) + "px";
    };
    wrap.querySelector("#muWhoBtn").onclick = (e) => {
      e.stopPropagation();
      menu.hidden = !menu.hidden;
      if (!menu.hidden) placeMenu();
    };
    window.addEventListener("resize", () => { if (!menu.hidden) placeMenu(); });
    window.addEventListener("scroll", () => { if (!menu.hidden) placeMenu(); }, true);
    document.addEventListener("click", () => { menu.hidden = true; });
    menu.addEventListener("click", async (e) => {
      const act = e.target.dataset && e.target.dataset.act;
      if (act === "out") {
        try { await post("/api/auth/logout"); } catch (_) {}
        location.href = "/login";
      } else if (act === "pw") {
        changePassword();
      }
    });
  }

  async function changePassword() {
    const oldp = prompt("Your current password:");
    if (oldp == null) return;
    const newp = prompt("New password (at least 8 characters):");
    if (newp == null) return;
    try { await post("/api/auth/password", { old: oldp, new: newp }); toast("Password changed", "ok"); }
    catch (e) { toast(e.message); }
  }

  // ── owner: look at somebody else's gallery ──────────────────────────
  function buildViewAsBanner() {
    if (!isOwner()) return;
    const people = ME.people || [];
    const bar = document.createElement("div");
    bar.className = "mu-viewas" + (ME.view_as ? " on" : "");
    const opts = [`<option value="">Me (${esc(ME.username)})</option>`]
      .concat(people.map((p) => `<option value="${esc(p.id)}"${ME.view_as && ME.view_as.id === p.id ? " selected" : ""}>${esc(p.username)}</option>`));
    bar.innerHTML =
      `<label>👁 View gallery as <select id="muViewAs">${opts.join("")}</select></label>` +
      (ME.view_as
        ? `<span class="mu-viewas-note">Viewing <b>${esc(ME.view_as.username)}</b> — ` +
          (ME.view_as_edit ? "edit mode is ON (you can delete / move their pictures)" : "read only") +
          `</span><label class="chk"><input type="checkbox" id="muViewAsEdit"${ME.view_as_edit ? " checked" : ""}> allow edits</label>`
        : "");
    if (!people.length && !ME.view_as) return;           // nobody to look at yet
    /* Same line as the account chip: park it in the header status strip.
       Fall back to a bar above the page if the strip is missing. */
    const strip = document.querySelector("header.top .status");
    if (strip) { bar.classList.add("mu-viewas-inline"); strip.appendChild(bar); }
    else document.body.prepend(bar);
    const sel = bar.querySelector("#muViewAs");
    sel.onchange = async () => {
      await post("/api/auth/view-as", { uid: sel.value || null });
      location.reload();
    };
    const ed = bar.querySelector("#muViewAsEdit");
    if (ed) ed.onchange = async () => {
      await post("/api/auth/view-as", { uid: ME.view_as.id, edit: ed.checked });
      location.reload();
    };
  }

  // ── Queue tab note for normal users ─────────────────────────────────
  async function queueBusyNote() {
    const host = $("#tab-queue");
    if (!host) return;
    const note = document.createElement("div");
    note.className = "mu-busy hint";
    host.prepend(note);
    const tick = async () => {
      try {
        const q = await call("/api/video/queue");
        const m = q.meta || {};
        const n = (m.others_waiting || 0) + (m.others_running || 0);
        note.textContent = n ? `The render box is also working for other people (${n} job${n === 1 ? "" : "s"}). Yours run in line order.` : "";
      } catch (_) {}
    };
    tick();
    setInterval(tick, 20000);
  }

  // ═══════════════════════════ SHARED TAB ═══════════════════════════════
  let inbox = [];
  let sentList = [];
  const SEEN_KEY = "pf_shared_seen";

  function wireSharedTab() {
    const host = $("#tab-shared");
    if (!host) return;
    host.innerHTML =
      `<div class="mu-sh-head"><h2>🤝 Shared</h2>` +
      `<p class="hint">Pictures other people sent you, and the ones you sent. Sharing does not copy a picture: you can stop sharing any time and it disappears for them.</p></div>` +
      `<div class="mu-sh-cols">` +
      `<section><h3>Shared with me <span id="muInboxCount" class="mu-count"></span></h3><div id="muInboxGrid" class="mu-grid"></div></section>` +
      `<section><h3>I shared <span id="muSentCount" class="mu-count"></span></h3><div id="muSentGrid" class="mu-grid"></div></section>` +
      `</div>`;
    const btn = $("#tabBtnShared");
    if (btn) btn.addEventListener("click", () => { loadShared(); markSeen(); });
  }

  async function loadShared() {
    try {
      inbox = (await call("/api/shared/inbox")).items || [];
      renderGrid($("#muInboxGrid"), inbox, "Nothing has been shared with you yet.");
      const c = $("#muInboxCount"); if (c) c.textContent = inbox.length ? `(${inbox.length})` : "";
    } catch (e) { toast(e.message); }
    try {
      sentList = (await call("/api/shared/mine")).items || [];
      renderGrid($("#muSentGrid"), sentList, "You have not shared anything. Open the Gallery, select pictures and press 🤝 Share.");
      const c = $("#muSentCount"); if (c) c.textContent = sentList.length ? `(${sentList.length})` : "";
    } catch (_) {}
  }

  function mediaTag(it) {
    const isVid = /\.mp4$/i.test(it.name);
    return isVid ? `<video src="${esc(it.url)}" muted preload="metadata"></video>`
      : `<img src="${esc(it.url)}" loading="lazy" alt="${esc(it.name)}">`;
  }

  function renderGrid(el, items, emptyText) {
    if (!el) return;
    if (!items.length) { el.innerHTML = `<p class="hint">${esc(emptyText)}</p>`; return; }
    el.innerHTML = items.map((it, i) =>
      `<figure class="mu-card${it.exists ? "" : " gone"}" data-i="${i}">` +
      `${it.exists ? mediaTag(it) : `<div class="mu-gone">no longer available</div>`}` +
      `<figcaption><b>${it.mine ? "to " + esc(it.to_names.join(", ")) : "from " + esc(it.from)}</b>` +
      `<span>${esc(when(it.created))}</span>${it.note ? `<em>${esc(it.note)}</em>` : ""}</figcaption>` +
      (it.mine ? `<button type="button" class="mu-unshare" data-id="${esc(it.id)}">Stop sharing</button>` : "") +
      `</figure>`).join("");
    el.onclick = async (e) => {
      const un = e.target.closest(".mu-unshare");
      if (un) {
        e.stopPropagation();
        if (!confirm("Stop sharing this picture? It disappears for them right away.")) return;
        try { await post("/api/shared/revoke", { id: un.dataset.id }); loadShared(); toast("Stopped sharing", "ok"); }
        catch (err) { toast(err.message); }
        return;
      }
      const card = e.target.closest(".mu-card");
      if (card && !card.classList.contains("gone")) openViewer(items, Number(card.dataset.i));
    };
  }

  async function openViewer(items, idx) {
    document.querySelectorAll(".mu-viewer").forEach((n) => n.remove());
    const it = items[idx];
    const ov = document.createElement("div");
    ov.className = "mu-viewer";
    ov.innerHTML =
      `<div class="mu-viewer-box"><button type="button" class="mu-x" title="Close">✕</button>` +
      `<div class="mu-viewer-media">${/\.mp4$/i.test(it.name) ? `<video src="${esc(it.url)}" controls autoplay loop></video>` : `<img src="${esc(it.url)}" alt="">`}</div>` +
      `<div class="mu-viewer-side"><h3>${esc(it.name)}</h3><p class="hint">${it.mine ? "to " + esc(it.to_names.join(", ")) : "from " + esc(it.from)} · ${esc(when(it.created))}</p>` +
      (it.note ? `<p>${esc(it.note)}</p>` : "") +
      `<div id="muMeta" class="mu-meta hint">…</div>` +
      `<div class="mu-viewer-actions">` +
      `<a class="mu-btn" href="${esc(it.url)}?download=true">⬇ Download</a>` +
      (!it.mine && it.can_copy ? `<button type="button" class="mu-btn" id="muCopy">💾 Save a copy to my gallery</button>` : "") +
      `</div></div></div>`;
    document.body.appendChild(ov);
    const close = () => ov.remove();
    ov.querySelector(".mu-x").onclick = close;
    ov.addEventListener("click", (e) => { if (e.target === ov) close(); });
    const cp = ov.querySelector("#muCopy");
    if (cp) cp.onclick = async () => {
      try { const r = await post("/api/shared/copy", { id: it.id }); toast("Saved to your gallery as " + r.saved_as, "ok"); }
      catch (e) { toast(e.message); }
    };
    try {
      const m = await call("/api/shared/meta/" + encodeURIComponent(it.id));
      const box = ov.querySelector("#muMeta");
      if (m.hidden) box.textContent = "The sender hid the prompt and settings.";
      else {
        const rows = [["Prompt", m.positive], ["Negative", m.negative], ["Seed", m.seed],
          ["Model", m.checkpoint], ["Size", m.width && m.height ? `${m.width}×${m.height}` : ""],
          ["Steps", m.steps], ["CFG", m.cfg]].filter((r) => r[1] != null && r[1] !== "");
        box.innerHTML = rows.length ? rows.map((r) => `<div><b>${esc(r[0])}:</b> ${esc(r[1])}</div>`).join("") : "No settings saved for this picture.";
      }
    } catch (_) { const b = ov.querySelector("#muMeta"); if (b) b.textContent = ""; }
  }

  function markSeen() {
    try { localStorage.setItem(SEEN_KEY, String(Math.floor(Date.now() / 1000))); } catch (_) {}
    updateBadge(0);
  }
  function updateBadge(n) {
    const b = $("#tabBtnShared");
    if (!b) return;
    b.dataset.badge = n ? String(n) : "";
    b.classList.toggle("mu-badged", !!n);
  }
  async function pollInbox() {
    try {
      const items = (await call("/api/shared/inbox")).items || [];
      let seen = 0;
      try { seen = Number(localStorage.getItem(SEEN_KEY) || 0); } catch (_) {}
      const active = document.querySelector(".tabs button.active");
      const here = active && active.dataset.tab === "shared";
      updateBadge(here ? 0 : items.filter((i) => i.created > seen).length);
    } catch (_) {}
  }

  // ═══════════════════════════ SHARE DIALOG ═════════════════════════════
  function wireShareButtons() {
    const zip = $("#btnZipSel");
    if (zip && !$("#btnShareSel")) {
      const b = document.createElement("button");
      b.id = "btnShareSel";
      b.type = "button";
      b.textContent = "🤝 Share selected";
      b.title = "Send the selected pictures to other people";
      b.onclick = () => {
        const items = (typeof galleryItems !== "undefined" ? galleryItems : []).filter((i) => selected.has(i.rel_path));
        if (!items.length) { toast("Select pictures first"); return; }
        openShareDialog(items.map((i) => i.rel_path));
      };
      zip.insertAdjacentElement("afterend", b);
    }
    const acts = $("#imgLbActions");
    if (acts && !$("#imgLbShare")) {
      const b = document.createElement("button");
      b.id = "imgLbShare";
      b.type = "button";
      b.textContent = "🤝 Share";
      b.onclick = (e) => {
        e.stopPropagation();
        const it = typeof _lbCurrentItem === "function" ? _lbCurrentItem() : null;
        if (it) openShareDialog([it.rel_path || it.path]);
      };
      acts.insertBefore(b, acts.firstChild);
    }
  }

  async function openShareDialog(paths) {
    let people = [];
    try { people = (await call("/api/shared/people")).people || []; } catch (e) { toast(e.message); return; }
    document.querySelectorAll(".mu-dialog").forEach((n) => n.remove());
    const ov = document.createElement("div");
    ov.className = "mu-dialog";
    ov.innerHTML =
      `<div class="mu-dialog-box"><h3>🤝 Share ${paths.length} picture${paths.length === 1 ? "" : "s"}</h3>` +
      `<label class="mu-radio"><input type="radio" name="muTo" value="pick" checked> Pick people</label>` +
      `<div id="muPick" class="mu-pick">${people.length ? people.map((p) =>
        `<label class="chk"><input type="checkbox" value="${esc(p.id)}"> ${esc(p.username)}${p.role === "owner" ? " (owner)" : ""}</label>`).join("")
        : `<span class="hint">There is nobody else to share with yet.</span>`}</div>` +
      `<label class="mu-radio"><input type="radio" name="muTo" value="users"> All users</label>` +
      `<label class="mu-radio"><input type="radio" name="muTo" value="everyone"> Everyone</label>` +
      `<label class="mu-field">Note (optional)<input id="muNote" maxlength="300" placeholder="say something about it"></label>` +
      `<label class="chk"><input type="checkbox" id="muShowPrompt" checked> Show the prompt and settings</label>` +
      `<label class="chk"><input type="checkbox" id="muCanCopy" checked> Let them save a copy</label>` +
      `<div class="mu-dialog-actions"><button type="button" id="muGo" class="primary">Share</button> <button type="button" id="muCancel">Cancel</button></div>` +
      `<div class="hint" id="muMsg"></div></div>`;
    document.body.appendChild(ov);
    ov.querySelector("#muCancel").onclick = () => ov.remove();
    ov.addEventListener("click", (e) => { if (e.target === ov) ov.remove(); });
    ov.querySelector("#muGo").onclick = async () => {
      const mode = ov.querySelector('input[name="muTo"]:checked').value;
      let to = mode;
      if (mode === "pick") {
        to = [...ov.querySelectorAll("#muPick input:checked")].map((i) => i.value);
        if (!to.length) { ov.querySelector("#muMsg").textContent = "Pick at least one person."; return; }
      }
      try {
        const r = await post("/api/shared/create", {
          paths, to, note: ov.querySelector("#muNote").value,
          show_prompt: ov.querySelector("#muShowPrompt").checked,
          can_copy: ov.querySelector("#muCanCopy").checked,
        });
        ov.remove();
        toast(`Shared ${r.shared} picture${r.shared === 1 ? "" : "s"}`, "ok");
      } catch (e) { ov.querySelector("#muMsg").textContent = e.message; }
    };
  }

  // ═══════════════════════════ PEOPLE (owner) ═══════════════════════════
  /* Users sits in the header where Restart SF used to. One press lands on the
     Vault with the Users pane already open, so the rail entry is a shortcut
     rather than the only way in. */
  function wireUsersHeaderBtn() {
    const btn = document.getElementById("btnUsersHdr");
    if (!btn) return;
    if (ME.role !== "owner") { btn.style.display = "none"; return; }
    btn.style.display = "";
    btn.onclick = () => {
      const settingsTab = document.querySelector('.tabs button[data-tab="settings"]');
      if (settingsTab) settingsTab.click();
      const rail = document.getElementById("railPeople");
      if (rail) rail.click();
    };
  }

  function wirePeoplePane() {
    const rail = $("#railPeople");
    if (rail) rail.addEventListener("click", loadPeople);
    // if the Vault remembered this pane, fill it now
    if (localStorage.getItem("pf_vault_pane") === "people") loadPeople();
  }

  async function loadPeople() {
    const pane = $("#vault-people");
    if (!pane) return;
    let d;
    try { d = await call("/api/people"); } catch (e) { pane.textContent = e.message; return; }
    const feats = d.features || {};
    const rows = d.users.map((u) => {
      const own = u.role === "owner";
      const boxes = own ? `<span class="hint">everything</span>` : Object.entries(feats).map(([k, f]) =>
        `<label class="chk" title="${esc(f.warning)}"><input type="checkbox" data-uid="${esc(u.id)}" data-feat="${esc(k)}"${(u.features || []).includes(k) ? " checked" : ""}> ${esc(f.label)}${f.warning ? " ⚠" : ""}</label>`).join("");
      return `<div class="mu-person${u.disabled ? " off" : ""}"><div class="mu-person-top">` +
        `<b>${esc(u.username)}</b> <span class="mu-role mu-role-${esc(u.role)}">${esc(u.role)}</span>` +
        (own ? "" : ` <button type="button" data-act="toggle" data-uid="${esc(u.id)}" data-off="${u.disabled ? 1 : 0}">${u.disabled ? "Enable" : "Disable"}</button>` +
          ` <button type="button" data-act="pw" data-uid="${esc(u.id)}">Set password</button>` +
          ` <button type="button" class="danger" data-act="del" data-uid="${esc(u.id)}" data-name="${esc(u.username)}">Delete</button>`) +
        `</div>` + (own ? "" : `<div class="mu-feats"><span class="hint">Always on: Quick Conjure, Gallery, Shared, own Queue. Also allow:</span>${boxes}</div>`) + `</div>`;
    }).join("");
    pane.innerHTML =
      `<div class="scene-box vault-box"><h3 class="vault-h"><span class="vault-rune">👥</span> Users</h3>` +
      `<p class="hint">Each user gets their own folder and gallery. Ticked services below share the owner's data (⚠ = read the tooltip).</p>${rows}</div>` +
      `<div class="scene-box vault-box"><h3 class="vault-h">Add a user</h3><div class="mu-add">` +
      `<input id="muNewName" placeholder="username" autocomplete="off"> <input id="muNewPw" type="password" placeholder="temporary password (8+ characters)" autocomplete="new-password">` +
      `<button type="button" id="muAdd" class="primary">Create</button></div><div class="hint" id="muAddMsg"></div></div>` +
      `<div class="scene-box vault-box"><h3 class="vault-h">Rules</h3>` +
      `<label class="mu-field">Most pictures one user may have waiting at once <input id="muCap" type="number" min="1" max="500" value="${esc(d.settings.max_queued_per_user)}"></label>` +
      `<button type="button" id="muSaveRules">Save rules</button></div>`;
    pane.onchange = async (e) => {
      const t = e.target;
      if (t.dataset && t.dataset.feat) {
        const uid = t.dataset.uid;
        const feats2 = [...pane.querySelectorAll(`input[data-uid="${uid}"][data-feat]:checked`)].map((i) => i.dataset.feat);
        try { await put("/api/people/" + encodeURIComponent(uid), { features: feats2 }); toast("Saved", "ok"); }
        catch (err) { toast(err.message); }
      }
    };
    pane.onclick = async (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const uid = b.dataset.uid;
      try {
        if (b.id === "muAdd") {
          await post("/api/people", { username: $("#muNewName").value.trim(), password: $("#muNewPw").value });
          toast("User created", "ok"); loadPeople();
        } else if (b.id === "muSaveRules") {
          await put("/api/people/settings", { max_queued_per_user: Number($("#muCap").value) });
          toast("Saved", "ok");
        } else if (b.dataset.act === "toggle") {
          await put("/api/people/" + encodeURIComponent(uid), { disabled: b.dataset.off !== "1" });
          loadPeople();
        } else if (b.dataset.act === "pw") {
          const pw = prompt("New password for this person (8+ characters):");
          if (pw) { await put("/api/people/" + encodeURIComponent(uid), { password: pw }); toast("Password set. They are signed out.", "ok"); }
        } else if (b.dataset.act === "del") {
          if (confirm(`Delete the account “${b.dataset.name}”?\nTheir pictures are kept on disk (the folder is renamed to _deleted-…).`)) {
            await call("/api/people/" + encodeURIComponent(uid), { method: "DELETE" });
            loadPeople();
          }
        }
      } catch (err) {
        const m = $("#muAddMsg");
        if (m && b.id === "muAdd") m.textContent = err.message; else toast(err.message);
      }
    };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
