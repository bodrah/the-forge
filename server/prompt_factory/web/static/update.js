/* Settings > Update
 *
 * One button. It works out which device is clicking (Android, Windows, Linux...),
 * reads /static/updates/manifest.json, and compares the latest version of each file
 * that device can use with the version THIS device last downloaded (kept in the
 * browser, so each phone or PC has its own memory). Anything newer, or never
 * downloaded here, is sent to the device as a download.
 *
 *   Android          -> the Forge app (forge.apk)
 *   Windows / Linux  -> the render-box agent (forge_agent.py + its install script)
 *   iPhone / Mac     -> nothing to send yet
 *
 * A browser cannot look inside a device, so "installed" means "the last version
 * this device downloaded". If you installed by hand, use "I already have this".
 */
(function () {
  "use strict";
  const KEY = "pf_update_installed";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function detectPlatform() {
    const ua = navigator.userAgent || "";
    const uad = navigator.userAgentData;
    const p = String((uad && uad.platform) || navigator.platform || "").toLowerCase();
    if (/android/i.test(ua) || p === "android") return "android";          // Android reports "Linux" too: test it first
    if (/iphone|ipad|ipod/i.test(ua)) return "ios";
    if (/windows/i.test(ua) || p.startsWith("win")) return "windows";
    if (/macintosh|mac os/i.test(ua) || p.startsWith("mac")) return "mac";
    if (/linux|x11|cros/i.test(ua + " " + p)) return "linux";
    return "unknown";
  }
  const PLATFORM_NAME = { android: "Android", ios: "iPhone / iPad", windows: "Windows", mac: "Mac", linux: "Linux", unknown: "an unknown system" };

  function getInstalled() { try { return JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (_) { return {}; } }
  function setInstalled(pkg, tag) {
    const o = getInstalled(); o[pkg] = tag;
    try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {}
  }

  /** What this device can use. Each package: id, title, latest tag, label, files. */
  function packagesFor(platform, m) {
    const out = [];
    if (platform === "android" && m.android) {
      const a = m.android;
      out.push({ id: "android", title: "Forge app (Android)", tag: `${a.version}#${a.code}`, label: a.version, notes: a.notes, files: (a.files || []).slice(0, 1), extra: (a.files || []).slice(1),
        help: "Open the downloaded file to install it. Android may ask you to allow installs from this browser." });
    }
    if ((platform === "windows" || platform === "linux") && m.agent) {
      const g = m.agent;
      out.push({ id: "agent", title: "Render-box agent", tag: `${g.version}#${g.rev}`, label: `${g.version} (rev ${g.rev})`, notes: g.notes, files: g[platform] || [], extra: [],
        help: platform === "windows"
          ? "Put both files in one folder, then run install-windows.ps1 as administrator."
          : "Put both files in one folder, then run: bash install-linux.sh" });
    }
    return out;
  }

  const fmtSize = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");

  function startDownload(f) {
    const a = document.createElement("a");
    a.href = f.url;
    a.download = f.name;
    a.rel = "noopener";
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    setTimeout(() => a.remove(), 2000);
  }

  async function sendFiles(files) {
    for (let i = 0; i < files.length; i++) {
      startDownload(files[i]);
      await new Promise((r) => setTimeout(r, 900));   // browsers drop downloads fired in the same instant
    }
  }

  function row(p, state, installedTag) {
    const files = p.files.concat(p.extra || []);
    const links = files.map((f) => `<a href="${esc(f.url)}" download="${esc(f.name)}">${esc(f.name)}</a> <span class="hint">${fmtSize(f.size)}${f.note ? " · " + esc(f.note) : ""}</span>`).join("<br>");
    const badge = state === "current"
      ? '<span style="color:var(--ok,#4ade80)">✔ up to date</span>'
      : state === "never"
        ? '<span style="color:var(--accent,#7c9cff)">⬇ not downloaded on this device yet</span>'
        : '<span style="color:var(--danger,#ff6b6b)">⬆ out of date</span>';
    return `<div class="upd-row" data-pkg="${esc(p.id)}" style="border:1px solid var(--border,#2a2f3a);border-radius:.5rem;padding:.6rem .8rem;margin:.5rem 0">
      <div><strong>${esc(p.title)}</strong> &nbsp; ${badge}</div>
      <div class="hint">Latest: <strong>${esc(p.label)}</strong>${installedTag ? " · this device has: " + esc(installedTag.split("#")[0]) : ""}${p.notes ? "<br>" + esc(p.notes) : ""}</div>
      <div style="margin-top:.35rem">${links}</div>
      <div class="hint" style="margin-top:.35rem">${esc(p.help)}</div>
      <div class="row" style="gap:.5rem;margin-top:.35rem">
        <button type="button" class="upd-redo" data-pkg="${esc(p.id)}">Download again</button>
        <button type="button" class="upd-have" data-pkg="${esc(p.id)}">I already have this version</button>
      </div>
    </div>`;
  }

  async function run() {
    const out = $("#updResult"), btn = $("#btnUpdateCheck"), st = $("#updStatus");
    if (!out || !btn) return;
    btn.disabled = true;
    if (st) st.textContent = "Checking…";
    const platform = detectPlatform();
    try {
      const r = await fetch("/static/updates/manifest.json?cb=" + Date.now(), { cache: "no-store", credentials: "same-origin" });
      if (!r.ok) throw new Error("the update list is missing (" + r.status + "). Run scripts/build_update_manifest.py");
      const m = await r.json();
      const pkgs = packagesFor(platform, m);
      const inst = getInstalled();
      if (!pkgs.length) {
        out.innerHTML = `<p class="hint">This device is <strong>${esc(PLATFORM_NAME[platform])}</strong>. There are no Forge files for it yet, so nothing to update.</p>`;
        if (st) st.textContent = "";
        return;
      }
      const todo = [];
      let html = `<p class="hint">This device is <strong>${esc(PLATFORM_NAME[platform])}</strong>. List made ${esc(m.generated || "")}.</p>`;
      pkgs.forEach((p) => {
        const have = inst[p.id];
        const state = !have ? "never" : have === p.tag ? "current" : "old";
        if (state !== "current") todo.push(p);
        html += row(p, state, have);
      });
      out.innerHTML = html;
      wire(pkgs);
      if (!todo.length) {
        if (st) st.textContent = "Everything is up to date.";
        return;
      }
      const n = todo.reduce((a, p) => a + p.files.length, 0);
      if (st) st.textContent = `Sending ${n} file${n === 1 ? "" : "s"} to this device…`;
      for (const p of todo) { await sendFiles(p.files); setInstalled(p.id, p.tag); }
      if (st) st.textContent = `Sent ${n} file${n === 1 ? "" : "s"}. Look in this device's Downloads folder. If nothing came, use the links above.`;
      // redraw so the badges show "up to date"
      const inst2 = getInstalled();
      let html2 = `<p class="hint">This device is <strong>${esc(PLATFORM_NAME[platform])}</strong>. List made ${esc(m.generated || "")}.</p>`;
      pkgs.forEach((p) => { html2 += row(p, inst2[p.id] === p.tag ? "current" : "old", inst2[p.id]); });
      out.innerHTML = html2;
      wire(pkgs);
    } catch (e) {
      if (st) st.textContent = "Could not check: " + e.message;
    } finally {
      btn.disabled = false;
    }
  }

  function wire(pkgs) {
    const out = $("#updResult");
    if (!out) return;
    out.querySelectorAll(".upd-redo").forEach((b) => {
      b.onclick = async () => { const p = pkgs.find((x) => x.id === b.dataset.pkg); if (p) { await sendFiles(p.files); setInstalled(p.id, p.tag); $("#updStatus") && ($("#updStatus").textContent = "Sent again."); } };
    });
    out.querySelectorAll(".upd-have").forEach((b) => {
      b.onclick = () => { const p = pkgs.find((x) => x.id === b.dataset.pkg); if (p) { setInstalled(p.id, p.tag); run(); } };
    });
  }

  function init() {
    const btn = $("#btnUpdateCheck");
    if (!btn) return;
    const plat = $("#updPlatform");
    if (plat) plat.textContent = PLATFORM_NAME[detectPlatform()];
    btn.onclick = run;
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
