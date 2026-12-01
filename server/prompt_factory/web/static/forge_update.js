/* Settings > The Vault > Update The Forge
 *
 * Asks the server what is new on GitHub (/api/forge/update/check), runs the
 * update (/api/forge/update/run) and shows its progress (/api/forge/update/status).
 * When new code arrived, the Restart button reuses the page's own restartPf().
 * Owner only: for anyone else the server answers 403 and the box hides itself.
 */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const box = $("#forgeUpdateBox");
  if (!box) return;
  const btnCheck = $("#btnFuCheck"), btnRun = $("#btnFuRun"), btnRestart = $("#btnFuRestart");
  const status = $("#fuStatus"), changes = $("#fuChanges"), log = $("#fuLog");

  async function getJson(url, opts) {
    const r = await fetch(url, Object.assign({ credentials: "same-origin", cache: "no-store" }, opts || {}));
    if (r.status === 401 || r.status === 403) { box.hidden = true; throw new Error("owner only"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || ("HTTP " + r.status));
    return j;
  }

  async function check(quiet) {
    btnCheck.disabled = true;
    if (!quiet) status.textContent = "Asking GitHub…";
    try {
      const j = await getJson("/api/forge/update/check");
      if (!j.ok) { status.textContent = j.error || "GitHub could not be reached."; btnRun.disabled = true; return; }
      const short = (s) => (s || "").slice(0, 7) || "unknown";
      if (j.up_to_date) {
        status.textContent = "✓ You have the newest version (" + short(j.local) + ").";
        btnRun.disabled = true;
        changes.innerHTML = "";
      } else {
        const n = j.behind_by ? j.behind_by + " change(s)" : "a newer version";
        status.textContent = "⬆ " + n + " on GitHub. This copy: " + short(j.local) + ", GitHub: " + short(j.remote) + ".";
        btnRun.disabled = false;
        changes.innerHTML = (j.changes || []).map((c) => "<li>" + esc(c) + "</li>").join("");
      }
    } catch (e) {
      if (!quiet && !box.hidden) status.textContent = "Could not check: " + e.message;
    } finally {
      btnCheck.disabled = false;
    }
  }

  async function run() {
    btnRun.disabled = true;
    btnCheck.disabled = true;
    log.hidden = false;
    log.textContent = "";
    status.textContent = "Updating… The Forge keeps working meanwhile.";
    try {
      const s = await getJson("/api/forge/update/run", { method: "POST" });
      if (!s.started) { status.textContent = s.error || "Could not start the update."; btnCheck.disabled = false; return; }
    } catch (e) {
      status.textContent = "Could not start the update: " + e.message;
      btnCheck.disabled = false;
      return;
    }
    const poll = async () => {
      let s;
      try { s = await getJson("/api/forge/update/status"); } catch (_) { setTimeout(poll, 3000); return; }
      log.textContent = (s.log || []).join("\n");
      if (s.running) { setTimeout(poll, 1500); return; }
      btnCheck.disabled = false;
      if (!s.ok) {
        status.textContent = "✗ " + (s.step || "The update stopped.");
        return;
      }
      status.textContent = s.restart_needed ? "✓ Updated. Restart The Forge to use the new version." : "✓ " + (s.step || "Done.");
      changes.innerHTML = "";
      btnRestart.hidden = !s.restart_needed;
    };
    setTimeout(poll, 1000);
  }

  btnCheck.addEventListener("click", () => check(false));
  btnRun.addEventListener("click", run);
  btnRestart.addEventListener("click", () => {
    if (typeof window.restartPf === "function") window.restartPf();
    else fetch("/api/restart", { method: "POST", credentials: "same-origin" }).finally(() => setTimeout(() => location.reload(), 8000));
  });

  // One quiet look a few seconds after the page opens, so "update available" is
  // already there when the owner opens The Vault.
  setTimeout(() => check(true), 4000);
})();
