/* "Your new Anima model needs these files" window.
 *
 * The server notices when an Anima model arrives (downloaded, or copied in by
 * hand) and some files it needs are missing: its VAE, its text encoder, and the
 * Turbo LoRA every Anima job uses. This shows the list with a Download button.
 * Quick Conjure also asks before it sends a job (window.forgeCheckRequirements),
 * so a missing file shows here instead of as a ComfyUI error.
 * Owner only: anyone else gets 403 and nothing is shown.
 */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let stopped = false;
  let shownId = null;

  async function getJson(url, opts) {
    const r = await fetch(url, Object.assign({ credentials: "same-origin", cache: "no-store" }, opts || {}));
    if (r.status === 401 || r.status === 403) { stopped = true; throw new Error("owner only"); }
    return r.json();
  }

  function modal() {
    let m = document.getElementById("reqOfferModal");
    if (m) return m;
    m = document.createElement("div");
    m.id = "reqOfferModal";
    m.className = "pf-modal hidden";
    m.setAttribute("role", "dialog");
    m.setAttribute("aria-modal", "true");
    m.innerHTML =
      '<div class="pf-modal-card">' +
      '<h3 id="reqOfferTitle"></h3>' +
      '<p class="hint" id="reqOfferIntro"></p>' +
      '<ul id="reqOfferList" class="preflight-list"></ul>' +
      '<p class="hint" id="reqOfferKey" hidden></p>' +
      '<p class="hint" id="reqOfferStatus"></p>' +
      '<div class="row" style="margin-top:.75rem;gap:.6rem;flex-wrap:wrap">' +
      '<button type="button" class="primary" id="btnReqDownload">⬇ Download them</button>' +
      '<button type="button" id="btnReqLater">Not now</button>' +
      "</div></div>";
    document.body.appendChild(m);
    return m;
  }

  // Shows the offer; resolves when the window closes.
  function show(offer, civitaiKey) {
    return new Promise((resolve) => {
      const m = modal();
      shownId = offer.id;
      const n = (offer.missing || []).length;
      m.querySelector("#reqOfferTitle").textContent = "Your Anima model needs " + n + " more file" + (n === 1 ? "" : "s");
      m.querySelector("#reqOfferIntro").textContent =
        (offer.model ? "“" + offer.model + "” " : "Anima models ") +
        "cannot make pictures without these. The Forge can download them for you now.";
      m.querySelector("#reqOfferList").innerHTML = (offer.missing || []).map((x) =>
        "<li><strong>" + esc(x.display_name) + "</strong>" +
        (x.size_mb ? " — " + esc(x.size_mb) + " MB" : "") +
        (x.where ? "<br><span class=\"hint\">from " + esc(x.where) + "</span>" : "") + "</li>").join("");
      const keyNote = m.querySelector("#reqOfferKey");
      const needKey = (offer.missing || []).some((x) => x.needs_civitai) && !civitaiKey;
      keyNote.hidden = !needKey;
      keyNote.textContent = needKey
        ? "The speed LoRA comes from CivitAI and needs your free CivitAI key. Add it in Settings > The Vault > The Keyring, then click Download again. The other files download without it."
        : "";
      const status = m.querySelector("#reqOfferStatus");
      status.textContent = "";
      const btnDl = m.querySelector("#btnReqDownload");
      const btnLater = m.querySelector("#btnReqLater");
      btnDl.disabled = false;
      btnDl.textContent = "⬇ Download them";
      const close = (val) => { m.classList.add("hidden"); shownId = null; resolve(val); };
      btnLater.onclick = async () => {
        try { await getJson("/api/requirements/offers/" + offer.id + "/dismiss", { method: "POST" }); } catch (_) {}
        close(false);
      };
      btnDl.onclick = async () => {
        btnDl.disabled = true;
        status.textContent = "Starting the downloads…";
        try {
          const r = await getJson("/api/requirements/offers/" + offer.id + "/download", { method: "POST" });
          const parts = [];
          if ((r.started || []).length) parts.push("Downloading: " + r.started.join(", ") + ". Progress: Settings > The Vault > The Grimoire > The Summoning Circle > Active rituals.");
          if ((r.needs_civitai_key || []).length) parts.push("Still needs your CivitAI key: " + r.needs_civitai_key.join(", ") + ".");
          if ((r.failed || []).length) parts.push("Could not start: " + r.failed.join("; "));
          status.textContent = parts.join(" ");
          btnDl.textContent = "✓ Done";
          btnLater.textContent = "Close";
          btnLater.onclick = () => close(false);
        } catch (e) {
          status.textContent = "Could not start the downloads: " + e.message;
          btnDl.disabled = false;
        }
      };
      m.classList.remove("hidden");
    });
  }

  async function poll() {
    if (stopped || document.hidden || shownId) return;
    try {
      const j = await getJson("/api/requirements/offers");
      const o = (j.offers || [])[0];
      if (o) show(o, j.civitai_key);
    } catch (_) { /* offline or not the owner */ }
  }

  // Quick Conjure asks this before sending a job. true = go ahead.
  window.forgeCheckRequirements = async function (checkpoint) {
    if (stopped || !checkpoint) return true;
    try {
      const j = await getJson("/api/requirements/check?checkpoint=" + encodeURIComponent(checkpoint));
      if (j.ok || !j.offer) return true;
      await show(j.offer, j.civitai_key);
      return false;
    } catch (_) {
      return true;   // never block a job because this check failed
    }
  };

  setTimeout(poll, 5000);
  setInterval(poll, 20000);
})();
