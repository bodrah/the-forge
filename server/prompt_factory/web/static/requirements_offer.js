/* "Something The Forge needs is missing" window.
 *
 * Two kinds of offers come from /api/requirements/offers:
 *  - Anima offers: a new Anima model arrived and its VAE / text encoder /
 *    Turbo LoRA are missing. Quick Conjure also asks before it sends a job
 *    (window.forgeCheckRequirements).
 *  - "missing" offers: ComfyUI refused a job because a model file or a node
 *    pack is missing. The server looked it up (this PC, The Forge's own list,
 *    CivitAI, Hugging Face, ComfyUI-Manager's node list). "Get them" downloads
 *    or copies each file into the right folder under the right name, adds node
 *    packs, then puts the refused jobs back in the queue.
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

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function missingRows(offer) {
    return (offer.items || []).map((x) => {
      let mark = "";
      if (x.state === "done") mark = "✓ ";
      else if (x.state === "error") mark = "✗ ";
      let line = "<li><strong>" + mark + esc(x.display_name) + "</strong>" +
        (x.size_mb ? " — " + esc(x.size_mb) + " MB" : "");
      if (x.folder) line += "<br><span class=\"hint\">goes in: models/" + esc(x.folder) + "</span>";
      if (x.action === "manual") line += "<br><span class=\"hint\">" + esc(x.note) + "</span>";
      else if (x.where) line += "<br><span class=\"hint\">from " + esc(x.where) + "</span>";
      if (x.warn && x.action !== "manual") line += "<br><span class=\"hint\">⚠ " + esc(x.warn) + "</span>";
      if (x.progress) line += "<br><span class=\"hint\">" + esc(x.progress) + "</span>";
      if (x.state === "error" && x.error) line += "<br><span class=\"hint\">" + esc(x.error) + "</span>";
      return line + "</li>";
    }).join("");
  }

  // Shows the offer; resolves when the window closes.
  function show(offer, civitaiKey) {
    return new Promise((resolve) => {
      const m = modal();
      shownId = offer.id;
      const isMissing = offer.kind === "missing";
      const n = (offer.missing || []).length;
      const list = m.querySelector("#reqOfferList");
      if (isMissing) {
        m.querySelector("#reqOfferTitle").textContent = offer.title;
        m.querySelector("#reqOfferIntro").textContent = offer.intro;
        list.innerHTML = missingRows(offer);
      } else {
        m.querySelector("#reqOfferTitle").textContent = "Your Anima model needs " + n + " more file" + (n === 1 ? "" : "s");
        m.querySelector("#reqOfferIntro").textContent =
          (offer.model ? "“" + offer.model + "” " : "Anima models ") +
          "cannot make pictures without these. The Forge can download them for you now.";
        list.innerHTML = (offer.missing || []).map((x) =>
          "<li><strong>" + esc(x.display_name) + "</strong>" +
          (x.size_mb ? " — " + esc(x.size_mb) + " MB" : "") +
          (x.where ? "<br><span class=\"hint\">from " + esc(x.where) + "</span>" : "") + "</li>").join("");
      }
      const keyNote = m.querySelector("#reqOfferKey");
      const needKey = (offer.missing || []).some((x) => x.needs_civitai) && !civitaiKey;
      keyNote.hidden = !needKey;
      keyNote.textContent = !needKey ? "" : isMissing
        ? "A file from CivitAI needs your free CivitAI key. Add it in Settings > The Vault > The Keyring. The other files come without it."
        : "The speed LoRA comes from CivitAI and needs your free CivitAI key. Add it in Settings > The Vault > The Keyring, then click Download again. The other files download without it.";
      const status = m.querySelector("#reqOfferStatus");
      status.textContent = "";
      const btnDl = m.querySelector("#btnReqDownload");
      const btnLater = m.querySelector("#btnReqLater");
      const label = isMissing ? "⬇ Get them" : "⬇ Download them";
      btnDl.disabled = false;
      btnDl.textContent = label;
      btnDl.hidden = isMissing && !offer.can_get;
      btnLater.textContent = "Not now";
      const close = (val) => { m.classList.add("hidden"); shownId = null; resolve(val); };
      btnLater.onclick = async () => {
        try { await getJson("/api/requirements/offers/" + offer.id + "/dismiss", { method: "POST" }); } catch (_) {}
        close(false);
      };

      // "missing" offers: start, then follow each item until all are done.
      async function follow() {
        btnLater.textContent = "Close";
        btnLater.onclick = () => close(false);
        for (;;) {
          await sleep(2500);
          let o;
          try { o = await getJson("/api/requirements/offers/" + offer.id); } catch (e) { status.textContent = "Lost contact with The Forge. It keeps working."; return; }
          if (!o || !o.id) { status.textContent = "This offer is gone."; return; }
          list.innerHTML = missingRows(o);
          if (o.status === "working") { status.textContent = "Working…"; continue; }
          status.textContent = o.result || "";
          if (o.status === "failed") {
            btnDl.disabled = false;
            btnDl.textContent = "↻ Try again";
          } else {
            btnDl.textContent = "✓ Done";
          }
          return;
        }
      }

      btnDl.onclick = async () => {
        btnDl.disabled = true;
        status.textContent = isMissing ? "Starting…" : "Starting the downloads…";
        try {
          const r = await getJson("/api/requirements/offers/" + offer.id + "/download", { method: "POST" });
          if (isMissing) {
            if (!r.ok) { status.textContent = r.error || "Could not start."; btnDl.disabled = false; return; }
            if (r.offer) list.innerHTML = missingRows(r.offer);
            status.textContent = "Working…";
            follow();
            return;
          }
          const parts = [];
          if ((r.started || []).length) parts.push("Downloading: " + r.started.join(", ") + ". Progress: Settings > The Vault > The Grimoire > The Summoning Circle > Active rituals.");
          if ((r.needs_civitai_key || []).length) parts.push("Still needs your CivitAI key: " + r.needs_civitai_key.join(", ") + ".");
          if ((r.failed || []).length) parts.push("Could not start: " + r.failed.join("; "));
          status.textContent = parts.join(" ");
          btnDl.textContent = "✓ Done";
          btnLater.textContent = "Close";
          btnLater.onclick = () => close(false);
        } catch (e) {
          status.textContent = "Could not start: " + e.message;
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
