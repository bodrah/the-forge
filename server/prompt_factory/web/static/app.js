/* Prompt Factory UI */
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

let galleryItems = [];
let selected = new Set(); // rel_path ids
let lastClicked = null;
let detectors = { bbox: [], segm: [] };
let detailSelection = []; // {path, rel_path, display_name}
let selectedTempId = null;
let ltxStills = []; // gallery-like items for LTX sources
let ltxSelected = new Set(); // path strings
let ltxLastClicked = null;
let ltxGroups = null; // [{subfolder, count, images}] when a saved-folder source is active
let ltxCollapsedGroups = new Set(); // subfolder names currently collapsed
let ltxFolderPath = null; // active saved-folder path (null when a run/gallery source)
let ltxSubfolders = []; // [{rel, count}] for the active folder
let ltxFolderAll = true; // true = load whole folder (recursive); false = only checked subs
let ltxSelectedSubs = new Set(); // explicitly checked subfolder rels (when !ltxFolderAll)
let ltxSubSort = "newest"; // subfolder list order: newest | oldest | name
let ltxStackData = null;
/** path → last vision/motion prompt (for refresh + run) */
let ltxVisionByPath = {};

function formatApiError(data, statusText) {
  const d = data && data.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    return d
      .map((e) => {
        if (typeof e === "string") return e;
        const loc = (e.loc || []).join(".");
        return (loc ? loc + ": " : "") + (e.msg || JSON.stringify(e));
      })
      .join("; ");
  }
  if (d && typeof d === "object") return JSON.stringify(d);
  if (data && data.message) return String(data.message);
  return statusText || "request failed";
}

async function api(path, opts = {}) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const text = await r.text();
  let data;
  try { data = text ? JSON.parse(text) : {}; }
  catch { data = { detail: text }; }
  // Signed out (cookie expired, or the owner disabled this account): go to login.
  if (r.status === 401 && !path.startsWith("/api/auth/")) { location.href = "/login"; }
  if (!r.ok) throw new Error(formatApiError(data, r.statusText));
  return data;
}

// ── Toasts: transient messages; auto-dismiss after 5s of no interaction ──────
function showToast(msg, opts = {}) {
  let box = document.getElementById("pfToasts");
  if (!box) {
    box = document.createElement("div");
    box.id = "pfToasts";
    document.body.appendChild(box);
  }
  const t = document.createElement("div");
  t.className = "pf-toast" + (opts.kind ? " " + opts.kind : "");
  t.textContent = msg;
  box.appendChild(t);
  requestAnimationFrame(() => t.classList.add("show"));
  const timeout = opts.timeout || 5000;
  let timer = null;
  const dismiss = () => {
    t.classList.remove("show");
    setTimeout(() => t.remove(), 300);
  };
  const arm = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(dismiss, timeout);
  };
  // Pause the countdown while hovered; re-arm 5s when the pointer leaves.
  t.addEventListener("mouseenter", () => timer && clearTimeout(timer));
  t.addEventListener("mouseleave", arm);
  t.addEventListener("click", dismiss);
  arm();
  return t;
}

// ── Server start-time indicator (changes on every restart) ───────────────────
let _pfStartedAt = null;
function updatePfStarted(ts) {
  if (typeof ts !== "number") return;
  _pfStartedAt = ts;
  window.__pfStartedAt = ts;
  const d = new Date(ts * 1000);
  const el = document.getElementById("pfStarted");
  if (el) {
    el.textContent = "◷ started " + d.toLocaleTimeString();
    el.title = "This The Forge server started at " + d.toLocaleString();
  }
  // Only greet when the server instance actually (re)started since this
  // browser last saw it. A plain page refresh sees the SAME start time, so
  // it stays quiet. Persisted in localStorage so it survives reloads.
  let seen = null;
  try { seen = localStorage.getItem("pf_seen_started"); } catch (_) {}
  const cur = String(ts);
  if (seen === cur) return;                       // same instance → refresh, no toast
  try { localStorage.setItem("pf_seen_started", cur); } catch (_) {}
  if (seen == null) return;                       // first ever visit → no greeting
  showToast("✓ The Forge restarted — " + d.toLocaleTimeString(), { kind: "ok" });
}


/* A tile whose image failed to load is either still being written or already
 * deleted. Neither is worth showing: the tile HIDES itself immediately, keeps
 * retrying quietly (2s, 4s, 8s), and reappears only if the file really shows
 * up. If it never does, the tile is removed outright — a half-written render
 * must never appear as a broken picture. */
const _PF_TILE_SEL = ".tile, .gen-finished-item, .vq-chip";

function _pfTileOf(img) {
  return (img.closest && img.closest(_PF_TILE_SEL)) || img;
}

window.pfImgRetry = function (img) {
  const tile = _pfTileOf(img);
  const n = (parseInt(img.dataset.retry || "0", 10) || 0) + 1;
  // Out of sight from the very first failure — no broken-image icon, ever.
  tile.style.display = "none";
  if (n > 3) {
    tile.remove();                    // it is genuinely not coming
    return;
  }
  img.dataset.retry = String(n);
  if (!img.dataset.retryBound) {
    img.dataset.retryBound = "1";
    img.addEventListener("load", () => {
      if (img.naturalWidth > 0) {
        _pfTileOf(img).style.display = "";   // it arrived — show it
        img.dataset.retry = "0";
      }
    });
  }
  let base = img.src.split(/[?&]_r=/)[0];
  // A thumbnail gets two more tries first (the server may just be busy); only
  // then does the tile fall back to the full picture.
  if (n >= 3 && base.includes("/api/thumb?")) {
    base = base.replace("/api/thumb?", "/api/file?").replace(/&w=\d+/, "");
  }
  setTimeout(() => {
    img.src = base + (base.includes("?") ? "&" : "?") + "_r=" + Date.now();
  }, 1000 * Math.pow(2, n));
};

// ── Windows App Control banner ──────────────────────────────────────
// If Windows is blocking the app's files (Smart App Control / WDAC), every
// gen dies with no explanation. Show the FACT in a banner. Deliberately no
// remediation advice — the app never tells anyone to change their security
// settings; what they do about Windows policy is between them and Microsoft.
async function checkSacGuard() {
  let v;
  try { v = await api("/api/sacguard"); } catch (_) { return; }
  const id = "sacGuardBanner";
  const old = document.getElementById(id);
  if (!v || v.status !== "blocking") { if (old) old.remove(); return; }
  if (old) return;                       // already showing
  const div = document.createElement("div");
  div.id = id;
  div.style.cssText =
    "background:#7a2e2a;color:#fff;padding:.55rem .9rem;font-size:.9rem;" +
    "position:sticky;top:0;z-index:9500;text-align:center";
  div.textContent = "⛔ " + (v.message ||
    "Windows has blocked files this app needs — generation cannot run on this PC.");
  document.body.prepend(div);
}
checkSacGuard();
setInterval(checkSacGuard, 10 * 60 * 1000);   // re-check every 10 min

// Tabs
const _tabScroll = {};
$$(".tabs button").forEach((btn) => {
  btn.addEventListener("click", () => {
    // The page is one scrolling document, so each tab keeps its own place.
    const leaving = document.querySelector(".tab.active");
    if (leaving) _tabScroll[leaving.id] = window.scrollY;
    $$(".tabs button").forEach((b) => b.classList.remove("active"));
    $$(".tab").forEach((t) => t.classList.remove("active"));
    btn.classList.add("active");
    $(`#tab-${btn.dataset.tab}`).classList.add("active");
    window.scrollTo(0, _tabScroll["tab-" + btn.dataset.tab] || 0);
    // Remember where you were, so a refresh returns here instead of dumping
    // you back on The Mountain.
    try { localStorage.setItem("pf_active_tab", btn.dataset.tab); } catch (_) {}
    if (btn.dataset.tab === "gallery") refreshGallery();
    // Any tab may carry a prompt picker; keep them level with the Vault.
    if (typeof refreshPromptPickers === "function") refreshPromptPickers();
    // Folders can be made or removed outside the app, so re-read the list on
    // arrival rather than trusting whatever was fetched at page load.
    if (btn.dataset.tab === "quickgen" && typeof loadCharacterFolders === "function") {
      loadCharacterFolders();
    }
    if (btn.dataset.tab === "vision") {
      focusVisionTab();
    }
    if (btn.dataset.tab === "queue") {
      try { renderQueueControl(); renderQueueTab(); } catch (_) {}
    }
    if (btn.dataset.tab === "jail") {
      try { renderJailTab(); } catch (_) {}
    }
    if (btn.dataset.tab === "detail") {
      loadEditDefaults();
      renderDetailSelection();   // redraw picks restored from a refresh
      loadDetectors().then(() => applyFaceRedrawToDetailTab());
      refreshTemps();
      updateDetailFaceSyncHint();
      rbLoadModels();
    }
    if (btn.dataset.tab === "character") loadCharacter();
    if (btn.dataset.tab === "generate") {
      loadJobs();
      loadCheckpoints();
      loadSceneGuidance();
      loadFaceRedrawSettings();
    }
    if (btn.dataset.tab === "quickgen") {
      if (qgBalanceOn()) qgApplyBalanced(); else loadQuickGen();
      // Show past conjures immediately; a live run overwrites this by itself.
      if (!(window.__lastFinishedList || []).length) qgShowHistory(true);
    }
    if (btn.dataset.tab === "img2img" && typeof i2iOpen === "function") i2iOpen();
    if (btn.dataset.tab === "ltx") {
      loadLtxStack();
      refreshLtxRuns();
      loadLtxHistory(); // never stale — deletes elsewhere show without Refresh
    }
    if (btn.dataset.tab === "storyboard") sbOpen();
    if (btn.dataset.tab === "grow") growOpen();
    if (btn.dataset.tab === "t2v") {
      loadT2vHistory();
      if (typeof pollT2v === "function") pollT2v();  // reattach if a job is mid-run
    }
    if (btn.dataset.tab === "settings") {
      loadForgeKeys();
      loadDownloadKeys();
      loadDlRootHint();
      refreshDlJobs();
      loadIllustLoras();
      loadDlLtxCatalog();
      loadSystemSettings();
      // Registry is collapsed by default — it loads on first expand
      const rd = $("#regDetails");
      if (rd && rd.open) loadRegistry();
    }
  });
});

// Health + scan (also self-heals Comfy port via /api/health)
async function refreshHealth() {
  try {
    const h = await api("/api/health");
    $("#comfyDot").className = "dot " + (h.comfy ? "on" : "off");
    let comfyTxt = h.comfy ? "Comfy ONLINE" : "Comfy OFFLINE";
    if (h.comfy_url) {
      try {
        const u = new URL(h.comfy_url);
        comfyTxt += " :" + u.port;
      } catch (_) {
        comfyTxt += " " + String(h.comfy_url).replace(/^https?:\/\//, "");
      }
    }
    if (h.comfy_healed) {
      comfyTxt += " (port updated)";
      const log = $("#genLog");
      if (log) {
        log.textContent +=
          `Comfy port self-healed: ${h.comfy_previous_url || "?"} → ${h.comfy_url}` +
          (h.comfy_persisted ? " (saved to config.yaml)\n" : "\n");
      }
    }
    $("#comfyLabel").textContent = comfyTxt;
    // h.llm = Ollama reachable; h.llm_loaded = models actually in VRAM.
    const loaded = h.llm_loaded || [];
    if (loaded.length) {
      $("#llmDot").className = "dot on";
      $("#llmLabel").textContent = "Writer LOADED";
      $("#llmLabel").title = loaded.join(", ");
    } else {
      $("#llmDot").className = "dot " + (h.llm ? "idle" : "off");
      $("#llmLabel").textContent = h.llm ? "Writer idle (unloaded)" : "Writer OFFLINE";
      $("#llmLabel").title = "";
    }
    updatePfStarted(h.started_at);
  } catch {
    $("#comfyDot").className = "dot off";
    $("#comfyLabel").textContent = "API error";
    $("#llmDot").className = "dot off";
  }
}
$("#btnLlmStart").onclick = async () => {
  $("#btnLlmStart").disabled = true;
  try {
    const r = await api("/api/llm/start", { method: "POST", body: "{}" });
    alert(JSON.stringify(r, null, 2));
  } catch (e) {
    alert(e.message);
  }
  $("#btnLlmStart").disabled = false;
  refreshHealth();
};
if ($("#btnLlmStop")) {
  $("#btnLlmStop").onclick = async () => {
    $("#btnLlmStop").disabled = true;
    $("#btnLlmStop").textContent = "Stopping…";
    try {
      await api("/api/llm/unload", { method: "POST", body: "{}" });
    } catch (e) {
      alert("Stop Qwen failed: " + e.message);
    }
    $("#btnLlmStop").textContent = "Stop Qwen";
    $("#btnLlmStop").disabled = false;
    refreshHealth();
  };
}
$("#btnScan").onclick = async () => {
  $("#btnScan").disabled = true;
  try {
    const r = await api("/api/scan", { method: "POST", body: "{}" });
    alert(r.summary);
  } catch (e) {
    alert(e.message);
  }
  $("#btnScan").disabled = false;
};

// Restart Prompt Factory (in-place, system-agnostic). Visible on every tab.
function showRestartOverlay() {
  let ov = document.getElementById("pfRestartOverlay");
  if (ov) return ov;
  ov = document.createElement("div");
  ov.id = "pfRestartOverlay";
  ov.innerHTML =
    '<div class="box"><div class="spin"></div>' +
    '<div class="msg">Restarting The Forge…</div>' +
    '<div class="sub">The page reloads automatically when it’s back.</div></div>';
  document.body.appendChild(ov);
  return ov;
}

async function restartPf() {
  // No confirmation — click restarts immediately. Keep the overlay for feedback;
  // the page reloads itself when the new server is up.
  const btn = $("#btnRestartPf");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Restarting…";
  }
  const ov = showRestartOverlay();
  const oldStarted = _pfStartedAt;
  try {
    await api("/api/restart", { method: "POST" });
  } catch (e) {
    // Expected: the server may drop the connection as it exits.
  }
  const started = Date.now();
  const poll = async () => {
    try {
      const r = await fetch("/api/health", { cache: "no-store" });
      if (r.ok) {
        const h = await r.json().catch(() => ({}));
        // Only reload once the NEW process is up (its start time differs).
        if (oldStarted == null || h.started_at == null || h.started_at !== oldStarted) {
          location.reload();
          return;
        }
      }
    } catch (_) {}
    if (Date.now() - started > 180000) {
      const sub = ov.querySelector(".sub");
      if (sub) sub.textContent = "Taking longer than expected — reload manually if needed.";
    }
    setTimeout(poll, 1500);
  };
  // Give the process time to exit before we start polling for the new one.
  setTimeout(poll, 2500);
}
if ($("#btnRestartPf")) {
  $("#btnRestartPf").onclick = restartPf;
}

// Restart Comfy: kill ComfyUI by PID and start it again (an elevated task does
// that - this page cannot), then restart Forge so both come back clean.
async function restartComfyThenSf() {
  const live = (window.__vidq || []).some((q) => q.status === "running" || q.status === "queued");
  if (live && !(await skCancelGuard(
    "Restart ComfyUI now?\n\nThe picture that is rendering is lost. Then Forge restarts too.",
    "↻ Restart Comfy?"))) return;
  const btn = $("#btnRestartComfy");
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "Restarting Comfy…"; }
  try {
    await api("/api/engine/restart", { method: "POST", body: "{}" });
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = label; }
    skToast("Restart Comfy failed: " + e.message, "bad");
    return;
  }
  await restartPf();
}
// Retry all: every failed job goes back in the line, in order, and the line runs.
if ($("#btnQueueRetryAll")) {
  $("#btnQueueRetryAll").onclick = async (ev) => {
    ev.currentTarget.blur();
    try {
      const r = await api("/api/video/queue/retry-all", { method: "POST", body: "{}" });
      skToast(r.retried ? `re-queued ${r.retried} failed job(s)` + (r.resumed ? " - the held line was released" : "")
                        : "no failed jobs to retry", "ok");
    } catch (err) { skToast("Retry all failed: " + err.message, "bad"); }
  };
}
if ($("#btnRestartComfy")) {
  $("#btnRestartComfy").onclick = restartComfyThenSf;
}

// Cancelled jobs: every one is saved by date; put any back at the END of the
// line (the line is not started by this).
async function loadCancelledJobs() {
  const box = $("#cancelledList");
  if (!box) return;
  try {
    const d = await api("/api/video/queue/cancelled");
    const total = d.dates.reduce((n, x) => n + x.count, 0);
    if ($("#queueCancelledCount")) {
      $("#queueCancelledCount").textContent = total ? `— ${total} saved` : "— none saved yet";
    }
    box.innerHTML = d.dates.length
      ? d.dates.map((day) => {
          const waiting = day.items.filter((i) => i.restorable && !i.requeued_as).length;
          const rows = day.items.map((i) => {
            const lora = i.loras && i.loras.length ? "LoRA chip" : i.inline_lora ? "LoRA tag in prompt" : "no LoRA";
            const done = i.requeued_as ? ` · put back as ${escapeHtml(i.requeued_as)}` : (i.restorable ? "" : " · cannot be put back from here");
            const t = String(i.cancelled_at || "").slice(11, 16);
            return `<label class="row" style="align-items:center;gap:.5rem;padding:.1rem 0">
              <input type="checkbox" class="cj-pick" data-id="${escapeHtml(i.id)}" ${i.restorable && !i.requeued_as ? "" : "disabled"} />
              <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${escapeHtml(i.prompt || i.label || "")}">${escapeHtml(t)} · ${escapeHtml(i.id)} · ${escapeHtml((i.prompt || i.label || "").slice(0, 110))}</span>
              <span class="hint" style="white-space:nowrap">${lora}${done}</span></label>`;
          }).join("");
          return `<h4 style="margin:.7rem 0 .2rem">${escapeHtml(day.date)} <span class="hint">· ${day.count} cancelled</span>
            <button type="button" class="cj-day" data-day="${escapeHtml(day.date)}" ${waiting ? "" : "disabled"}>Put the whole day back (${waiting})</button></h4>${rows}`;
        }).join("")
      : '<p class="hint">Nothing cancelled yet.</p>';
  } catch (e) {
    box.innerHTML = `<p class="hint">Could not load: ${escapeHtml(e.message)}</p>`;
  }
}
async function requeueCancelled(payload) {
  const st = $("#cancelledStatus");
  try {
    const r = await api("/api/video/queue/cancelled/requeue", { method: "POST", body: JSON.stringify(payload) });
    const msg = `put ${r.requeued.length} back in the line` + (r.skipped.length ? ` · skipped ${r.skipped.length} (${r.skipped[0].why})` : "");
    if (st) st.textContent = msg;
    skToast(msg, r.requeued.length ? "ok" : "bad");
    loadCancelledJobs();
  } catch (e) {
    if (st) st.textContent = "failed: " + e.message;
    skToast("Could not put them back: " + e.message, "bad");
  }
}
if ($("#queueCancelled")) {
  $("#queueCancelled").addEventListener("toggle", () => { if ($("#queueCancelled").open) loadCancelledJobs(); });
  if ($("#btnCancelledRefresh")) $("#btnCancelledRefresh").onclick = loadCancelledJobs;
  if ($("#btnCancelledRequeueSel")) {
    $("#btnCancelledRequeueSel").onclick = () => {
      const ids = [...document.querySelectorAll("#cancelledList .cj-pick:checked")].map((x) => x.dataset.id);
      if (!ids.length) { if ($("#cancelledStatus")) $("#cancelledStatus").textContent = "tick the jobs you want back first"; return; }
      requeueCancelled({ ids });
    };
  }
  $("#cancelledList").addEventListener("click", (ev) => {
    const b = ev.target.closest && ev.target.closest(".cj-day");
    if (b && !b.disabled) requeueCancelled({ date: b.dataset.day });
  });
}

// Character
async function loadCharacter() {
  const p = await api("/api/character");
  ["display_name", "enhancers", "quality", "character", "eyes", "hair", "face", "negative_base"].forEach((k) => {
    const el = document.getElementById(k);
    if (el) el.value = p[k] || "";
  });
  const locked = (p.state || "") === "locked";
  $("#charState").textContent = `${p.state || "?"} rev ${p.revision || 0}`;
  $("#charState").className = "badge " + (locked ? "locked" : "editable");
  const fields = ["display_name", "enhancers", "quality", "character", "eyes", "hair", "face", "negative_base"];
  fields.forEach((k) => {
    const el = document.getElementById(k);
    if (el) el.disabled = locked;
  });
}
$("#btnLock").onclick = async () => {
  await api("/api/character/lock", { method: "POST", body: "{}" });
  loadCharacter();
};
$("#btnUnlock").onclick = async () => {
  await api("/api/character/unlock", { method: "POST", body: "{}" });
  loadCharacter();
};
$("#btnSaveChar").onclick = async () => {
  const body = {};
  ["display_name", "enhancers", "quality", "character", "eyes", "hair", "face", "negative_base"].forEach((k) => {
    body[k] = document.getElementById(k).value;
  });
  try {
    await api("/api/character", { method: "PUT", body: JSON.stringify(body) });
    loadCharacter();
  } catch (e) {
    alert(e.message);
  }
};

// Scene guidance (SFW/NSFW + categories)
let sceneRating = "sfw";
let sceneCategories = []; // from API
let selectedCatIds = new Set();
let selectedSubs = {}; // catId -> Set of sub names
let forceNsfwLevel = true;

async function loadSceneGuidance() {
  try {
    const data = await api("/api/scene-guidance");
    const st = data.state || {};
    sceneRating = (st.rating || "sfw").toLowerCase();
    forceNsfwLevel = st.force_nsfw_level !== false;
    selectedCatIds = new Set(st.selected_categories || []);
    selectedSubs = {};
    Object.entries(st.selected_subcategories || {}).forEach(([k, arr]) => {
      selectedSubs[k] = new Set(arr || []);
    });
    if ($("#forceNsfwLevel")) $("#forceNsfwLevel").checked = forceNsfwLevel;
    if ($("#defaultOutfitPct") && st.default_outfit_pct !== undefined) $("#defaultOutfitPct").value = st.default_outfit_pct;
    document.querySelectorAll(".seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.rating === sceneRating);
    });
    await refreshSceneTaxonomy();
    if (data.preview && data.preview.prompt_text && $("#scenePreview")) {
      $("#scenePreview").textContent = data.preview.prompt_text.slice(0, 1200);
    }
  } catch (e) {
    if ($("#scenePreview")) $("#scenePreview").textContent = "Scene guidance load failed: " + e.message;
  }
}

async function refreshSceneTaxonomy() {
  const data = await api("/api/scene-taxonomy?rating=" + encodeURIComponent(sceneRating));
  sceneCategories = data.categories || [];
  renderSceneCats();
  const hasNsfwActs = sceneCategories.some((c) => c.id === "actions_nsfw");
  const note = $("#sceneRatingNote");
  if (note) {
    note.textContent = hasNsfwActs
      ? "Includes Actions (NSFW) + Outfits (NSFW)."
      : "SFW mode: NSFW action/outfit categories are hidden — switch to NSFW or Both to use them.";
  }
}

function renderSceneCats() {
  const root = $("#sceneCats");
  if (!root) return;
  root.innerHTML = sceneCategories
    .map((cat) => {
      const on = selectedCatIds.has(cat.id);
      const subs = (cat.subcategories || []).map((x) => String(x));
      const subSet = selectedSubs[cat.id] || new Set();
      const ratingCls = (cat.rating || "both") === "nsfw" ? "nsfw" : (cat.rating === "sfw" ? "sfw" : "");
      return `<div class="scene-cat" data-id="${cat.id}">
        <h4>
          <input type="checkbox" class="cat-on" data-id="${cat.id}" ${on ? "checked" : ""} />
          ${cat.label}
          <span class="rating-tag ${ratingCls}">${cat.rating || "both"}</span>
        </h4>
        <div class="scene-subs">
          ${subs
            .map((s) => {
              const safe = s.replace(/"/g, "&quot;");
              return `<label><input type="checkbox" class="sub-on" data-id="${cat.id}" data-sub="${safe}" ${
                subSet.has(s) ? "checked" : ""
              } /> ${s}</label>`;
            })
            .join("")}
        </div>
      </div>`;
    })
    .join("");

  root.querySelectorAll(".cat-on").forEach((el) => {
    el.onchange = () => {
      const id = el.dataset.id;
      if (el.checked) selectedCatIds.add(id);
      else {
        selectedCatIds.delete(id);
        delete selectedSubs[id];
      }
      updateScenePreviewLocal();
    };
  });
  root.querySelectorAll(".sub-on").forEach((el) => {
    el.onchange = () => {
      const id = el.dataset.id;
      const sub = el.dataset.sub;
      if (!selectedSubs[id]) selectedSubs[id] = new Set();
      if (el.checked) {
        selectedSubs[id].add(sub);
        selectedCatIds.add(id);
        const catCb = root.querySelector(`.cat-on[data-id="${id}"]`);
        if (catCb) catCb.checked = true;
      } else {
        selectedSubs[id].delete(sub);
      }
      updateScenePreviewLocal();
    };
  });
}

/**
 * Default master negative — anti-underage tags from published community sources
 * (not invented). Combined from:
 * - Civitai generation negatives e.g. image 112130109:
 *   loli, child, young, childlike, teenage, young girl, young boy, underage
 * - Common Civitai TOS compliance guidance (negative: loli / child / minor)
 * - HF uncensored prompt dataset negatives listing: shota, aged down, lolita, teen
 */
const DEFAULT_MASTER_NEGATIVE =
  "loli, child, young, childlike, teenage, young girl, young boy, underage, " +
  "minor, shota, aged down, lolita, teen";

function masterNegativeValue() {
  const ta = $("#masterNegative");
  const v = (ta && ta.value || "").trim();
  return v || DEFAULT_MASTER_NEGATIVE;
}

function updateMasterMeta() {
  const ta = $("#masterPrompt");
  const meta = $("#masterPromptMeta");
  if (!meta) return;
  const n = (ta && ta.value || "").length;
  const nn = masterNegativeValue().length;
  const ex = evolveExtraValue().length;
  const extraBit = ex ? ` · extra ${ex} chars` : "";
  meta.textContent = n
    ? `${n} chars · neg ${nn} chars${extraBit}`
    : `empty · neg ${nn} chars${extraBit}`;
}

function evolveExtraValue() {
  return (($("#evolveExtra") && $("#evolveExtra").value) || "").trim();
}

let _aboutTimer = null;
async function saveEvolveAbout() {
  const el = $("#evolveAbout");
  if (!el) return;
  const st = $("#evolveAboutStatus");
  try {
    await api("/api/evolve-about", { method: "PUT", body: JSON.stringify({ about: el.value || "" }) });
    if (st) st.textContent = "Saved.";
  } catch (e) {
    if (st) st.textContent = "NOT saved: " + e.message;
  }
}
if ($("#evolveAbout")) {
  $("#evolveAbout").addEventListener("input", () => {
    try { localStorage.setItem("pf_about_draft", $("#evolveAbout").value || ""); } catch (_) {}
    clearTimeout(_aboutTimer);
    _aboutTimer = setTimeout(saveEvolveAbout, 600);
  });
  $("#evolveAbout").addEventListener("change", saveEvolveAbout);
}

let _reqTagsTimer = null;
async function saveRequiredTags() {
  const el = $("#requiredTags");
  if (!el) return;
  const st = $("#requiredTagsStatus");
  try {
    await api("/api/required-tags", { method: "PUT", body: JSON.stringify({ tags: el.value || "" }) });
    if (st) st.textContent = "Saved.";
  } catch (e) {
    if (st) st.textContent = "NOT saved: " + e.message;
  }
}
if ($("#requiredTags")) {
  $("#requiredTags").addEventListener("input", () => {
    try { localStorage.setItem("pf_reqtags_draft", $("#requiredTags").value || ""); } catch (_) {}
    clearTimeout(_reqTagsTimer);
    _reqTagsTimer = setTimeout(saveRequiredTags, 600);
  });
  $("#requiredTags").addEventListener("change", saveRequiredTags);
}

let _stripTimer = null;
async function saveStripPhrases() {
  const el = $("#stripPhrases");
  if (!el) return;
  const st = $("#stripPhrasesStatus");
  try {
    await api("/api/strip-phrases", { method: "PUT", body: JSON.stringify({ phrases: el.value || "" }) });
    if (st) st.textContent = "Saved.";
  } catch (e) {
    if (st) st.textContent = "NOT saved: " + e.message;
  }
}
if ($("#stripPhrases")) {
  $("#stripPhrases").addEventListener("input", () => {
    try { localStorage.setItem("pf_strip_draft", $("#stripPhrases").value || ""); } catch (_) {}
    clearTimeout(_stripTimer);
    _stripTimer = setTimeout(saveStripPhrases, 600);
  });
  $("#stripPhrases").addEventListener("change", saveStripPhrases);
}

async function loadMasterPrompt() {
  try {
    const r = await api("/api/master-prompt");
    if ($("#masterPrompt") && typeof r.text === "string") {
      $("#masterPrompt").value = r.text;
    }
    if ($("#masterNegative")) {
      const neg =
        typeof r.negative === "string" && r.negative.trim()
          ? r.negative
          : DEFAULT_MASTER_NEGATIVE;
      $("#masterNegative").value = neg;
    }
    if ($("#evolveExtra") && typeof r.extra === "string") {
      $("#evolveExtra").value = r.extra;
    }
    try {
      const ab = await api("/api/evolve-about");
      if ($("#evolveAbout") && typeof ab.about === "string") $("#evolveAbout").value = ab.about;
      if ($("#evolveAbout") && !(ab.about || "").trim()) {
        let d = "";
        try { d = localStorage.getItem("pf_about_draft") || ""; } catch (_) {}
        if (d.trim()) {
          $("#evolveAbout").value = d;
          saveEvolveAbout();    // put the restored text back on the server
        }
      }
    } catch (_) {}
    try {
      const rt = await api("/api/required-tags");
      if ($("#requiredTags") && typeof rt.tags === "string") $("#requiredTags").value = rt.tags;
      if ($("#requiredTags") && !(rt.tags || "").trim()) {
        let d = "";
        try { d = localStorage.getItem("pf_reqtags_draft") || ""; } catch (_) {}
        if (d.trim()) {
          $("#requiredTags").value = d;
          saveRequiredTags();
        }
      }
    } catch (_) {}
    try {
      const sp = await api("/api/strip-phrases");
      if ($("#stripPhrases") && typeof sp.phrases === "string") $("#stripPhrases").value = sp.phrases;
      if ($("#stripPhrases") && !(sp.phrases || "").trim()) {
        let d = "";
        try { d = localStorage.getItem("pf_strip_draft") || ""; } catch (_) {}
        if (d.trim()) {
          $("#stripPhrases").value = d;
          saveStripPhrases();
        }
      }
    } catch (_) {}
    updateMasterMeta();
  } catch (e) {
    if ($("#masterNegative") && !($("#masterNegative").value || "").trim()) {
      $("#masterNegative").value = DEFAULT_MASTER_NEGATIVE;
    }
    updateMasterMeta();
  }
}

async function saveMasterPrompt() {
  const text = ($("#masterPrompt") && $("#masterPrompt").value) || "";
  const negative = masterNegativeValue();
  const extra = evolveExtraValue();
  if ($("#masterNegative") && !($("#masterNegative").value || "").trim()) {
    $("#masterNegative").value = DEFAULT_MASTER_NEGATIVE;
  }
  try {
    await api("/api/master-prompt", {
      method: "PUT",
      body: JSON.stringify({ text, negative, extra }),
    });
  } catch (e) {
    // Older server without negative/extra fields — still try text-only
    await api("/api/master-prompt", {
      method: "PUT",
      body: JSON.stringify({ text }),
    });
  }
  updateMasterMeta();
  return { text, negative, extra };
}

function updateScenePreviewLocal() {
  const lines = [];
  lines.push("SCENE RATING MODE: " + sceneRating);
  sceneCategories.forEach((cat) => {
    if (selectedCatIds.size && !selectedCatIds.has(cat.id)) return;
    const subs = selectedSubs[cat.id];
    const list = subs && subs.size ? [...subs] : (cat.subcategories || []).slice(0, 4);
    list.forEach((s) => lines.push(`- ${cat.label}: ${s}`));
  });
  if ($("#scenePreview")) {
    $("#scenePreview").textContent =
      lines.join("\n") +
      (selectedCatIds.size === 0
        ? "\n\n(No categories selected → evolve uses ALL categories for this rating, sampled per job.)"
        : "");
  }
}

function sceneGuidancePayload() {
  const subs = {};
  Object.entries(selectedSubs).forEach(([k, set]) => {
    if (set && set.size) subs[k] = [...set];
  });
  return {
    rating: sceneRating,
    selected_categories: [...selectedCatIds],
    selected_subcategories: subs,
    force_nsfw_level: $("#forceNsfwLevel") ? $("#forceNsfwLevel").checked : true,
    default_outfit_pct: defaultOutfitPctValue(),
  };
}

/** "Keep my Master outfit on N% of jobs" - the number in the box, 0-100 (25 if empty). */
function defaultOutfitPctValue() {
  const el = $("#defaultOutfitPct");
  const n = el ? parseFloat(el.value) : NaN;
  return isNaN(n) ? 25 : Math.max(0, Math.min(100, Math.round(n)));
}
if ($("#defaultOutfitPct")) {
  // Save it as soon as you change it, so a queued run never uses an old number.
  $("#defaultOutfitPct").addEventListener("change", async () => {
    try {
      await api("/api/scene-guidance", { method: "PUT", body: JSON.stringify(sceneGuidancePayload()) });
      skToast("Saved: " + defaultOutfitPctValue() + "% of jobs keep the Master outfit", "ok");
    } catch (e) { skToast("Could not save: " + e.message); }
  });
}

document.querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    sceneRating = btn.dataset.rating;
    document.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    // drop selected cats that won't exist under new rating after refresh
    await refreshSceneTaxonomy();
    const allowed = new Set(sceneCategories.map((c) => c.id));
    selectedCatIds = new Set([...selectedCatIds].filter((id) => allowed.has(id)));
    Object.keys(selectedSubs).forEach((id) => {
      if (!allowed.has(id)) delete selectedSubs[id];
    });
    renderSceneCats();
    updateScenePreviewLocal();
    // Save the rating at once, so a queued run or a Transmute never uses the old one.
    try {
      await api("/api/scene-guidance", { method: "PUT", body: JSON.stringify(sceneGuidancePayload()) });
      skToast("Rating saved: " + sceneRating.toUpperCase(), "ok");
    } catch (e) { skToast("Could not save the rating: " + e.message); }
  });
});
if ($("#btnSceneSave")) {
  $("#btnSceneSave").onclick = async () => {
    try {
      const r = await api("/api/scene-guidance", {
        method: "PUT",
        body: JSON.stringify(sceneGuidancePayload()),
      });
      $("#scenePreview").textContent =
        "Saved.\n\n" + ($("#scenePreview").textContent || "");
      if (r.state) {
        /* keep local state */
      }
      alert("Scene guidance saved (used on Transmute / between rounds).");
    } catch (e) {
      alert(e.message);
    }
  };
}
if ($("#btnSceneSelectAll")) {
  $("#btnSceneSelectAll").onclick = () => {
    sceneCategories.forEach((c) => selectedCatIds.add(c.id));
    renderSceneCats();
    updateScenePreviewLocal();
  };
}
if ($("#btnSceneClear")) {
  $("#btnSceneClear").onclick = () => {
    selectedCatIds.clear();
    selectedSubs = {};
    renderSceneCats();
    updateScenePreviewLocal();
  };
}

if ($("#masterPrompt")) {
  // Editing master never updates checkboxes (by design)
  $("#masterPrompt").addEventListener("input", updateMasterMeta);
}
if ($("#masterNegative")) {
  $("#masterNegative").addEventListener("input", updateMasterMeta);
  if (!($("#masterNegative").value || "").trim()) {
    $("#masterNegative").value = DEFAULT_MASTER_NEGATIVE;
  }
}
if ($("#evolveExtra")) {
  $("#evolveExtra").addEventListener("input", updateMasterMeta);
}

// ── Face redraw (YOLO) settings ─────────────────────────────
async function loadFaceRedrawSettings() {
  const meta = $("#faceRedrawMeta");
  try {
    const r = await api("/api/face-redraw");
    const st = r.state || {};
    if ($("#faceRedrawEnabled")) $("#faceRedrawEnabled").checked = !!st.enabled;
    if ($("#faceRedrawDenoise"))
      $("#faceRedrawDenoise").value = st.denoise != null ? st.denoise : 0.35;
    if ($("#faceRedrawPrompt"))
      $("#faceRedrawPrompt").value = st.extra_prompt || "";

    const detSel = $("#faceRedrawDetector");
    if (detSel) {
      const dets = r.detectors || [];
      detSel.innerHTML = dets
        .map((d) => {
          const label = `${d.name}${d.kind ? " [" + d.kind + "]" : ""}`;
          return `<option value="${escapeHtml(d.kind || "bbox")}|${escapeHtml(d.name)}">${escapeHtml(label)}</option>`;
        })
        .join("");
      const want = `${st.detector_kind || "bbox"}|${st.detector_name || ""}`;
      if ([...detSel.options].some((o) => o.value === want)) detSel.value = want;
      else if (dets.length) {
        // prefer face_yolov8m
        const pref = dets.find((d) => /face_yolov8m/i.test(d.name));
        if (pref) detSel.value = `${pref.kind}|${pref.name}`;
      }
    }

    const ckSel = $("#faceRedrawCheckpoint");
    if (ckSel) {
      const cur = r.current_checkpoint || "";
      const list = r.checkpoints || [];
      ckSel.innerHTML =
        `<option value="">— same as main gen model${cur ? " (" + escapeHtml(cur) + ")" : ""} —</option>` +
        list
          .map(
            (n) =>
              `<option value="${escapeHtml(n)}">${escapeHtml(n)}</option>`
          )
          .join("");
      if (st.checkpoint && [...ckSel.options].some((o) => o.value === st.checkpoint)) {
        ckSel.value = st.checkpoint;
      }
    }

    if (meta) {
      meta.textContent = st.enabled
        ? `ON · ${st.detector_name || "?"} · denoise ${st.denoise ?? 0.35}`
        : "OFF";
    }
    applyFaceRedrawToDetailTab();
    updateDetailFaceSyncHint();
  } catch (e) {
    if (meta) meta.textContent = "load failed: " + e.message;
  }
}

function faceRedrawPayload() {
  const det = (($("#faceRedrawDetector") && $("#faceRedrawDetector").value) || "").split("|");
  return {
    enabled: !!($("#faceRedrawEnabled") && $("#faceRedrawEnabled").checked),
    detector_kind: det[0] || "bbox",
    detector_name: det[1] || "face_yolov8m.pt",
    checkpoint: ($("#faceRedrawCheckpoint") && $("#faceRedrawCheckpoint").value) || "",
    extra_prompt: ($("#faceRedrawPrompt") && $("#faceRedrawPrompt").value) || "",
    denoise: parseFloat(($("#faceRedrawDenoise") && $("#faceRedrawDenoise").value) || "0.35"),
    steps: 20,
    cfg: 5.0,
    conf: 0.35,
  };
}

async function saveFaceRedrawSettings() {
  const body = faceRedrawPayload();
  const r = await api("/api/face-redraw", {
    method: "PUT",
    body: JSON.stringify(body),
  });
  const st = r.state || body;
  if ($("#faceRedrawMeta")) {
    $("#faceRedrawMeta").textContent = st.enabled
      ? `Saved ON · ${st.detector_name} · denoise ${st.denoise}`
      : "Saved OFF";
  }
  // Keep Detail tab in lockstep (same detector / enabled hint)
  applyFaceRedrawToDetailTab();
  updateDetailFaceSyncHint();
  return st;
}

/** Push Generate → Face redraw detector into Detail tab slot 1. */
function applyFaceRedrawToDetailTab() {
  const fr = faceRedrawPayload();
  const kind1 = $("#detKind1");
  const model1 = $("#detModel1");
  if (!kind1 || !model1) return;
  if (fr.detector_kind && kind1.value !== fr.detector_kind) {
    kind1.value = fr.detector_kind;
    fillDetSelect("detKind1", "detModel1");
  }
  if (fr.detector_name) {
    // Ensure option exists
    if (![...model1.options].some((o) => o.value === fr.detector_name)) {
      const opt = document.createElement("option");
      opt.value = fr.detector_name;
      opt.textContent = fr.detector_name + " (from Face redraw)";
      model1.appendChild(opt);
    }
    model1.value = fr.detector_name;
  }
  // When face redraw is ON, Detailer 1 is the shared face detector (slot 2 optional)
  if (fr.enabled && $("#det2on") && $("#det2on").checked) {
    // leave slot 2 as user set it
  }
}

/** Pull Detail tab slot 1 into Face redraw UI (and optionally persist). */
function applyDetailTabToFaceRedraw(persist) {
  const kind1 = $("#detKind1");
  const model1 = $("#detModel1");
  const detSel = $("#faceRedrawDetector");
  if (!kind1 || !model1 || !detSel) return;
  const kind = kind1.value || "bbox";
  const name = model1.value || "";
  if (!name) return;
  const want = `${kind}|${name}`;
  if (![...detSel.options].some((o) => o.value === want)) {
    const opt = document.createElement("option");
    opt.value = want;
    opt.textContent = `${name} [${kind}]`;
    detSel.appendChild(opt);
  }
  detSel.value = want;
  if ($("#faceRedrawMeta")) {
    const on = $("#faceRedrawEnabled") && $("#faceRedrawEnabled").checked;
    $("#faceRedrawMeta").textContent = on
      ? `ON · ${name} (synced from Detail)`
      : `OFF · detector ${name} (synced from Detail)`;
  }
  updateDetailFaceSyncHint();
  if (persist) {
    saveFaceRedrawSettings().catch(() => {});
  }
}

function updateDetailFaceSyncHint() {
  const el = $("#detailFaceSyncHint");
  if (!el) return;
  const fr = faceRedrawPayload();
  if (fr.enabled) {
    el.hidden = false;
    el.textContent =
      `Linked to Generate → Face redraw: ON · detector ${fr.detector_name || "?"} ` +
      `(Detailer 1 matches; auto-redraw runs after each gen).`;
  } else {
    el.hidden = false;
    el.textContent =
      `Linked to Generate → Face redraw: OFF · Detailer 1 detector is shared ` +
      `(${fr.detector_name || "not set"}). Enable Face redraw on Generate for auto post-pass.`;
  }
}

if ($("#btnFaceRedrawSave")) {
  $("#btnFaceRedrawSave").onclick = async () => {
    try {
      await saveFaceRedrawSettings();
      if ($("#genLog")) {
        const st = faceRedrawPayload();
        $("#genLog").textContent +=
          `Face redraw settings saved · enabled=${st.enabled} · synced → Detail tab\n`;
      }
    } catch (e) {
      alert("Face redraw save failed: " + e.message);
    }
  };
}
if ($("#faceRedrawEnabled")) {
  $("#faceRedrawEnabled").onchange = () => {
    if ($("#faceRedrawMeta")) {
      const on = $("#faceRedrawEnabled").checked;
      $("#faceRedrawMeta").textContent = on
        ? "ON (click Save to persist)"
        : "OFF (click Save to persist)";
    }
    applyFaceRedrawToDetailTab();
    updateDetailFaceSyncHint();
    // Persist toggle so Detail + runner stay consistent
    saveFaceRedrawSettings().catch(() => {});
  };
}
if ($("#faceRedrawDetector")) {
  $("#faceRedrawDetector").onchange = () => {
    applyFaceRedrawToDetailTab();
    updateDetailFaceSyncHint();
    saveFaceRedrawSettings().catch(() => {});
  };
}
if ($("#btnMasterSave")) {
  $("#btnMasterSave").onclick = async () => {
    try {
      const r = await saveMasterPrompt();
      if ($("#genLog")) {
        $("#genLog").textContent =
          `Master saved · pos ${ (r.text || "").length } chars · neg ${ (r.negative || "").length } chars\n`;
      }
    } catch (e) {
      alert("Save master failed: " + e.message);
    }
  };
}
function setMasterEvolveStatus(html, cls) {
  const el = $("#masterEvolveStatus");
  if (!el) return;
  el.innerHTML = html;
  el.classList.remove("evolve-working", "evolve-done", "evolve-fail");
  if (cls) el.classList.add(cls);
}


// Generate — jobs with full editable prompts
let jobsCache = [];

function collectJobsFromUi() {
  const cards = $$("#jobsList .job-card");
  return jobsCache.map((j, idx) => {
    const card = cards[idx];
    const out = { ...j };
    if (card) {
      const pos = card.querySelector("textarea.job-positive");
      const neg = card.querySelector("textarea.job-negative");
      if (pos) out.positive = pos.value;
      if (neg) out.negative = neg.value;
    }
    // strip ephemeral fields before save (server also cleans)
    delete out.positive_stitched;
    delete out.negative_stitched;
    delete out.stitch_error;
    return out;
  });
}

function desiredJobsCount() {
  const n = parseInt(($("#jobsPerRound") && $("#jobsPerRound").value) || "10", 10);
  if (!Number.isFinite(n) || n < 1) return 10;
  return Math.min(64, Math.max(1, n));
}

let _jobsReloadTimer = null;

// ── Round tabs: each round of a multi-round run has its own prompt set ──
let activeRound = 0;

function desiredRoundsCount() {
  const n = parseInt(($("#numRounds") && $("#numRounds").value) || "1", 10);
  return Math.max(1, Math.min(isNaN(n) ? 1 : n, 50));
}

function renderRoundTabs() {
  const el = $("#roundTabs");
  if (!el) return;
  const n = desiredRoundsCount();
  if (activeRound >= n) activeRound = 0;
  const lbl = $("#evolveAllLabel");
  if (lbl) lbl.textContent = n > 1 ? `Transmute all ${n} rounds` : "Transmute scenes";
  if (n <= 1) {
    el.innerHTML = "";
    activeRound = 0;
    return;
  }
  el.innerHTML = Array.from({ length: n }, (_, i) => {
    const cls = i === activeRound ? "round-tab active" : "round-tab";
    return `<button type="button" class="${cls}" data-round="${i}" title="Round ${i + 1} prompt set">${i + 1}</button>`;
  }).join("");
  el.querySelectorAll(".round-tab").forEach((b) => {
    b.onclick = () => {
      activeRound = parseInt(b.dataset.round, 10) || 0;
      renderRoundTabs();
      loadJobs();
    };
  });
}

async function loadJobs(opts) {
  const forceCount = opts && opts.count != null ? opts.count : desiredJobsCount();
  // Keep viewport still when Gemma reloads job cards (no jump to Jobs list)
  const keepScroll = !(opts && opts.allowScroll);
  const sx = keepScroll ? window.scrollX : 0;
  const sy = keepScroll ? window.scrollY : 0;
  const data = await api(
    "/api/jobs?count=" + encodeURIComponent(forceCount) + "&round=" + activeRound
  );
  jobsCache = data.jobs || [];
  window.__jobsTabExists = data.tab_exists !== false;
  const el = $("#jobsList");
  if (!el) return;
  const jl = $("#jobsCountLabel");
  if (jl) {
    const rd = desiredRoundsCount() > 1 ? ` · round ${activeRound + 1}` : "";
    const frozen =
      activeRound > 0
        ? window.__jobsTabExists
          ? " · transmuted ✓"
          : " · not transmuted yet (shows round 1)"
        : "";
    jl.textContent = `(${jobsCache.length} cards${rd}${frozen})`;
  }
  el.innerHTML = jobsCache
    .map((j, idx) => {
      const mut = j.mutable || {};
      const pos = j.positive || j.positive_stitched || "";
      const neg = j.negative || j.negative_stitched || "";
      const ov = j.positive_override ? " · edited" : "";
      const err = j.stitch_error
        ? `<div class="job-meta" style="color:var(--danger)">stitch: ${j.stitch_error}</div>`
        : "";
      const jid = j.id || `j${String(idx + 1).padStart(2, "0")}`;
      return `<div class="job-card" data-idx="${idx}" data-id="${jid}">
        <div class="job-head">
          <strong>${jid}</strong>
          <span class="job-meta">seed ${j.seed_base ?? "?"}${ov}</span>
          <span class="job-meta">${mut.action || mut.pose || "—"} · ${mut.outfit || ""} @ ${mut.setting || ""}</span>
          <span class="job-meta">${(mut.nsfw_level || "sfw").toUpperCase()}</span>
        </div>
        ${err}
        <label class="job-prompt">Positive (full prompt — edit freely)
          <textarea class="job-positive" rows="8" data-idx="${idx}">${escapeHtml(pos)}</textarea>
        </label>
        <label class="job-prompt">Negative
          <textarea class="job-negative" rows="2" data-idx="${idx}">${escapeHtml(neg)}</textarea>
        </label>
      </div>`;
    })
    .join("");
  el.querySelectorAll("textarea").forEach((ta) => {
    ta.addEventListener("input", () => {
      const card = ta.closest(".job-card");
      if (card) card.classList.add("dirty");
    });
  });
  if (keepScroll) {
    // Restore after layout; rAF covers late font/layout shifts from tall textareas
    const restore = () => window.scrollTo(sx, sy);
    restore();
    requestAnimationFrame(restore);
  }
}

/** Debounced: Jobs field change → pad/reload j01..jN cards */
function scheduleJobsReloadFromCount() {
  updateGenBatchLabel();
  if (_jobsReloadTimer) clearTimeout(_jobsReloadTimer);
  _jobsReloadTimer = setTimeout(() => {
    loadJobs().catch((e) => {
      if ($("#genLog")) $("#genLog").textContent += "jobs reload: " + e.message + "\n";
    });
  }, 250);
}

function escapeHtml(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function saveJobPromptEdits() {
  const jobs = collectJobsFromUi();
  await api("/api/jobs", {
    method: "PUT",
    body: JSON.stringify({ jobs, round: activeRound }),
  });
  await loadJobs();
  return jobs.length;
}

/* ── "Transmuting…" overlay ───────────────────────────────────────
 *
 * Transmuting a full set of cards takes minutes. All it used to show was a
 * small caption beside the button, so the page looked frozen and the button
 * got pressed again. This covers the screen while the work runs and closes
 * itself the moment it finishes — success OR failure, so it can never trap
 * the page behind a panel that will not go away.
 */
function txOpen(sub) {
  let el = $("#txOverlay");
  if (!el) {
    el = document.createElement("div");
    el.id = "txOverlay";
    el.className = "tx-overlay";
    // A spinning badge in the corner is all the signal that is needed. No
    // full-screen panel, no expand button — covering the whole app for
    // several minutes to say "still working" was the wrong trade.
    el.innerHTML = `
      <div class="tx-panel">
        <img class="tx-sigil" src="/static/img/evolve_sigil.webp" alt=""
             onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'tx-sigil',textContent:'⚗'}))" />
        <div class="tx-text">
          <div class="tx-title">Transmuting</div>
          <div class="tx-sub" id="txSub"></div>
        </div>
      </div>`;
    document.body.appendChild(el);
  }
  txSay(sub || "starting…");
  el.style.display = "flex";
}

function txSay(sub) {
  const s = $("#txSub");
  if (s) s.textContent = sub || "";
}

function txClose() {
  const el = $("#txOverlay");
  if (el) el.style.display = "none";
}

/* Watch a transmute that is ALREADY running and drive the overlay from it.
 *
 * The pass runs on the server, so refreshing the page used to lose all sight
 * of it — the overlay vanished and nothing said the work was still going.
 * This re-attaches to whatever is in flight, and is also what the button
 * itself uses after it starts a pass. */
function txWatch(rounds) {
  if (txWatch._timer) clearInterval(txWatch._timer);
  const st = $("#evolveAllStatus");
  const btn = $("#btnEvolveAll");
  if (btn) btn.disabled = true;
  txWatch._timer = setInterval(async () => {
    let s;
    try {
      s = await api("/api/rounds/evolve-all/status");
    } catch (_) {
      return;
    }
    const total = rounds || s.total || 1;
    if (s.running) {
      const n = Math.min((s.current || 0) + 1, total);
      if (st) st.textContent = `⏳ round ${n}/${total}…`;
      txSay(`tab ${n} of ${total}…` + (s.elapsed ? `  (${s.elapsed}s)` : ""));
      return;
    }
    clearInterval(txWatch._timer);
    txWatch._timer = null;
    txClose();
    if (btn) btn.disabled = false;
    if (st) st.textContent = s.error ? "✗ " + String(s.error).slice(0, 60)
                                     : `✓ ${total} round tab(s) ready`;
    if (s.error) skToast("Transmute failed: " + String(s.error).slice(0, 120));
    if (typeof renderRoundTabs === "function") renderRoundTabs();
    if (typeof loadJobs === "function") loadJobs();
  }, 2500);
}

// On load: if a pass is already running, show the overlay again.
(async () => {
  try {
    const s = await api("/api/rounds/evolve-all/status");
    if (s && s.running) {
      txOpen("reconnecting…");
      txWatch(s.total || 0);
    }
  } catch (_) {}
})();

// ⚡ The Evolve button: 1 round = evolve the current cards (classic);
// 2+ rounds = one chained Qwen pass fills every round tab.
if ($("#btnEvolveAll")) {
  $("#btnEvolveAll").onclick = async () => {
    const st = $("#evolveAllStatus");
    const rounds = desiredRoundsCount();
    if (rounds < 2) {
      // finally, not then: a failure must still take the panel away.
      txOpen("rewriting the cards on this tab…");
      try {
        return await evolveActiveTab();
      } finally {
        txClose();
      }
    }
    try {
      // carry unsaved master/extra like the single Evolve button does
      const body = {
        rounds,
        jobs_count: desiredJobsCount(),
        master_prompt: ($("#masterPrompt") && $("#masterPrompt").value) || null,
        master_negative: typeof masterNegativeValue === "function" ? masterNegativeValue() : null,
        extra: typeof evolveExtraValue === "function" ? evolveExtraValue() : null,
      };
      await api("/api/rounds/evolve-all", { method: "POST", body: JSON.stringify(body) });
      if (st) st.textContent = "⏳ transmuting…";
      txOpen(`tab 1 of ${rounds}…`);
      txWatch(rounds);
    } catch (e) {
      txClose();
      if (st) st.textContent = "✗ " + e.message.slice(0, 60);
      $("#btnEvolveAll").disabled = false;
    }
  };
}

if ($("#btnJobsRefresh")) $("#btnJobsRefresh").onclick = () => loadJobs();
if ($("#btnJobsSave")) {
  $("#btnJobsSave").onclick = async () => {
    try {
      const n = await saveJobPromptEdits();
      $("#genLog").textContent = `Saved prompt edits for ${n} job(s).\n`;
    } catch (e) {
      alert("Save failed: " + e.message);
    }
  };
}

/** Last profile the user chose (or loaded from config). Survives select rebuilds. */
let _preferredImageProfile = null;

/** Set for ONE model-list load right after the user picks a profile by hand.
 *
 * Why: loadCheckpoints trusts the SAVED model's real architecture over the saved profile. Pick Krea 2 while an
 * Anima model is still saved and the server answers "detected: anima", so the page snapped the dropdown back to
 * Anima and never offered a Krea 2 model. A profile you chose on purpose must win; the model follows it. */
let _userPickedProfile = null;

/** The family of a model name, from the server's table. That table uses backslashes for some names and the
 *  saved model uses forward slashes, so both spellings are tried. */
function archOfModel(name) {
  const a = window.__archByName || {};
  const n = String(name || "");
  return String(a[n] || a[n.replace(/\//g, "\\")] || a[n.replace(/\\/g, "/")] || "").toLowerCase();
}

function currentImageProfile() {
  const sel = $("#imageProfileSelect");
  const v = (sel && sel.value) || _preferredImageProfile || "illustrious";
  return String(v).toLowerCase().trim() || "illustrious";
}

/** CFG that suits a family, applied when the model or profile changes.
 *
 * Krea 2 Turbo is guidance-distilled: its own reference workflow runs cfg 1.0,
 * and at 4 it still renders but contrast and colour burn out. Everything else
 * runs at 4, which is what both CFG inputs already default to.
 *
 * Sets the input only. Both CFG boxes are read at generate time, so there is
 * nothing to persist and no save to trigger.
 */
const CFG_BY_PROFILE = { krea2: 1, k2: 1, kroma: 1, chimera: 1 };

function cfgForProfile(profile) {
  const v = CFG_BY_PROFILE[String(profile || "").toLowerCase().trim()];
  return v === undefined ? 4 : v;
}

/* The Mountain's Width / Height / Steps / CFG are remembered PER IMAGE PROFILE, on this device.
 *
 * They used to reset on every refresh and after every queued job: the page reloaded them from the server's saved
 * defaults, and the server never kept yours (it saved only the model name and dropped the rest; fixed in
 * generation_settings.py, which needs a Forge restart). A value you typed now wins over the server's copy, so it
 * works on its own. Krea 2 (CFG 1) and Anima (CFG 4) each keep their own numbers. */
const _GEN_TUNE_IDS = ["genWidth", "genHeight", "genSteps", "genCfg"];

/** At page start the profile list has not loaded yet, so "the profile in use" is unknown: use the last one you used. */
function genTuneProfile() {
  let last = "";
  try { last = localStorage.getItem("pf_gen_last_profile") || ""; } catch (_) { /* optional */ }
  const sel = $("#imageProfileSelect");
  return (sel && sel.value) || _preferredImageProfile || last || "illustrious";
}

function genTuneKey(id, profile) { return "pf_gen_" + (profile || genTuneProfile()) + "_" + id; }

function genTuneStored(id, profile) {
  try { return localStorage.getItem(genTuneKey(id, profile)); } catch (_) { return null; }
}

function genTuneSave(id) {
  const el = $("#" + id);
  if (!el || String(el.value).trim() === "") return;
  try {
    localStorage.setItem(genTuneKey(id), String(el.value));
    localStorage.setItem("pf_gen_last_profile", genTuneProfile());
  } catch (_) { /* optional */ }
}

/** Put this profile's remembered numbers back into the boxes (only the ones you have ever set). */
function genTuneRestore(profile) {
  _GEN_TUNE_IDS.forEach((id) => {
    const v = genTuneStored(id, profile);
    const el = $("#" + id);
    if (el && v !== null && v !== "") el.value = v;
  });
}

function applyCfgForProfile(profile, inputSel) {
  const el = $(inputSel);
  if (!el) return;
  const mine = inputSel === "#genCfg" ? genTuneStored("genCfg", profile) : null;
  const want = mine !== null && mine !== "" && !isNaN(parseFloat(mine)) ? parseFloat(mine) : cfgForProfile(profile);
  if (parseFloat(el.value) === want) return;
  el.value = String(want);
  try {
    skToast(`CFG → ${want} for ${profile}.`);
  } catch (_) {}
}

/** Warn before a render that would restart the image engine mid-job.
 *
 * Krea 2 runs ComfyUI with --lowvram; every other profile runs --highvram.
 * Forge switches those flags for you, but switching means recycling :7823 —
 * which kills whatever is already rendering. So ask first, and only when it
 * actually matters: a restart is really needed AND something is in flight.
 *
 * Returns false only when the user backs out. Any failure of the check itself
 * returns true: a broken warning must never be the thing that blocks a render.
 */
async function confirmEngineSwitch(profile, instance) {
  try {
    const d = await api(
      "/api/engine/mode?profile=" + encodeURIComponent(profile || "") +
      (instance ? "&instance=" + encodeURIComponent(instance) : "")
    );
    if (!d || !d.restart_needed || !d.busy) return true;
    const n = (d.running || 0) + (d.pending || 0);
    const plural = n === 1 ? "" : "s";
    return confirm(
      `"${profile}" needs the image engine restarted (${d.live} → ${d.want}).\n\n` +
      `${n} job${plural} ${n === 1 ? "is" : "are"} running or queued right now, and ` +
      `the restart WILL fail ${n === 1 ? "it" : "them"}.\n\n` +
      `Cancel and wait for the queue to drain, or OK to switch anyway.`
    );
  } catch (_) {
    return true;
  }
}

/** Infer architecture from checkpoint / unet filename. */
function inferProfileFromModel(name) {
  const n = String(name || "").toLowerCase().replace(/\\/g, "/");
  if (!n) return null;
  // Pure Anima DiT (not *illustrious* hybrids)
  if (n.includes("anima") && !n.includes("illustrious") && !n.includes("illust")) {
    return "anima";
  }
  // Krea 2 (K2) before Flux: K2 is its own DiT, but its filenames contain
  // the bare word "krea" (the official release is krea2_turbo_fp8), so the
  // Flux test below would claim it and load the wrong graph.
  if (
    n.includes("krea2") ||
    n.includes("krea_2") ||
    n.includes("krea-2") ||
    n.includes("kroma") ||
    n.includes("chimera")
  ) {
    return "krea2";
  }
  if (n.includes("flux") || n.includes("krea")) return "fluxkrea2";
  if (
    n.includes("illust") ||
    n.includes("noob") ||
    n.includes("pony") ||
    n.includes("nova") ||
    n.includes("wai")
  ) {
    return "illustrious";
  }
  return null;
}

/* Checkpoint dropdowns: grouped by model family, A-Z inside each family.
 * The family is the one sniffed from the file (arch_by_name, covers every
 * checkpoint). A model the server could not sniff falls back to its name. */
const _CKPT_FAMILIES = [
  ["krea2", "Krea 2"],
  ["anima", "Anima"],
  ["illustrious", "Illustrious / SDXL"],
  ["flux", "Flux"],
  ["other", "Other"],
];
function ckptFamilyOf(name, archByName) {
  let f = String((archByName && archByName[name]) || inferProfileFromModel(name) || "other").toLowerCase();
  if (f === "fluxkrea2") f = "flux";
  return _CKPT_FAMILIES.some((x) => x[0] === f) ? f : "other";
}
function ckptOptionsHtml(names, friendly, archByName) {
  friendly = friendly || {};
  const label = (n) => friendly[n] || n;
  const by = {};
  (names || []).forEach((n) => { (by[ckptFamilyOf(n, archByName)] = by[ckptFamilyOf(n, archByName)] || []).push(n); });
  const opt = (n) =>
    `<option value="${n.replace(/"/g, "&quot;")}" title="${escapeHtml(n)}">${escapeHtml(label(n))}</option>`;
  return _CKPT_FAMILIES
    .filter(([k]) => (by[k] || []).length)
    .map(([k, title]) =>
      `<optgroup label="${title}">` +
      by[k].slice().sort((a, b) => label(a).toLowerCase().localeCompare(label(b).toLowerCase())).map(opt).join("") +
      `</optgroup>`)
    .join("");
}

/**
 * SwarmUI "Resolution" / rawresolution presets (same labels + pixels as SwarmUI
 * Image Generation tile / T2IParamTypes aspect list at SDXL base ~1MP).
 * Dropdown is better than a wall of buttons — matches SwarmUI UX.
 */
const SWARM_RES_PRESETS = [
  { w: 1024, h: 1024, label: "1:1 (Square)" },
  { w: 1152, h: 896, label: "4:3 (Old PC)" },
  { w: 1216, h: 832, label: "3:2 (Semi-wide)" },
  { w: 1280, h: 800, label: "8:5 (Wide)" },
  { w: 1344, h: 768, label: "16:9 (Standard Widescreen)" },
  { w: 1536, h: 640, label: "21:9 (Ultra-Widescreen)" },
  { w: 896, h: 1152, label: "3:4 (Portrait)" },
  { w: 832, h: 1216, label: "2:3 (Semi-tall)" },
  { w: 800, h: 1280, label: "5:8 (Tall)" },
  { w: 768, h: 1344, label: "9:16 (Very Tall)" },
  { w: 640, h: 1536, label: "9:21 (Ultra-Tall)" },
];

function fillResPresetSelect() {
  const sel = $("#genResPreset");
  if (!sel || sel.dataset.filled === "1") return;
  const opts = SWARM_RES_PRESETS.map(
    (p) =>
      `<option value="${p.w}x${p.h}">${p.label} — ${p.w}×${p.h}</option>`
  );
  opts.push(`<option value="custom">Custom (edit Width/Height)</option>`);
  sel.innerHTML = opts.join("");
  sel.dataset.filled = "1";
  // Default = Swarm 2:3 Semi-tall (832×1216) when fields still at stock defaults
  const w = parseInt(($("#genWidth") && $("#genWidth").value) || "0", 10);
  const h = parseInt(($("#genHeight") && $("#genHeight").value) || "0", 10);
  const mineSet = genTuneStored("genWidth") !== null || genTuneStored("genHeight") !== null;
  if (!mineSet && ((w === 832 && h === 1216) || (w === 1024 && h === 1024) || (!w && !h))) {
    if ($("#genWidth")) $("#genWidth").value = 832;
    if ($("#genHeight")) $("#genHeight").value = 1216;
    sel.value = "832x1216";
  }
}

function applyResPresetFromSelect() {
  const sel = $("#genResPreset");
  if (!sel || sel.value === "custom") return;
  const m = String(sel.value || "").match(/^(\d+)x(\d+)$/i);
  if (!m) return;
  if ($("#genWidth")) $("#genWidth").value = m[1];
  if ($("#genHeight")) $("#genHeight").value = m[2];
  genTuneSave("genWidth");
  genTuneSave("genHeight");
}

function syncResPresetFromFields() {
  const sel = $("#genResPreset");
  if (!sel) return;
  fillResPresetSelect();
  const w = parseInt(($("#genWidth") && $("#genWidth").value) || "0", 10);
  const h = parseInt(($("#genHeight") && $("#genHeight").value) || "0", 10);
  const key = `${w}x${h}`;
  const hit = SWARM_RES_PRESETS.find((p) => p.w === w && p.h === h);
  sel.value = hit ? key : "custom";
}

function multiGenOn() {
  return !!( $("#multiGen") && $("#multiGen").checked );
}

function updateGenBatchLabel() {
  const jobs = desiredJobsCount();
  let imgs = parseInt(($("#imagesPerJob") && $("#imagesPerJob").value) || "4", 10) || 4;
  const multi = multiGenOn();
  if (multi && imgs > 10) {
    imgs = 10;
    if ($("#imagesPerJob")) $("#imagesPerJob").value = "10";
  }
  if ($("#imagesPerJob")) {
    $("#imagesPerJob").max = multi ? "10" : "32";
  }
  const rounds = parseInt(($("#numRounds") && $("#numRounds").value) || "1", 10) || 1;
  const perRound = jobs * imgs;
  const total = perRound * rounds;
  const btn = $("#btnRun");
  if (btn && !btn.disabled) {
    const mode = multi ? " multi" : "";
    btn.textContent =
      rounds > 1
        ? `Queue ${jobs}×${imgs}${mode} × ${rounds} rounds (${total})`
        : `Queue ${jobs}×${imgs}${mode}`;
  }
  const tot = $("#genBatchTotal");
  if (tot) {
    const multiHint = multi
      ? ` · multi-gen: ${imgs}/prompt in 1 pass`
      : "";
    tot.textContent =
      rounds > 1
        ? `= ${jobs} jobs × ${imgs} img × ${rounds} rounds → ${total} total${multiHint}`
        : `= ${perRound} images / round${multiHint}`;
  }
  const jl = $("#jobsCountLabel");
  // Prefer live card count when loaded; otherwise show field value
  if (jl && !(jobsCache && jobsCache.length)) {
    jl.textContent = `(${jobs} cards — will load)`;
  }
}

function applyGenSettingsForm(data) {
  const g = (data && data.generation) || {};
  const b = (data && data.batch) || {};
  const set = (id, val) => {
    const el = $("#" + id);
    if (el && val != null && val !== "") el.value = val;
  };
  fillResPresetSelect();
  // YOUR last-typed values (localStorage) beat server config — this is what
  // used to reset Jobs/Rounds/Images on every refresh.
  const stored = (id) => localStorage.getItem("pf_gen_" + id);
  if (stored("jobsPerRound") === null) set("jobsPerRound", b.jobs_per_round);
  if (stored("imagesPerJob") === null) set("imagesPerJob", b.images_per_job);
  if ($("#multiGen") && stored("multiGen") === null)
    $("#multiGen").checked = !!b.multi_gen;
  set("genWidth", g.width);
  set("genHeight", g.height);
  set("genSteps", g.steps);
  set("genCfg", g.cfg);
  genTuneRestore(currentImageProfile());             // what YOU set for this profile beats the server's saved default
  syncResPresetFromFields();
  updateGenBatchLabel();
  // Keep job cards in sync with Jobs field from config
  loadJobs().catch(() => {});
}

async function loadCheckpoints(_retry) {
  const sel = $("#ckptSelect");
  const hint = $("#ckptHint");
  if (!sel) return;
  const profile = currentImageProfile();
  const filter =
    $("#ckptShowAll") && $("#ckptShowAll").checked ? "all" : profile;
  const prev = sel.value;
  hint.textContent = "Loading models…";
  try {
    const data = await apiCached("/api/generation?filter=" + encodeURIComponent(filter) + instQS("generate"));
    // The checkpoint file's REAL architecture wins over the saved profile —
    // a saved profile can drift from the model actually selected.
    const userProf = _userPickedProfile;               // a profile picked by hand wins over the old model's family
    const detected = userProf ? "" : (data.detected_profile || "").toLowerCase();
    // Sync profile dropdown from server if we have no user preference yet
    const savedProf =
      userProf || detected || (data.generation && data.generation.image_profile) || null;
    if (savedProf) {
      _preferredImageProfile = String(savedProf).toLowerCase();
      const imgSel = $("#imageProfileSelect");
      if (imgSel && [...imgSel.options].some((o) => o.value === _preferredImageProfile && !o.disabled)) {
        imgSel.value = _preferredImageProfile;
      }
    }
    // Boot race: the profile <select> is filled by the resource poll, so the
    // first call here can filter by the fallback ("illustrious") while the
    // real profile is something else. Re-fetch once with the right filter.
    if (
      !_retry &&
      filter !== "all" &&
      _preferredImageProfile &&
      _preferredImageProfile !== filter
    ) {
      const imgSel2 = $("#imageProfileSelect");
      if (imgSel2 && [...imgSel2.options].some((o) => o.value === _preferredImageProfile)) {
        imgSel2.value = _preferredImageProfile;
      }
      return loadCheckpoints(true);
    }
    window.__archByName = data.arch_by_name || {};
    applyGenSettingsForm(data);
    const list = data.checkpoints || [];
    const current = data.current || (data.generation && data.generation.checkpoint) || "";
    // Ensure current is in the list even if filter excluded it — but NOT when it belongs to the other family
    // you just switched away from (an Anima model in the Krea 2 list is exactly what made the profile bounce back).
    const opts = list.slice();
    const currentIsOtherFamily = !!userProf && !!archOfModel(current) && archOfModel(current) !== userProf;
    if (current && !currentIsOtherFamily && !opts.some((x) => x === current)) opts.unshift(current);
    // Registry: show the friendly name, keep the REAL filename as the value
    const friendly = data.friendly_names || {};
    window.__friendlyNames = friendly;
    sel.innerHTML = ckptOptionsHtml(opts, friendly, window.__archByName);
    let pick = prev && opts.includes(prev) ? prev : current && opts.includes(current) ? current : opts[0] || "";
    if (userProf) {
      // The model must belong to the profile you chose: the one you used last for it, else the first that fits.
      let last = "";
      try { last = localStorage.getItem("pf_last_ckpt_" + userProf) || ""; } catch (_) { /* optional */ }
      pick = (last && opts.includes(last) && archOfModel(last) === userProf) ? last
        : (opts.find((o) => archOfModel(o) === userProf) || opts[0] || "");
    }
    if (pick) sel.value = pick;
    if (userProf) {
      _userPickedProfile = null;                      // one load only
      if (pick) {                                     // save the pair together, so the next page load agrees with it
        try {
          await api("/api/generation", {
            method: "PUT",
            body: JSON.stringify({ checkpoint: pick, image_profile: userProf, persist: true }),
          });
        } catch (_) { /* the dropdown still shows the right pair */ }
      }
      applyCfgForProfile(userProf, "#genCfg");
    }
    const src = data.source || "?";
    const err = data.comfy_error ? ` (${data.comfy_error})` : "";
    const kind = data.model_kind === "unet" ? "UNETs/GGUFs" : "checkpoints";
    const active = currentImageProfile();
    hint.textContent =
      `${opts.length} ${kind} · profile=${active} · source=${src}${err}` +
      (filter === "all" ? " · showing ALL" : "");
  } catch (e) {
    _userPickedProfile = null;
    hint.textContent = "Failed to load models: " + e.message;
  }
  loadLocalLoraDropdown(); // lora list always follows the loaded checkpoint
}
if ($("#btnCkptRefresh"))
  $("#btnCkptRefresh").onclick = () => { clearInstListCache(); loadCheckpoints(); };
if ($("#ckptSelect"))
  $("#ckptSelect").onchange = async () => {
    // Follow the picked model's true architecture
    const arch = (window.__archByName || {})[$("#ckptSelect").value];
    // Krea 2 needs cfg 1; everything else 4. Use the sniffed architecture
    // when we have it, the filename otherwise — a model can be picked from
    // "Show all" before the server has sniffed it.
    applyCfgForProfile(
      arch || inferProfileFromModel($("#ckptSelect").value) || currentImageProfile(),
      "#genCfg"
    );
    try { localStorage.setItem("pf_last_ckpt_" + (arch || currentImageProfile()), $("#ckptSelect").value); } catch (_) { /* optional */ }
    const imgSel = $("#imageProfileSelect");
    if (arch && imgSel && imgSel.value !== arch) {
      const opt = [...imgSel.options].find((o) => o.value === arch && !o.disabled);
      if (opt) {
        imgSel.value = arch;
        _preferredImageProfile = arch;
        try {
          await api("/api/generation", {
            method: "PUT",
            body: JSON.stringify({ image_profile: arch, persist: true }),
          });
        } catch (_) {}
      }
    }
    loadLocalLoraDropdown();
  };
if ($("#ckptShowAll")) $("#ckptShowAll").onchange = loadCheckpoints;
if ($("#imageProfileSelect")) {
  $("#imageProfileSelect").onchange = async () => {
    const profile = currentImageProfile();
    _preferredImageProfile = profile;
    _userPickedProfile = profile;                     // see the note on _userPickedProfile
    applyCfgForProfile(profile, "#genCfg");
    try {
      await api("/api/generation", {
        method: "PUT",
        body: JSON.stringify({ image_profile: profile, persist: true }),
      });
    } catch (_) {}
    await loadCheckpoints();
  };
}
if ($("#btnCkptSave")) {
  $("#btnCkptSave").onclick = async () => {
    const ck = $("#ckptSelect").value;
    if (!ck) return alert("Select a model first");
    try {
      await api("/api/generation", {
        method: "PUT",
        body: JSON.stringify({
          checkpoint: ck,
          image_profile: currentImageProfile(),
          persist: true,
        }),
      });
      $("#ckptHint").textContent =
        "Saved default · " + currentImageProfile() + " → " + ck;
    } catch (e) {
      alert(e.message);
    }
  };
}

// ── Illustrious LoRA catalog (Generate picker + Downloads tab) ─
let illustLoraData = null;
let dlLtxCatalogData = null;

function _linkLi(name, url, page, installed) {
  const href = url || page || "#";
  const inst = installed ? " ✓" : "";
  return `<li><a href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(
    name || "?"
  )}</a>${inst}${
    page && page !== href
      ? ` · <a href="${escapeHtml(page)}" target="_blank" rel="noopener">page</a>`
      : ""
  }</li>`;
}

async function loadIllustLoras() {
  const runSel = $("#illustExtraLora");
  const browseSel = $("#dlIllustSelect");
  const hint = $("#illustLoraHint");
  const hint2 = $("#illustLoraHint2");
  const linksEl = $("#illustLoraLinks");
  const filter = (($("#illustLoraFilter") && $("#illustLoraFilter").value) || "").trim();
  const prevRun = runSel ? runSel.value : "";
  const prevBrowse = browseSel ? browseSel.value : "";
  if (hint) hint.textContent = "Loading Illustrious LoRAs…";
  try {
    const url =
      "/api/loras/illustrious" +
      (filter ? "?q=" + encodeURIComponent(filter) : "");
    illustLoraData = await api(url);
    // Only extras with a download URL (hash-miss stripped from manifest)
    const catalog = (illustLoraData.catalog || []).filter(
      (c) => c.url || c.essential || c.is_base_stack
    );
    const locked = catalog.filter((c) => c.essential || c.is_base_stack);
    const selectable = catalog.filter(
      (c) => c.selectable !== false && !c.essential && !c.is_base_stack && c.url
    );

    // NOTE: the Generate-tab dropdown (#illustExtraLora) is now filled by
    // loadLocalLoraDropdown() from a LIVE disk scan — this manifest catalog
    // only feeds the Downloads tab below.
    if (browseSel) {
      browseSel.innerHTML =
        `<option value="">— pick an extra to show download link —</option>` +
        selectable
          .map(
            (c) =>
              `<option value="${escapeHtml(c.name)}" data-url="${escapeHtml(c.url || "")}" data-page="${escapeHtml(c.page || "")}">${escapeHtml(c.name)}${
                c.installed ? " ✓" : ""
              }</option>`
          )
          .join("");
      if (prevBrowse) browseSel.value = prevBrowse;
      browseSel.onchange = () => {
        const opt = browseSel.selectedOptions[0];
        const det = $("#dlIllustDetail");
        if (!det || !opt || !opt.value) {
          if (det) det.innerHTML = "Select a LoRA to see its download link.";
          return;
        }
        const u = opt.dataset.url || "";
        const p = opt.dataset.page || "";
        det.innerHTML =
          `<strong>${escapeHtml(opt.value)}</strong><br/>` +
          (u
            ? `Download: <a href="${escapeHtml(u)}" target="_blank" rel="noopener">${escapeHtml(u)}</a>`
            : "No download URL") +
          (p ? `<br/>Page: <a href="${escapeHtml(p)}" target="_blank" rel="noopener">${escapeHtml(p)}</a>` : "");
      };
      browseSel.onchange();
    }

    if (linksEl) {
      const ess = illustLoraData.essential || [];
      const essHtml = ess
        .map((e) =>
          _linkLi(e.filename || e.name || e.id, e.url, e.page, e.installed)
        )
        .join("");
      const extraHtml = selectable
        .slice(0, 40)
        .map((c) => _linkLi(c.filename || c.name, c.url, c.page, c.installed))
        .join("");
      linksEl.innerHTML =
        `<div class="hint">→ <code>models/loras/illustrious/</code> · ${selectable.length} extras with links` +
        (illustLoraData.manifest_fetched_at
          ? ` · ${escapeHtml(illustLoraData.manifest_fetched_at)}`
          : "") +
        `</div>` +
        (essHtml
          ? `<div class="ltx-links-block"><strong>Essential (locked)</strong><ul>${essHtml}</ul></div>`
          : "") +
        (extraHtml
          ? `<div class="ltx-links-block"><strong>Extras (sample / filter above for more)</strong><ul>${extraHtml}</ul></div>`
          : "");
    }
    const msg =
      `${selectable.length} Illustrious extras` +
      (filter ? ` matching “${filter}”` : "") +
      ` · locked=${locked.length} · max_loras=${illustLoraData.max_loras || 2}`;
    if (hint2) hint2.textContent = msg;
  } catch (e) {
    if (hint2) hint2.textContent = "Failed: " + e.message;
  }
}

// Generate-tab extra-LoRA picker: live list from the Comfy backend, filtered
// to the CURRENT image profile. Picking a LoRA ADDS it as a row below with an
// editable weight; rows are normal in-flow elements (page shifts down).
// The Mountain's picks survive F5 (they only lived in page memory, so a refresh silently emptied the
// picker, weights and all). Same idea as Quick Conjure's "pf_qg_loras" and Storyboard's "pf_sb_loras".
let extraLoraPicks = loadLoraPicks("pf_sm_loras").filter((p) => p && p.ref); // [{ref, name, family, weight}]
let _xlFirstList = true;   // the first LoRA list after a page load must not throw restored picks away

/** Read a human-typed LoRA weight: "-.4", ",5", " -0.4 " all work.
 *
 *  The old number-type inputs silently reported "" for "-.4" — the code kept
 *  the previous weight while the screen showed the new one. So: text field,
 *  we parse it ourselves, we write the normalized number BACK into the field
 *  (what you see is what is sent), and an unreadable entry flashes red
 *  instead of being silently ignored. */
function parseLoraWeight(raw) {
  return parseFloat(String(raw == null ? "" : raw).trim().replace(",", "."));
}

function wireLoraWeightInput(inp, apply) {
  inp.onchange = () => {
    const v = parseLoraWeight(inp.value);
    if (Number.isFinite(v)) {
      apply(v);
      inp.value = String(v);          // normalized: "-.4" becomes "-0.4"
      inp.style.background = "";
    } else {
      inp.style.background = "rgba(229,83,75,.45)";  // could not read this
    }
  };
}

function renderExtraLoraPicks() {
  const box = $("#extraLoraPicks");
  if (!box) return;
  saveLoraPicks("pf_sm_loras", extraLoraPicks);
  if (!extraLoraPicks.length) {
    box.innerHTML = "";
    return;
  }
  box.innerHTML = extraLoraPicks
    .map(
      (p, i) =>
        `<div class="row" style="align-items:center;gap:.5rem;padding:.15rem 0">` +
        `<button type="button" data-xl-del="${i}" title="Remove" ` +
        `style="min-width:1.8rem">✕</button>` +
        `<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">` +
        `${escapeHtml(p.name)} <span class="hint">· ${escapeHtml(p.family || "")}` +
        `${_xlListOk && !_xlValid.has(p.ref) ? " · not for this model - skipped" : ""}</span></span>` +
        `<label class="hint" style="white-space:nowrap">weight ` +
        `<input type="text" inputmode="decimal" data-xl-w="${i}" value="${p.weight}" ` +
        `title="LoRA weight (usually -2 to 2)" style="width:5rem"/></label>` +
        `</div>`
    )
    .join("");
  box.querySelectorAll("[data-xl-del]").forEach((b) => {
    b.onclick = () => {
      extraLoraPicks.splice(Number(b.dataset.xlDel), 1);
      renderExtraLoraPicks();
    };
  });
  box.querySelectorAll("[data-xl-w]").forEach((inp) => {
    wireLoraWeightInput(inp, (v) => {
      extraLoraPicks[Number(inp.dataset.xlW)].weight = v;
      saveLoraPicks("pf_sm_loras", extraLoraPicks);
    });
  });
}

// The last LoRA list the server gave for the current model's family. A pick that is not in it does not fit this
// model, so it is skipped at queue time. It is NOT deleted: switch back to the other family and it returns.
let _xlValid = new Set();
let _xlListOk = false;   // true only after a list with at least one LoRA came back

function extraLoraNamesForRun() {
  // "ref::weight" — the server splits the weight back off
  const use = _xlListOk ? extraLoraPicks.filter((p) => _xlValid.has(p.ref)) : extraLoraPicks;
  return use.map((p) => `${p.ref}::${p.weight}`);
}

/** Before queueing: read the LoRA list fresh (no cache), wait for it if it is empty, then say which picks will load.
 *
 * The page used to drop your picks whenever ONE list answer came back empty or for the wrong family (a slow Forge, a
 * missing drive, a model switch half done), and then queue with none. */
async function ensureLoraListReady(log) {
  if (!extraLoraPicks.length) return;
  const ckpt = ($("#ckptSelect") && $("#ckptSelect").value) || "";
  let prof = inferProfileFromModel(ckpt) || currentImageProfile();
  if (prof === "fluxkrea2") prof = "flux";
  let compat = [];
  for (let i = 0; i < 6; i++) {
    try {
      const data = await api("/api/loras/local?profile=" + encodeURIComponent(prof) + instQS("generate"));
      compat = (data.compatible || []).filter((c) => !c.is_base_stack);
    } catch (_) { compat = []; }
    if (compat.length) break;
    log.textContent += "Waiting for the LoRA list (" + (i + 1) + "/6)...\n";
    await new Promise((r) => setTimeout(r, 1000));
  }
  if (!compat.length) {
    _xlListOk = false;
    log.textContent += "WARN: the LoRA list did not load. Sending your saved picks as they are.\n";
  } else {
    _xlValid = new Set(compat.map((c) => c.comfy_ref || c.name));
    _xlListOk = true;
  }
  const used = extraLoraPicks.filter((p) => !_xlListOk || _xlValid.has(p.ref));
  const skipped = extraLoraPicks.filter((p) => _xlListOk && !_xlValid.has(p.ref));
  log.textContent += used.length
    ? "LoRAs for this run: " + used.map((p) => p.name + " @ " + p.weight).join(", ") + "\n"
    : "LoRAs for this run: none\n";
  if (skipped.length) {
    log.textContent += "Skipped (not for the " + prof + " family): " + skipped.map((p) => p.name).join(", ") + "\n";
  }
}

async function loadLocalLoraDropdown() {
  const runSel = $("#illustExtraLora");
  const hint = $("#illustLoraHint");
  if (!runSel) return;
  // Follow the SELECTED CHECKPOINT's architecture, not just the profile
  // dropdown — "Show all" lets a checkpoint from another family be picked.
  const ckpt = ($("#ckptSelect") && $("#ckptSelect").value) || "";
  let prof = inferProfileFromModel(ckpt) || currentImageProfile();
  if (prof === "fluxkrea2") prof = "flux";
  try {
    const data = await apiCached(
      "/api/loras/local?profile=" + encodeURIComponent(prof) + instQS("generate")
    );
    const compat = (data.compatible || []).filter((c) => !c.is_base_stack);
    const locked = (data.compatible || []).filter((c) => c.is_base_stack);
    runSel.innerHTML =
      `<option value="">— pick a LoRA to add (${compat.length} compatible) —</option>` +
      compat
        .map(
          (c) =>
            `<option value="${escapeHtml(c.comfy_ref || c.name)}" ` +
            `data-name="${escapeHtml(c.name)}" data-family="${escapeHtml(c.family)}" ` +
            `data-w="${c.default_weight != null ? c.default_weight : 1.0}">` +
            `${escapeHtml(c.name)} · ${escapeHtml(c.family)}</option>`
        )
        .join("");
    runSel.disabled = compat.length === 0;
    runSel.onchange = () => {
      const opt = runSel.selectedOptions[0];
      if (!opt || !opt.value) return;
      if (!extraLoraPicks.some((p) => p.ref === opt.value)) {
        extraLoraPicks.push({
          ref: opt.value,
          name: opt.dataset.name || opt.value,
          family: opt.dataset.family || "",
          weight: parseFloat(opt.dataset.w) || 1.0,
        });
        renderExtraLoraPicks();
      }
      runSel.value = ""; // reset picker; the row below is the state
    };
    // Picks that do not fit this model's family are skipped at queue time, never deleted. They used to be deleted
    // on ANY list answer that was empty or for the wrong family, which emptied your picks for good.
    _xlFirstList = false;
    _xlListOk = compat.length > 0;
    _xlValid = new Set(compat.map((c) => c.comfy_ref || c.name));
    const dropped = _xlListOk ? extraLoraPicks.filter((p) => !_xlValid.has(p.ref)) : [];
    renderExtraLoraPicks();
    if (hint) {
      hint.textContent =
        (compat.length === 0
          ? `No extra LoRAs installed that are compatible with the “${prof}” profile`
          : `${compat.length} installed + compatible with “${prof}” (source: ${data.source || "backend"})`) +
        (locked.length ? ` · locked stack: ${locked.map((l) => l.name).join(", ")}` : "") +
        (dropped.length
          ? ` · ${dropped.length} saved pick(s) are for another family and will be skipped: ${dropped.map((d) => d.name).join(", ")}`
          : "");
    }
  } catch (e) {
    if (hint) hint.textContent = "Failed to load LoRA list: " + e.message;
  }
}

async function loadDlLtxCatalog() {
  const browseSel = $("#dlLtxSelect");
  const linksEl = $("#dlLtxLoraLinks");
  const hint = $("#dlLtxHint");
  if (!browseSel && !linksEl) return;
  if (hint) hint.textContent = "Loading LTX LoRAs…";
  try {
    // Prefer full catalog endpoint; fall back to stack
    let data;
    try {
      data = await api("/api/ltx/loras-catalog");
    } catch (_) {
      data = await api("/api/ltx/stack");
    }
    dlLtxCatalogData = data;
    const essential = data.essential_items || data.essential || [];
    const items = (data.items || data.catalog || []).filter((c) => c.url);
    const prev = browseSel ? browseSel.value : "";
    if (browseSel) {
      browseSel.innerHTML =
        `<option value="">— pick an LTX extra to show download link —</option>` +
        items
          .map(
            (c) =>
              `<option value="${escapeHtml(c.filename || c.name)}" data-url="${escapeHtml(c.url || "")}" data-page="${escapeHtml(c.page || "")}">${escapeHtml(
                c.filename || c.name || c.model_name || "?"
              )}</option>`
          )
          .join("");
      if (prev) browseSel.value = prev;
      browseSel.onchange = () => {
        const opt = browseSel.selectedOptions[0];
        const det = $("#dlLtxDetail");
        if (!det || !opt || !opt.value) {
          if (det) det.innerHTML = "Select a LoRA to see its download link.";
          return;
        }
        const u = opt.dataset.url || "";
        const p = opt.dataset.page || "";
        det.innerHTML =
          `<strong>${escapeHtml(opt.value)}</strong><br/>` +
          (u
            ? `Download: <a href="${escapeHtml(u)}" target="_blank" rel="noopener">${escapeHtml(u)}</a>`
            : "No download URL") +
          (p ? `<br/>Page: <a href="${escapeHtml(p)}" target="_blank" rel="noopener">${escapeHtml(p)}</a>` : "");
      };
      browseSel.onchange();
    }
    if (linksEl) {
      const essHtml = essential
        .map((e) => _linkLi(e.filename || e.name || e.id, e.url, e.page, e.installed))
        .join("");
      const topHtml = items
        .slice(0, 25)
        .map((c) => _linkLi(c.filename || c.name, c.url, c.page, c.installed))
        .join("");
      linksEl.innerHTML =
        `<div class="hint">→ <code>models/loras/LTX-2.3/</code> · ${items.length} catalog links</div>` +
        (essHtml
          ? `<div class="ltx-links-block"><strong>Essential LTX LoRAs</strong><ul>${essHtml}</ul></div>`
          : "") +
        (topHtml
          ? `<div class="ltx-links-block"><strong>Catalog (top)</strong><ul>${topHtml}</ul></div>`
          : "");
    }
    if (hint) hint.textContent = `${items.length} LTX extras with download links · ${essential.length} essentials`;
  } catch (e) {
    if (hint) hint.textContent = "Failed: " + e.message;
  }
}

if ($("#btnIllustLoraRefresh")) $("#btnIllustLoraRefresh").onclick = loadIllustLoras;
if ($("#btnDlLtxRefresh")) $("#btnDlLtxRefresh").onclick = loadDlLtxCatalog;
if ($("#illustLoraFilter")) {
  let _illustFilterT = null;
  $("#illustLoraFilter").oninput = () => {
    clearTimeout(_illustFilterT);
    _illustFilterT = setTimeout(loadIllustLoras, 200);
  };
}

// ── Generation progress (overall + current job) ──────────────
let genPollTimer = null;
let genLastLogLen = 0;
let _livePreviewSeq = 0;
let _livePreviewBlobUrl = null;
let _livePreviewImageIdx = 0;   // which image the shown frame belongs to

/** Drop the on-screen latent frame (called when a NEW image starts) so the
 *  pane never lingers on the previous image's preview. */
function clearLivePreview() {
  const img = $("#genPreviewImg");
  const ph = $("#genPreviewPlaceholder");
  if (_livePreviewBlobUrl) {
    try { URL.revokeObjectURL(_livePreviewBlobUrl); } catch (_) {}
    _livePreviewBlobUrl = null;
  }
  if (img) { img.removeAttribute("src"); img.hidden = true; }
  if (ph) {
    ph.hidden = false;
    ph.removeAttribute("hidden");
    ph.textContent = "Waiting for first preview frame…";
  }
}
let _livePreviewFetchToken = 0;
let _livePreviewRefreshTimer = null;
/** Local overlay: hide keys until server list drops them (or clear). */
let _finishedHiddenKeys = new Set();
let _finishedForceSig = "";
const LIVE_PREVIEW_HINT = "preview frame";

function finishedFileUrl(item, opts) {
  const key = (item && (item.rel_path || item.path)) || "";
  if (!key) return "";
  // Never serve pre_face backup in the finished preview pane
  // (gallery views pass any:true — there the backups are a first-class filter)
  if (!(opts && opts.any) && /\.pre_face\.webp$/i.test(String(key).replace(/\\/g, "/"))) {
    return "";
  }
  let u = "/api/file?path=" + encodeURIComponent(key);
  if (opts && opts.download) u += "&download=1";
  // Cache-bust so post face-redraw overwrite reloads (same path, new bytes)
  if (item && item.v) u += "&v=" + encodeURIComponent(String(item.v));
  else if (item && item.face_redraw) u += "&v=face";
  return u;
}

function finishedPathKey(item) {
  return (item && (item.rel_path || item.path)) || "";
}

function finishedKeyNorm(itemOrKey) {
  const k =
    typeof itemOrKey === "string"
      ? itemOrKey
      : finishedPathKey(itemOrKey) || "";
  return String(k).replace(/\\/g, "/").trim().toLowerCase();
}

/** A file is gone from disk — drop it from EVERY pane that still shows it.
 *
 *  Deleting in the Gallery only refreshed the Gallery, so Quick Conjure and
 *  the Generate finished strip kept rendering the dead path and showed broken
 *  tiles until a full reload. Those panes draw from window.__lastFinishedList
 *  with the _finishedHiddenKeys overlay, so the delete has to update both. */
/** Drop pictures from the gallery IN THE BROWSER, without asking the server.
 *
 * A delete used to be followed by refreshGallery(), which re-walks every file
 * on disk and re-reads its sidecar. With a few thousand pictures that call
 * takes the better part of a minute, so the tile you just destroyed sat there
 * staring at you the whole time.
 *
 * The browser already knows what it removed, so it removes it. The server is
 * the authority and a refresh still follows, but the screen no longer waits
 * for it to agree.
 */
/** Tell the user where a delete actually went.
 *
 * Deleted things leave the gallery silently, which reads as "gone". One line
 * naming the pool and how to reach it is the difference between trusting the
 * button and not. */
function poolToast(what) {
  skToast(
    `${what} sent to the Spawning Pool · Settings ▸ The Spawning Pool to restore`,
    "ok"
  );
}

function galleryDropLocally(paths) {
  const gone = new Set(
    (Array.isArray(paths) ? paths : [paths])
      .filter(Boolean)
      .map((p) => String(p).replace(/\\/g, "/"))
  );
  if (!gone.size) return;
  const keyOf = (it) => String(it.rel_path || it.path || "").replace(/\\/g, "/");
  const kill = (list) => (Array.isArray(list) ? list.filter((it) => !gone.has(keyOf(it))) : list);
  if (typeof galleryItems !== "undefined") galleryItems = kill(galleryItems);
  if (typeof _galWebpItems !== "undefined") _galWebpItems = kill(_galWebpItems);
  gone.forEach((p) => selected.delete(p));
  // Re-render from the trimmed list. This is the cheap path now (~20ms), so
  // it costs nothing to do it at once and again when the server replies.
  try { _galKeepView = true; renderGallery(); } catch (_) {}
}

function forgetDeletedEverywhere(keys) {
  const norm = (Array.isArray(keys) ? keys : [keys])
    .map((k) => finishedKeyNorm(k))
    .filter(Boolean);
  if (!norm.length) return;
  norm.forEach((k) => _finishedHiddenKeys.add(k));
  _finishedForceSig = "gdel-" + Date.now();
  const gone = new Set(norm);
  if (Array.isArray(window.__lastFinishedList)) {
    window.__lastFinishedList = window.__lastFinishedList.filter(
      (it) => !gone.has(finishedKeyNorm(it))
    );
  }
  try {
    renderFinishedImages(window.__lastFinishedList || [], 0);
  } catch (_) {}
  try {
    mirrorQuickGen();          // Quick Conjure's own strip
  } catch (_) {}
  _qgHistoryAt = 0;            // force the QC history pane to refetch
}

/**
 * Pull latent preview only when preview_seq advances — no timed re-fetch
 * (avoids flash between "frame" / "refresh time" and image flicker).
 */
async function updateLivePreviewFromSeq(seq) {
  const img = $("#genPreviewImg");
  const ph = $("#genPreviewPlaceholder");
  const phHint = $("#genPreviewHint");
  if (!img) return;
  if (phHint) phHint.textContent = LIVE_PREVIEW_HINT;
  // Same frame already painted — leave image alone (no flicker)
  if (seq > 0 && seq === _livePreviewSeq && img.src && !img.hidden) {
    return;
  }
  if (!seq || seq <= 0) return;
  const token = ++_livePreviewFetchToken;
  try {
    const res = await fetch(
      "/api/gen/preview?seq=" + encodeURIComponent(seq) + "&_=" + seq,
      { cache: "no-store" }
    );
    if (!res.ok) {
      // 404 = a new image just started and has no frame yet. Clear the pane,
      // otherwise the PREVIOUS image's last frame sits there looking current.
      if (res.status === 404 && token === _livePreviewFetchToken) {
        _livePreviewSeq = seq;
        img.hidden = true;
        img.style.display = "none";
        img.removeAttribute("src");
        if (_livePreviewBlobUrl) {
          try { URL.revokeObjectURL(_livePreviewBlobUrl); } catch (_) {}
          _livePreviewBlobUrl = null;
        }
        if (phHint) phHint.textContent = "waiting for the first frame…";
      }
      return;
    }
    if (token !== _livePreviewFetchToken) return;
    const blob = await res.blob();
    if (token !== _livePreviewFetchToken) return;
    if (!blob || blob.size < 32) return;
    const url = URL.createObjectURL(blob);
    if (_livePreviewBlobUrl) {
      try {
        URL.revokeObjectURL(_livePreviewBlobUrl);
      } catch (_) {}
    }
    _livePreviewBlobUrl = url;
    _livePreviewSeq = seq;
    img.dataset.previewSeq = String(seq);
    img.removeAttribute("hidden");
    img.hidden = false;
    img.style.display = "block";
    img.style.visibility = "visible";
    img.src = url;
    if (ph) {
      ph.hidden = true;
      ph.setAttribute("hidden", "");
    }
    if (phHint) phHint.textContent = LIVE_PREVIEW_HINT;
  } catch (_) {
    /* keep last frame */
  }
}

function startLivePreviewRefreshLoop() {
  // No timed loop — only paint on new preview_seq (see applyGenProgress)
  stopLivePreviewRefreshLoop();
}

function stopLivePreviewRefreshLoop() {
  if (_livePreviewRefreshTimer) {
    clearInterval(_livePreviewRefreshTimer);
    _livePreviewRefreshTimer = null;
  }
}

// Optional slideshow context: {items: [{url, cap}], idx}. Arrows appear only
// when a list is loaded; < hidden on the first image, > hidden on the last.
let _lbNav = null;

function _lbApply() {
  const img = $("#imgLightboxImg");
  const capEl = $("#imgLightboxCap");
  const prev = $("#imgLbPrev");
  const next = $("#imgLbNext");
  if (_lbNav && _lbNav.items[_lbNav.idx]) {
    const it = _lbNav.items[_lbNav.idx];
    if (img) img.src = it.url;
    if (capEl)
      capEl.textContent = `${it.cap || ""}  ·  ${_lbNav.idx + 1}/${_lbNav.items.length}`;
    // The next few pictures in both directions come down now, so the arrow keys never wait.
    try {
      [1, -1, 2, -2, 3].forEach((d) => {
        const nb = _lbNav.items[_lbNav.idx + d];
        if (nb && nb.url && !/\.(mp4|webm|mkv|mov)(\?|$)/i.test(nb.url)) pfPreloadUrl(nb.url, true);
      });
    } catch (_) {}
  }
  // Remember WHICH picture is on screen, not just where it sits in the list.
  // The list changes under us — a delete, a filter, the background refresh —
  // and an index alone silently points at a different picture afterwards.
  if (_lbNav && _lbNav.items[_lbNav.idx]) {
    const cur = _lbNav.items[_lbNav.idx].item;
    _lbNav.key = cur ? (cur.rel_path || cur.path || "") : "";
  }
  // The arrows STAY PUT at the ends, greyed instead of hidden. Hiding them
  // meant a click at the end of a run landed on the backdrop and shut the
  // whole viewer — it read as "the arrows stopped working".
  const atStart = !_lbNav || _lbNav.idx <= 0;
  const atEnd = !_lbNav || _lbNav.idx >= _lbNav.items.length - 1;
  if (prev) {
    prev.style.display = _lbNav ? "" : "none";
    prev.disabled = atStart;
    prev.classList.toggle("lb-nav-off", atStart);
  }
  if (next) {
    next.style.display = _lbNav ? "" : "none";
    next.disabled = atEnd;
    next.classList.toggle("lb-nav-off", atEnd);
  }
}

function lightboxStep(delta) {
  if (!_lbNav) return;
  const n = _lbNav.idx + delta;
  if (n < 0 || n >= _lbNav.items.length) return;
  _lbNav.idx = n;
  _lbZoomReset();
  _lbApply();
}

/** Keep the open viewer pointing at the SAME picture after the grid changes.
 *
 * The item list used to be a snapshot taken when the viewer opened, so any
 * refresh left it stale: arrows walked onto pictures that no longer existed,
 * and the position jumped even though the thing being looked at had not been
 * touched. Now the list is rebuilt from what the gallery is actually showing
 * and the current picture is found again by name.
 *
 * If the open picture really was the one deleted, hold the same place in the
 * line so you land on its neighbour — rather than jumping to the top or
 * closing in your face.
 */
function _lbResync() {
  if (!_lbNav || typeof _galleryShown === "undefined") return;
  const wasIdx = _lbNav.idx;
  const key = _lbNav.key;
  const items = _galleryShown.map((x) => ({
    url: fileUrl(x),
    cap: _galName(x) || x.rel_path,
    item: x,
  }));
  if (!items.length) { closeImageLightbox(); return; }
  let idx = key
    ? items.findIndex((i) => (i.item.rel_path || i.item.path || "") === key)
    : -1;
  if (idx < 0) idx = Math.min(wasIdx, items.length - 1);   // it went; stay put
  _lbNav.items = items;
  _lbNav.idx = Math.max(0, idx);
  _lbApply();
}

// ── Lightbox zoom: mouse-wheel zooms toward the cursor ──────────────
// scale 1 = fit. Wheel up zooms in ON the pixel under the pointer, wheel
// down zooms back out; at scale 1 it snaps to centered. Drag to pan when
// zoomed. Everything is a CSS transform on the <img>, so it stays crisp.
let _lbZoom = { scale: 1, x: 0, y: 0 };
const _LB_MIN = 1, _LB_MAX = 8;

function _lbZoomApply() {
  const img = $("#imgLightboxImg");
  if (!img) return;
  const z = _lbZoom;
  img.style.transform = `translate(${z.x}px, ${z.y}px) scale(${z.scale})`;
  img.style.transformOrigin = "0 0";
  img.style.cursor = z.scale > 1 ? "grab" : "";
}

function _lbZoomReset() {
  _lbZoom = { scale: 1, x: 0, y: 0 };
  _lbZoomApply();
}

function _lbWheelZoom(ev) {
  const img = $("#imgLightboxImg");
  if (!img) return;
  ev.preventDefault();
  const z = _lbZoom;
  const factor = ev.deltaY < 0 ? 1.15 : 1 / 1.15;   // up = in, down = out
  const ns = Math.min(_LB_MAX, Math.max(_LB_MIN, z.scale * factor));
  if (ns === z.scale) return;
  if (ns <= _LB_MIN + 0.001) { _lbZoomReset(); return; }
  // Anchor the pixel under the cursor. With transform-origin 0,0, the image's
  // current top-left is rect.left/top, so the pointer sits px/py into it.
  // Keeping that pixel fixed means shifting the offset by px*(1 - ratio).
  const rect = img.getBoundingClientRect();
  const px = ev.clientX - rect.left;
  const py = ev.clientY - rect.top;
  const ratio = ns / z.scale;
  z.x += px * (1 - ratio);
  z.y += py * (1 - ratio);
  z.scale = ns;
  _lbZoomApply();
}

let _lbDrag = null;
let _lbJustDragged = false;   // set on mouseup so the backdrop click ignores it
function _lbDragStart(ev) {
  if (_lbZoom.scale <= 1) return;
  ev.preventDefault();
  _lbDrag = { sx: ev.clientX, sy: ev.clientY, ox: _lbZoom.x, oy: _lbZoom.y,
              moved: false };
  const img = $("#imgLightboxImg");
  if (img) img.style.cursor = "grabbing";
}
function _lbDragMove(ev) {
  if (!_lbDrag) return;
  if (Math.abs(ev.clientX - _lbDrag.sx) + Math.abs(ev.clientY - _lbDrag.sy) > 3)
    _lbDrag.moved = true;
  _lbZoom.x = _lbDrag.ox + (ev.clientX - _lbDrag.sx);
  _lbZoom.y = _lbDrag.oy + (ev.clientY - _lbDrag.sy);
  _lbZoomApply();
}
function _lbDragEnd() {
  _lbDrag = null;
  const img = $("#imgLightboxImg");
  if (img && _lbZoom.scale > 1) img.style.cursor = "grab";
}

function openImageLightbox(url, cap) {
  const box = $("#imgLightbox");
  const img = $("#imgLightboxImg");
  const capEl = $("#imgLightboxCap");
  if (!box || !img) return;
  _lbNav = null;
  img.src = url;
  if (capEl) capEl.textContent = cap || "";
  box.hidden = false;
  box.classList.remove("hidden");
  document.body.style.overflow = "hidden";
  _lbZoomReset();
  _lbApply(); // hides the arrows for single-image opens
}

function openImageLightboxNav(items, idx) {
  const box = $("#imgLightbox");
  if (!box || !items || !items.length) return;
  _lbNav = { items, idx: Math.max(0, Math.min(idx, items.length - 1)) };
  const cur0 = _lbNav.items[_lbNav.idx] && _lbNav.items[_lbNav.idx].item;
  _lbNav.key = cur0 ? (cur0.rel_path || cur0.path || "") : "";
  box.hidden = false;
  box.classList.remove("hidden");
  document.body.style.overflow = "hidden";
  const acts = $("#imgLbActions");
  if (acts) acts.style.display = _lbNav.items[0].item ? "" : "none";
  _lbApply();
}

function closeImageLightbox() {
  const box = $("#imgLightbox");
  const img = $("#imgLightboxImg");
  if (!box) return;
  box.hidden = true;
  box.classList.add("hidden");
  if (img) { img.removeAttribute("src"); img.style.transform = ""; }
  document.body.style.overflow = "";
  _lbNav = null;
  _lbZoom = { scale: 1, x: 0, y: 0 };
  const acts = $("#imgLbActions");
  if (acts) acts.style.display = "none";
}

function _lbCurrentItem() {
  return _lbNav && _lbNav.items[_lbNav.idx] && _lbNav.items[_lbNav.idx].item;
}
if ($("#imgLbDownload"))
  $("#imgLbDownload").onclick = (e) => {
    e.stopPropagation();
    const it = _lbCurrentItem();
    if (it) {
      _imgCtxFrom = "gallery"; // allow any file (incl. pre_face webp)
      downloadFinishedItem({ rel_path: it.rel_path || it.path, path: it.path });
    }
  };
if ($("#imgLbDestroy"))
  $("#imgLbDestroy").onclick = async (e) => {
    e.stopPropagation();
    const it = _lbCurrentItem();
    if (!it) return;
    if (!(await confirmDelete(
      "Destroy this file? It goes to the Spawning Pool and can be brought back.\n\n" +
      (it.rel_path || it.path || "")))) return;
    const key = it.rel_path || it.path;
    const wasIdx = _lbNav.idx;

    // Step off it immediately — the next picture, or the previous one if this
    // was the last. Only then does the server get told.
    _lbNav.items.splice(wasIdx, 1);
    if (!_lbNav.items.length) {
      closeImageLightbox();
    } else {
      _lbNav.idx = Math.min(wasIdx, _lbNav.items.length - 1);
      const cur = _lbNav.items[_lbNav.idx].item;
      _lbNav.key = cur ? (cur.rel_path || cur.path || "") : "";
      _lbZoomReset();
      _lbApply();
    }
    galleryDropLocally([key]);
    forgetDeletedEverywhere([key]);
    if (typeof editResultDropped === "function") editResultDropped(key);
    try {
      await api("/api/gallery/delete", { method: "POST", body: JSON.stringify({ paths: [key] }) });
    } catch (err) {
      skToast("Delete failed: " + err.message, "err");
    }
    refreshGallery();
  };

let _imgCtxItem = null;

function hideImgCtxMenu() {
  const m = $("#imgCtxMenu");
  if (!m) return;
  m.hidden = true;
  m.classList.add("hidden");
  _imgCtxItem = null;
}

var _imgCtxFrom = "finished"; // which pane opened the menu: finished | gallery

function showImgCtxMenu(ev, item, from) {
  const m = $("#imgCtxMenu");
  if (!m) return;
  _imgCtxItem = item;
  _imgCtxFrom = from || "finished";
  // "Remove from preview" only makes sense in the Generate finished pane
  const rm = m.querySelector('button[data-act="remove"]');
  if (rm) rm.style.display = _imgCtxFrom === "finished" ? "" : "none";
  // The "Send to …" entries need a real gallery item (run id, rel_path), which
  // the small finished-strip entries do not always carry.
  ["toqc", "tolab", "toltx", "tosb"].forEach((act) => {
    const b = m.querySelector(`button[data-act="${act}"]`);
    if (b) b.style.display = _imgCtxFrom === "gallery" ? "" : "none";
  });
  // Monster Lab grows moving pictures only — hide it on a still.
  // Careful with .webp: every still image here is a webp too, so a plain
  // extension test would put this on every picture in the gallery.
  {
    const b = m.querySelector('button[data-act="togrow"]');
    const name = String((item && (item.rel_path || item.path || item.filename)) || "");
    const bucket = String((item && item.bucket) || "").toLowerCase();
    const movable = !!(item && (
      item.webp ||                                   // came from the webp list
      /\.(mp4|webm|mkv|mov|gif)$/i.test(name) ||     // a real video file
      (/\.webp$/i.test(name) && (bucket === "ltx" || /_anim\.webp$/i.test(name)))
    ));
    if (b) b.style.display = (_imgCtxFrom === "gallery" && movable) ? "" : "none";
  }
  m.hidden = false;
  m.classList.remove("hidden");
  // Position within viewport
  const pad = 8;
  const mw = m.offsetWidth || 160;
  const mh = m.offsetHeight || 120;
  let x = ev.clientX;
  let y = ev.clientY;
  if (x + mw > window.innerWidth - pad) x = window.innerWidth - mw - pad;
  if (y + mh > window.innerHeight - pad) y = window.innerHeight - mh - pad;
  m.style.left = Math.max(pad, x) + "px";
  m.style.top = Math.max(pad, y) + "px";
}

async function downloadFinishedItem(item) {
  const key = finishedPathKey(item);
  if (!key) return;
  const url = finishedFileUrl(item, { download: true, any: _imgCtxFrom === "gallery" });
  const name =
    (key.split("/").pop() || key.split("\\").pop() || "image.webp").replace(
      /[^\w.\-()+]+/g,
      "_"
    );
  // Force download via blob so it doesn't navigate away
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error("download HTTP " + res.status);
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      URL.revokeObjectURL(a.href);
      a.remove();
    }, 1500);
  } catch (e) {
    // Fallback: navigate with download flag
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }
}

async function revealFinishedItem(item) {
  const key = finishedPathKey(item);
  if (!key) return;
  try {
    const r = await api("/api/reveal-path", {
      method: "POST",
      body: JSON.stringify({ path: key }),
    });
    if ($("#genLog")) {
      $("#genLog").textContent +=
        `Open location (${r.method || "ok"}): ${r.folder || r.path || key}\n`;
    }
  } catch (e) {
    alert("Open location failed: " + e.message);
  }
}

async function removeFinishedFromPreview(item) {
  const key = finishedPathKey(item);
  const kn = finishedKeyNorm(item);
  if (kn) _finishedHiddenKeys.add(kn);
  _finishedForceSig = "rm-" + Date.now();
  try {
    const r = await api("/api/gen/finished/remove", {
      method: "POST",
      body: JSON.stringify({ path: key, rel_path: key, delete_file: false }),
    });
    if (r.progress) applyGenProgress(r.progress);
    else renderFinishedImages([], 0);
  } catch (_) {
    // Client-only hide if API not loaded yet (old PF process)
    const root = $("#genFinishedScroll");
    if (root) root.dataset.sig = "";
    renderFinishedImages(
      (window.__lastFinishedList || []).filter(
        (it) => finishedKeyNorm(it) !== kn
      ),
      null
    );
  }
  if ($("#genLog")) $("#genLog").textContent += `Removed from preview: ${key}\n`;
}

// ── In-app dialogs & toasts — NEVER a native browser popup ──────────
const _NO_WARN_KEY = "pf_no_delete_warn";
let _delConfirmResolve = null;
let _delConfirmOpts = null;

/** Generic in-app confirm. opts: {title, okText, cancelText, allowNoWarn, slide}
 *  slide: true → the OK button is replaced by a click-and-drag slider; only a
 *  completed drag confirms (cat-on-keyboard-proof). */
function skConfirm(message, opts) {
  opts = opts || {};
  const m = $("#delConfirm");
  if (!m) return Promise.resolve(true); // markup missing — don't block the action
  $("#delConfirmTitle").textContent = opts.title || "💀 Are you sure?";
  $("#delConfirmMsg").textContent = message;
  $("#delConfirmOk").textContent = opts.okText || "Do it";
  $("#delConfirmCancel").textContent = opts.cancelText || "Cancel";
  const art = $("#delConfirmArt");
  if (art) {
    if (opts.art) { art.src = opts.art; art.style.display = ""; }
    else { art.style.display = "none"; art.removeAttribute("src"); }
  }
  const row = $("#delConfirmNoWarnRow");
  if (row) row.style.display = opts.allowNoWarn ? "" : "none";
  const cb = $("#delConfirmNoWarn");
  if (cb) cb.checked = false;
  const slideRow = $("#delConfirmSlide");
  if (slideRow) slideRow.style.display = opts.slide ? "" : "none";
  if ($("#delConfirmOk")) $("#delConfirmOk").style.display = opts.slide ? "none" : "";
  // The slider says what it will do. "slide to cancel" on a button that
  // empties the recycle bin would be actively misleading.
  if ($("#slideLabel")) {
    $("#slideLabel").textContent = opts.slideLabel || "slide to cancel ⟶";
  }
  if (opts.slide) _slideReset();
  _delConfirmOpts = opts;
  m.hidden = false;
  m.classList.remove("hidden");
  return new Promise((resolve) => {
    _delConfirmResolve = resolve;
  });
}

// ── slide-to-confirm mechanics ──────────────────────────────────────
function _slideReset() {
  const knob = $("#slideKnob");
  const fill = $("#slideFill");
  const lbl = $("#slideLabel");
  if (knob) { knob.style.left = "3px"; knob.classList.remove("slide-done"); }
  if (fill) fill.style.width = "0%";
  if (lbl) lbl.style.opacity = "1";
}

(() => {
  const knob = $("#slideKnob");
  const track = $("#slideTrack");
  if (!knob || !track) return;
  let dragging = false;
  knob.addEventListener("pointerdown", (e) => {
    dragging = true;
    knob.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  knob.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const r = track.getBoundingClientRect();
    const kw = knob.offsetWidth;
    const max = r.width - kw - 6;
    const x = Math.max(3, Math.min(e.clientX - r.left - kw / 2, max + 3));
    knob.style.left = x + "px";
    const frac = (x - 3) / max;
    const fill = $("#slideFill");
    if (fill) fill.style.width = Math.round(frac * 100) + "%";
    const lbl = $("#slideLabel");
    if (lbl) lbl.style.opacity = String(Math.max(0, 1 - frac * 1.6));
  });
  knob.addEventListener("pointerup", (e) => {
    if (!dragging) return;
    dragging = false;
    try { knob.releasePointerCapture(e.pointerId); } catch (_) {}
    const r = track.getBoundingClientRect();
    const kw = knob.offsetWidth;
    const max = r.width - kw - 6;
    const x = parseFloat(knob.style.left || "3") - 3;
    if (x / max >= 0.9) {
      knob.classList.add("slide-done");
      _delConfirmClose(true); // slid all the way — confirmed
    } else {
      _slideReset(); // let go early — snap back
    }
  });
})();

/** Cancel-button guard: slide-to-cancel unless disabled in the Vault. */
function skCancelGuard(message, title) {
  if (localStorage.getItem("pf_slide_cancel") === "0") return Promise.resolve(true);
  return skConfirm(message, {
    title: title || "🛑 Cancel?",
    cancelText: "Keep going",
    slide: true,
  });
}

/** In-app prompt: like skConfirm but resolves the typed string (null = cancel). */
async function skPrompt(message, opts) {
  opts = opts || {};
  const inp = $("#delConfirmInput");
  if (inp) {
    inp.style.display = "";
    inp.value = opts.value || "";
    inp.placeholder = opts.placeholder || "";
    setTimeout(() => inp.focus(), 50);
  }
  const ok = await skConfirm(message, { ...opts, okText: opts.okText || "OK" });
  const val = inp ? inp.value : "";
  if (inp) inp.style.display = "none";
  return ok ? val : null;
}

/** Delete-flavoured confirm with the remembered "don't warn me again". */
function confirmDelete(message) {
  if (localStorage.getItem(_NO_WARN_KEY) === "1") return Promise.resolve(true);
  return skConfirm(message, {
    title: "🌀 Into the Spawning Pool?",
    okText: "Destroy it",
    cancelText: "Spare it",
    allowNoWarn: true,
  });
}

function _delConfirmClose(result) {
  const m = $("#delConfirm");
  if (m) {
    m.classList.add("hidden");
    m.hidden = true;
  }
  const opts = _delConfirmOpts || {};
  _delConfirmOpts = null;
  if (opts.allowNoWarn && $("#delConfirmNoWarn") && $("#delConfirmNoWarn").checked) {
    // opts.noWarnKey lets a dialog opt out on its own switch instead of the
    // global destroy-warning one. Gates remember the choice either way.
    if (opts.noWarnKey) {
      localStorage.setItem(opts.noWarnKey, "1");
      if (opts.noWarnPref && $(opts.noWarnPref)) $(opts.noWarnPref).checked = false;
    } else if (result) {
      localStorage.setItem(_NO_WARN_KEY, "1");
      if ($("#prefDeleteWarn")) $("#prefDeleteWarn").checked = false;
    }
  }
  if (_delConfirmResolve) {
    const r = _delConfirmResolve;
    _delConfirmResolve = null;
    r(result);
  }
}

// ── Per-tab render-box picker ────────────────────────────────────────
// The bar is ALWAYS rendered, even with one box, so the page never shifts
// when a second box appears. Switching swaps list contents only — no
// element is added or removed, so nothing below it moves.
const _instTabKey = (tab) => "pf_inst_tab_" + tab;
const _instPickKey = (tab, iid) => `pf_inst_pick_${tab}_${iid}`;
let _instAll = null;                     // cached /api/instances payload
const _instTabState = {};                // tab -> chosen instance id

/** Which box a tab is pointed at right now.
 *
 *  The render bars are drawn after an async /api/instances call. Loaders that
 *  fire before that answer arrive would ask with no box at all, and the server
 *  then answers for the DEFAULT box — which is how Quick Conjure came up
 *  showing The Mountain's checkpoints. So fall back to the saved choice
 *  straight away. renderInstanceBars() corrects it if that box cannot do the
 *  job, and re-polls whatever the open tab is showing.
 */
function instanceForTab(tab) {
  if (_instTabState[tab]) return _instTabState[tab];
  let saved = null;
  try { saved = localStorage.getItem(_instTabKey(tab)); } catch (_) {}
  if (saved) { _instTabState[tab] = saved; return saved; }
  return null;
}

/** Remember one per-tab, per-box choice (e.g. which checkpoint). */
function saveInstancePick(tab, field, value) {
  const iid = instanceForTab(tab);
  if (!iid) return;
  try { localStorage.setItem(_instPickKey(tab, iid) + "_" + field, value ?? ""); } catch (_) {}
}
function loadInstancePick(tab, field) {
  const iid = instanceForTab(tab);
  if (!iid) return null;
  try { return localStorage.getItem(_instPickKey(tab, iid) + "_" + field); } catch (_) { return null; }
}

// The box list used to be cached for the life of the page. That was fine when
// every box lived in config.yaml, but a dial-in box appears and disappears on
// its own — cached for ever, it would never show up in a picker, and load
// balancing would stay greyed out, until the page was reloaded by hand.
let _instAllAt = 0;
const _INST_TTL = 20000;

async function _instPayload(force) {
  if (_instAll && !force && Date.now() - _instAllAt < _INST_TTL) return _instAll;
  _instAll = await api("/api/instances");
  _instAllAt = Date.now();
  return _instAll;
}

/** Display name for a box id — falls back to the id itself. */
function instName(id) {
  const i = _instAll && (_instAll.instances || []).find((x) => x.id === id);
  return i ? i.name : (id || "?");
}

async function renderInstanceBars(force) {
  const bars = $$(".inst-bar");
  if (!bars.length) return;
  let payload;
  try { payload = await _instPayload(force); } catch (_) { return; }
  const all = payload.instances || [];

  bars.forEach((bar) => {
    const tab = bar.dataset.instTab;
    const feat = bar.dataset.instFeature;
    const usable = all.filter((i) => i.enabled && i.features.includes(feat));   // CivitAI only has "images"

    let want = _instTabState[tab];
    if (!want) { try { want = localStorage.getItem(_instTabKey(tab)); } catch (_) {} }
    if (!usable.some((i) => i.id === want)) want = usable.length ? usable[0].id : "";
    _instTabState[tab] = want;

    const opts = usable.map((i) =>
      `<option value="${escapeHtml(i.id)}"${i.id === want ? " selected" : ""}>` +
      `${escapeHtml(i.name)}${i.vram_gb ? ` — ${i.vram_gb} GB` : ""}</option>`).join("");
    const cur = usable.find((i) => i.id === want);

    bar.innerHTML = `
      <label class="inst-bar-label">Render box
        <select class="inst-bar-select" data-inst-for="${escapeHtml(tab)}">${opts ||
                '<option value="">— none can do this —</option>'}</select>
      </label>
      <span class="inst-bar-meta">${cur
        ? `${escapeHtml(cur.gpu || "unknown GPU")}${cur.arch ? " · " + escapeHtml(cur.arch) : ""}`
        : "no box offers this"}</span>`;
  });
  // Adding or removing a box changes whether balancing is possible at all.
  if (typeof syncBalanceAvailability === "function") {
    try { syncBalanceAvailability(); } catch (_) {}
  }
}

document.addEventListener("change", async (ev) => {
  const sel = ev.target.closest(".inst-bar-select");
  if (!sel) return;
  const tab = sel.dataset.instFor;
  _instTabState[tab] = sel.value;
  try { localStorage.setItem(_instTabKey(tab), sel.value); } catch (_) {}
  // Do NOT re-render the bars here. renderInstanceBars() rewrites innerHTML,
  // which destroys the <select> mid-interaction — the dropdown then appears
  // frozen and the change never sticks. Update only the caption beside it.
  const bar = sel.closest(".inst-bar");
  const meta = bar && bar.querySelector(".inst-bar-meta");
  if (meta) {
    const cur = (_instAll && (_instAll.instances || []).find((i) => i.id === sel.value)) || null;
    meta.textContent = cur
      ? `${cur.gpu || "unknown GPU"}${cur.arch ? " · " + cur.arch : ""}`
      : "";
  }
  // Step 4 hooks in here: tabs reload their own model + LoRA lists.
  document.dispatchEvent(new CustomEvent("pf:instance-changed", {
    detail: { tab, instance: sel.value },
  }));
  const p = _instAll && (_instAll.instances || []).find((i) => i.id === sel.value);
  skToast(`${tab}: now on ${p ? p.name : sel.value}`, "ok");
});

/* Startup: draw the bars, then make the open tab's lists match the box it
 * actually settled on. Without this a tab can sit there showing another box's
 * models until you touch the picker. The cache is dropped first so a list
 * fetched with no box (default box) cannot be served back. */
const _instReady = renderInstanceBars();
_instReady.then(() => {
  const btn = document.querySelector(".tabs button.active");
  const tab = btn && btn.dataset.tab;
  if (!tab || !_INST_RELOAD[tab]) return;
  clearInstListCache();
  reloadForInstance(tab);
}).catch(() => {});

/** Per-box list cache. Model/LoRA lists come from the render box itself, so a
 *  remote box costs a network round trip every switch. Cache by URL (which
 *  already carries &instance=...) and serve instantly on the way back. */
var _instListCache = _instListCache || new Map();   // var: safe if called early
const _INST_LIST_TTL = 120000;

/* Lists are also kept in this browser's localStorage, so a fresh page load shows
 * them with no server call. A saved copy younger than 1 minute is used as is.
 * An older one is replaced from the server, and still used if the server is
 * down. Only the LoRA list is saved. Settings → Cache on this device clears it. */
// NOTE: no top-level const here. apiCached() can be called before this line has
// run during page load (see the "var: safe if called early" note above), and a
// const would be unreadable until then — the first LoRA list silently failed.
function _listLsGet(url) {
  try {
    const raw = localStorage.getItem("pf_list:" + url);
    return raw ? JSON.parse(raw) : null;
  } catch (_) { return null; }
}
function _listLsPut(url, data) {
  try { localStorage.setItem("pf_list:" + url, JSON.stringify({ t: Date.now(), data })); } catch (_) {}
}

/* Stale-while-revalidate for the model and LoRA lists.
 * A saved copy is shown AT ONCE, however old it is. When it is older than a
 * minute the list is re-read from the server in the background, with no waiting
 * and no message, and onFresh(data) is called only if the answer is different.
 * The first read of a list that was never saved still has to wait for the server.
 * persist=true opts a list in that is not a LoRA list (the Quick Conjure model
 * list): /api/generation also carries the CURRENT checkpoint, so other screens
 * do not opt in. */
var _swrInflight = _swrInflight || new Map();
async function apiCached(url, onFresh, persist) {
  const hit = _instListCache.get(url);
  if (hit && Date.now() - hit.t < _INST_LIST_TTL) return hit.data;
  const keep = !!persist || String(url).startsWith("/api/loras/");
  const saved = keep ? _listLsGet(url) : null;
  const refresh = () => {                          // background: never blocks, never throws
    if (_swrInflight.has(url)) return;
    const shown = saved ? JSON.stringify(saved.data) : null;
    const pr = api(url).then((data) => {
      _instListCache.set(url, { t: Date.now(), data });
      _listLsPut(url, data);
      if (onFresh && JSON.stringify(data) !== shown) { try { onFresh(data); } catch (_) {} }
    }).catch(() => {}).finally(() => _swrInflight.delete(url));
    _swrInflight.set(url, pr);
  };
  if (saved) {
    _instListCache.set(url, { t: saved.t, data: saved.data });
    if (Date.now() - saved.t >= 60 * 1000) refresh();   // old copy: use it now, update it quietly
    return saved.data;
  }
  const data = await api(url);                     // never saved before: one slow first read
  _instListCache.set(url, { t: Date.now(), data });
  if (keep) _listLsPut(url, data);
  return data;
}

/** After the page has settled, read every box's Quick Conjure lists once, one at a
 *  time and quietly, so the first switch to a box tab is already instant. */
var _qgPrewarmed = false;
async function qgPrewarmLists() {
  if (_qgPrewarmed) return;
  _qgPrewarmed = true;
  let boxes = [];
  try { boxes = ((await _instPayload()).instances || []).filter((i) => i.enabled !== false && (i.features || []).includes("images")); }
  catch (_) { return; }
  for (const b of boxes) {
    const qs = "&instance=" + encodeURIComponent(b.id);
    const urls = [["/api/generation?filter=all" + qs, true], ["/api/loras/local?profile=krea2" + qs, false], ["/api/loras/local?profile=anima" + qs, false]];
    for (const [u, persist] of urls) {
      try { await apiCached(u, null, persist); } catch (_) {}
      await new Promise((r) => setTimeout(r, 1500));    // gentle: one request at a time
    }
  }
}

/** Drop cached lists (a box's models changed, or the user hit Refresh). */
function clearInstListCache() {
  _instListCache.clear();
  // Keep the saved copies (they still show instantly) but mark them old, so the
  // next read re-fetches from the server in the background and redraws if it differs.
  try {
    Object.keys(localStorage)
      .filter((k) => k.startsWith("pf_list:"))
      .forEach((k) => {
        try {
          const v = JSON.parse(localStorage.getItem(k) || "null");
          if (v && v.data !== undefined) localStorage.setItem(k, JSON.stringify({ t: 0, data: v.data }));
          else localStorage.removeItem(k);
        } catch (_) { localStorage.removeItem(k); }
      });
  } catch (_) {}
}

/** Query suffix pinning a request to one tab's render box. */
function instQS(tab) {
  const iid = instanceForTab(tab);
  return iid ? "&instance=" + encodeURIComponent(iid) : "";
}

// Which loaders to re-run when a tab's box changes. ONLY that tab reloads —
// every other tab keeps its own box and its own lists.
// loadCheckpoints() already calls loadLocalLoraDropdown() when it finishes,
// and loadQuickGen() already calls loadQgLoras() — listing both here fetched
// the LoRA list twice per switch.
var _INST_RELOAD = {
  generate: ["loadCheckpoints"],
  quickgen: ["loadQuickGen"],
  storyboard: ["sbLoadModels"],
  detail: ["rbLoadModels", "loadDetectors"],
};

// A cold box can be slow to answer (ComfyUI builds a big object_info the
// first time). Show that we are waiting, cap it, and offer a retry — never
// leave a tab looking frozen, and never make the user close it.
const _INST_LOAD_TIMEOUT = 20000;

function instBarBusy(tab, text, retry) {
  const bar = document.querySelector(`.inst-bar[data-inst-tab="${tab}"]`);
  const meta = bar && bar.querySelector(".inst-bar-meta");
  if (!meta) return;
  meta.textContent = text;
  meta.classList.toggle("inst-bar-retry", !!retry);
  meta.onclick = retry || null;
  meta.title = retry ? "Click to try again" : "";
}

/** The loading card. Never modal — the page stays usable underneath. */
function instLoadingShow(title, msg) {
  const el = $("#instLoading");
  if (!el) return;
  if ($("#instLoadingTitle")) $("#instLoadingTitle").textContent = title;
  if ($("#instLoadingMsg")) $("#instLoadingMsg").textContent = msg || "";
  ["#instLoadingRetry", "#instLoadingClose"].forEach((q) => {
    if ($(q)) $(q).hidden = true;
  });
  const bar = el.querySelector(".inst-loading-bar");
  if (bar) bar.style.display = "";
  el.hidden = false;
}

function instLoadingHide() {
  const el = $("#instLoading");
  if (el) el.hidden = true;
}

/** Stalled: stop the spinner, offer a retry, and let the card be dismissed. */
function instLoadingFailed(title, msg, retry) {
  const el = $("#instLoading");
  if (!el) return;
  if ($("#instLoadingTitle")) $("#instLoadingTitle").textContent = title;
  if ($("#instLoadingMsg")) $("#instLoadingMsg").textContent = msg || "";
  const bar = el.querySelector(".inst-loading-bar");
  if (bar) bar.style.display = "none";
  const r = $("#instLoadingRetry");
  if (r) {
    r.hidden = false;
    r.onclick = () => { instLoadingHide(); if (retry) retry(); };
  }
  const c = $("#instLoadingClose");
  if (c) { c.hidden = false; c.onclick = instLoadingHide; }
  el.hidden = false;
}

async function reloadForInstance(tab) {
  const fns = _INST_RELOAD[tab] || [];
  if (!fns.length) return;
  instBarBusy(tab, "loading models…");
  const boxName = (_instAll && (_instAll.instances || [])
    .find((i) => i.id === instanceForTab(tab)) || {}).name || "the box";
  // Only surface the card if it is actually taking a noticeable moment —
  // a fast switch should not flash a dialog at you.
  const slowCard = setTimeout(
    () => instLoadingShow(`Rousing ${boxName}…`, "fetching its models"), 400);
  const work = Promise.all(fns.map(async (fn) => {
    if (typeof window[fn] === "function") await window[fn]();
  }));
  let timer;
  const cap = new Promise((_, rej) => {
    timer = setTimeout(() => rej(new Error("timeout")), _INST_LOAD_TIMEOUT);
  });
  try {
    await Promise.race([work, cap]);
    clearTimeout(timer);
    clearTimeout(slowCard);
    instLoadingHide();
    const cur = _instAll && (_instAll.instances || [])
      .find((i) => i.id === instanceForTab(tab));
    instBarBusy(tab, cur
      ? `${cur.gpu || "unknown GPU"}${cur.arch ? " · " + cur.arch : ""}` : "");
  } catch (e) {
    clearTimeout(timer);
    clearTimeout(slowCard);
    // The box is slow or unreachable. The picker stays live and the page keeps
    // working — only the lists are stale, and one click retries.
    instBarBusy(tab, "⚠ box did not answer — retry", () => reloadForInstance(tab));
    instLoadingFailed(
      `${boxName} did not answer`,
      `No reply in ${_INST_LOAD_TIMEOUT / 1000}s. Its model list may be stale.`,
      () => reloadForInstance(tab),
    );
  }
}

document.addEventListener("pf:instance-changed", (ev) => {
  const tab = ev.detail && ev.detail.tab;
  if (tab) reloadForInstance(tab);
});

// ── The Vault: vertical rail ─────────────────────────────────────────
// Panes toggle with a class. The rail keeps its own column, so switching
// never moves anything. Choice is saved and restored on load.
const _VAULT_KEY = "pf_vault_pane";

function showVaultPane(key) {
  if (!key) return;
  $$(".vault-rail-btn").forEach((b) =>
    b.classList.toggle("active", b.dataset.vault === key));
  $$(".vault-pane").forEach((p) =>
    p.classList.toggle("active", p.id === "vault-" + key));
  try { localStorage.setItem(_VAULT_KEY, key); } catch (_) {}
  if (key === "outposts") loadInstances();
  if (key === "decrees" && typeof loadEvents === "function") loadEvents();
  if (key === "grimoire" && typeof dlLoadBoxes === "function") dlLoadBoxes();
  if (key === "spawning" && typeof loadRecycle === "function") loadRecycle();
  if (key === "prompts" && typeof loadWordForge === "function") loadWordForge(false);
  if (key === "features" && typeof loadFeatures === "function") loadFeatures(true);
}

(() => {
  const rail = $("#vaultRail");
  if (!rail) return;
  rail.addEventListener("click", (ev) => {
    const b = ev.target.closest(".vault-rail-btn");
    if (b) showVaultPane(b.dataset.vault);
  });
  let want = null;
  try { want = localStorage.getItem(_VAULT_KEY); } catch (_) {}
  showVaultPane(want && $("#vault-" + want) ? want : "keyring");
})();

// Settings: download the newest Android app from the GitHub release.
(() => {
  const b = $("#vaultApk");
  if (!b) return;
  const url = "https://github.com/bodrah/the-forge/releases/latest/download/TheForge-android.apk";
  b.addEventListener("click", () => {
    const a = document.createElement("a");
    a.href = url;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
  });
})();

// ── Render boxes (ComfyUI instances) ─────────────────────────────────
let _instFeatures = {};
let _instRows = [];

function instCardHtml(inst, i) {
  if (inst.paid) {
    return `
    <div class="instance-card" data-i="${i}">
      <div class="row" style="align-items:flex-end;flex-wrap:wrap">
        <span class="instance-dot" data-dot="${escapeHtml(inst.id)}"></span>
        <label>Name <input data-i="${i}" data-f="name" value="${escapeHtml(inst.name)}" style="width:11rem" /></label>
        <label>Jobs at once <input type="number" min="1" max="20" data-box-slots="${escapeHtml(inst.id)}"
               value="${(inst.state && inst.state.slots) || 4}" style="width:5.5rem" /></label>
        <button type="button" data-remove="${i}" class="danger">✖</button>
      </div>
    </div>`;
  }
  const feats = Object.entries(_instFeatures)
    .map(([k, tabs]) => `
      <label class="chk" title="Tabs: ${escapeHtml(tabs)}">
        <input type="checkbox" data-i="${i}" data-feat="${k}"
               ${inst.features.includes(k) ? "checked" : ""} /> ${escapeHtml(k)}
      </label>`).join("");
  return `
    <div class="instance-card${inst.enabled ? "" : " disabled"}" data-i="${i}">
      <div class="row" style="align-items:flex-end;flex-wrap:wrap">
        <span class="instance-dot" data-dot="${escapeHtml(inst.id)}"></span>
        <label>Name <input data-i="${i}" data-f="name" value="${escapeHtml(inst.name)}" style="width:11rem" /></label>
        <label class="grow">URL <input data-i="${i}" data-f="url" value="${escapeHtml(inst.url)}" style="min-width:16rem" /></label>
        <button type="button" data-detect="${i}" title="Ask this box what GPU it has">Detect</button>
      </div>
      <div class="row" style="align-items:flex-end;flex-wrap:wrap">
        <label class="grow">GPU <input data-i="${i}" data-f="gpu" value="${escapeHtml(inst.gpu)}" style="min-width:14rem" /></label>
        <label title="Detected value over-reports on unified memory — type the real usable number">VRAM GB
          <input data-i="${i}" data-f="vram_gb" type="number" step="0.1" min="0" value="${inst.vram_gb}" style="width:5.5rem" /></label>
        <label>Arch
          <select data-i="${i}" data-f="arch" style="width:7rem">
            ${["", "cuda", "rocm", "cpu"].map((a) =>
              `<option value="${a}"${inst.arch === a ? " selected" : ""}>${a || "—"}</option>`).join("")}
          </select></label>
        <label>API key <input data-i="${i}" data-f="api_key" type="password" value="${escapeHtml(inst.api_key)}"
               placeholder="none" style="width:9rem" /></label>
        <label class="grow" title="Where THIS machine can read that box's renders — a mapped share or mount. Blank = the Forge's own outputs folder.">Gallery path
          <input data-i="${i}" data-f="output_path" value="${escapeHtml(inst.output_path || "")}"
                 placeholder="blank = local outputs" style="min-width:14rem" /></label>
        <label class="chk"><input type="checkbox" data-i="${i}" data-f="enabled" ${inst.enabled ? "checked" : ""} /> enabled</label>
        <button type="button" data-remove="${i}" class="danger" title="Remove this box">✖</button>
      </div>
      <div class="instance-feats">${feats}</div>
    </div>`;
}

function renderInstances() {
  const el = $("#instanceList");
  if (!el) return;
  el.innerHTML = _instRows.map(instCardHtml).join("");
  // NOTE: do NOT probe here. renderInstances() runs on every add/remove/edit,
  // and probing is a blocking network call per box — a half-typed URL then
  // stalls the whole page. Health is refreshed only on demand.
}

async function loadInstances() {
  try {
    const r = await api("/api/instances");
    _instFeatures = r.features || {};
    // Dial-in boxes are live-only and are managed in their own card below.
    // Editing one here would look like it saved and then vanish, because a
    // box that exists only while its agent is connected is never written to
    // config.yaml.
    _instRows = (r.instances || []).filter((i) => !i.agent);
    renderInstances();
    refreshInstanceDots();          // once, on open — not on every redraw
    loadDialIn();
  } catch (e) {
    skToast("Could not load boxes: " + e.message);
  }
}

async function refreshInstanceDots() {
  try {
    const r = await api("/api/instances/status");
    Object.entries(r.up || {}).forEach(([id, up]) => {
      const d = document.querySelector(`.instance-dot[data-dot="${CSS.escape(id)}"]`);
      if (d) d.classList.toggle("up", !!up), d.classList.toggle("down", !up);
    });
  } catch (_) {}
}

// ── Dial-in boxes (the agent link) ───────────────────────────────────
// These boxes are not configured here — they announce themselves. All this
// screen does is hand out pairing codes and show who is on the line.
function dialAgo(secs) {
  if (!secs) return "never";
  const d = Math.max(0, Math.floor(Date.now() / 1000 - secs));
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return `${Math.floor(d / 86400)} d ago`;
}

// Whether the Summoning Circle can actually send this box a model. Shown on
// the card because the alternative is finding out at the end of a 20 GB
// download that there was nowhere to put it.
function dialModelsHtml(a) {
  if (!a.models_root) {
    return `<div class="hint" style="margin-top:.25rem;color:var(--danger)">
      ⚠ no models folder set — this box can render, but the Vault cannot send it models.
      On the box: <code>python forge_agent.py pair --models /path/to/ComfyUI/models …</code>
    </div>`;
  }
  const missing = a.models_root_exists === false;
  return `<div class="hint" style="margin-top:.25rem${missing ? ";color:var(--danger)" : ""}">
    models → <code>${escapeHtml(a.models_root)}</code>${missing ? " (folder is missing!)" : ""}
    ${a.free_gb ? " · " + a.free_gb + " GB free" : ""}
  </div>`;
}

function dialBoxHtml(a) {
  const on = !!a.connected;
  const gpu = a.gpu || (on ? "asking…" : "");
  const where = on
    ? `connected ${Math.floor((a.connected_secs || 0) / 60)} min · ${escapeHtml(a.peer || "")}`
    : `last seen ${dialAgo(a.last_seen)}`;
  return `
    <div class="instance-card${a.enabled ? "" : " disabled"}" data-agent="${escapeHtml(a.id)}">
      <div class="row" style="justify-content:space-between;align-items:center">
        <strong>
          <span class="instance-dot ${on ? "up" : "down"}"></span>
          ${escapeHtml(a.name || a.id)}
        </strong>
        <span class="hint">${escapeHtml(where)}</span>
      </div>
      <div class="hint" style="margin-top:.25rem">
        ${escapeHtml(gpu)}${a.vram_gb ? " · " + a.vram_gb + " GB" : ""}
        ${a.os ? " · " + escapeHtml(a.os === "posix" ? "Linux/macOS" : "Windows") : ""}
        ${a.agent_version ? " · agent " + escapeHtml(a.agent_version) : ""}
      </div>
      ${on ? dialModelsHtml(a) : ""}
      <div class="row" style="margin-top:.45rem">
        <label class="chk">
          <input type="checkbox" data-dial-enable="${escapeHtml(a.id)}"
                 ${a.enabled ? "checked" : ""} /> may render
        </label>
        <button type="button" class="danger" data-dial-forget="${escapeHtml(a.id)}"
                title="Un-pair this box. Its token stops working at once.">Un-pair</button>
      </div>
    </div>`;
}

function dialCodeHtml(c) {
  const cmd = `python forge_agent.py pair --server ${location.origin}`
            + ` --code ${c.code} --name my-box`;
  const mins = Math.max(0, Math.round((c.expires - Date.now() / 1000) / 60));
  const life = mins > 90 ? `${Math.round(mins / 60)} h left` : `${mins} min left`;
  return `
    <div class="dialin-code">
      <div class="row" style="justify-content:space-between;align-items:center">
        <code class="dialin-code-text">${escapeHtml(c.code)}</code>
        <span class="hint">${escapeHtml(c.note || "")} · ${life}</span>
        <button type="button" data-dial-drop="${escapeHtml(c.code)}">✖</button>
      </div>
      <div class="row" style="margin-top:.3rem">
        <code class="dialin-cmd">${escapeHtml(cmd)}</code>
        <button type="button" data-dial-copy="${escapeHtml(cmd)}">copy</button>
      </div>
    </div>`;
}

async function loadDialIn() {
  const list = $("#dialInList");
  const codes = $("#dialInCodes");
  if (!list) return;
  try {
    const [boxes, live] = await Promise.all([
      api("/api/agents"), api("/api/agents/codes"),
    ]);
    const rows = boxes.agents || [];
    list.innerHTML = rows.length
      ? rows.map(dialBoxHtml).join("")
      : `<p class="hint">No box has dialled in yet. Forge a pairing code below.</p>`;
    // A box that just connected must reach the pickers and re-enable load
    // balancing without a page reload.
    try {
      await _instPayload(true);
      if (typeof syncBalanceAvailability === "function") syncBalanceAvailability();
    } catch (_) {}
    const cs = live.codes || [];
    if (codes) {
      codes.innerHTML = cs.length
        ? `<p class="hint" style="margin:.6rem 0 .3rem">Codes waiting to be used
             — each works once:</p>` + cs.map(dialCodeHtml).join("")
        : "";
    }
  } catch (e) {
    list.innerHTML = `<p class="hint">Could not load dial-in boxes: ${escapeHtml(e.message)}</p>`;
  }
}

(() => {
  const box = $("#dialInBox");
  if (!box) return;

  const say = (msg) => { const s = $("#dialInStatus"); if (s) s.textContent = msg || ""; };

  if ($("#btnDialInCode")) {
    $("#btnDialInCode").onclick = async () => {
      say("forging…");
      try {
        const note = ($("#dialInNote") && $("#dialInNote").value) || "";
        await api("/api/agents/codes", {
          method: "POST", body: JSON.stringify({ note, hours: 24 }),
        });
        if ($("#dialInNote")) $("#dialInNote").value = "";
        say("");
        await loadDialIn();
        skToast("Pairing code forged — good for 24 hours", "ok");
      } catch (e) {
        say("");
        skToast("Could not make a code: " + e.message);
      }
    };
  }

  box.addEventListener("click", async (ev) => {
    const t = ev.target;
    const copy = t.dataset && t.dataset.dialCopy;
    if (copy) {
      try {
        await navigator.clipboard.writeText(copy);
        skToast("Command copied", "ok");
      } catch (_) {
        skToast("Could not copy — select the text instead");
      }
      return;
    }
    const drop = t.dataset && t.dataset.dialDrop;
    if (drop) {
      await api("/api/agents/codes/" + encodeURIComponent(drop), { method: "DELETE" });
      loadDialIn();
      return;
    }
    const forget = t.dataset && t.dataset.dialForget;
    if (forget) {
      // A guard here is worth it: un-pairing destroys the box's token and
      // someone has to walk to that machine to pair it again.
      if (!confirm(`Un-pair "${forget}"? It will have to be paired again with a new code.`)) return;
      await api("/api/agents/" + encodeURIComponent(forget), { method: "DELETE" });
      loadDialIn();
      skToast("Box un-paired", "ok");
    }
  });

  box.addEventListener("change", async (ev) => {
    const id = ev.target.dataset && ev.target.dataset.dialEnable;
    if (!id) return;
    try {
      await api("/api/agents/" + encodeURIComponent(id), {
        method: "PATCH", body: JSON.stringify({ enabled: ev.target.checked }),
      });
      loadDialIn();
    } catch (e) {
      skToast("Could not change that box: " + e.message);
    }
  });
})();

(() => {
  const el = $("#instanceList");
  if (!el) return;

  el.addEventListener("input", (ev) => {
    const t = ev.target;
    const i = Number(t.dataset.i);
    if (Number.isNaN(i) || !_instRows[i]) return;
    if (t.dataset.f) {
      const f = t.dataset.f;
      _instRows[i][f] = t.type === "checkbox" ? t.checked
        : (f === "vram_gb" ? Number(t.value || 0) : t.value);
    } else if (t.dataset.feat) {
      const set = new Set(_instRows[i].features);
      t.checked ? set.add(t.dataset.feat) : set.delete(t.dataset.feat);
      _instRows[i].features = [...set];
    }
  });

  el.addEventListener("click", async (ev) => {
    const det = ev.target.closest("[data-detect]");
    const rem = ev.target.closest("[data-remove]");
    if (det) {
      const i = Number(det.dataset.detect);
      det.disabled = true;
      const was = det.textContent;
      det.textContent = "…";
      try {
        const r = await api("/api/instances/detect", {
          method: "POST",
          body: JSON.stringify({ url: _instRows[i].url, api_key: _instRows[i].api_key }),
        });
        if (r.ok) {
          // Detect also RESOLVES the address — a bare host or IP comes back as
          // the full working URL, port and all.
          if (r.url) _instRows[i].url = r.url;
          _instRows[i].gpu = r.gpu;
          _instRows[i].vram_gb = r.vram_gb;
          _instRows[i].arch = r.arch;
          renderInstances();
          skToast(`${r.url} — ${r.gpu}, ${r.vram_gb} GB (edit if over-reported)`, "ok");
        } else {
          const tried = (r.tried || []).length;
          await skConfirm(
            `Nothing answered at "${_instRows[i].url}".

` +
            (tried ? `Tried ${tried} address(es), including the usual ComfyUI ports.

` : "") +
            "Check the box is running, and that this machine can reach it.",
            {
              title: "💜 Could not reach the box",
              art: "/static/img/fail.webp",
              okText: "Fine",
              cancelText: "",
            },
          );
        }
      } catch (e) {
        skToast("Detect failed: " + e.message);
      }
      det.disabled = false;
      det.textContent = was;
    }
    if (rem) {
      const i = Number(rem.dataset.remove);
      if (_instRows.length <= 1) { skToast("You need at least one box."); return; }
      const ok = await skConfirm(
        `Remove "${_instRows[i].name}"?\n\nThis only forgets the box. Nothing on it is touched.`,
        { title: "💀 Remove box?", okText: "Remove it", cancelText: "Keep it" });
      if (!ok) return;
      _instRows.splice(i, 1);
      renderInstances();
    }
  });

  if ($("#btnInstanceAdd")) {
    $("#btnInstanceAdd").onclick = () => {
      _instRows.push({
        id: "box-" + (_instRows.length + 1), name: "New box", url: "",
        gpu: "", vram_gb: 0, arch: "", api_key: "",
        features: Object.keys(_instFeatures), enabled: true,
      });
      renderInstances();
    };
  }

  if ($("#btnInstanceCheck")) {
    $("#btnInstanceCheck").onclick = async () => {
      skToast("Pinging boxes…");
      await refreshInstanceDots();
    };
  }

  if ($("#btnInstanceSave")) {
    $("#btnInstanceSave").onclick = async () => {
      const st = $("#instanceStatus");
      if (st) st.textContent = "saving…";
      try {
        const r = await api("/api/instances", {
          method: "PUT", body: JSON.stringify({ instances: _instRows }),
        });
        _instRows = r.instances || _instRows;
        renderInstances();
        if (st) st.textContent = "saved";
        skToast("Boxes saved", "ok");
      } catch (e) {
        if (st) st.textContent = "";
        skToast("Save failed: " + e.message);
      }
    };
  }
})();

// ── Hermes gate ──────────────────────────────────────────────────────
// Hermes shares this GPU. A loaded 22 GB brain is the difference between a
// run that fits and one that dies mid-render, so ask before every gen.
// ── Auto-refresh after a gen, until the new item actually appears ────
// A finished job does not mean the file is on disk and indexed yet. So we
// reload, count, and keep reloading until the count grows (or we give up).
const _AFTER_GEN_TRIES = 14;
const _AFTER_GEN_GAP = 2000;
// Slow lane: keep checking quietly for another ~4 minutes rather than
// telling the user to refresh by hand.
const _AFTER_GEN_SLOW_TRIES = 48;
const _AFTER_GEN_SLOW_GAP = 5000;

function _countIn(sel) {
  const el = document.querySelector(sel);
  if (!el) return -1;
  // A windowed grid publishes its real total, because only a screenful of
  // children exists at any moment.
  if (el.dataset && el.dataset.total != null) return parseInt(el.dataset.total, 10) || 0;
  return el.children.length;
}

// One live refresh loop per grid. Two jobs finishing together used to start
// two 28-second loops over the same grid, each rebuilding every <video> tag
// and re-downloading every MP4. Over the tailnet those requests arrive slower
// than they are issued, and the pile-up locks the renderer.
const _refreshLoops = new Set();

/** Reload `loader` until `gridSel` gains an item, then stop.
 *
 *  Silent by design. A render that has not landed yet is normal - webp
 *  conversion, face redraw and the file write all take time after the GPU is
 *  done - so this keeps checking every few seconds instead of nagging and
 *  giving up. Nothing is ever asked of the user.
 */
async function refreshUntilNew(loader, gridSel) {
  if (typeof loader !== "function") return;
  if (_refreshLoops.has(gridSel)) return;   // already watching this grid
  _refreshLoops.add(gridSel);
  try {
    const before = _countIn(gridSel);
    for (let n = 0; n < _AFTER_GEN_TRIES; n++) {
      try { await loader(); } catch (_) {}
      await new Promise((r) => setTimeout(r, _AFTER_GEN_GAP));
      const now = _countIn(gridSel);
      if (before < 0 || now > before) return;          // it showed up
    }
    // Still nothing after the quick pass. Back off and keep trying quietly -
    // a slow post-process should never need a manual refresh.
    for (let n = 0; n < _AFTER_GEN_SLOW_TRIES; n++) {
      await new Promise((r) => setTimeout(r, _AFTER_GEN_SLOW_GAP));
      try { await loader(); } catch (_) {}
      if (_countIn(gridSel) > before) return;
    }
  } finally {
    _refreshLoops.delete(gridSel);
  }
}

/** Called when a queue job finishes. Refreshes whatever that job produced. */
function afterGenRefresh(job) {
  const kind = job && job.kind;
  if (kind === "img") {
    refreshUntilNew(window.refreshGallery, "#galleryGrid");
    // NOT mirrorQuickGen: that only redraws the cached __lastFinishedList.
    // The gen poll stops the moment a run reports done, so nothing refills
    // that cache and the strip freezes on whatever the last tick happened to
    // carry. reloadFinishedStrip actually fetches, then renders.
    refreshUntilNew(reloadFinishedStrip, "#qgFinishedScroll");
  } else if (kind === "t2v" || kind === "i2v" || kind === "ltx") {
    refreshUntilNew(window.loadT2vHistory, "#t2vHistGrid");
    refreshUntilNew(() => loadLtxHistory("#ltxHistGrid", "#ltxHistCount"), "#ltxHistGrid");
  }
}

// Watch the queue for running -> done and fire the refresh once per job.
const _seenDone = new Set();
let _vidqPrimed = false;   // has the queue been seen once yet?
setInterval(() => {
  const jobs = window.__vidq || [];
  // First sight of the queue after a page load: everything already finished is
  // history, not news. Record it and refresh nothing. Without this, every old
  // done job kicked off its own 28-second reload loop the moment the page
  // opened — dozens at once, all rebuilding the same video grids.
  if (!_vidqPrimed) {
    if (!jobs.length) return;              // wait for the first real poll
    jobs.forEach((j) => { if (j.status === "done") _seenDone.add(j.id); });
    _vidqPrimed = true;
    return;
  }
  jobs.forEach((j) => {
    if (j.status === "done" && !_seenDone.has(j.id)) {
      _seenDone.add(j.id);
      afterGenRefresh(j);
    }
  });
  if (_seenDone.size > 300) _seenDone.clear();
}, 2500);

// ── Keep the Gallery current while you are looking somewhere else ────
//
// The watcher above only fires on the exact tick a job flips to done. Two
// things made it miss whole batches. A browser tab in the background has its
// timers throttled to roughly once a minute, so finishes go by unseen; and
// sitting on another Forge tab meant the grid only ever reloaded when a job
// happened to land. So: a slow heartbeat that runs whatever tab is showing,
// plus an instant catch-up the moment the page comes back to the front.
const _GAL_HEARTBEAT_MS = 20000;

let _galKeepView = false;

function _galleryQuietRefresh() {
  // Never redraw the grid out from under a multi-select - it would drop the
  // user's picks mid-action.
  if (typeof selected !== "undefined" && selected && selected.size) return;
  _galKeepView = true;          // stay where the reader is
  if (typeof window.refreshGallery === "function") {
    try { window.refreshGallery(); } catch (_) {}
  }
  if (typeof reloadFinishedStrip === "function") {
    try { reloadFinishedStrip(); } catch (_) {}
  }
}

let _galBeat = 0;
setInterval(() => {
  // Only worth the round trip while something could still produce an image.
  const busy = (window.__vidq || []).some(
    (j) => j.status === "running" || j.status === "queued" || j.status === "pending");
  // With a push stream open, a finished picture is announced: this is only a
  // backup then, every 6th beat (2 minutes).
  _galBeat++;
  if (busy && (!(typeof _pushLive !== "undefined" && _pushLive) || _galBeat % 6 === 0)) _galleryQuietRefresh();
}, _GAL_HEARTBEAT_MS);

// Back on the tab: refresh at once instead of waiting for the next tick,
// because every timer was throttled the whole time it was hidden.
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  _galleryQuietRefresh();
  if (typeof pollLtxProgress === "function") {
    try { pollLtxProgress(); } catch (_) {}
  }
});

// ── One shared reader for the render queue ──────────────────────────────
// At 18,000 jobs the full list is ~5 MB, and each read holds the server for
// about a second. The page used to read it every 2 s, from several places,
// and started a new read before the last one ended: reads piled up and the
// whole site stopped answering. Now there is ONE read at a time. A big queue
// is read again at most every 30 s (a small one still every 2 s), and an
// action (remove, jail, reorder…) asks for a fresh read at once.
let _vqData = null, _vqAt = 0, _vqInflight = null, _vqStale = false, _vqVersion = 0;
function _vqMinMs() {
  const n = (_vqData && _vqData.jobs && _vqData.jobs.length) || 0;
  // With a push stream open the server SAYS when the queue changes, so the
  // timed read is only a backup and can wait much longer.
  if (_pushLive) return Math.min(60000, Math.max(5000, n * 4));
  return Math.min(30000, Math.max(2000, n * 2));
}

/* ── Push: the server says when something changed ─────────────────────
 * Newer Forge: /api/push/stream sends "queue" and "picture" the moment they
 * change, for every box. Older Forge: /api/gen/progress/stream pushes the
 * default box's progress board; a finished picture or a job ending there is
 * the signal. Either way the page reads the data once per signal, and the
 * timers above stay as a slow backup (a missed signal, or the other box on an
 * older Forge). The stream is closed while the tab is hidden: a browser allows
 * only a few open connections per site, and hidden tabs must not use them up. */
var _pushLive = false;
let _pushES = null, _pushFullMissingAt = 0, _pushQT = null, _pushGT = null;
let _pushLastDone = -1, _pushLastStatus = "";
function _pushQueueSoon() {
  vqInvalidate();
  clearTimeout(_pushQT);
  _pushQT = setTimeout(() => { try { pollLtxProgress(); } catch (_) {} }, 300);
}
function _pushGallerySoon() {
  clearTimeout(_pushGT);
  _pushGT = setTimeout(() => { try { _galleryQuietRefresh(); } catch (_) {} }, 800);
}
function pushStop() {
  if (_pushES) { try { _pushES.close(); } catch (_) {} }
  _pushES = null;
  _pushLive = false;
}
function pushStart() {
  if (_pushES || document.hidden) return;
  if (Date.now() - _pushFullMissingAt < 10 * 60 * 1000) _pushProgressStream();
  else _pushFullStream();
}
function _pushFullStream() {
  let opened = false;
  const es = new EventSource("/api/push/stream");
  _pushES = es;
  es.addEventListener("hello", () => { opened = true; _pushLive = true; });
  es.addEventListener("queue", _pushQueueSoon);
  es.addEventListener("picture", () => { _pushGallerySoon(); _pushQueueSoon(); });
  es.onerror = () => {
    if (_pushES !== es) return;
    _pushLive = false;
    if (es.readyState !== EventSource.CLOSED) return;      // the browser is reconnecting by itself
    _pushES = null;
    if (!opened) { _pushFullMissingAt = Date.now(); _pushProgressStream(); }   // older Forge: no such route
    else setTimeout(pushStart, 5000);
  };
}
function _pushProgressStream() {
  let opened = false;
  let tOpen = Date.now();
  const es = new EventSource("/api/gen/progress/stream");
  _pushES = es;
  es.onopen = () => { tOpen = Date.now(); };
  es.onmessage = (ev) => {
    opened = true;
    _pushLive = true;
    let p;
    try { p = JSON.parse(ev.data); } catch (_) { return; }
    const done = (Number(p.completed_images) || 0) + (Number(p.failed_images) || 0);
    if (_pushLastDone >= 0 && done !== _pushLastDone) { _pushGallerySoon(); _pushQueueSoon(); }
    else if (_pushLastStatus && (p.status || "") !== _pushLastStatus) _pushQueueSoon();
    _pushLastDone = done;
    _pushLastStatus = p.status || "";
  };
  es.onerror = () => {
    if (_pushES !== es) return;
    // This stream ENDS after every job by design. While the Forge is idle it
    // ends at once, every time: so the page reconnects itself, 1 s after a
    // stream that lived a while, 10 s after one that ended at once, 60 s when
    // the server refused it. (The browser's own retry would be every 3 s.)
    const refused = es.readyState === EventSource.CLOSED && !opened;
    const lived = Date.now() - tOpen;
    es.close();
    _pushES = null;
    _pushLive = false;
    setTimeout(pushStart, refused ? 60000 : (lived > 5000 ? 1000 : 10000));
  };
}
document.addEventListener("visibilitychange", () => { if (document.hidden) pushStop(); else pushStart(); });
setTimeout(pushStart, 1500);
function vqInvalidate() { _vqStale = true; }
function vqFetch(force) {
  if (_vqInflight) {
    if (force) _vqStale = true;          // read again as soon as this one lands
    return _vqInflight;
  }
  if (!force && !_vqStale && _vqData && Date.now() - _vqAt < _vqMinMs()) return Promise.resolve(_vqData);
  _vqStale = false;
  _vqInflight = api("/api/video/queue")
    .then((q) => {
      _vqData = q || {};
      _vqAt = Date.now();
      _vqVersion++;
      window.__vidq = _vqData.jobs || [];
      window.__vidqMeta = _vqData.meta || {};
      return _vqData;
    })
    .finally(() => { _vqInflight = null; });
  return _vqInflight;
}
/** Waiting job ids in line order (1 = next up). */
function vqWaitingIds() {
  return (window.__vidq || []).filter((j) => j.status === "queued").map((j) => j.id);
}

// Long lists are ONE list, even with 24,000 jobs: only the rows you can see
// are drawn (plus a few above and below), so the page stays fast.
// ⏮ Start, ⏭ End and the "Row N of M" box jump anywhere in the list.
const _V_EXTRA = 12;      // rows drawn above and below the visible ones

/** Show `items` in `el` as one scrolling list. drawRow(item, i) returns the HTML of ONE row. */
function _vList(el, items, drawRow, opts) {
  opts = opts || {};
  let v = el.__v;
  if (!v) {
    v = el.__v = { pitch: 0, gap: 0, from: 0, to: 0, items: [] };
    el.classList.add("q-vlist");
    el.innerHTML = '<div class="q-vpad"><div class="q-vwin"></div></div>';
    v.pad = el.firstElementChild;
    v.win = v.pad.firstElementChild;
    el.addEventListener("scroll", () => {
      if (v.raf) return;
      v.raf = requestAnimationFrame(() => { v.raf = 0; _vPaint(el, false); });
    }, { passive: true });
    // Shown again after another tab, a new window size or a new text size: measure the rows again.
    if (window.ResizeObserver) new ResizeObserver(() => _vPaint(el, true)).observe(el);
    if (opts.navId) _vNav(el, opts.navId);
  }
  v.items = items || [];
  v.drawRow = drawRow;
  v.empty = opts.empty || "";
  _vPaint(el, true);
}

function _vRows(v, a, b) {
  let html = "";
  for (let i = a; i < b; i++) html += v.drawRow(v.items[i], i);
  return html;
}

/** Draw the rows that are on screen. force = the list itself changed: draw again and measure. */
function _vPaint(el, force, again) {
  const v = el.__v;
  if (!v) return;
  const n = v.items.length;
  if (!n) {
    if (force) {
      v.pad.style.height = "";
      v.win.style.position = "static";
      v.win.style.transform = "";
      v.win.innerHTML = v.empty;
      v.from = v.to = 0;
      _vNavPaint(el);
    }
    return;
  }
  v.win.style.position = "";
  const pitch = v.pitch || 44;
  const view = el.clientHeight || 600;
  const top = el.scrollTop;
  let from = Math.max(0, Math.floor(top / pitch) - _V_EXTRA);
  const to = Math.min(n, Math.ceil((top + view) / pitch) + _V_EXTRA);
  if (from >= to) from = Math.max(0, to - Math.ceil(view / pitch) - 2 * _V_EXTRA);
  if (!force && from === v.from && to === v.to) return;
  if (!force && v.win.childElementCount === v.to - v.from && from < v.to && to > v.from) {
    // Keep the rows that stay on screen: a number being typed, or a row being dragged, survives a scroll.
    for (let i = v.from; i < from; i++) v.win.firstElementChild.remove();
    for (let i = to; i < v.to; i++) v.win.lastElementChild.remove();
    if (from < v.from) v.win.insertAdjacentHTML("afterbegin", _vRows(v, from, v.from));
    if (to > v.to) v.win.insertAdjacentHTML("beforeend", _vRows(v, v.to, to));
  } else {
    v.win.innerHTML = _vRows(v, from, to);
  }
  v.from = from;
  v.to = to;
  if (force && _vMeasure(el) && !again) { _vPaint(el, true, true); return; }   // the row size changed
  const p = v.pitch || pitch;
  v.pad.style.height = Math.max(0, n * p - v.gap) + "px";
  v.win.style.transform = `translateY(${from * p}px)`;
  _vNavPaint(el);
}

/** Measure the drawn rows; every row then gets the height of the tallest one. Returns true if it changed. */
function _vMeasure(el) {
  const v = el.__v;
  el.style.removeProperty("--q-row-h");
  let h = 0;
  for (const r of v.win.children) h = Math.max(h, r.offsetHeight);
  if (!h) {   // the tab is hidden: keep the old size until it shows again
    if (v.pitch) el.style.setProperty("--q-row-h", (v.pitch - v.gap) + "px");
    return false;
  }
  const gap = parseFloat(getComputedStyle(v.win).rowGap) || 0;
  el.style.setProperty("--q-row-h", h + "px");
  const changed = Math.abs(h + gap - v.pitch) > 0.5;
  v.pitch = h + gap;
  v.gap = gap;
  return changed;
}

/** ⏮ Start · Row [N] of M · ⏭ End, above a long list. Type a row number and press Enter to jump. */
function _vNav(el, id) {
  const bar = document.createElement("div");
  bar.id = id;
  bar.className = "q-nav";
  bar.innerHTML = '<button type="button" data-go="start">⏮ Start</button>' +
    '<span>Row <input type="number" min="1" value="1" /> of <b></b></span>' +
    '<button type="button" data-go="end">⏭ End</button>';
  el.parentNode.insertBefore(bar, el);
  el.__v.nav = bar;
  const inp = bar.querySelector("input");
  bar.querySelector('[data-go="start"]').onclick = () => { el.scrollTop = 0; };
  bar.querySelector('[data-go="end"]').onclick = () => { el.scrollTop = el.scrollHeight; };
  const go = () => {
    const v = el.__v, k = parseInt(inp.value, 10);
    if (k >= 1 && v.items.length) el.scrollTop = (Math.min(k, v.items.length) - 1) * (v.pitch || 44);
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); inp.blur(); } });
  inp.addEventListener("change", go);
}

function _vNavPaint(el) {
  const v = el.__v, bar = v && v.nav;
  if (!bar) return;
  const n = v.items.length;
  const long = n > 0 && n * (v.pitch || 44) > el.clientHeight + 4;
  bar.style.display = long ? "" : "none";
  if (!long) return;
  const inp = bar.querySelector("input");
  inp.max = String(n);
  if (document.activeElement !== inp) inp.value = String(Math.min(n, Math.floor(el.scrollTop / (v.pitch || 44) + 0.01) + 1));
  bar.querySelector("b").textContent = n.toLocaleString();
}

let _vqLanes = {};      // instance id -> display name, from /api/video/queue
let _vqMulti = false;   // more than one box? only then do chips show a lane
let _qBoxFilter = "";   // Queue tab: show only this box's jobs ("" = all boxes)
try { _qBoxFilter = localStorage.getItem("pf_q_box_filter") || ""; } catch (_) {}
let _vqLaneProgress = {};   // box id -> its own board snapshot
let _vqDefaultLane = "";    // which box the untagged board belongs to

const _HERMES_GATE_OFF = "pf_hermes_gate_off";

async function hermesGate() {
  try {
    if (localStorage.getItem(_HERMES_GATE_OFF) === "1") return true;
  } catch (_) {}
  let s = null;
  try {
    s = await api("/api/hermes/status");
  } catch (_) {
    return true; // can't tell → never block a run over it
  }
  if (!s || !s.running) return true;

  const bits = [];
  if (s.gateway_up) bits.push(`gateway alive on :${s.port}`);
  if (s.model) bits.push(`${s.model}\n    holding ${s.vram_gb} GiB of VRAM`);
  const msg =
    "Hermes stirs in the mountain:\n  " +
    bits.join("\n  ") +
    "\n\nIt feeds on the same GPU as your gen.";

  const destroy = await skConfirm(msg, {
    title: "⚡ Hermes lives",
    art: "/static/img/banish.webp",
    okText: "Destroy it!",
    cancelText: "Spare it",
    allowNoWarn: true,
    noWarnKey: _HERMES_GATE_OFF,
    noWarnPref: "#prefHermesGate",
  });
  if (!destroy) return true; // spared — run anyway, it's their call

  skToast("Blasting Hermes…");
  try {
    const r = await api("/api/hermes/destroy", { method: "POST", body: "{}" });
    skToast(
      r && r.freed_gb ? `Hermes destroyed — ${r.freed_gb} GiB freed` : "Hermes destroyed",
      "ok",
    );
  } catch (e) {
    skToast("Could not destroy Hermes: " + e.message);
  }
  return true;
}

// ── Transmute one prompt in place (Quick Conjure + text-to-video) ────
// Same Qwen 3.6 and the same system prompts the batch runs use — image
// rules for Quick Conjure, video rules for t2v.
/** The LLM is dead. Offer to raise it, then retry whatever wanted it. */
async function llmOfflineDialog(retry) {
  const go = await skConfirm(
    "Qwen does not answer.\n\nNothing is listening where the LLM should be — Ollama is down.",
    {
      title: "☠ The LLM is offline",
      art: "/static/img/llm_offline.webp",
      okText: "Resurrect it",
      cancelText: "Stay Dead",
    },
  );
  if (!go) return false;
  skToast("Raising Ollama from the dead…");
  try {
    const r = await api("/api/llm/resurrect", { method: "POST", body: "{}" });
    skToast(r && r.already ? "Ollama was already breathing" : "Ollama lives.", "ok");
    if (typeof retry === "function") setTimeout(retry, 800);
    return true;
  } catch (e) {
    skToast("Could not resurrect it: " + e.message);
    return false;
  }
}

function wireTransmute(btnSel, labelSel, undoSel, taSel, kind) {
  const btn = $(btnSel);
  const ta = $(taSel);
  if (!btn || !ta) return;
  const label = $(labelSel);
  const undo = $(undoSel);
  let prev = null;

  if (undo) {
    undo.onclick = () => {
      if (prev === null) return;
      ta.value = prev;
      prev = null;
      undo.style.display = "none";
      skToast("Prompt restored", "ok");
    };
  }

  btn.onclick = async () => {
    const text = (ta.value || "").trim();
    if (!text) { skToast("Write something to transmute first."); return; }
    const was = label ? label.textContent : "Transmute";
    btn.disabled = true;
    if (label) label.textContent = "Transmuting…";
    try {
      const r = await api("/api/transmute/prompt", {
        method: "POST",
        body: JSON.stringify({ prompt: text, kind: kind }),
      });
      if (r && r.prompt) {
        prev = ta.value;              // one-level undo, in case Qwen ruins it
        ta.value = r.prompt;
        if (undo) undo.style.display = "";
        skToast("Transmuted by " + (r.model || "Qwen"), "ok");
      } else {
        skToast("Qwen returned nothing");
      }
    } catch (e) {
      const msg = String(e && e.message ? e.message : e);
      if (/llm_offline|503/.test(msg)) {
        await llmOfflineDialog(() => btn.click());
      } else if (/404|not found/i.test(msg)) {
        skToast("Transmute endpoint missing — restart the Forge to load it.");
      } else {
        skToast("Transmute failed: " + msg);
      }
    }
    btn.disabled = false;
    if (label) label.textContent = was;
  };
}

wireTransmute("#btnQgTransmute", "#qgTransmuteLabel", "#btnQgTransmuteUndo", "#qgPositive", "image");
wireTransmute("#btnT2vTransmute", "#t2vTransmuteLabel", "#btnT2vTransmuteUndo", "#t2vPrompt", "video");

/** In-app toast — replaces every alert() in the Forge. */
// Notices show ONE AT A TIME in the same spot, in the order they arrive. Each waits its turn (they used to pile up in
// a column that grew taller with every removed job). When more are waiting, each is shown for a shorter time.
const _skToastQueue = [];
let _skToastBusy = false;

function _skToastNext() {
  const host = $("#skToasts");
  if (!host) { _skToastQueue.length = 0; _skToastBusy = false; return; }
  const item = _skToastQueue.shift();
  if (!item) { _skToastBusy = false; return; }
  _skToastBusy = true;
  const t = document.createElement("div");
  t.className = "sk-toast" + (item.kind === "ok" ? " sk-toast-ok" : "");
  t.textContent = String(item.message);
  host.appendChild(t);
  let done = false;
  // click to dismiss, else fade: 4s when nothing is waiting, 1.4s when others are waiting
  const kill = () => {
    if (done) return;
    done = true;
    t.classList.add("sk-toast-out");
    setTimeout(() => { t.remove(); _skToastNext(); }, 300);
  };
  t.addEventListener("click", kill);
  setTimeout(kill, _skToastQueue.length ? 1400 : 4000);
}

function skToast(message, kind) {
  if (!$("#skToasts")) return;
  _skToastQueue.push({ message, kind });
  if (!_skToastBusy) _skToastNext();
}
// Global: any legacy alert() becomes a toast (no native popups, ever)
window.alert = (msg) => skToast(msg);

if ($("#delConfirmOk")) $("#delConfirmOk").onclick = () => _delConfirmClose(true);
if ($("#delConfirmCancel")) $("#delConfirmCancel").onclick = () => _delConfirmClose(false);
if ($("#delConfirm"))
  $("#delConfirm").addEventListener("click", (e) => {
    if (e.target === $("#delConfirm")) _delConfirmClose(false);
  });

// Vault preference: slide-to-cancel (checked = slide required)
if ($("#prefSlideCancel")) {
  $("#prefSlideCancel").checked = localStorage.getItem("pf_slide_cancel") !== "0";
  $("#prefSlideCancel").onchange = () => {
    localStorage.setItem("pf_slide_cancel", $("#prefSlideCancel").checked ? "1" : "0");
    skToast(
      $("#prefSlideCancel").checked
        ? "🛑 Slide-to-cancel armed — drag the skull to stop a job"
        : "Cancel buttons act instantly now",
      "ok"
    );
  };
}

// Vault preference: Hermes GPU gate (checked = check before every gen)
if ($("#prefHermesGate")) {
  $("#prefHermesGate").checked = localStorage.getItem(_HERMES_GATE_OFF) !== "1";
  $("#prefHermesGate").onchange = () => {
    const on = $("#prefHermesGate").checked;
    localStorage.setItem(_HERMES_GATE_OFF, on ? "0" : "1");
    skToast(
      on
        ? "⚡ Hermes gate armed — you'll be asked before each gen"
        : "Hermes gate silenced — runs start without checking",
      "ok"
    );
  };
}

// Vault preference: warn before deleting (checked = warn)
if ($("#prefDeleteWarn")) {
  $("#prefDeleteWarn").checked = localStorage.getItem(_NO_WARN_KEY) !== "1";
  $("#prefDeleteWarn").onchange = () => {
    if ($("#prefDeleteWarn").checked) localStorage.removeItem(_NO_WARN_KEY);
    else localStorage.setItem(_NO_WARN_KEY, "1");
  };
}

async function deleteFinishedItem(item) {
  const key = finishedPathKey(item);
  if (!key) return;
  if (
    !(await confirmDelete(
      "Destroy this file? It goes to the Spawning Pool and can be brought back from the Vault.\n\n" +
        key +
        "\n\n"
    ))
  ) {
    return;
  }
  const kn = finishedKeyNorm(item);
  if (kn) _finishedHiddenKeys.add(kn);
  _finishedForceSig = "del-" + Date.now();
  try {
    // Prefer combined remove+delete
    try {
      const r = await api("/api/gen/finished/remove", {
        method: "POST",
        body: JSON.stringify({ path: key, rel_path: key, delete_file: true }),
      });
      if (r.progress) applyGenProgress(r.progress);
    } catch (_) {
      await api("/api/gallery/delete", {
        method: "POST",
        body: JSON.stringify({ paths: [key] }),
      });
      await removeFinishedFromPreview(item);
    }
    // Same sync both ways: the file is gone, so every pane must forget it —
    // including the Gallery, which used to keep showing it until a reload.
    galleryDropLocally([key]);   // clear the tiles now, not after a full re-scan
    forgetDeletedEverywhere([key]);
    if (typeof refreshGallery === "function") refreshGallery();
    if ($("#genLog")) $("#genLog").textContent += `Deleted file: ${key}\n`;
  } catch (e) {
    alert("Delete failed: " + e.message);
  }
}

async function clearFinishedPreviewPane() {
  _finishedHiddenKeys = new Set();
  _finishedForceSig = "clr-" + Date.now();
  try {
    const r = await api("/api/gen/finished/clear", {
      method: "POST",
      body: "{}",
    });
    if (r.progress) applyGenProgress(r.progress);
    else {
      const root = $("#genFinishedScroll");
      if (root) {
        root.dataset.sig = "";
        root.innerHTML =
          '<div class="gen-preview-placeholder" id="genFinishedEmpty">Finished images appear here…</div>';
      }
      if ($("#genFinishedCount")) $("#genFinishedCount").textContent = "0";
    }
  } catch (_) {
    const root = $("#genFinishedScroll");
    if (root) {
      root.dataset.sig = "";
      root.innerHTML =
        '<div class="gen-preview-placeholder" id="genFinishedEmpty">Finished images appear here…</div>';
    }
    if ($("#genFinishedCount")) $("#genFinishedCount").textContent = "0";
  }
  if ($("#genLog")) $("#genLog").textContent += "Cleared finished preview pane.\n";
}

function wireFinishedItem(el, item) {
  const url = finishedFileUrl(item);
  const cap =
    item.label ||
    `${item.job_id || "?"}/${String(item.seed_index ?? 0).padStart(2, "0")}`;
  el.addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    hideImgCtxMenu();
    if (url) openImageLightbox(url, cap);
  });
  el.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    showImgCtxMenu(ev, item);
  });
}

function renderFinishedImages(list, countHint) {
  const root = $("#genFinishedScroll");
  const cnt = $("#genFinishedCount");
  if (!root) return;
  window.__lastFinishedList = Array.isArray(list) ? list : [];
  // "at newest" = at/near the top, since newest renders first
  const wasAtNewest = root.scrollTop <= 48;
  const raw = Array.isArray(list) ? list : [];
  // Newest first — fresh images land at the TOP of the pane
  const items = raw
    .filter((it) => !_finishedHiddenKeys.has(finishedKeyNorm(it)))
    .slice()
    .reverse();
  if (cnt) cnt.textContent = String(items.length);
  const sig =
    _finishedForceSig +
    "|" +
    items
      .map(
        (it) =>
          (it.rel_path || it.path || it.label || "") +
          ":" +
          (it.v || "") +
          (it.face_redraw ? ":f" : "")
      )
      .join("|");
  if (root.dataset.sig === sig) return;
  root.dataset.sig = sig;
  if (!items.length) {
    root.innerHTML =
      '<div class="gen-preview-placeholder" id="genFinishedEmpty">Finished images appear here…</div>';
    return;
  }
  root.innerHTML = items
    .map((it, idx) => {
      const url = finishedFileUrl(it);
      const cap = escapeHtml(
        it.label ||
          `${it.job_id || "?"}/${String(it.seed_index ?? 0).padStart(2, "0")}`
      );
      if (!url) {
        return `<div class="gen-finished-item" data-idx="${idx}"><div class="cap">${cap}</div></div>`;
      }
      // div not <a> — click expands; right-click menu for download / location
      return `<div class="gen-finished-item" data-idx="${idx}" title="${cap} — click expand, right-click menu">
        <img src="${escapeHtml(thumbUrl(url))}" alt="${cap}" loading="lazy" draggable="false" onerror="pfImgRetry(this)" />
        <div class="cap">${cap}</div>
      </div>`;
    })
    .join("");
  root.querySelectorAll(".gen-finished-item").forEach((el) => {
    const idx = parseInt(el.dataset.idx || "-1", 10);
    if (idx >= 0 && items[idx]) wireFinishedItem(el, items[idx]);
  });
  // Newest renders at the TOP now. Only snap there if the user is already
  // parked at the top — never yank them away from what they're looking at.
  if (wasAtNewest) root.scrollTop = 0;
}

// Lightbox + context menu global handlers (once)
if ($("#imgLightboxClose")) {
  $("#imgLightboxClose").onclick = (e) => {
    e.stopPropagation();
    closeImageLightbox();
  };
}
if ($("#imgLightbox")) {
  const lb = $("#imgLightbox");
  lb.addEventListener("click", (e) => {
    // Clicking the image never closes. A backdrop click closes ONLY when not
    // zoomed and not just finishing a drag — otherwise panning near the edge
    // would nuke the view you were studying.
    if (e.target && e.target.id === "imgLightboxImg") return;
    if (_lbZoom.scale > 1 || _lbJustDragged) return;
    closeImageLightbox();
  });
  // Wheel zoom, anchored to the cursor. non-passive so preventDefault works.
  lb.addEventListener("wheel", _lbWheelZoom, { passive: false });
  // Drag to pan when zoomed.
  const img = $("#imgLightboxImg");
  if (img) {
    img.addEventListener("mousedown", _lbDragStart);
    img.addEventListener("dblclick", (e) => {   // double-click toggles fit/2x
      e.preventDefault();
      if (_lbZoom.scale > 1) { _lbZoomReset(); }
      else { _lbWheelZoom({ clientX: e.clientX, clientY: e.clientY,
                            deltaY: -1, preventDefault() {} });
             _lbWheelZoom({ clientX: e.clientX, clientY: e.clientY,
                            deltaY: -1, preventDefault() {} }); }
    });
  }
  window.addEventListener("mousemove", _lbDragMove);
  window.addEventListener("mouseup", () => {
    const wasDrag = _lbDrag && (_lbDrag.moved);
    _lbDragEnd();
    _lbJustDragged = wasDrag;
    if (wasDrag) setTimeout(() => { _lbJustDragged = false; }, 0);
  });
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeImageLightbox();
    hideImgCtxMenu();
    if (_delConfirmResolve) _delConfirmClose(false);
  } else if (e.key === "ArrowLeft" && _lbNav) {
    lightboxStep(-1);
  } else if (e.key === "ArrowRight" && _lbNav) {
    lightboxStep(1);
  }
});
if ($("#imgLbPrev"))
  $("#imgLbPrev").onclick = (e) => { e.stopPropagation(); lightboxStep(-1); };
if ($("#imgLbNext"))
  $("#imgLbNext").onclick = (e) => { e.stopPropagation(); lightboxStep(1); };
document.addEventListener("click", () => hideImgCtxMenu());
if ($("#imgCtxMenu")) {
  $("#imgCtxMenu").addEventListener("click", (e) => {
    e.stopPropagation();
    const btn = e.target.closest("button[data-act]");
    if (!btn || !_imgCtxItem) return;
    const act = btn.dataset.act;
    const item = _imgCtxItem;
    hideImgCtxMenu();
    if (act === "expand") {
      const url = finishedFileUrl(item, { any: _imgCtxFrom === "gallery" });
      const cap =
        item.label ||
        item.filename ||
        `${item.job_id || "?"}/${String(item.seed_index ?? 0).padStart(2, "0")}`;
      if (url) openImageLightbox(url, cap);
    } else if (act === "download") {
      downloadFinishedItem(item);
    } else if (act === "reveal") {
      revealFinishedItem(item);
    } else if (act === "remove") {
      removeFinishedFromPreview(item);
    } else if (act === "delete") {
      if (_imgCtxFrom === "gallery") deleteGalleryItem(item);
      else deleteFinishedItem(item);
    } else if (act === "upscale") {
      sendPictureToMonsterLab(item);
    } else if (act === "copyprompt") {
      copyPromptCard(item);
    } else if (act === "copypromptonly") {
      copyPositivePrompt(item);
    } else if (act === "toqc") {
      sendToQuickConjure(item);
    } else if (act === "tolab" || act === "toltx" || act === "tosb") {
      sendPictureTo(act, item);
    } else if (act === "togrow") {
      sendVideoToMonsterLab(item);
    }
  });
  $("#imgCtxMenu").addEventListener("contextmenu", (e) => e.preventDefault());
}

/** Clipboard write that also works without a secure context. */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    ta.remove();
    return true;
  }
}

/** Copy an image's full recipe (prompt/checkpoint/loras/steps/cfg/face redraw)
 *  to the clipboard. Shared by every gallery and history context menu. */
async function copyPromptCard(item) {
  const rel =
    item.rel || item.rel_path || item.path || item.gallery_path || item.file || "";
  if (!rel) { skToast("No path for that image"); return; }
  try {
    const r = await api("/api/gallery/prompt?path=" + encodeURIComponent(rel));
    const text = (r && r.text) || "";
    if (!text) { skToast("No metadata saved for that image"); return; }
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      // clipboard API needs a secure context; fall back to a temp textarea
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    skToast("Prompt copied", "ok");
  } catch (e) {
    skToast("Copy failed: " + e.message);
  }
}

/** Copy ONLY the positive prompt — no "positive prompt:" header, no recipe
 *  lines. copyPromptCard gives the full card; this is the bare text, for
 *  pasting straight into another prompt box. */
async function copyPositivePrompt(item) {
  const rel =
    item.rel || item.rel_path || item.path || item.gallery_path || item.file || "";
  if (!rel) { skToast("No path for that image"); return; }
  try {
    const r = await api("/api/gallery/prompt-fields?path=" + encodeURIComponent(rel));
    const text = ((r && r.positive) || "").trim();
    if (!text) { skToast("No prompt saved for that image"); return; }
    await copyText(text);
    skToast("Prompt copied", "ok");
  } catch (e) {
    skToast("Copy failed: " + e.message);
  }
}

/* ── Grow pictures (Monster Lab) ─────────────────────────────────────
 *
 * Right-click a picture > "Upscale…" sends it here. You pick 2x or 4x in
 * Monster Lab. (Before, the menu had "Upscale 2x/4x" that ran with no sign
 * anywhere that anything happened.) The job itself is the same ESRGAN upscale
 * the Repair Bay uses: POST /api/detail/upscale. */
let _picUp = [];            // {path, name, run_id, v}
const PICUP_MAX = 40;

function sendPictureToMonsterLab(item) {
  if (!item) return;
  const path = item.path || item.abs_path || item.rel_path;
  if (!path) { skToast("That picture has no file to grow", "err"); return; }
  if (!_picUp.some((p) => p.path === path)) {
    _picUp.push({
      path,
      name: item.display_name || item.filename || String(path).split(/[\\/]/).pop(),
      run_id: item.run_id || "upscales",
      v: item.v || "",
    });
  }
  const panel = $("#picUpPanel");
  if (panel) panel.open = true;
  picUpRender();
  switchToTab("grow");
  skToast("Sent to Monster Lab — pick 2x or 4x and press Grow these pictures", "ok");
}

function picUpRender() {
  const list = $("#picUpList");
  const hint = $("#picUpHint");
  if (!list) return;
  list.innerHTML = _picUp.map((p, i) => `
    <div class="mix-slot" title="${escapeHtml(p.name)}">
      <button type="button" class="mix-del" data-i="${i}" title="remove">x</button>
      <img src="${thumbUrl(fileUrl({ path: p.path, v: p.v }))}" alt="" />
    </div>`).join("");
  list.querySelectorAll(".mix-del").forEach((b) => {
    b.onclick = () => { _picUp.splice(parseInt(b.dataset.i, 10), 1); picUpRender(); };
  });
  if (hint) {
    hint.textContent = _picUp.length
      ? `${_picUp.length} picture${_picUp.length === 1 ? "" : "s"} picked`
      : "nothing picked";
  }
}

let _picUpBusy = false;
async function picUpRun() {
  if (_picUpBusy) return;
  if (!_picUp.length) { skToast("Pick a picture first: right-click it > Upscale…", "err"); return; }
  const scale = parseFloat(($("#picUpScale") || {}).value || "2");
  const out = $("#picUpResults");
  const btn = $("#btnPicUpRun");
  _picUpBusy = true;
  if (btn) btn.disabled = true;
  try {
    // One request. The server puts each picture in the SAME line as every
    // render, so a grow never runs beside a render.
    const r = await api("/api/upscale/image/add", {
      method: "POST",
      body: JSON.stringify({
        scale,
        items: _picUp.map((p) => ({ path: p.path, run_id: p.run_id })),
      }),
    });
    const n = (r.added || []).length;
    const errs = r.errors || [];
    const queuedPaths = new Set();
    if (n) {
      // drop the pictures that went in; keep any that failed so you can see them
      const failed = new Set(errs.map((e) => String(e).split(":")[0]));
      _picUp = _picUp.filter((p) => failed.has(p.path.split(/[\\/]/).pop()));
      skToast(`${n} picture${n === 1 ? "" : "s"} added to the queue to grow ${scale}x`, "ok");
    }
    if (out) {
      out.innerHTML =
        (n ? `✅ ${n} added to the queue. Watch them in <strong>Lab queue</strong> below.<br>` : "") +
        errs.map((e) => `❌ ${escapeHtml(e)}`).join("<br>");
    }
    picUpRender();
    if (typeof growPollQueue === "function") growPollQueue();
  } catch (e) {
    if (out) out.innerHTML = `❌ Could not queue: ${escapeHtml(e.message || String(e))}`;
    skToast("Could not queue: " + (e.message || e), "err");
  } finally {
    _picUpBusy = false;
    if (btn) btn.disabled = false;
  }
}

if ($("#btnPicUpRun")) $("#btnPicUpRun").onclick = picUpRun;
if ($("#btnPicUpClear")) $("#btnPicUpClear").onclick = () => { _picUp = []; picUpRender(); const o = $("#picUpResults"); if (o) o.innerHTML = ""; };
if ($("#btnPicUpFromGallery")) {
  $("#btnPicUpFromGallery").onclick = () => {
    const items = galleryItems.filter((i) => selected.has(i.rel_path));
    if (!items.length) { skToast("Select pictures in the Gallery tab first", "err"); return; }
    for (const it of items.slice(0, PICUP_MAX - _picUp.length)) {
      const path = it.path || it.rel_path;
      if (path && !_picUp.some((p) => p.path === path)) {
        _picUp.push({ path, name: it.display_name || it.filename || String(path).split(/[\\/]/).pop(),
                      run_id: it.run_id || "upscales", v: it.v || "" });
      }
    }
    picUpRender();
  };
}
if ($("#btnFinishedClear")) {
  $("#btnFinishedClear").onclick = () => clearFinishedPreviewPane();
}

// ── Run-complete popup ──────────────────────────────────────────────────
let _lastGenStatus = null;

function fmtDuration(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (d) return `${d}d ${h}h ${m}m ${s}s`;
  if (h) return `${h}h ${m}m ${s}s`;
  if (m) return `${m}m ${s}s`;
  return `${s}s`;
}

function showRunDonePopup(p) {
  const status = p.status || "done";
  const total =
    p.started_at && p.finished_at ? p.finished_at - p.started_at : null;
  const list = (p.finished_images || []).filter(
    (it) => !_finishedHiddenKeys.has(finishedKeyNorm(it))
  );
  const last = list.length ? list[list.length - 1] : null;
  const src = last ? finishedFileUrl(last) : "";
  const done = p.completed_images || 0;
  const failed = p.failed_images || 0;
  const perImg = total && done ? total / done : null;
  const titles = { done: "Run complete", failed: "Run FAILED", cancelled: "Run cancelled" };

  // Worker breakdown — which box did how many. Balanced batches pass their
  // own counts in p.workers; a The Mountain run is one box, stashed at
  // submit time (the queue job it became knows which lane claimed it).
  let workers = p.workers || null;
  if (!workers) {
    try {
      const sm = JSON.parse(localStorage.getItem("pf_sm_run") || "null");
      if (sm) {
        const j = (window.__vidq || []).find((x) => x.id === sm.job);
        const iid = (j && j.instance) || sm.inst;
        if (iid) workers = [{ name: instName(iid), count: done }];
      }
    } catch (_) {}
  }
  workers = (workers || []).filter((w) => w && w.count > 0);

  document.querySelectorAll(".run-done-overlay").forEach((n) => n.remove());
  const ov = document.createElement("div");
  ov.className = "run-done-overlay " + status;
  ov.innerHTML =
    `<div class="run-done-card">` +
    `<h2>${titles[status] || "Run finished"}</h2>` +
    `<div class="run-done-time">${total != null ? fmtDuration(total) : "—"}</div>` +
    `<div class="run-done-stats">` +
    `<span><strong>${done}</strong> image${done === 1 ? "" : "s"}</span>` +
    (failed ? `<span class="bad"><strong>${failed}</strong> failed</span>` : "") +
    (p.rounds_total > 1 ? `<span><strong>${p.rounds_total}</strong> rounds</span>` : "") +
    (perImg ? `<span>${fmtDuration(perImg)} / image</span>` : "") +
    `</div>` +
    (workers.length
      ? `<div class="run-done-workers">` +
        workers.map((w) =>
          `<span><strong>${escapeHtml(String(w.name))}</strong> · ${w.count} image${w.count === 1 ? "" : "s"}</span>`
        ).join("") + `</div>`
      : "") +
    (src
      ? `<img class="run-done-img" src="${src}" alt="final image" />`
      : `<div class="run-done-noimg">no image produced</div>`) +
    (p.run_id ? `<div class="run-done-run">${escapeHtml(p.run_id)}</div>` : "") +
    `<button type="button" class="primary run-done-close">Close</button>` +
    `</div>`;
  document.body.appendChild(ov);
  const close = () => ov.remove();
  ov.querySelector(".run-done-close").onclick = close;
  ov.onclick = (e) => { if (e.target === ov) close(); };
  document.addEventListener(
    "keydown",
    function esc(e) {
      if (e.key === "Escape") { close(); document.removeEventListener("keydown", esc); }
    }
  );
}

// Run timers on the Queue tab's progress window: "Overall batch" and "Current
// image" each get an elapsed time on the right of their own heading line, so
// the window keeps its size. The server sends started_at / current_started_at;
// until a restart brings the second one, the browser times the image itself.
let _gtKey = "", _gtLocalStart = 0;
function _genTimerPaint() {
  const p = window.__lastProgress;
  const ov = $("#genOverallNums"), jn = $("#genJobNums");
  if (!p || !ov || !jn) return;
  const status = p.status || "idle";
  const running = status === "running";
  const skew = p.now ? p.now - Date.now() / 1000 : 0;   // server clock minus browser clock
  const nowS = Date.now() / 1000 + skew;
  // Overall = the WHOLE queue: counts from the first picture of this queue
  // session and only restarts after the queue has emptied. The board's own
  // started_at resets with every job, so it is only the fallback for the very
  // first job (the session has no finished picture to count from yet).
  const ss = window.__sessStats;
  const open = !!(ss && !ss.closed && ss.start);
  const q0 = open ? ss.start : (running ? p.started_at : null);
  ov.textContent = `${p.processed_images || 0} / ${p.total_images || 0}` +
    (q0 && (open || running) ? ` · ${fmtDuration(nowS - q0)}` : "");
  if (running) {
    let t0 = p.current_started_at;
    if (!t0) {
      // No restart needed: the board's log has a line "HH:MM:SS Image N/total · job"
      // written the moment each image starts. Read the clock time from it.
      try {
        const want = `Image ${p.current_index}/`;
        const lines = p.log_lines || [];
        for (let i = lines.length - 1; i >= 0; i--) {
          const m = /^(\d\d):(\d\d):(\d\d) (.*)$/.exec(lines[i]);
          if (m && m[4].startsWith(want)) {
            const d = new Date();
            d.setHours(+m[1], +m[2], +m[3], 0);
            let ts = d.getTime() / 1000;
            if (ts > Date.now() / 1000 + 5) ts -= 86400;   // started before midnight
            t0 = ts + skew;
            break;
          }
        }
      } catch (_) {}
    }
    if (!t0) {
      const key = `${p.token}|${p.current_index}|${p.current_job_id}|${p.current_seed_index}`;
      if (key !== _gtKey) { _gtKey = key; _gtLocalStart = Date.now() / 1000; }
      t0 = _gtLocalStart + skew;
    }
    jn.textContent = `${p.job_pct == null ? "working…" : Math.floor(p.job_pct) + "% ·"} ${fmtDuration(nowS - t0)}`;
  }
}
setInterval(() => { try { _genTimerPaint(); _qPaintJob(); } catch (_) {} }, 1000);

/* The board above knows only picture jobs. While another job runs (a video,
 * an edit) it said "Idle": then this shows that job. */
let _qJobShown = "";
function _qPaintJob() {
  const panel = $("#genProgressPanel");
  if (!panel) return;
  const board = window.__lastProgress || {};
  const j = board.status === "running" ? null : (window.__vidq || []).find((x) => x.status === "running");
  if (!j && !_qJobShown) return;
  const now = (window.__qLiveItems || []).find((x) => j && x.id === j.id);
  const pct = now ? Math.floor(now.pct) : null;
  const what = $("#genJobNums") && $("#genJobNums").previousElementSibling;
  const jBar = $("#genJobBar"), oBar = $("#genOverallBar");
  if (what) what.textContent = j ? "Current job" : "Current image";
  if (jBar) jBar.classList.toggle("indeterminate", !!j && pct == null);
  _qJobShown = j ? j.id : "";
  if (!j) {
    if (board.status === "running") return;                // the board paints itself
    panel.className = "gen-progress idle";
    $("#genStatusLabel").textContent = "Idle";
    $("#genStatusMsg").textContent = $("#genJobMeta").textContent = "";
    $("#genJobNums").textContent = "—";
    jBar.style.width = oBar.style.width = "0%";
    return;
  }
  panel.className = "gen-progress running";
  if ($("#genFailBanner")) $("#genFailBanner").hidden = true;
  $("#genStatusLabel").textContent = "Running…";
  $("#genStatusMsg").textContent = j.label || j.kind || "";
  $("#genOverallNums").textContent = "0 / 1";
  $("#genOverallMeta").textContent = "";
  jBar.classList.remove("ok", "fail");
  oBar.classList.remove("ok", "fail");
  jBar.style.width = pct == null ? "35%" : pct + "%";
  oBar.style.width = (pct || 0) + "%";
  $("#genJobNums").textContent = (pct == null ? "working…" : pct + "% ·") +
    (j.started ? " " + fmtDuration(Math.max(0, Date.now() / 1000 - j.started)) : "");
  $("#genJobMeta").textContent = "";
}

function applyGenProgress(p) {
  // Publish the raw board so other panels (Quick Conjure's countdown) can read
  // per-image counters instead of guessing from job state.
  const prevDone = Number((window.__lastProgress || {}).completed_images) || 0;
  window.__lastProgress = p;
  // Each finished image is worth a gallery refresh: waiting for the whole job
  // means a 10-image conjure shows nothing for ten renders.
  if ((Number(p.completed_images) || 0) > prevDone) {
    if (typeof window.refreshGallery === "function") window.refreshGallery();
    if (typeof reloadFinishedStrip === "function") reloadFinishedStrip();
    _qgHistoryAt = 0;   // a new image exists — next history draw must refetch
  }
  if (!p) return;
  const panel = $("#genProgressPanel");
  if (!panel) return;
  const status = p.status || "idle";
  // running → finished transition: show the summary popup once. A Quick
  // Conjure batch pops its own richer summary instead — never both.
  if (_lastGenStatus === "running" && status !== "running" && status !== "idle") {
    if (!_qgJobId && !_qgBatch) { try { showRunDonePopup(p); } catch (_) {} }
  }
  _lastGenStatus = status;
  panel.className = "gen-progress " + status;

  const label = $("#genStatusLabel");
  const msg = $("#genStatusMsg");
  const failBan = $("#genFailBanner");
  const failText = $("#genFailText");
  const btnCancel = $("#btnGenCancel");

  const labels = {
    idle: "Idle",
    running: "Running…",
    done: "Complete",
    failed: "FAILED",
    cancelled: "Cancelled",
  };
  if (label) label.textContent = labels[status] || status;
  if (msg) msg.textContent = p.message || "";

  if (btnCancel) btnCancel.disabled = status !== "running";

  // Overall bar
  const total = p.total_images || 0;
  const done = p.processed_images || 0;
  const part = status === "running" && done < total ? (p.job_pct || 0) / 100 : 0;      // the picture in work counts too
  const overallPct = total ? Math.min(100, Math.round((100 * (done + part)) / total)) : 0;
  if ($("#genOverallNums")) {
    $("#genOverallNums").textContent = `${done} / ${total}`;
  }
  if ($("#genOverallMeta")) {
    $("#genOverallMeta").textContent =
      `ok ${p.completed_images || 0} · failed ${p.failed_images || 0} · skipped ${p.skipped_images || 0}` +
      (p.run_id ? ` · ${p.run_id}` : "");
  }
  const oBar = $("#genOverallBar");
  if (oBar) {
    oBar.classList.remove("indeterminate", "fail", "ok");
    if (status === "failed" && (p.failed_images || 0) > 0) oBar.classList.add("fail");
    else if (status === "done") oBar.classList.add("ok");
    oBar.style.width = overallPct + "%";
  }

  // Current job bar: job_pct is the server's time guess (live.py). None (a video) = just moving.
  const jBar = $("#genJobBar");
  const jNums = $("#genJobNums");
  const jMeta = $("#genJobMeta");
  if (jNums) {
    if (status === "running") jNums.textContent = "working…";
    else if (status === "done") jNums.textContent = "done";
    else if (status === "failed") jNums.textContent = "failed";
    else if (status === "cancelled") jNums.textContent = "cancelled";
    else jNums.textContent = "—";
  }
  if (jMeta) {
    const parts = [];
    if (p.current_job_id) parts.push(`${p.current_job_id}/${String(p.current_seed_index ?? 0).padStart(2, "0")}`);
    if (p.current_index) parts.push(`image #${p.current_index}`);
    if (p.phase) parts.push(p.phase);
    if (p.comfy_prompt_id) parts.push("comfy " + String(p.comfy_prompt_id).slice(0, 8) + "…");
    jMeta.textContent = parts.join(" · ") || (status === "idle" ? "Waiting…" : p.message || "");
  }
  try { _genTimerPaint(); } catch (_) {}
  if (jBar) {
    jBar.classList.remove("indeterminate", "fail", "ok");
    if (status === "failed") {
      jBar.classList.add("fail");
      jBar.style.width = "100%";
    } else if (status === "done") {
      jBar.classList.add("ok");
      jBar.style.width = "100%";
    } else if (status === "running") {
      if (p.job_pct == null) jBar.classList.add("indeterminate");
      jBar.style.width = p.job_pct == null ? "35%" : p.job_pct + "%";
    } else {
      jBar.style.width = "0%";
    }
  }

  // Left: live Comfy latent (locked pane). Right: finished stills (scroll).
  // New image started? Drop the previous image's frame immediately.
  const curIdx = Number(p.current_index || 0);
  if (curIdx && curIdx !== _livePreviewImageIdx) {
    _livePreviewImageIdx = curIdx;
    clearLivePreview();
  }

  // Paint only when preview_seq advances — static "preview frame" label, no timed flash.
  const img = $("#genPreviewImg");
  const ph = $("#genPreviewPlaceholder");
  const phHint = $("#genPreviewHint");
  if (img) {
    const seq = Number(p.preview_seq || 0);
    if (status === "running") {
      if (phHint) phHint.textContent = LIVE_PREVIEW_HINT;
      if (seq > 0) {
        updateLivePreviewFromSeq(seq);
      } else if (!_livePreviewBlobUrl) {
        if (ph) {
          ph.hidden = false;
          ph.removeAttribute("hidden");
          ph.textContent = "Waiting for first preview frame…";
        }
      }
    } else {
      stopLivePreviewRefreshLoop();
      if (status === "done" && (img.src || _livePreviewBlobUrl) && !img.hidden) {
        if (ph) {
          ph.hidden = true;
          ph.setAttribute("hidden", "");
        }
        if (phHint) phHint.textContent = LIVE_PREVIEW_HINT;
      } else if (status !== "running") {
        img.hidden = true;
        img.setAttribute("hidden", "");
        img.removeAttribute("src");
        img.dataset.previewSeq = "0";
        _livePreviewSeq = 0;
        if (_livePreviewBlobUrl) {
          try {
            URL.revokeObjectURL(_livePreviewBlobUrl);
          } catch (_) {}
          _livePreviewBlobUrl = null;
        }
        if (ph) {
          ph.hidden = false;
          ph.removeAttribute("hidden");
          ph.textContent = "Live preview appears while sampling…";
        }
        if (phHint) phHint.textContent = LIVE_PREVIEW_HINT;
      }
    }
  }
  // New run → allow previously hidden thumbs again only if server list is empty
  if (status === "running" && (p.finished_count || 0) === 0 && _finishedHiddenKeys.size) {
    _finishedHiddenKeys = new Set();
    _finishedForceSig = "run-" + Date.now();
  }
  renderFinishedImages(p.finished_images || [], p.finished_count || 0);
  mirrorQuickGen(p); // Quick Conjure tab shares the same live gen board

  // Obvious failure banner
  if (failBan && failText) {
    if (status === "failed" || (p.last_error && status !== "running")) {
      failBan.hidden = false;
      failText.textContent = p.last_error || (p.errors && p.errors.slice(-3).join("\n")) || "Unknown error";
    } else if (status === "running") {
      failBan.hidden = true;
      failText.textContent = "";
    } else if (status === "done" && (p.failed_images || 0) > 0) {
      failBan.hidden = false;
      failText.textContent =
        `${p.failed_images} image(s) failed.\n` + (p.errors || []).slice(-5).join("\n");
    } else if (status === "done" || status === "idle" || status === "cancelled") {
      if (status !== "done" || !(p.failed_images > 0)) {
        failBan.hidden = true;
      }
    }
  }

  // Append new log lines from server
  const log = $("#genLog");
  if (log && Array.isArray(p.log_lines)) {
    if (p.log_lines.length < genLastLogLen) genLastLogLen = 0;
    const fresh = p.log_lines.slice(genLastLogLen);
    if (fresh.length) {
      log.textContent += (log.textContent && !log.textContent.endsWith("\n") ? "\n" : "") + fresh.join("\n") + "\n";
      if (log.scrollHeight - log.scrollTop - log.clientHeight < 200)
        log.scrollTop = log.scrollHeight;
      genLastLogLen = p.log_lines.length;
    }
  }

  if (p.run_id && $("#runId") && status === "running") {
    if (!$("#runId").value) {
      $("#runId").value = p.run_id;
      $("#runId").dataset.auto = "1";   // the page filled it, not you: Queue must not send it
    }
  }
}

function stopGenPoll() {
  if (genPollTimer) {
    clearInterval(genPollTimer);
    genPollTimer = null;
  }
  stopLivePreviewRefreshLoop();
}

// A run id YOU type is sent (it resumes that run). One the page copied in from a running job is not: it has already
// made pictures, so the server refuses it ("run id ... already produced images") and nothing gets queued.
if ($("#runId")) $("#runId").addEventListener("input", () => { $("#runId").dataset.auto = ""; });

function startGenPoll() {
  stopGenPoll();
  const tick = async () => {
    try {
      const p = await api("/api/gen/progress");
      applyGenProgress(p);
      if (p.status === "done" || p.status === "failed" || p.status === "cancelled") {
        // One board run finishing does NOT mean the line is empty. Keep
        // polling while jobs remain, or the images from every job after the
        // first never appear live and the preview sticks on the last frame
        // of job one.
        const stillWorking = (window.__vidq || []).some(
          (j) => j.status === "running" || j.status === "queued"
        );
        if (stillWorking) return;
        stopGenPoll();
        if (p.run_id) {
          // Keep last run for Detail/Gallery, but clear Generate "Run id"
          // so the next click is a fresh run (not resume → skip leftovers).
          if ($("#detailRunId")) $("#detailRunId").value = p.run_id;
          if ($("#runId")) $("#runId").value = "";
          if ($("#runId")) $("#runId").placeholder = p.run_id + " (done — next is new)";
        }
        loadJobs();
        refreshRuns();
        if ($("#btnRun")) $("#btnRun").disabled = false;
        updateGenBatchLabel();
      }
    } catch (_) {
      /* keep polling — transient */
    }
  };
  tick();
  genPollTimer = setInterval(tick, 400);
}

// Cat-proofing: a clicked button keeps keyboard focus, so a stray Space/Enter
// (cat on keyboard) re-clicks it. Blur every button after any click.
document.addEventListener("click", (e) => {
  const b = e.target && e.target.closest && e.target.closest("button");
  if (b) b.blur();
});

if ($("#btnGenCancelAll")) {
  $("#btnGenCancelAll").onclick = async () => {
    const b = $("#btnGenCancelAll");
    if (!(await skCancelGuard("Stop the current run AND clear the whole queue?", "🛑 Cancel everything?"))) return;
    b.disabled = true;
    b.textContent = "Cancelling…";
    try {
      const r = await api("/api/gen/cancel-all", { method: "POST", body: "{}" });
      if ($("#genLog")) {
        $("#genLog").textContent +=
          `CANCEL ALL — cleared ${r.pending_cleared || 0} queued job(s), ` +
          `interrupted current: ${r.interrupted ? "yes" : "no"}
`;
      }
      if (r.progress) applyGenProgress(r.progress);
    } catch (e) {
      alert("Cancel all failed: " + e.message);
    }
    b.textContent = "Cancel all";
    b.disabled = false;
  };
}
if ($("#btnGenCancel")) {
  $("#btnGenCancel").onclick = async () => {
    if (!(await skCancelGuard("Cancel the current image run?"))) return;
    try {
      await api("/api/gen/cancel", { method: "POST", body: "{}" });
      const log = $("#genLog");
      if (log) log.textContent += "Cancel requested…\n";
    } catch (e) {
      alert("Cancel failed: " + e.message);
    }
  };
}

// Resume progress UI if a run is already active (page refresh)
(async () => {
  try {
    const p = await api("/api/gen/progress");
    applyGenProgress(p);
    if (p.status === "running") {
      genLastLogLen = (p.log_lines || []).length;
      // Run stays enabled — clicking queues another run on the GPU line
      startGenPoll();
    }
  } catch (_) {}
})();

// ── Preflight (missing CLIP/VAE before Run) ─────────────────
let _preflightState = null;
let _preflightPendingBody = null;
let _preflightResolve = null;

function showPreflightModal(data) {
  _preflightState = data;
  const modal = $("#preflightModal");
  if (!modal) return Promise.resolve({ proceed: true });
  modal.classList.remove("hidden");
  const sum = $("#preflightSummary");
  if (sum) {
    const parts = data.messages || [];
    sum.textContent =
      parts.join(" ") ||
      (data.ready
        ? "All required files found."
        : "Self-heal could not fix everything. You can download missing files below.");
  }
  // Show download button only when something is downloadable
  const canDl = (data.missing || []).some(
    (m) => m.status === "can_download" || m.download
  );
  const canCopy = (data.missing || []).some((m) => m.status === "can_copy" && m.found_on_disk);
  if ($("#btnPreflightDownload")) {
    $("#btnPreflightDownload").style.display = canDl ? "" : "none";
    $("#btnPreflightDownload").disabled = !canDl;
  }
  if ($("#btnPreflightCopy")) {
    $("#btnPreflightCopy").style.display = canCopy ? "" : "none";
  }
  const ul = $("#preflightList");
  if (ul) {
    const rows = [];
    (data.ok_assets || []).forEach((a) => {
      rows.push(
        `<li class="ok"><span class="tag good">OK</span><b>${escapeHtml(a.display_name || a.role)}</b> · <code>${escapeHtml(a.comfy_name || "")}</code></li>`
      );
    });
    (data.missing || []).forEach((a, i) => {
      const st = a.status || "missing";
      let tagHtml = '<span class="tag bad">MISSING</span>';
      if (st === "can_copy") tagHtml = '<span class="tag warn">ON DISK — can copy</span>';
      else if (st === "can_download") tagHtml = '<span class="tag warn">CAN DOWNLOAD</span>';
      const loc = a.found_on_disk
        ? `<div class="meta">Found: ${escapeHtml(a.found_on_disk)}</div>`
        : "";
      const want = (a.wanted_names || []).slice(0, 2).join(" / ");
      rows.push(
        `<li class="missing" data-idx="${i}">${tagHtml}<b>${escapeHtml(a.display_name || a.role)}</b>` +
          `<div class="meta">Looking for: ${escapeHtml(want)}</div>${loc}</li>`
      );
    });
    ul.innerHTML = rows.join("") || "<li>No profile-specific deps.</li>";
  }
  const keysBox = $("#preflightKeys");
  if (keysBox) {
    const needKey = data.needs_civitai_key || data.needs_hf_token || !(data.keys && data.keys.civitai_set);
    // Show keys panel if downloads may need keys OR civitai not set (user asked to always check)
    if (!data.ready || data.needs_civitai_key || data.needs_hf_token) {
      keysBox.classList.remove("hidden");
    } else {
      keysBox.classList.add("hidden");
    }
    const ks = $("#preflightKeysStatus");
    if (ks && data.keys) {
      ks.textContent =
        `CivitAI: ${data.keys.civitai_set ? "found (" + (data.keys.civitai_source || "?") + ") " + (data.keys.civitai_hint || "") : "NOT FOUND"} · ` +
        `HF: ${data.keys.hf_set ? "found (" + (data.keys.hf_source || "?") + ")" : "not found (ok for public files)"}`;
    }
  }
  const log = $("#preflightLog");
  if (log) log.textContent = "";

  return new Promise((resolve) => {
    _preflightResolve = resolve;
  });
}

function hidePreflightModal(result) {
  const modal = $("#preflightModal");
  if (modal) modal.classList.add("hidden");
  if (_preflightResolve) {
    const r = _preflightResolve;
    _preflightResolve = null;
    r(result);
  }
}

async function runPreflightCheck(profile, checkpoint, selfHeal = true) {
  return api("/api/preflight", {
    method: "POST",
    body: JSON.stringify({
      profile,
      checkpoint,
      self_heal: !!selfHeal,
    }),
  });
}

if ($("#btnPreflightCancel")) {
  $("#btnPreflightCancel").onclick = () => hidePreflightModal({ proceed: false });
}
if ($("#btnPreflightRunAnyway")) {
  $("#btnPreflightRunAnyway").onclick = () => hidePreflightModal({ proceed: true, force: true });
}
if ($("#btnPreflightRecheck")) {
  $("#btnPreflightRecheck").onclick = async () => {
    const log = $("#preflightLog");
    try {
      const profile = currentImageProfile();
      const ckpt = ($("#ckptSelect") && $("#ckptSelect").value) || null;
      if (log) log.textContent = "Re-checking…\n";
      const data = await runPreflightCheck(profile, ckpt);
      await showPreflightModal(data);
      // re-show keeps modal open; replace resolve
      if (data.ready) {
        if (log) log.textContent += "All good.\n";
      }
    } catch (e) {
      if (log) log.textContent += "Error: " + e.message + "\n";
    }
  };
}
if ($("#btnPreflightSaveKeys")) {
  $("#btnPreflightSaveKeys").onclick = async () => {
    const civ = ($("#preflightCivitKey") && $("#preflightCivitKey").value.trim()) || null;
    const hf = ($("#preflightHfToken") && $("#preflightHfToken").value.trim()) || null;
    const st = $("#preflightKeysStatus");
    try {
      const r = await api("/api/downloads/keys", {
        method: "PUT",
        body: JSON.stringify({ civitai_api_key: civ, hf_token: hf }),
      });
      if (st) {
        st.textContent =
          `Saved. CivitAI: ${r.civitai_set ? r.civitai_hint || "set" : "no"} · HF: ${r.hf_set ? r.hf_hint || "set" : "no"}`;
      }
      // clear password fields after save
      if ($("#preflightCivitKey")) $("#preflightCivitKey").value = "";
      if ($("#preflightHfToken")) $("#preflightHfToken").value = "";
    } catch (e) {
      if (st) st.textContent = "Save failed: " + e.message;
    }
  };
}
async function preflightApplyAction(actionFilter) {
  const log = $("#preflightLog");
  const data = _preflightState;
  if (!data || !data.missing || !data.missing.length) {
    if (log) log.textContent = "Nothing to fix.\n";
    return;
  }
  if (log) log.textContent = (actionFilter === "download" ? "Downloading" : "Copying") + "…\n";
  for (const asset of data.missing) {
    let action = null;
    if (actionFilter === "download" && (asset.status === "can_download" || asset.download)) {
      action = "download";
    } else if (actionFilter === "copy" && asset.status === "can_copy" && asset.found_on_disk) {
      action = "copy";
    } else if (actionFilter === "all") {
      action = asset.status === "can_copy" ? "copy" : asset.download ? "download" : null;
    }
    if (!action) continue;
    try {
      if (log) log.textContent += `${action} ${asset.display_name || asset.role}…\n`;
      const r = await api("/api/preflight/fix", {
        method: "POST",
        body: JSON.stringify({ action, asset }),
      });
      if (r.ok) {
        if (log) {
          log.textContent +=
            action === "copy"
              ? `  copied → ${r.dest || "?"}\n`
              : `  download job ${r.job && r.job.id} (${r.job && r.job.status})\n`;
        }
      } else if (r.error === "civitai_key_required" || r.error === "hf_token_required") {
        if (log) log.textContent += `  KEY REQUIRED: ${r.message || r.error}\n`;
        if ($("#preflightKeys")) $("#preflightKeys").classList.remove("hidden");
      } else {
        if (log) log.textContent += `  failed: ${r.error || JSON.stringify(r)}\n`;
      }
    } catch (e) {
      if (log) log.textContent += `  error: ${e.message}\n`;
    }
  }
  try {
    const profile = currentImageProfile();
    const ckpt = ($("#ckptSelect") && $("#ckptSelect").value) || null;
    // After user-triggered download/copy, re-check without another auto-heal loop noise
    const again = await runPreflightCheck(profile, ckpt, actionFilter === "copy");
    _preflightState = again;
    await showPreflightModal(again);
    if (again.ready) {
      if (log) log.textContent += "\nAll required files present. You can close and Run.\n";
    } else if (actionFilter === "download") {
      if (log) {
        log.textContent +=
          "\nDownload queued — wait for it to finish, then Re-check.\n" +
          "Restart Comfy if the file is on disk but still not listed.\n";
      }
    }
  } catch (e) {
    if (log) log.textContent += "Re-check failed: " + e.message + "\n";
  }
}

if ($("#btnPreflightDownload")) {
  $("#btnPreflightDownload").onclick = () => preflightApplyAction("download");
}
if ($("#btnPreflightCopy")) {
  $("#btnPreflightCopy").onclick = () => preflightApplyAction("copy");
}

async function startGenerationWithBody(body, log) {
  // Persist face-redraw toggle/settings so runner picks them up this batch
  try {
    const fr = await saveFaceRedrawSettings();
    log.textContent +=
      "face redraw: " +
      (fr.enabled
        ? `ON · ${fr.detector_name || "?"} · denoise ${fr.denoise}`
        : "OFF") +
      "\n";
  } catch (e) {
    log.textContent += "face redraw save warn: " + e.message + "\n";
  }
  log.textContent += "profile: " + body.image_profile + "\n";
  if (body.checkpoint) log.textContent += "model: " + body.checkpoint + "\n";
  log.textContent +=
    `batch: ${body.jobs_per_round || "?"} jobs × ${body.images_per_job || "?"} images` +
    ` · ${body.width || "?"}×${body.height || "?"} · steps ${body.steps || "?"} · cfg ${body.cfg ?? "?"}\n`;
  if (body.batch_name) log.textContent += "batch name: " + body.batch_name + " → Name_action-01.webp…\n";
  if (body.extra_lora_names && body.extra_lora_names.length) {
    log.textContent += "extra LoRA: " + body.extra_lora_names.join(", ") + "\n";
  }
  try {
    await api("/api/scene-guidance", {
      method: "PUT",
      body: JSON.stringify(sceneGuidancePayload()),
    });
  } catch (_) {}

  body.hold = true; // queue-and-hold: prompts snapshot NOW, line starts on ▶ Run queue
  const r = await api("/api/run-round?background=true", {
    method: "POST",
    body: JSON.stringify(body),
  });
  // Remember which box the run went to — the run-done popup names it.
  try {
    localStorage.setItem("pf_sm_run",
      JSON.stringify({ job: r.job_id || null, inst: body.instance || null }));
  } catch (_) {}
  log.textContent +=
    `QUEUED (held) as ${r.job_id || "?"} · ${r.total_images || "?"} images — ` +
    `prompts snapshotted. Transmute freely, queue more, then hit ▶ Run queue.\n` +
    (r.position > 0 ? `${r.position} job(s) ahead in the line\n` : "");
  if (r.checkpoint) log.textContent += "used: " + r.checkpoint + "\n";
  if (r.progress) applyGenProgress(r.progress);
  // Run stays clickable — hitting it again queues another run
  startGenPoll();
}

/** Queue = pause the line FIRST, wait until it is really paused, THEN add the jobs.
 *
 * The server only pauses AFTER it has added the jobs, so on an unpaused line the first job could start in between.
 * A job that is already rendering is left alone (pause only stops the NEXT one). */
async function pauseLineBeforeQueueing(log) {
  try {
    let st = await api("/api/video/queue/state");
    if (st && st.paused) { log.textContent += "Line already paused.\n"; return; }
    await api("/api/video/queue/pause", {
      method: "POST",
      body: JSON.stringify({ reason: "held - press \u25B6 Run queue to start" }),
    });
    for (let i = 0; i < 10; i++) {          // wait up to ~3 s for the pause to show
      await new Promise((r) => setTimeout(r, 300));
      st = await api("/api/video/queue/state");
      if (st && st.paused) break;
    }
    log.textContent += st && st.paused ? "Line paused, now queueing.\n" : "WARN: the line did not confirm the pause.\n";
  } catch (e) {
    log.textContent += "WARN: could not pause the line first: " + e.message + "\n";
  }
}

$("#btnRun").onclick = async () => {
  await hermesGate();
  const log = $("#genLog");
  log.textContent = "Starting generation (async)…\n";
  genLastLogLen = 0;
  try {
    // Persist any unsaved prompt edits so generation uses them
    try {
      const dirty = $$("#jobsList .job-card.dirty").length;
      if (dirty || jobsCache.length) {
        await saveJobPromptEdits();
        log.textContent += "prompt edits saved\n";
      }
    } catch (e) {
      log.textContent += "prompt save warn: " + e.message + "\n";
    }
    await ensureLoraListReady(log);
    const extraLoraNames = extraLoraNamesForRun();
    let profile = currentImageProfile();
    const ckpt = ($("#ckptSelect") && $("#ckptSelect").value) || null;
    // Auto-correct profile from checkpoint name (Anima model ≠ Illustrious graph)
    const inferred = inferProfileFromModel(ckpt);
    if (inferred && inferred !== profile) {
      log.textContent +=
        `WARN: checkpoint looks like "${inferred}" but UI profile was "${profile}" — using ${inferred}\n`;
      profile = inferred;
      _preferredImageProfile = inferred;
      if ($("#imageProfileSelect")) {
        const opt = [...$("#imageProfileSelect").options].find((o) => o.value === inferred);
        if (opt) $("#imageProfileSelect").value = inferred;
      }
      try {
        await api("/api/generation", {
          method: "PUT",
          body: JSON.stringify({ image_profile: profile, checkpoint: ckpt, persist: true }),
        });
      } catch (_) {}
    }
    const body = {
      instance: instanceForTab("generate"),
      balance: genBalanceOn(),
      // Queue means QUEUE. The button has always said "adds this run to the
      // line WITHOUT starting it", but the flag was never sent, so every
      // press started rendering immediately — and stole the GPU from Qwen
      // while the next prompt was still being written. ▶ Run queue starts it.
      hold: true,
      round: parseInt($("#roundNum").value || "0", 10),
      rounds: parseInt($("#numRounds").value || "1", 10),
      run_id: ($("#runId").dataset.auto === "1" ? "" : ($("#runId").value || "")).trim() || null,
      dry_run: $("#dryRun").checked,
      // Round tabs replace the old checkbox: pre-evolved tabs render frozen;
      // missing tabs fall back to live evolve (backend default).
      evolve_between: true,
      image_profile: profile,
      checkpoint: ckpt,
      batch_name: ($("#batchName") && $("#batchName").value.trim()) || null,
      extra_lora_names: extraLoraNames,
      jobs_per_round: parseInt(($("#jobsPerRound") && $("#jobsPerRound").value) || "10", 10),
      images_per_job: parseInt(($("#imagesPerJob") && $("#imagesPerJob").value) || "4", 10),
      multi_gen: multiGenOn(),
      width: parseInt(($("#genWidth") && $("#genWidth").value) || "1024", 10),
      height: parseInt(($("#genHeight") && $("#genHeight").value) || "1024", 10),
      steps: parseInt(($("#genSteps") && $("#genSteps").value) || "30", 10),
      cfg: parseFloat(($("#genCfg") && $("#genCfg").value) || "4"),
      persist_settings: true,
    };
    if (body.multi_gen && body.images_per_job > 10) {
      body.images_per_job = 10;
      if ($("#imagesPerJob")) $("#imagesPerJob").value = "10";
    }

    // 1) Self-heal first (local only). 2) If still broken → offer download dialog.
    log.textContent += "Self-heal first (local fix only)…\n";
    let pf;
    try {
      pf = await runPreflightCheck(profile, ckpt, true);
    } catch (e) {
      log.textContent += "Preflight error (continuing): " + e.message + "\n";
      pf = { ready: true };
    }
    // Apply healed profile if server corrected it
    if (pf && pf.profile && pf.profile !== profile) {
      log.textContent += `Self-heal profile: ${profile} → ${pf.profile}\n`;
      profile = pf.profile;
      body.image_profile = profile;
      _preferredImageProfile = profile;
      if ($("#imageProfileSelect")) {
        const opt = [...$("#imageProfileSelect").options].find((o) => o.value === profile);
        if (opt) $("#imageProfileSelect").value = profile;
      }
    }
    (pf && pf.heal_log || []).forEach((line) => {
      log.textContent += "  ⚕ " + line + "\n";
    });
    if (pf && pf.ready) {
      log.textContent += pf.self_healed
        ? "Self-heal OK — ready.\n"
        : "Preflight OK.\n";
      (pf.ok_assets || []).forEach((a) => {
        log.textContent += `  ✓ ${a.display_name}: ${a.comfy_name}\n`;
      });
    } else if (pf && !pf.ready && !body.dry_run) {
      log.textContent +=
        "Self-heal done; still missing files — offering download.\n";
      (pf.messages || []).forEach((m) => {
        log.textContent += "  · " + m + "\n";
      });
      const choice = await showPreflightModal(pf);
      if (!choice || !choice.proceed) {
        log.textContent += "Run cancelled (preflight).\n";
        return;
      }
      if (!choice.force) {
        // User may have clicked Download in the modal; re-check without re-downloading
        const again = await runPreflightCheck(profile, ckpt, true);
        (again.heal_log || []).forEach((line) => {
          log.textContent += "  ⚕ " + line + "\n";
        });
        if (!again.ready) {
          log.textContent +=
            "Still not ready — finish downloads / Re-check, or Run anyway.\n";
          return;
        }
        if (again.profile) {
          profile = again.profile;
          body.image_profile = profile;
        }
      } else {
        log.textContent += "Running anyway (forced).\n";
      }
    }

    if (!body.dry_run) await pauseLineBeforeQueueing(log);
    await startGenerationWithBody(body, log);
  } catch (e) {
    log.textContent += "ERROR: " + e.message + "\n";
    // The log sits at the bottom of this tab and the failure banner now lives in the Queue tab, so say it here.
    skToast("Queue failed: " + String(e.message || e).slice(0, 220), "bad");
    const panel = $("#genProgressPanel");
    if (panel) {
      panel.className = "gen-progress failed";
      if ($("#genStatusLabel")) $("#genStatusLabel").textContent = "FAILED";
      if ($("#genFailBanner")) {
        $("#genFailBanner").hidden = false;
        $("#genFailText").textContent = e.message;
      }
    }
    if ($("#btnRun")) $("#btnRun").disabled = false;
    updateGenBatchLabel();
  }
};
async function evolveActiveTab() {
  const log = $("#genLog");
  log.textContent = "Transmuting job cards via LLM (master locked)…\n";
  try {
    // Scene guidance only — never write master as a side effect of evolve
    try {
      await api("/api/scene-guidance", {
        method: "PUT",
        body: JSON.stringify(sceneGuidancePayload()),
      });
      log.textContent += `scene rating=${sceneRating} cats=${[...selectedCatIds].join(",") || "ALL"}\n`;
    } catch (e) {
      log.textContent += "scene guidance save warn: " + e.message + "\n";
    }
    const master = ($("#masterPrompt") && $("#masterPrompt").value) || "";
    const masterNeg = masterNegativeValue();
    const extra = evolveExtraValue();
    const masterSnap = master;
    if (master.trim()) {
      log.textContent +=
        `locked master (${master.trim().length} chars, neg ${masterNeg.length}) → job boxes only\n`;
    } else {
      log.textContent += "no master prompt — classic field transmute only\n";
    }
    if (extra) log.textContent += `extra direction: ${extra}\n`;
    const nJobs = desiredJobsCount();
    log.textContent += `transmuting j01..j${String(nJobs).padStart(2, "0")} (Jobs field)\n`;
    if (activeRound > 0)
      log.textContent += `transmuting round tab ${activeRound + 1} only\n`;
    setMasterEvolveStatus(
      `<strong>Working…</strong> Qwen is writing <strong>${nJobs}</strong> job Positive(s)` +
        (master.trim() ? " from the locked master" : "") +
        ". Job boxes update when this finishes.",
      "evolve-working"
    );
    const t0 = Date.now();
    const r = await api("/api/evolve", {
      method: "POST",
      body: JSON.stringify({
        master_prompt: master || null,
        master_negative: masterNeg || null,
        jobs_count: nJobs,
        extra: extra || "",
        round: activeRound,
      }),
    });
    const sec = ((Date.now() - t0) / 1000).toFixed(1);
    if ($("#masterPrompt") && $("#masterPrompt").value !== masterSnap) {
      $("#masterPrompt").value = masterSnap;
    }
    const ids = (r.job_ids || (r.jobs || []).map((j) => j.id) || []).join(", ");
    log.textContent +=
      `Done. from_master=${!!r.from_master} · master_locked=${r.master_locked !== false} · ` +
      `jobs=${r.jobs_count || (r.jobs || []).length} → ${ids || "?"}\n`;
    await loadJobs({ count: nJobs });
    let filled = 0;
    $$("#jobsList textarea.job-positive").forEach((ta) => {
      if ((ta.value || "").trim().length > 20) filled += 1;
    });
    setMasterEvolveStatus(
      `<strong>Done</strong> in ${sec}s — <strong>${filled}/${nJobs}</strong> job card(s) filled` +
        (activeRound > 0 ? ` (round tab ${activeRound + 1})` : "") +
        ". Master left locked/unchanged.",
      "evolve-done"
    );
  } catch (e) {
    log.textContent += "ERROR: " + e.message + "\n";
    setMasterEvolveStatus(
      `<strong>Failed:</strong> ${escapeHtml(e.message)} — is Qwen/Ollama up?`,
      "evolve-fail"
    );
  }
}

// ── Vision tab (image → prompt) ─────────────────────────────
let _visionDataUrl = null;

function focusVisionTab() {
  const drop = $("#visionDrop");
  if (drop) drop.focus();
  if ($("#visionStatus")) {
    $("#visionStatus").textContent = _visionDataUrl
      ? "Image ready — generate prompt"
      : "Paste (Ctrl+V), drop, or upload an image";
  }
}

function setVisionImageFromDataUrl(dataUrl) {
  _visionDataUrl = dataUrl;
  const img = $("#visionImg");
  const hint = $("#visionDropHint");
  if (img) {
    img.src = dataUrl;
    img.hidden = false;
  }
  if (hint) hint.hidden = true;
  if ($("#visionStatus")) $("#visionStatus").textContent = "Image ready — generate prompt";
}

function clearVisionImage() {
  _visionDataUrl = null;
  const img = $("#visionImg");
  const hint = $("#visionDropHint");
  if (img) {
    img.removeAttribute("src");
    img.hidden = true;
  }
  if (hint) hint.hidden = false;
  if ($("#visionStatus")) $("#visionStatus").textContent = "Paste, drop, or upload an image";
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    if (!file || !String(file.type || "").startsWith("image/")) {
      reject(new Error("Not an image file"));
      return;
    }
    const fr = new FileReader();
    fr.onload = () => resolve(fr.result);
    fr.onerror = () => reject(new Error("Failed to read file"));
    fr.readAsDataURL(file);
  });
}

async function captionVisionImage() {
  const log = $("#visionLog");
  const status = $("#visionStatus");
  const out = $("#visionPromptOut");
  if (!_visionDataUrl) {
    alert("Add an image first (paste, drop, or upload).");
    return;
  }
  if (status) status.textContent = "Running vision LLM…";
  if (log) log.textContent = "Captioning… (starts llama-server if needed)\n";
  const btn = $("#btnVisionCaption");
  if (btn) btn.disabled = true;
  try {
    const r = await api("/api/vision/caption", {
      method: "POST",
      body: JSON.stringify({
        data_url: _visionDataUrl,
        style: ($("#visionStyle") && $("#visionStyle").value) || "sd_tags",
        extra: ($("#visionExtra") && $("#visionExtra").value) || "",
        ensure_server: true,
      }),
    });
    if (out) out.value = r.prompt || "";
    if (status) status.textContent = "Done";
    if (log) {
      log.textContent +=
        `OK · style=${r.style || "?"} · model=${r.model || "?"}\n` +
        `endpoint=${r.endpoint || "?"}\n`;
    }
  } catch (e) {
    if (status) status.textContent = "Failed";
    if (log) log.textContent += "ERROR: " + e.message + "\n";
    alert(e.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function wireVisionTab() {
  const drop = $("#visionDrop");
  const fileInput = $("#visionFile");
  if (!drop) return;

  drop.addEventListener("click", () => {
    if (fileInput) fileInput.click();
  });
  if ($("#btnVisionPick")) {
    $("#btnVisionPick").onclick = (e) => {
      e.preventDefault();
      if (fileInput) fileInput.click();
    };
  }
  if (fileInput) {
    fileInput.onchange = async () => {
      const f = fileInput.files && fileInput.files[0];
      if (!f) return;
      try {
        setVisionImageFromDataUrl(await readFileAsDataUrl(f));
      } catch (err) {
        alert(err.message);
      }
      fileInput.value = "";
    };
  }
  if ($("#btnVisionClear")) $("#btnVisionClear").onclick = () => clearVisionImage();

  ["dragenter", "dragover"].forEach((ev) => {
    drop.addEventListener(ev, (e) => {
      e.preventDefault();
      e.stopPropagation();
      drop.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((ev) => {
    drop.addEventListener(ev, (e) => {
      e.preventDefault();
      e.stopPropagation();
      drop.classList.remove("dragover");
    });
  });
  drop.addEventListener("drop", async (e) => {
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (!f) return;
    try {
      setVisionImageFromDataUrl(await readFileAsDataUrl(f));
    } catch (err) {
      alert(err.message);
    }
  });

  // Paste image while Vision tab is active (or drop zone focused)
  document.addEventListener("paste", async (e) => {
    const tab = $("#tab-vision");
    if (!tab || !tab.classList.contains("active")) return;
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) return;
    for (const it of items) {
      if (it.type && it.type.startsWith("image/")) {
        e.preventDefault();
        const f = it.getAsFile();
        if (!f) return;
        try {
          setVisionImageFromDataUrl(await readFileAsDataUrl(f));
        } catch (err) {
          alert(err.message);
        }
        return;
      }
    }
  });

  if ($("#btnVisionCaption")) $("#btnVisionCaption").onclick = () => captionVisionImage();
  if ($("#btnVisionCopy")) {
    $("#btnVisionCopy").onclick = async () => {
      const t = ($("#visionPromptOut") && $("#visionPromptOut").value) || "";
      if (!t.trim()) return alert("Nothing to copy");
      try {
        await navigator.clipboard.writeText(t);
        if ($("#visionStatus")) $("#visionStatus").textContent = "Copied";
      } catch (_) {
        $("#visionPromptOut").select();
        document.execCommand("copy");
      }
    };
  }
  if ($("#btnVisionToMaster")) {
    $("#btnVisionToMaster").onclick = async () => {
      const t = ($("#visionPromptOut") && $("#visionPromptOut").value) || "";
      if (!t.trim()) return alert("Generate a prompt first");
      if ($("#masterPrompt")) {
        $("#masterPrompt").value = t.trim();
        updateMasterMeta();
        try {
          await saveMasterPrompt();
        } catch (_) {}
      }
      // Jump to Generate
      const btn = document.querySelector('.tabs button[data-tab="generate"]');
      if (btn) btn.click();
      if ($("#visionStatus")) $("#visionStatus").textContent = "Sent to master prompt";
    };
  }
  if ($("#btnVisionToJob")) {
    $("#btnVisionToJob").onclick = async () => {
      const t = ($("#visionPromptOut") && $("#visionPromptOut").value) || "";
      if (!t.trim()) return alert("Generate a prompt first");
      // Ensure at least j01 exists, then set positive
      try {
        await loadJobs({ count: Math.max(1, desiredJobsCount()) });
      } catch (_) {}
      const ta = document.querySelector("#jobsList .job-card textarea.job-positive");
      if (!ta) {
        alert("No job card found — open Generate and set Jobs ≥ 1");
        return;
      }
      ta.value = t.trim();
      const card = ta.closest(".job-card");
      if (card) card.classList.add("dirty");
      try {
        await saveJobPromptEdits();
      } catch (e) {
        alert("Saved locally in UI; persist failed: " + e.message);
      }
      const btn = document.querySelector('.tabs button[data-tab="generate"]');
      if (btn) btn.click();
      if ($("#visionStatus")) $("#visionStatus").textContent = "Sent to job j01 Positive";
    };
  }
}
wireVisionTab();

// Gallery
async function refreshRuns() {
  const data = await api("/api/runs");
  const sel = $("#galleryRun");
  const cur = sel.value;
  sel.innerHTML = `<option value="">All runs</option>` +
    (data.runs || []).map((r) => `<option value="${r.run_id}">${r.run_id}</option>`).join("");
  if (cur) sel.value = cur;
  if (!$("#detailRunId").value && data.runs && data.runs[0]) {
    $("#detailRunId").value = data.runs[0].run_id;
  }
}
async function refreshGallery() {
  await refreshRuns();
  const run_id = $("#galleryRun").value || null;
  const source = $("#gallerySource").value;
  const q = new URLSearchParams();
  if (run_id) q.set("run_id", run_id);
  q.set("source", source);
  const picked = galleryBoxFilter();
  if (picked) q.set("instances", picked);   // empty/omitted = every box
  const data = await api("/api/gallery?" + q.toString());
  const items = data.items || [];
  // A background refresh that found nothing new leaves the grid alone: no
  // rebuild, no flicker, no jump. (It ran every 20 s while the queue was busy.)
  const sig = items.length + "|" + items.map((it) => (it.rel_path || it.path || "") + "@" + (it.v || "")).join("|");
  const showWebp = !!($("#galShowWebp") && $("#galShowWebp").checked);
  if (_galKeepView && sig === _galItemsSig && !showWebp) { _galKeepView = false; return; }
  _galItemsSig = sig;
  galleryItems = items;
  await galLoadWebp();          // no-op unless "Show webp" is ticked
  renderGalleryBoxes(data.boxes || []);
  renderGallery();
}
let _galItemsSig = "";

// ── gallery: which render boxes to show ──────────────────────────────
// "All" ticked = no filter sent. Otherwise each box has its own checkbox.
// The choice is saved, like every other selection.
const _GAL_BOXES_KEY = "pf_gallery_boxes";

function galleryBoxFilter() {
  const all = $("#galBoxAll");
  if (!all || all.checked) return "";
  const on = $$("#galBoxList input[type=checkbox]")
    .filter((c) => c.checked).map((c) => c.dataset.box);
  return on.join(",");
}

function renderGalleryBoxes(boxes) {
  const host = $("#galBoxList");
  if (!host) return;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(_GAL_BOXES_KEY) || "null"); } catch (_) {}
  const allOn = !saved || saved.all !== false;
  if ($("#galBoxAll")) $("#galBoxAll").checked = allOn;
  const sig = boxes.map((b) => b.id).join("|");
  if (host.dataset.sig !== sig) {
    host.dataset.sig = sig;
    host.innerHTML = boxes.map((b) => `
      <label class="chk"><input type="checkbox" data-box="${escapeHtml(b.id)}"
        ${(!saved || (saved.on || []).includes(b.id)) ? "checked" : ""} />
        ${escapeHtml(b.name)}</label>`).join("");
  }
  // Individual ticks are meaningless while All is on — grey them, never hide.
  $$("#galBoxList input[type=checkbox]").forEach((c) => { c.disabled = allOn; });
}

function saveGalleryBoxes() {
  try {
    localStorage.setItem(_GAL_BOXES_KEY, JSON.stringify({
      all: $("#galBoxAll") ? $("#galBoxAll").checked : true,
      on: $$("#galBoxList input[type=checkbox]")
        .filter((c) => c.checked).map((c) => c.dataset.box),
    }));
  } catch (_) {}
}

document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.id === "galBoxAll" || (t.dataset && t.dataset.box)) {
    saveGalleryBoxes();
    if (typeof loadGallery === "function") loadGallery();
  }
});
/** Prefer rel_path for /api/file (always under outputs); fall back to path. */
function fileUrl(it) {
  // Saved-folder stills are served live via a whitelisted endpoint (no copy).
  if (it && it.src_url) return it.src_url;
  const key = it.rel_path || it.path || "";
  // `v` (the file's change stamp, from the server) makes the URL change when the
  // picture does, so the browser may keep each version for good.
  return "/api/file?path=" + encodeURIComponent(key) + (it.v ? "&v=" + encodeURIComponent(String(it.v)) : "");
}

/* ── Background preload of the FULL-size pictures ─────────────────────
 *
 * Thumbnails were cached, but a full picture was only fetched when you clicked
 * it, so every first look meant waiting for the download. Now the gallery quietly
 * downloads the full pictures it is showing (plus one screen ahead), two at a
 * time, into the browser's own cache. Clicking one is then instant. Hovering a
 * tile, or opening the viewer, jumps that picture (and its neighbours) to the
 * front. Settings → Cache on this device has the off switch. */
const _pfPre = { seen: new Set(), queue: [], active: 0, done: 0 };
function preloadOn() {
  try { return localStorage.getItem("pf_cache_preload") !== "0"; } catch (_) { return true; }
}
function pfPreloadUrl(url, urgent) {
  if (!preloadOn() || !url || _pfPre.seen.has(url)) return;
  _pfPre.seen.add(url);
  if (urgent) _pfPre.queue.unshift(url); else _pfPre.queue.push(url);
  pfPreloadPump();
}
function pfPreloadPump() {
  while (_pfPre.active < 1 && _pfPre.queue.length) {      // one at a time: never crowd the server
    const u = _pfPre.queue.shift();
    _pfPre.active++;
    fetch(u, { priority: "low" })
      .then((r) => (r.ok ? r.arrayBuffer() : null))      // reading it is what fills the cache
      .then((b) => { if (b) _pfPre.done++; })
      .catch(() => { _pfPre.seen.delete(u); })           // try again on a later pass
      .finally(() => { _pfPre.active--; setTimeout(pfPreloadPump, 30); });
  }
}
function pfPreloadGallery() {
  if (!preloadOn() || document.hidden || typeof _galleryShown === "undefined") return;
  const grid = document.getElementById("galleryGrid");
  if (!grid) return;
  const n = grid.querySelectorAll(".tile").length;        // what is on the page now
  _galleryShown.slice(0, Math.max(n, 24) + 24).forEach((it) => {
    const p = String(it.rel_path || it.path || "");
    if (/\.(mp4|webm|mkv|mov)$/i.test(p) || /\.pre_face\./i.test(p)) return;
    pfPreloadUrl(fileUrl(it));
  });
}
setInterval(pfPreloadGallery, 3000);
document.addEventListener("mouseover", (ev) => {
  const tile = ev.target && ev.target.closest && ev.target.closest("#galleryGrid .tile");
  if (!tile || !preloadOn() || typeof _galleryShown === "undefined") return;
  const id = tile.dataset.id;
  const it = _galleryShown.find((x) => x.rel_path === id);
  if (it && !/\.(mp4|webm|mkv|mov)$/i.test(id || "")) pfPreloadUrl(fileUrl(it), true);
});

/** Small preview for tiles. The server shrinks each picture once and the
 *  browser keeps it (Cache-Control), so a thumbnail downloads once per device.
 *  Full pictures (lightbox, download) still use /api/file. Off switch lives in
 *  Settings → Cache on this device. */
function thumbsOn() {
  try { return localStorage.getItem("pf_cache_thumbs") !== "0"; } catch (_) { return true; }
}
function thumbUrl(url) {
  const u = String(url || "");
  if (!thumbsOn() || !u.startsWith("/api/file?") || /[?&]download=/.test(u)) return u;
  return "/api/thumb?" + u.slice("/api/file?".length) + "&w=480";
}
(function wireCacheBox() {
  const cb = document.getElementById("cacheThumbsOn");
  const btn = document.getElementById("btnCacheClear");
  const st = document.getElementById("cacheStatus");
  if (!cb || !btn) return;
  const count = () => {
    try { return Object.keys(localStorage).filter((k) => k.startsWith("pf_list:")).length; } catch (_) { return 0; }
  };
  const show = () => { if (st) st.textContent = count() + " saved list(s) on this device"; };
  cb.checked = thumbsOn();
  const fullCb = document.getElementById("cacheFullOn");
  if (fullCb) {
    fullCb.checked = preloadOn();
    fullCb.addEventListener("change", () => {
      try { localStorage.setItem("pf_cache_preload", fullCb.checked ? "1" : "0"); } catch (_) {}
      if (st) st.textContent = fullCb.checked ? "Full pictures will download in the background." : "Background download is off.";
    });
  }
  cb.addEventListener("change", () => {
    try { localStorage.setItem("pf_cache_thumbs", cb.checked ? "1" : "0"); } catch (_) {}
    if (st) st.textContent = "Saved. Reload the page (F5) to apply.";
  });
  btn.addEventListener("click", () => {
    if (typeof clearInstListCache === "function") clearInstListCache();
    show();
  });
  show();
})();

let _galleryShown = []; // post-face-filter view of galleryItems

function _isPreFace(it) {
  const k = String(it.rel_path || it.path || it.filename || "").replace(/\\/g, "/");
  return /\.pre_face\.[a-z0-9]+$/i.test(k);
}

/* ══ Gallery filters ══════════════════════════════════════════════════
 *
 * Every one of these runs in the browser over the pictures already fetched.
 * The server hands back the whole list in one go, so filtering here answers
 * on the keystroke instead of after a round trip, and no endpoint had to
 * change to get it.
 */
const _GAL_FILTER_KEY = "pf_gallery_filters";

function _galMeta(it) { return (it && it.meta) || {}; }

/** The day a picture belongs to, as YYYY-MM-DD.
 *
 * Three sources, best first: the sidecar's own timestamp, the dated output
 * folder the file sits in, and the run stamp baked into the filename. Older
 * files predate the sidecar, so the path fallbacks are not optional. */
function _galItemDate(it) {
  const m = _galMeta(it);
  const iso = String(m.created_at || "");
  if (/^\d{4}-\d{2}-\d{2}/.test(iso)) return iso.slice(0, 10);
  const rel = String(it.rel_path || it.path || "").replace(/\\/g, "/");
  const folder = rel.match(/(?:^|\/)(\d{4}-\d{2}-\d{2})(?:\/|$)/);
  if (folder) return folder[1];
  const stamp = rel.match(/run_(\d{4})(\d{2})(\d{2})_/);
  if (stamp) return `${stamp[1]}-${stamp[2]}-${stamp[3]}`;
  return "";
}

/** Sortable key: the date plus the run's time-of-day when we have one. */
function _galItemStamp(it) {
  const rel = String(it.rel_path || it.path || "").replace(/\\/g, "/");
  // An EDIT is named after the picture it came from ("run_<source time>__edit_
  // <edit time>"), so the run stamp below would file it next to its original,
  // far from where you just made it. Its own time is the part after __edit_,
  // and the day it was made is its folder.
  const ed = rel.match(/__edit_(\d{6})(?:\.|$)/);
  const day = rel.match(/(?:^|\/)(\d{4})-(\d{2})-(\d{2})(?:\/|$)/);
  if (ed && day) {
    // The folder can carry the UTC day (an evening edit is filed under
    // tomorrow), which pins it above everything made since. When the sidecar
    // has the real time, use that, in local time like the run stamps.
    const c = new Date(String(_galMeta(it).created_at || ""));
    if (!isNaN(c)) {
      const z = (n) => String(n).padStart(2, "0");
      return "" + c.getFullYear() + z(c.getMonth() + 1) + z(c.getDate()) + z(c.getHours()) + z(c.getMinutes()) + z(c.getSeconds());
    }
    return day[1] + day[2] + day[3] + ed[1];
  }
  const run = rel.match(/run_(\d{8})_(\d{6})(?:_(\d{3}))?/);
  if (run) {
    // The number in the name is when the job STARTED, and jobs start in the order of the line. So this keeps the
    // pictures in line order, also when a fast box is done long before a slow one. Only a name that is more than an
    // hour older than its picture is an old batch name (made when the batch was queued): there the file's own time
    // counts, unless it is absurdly later (a copied or moved old file must not jump to the top).
    const base = run[1] + run[2] + (run[3] || "");
    const ms = Number(it.v) / 1e6;   // v = file time in nanoseconds
    if (ms > 1e12) {
      const q = new Date(+run[1].slice(0, 4), +run[1].slice(4, 6) - 1, +run[1].slice(6, 8),
                         +run[2].slice(0, 2), +run[2].slice(2, 4), +run[2].slice(4, 6)).getTime();
      const diff = ms - q;
      if (diff > 3600000 && diff < 3 * 86400000) {
        const c = new Date(ms), z = (n) => String(n).padStart(2, "0");
        return "" + c.getFullYear() + z(c.getMonth() + 1) + z(c.getDate()) + z(c.getHours()) + z(c.getMinutes()) + z(c.getSeconds());
      }
    }
    return base;
  }
  const iso = String(_galMeta(it).created_at || "");
  if (iso) {
    if (/(Z|[+-]\d{2}:?\d{2})$/.test(iso)) {
      const c = new Date(iso);
      if (!isNaN(c)) {
        const z = (n) => String(n).padStart(2, "0");
        return "" + c.getFullYear() + z(c.getMonth() + 1) + z(c.getDate()) + z(c.getHours()) + z(c.getMinutes()) + z(c.getSeconds());
      }
    }
    return iso.replace(/\D/g, "").slice(0, 14).padEnd(14, "0");
  }
  const d = _galItemDate(it);
  return d ? d.replace(/-/g, "") + "000000" : "0";
}

/** Everything the search box looks through. Cached — 2600 items re-joined
 *  on every keystroke is the difference between instant and sluggish. */
function _galHay(it) {
  if (it.__hay) return it.__hay;
  const m = _galMeta(it);
  it.__hay = [
    it.display_name, it.filename, it.rel_path, it.bucket, it.run_id,
    m.batch_name, m.checkpoint, m.character_name, m.category, m.worker,
    m.setting, m.action, m.positive, m.negative, m.seed,
  ].filter(Boolean).join(" ").toLowerCase();
  return it.__hay;
}

/** Is this a moving picture?
 *
 *  Extension alone is not enough: LTX writes ANIMATED webp, which looks like a
 *  still by its name. The sidecar records what it really is, so trust that
 *  first and fall back to the name.
 */
function _galIsVideo(it) {
  const m = _galMeta(it);
  if (m.kind === "ltx_i2v_animated_webp") return true;
  if (m.frames && Number(m.frames) > 1) return true;
  const n = String(it.rel_path || it.path || it.filename || "");
  if (/\.(mp4|webm|mkv|mov)$/i.test(n)) return true;
  const posix = n.split("\\").join("/");
  return /_anim\.webp$/i.test(posix) || /(^|\/)ltx(\/|_)/i.test(posix);
}

function _galFilterState() {
  const v = (id) => { const el = $(id); return el ? String(el.value || "").trim() : ""; };
  return {
    q: v("#galSearch").toLowerCase(),
    batch: v("#galBatch"),
    model: v("#galModel"),
    character: v("#galCharacter"),
    category: v("#galCategory"),
    mtype: v("#galType"),
    from: v("#galDateFrom"),
    to: v("#galDateTo"),
    sort: v("#galSort") || "new",
  };
}

/** Search terms: space separated, ALL must match. A leading "-" excludes.
 *  Quoted "two words" stay together. */
function _galParseQuery(q) {
  const want = [], not = [];
  (q.match(/-?"[^"]*"|\S+/g) || []).forEach((raw) => {
    let t = raw, neg = false;
    if (t.startsWith("-")) { neg = true; t = t.slice(1); }
    t = t.replace(/^"|"$/g, "").trim();
    if (!t) return;
    (neg ? not : want).push(t);
  });
  return { want, not };
}

function _galApplyFilters(list) {
  const f = _galFilterState();
  const { want, not } = _galParseQuery(f.q);
  let out = list.filter((it) => {
    const m = _galMeta(it);
    if (f.mtype) {
      const isVid = _galIsVideo(it);
      if (f.mtype === "video" && !isVid) return false;
      if (f.mtype === "still" && isVid) return false;
    }
    if (f.batch && String(m.batch_name || "") !== f.batch) return false;
    if (f.model && String(m.checkpoint || "") !== f.model) return false;
    if (f.character && String(m.character_name || "") !== f.character) return false;
    if (f.category && String(m.category || "").toUpperCase() !== f.category) return false;
    if (f.from || f.to) {
      const d = _galItemDate(it);
      if (!d) return false;                   // undated cannot satisfy a range
      if (f.from && d < f.from) return false;
      if (f.to && d > f.to) return false;
    }
    if (want.length || not.length) {
      const hay = _galHay(it);
      if (!want.every((t) => hay.includes(t))) return false;
      if (not.some((t) => hay.includes(t))) return false;
    }
    return true;
  });
  // Sort on a copy — never reorder galleryItems itself, other panes read it.
  out = out.slice();
  if (f.sort === "name") {
    out.sort((a, b) => _galName(a)
      .localeCompare(_galName(b), undefined, { numeric: true }));
  } else {
    const dir = f.sort === "old" ? 1 : -1;
    out.sort((a, b) => {
      const sa = _galItemStamp(a), sb = _galItemStamp(b);
      if (sa === sb) return 0;
      return sa < sb ? -dir : dir;
    });
  }
  return out;
}

/** Rebuild the dropdown choices from whatever is actually in the gallery.
 *  A value the user already picked is kept even if this refresh has none of
 *  it, so an in-flight filter never silently resets itself. */
function _galBuildFacets() {
  const facets = [
    ["#galBatch", (m) => m.batch_name, "All batches"],
    ["#galModel", (m) => m.checkpoint, "All models"],
    ["#galCharacter", (m) => m.character_name, "All characters"],
  ];
  facets.forEach(([sel, pick, allLabel]) => {
    const el = $(sel);
    if (!el) return;
    const seen = new Set();
    galleryItems.forEach((it) => {
      const v = pick(_galMeta(it));
      if (v) seen.add(String(v));
    });
    const cur = el.value;
    if (cur && !seen.has(cur)) seen.add(cur);
    const vals = [...seen].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
    const sig = vals.join("|");
    if (el.dataset.sig === sig) { el.value = cur; return; }
    el.dataset.sig = sig;
    el.innerHTML = `<option value="">${escapeHtml(allLabel)}</option>` +
      vals.map((v) => {
        // A checkpoint path is long and the tail is the useful half.
        const label = v.length > 44 ? "…" + v.slice(-42) : v;
        return `<option value="${escapeHtml(v)}">${escapeHtml(label)}</option>`;
      }).join("");
    el.value = cur;
  });
}

function _galSaveFilters() {
  try { localStorage.setItem(_GAL_FILTER_KEY, JSON.stringify(_galFilterState())); } catch (_) {}
}

function _galLoadFilters() {
  let s = null;
  try { s = JSON.parse(localStorage.getItem(_GAL_FILTER_KEY) || "null"); } catch (_) {}
  if (!s) return;
  const put = (id, v) => { const el = $(id); if (el && v != null) el.value = v; };
  put("#galSearch", s.q); put("#galBatch", s.batch); put("#galModel", s.model);
  put("#galCharacter", s.character); put("#galCategory", s.category);
  put("#galType", s.mtype);
  put("#galDateFrom", s.from); put("#galDateTo", s.to); put("#galSort", s.sort);
}

/** Outline whichever controls are actually narrowing the list, and say how
 *  many pictures survived. Without this a stale filter reads as "empty". */
function _galPaintFilterState(shownN, totalN) {
  const f = _galFilterState();
  const on = {
    "#galSearch": !!f.q, "#galBatch": !!f.batch, "#galModel": !!f.model,
    "#galCharacter": !!f.character, "#galCategory": !!f.category,
    "#galType": !!f.mtype,
    "#galDateFrom": !!f.from, "#galDateTo": !!f.to,
  };
  Object.entries(on).forEach(([sel, active]) => {
    const el = $(sel);
    if (el) el.classList.toggle("gal-on", active);
  });
  const c = $("#galCount");
  if (c) {
    c.innerHTML = shownN === totalN
      ? `<strong>${totalN}</strong> picture${totalN === 1 ? "" : "s"}`
      : `<strong>${shownN}</strong> of ${totalN} shown`;
  }
}

/** The sticky toolbar sits under the app header, whose height changes when
 *  the held-queue bar comes and goes. Measure it rather than guessing. */
function _galSyncStickyTop() {
  const h = document.querySelector(".app-header-stack");
  const px = h ? Math.round(h.getBoundingClientRect().height) : 0;
  document.documentElement.style.setProperty("--gal-top", px + "px");
}
window.addEventListener("resize", _galSyncStickyTop);
document.addEventListener("DOMContentLoaded", _galSyncStickyTop);
_galSyncStickyTop();
setInterval(_galSyncStickyTop, 2000);   // the header grows/shrinks on its own

// Wire the controls. Typing is debounced; the pickers answer at once.
{
  let t = null;
  const run = (delay) => {
    clearTimeout(t);
    t = setTimeout(() => { _galSaveFilters(); renderGallery(); }, delay);
  };
  ["#galBatch", "#galModel", "#galCharacter", "#galCategory", "#galType",
   "#galDateFrom", "#galDateTo", "#galSort"].forEach((sel) => {
    const el = $(sel);
    if (el) el.addEventListener("change", () => run(0));
  });
  const s = $("#galSearch");
  if (s) s.addEventListener("input", () => run(180));
  const r = $("#btnGalReset");
  if (r) r.onclick = () => {
    ["#galSearch", "#galBatch", "#galModel", "#galCharacter",
     "#galCategory", "#galType", "#galDateFrom", "#galDateTo"].forEach((sel) => {
      const el = $(sel);
      if (el) el.value = "";
    });
    run(0);
  };
  _galLoadFilters();
}

// Windowing state. Declared here, above renderGallery, because that is the
// first thing to read them — see the temporal-dead-zone fixes elsewhere in
// this file for what happens when a module-scope let is used before its line.
const _GAL_PAGE = 150;      // tiles per batch — about two screenfuls
let _galRendered = 0;
let _galSentinel = null;
let _galObserver = null;

/* One clip is SEVERAL files on disk:
 *     <name>_00001_.mp4    the engine's raw output (a scratch copy)
 *     <name>_anim.mp4      the final video
 *     <name>_anim.webp     the animated picture
 * and the webp is listed twice more — once by the gallery's own scan of every
 * .webp, once by the "Show videos" on-disk list. So a single video used to
 * fill FOUR tiles (two mp4, two webp). They share a name up to the suffix,
 * which is how they are recognised as one clip; anything that does not match
 * that pattern is never merged. */
function _galClipKey(it) {
  const name = String(it.filename || it.display_name || it.rel_path || it.path || "")
    .replace(/\\/g, "/").split("/").pop().toLowerCase();
  const m = name.match(/^(.*?)(?:_anim|_\d{5}_)\.(mp4|webm|mkv|mov|webp)$/);
  if (!m) return null;
  // `x_00001_.webp` is a raw engine STILL, not a clip — leave it alone.
  if (m[2] === "webp" && !/_anim\.webp$/.test(name)) return null;
  return m[1];
}

function _galClipRank(it) {
  const name = String(it.filename || it.display_name || it.rel_path || it.path || "").toLowerCase();
  // Best tile to keep: the webp (plays in place), then the final mp4, then the
  // engine's raw copy. On a tie prefer the gallery's own row over the on-disk
  // one — it carries the prompt, rating and character, so the right-click menu
  // and Move-to-character keep working.
  const base = /\.webp$/.test(name) ? 0 : (/_anim\.[a-z0-9]+$/.test(name) ? 2 : 4);
  return base + (it.webp === true ? 1 : 0);
}

function _galDedupeClips(list) {
  const best = new Map();
  list.forEach((it) => {
    const k = _galClipKey(it);
    if (!k) return;
    const cur = best.get(k);
    if (!cur || _galClipRank(it) < _galClipRank(cur)) best.set(k, it);
  });
  return list.filter((it) => {
    const k = _galClipKey(it);
    return !k || best.get(k) === it;
  });
}

function renderGallery() {
  const g = $("#galleryGrid");
  // Face filter: post (default) hides pre_face backups; pre shows only them
  const face = ($("#galleryFace") && $("#galleryFace").value) || "post";
  let shown =
    face === "all"
      ? galleryItems
      : galleryItems.filter((it) => _isPreFace(it) === (face === "pre"));
  // "Show videos" has to mean it. The gallery's own scan lists every .webp
  // under outputs/, and animated ones are among them — so unticking the box
  // only removed the extra on-disk list and the videos stayed. Picking
  // Type = Videos is an explicit ask for them, so that still wins.
  const showVideos = !!($("#galShowWebp") && $("#galShowWebp").checked);
  const askedForVideos = (($("#galType") && $("#galType").value) || "") === "video";
  if (!showVideos && !askedForVideos) shown = shown.filter((it) => !_galIsVideo(it));
  const all = _galDedupeClips(_galWebpItems.length ? _galWebpItems.concat(shown) : shown);
  _galBuildFacets();
  _galleryShown = _galApplyFilters(all);
  _galPaintFilterState(_galleryShown.length, all.length);

  // Start the window again from the top. _galleryShown stays the WHOLE
  // filtered list — Select all, the counter and the lightbox arrows all read
  // it — but only a screenful at a time is ever put in the page.
  // A background refresh must not yank the reader back to the top. It asks
  // to keep the view; a filter change does not, because starting at the top
  // is the right answer there.
  const keep = _galKeepView;
  _galKeepView = false;
  const y = window.scrollY;
  const depth = keep ? Math.max(_GAL_PAGE, _galRendered) : _GAL_PAGE;

  g.innerHTML = "";
  _galRendered = 0;
  // The refresh-until-new watcher counts grid children to spot a new picture.
  // Windowing makes that count stop growing, so publish the real total here
  // and let _countIn read it instead.
  g.dataset.total = String(_galleryShown.length);
  _galRenderMore(depth);
  if (keep) window.scrollTo(0, y);
  // The open viewer follows the grid, or it ends up showing pictures that
  // are no longer there.
  try { _lbResync(); } catch (_) {}
}

/* ── Gallery windowing ───────────────────────────────────────────────
 *
 * Building every tile up front cost about nine seconds at 2300 pictures and
 * locked the page while it worked — and it grew with the library, so it was
 * heading for unusable. Only what you can see gets built; scrolling builds
 * the next batch.
 */

/** The name the Gallery shows: the real file name on disk, without the
 *  extension (for example run_20261118_080331_535_1_1_1). This is the same
 *  name a download gets. Falls back to the old pretty name if no path. */
function _galName(it) {
  const p = String(it.rel_path || it.path || "").replace(/\\/g, "/").split("/").pop();
  const stem = p.replace(/\.[A-Za-z0-9]{2,5}$/, "");
  return stem || String(it.display_name || it.filename || "");
}

function _galTileHtml(it) {
  const sel = selected.has(it.rel_path) ? "selected" : "";
  const src = fileUrl(it);
  // An <img> pointing at an mp4 paints nothing — the tile was a black
  // square. Real video files need a <video> element; webp and stills are
  // images and stay as they were.
  const isVid = /\.(mp4|webm|mkv|mov)$/i.test(String(it.rel_path || it.path || it.filename || ""));
  const media = isVid
    ? `<video src="${src}" preload="metadata" muted loop playsinline
         onmouseover="this.play()" onmouseout="this.pause()"></video>`
    : `<img src="${thumbUrl(src)}" loading="lazy" alt="" onerror="pfImgRetry(this)" />`;
  return `<div class="tile ${sel}${isVid ? " tile-video" : ""}" data-id="${it.rel_path}" data-path="${it.path}" data-run="${it.run_id || ""}">
    ${media}
    <div class="cap">${escapeHtml(_galName(it))}<br/><span>${it.bucket}</span></div>
  </div>`;
}

/** Append the next batch of tiles, if any are left. */
function _galRenderMore(upTo) {
  const g = $("#galleryGrid");
  if (!g) return;
  const want = Math.max(_GAL_PAGE, (upTo || 0) - _galRendered);
  const next = _galleryShown.slice(_galRendered, _galRendered + want);
  if (next.length) {
    g.insertAdjacentHTML("beforeend", next.map(_galTileHtml).join(""));
    _galRendered += next.length;
  }
  _galEnsureSentinel();
  // A tall screen can swallow a whole batch without ever scrolling, which
  // would leave the sentinel visible and the rest unbuilt. Keep going while
  // it is still on screen.
  if (_galRendered < _galleryShown.length && _galSentinel) {
    const r = _galSentinel.getBoundingClientRect();
    if (r.top < window.innerHeight + 200) setTimeout(_galRenderMore, 0);
  }
}

/** A marker after the grid. When it scrolls into view, build more. It lives
 *  OUTSIDE #galleryGrid so rebuilding the grid never destroys it. */
function _galEnsureSentinel() {
  const g = $("#galleryGrid");
  if (!g) return;
  if (!_galSentinel || !_galSentinel.isConnected) {
    _galSentinel = document.createElement("div");
    _galSentinel.id = "galleryMore";
    _galSentinel.style.cssText = "height:1px;width:100%";
    g.insertAdjacentElement("afterend", _galSentinel);
    if (_galObserver) _galObserver.disconnect();
    _galObserver = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) _galRenderMore();
    }, { rootMargin: "600px" });      // build ahead so scrolling never stalls
    _galObserver.observe(_galSentinel);
  }
  const left = _galleryShown.length - _galRendered;
  _galSentinel.style.height = left > 0 ? "40px" : "1px";
}

/** Repaint ONLY the selection outlines.
 *
 * Every click used to call renderGallery(), which rebuilt all 2300 tiles and
 * re-downloaded their images just to move one blue border. This touches the
 * class list and nothing else, and it leaves the scroll position and the
 * built window alone. */
function _galPaintSelection() {
  const g = $("#galleryGrid");
  if (!g) return;
  g.querySelectorAll(".tile").forEach((t) => {
    t.classList.toggle("selected", selected.has(t.dataset.id));
  });
}

// One listener for the whole grid, so tiles added later behave like the
// first batch without re-wiring anything.
{
  const g = $("#galleryGrid");
  if (g) {
    g.addEventListener("click", (ev) => {
      const tile = ev.target.closest(".tile");
      if (tile && g.contains(tile)) onTileClick(ev, tile);
    });
    g.addEventListener("contextmenu", (ev) => {
      const tile = ev.target.closest(".tile");
      if (!tile || !g.contains(tile)) return;
      ev.preventDefault();
      ev.stopPropagation();
      const item = _galleryShown.find((x) => x.rel_path === tile.dataset.id);
      if (item) showImgCtxMenu(ev, item, "gallery");
    });
  }
}

async function deleteGalleryItem(item) {
  const key = item.rel_path || item.path;
  if (!key) return;
  if (
    !(await confirmDelete(
      "Destroy this file? It goes to the Spawning Pool and can be brought back from the Vault.\n\n" + key + "\n\n"
    ))
  )
    return;
  try {
    const r = await api("/api/gallery/delete", {
      method: "POST",
      body: JSON.stringify({ paths: [key] }),
    });
    if (r.errors && r.errors.length) alert(r.errors.join("\n"));
    selected.delete(key);
    galleryDropLocally([key]);   // clear the tiles now, not after a full re-scan
    forgetDeletedEverywhere([key]);
    poolToast("1 picture");
    refreshGallery();
  } catch (e) {
    alert("Delete failed: " + e.message);
  }
}
function onTileClick(ev, tile) {
  const id = tile.dataset.id;
  if (ev.shiftKey && lastClicked != null) {
    const ids = _galleryShown.map((x) => x.rel_path);
    const a = ids.indexOf(lastClicked);
    const b = ids.indexOf(id);
    const [lo, hi] = a < b ? [a, b] : [b, a];
    for (let i = lo; i <= hi; i++) selected.add(ids[i]);
  } else if (ev.ctrlKey || ev.metaKey) {
    if (selected.has(id)) selected.delete(id);
    else selected.add(id);
  } else {
    // plain click toggles: already selected → deselect, else select just it
    if (selected.has(id)) selected.delete(id);
    else {
      selected.clear();
      selected.add(id);
    }
  }
  lastClicked = id;
  _galPaintSelection();
  const item = _galleryShown.find((x) => x.rel_path === id);
  if (item) {
    $("#galleryPreview").classList.remove("hidden");
    $("#previewImg").src = fileUrl(item);
    $("#previewMeta").textContent = JSON.stringify(item.meta || {}, null, 2).slice(0, 2000);
  }
  // Plain click = expand full-size with ‹ › navigation across the visible
  // (face-filtered) grid. Ctrl/Shift clicks stay pure selection.
  if (!ev.ctrlKey && !ev.metaKey && !ev.shiftKey && item) {
    // A video cannot open in the image lightbox — it needs the video one,
    // or clicking a clip showed a broken image.
    if (/\.(mp4|webm|mkv|mov)$/i.test(String(item.rel_path || item.path || item.filename || ""))) {
      openVidLightbox({
        src: fileUrl(item),
        file: item.display_name || item.filename || "",
        size: (item.meta || {}).size,
        fps: (item.meta || {}).fps,
        frames: (item.meta || {}).frames,
      });
      return;
    }
    const items = _galleryShown.map((x) => ({
      url: fileUrl(x),
      cap: _galName(x) || x.rel_path,
      item: x,
    }));
    const idx = _galleryShown.findIndex((x) => x.rel_path === id);
    if (idx >= 0) openImageLightboxNav(items, idx);
  }
}
$("#btnGalleryRefresh").onclick = refreshGallery;
$("#galleryRun").onchange = refreshGallery;
$("#gallerySource").onchange = refreshGallery;
if ($("#galleryFace")) $("#galleryFace").onchange = renderGallery;
$("#btnSelectAll").onclick = () => {
  // Selects every picture the filters are showing, not just the built ones.
  _galleryShown.forEach((i) => selected.add(i.rel_path));
  _galPaintSelection();
};
$("#btnClearSel").onclick = () => {
  selected.clear();
  _galPaintSelection();
};
$("#btnZipSel").onclick = async () => {
  const items = galleryItems.filter((i) => selected.has(i.rel_path));
  if (!items.length) { alert("Select images first"); return; }
  const btn = $("#btnZipSel");
  btn.disabled = true;
  const prev = btn.textContent;
  btn.textContent = `zipping ${items.length}…`;
  try {
    const res = await fetch("/api/gallery/zip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths: items.map((i) => i.rel_path) }),
    });
    if (!res.ok) throw new Error((await res.text()).slice(0, 200));
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = cd.match(/filename="?([^";]+)/);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : "forge_selection.zip";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    skToast(`Zipped ${items.length} file(s)`, "ok");
  } catch (e) {
    skToast("Zip failed: " + e.message, "bad");
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
};
$("#btnSendDetail").onclick = () => {
  detailSelection = galleryItems.filter((i) => selected.has(i.rel_path));
  if (!detailSelection.length) {
    alert("Select images first");
    return;
  }
  if (detailSelection[0].run_id) $("#detailRunId").value = detailSelection[0].run_id;
  renderDetailSelection();
  $$(".tabs button").forEach((b) => b.classList.remove("active"));
  $$(".tab").forEach((t) => t.classList.remove("active"));
  document.querySelector('.tabs button[data-tab="detail"]').classList.add("active");
  $("#tab-detail").classList.add("active");
  loadDetectors();
  refreshTemps();
};
/* ── Prompt pickers on the working tabs ──────────────────────────────
 *
 * The same choice the Word Forge makes, reachable from where the work
 * happens. Switching here is switching there — one active prompt per kind,
 * not a per-tab copy that could silently disagree with the Vault.
 *
 * Editing stays in the Vault on purpose: these are for picking, so a long
 * system prompt cannot be mangled by a stray keystroke mid-render.
 */
async function refreshPromptPickers() {
  const picks = $$(".prompt-picker");
  if (!picks.length) return;
  let d;
  try {
    d = await api("/api/prompts?t=" + Date.now());
  } catch (_) {
    return;            // endpoint arrives with the next restart
  }
  _wfData = d;
  picks.forEach((sel) => {
    const kind = sel.dataset.promptKind;
    const sec = d[kind] || { active: "", presets: [] };
    const sig = sec.presets.map((p) => p.id + ":" + p.name).join("|") + "#" + sec.active;
    if (sel.dataset.sig === sig) return;      // nothing changed — leave it be
    sel.dataset.sig = sig;
    sel.innerHTML = sec.presets
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");
    sel.value = sec.active || "";
  });
}

document.addEventListener("change", async (ev) => {
  const sel = ev.target.closest && ev.target.closest(".prompt-picker");
  if (!sel) return;
  const kind = sel.dataset.promptKind;
  try {
    await api("/api/prompts/active", {
      method: "POST", body: JSON.stringify({ kind, id: sel.value }),
    });
    const name = sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : sel.value;
    skToast(`Prompt style: ${name} — applies to the next generation`, "ok");
    // Every other picker of this kind, and the Vault, must agree at once.
    $$(".prompt-picker").forEach((o) => {
      if (o !== sel && o.dataset.promptKind === kind) { o.value = sel.value; o.dataset.sig = ""; }
    });
    if (typeof loadWordForge === "function" && $("#wfList")) loadWordForge(true);
  } catch (e) {
    skToast("Could not switch prompt: " + e.message, "err");
    refreshPromptPickers();          // put it back to the truth
  }
});

refreshPromptPickers();

/* ══ The Word Forge — named system prompts ═════════════════════════════
 *
 * The instructions handed to the models that WRITE prompts. There used to be
 * one hard-coded file per kind, so everyone got the author's style whether it
 * suited their art or not. These are named, switchable, and editable here.
 *
 * "Active" and "being edited" are deliberately separate: you can read or draft
 * one preset while a different one stays in use, and nothing you type changes
 * what the models get until you save.
 */
var _wfData = { vision: { active: "", presets: [] }, still: { active: "", presets: [] } };
var _wfSel = "";        // the preset open in the editor
var _wfClean = "";      // its text as last saved, for the dirty check

function wfKind() {
  const el = $("#wfKind");
  return el ? el.value : "vision";
}

function wfCurrent() {
  return (_wfData[wfKind()].presets || []).find((p) => p.id === _wfSel) || null;
}

async function loadWordForge(keepSel) {
  let d;
  try {
    d = await api("/api/prompts?t=" + Date.now());
  } catch (e) {
    const s = $("#wfStatus");
    if (s) s.textContent = "could not load prompts: " + e.message;
    return;
  }
  _wfData = d;
  const sec = _wfData[wfKind()] || { active: "", presets: [] };
  if (!keepSel || !sec.presets.some((p) => p.id === _wfSel)) {
    _wfSel = sec.active || (sec.presets[0] || {}).id || "";
  }
  wfRender();
}

function wfRender() {
  const sec = _wfData[wfKind()] || { active: "", presets: [] };

  const act = $("#wfActive");
  if (act) {
    act.innerHTML = sec.presets
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");
    act.value = sec.active || "";
  }

  const list = $("#wfList");
  if (list) {
    list.innerHTML = sec.presets.length
      ? sec.presets.map((p) => {
          const on = p.id === _wfSel ? " selected" : "";
          const live = p.id === sec.active
            ? '<span class="wf-live" title="This is what the model is sent">in use</span>' : "";
          const tag = p.builtin ? '<span class="wf-builtin">built-in</span>' : "";
          return `<div class="wf-row${on}" data-id="${escapeHtml(p.id)}">
            <span class="wf-name">${escapeHtml(p.name)}</span>${live}${tag}</div>`;
        }).join("")
      : '<p class="hint">no prompts — press ＋ New</p>';
    list.querySelectorAll(".wf-row").forEach((r) => {
      r.onclick = () => {
        if (!wfConfirmDiscard()) return;
        _wfSel = r.dataset.id;
        wfRender();
      };
    });
  }

  const cur = wfCurrent();
  const nameEl = $("#wfName"), bodyEl = $("#wfBody");
  if (nameEl) nameEl.value = cur ? cur.name : "";
  if (bodyEl) bodyEl.value = cur ? cur.body : "";
  const prefixEl = $("#wfPrefix");
  if (prefixEl) {
    prefixEl.value = cur ? (cur.prefix || "") : "";
    const lab = $("#wfPrefixLabel");
    if (lab) lab.style.display = wfKind() === "still" ? "" : "none";     // only still styles use an opener
  }
  _wfClean = cur ? cur.body : "";
  wfPaintDirty();

  const st = $("#wfStatus");
  if (st) {
    const a = sec.presets.find((p) => p.id === sec.active);
    st.textContent = a ? `models are being sent “${a.name}”` : "nothing selected";
  }
}

function wfPaintDirty() {
  const bodyEl = $("#wfBody"), d = $("#wfDirty");
  if (!bodyEl || !d) return;
  const cur = wfCurrent();
  const dirty = cur && (bodyEl.value !== _wfClean || ($("#wfName").value || "") !== cur.name
    || ($("#wfPrefix") ? ($("#wfPrefix").value || "") !== (cur.prefix || "") : false));
  d.textContent = dirty ? "unsaved changes" : "";
  d.classList.toggle("wf-dirty", !!dirty);
}

/** Guard against clicking away from an unsaved edit. */
function wfConfirmDiscard() {
  const d = $("#wfDirty");
  if (!d || !d.textContent) return true;
  return window.confirm("Discard your unsaved changes to this prompt?");
}

{
  const on = (sel, fn) => { const el = $(sel); if (el) el.onclick = fn; };

  const kindEl = $("#wfKind");
  if (kindEl) kindEl.onchange = () => { if (wfConfirmDiscard()) loadWordForge(false); };

  const bodyEl = $("#wfBody");
  if (bodyEl) bodyEl.addEventListener("input", wfPaintDirty);
  const nameEl = $("#wfName");
  if (nameEl) nameEl.addEventListener("input", wfPaintDirty);
  const prefixInput = $("#wfPrefix");
  if (prefixInput) prefixInput.addEventListener("input", wfPaintDirty);

  // Switching what is IN USE is separate from what is open in the editor.
  const actEl = $("#wfActive");
  if (actEl) actEl.onchange = async () => {
    try {
      await api("/api/prompts/active", {
        method: "POST", body: JSON.stringify({ kind: wfKind(), id: actEl.value }),
      });
      skToast("Prompt switched — applies to the next generation", "ok");
      await loadWordForge(true);
      refreshPromptPickers();
    } catch (e) { skToast("Could not switch: " + e.message, "err"); }
  };

  on("#btnWfSave", async () => {
    const cur = wfCurrent();
    try {
      await api("/api/prompts/save", {
        method: "POST",
        body: JSON.stringify({
          kind: wfKind(), id: cur ? cur.id : "",
          name: $("#wfName").value, body: $("#wfBody").value,
          prefix: wfKind() === "still" && $("#wfPrefix") ? $("#wfPrefix").value : undefined,
        }),
      });
      skToast("Saved", "ok");
      await loadWordForge(true);
      refreshPromptPickers();          // a rename must show on the tabs
    } catch (e) { skToast("Save failed: " + e.message, "err"); }
  });

  on("#btnWfNew", async () => {
    if (!wfConfirmDiscard()) return;
    const name = await skPrompt("Name for the new prompt", {
      title: "✍ New prompt", okText: "Create", placeholder: "e.g. Photoreal Motion",
    });
    if (!name) return;
    try {
      const row = await api("/api/prompts/save", {
        method: "POST",
        body: JSON.stringify({
          kind: wfKind(), name,
          body: $("#wfBody").value || "Describe what the model should write.",
        }),
      });
      _wfSel = row.id;
      await loadWordForge(true);
      skToast("Created — edit it and press Save", "ok");
    } catch (e) { skToast("Could not create: " + e.message, "err"); }
  });

  on("#btnWfDuplicate", async () => {
    const cur = wfCurrent();
    if (!cur) return;
    try {
      const row = await api("/api/prompts/duplicate", {
        method: "POST", body: JSON.stringify({ kind: wfKind(), id: cur.id }),
      });
      _wfSel = row.id;
      await loadWordForge(true);
      skToast("Duplicated", "ok");
    } catch (e) { skToast("Could not duplicate: " + e.message, "err"); }
  });

  on("#btnWfDelete", async () => {
    const cur = wfCurrent();
    if (!cur) return;
    if (!(await skConfirm(
      `Delete “${cur.name}”?\n\nThe prompt text is gone for good — prompts are not
recycled. Duplicate it first if you might want it back.`,
      { title: "✖ Delete prompt?", okText: "Delete it", cancelText: "Keep it" }))) return;
    try {
      await api("/api/prompts/delete", {
        method: "POST", body: JSON.stringify({ kind: wfKind(), id: cur.id }),
      });
      _wfSel = "";
      await loadWordForge(false);
      refreshPromptPickers();
      skToast("Deleted", "ok");
    } catch (e) { skToast("Could not delete: " + e.message, "err"); }
  });

  on("#btnWfUseIt", async () => {
    const cur = wfCurrent();
    if (!cur) return;
    try {
      await api("/api/prompts/active", {
        method: "POST", body: JSON.stringify({ kind: wfKind(), id: cur.id }),
      });
      skToast(`“${cur.name}” is now in use`, "ok");
      await loadWordForge(true);
      refreshPromptPickers();
    } catch (e) { skToast("Could not switch: " + e.message, "err"); }
  });

  on("#btnWfRevert", () => { wfRender(); });
}

/* ══ The Spawning Pool — the recycle bin ═══════════════════════════════
 *
 * Deleting a picture no longer erases it; it sinks here. This panel is where
 * you fish something back out, or decide it really should go.
 *
 * Selection is kept as a Set of entry ids rather than read off the DOM, so a
 * refresh mid-selection cannot silently change what a Delete-forever click
 * applies to. That distinction is the whole reason this feature exists.
 */
var _poolSel = new Set();
var _poolItems = [];

function _poolFmtSize(n) {
  n = Number(n) || 0;
  if (n > 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
  if (n > 1024) return Math.round(n / 1024) + " KB";
  return n + " B";
}

function _poolWhen(ts) {
  try { return new Date(Number(ts) * 1000).toLocaleString(); } catch (_) { return "?"; }
}

async function loadRecycle() {
  const host = $("#recycleList");
  if (!host) return;
  let d;
  try {
    d = await api("/api/recycle");
  } catch (e) {
    host.innerHTML = `<p class="hint">Could not read the pool: ${escapeHtml(e.message)}</p>`;
    return;
  }
  _poolItems = d.items || [];
  // Drop selections for anything that is no longer there.
  const live = new Set(_poolItems.map((i) => i.id));
  [..._poolSel].forEach((id) => { if (!live.has(id)) _poolSel.delete(id); });

  const s = d.stats || {};
  const days = $("#recycleKeepDays");
  if (days && document.activeElement !== days) days.value = s.keep_days || 7;
  const stat = $("#recycleStats");
  if (stat) {
    stat.textContent = _poolItems.length
      ? `${s.count} waiting · ${_poolFmtSize(s.bytes)}` +
        (s.expiring_soon ? ` · ${s.expiring_soon} dissolve within a day` : "")
      : "the pool is empty";
  }

  host.innerHTML = _poolItems.length
    ? _poolItems.map((it) => {
        const soon = it.days_left <= 1 ? " pool-soon" : "";
        const sel = _poolSel.has(it.id) ? " selected" : "";
        // Where it will go back to, shortened to the useful tail.
        const home = String(it.original_path || "").replace(/\\/g, "/");
        const shortHome = home.split("/outputs/").pop() || home;
        // A thumbnail, because a filename is not enough to know whether you
        // want a thing back. Clips get a <video> so they show a frame rather
        // than a broken image icon.
        const url = "/api/recycle/file?id=" + encodeURIComponent(it.id);
        const isVid = /\.(mp4|webm|mkv|mov)$/i.test(String(it.filename || ""));
        const thumb = isVid
          ? `<video class="pool-thumb" src="${url}" preload="metadata" muted playsinline></video>`
          : `<img class="pool-thumb" src="${url}" loading="lazy" alt="" />`;
        return `<div class="pool-row${sel}${soon}" data-id="${escapeHtml(it.id)}">
          <span class="pool-thumb-wrap" title="Click to enlarge">${thumb}</span>
          <span class="pool-name" title="${escapeHtml(home)}">${escapeHtml(it.filename)}</span>
          <span class="pool-home" title="${escapeHtml(home)}">${escapeHtml(shortHome)}</span>
          <span class="pool-when">${escapeHtml(_poolWhen(it.deleted_at))}</span>
          <span class="pool-left">${it.days_left} day${it.days_left === 1 ? "" : "s"} left</span>
          <span class="pool-size">${_poolFmtSize(it.size)}</span>
        </div>`;
      }).join("")
    : '<p class="hint">Nothing here. Destroyed pictures wait in this pool before they go for good.</p>';

  host.querySelectorAll(".pool-thumb-wrap").forEach((w) => {
    w.onclick = (ev) => {
      ev.stopPropagation();               // enlarging is not selecting
      const row = w.closest(".pool-row");
      const id = row && row.dataset.id;
      const it = _poolItems.find((x) => x.id === id);
      if (!it) return;
      const url = "/api/recycle/file?id=" + encodeURIComponent(it.id);
      if (/\.(mp4|webm|mkv|mov)$/i.test(String(it.filename || ""))) {
        openVidLightbox({ src: url, file: it.filename });
      } else {
        openImageLightbox(url, it.filename);
      }
    };
  });
  host.querySelectorAll(".pool-row").forEach((row) => {
    row.onclick = (ev) => {
      const id = row.dataset.id;
      if (!(ev.ctrlKey || ev.metaKey)) {
        const only = !_poolSel.has(id) || _poolSel.size > 1;
        _poolSel.clear();
        if (only) _poolSel.add(id);
      } else if (_poolSel.has(id)) {
        _poolSel.delete(id);
      } else {
        _poolSel.add(id);
      }
      _poolPaint();
    };
  });
  _poolPaint();
}

function _poolPaint() {
  $$("#recycleList .pool-row").forEach((r) => {
    r.classList.toggle("selected", _poolSel.has(r.dataset.id));
  });
  const h = $("#recycleHint");
  if (h) {
    h.textContent = _poolSel.size
      ? `${_poolSel.size} selected`
      : "Click a row to select it. Ctrl-click to add to the selection.";
  }
}

{
  const on = (sel, fn) => { const b = $(sel); if (b) b.onclick = fn; };

  on("#btnRecycleRefresh", () => loadRecycle());
  on("#btnRecycleSelectAll", () => { _poolItems.forEach((i) => _poolSel.add(i.id)); _poolPaint(); });
  on("#btnRecycleClearSel", () => { _poolSel.clear(); _poolPaint(); });

  on("#btnRecycleRestore", async () => {
    if (!_poolSel.size) { skToast("Pick something to restore", "err"); return; }
    const ids = [..._poolSel];
    try {
      const r = await api("/api/recycle/restore", {
        method: "POST", body: JSON.stringify({ ids }),
      });
      skToast(`Restored ${r.count}`, (r.errors || []).length ? "err" : "ok");
      if ((r.errors || []).length) alert(r.errors.join("\n"));
      _poolSel.clear();
      await loadRecycle();
      if (typeof refreshGallery === "function") refreshGallery();
      if (typeof loadCharacterFolders === "function") loadCharacterFolders();
    } catch (e) {
      skToast("Restore failed: " + e.message, "err");
    }
  });

  on("#btnRecyclePurge", async () => {
    if (!_poolSel.size) { skToast("Pick something to delete", "err"); return; }
    const n = _poolSel.size;
    // This is the one button in the app that really destroys a render, so it
    // names the number and cannot be reached by a stale selection.
    // Deliberately NOT confirmDelete(): that honours "don't warn me again",
    // and a permanent destroy must never be reachable by a stray click on a
    // preference set weeks ago.
    if (!(await skConfirm(
      `Destroy ${n} picture${n === 1 ? "" : "s"} for good?\n\n` +
      "They leave the pool permanently. There is no step after this one.",
      { title: "💀 Destroy for good?", okText: "Destroy them", cancelText: "Keep them" }
    ))) return;
    const ids = [..._poolSel];
    try {
      const r = await api("/api/recycle/purge", { method: "POST", body: JSON.stringify({ ids }) });
      skToast(`Destroyed ${r.count}`, "ok");
      _poolSel.clear();
      await loadRecycle();
    } catch (e) {
      skToast("Delete failed: " + e.message, "err");
    }
  });

  on("#btnRecycleEmpty", async () => {
    if (!_poolItems.length) { skToast("The pool is already empty", "ok"); return; }
    const n = _poolItems.length;
    // Draining destroys EVERY safety net at once, so it takes a deliberate
    // drag rather than a click. Deliberately NOT confirmDelete(): that honours
    // "don't warn me again", and this is the one action that must never be
    // reachable by a stray click on a remembered preference.
    if (!(await skConfirm(
      `Drain the pool? All ${n} picture${n === 1 ? "" : "s"} go for good.\n\n` +
      "This empties the only safety net you have. There is nothing after it.",
      {
        title: "🌀 Drain the Spawning Pool?",
        cancelText: "Leave it be",
        slide: true,
        slideLabel: "slide to drain the pool ⟶",
      }))) return;
    try {
      const r = await api("/api/recycle/empty", { method: "POST", body: "{}" });
      skToast(`Emptied — ${r.count} destroyed`, "ok");
      _poolSel.clear();
      await loadRecycle();
    } catch (e) {
      skToast("Could not empty: " + e.message, "err");
    }
  });

  on("#btnRecycleSaveDays", async () => {
    const el = $("#recycleKeepDays");
    if (!el) return;
    try {
      const r = await api("/api/recycle/keep-days", {
        method: "POST", body: JSON.stringify({ days: parseInt(el.value, 10) }),
      });
      skToast(`Deleted pictures now wait ${r.keep_days} days`, "ok");
      await loadRecycle();
    } catch (e) {
      skToast("Could not save: " + e.message, "err");
    }
  });
}

/* ── LTX direction box ───────────────────────────────────────────────
 *
 * What you want to happen, sent to the vision model alongside its system
 * prompt. The preset decides HOW it writes; this decides WHAT about. The
 * server already accepted a `guidance` field — there was simply nowhere to
 * type one.
 *
 * It persists until you clear it, because a direction is normally a
 * run-long intent rather than a one-off. Clearing is one button, so it never
 * silently steers a batch you thought was unguided.
 */
{
  const g = $("#ltxVisionGuidance");
  if (g) {
    try {
      const saved = localStorage.getItem("pf_ltx_guidance");
      if (saved) g.value = saved;
    } catch (_) {}
    g.addEventListener("input", () => {
      try { localStorage.setItem("pf_ltx_guidance", g.value); } catch (_) {}
    });
  }
  const clr = $("#btnLtxGuidanceClear");
  if (clr) clr.onclick = () => {
    if (g) g.value = "";
    try { localStorage.removeItem("pf_ltx_guidance"); } catch (_) {}
    skToast("Direction cleared", "ok");
  };
}

/* ⬆ Upload into the gallery ──────────────────────────────────────────
 *
 * Bringing outside pictures in used to mean copying files into the right
 * folder by hand and hoping the gallery agreed. The destination is chosen
 * here — unsorted, or a character, existing or new — and a sidecar is written
 * so the date and character filters treat an upload exactly like a render.
 */
function galUploadOpen() {
  const box = $("#galUploadBox");
  if (!box) return;
  const dest = $("#galUploadDest");
  // Rebuild the character list each time it opens — folders change.
  const keepValue = dest.value;
  const names = (_qgCharacterNames || []);
  dest.innerHTML =
    '<option value="">📅 Unsorted — just the date folder</option>' +
    names.map((n) => `<option value="${escapeHtml(n)}">🎭 ${escapeHtml(n)}</option>`).join("") +
    '<option value="__new__">✨ A new character…</option>';
  dest.value = names.includes(keepValue) ? keepValue : "";
  $("#galUploadFiles").value = "";
  $("#galUploadNew").value = "";
  $("#galUploadStatus").textContent = "";
  galUploadPaint();
  box.hidden = false;
}

function galUploadClose() {
  const box = $("#galUploadBox");
  if (box) box.hidden = true;
}

/** Say plainly where the files will land, before anything is sent. */
function galUploadPaint() {
  const dest = $("#galUploadDest");
  const isNew = dest && dest.value === "__new__";
  const wrap = $("#galUploadNewWrap");
  if (wrap) wrap.hidden = !isNew;
  const who = isNew ? ($("#galUploadNew").value || "").trim() : (dest ? dest.value : "");
  const keep = $("#galUploadKeepDate") && $("#galUploadKeepDate").checked;
  const today = new Date().toISOString().slice(0, 10);
  const when = keep ? "<each file's own date>" : today;
  const where = $("#galUploadWhere");
  if (where) {
    where.textContent = who
      ? `→ outputs/${who}/${when}/`
      : `→ outputs/${when}/  (unsorted)`;
  }
}

{
  const on = (sel, fn) => { const el = $(sel); if (el) el.onclick = fn; };
  on("#btnGalUpload", () => {
    // Make sure the character list is current before offering it.
    if (typeof loadCharacterFolders === "function") {
      loadCharacterFolders().then(galUploadOpen, galUploadOpen);
    } else {
      galUploadOpen();
    }
  });
  on("#btnGalUploadCancel", galUploadClose);
  ["#galUploadDest", "#galUploadNew", "#galUploadKeepDate"].forEach((sel) => {
    const el = $(sel);
    if (el) { el.addEventListener("change", galUploadPaint); el.addEventListener("input", galUploadPaint); }
  });

  on("#btnGalUploadGo", async () => {
    const inp = $("#galUploadFiles");
    const files = inp && inp.files ? [...inp.files] : [];
    if (!files.length) { skToast("Pick some files first", "err"); return; }
    const dest = $("#galUploadDest");
    const who = dest.value === "__new__"
      ? ($("#galUploadNew").value || "").trim()
      : dest.value;
    if (dest.value === "__new__" && !who) { skToast("Name the new character", "err"); return; }
    const keep = $("#galUploadKeepDate").checked;

    const btn = $("#btnGalUploadGo");
    const st = $("#galUploadStatus");
    btn.disabled = true;

    // Grouped by day so each file lands in the folder for when it was MADE.
    // One request per day rather than per file — the server takes a day with
    // the batch, not per item.
    const groups = new Map();
    files.forEach((f) => {
      let day = "";
      if (keep && f.lastModified) {
        const d = new Date(f.lastModified);
        if (!isNaN(d)) day = d.toISOString().slice(0, 10);
      }
      if (!groups.has(day)) groups.set(day, []);
      groups.get(day).push(f);
    });

    let saved = 0;
    const problems = [];
    try {
      for (const [day, group] of groups) {
        st.textContent = `uploading ${group.length} file(s)…`;
        const fd = new FormData();
        group.forEach((f) => fd.append("files", f));
        fd.append("character", who);
        fd.append("day", day);
        const r = await fetch("/api/gallery/upload", { method: "POST", body: fd });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || r.statusText);
        saved += j.count || 0;
        (j.skipped || []).forEach((x) => problems.push(x));
        (j.errors || []).forEach((x) => problems.push(x));
      }
      skToast(
        `Uploaded ${saved} file${saved === 1 ? "" : "s"}` +
        (who ? ` into “${who}”` : " into the date folder") +
        (problems.length ? ` · ${problems.length} skipped` : ""),
        problems.length ? "err" : "ok"
      );
      if (problems.length) alert(problems.join("\n"));
      galUploadClose();
      refreshGallery();
      if (typeof loadCharacterFolders === "function") loadCharacterFolders();
    } catch (e) {
      st.textContent = "";
      skToast("Upload failed: " + e.message, "err");
    } finally {
      btn.disabled = false;
    }
  });
}

/* 🎭 Move to character — file the selected pictures under a name.
 *
 * Each picture goes to the folder for the day it was MADE, never today's.
 * Moving is filing, not remaking: a batch spread over three nights goes back
 * to those three nights, so the date filter and the folder tree keep telling
 * the same story. Blank moves them out of any character folder instead.
 *
 * The name box borrows the Quick Conjure suggestion list, so the same
 * case-insensitive snap applies — typing "Tom" when "toM" exists files them
 * into "toM" rather than starting a twin. */
if ($("#btnMoveChar")) {
  $("#btnMoveChar").onclick = async () => {
    if (!selected.size) { skToast("Pick some pictures first", "err"); return; }
    const n = selected.size;
    // Borrow the datalist so the prompt box suggests real folders.
    const inp = $("#delConfirmInput");
    if (inp) inp.setAttribute("list", "qgCharacterList");
    let name;
    try {
      name = await skPrompt(
        `File ${n} picture${n === 1 ? "" : "s"} under which character?\n\n` +
        "Each one moves to the folder for the day it was made, not today.\n" +
        "Leave blank to move them out of any character folder.",
        { title: "🎭 Move to character", okText: "Move", value: "",
          placeholder: "character name — blank = just the date folder" }
      );
    } finally {
      if (inp) inp.removeAttribute("list");
    }
    if (name === null) return;                 // cancelled
    const paths = [...selected];
    const b = $("#btnMoveChar");
    b.disabled = true;
    try {
      const r = await api("/api/gallery/move", {
        method: "POST",
        body: JSON.stringify({ paths, character: String(name).trim() }),
      });
      const where = r.character ? `“${r.character}”` : "the date folders";
      const bits = [`Moved ${r.count} into ${where}`];
      if ((r.skipped || []).length) bits.push(`${r.skipped.length} already there`);
      if ((r.errors || []).length) bits.push(`${r.errors.length} failed`);
      skToast(bits.join(" · "), (r.errors || []).length ? "err" : "ok");
      if ((r.errors || []).length) alert(r.errors.join("\n"));
      selected.clear();
      galleryDropLocally(paths);               // it is not at that path any more
      forgetDeletedEverywhere(paths);
      refreshGallery();
      if (typeof loadCharacterFolders === "function") loadCharacterFolders();
    } catch (e) {
      if (/not found/i.test(e.message)) {
        skToast("Move needs a Forge restart to switch on", "err");
      } else {
        skToast("Move failed: " + e.message, "err");
      }
    } finally {
      b.disabled = false;
    }
  };
}

$("#btnDelete").onclick = async () => {
  if (!selected.size) return alert("Nothing selected");
  if (!(await confirmDelete(`Destroy ${selected.size} image(s)? It goes to the Spawning Pool and can be brought back from the Vault.\n\n`))) return;
  const paths = [...selected];
  const r = await api("/api/gallery/delete", {
    method: "POST",
    body: JSON.stringify({ paths }),
  });
  selected.clear();
  galleryDropLocally(paths);   // clear the tiles now, not after a full re-scan
  forgetDeletedEverywhere(paths);
  refreshGallery();
  if (r.errors && r.errors.length) alert(r.errors.join("\n"));
};

// ── Repair Bay: instruction-based edit (Qwen-Image-Edit 2511) ──────
// Reuses detailSelection, so right-click "Send to Repair Bay" feeds this too.
let _editJobId = null;

async function loadEditDefaults() {
  let d;
  try { d = await api("/api/edit/defaults"); } catch (_) { return; }
  const put = (sel, v) => { const el = $(sel); if (el && !el.value) el.value = v; };
  put("#editSteps", d.steps);
  put("#editCfg", d.cfg);
  put("#editDenoise", d.denoise);
  const hint = $("#editModelHint");
  if (hint) {
    hint.textContent = `model ${d.unet_name} · encoder ${d.clip_name}` +
      (d.lora_name ? ` · ${d.lora_name}` : "");
  }
  const ready = $("#editReady");
  if (ready) {
    ready.textContent = d.ready ? "" : "— model not found on this box";
    ready.style.color = d.ready ? "" : "var(--danger,#e5534b)";
  }
  const btn = $("#btnEditRun");
  if (btn && !d.ready) {
    btn.disabled = true;
    btn.title = "The edit model is not visible to this render box: " +
                (d.missing || []).join(", ");
  }
}

function editStatus(msg) {
  const el = $("#editStatus");
  if (el) el.textContent = msg || "";
}

async function runEdit() {
  // Prefer what was sent to Repair Bay; fall back to whatever is ticked in
  // the gallery, so Edit works without a "send to" round trip.
  let paths = (detailSelection || []).map((i) => i.path).filter(Boolean);
  if (!paths.length && typeof selected !== "undefined" && selected.size) {
    paths = [...selected]
      .map((rel) => (galleryItems.find((x) => x.rel_path === rel) || {}).path)
      .filter(Boolean);
  }
  if (!paths.length) { skToast("Pick image(s) in the gallery first"); return; }
  const instruction = (($("#editInstruction") || {}).value || "").trim();
  if (!instruction) { skToast("Say what to change"); return; }
  const num = (sel) => {
    const v = (($(sel) || {}).value || "").trim();
    const n = Number(v);
    return v !== "" && Number.isFinite(n) ? n : null;
  };
  const body = {
    paths,
    instruction,
    negative: (($("#editNegative") || {}).value || "").trim(),
    seed: num("#editSeed") || 0,
    qty: Math.max(1, Math.min(16, num("#editQty") || 1)),
    steps: num("#editSteps"),
    cfg: num("#editCfg"),
    denoise: num("#editDenoise"),
    instance: instanceForTab("detail") || null,
  };
  const btn = $("#btnEditRun");
  if (btn) btn.disabled = true;
  try {
    const r = await api("/api/edit/run", {
      method: "POST", body: JSON.stringify(body),
    });
    _editJobId = r.job_id || null;
    editStatus(r.position > 0
      ? `Queued (${r.position} ahead) — ${r.count} image(s)`
      : `Editing ${r.count} image(s)…`);
    startGenPoll();
  } catch (e) {
    editStatus("Error: " + e.message);
    skToast("Edit failed: " + e.message, "bad");
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ── Edit results: click one to enlarge it ─────────────────────────────
 * The edited picture is ALREADY saved in the Gallery (it is written straight
 * into outputs/<day>/…). The viewer gives Download and Destroy (to the
 * Spawning Pool). */
let _editResultList = [];

function _editRelPath(absOut) {
  // "C:\…\outputs\2026-10-20\Name\x.webp" -> "2026-10-20/Name/x.webp".
  // A person's own folder (outputs/users/<id>/…) is the gallery root for them.
  const m = String(absOut || "").match(/[\\/]outputs[\\/](.*)$/i);
  let rel = (m ? m[1] : String(absOut || "")).replace(/\\/g, "/");
  rel = rel.replace(/^users\/[^/]+\//, "");
  return rel;
}

function openEditResultViewer(idx) {
  const list = _editResultList || [];
  if (!list.length) return;
  const items = list.map((r) => {
    const rel = _editRelPath(r.out);
    return {
      url: "/api/file?path=" + encodeURIComponent(r.out || ""),
      cap: (r.instruction || "").slice(0, 120) || rel.split("/").pop(),
      item: { rel_path: rel, path: r.out, filename: rel.split("/").pop(),
              display_name: rel.split("/").pop() },
    };
  });
  openImageLightboxNav(items, idx);
}

/** The lightbox destroyed a picture: take its thumbnail out of the Edit strip. */
function editResultDropped(key) {
  _editResultList = (_editResultList || []).filter(
    (r) => _editRelPath(r.out) !== key && r.out !== key);
  const box = $("#editResults");
  if (!box) return;
  box.innerHTML = _editResultList.map((r, i) => {
    const u = "/api/file?path=" + encodeURIComponent(r.out || "");
    return `<img src="${u}" data-i="${i}" class="edit-result" ` +
           `title="Click to enlarge — download or destroy" onerror="pfImgRetry(this)" />`;
  }).join("");
}

if ($("#editResults")) {
  $("#editResults").addEventListener("click", (ev) => {
    const im = ev.target.closest("img.edit-result");
    if (im) openEditResultViewer(Number(im.dataset.i));
  });
}

/** Follow the queued edit job and show its results when it lands. */
function updateEditStatus() {
  if (!_editJobId) return;
  const j = (window.__vidq || []).find((x) => x.id === _editJobId);
  if (!j) return;
  if (j.status === "queued") {
    editStatus("Waiting in the queue…");
  } else if (j.status === "running") {
    editStatus("Editing…");
    const wrap = $("#editPreviewWrap");
    const gimg = $("#genPreviewImg");
    const eimg = $("#editPreviewImg");
    if (wrap && eimg && gimg && gimg.src && !gimg.hidden) {
      eimg.src = gimg.src;
      wrap.style.display = "";
    }
  } else if (j.status === "done") {
    const res = (j.result && j.result.results) || [];
    editStatus(`Done — ${res.length} image(s)` +
      (j.result && j.result.failed ? ` (${j.result.failed} failed)` : ""));
    const box = $("#editResults");
    if (box) {
      _editResultList = res.filter((r) => r && r.out);
      box.innerHTML = _editResultList.map((r, i) => {
        const u = "/api/file?path=" + encodeURIComponent(r.out || "");
        return `<img src="${u}" data-i="${i}" class="edit-result" ` +
               `title="Click to enlarge — download or destroy" ` +
               `onerror="pfImgRetry(this)" />`;
      }).join("");
    }
    const wrap = $("#editPreviewWrap");
    if (wrap) wrap.style.display = "none";
    if (typeof refreshGallery === "function") refreshGallery();
    _editJobId = null;
  } else if (j.status === "error") {
    editStatus("Failed: " + String(j.error || "unknown").slice(0, 90));
    _editJobId = null;
  } else if (j.status === "cancelled") {
    editStatus("Cancelled");
    _editJobId = null;
  }
}

/** How many pictures the edit will run on, and where they came from. */
function editPickedCount() {
  let paths = (detailSelection || []).map((i) => i.path).filter(Boolean);
  if (!paths.length && typeof selected !== "undefined" && selected.size) {
    paths = [...selected]
      .map((rel) => (galleryItems.find((x) => x.rel_path === rel) || {}).path)
      .filter(Boolean);
  }
  const el = $("#editPicked");
  if (el) {
    el.textContent = paths.length
      ? `${paths.length} image(s) picked`
      : "no images picked";
  }
  return paths;
}

if ($("#btnEditUpload")) {
  $("#btnEditUpload").onclick = () => $("#editFileInput") && $("#editFileInput").click();
}
if ($("#editFileInput")) {
  $("#editFileInput").onchange = async (ev) => {
    const files = [...(ev.target.files || [])];
    if (!files.length) return;
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    editStatus(`Uploading ${files.length} file(s)…`);
    try {
      const r = await fetch("/api/edit/upload", { method: "POST", body: fd });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || r.statusText);
      // Uploaded pictures become the Repair Bay picks, same as "send to".
      detailSelection = (data.items || []).map((i) => ({
        path: i.path, rel_path: i.rel_path,
        display_name: i.display_name, filename: i.filename,
      }));
      renderDetailSelection();
      editPickedCount();
      editStatus(`Uploaded ${data.count} image(s) — ready to edit`);
      skToast(`Uploaded ${data.count} image(s)`, "ok");
    } catch (e) {
      editStatus("Upload failed: " + e.message);
      skToast("Upload failed: " + e.message, "bad");
    } finally {
      ev.target.value = "";
    }
  };
}
if ($("#btnEditClear")) {
  $("#btnEditClear").onclick = () => {
    detailSelection = [];
    renderDetailSelection();
    editPickedCount();
    const box = $("#editResults");
    if (box) box.innerHTML = "";
    editStatus("");
  };
}

if ($("#btnEditCancel")) {
  $("#btnEditCancel").onclick = async () => {
    if (!(await skCancelGuard("Stop all edits?", "🛑 Cancel edits?"))) return;
    try {
      const r = await api("/api/edit/cancel-all", { method: "POST" });
      const n = (r.cancelled || []).length + (r.interrupted || []).length;
      skToast(n ? `Cancelled ${n} edit job(s)` : "Nothing to cancel", "ok");
      editStatus(n ? "Cancelled" : "");
      _editJobId = null;
    } catch (e) { skToast("Cancel failed: " + e.message, "bad"); }
  };
}

if ($("#btnEditRun")) $("#btnEditRun").onclick = runEdit;

/** Keep the Repair Bay picks across a refresh (paths only — tiny). */
function saveDetailSelection() {
  try {
    localStorage.setItem("pf_detail_sel", JSON.stringify(detailSelection || []));
  } catch (_) {}
}
(function restoreDetailSelection() {
  try {
    const v = JSON.parse(localStorage.getItem("pf_detail_sel") || "[]");
    if (Array.isArray(v) && v.length) detailSelection = v;
  } catch (_) {}
})();

function renderDetailSelection() {
  saveDetailSelection();
  try { editPickedCount(); } catch (_) {}
  $("#detailSelection").innerHTML = detailSelection
    .map(
      (i) =>
        `<img src="${fileUrl(i)}" title="${i.display_name}" data-path="${i.path}" />`
    )
    .join("");
}

// Detail
async function loadDetectors() {
  detectors = await api("/api/detail/detectors");
  fillDetSelect("detKind1", "detModel1");
  fillDetSelect("detKind2", "detModel2");
  // Align Detailer 1 with Generate → Face redraw (shared detector)
  applyFaceRedrawToDetailTab();
  updateDetailFaceSyncHint();
}
function fillDetSelect(kindId, modelId) {
  const kind = document.getElementById(kindId).value;
  const sel = document.getElementById(modelId);
  const list = detectors[kind] || [];
  const prev = sel.value;
  // "none" lets you use this tab for EDIT only, with no face/part repair.
  sel.innerHTML =
    '<option value="">— none (no repair) —</option>' +
    list.map((d) => `<option value="${d.name}">${d.name}</option>`).join("");
  if (prev !== null && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  }
}
$("#detKind1").onchange = () => {
  fillDetSelect("detKind1", "detModel1");
  applyDetailTabToFaceRedraw(true);
};
$("#detModel1").onchange = () => applyDetailTabToFaceRedraw(true);
$("#detKind2").onchange = () => fillDetSelect("detKind2", "detModel2");
$("#det2on").onchange = (e) => {
  $("#detKind2").disabled = !e.target.checked;
  $("#detModel2").disabled = !e.target.checked;
};
function currentDetailers() {
  // When Face redraw is ON, Detailer 1 is forced to that detector so both UIs match
  const fr = faceRedrawPayload();
  let d;
  if (fr.enabled && fr.detector_name) {
    d = [{ kind: fr.detector_kind || "bbox", name: fr.detector_name }];
    // Keep UI in sync if user drifted
    applyFaceRedrawToDetailTab();
  } else {
    d = [{ kind: $("#detKind1").value, name: $("#detModel1").value }];
  }
  if ($("#det2on").checked && $("#detModel2").value) {
    d.push({ kind: $("#detKind2").value, name: $("#detModel2").value });
  }
  return d.filter((x) => x.name);
}
/** True when Detailer 1 is set to "none" — the tab is edit-only right now. */
function detailersOff() {
  return currentDetailers().length === 0;
}

/** Guard for the repair buttons. Returns false and explains when off. */
function requireDetailer() {
  if (!detailersOff()) return true;
  skToast("Detailer is set to none — pick one, or use the Edit box instead", "bad");
  const log = $("#detailLog");
  if (log) {
    log.textContent =
      "Detailer 1 is 'none', so there is nothing to repair. " +
      "Pick a detailer to repair faces/parts, or use the Edit box instead.";
  }
  return false;
}

function selectedSourcePath() {
  if (detailSelection.length) return detailSelection[0].path;
  const first = [...selected][0];
  const it = galleryItems.find((x) => x.rel_path === first);
  return it ? it.path : null;
}
$("#btnDetect").onclick = async () => {
  if (!requireDetailer()) return;
  const path = selectedSourcePath();
  if (!path) return alert("Select a source image");
  const log = $("#detailLog");
  try {
    const r = await api("/api/detail/detect", {
      method: "POST",
      body: JSON.stringify({ image_path: path, detailers: currentDetailers() }),
    });
    log.textContent = `Detections: ${r.count}\n` + JSON.stringify(r.boxes, null, 2).slice(0, 1500);
  } catch (e) {
    log.textContent = "ERROR: " + e.message;
  }
};
async function runDetail(dry) {
  if (!requireDetailer()) return;
  const path = selectedSourcePath();
  const runId = $("#detailRunId").value;
  if (!path) return alert("Select a source image (Gallery → Send to Repair Bay)");
  if (!runId) return alert("Set run id");
  const log = $("#detailLog");
  log.textContent = "Detail running…\n";
  try {
    const r = await api("/api/detail/run", {
      method: "POST",
      body: JSON.stringify({
        run_id: runId,
        image_path: path,
        detailers: currentDetailers(),
        dry_run: !!dry,
        ...rbOverrides(),
      }),
    });
    log.textContent = `Temp: ${r.temp_id}\nboxes=${(r.boxes || []).length}\n`;
    selectedTempId = r.temp_id;
    refreshTemps();
  } catch (e) {
    log.textContent = "ERROR: " + e.message;
  }
}
$("#btnDetailRun").onclick = () => runDetail(false);
$("#btnDetailDry").onclick = () => runDetail(true);

async function runUpscale() {
  const path = selectedSourcePath();
  const runId = $("#detailRunId").value;
  if (!path) return alert("Select a source image (Gallery → Send to Repair Bay)");
  if (!runId) return alert("Set run id");
  const scale = parseFloat($("#detailUpscaleFactor").value || "2");
  const log = $("#detailLog");
  log.textContent = `Upscaling ${scale}× (ESRGAN via ComfyUI)…\n`;
  const btn = $("#btnDetailUpscale");
  if (btn) btn.disabled = true;
  try {
    const r = await api("/api/detail/upscale", {
      method: "POST",
      body: JSON.stringify({
        run_id: runId, image_path: path, scale,
        model_name: $("#detailUpscaleModel") ? ($("#detailUpscaleModel").value || null) : null,
      }),
    });
    log.textContent += `Done → ${r.out}\n(model: ${r.model})\n`;
    if (typeof refreshTemps === "function") refreshTemps();
  } catch (e) {
    log.textContent += "ERROR: " + e.message + "\n";
  } finally {
    if (btn) btn.disabled = false;
  }
}
{ const _up = $("#btnDetailUpscale"); if (_up) _up.onclick = runUpscale; }

async function refreshTemps() {
  const runId = $("#detailRunId").value;
  if (!runId) return;
  try {
    const data = await api("/api/detail/temps?run_id=" + encodeURIComponent(runId));
    const g = $("#tempGrid");
    g.innerHTML = (data.temps || [])
      .map((t) => {
        const sel = selectedTempId === t.temp_id ? "selected" : "";
        return `<div class="tile ${sel}" data-temp="${t.temp_id}">
          <img src="${fileUrl(t)}" />
          <div class="cap">${t.pretty || t.temp_id}</div>
        </div>`;
      })
      .join("");
    g.querySelectorAll(".tile").forEach((tile) => {
      tile.onclick = () => {
        selectedTempId = tile.dataset.temp;
        refreshTemps();
      };
    });
  } catch (_) {}
}
$("#btnAccept").onclick = async () => {
  if (!selectedTempId) return alert("Select a temp result");
  const r = await api("/api/detail/accept", {
    method: "POST",
    body: JSON.stringify({ run_id: $("#detailRunId").value, temp_id: selectedTempId }),
  });
  let msg = "Accepted → " + r.library_path;
  if (r.replaced_source) msg += "\nOverwrote original: " + r.replaced_source;
  $("#detailLog").textContent = msg;
  selectedTempId = null;
  refreshTemps();
  refreshGallery();
};
$("#btnReject").onclick = async () => {
  if (!selectedTempId) return alert("Select a temp result");
  await api("/api/detail/reject", {
    method: "POST",
    body: JSON.stringify({ run_id: $("#detailRunId").value, temp_id: selectedTempId }),
  });
  selectedTempId = null;
  refreshTemps();
};
$("#btnRerun").onclick = async () => {
  if (!selectedTempId) return alert("Select a temp result");
  const log = $("#detailLog");
  log.textContent = "Re-run…\n";
  try {
    const r = await api("/api/detail/rerun", {
      method: "POST",
      body: JSON.stringify({
        run_id: $("#detailRunId").value,
        temp_id: selectedTempId,
        detailers: currentDetailers(),
      }),
    });
    selectedTempId = r.temp_id;
    log.textContent += "New temp " + r.temp_id;
    refreshTemps();
  } catch (e) {
    log.textContent += e.message;
  }
};

// ── LTX animated WebP ──────────────────────────────────────
// LoRA enable/strength panel — reads + writes config (applies next run, no restart).
async function loadLtxLoraPanel() {
  const el = $("#ltxLoraPanel");
  if (!el) return;
  let lc;
  try {
    lc = await api("/api/ltx/lora-config");
  } catch (e) {
    el.innerHTML = `<span class="hint">LoRA config error: ${escapeHtml(e.message)}</span>`;
    return;
  }
  const rows = [];
  (lc.enhancers || []).forEach((e) => {
    rows.push(
      `<div class="lora-row" data-kind="enh" data-name="${escapeHtml(e.name)}">` +
        `<label class="chk"><input type="checkbox" class="lora-en"${e.enabled ? " checked" : ""}/> <span class="lora-nm">${escapeHtml(e.name)}</span></label>` +
        `<input type="number" class="lora-str" step="0.05" min="0" max="2" value="${e.strength}" title="strength"/>` +
        `</div>`
    );
  });
  const dl = lc.distilled_lora || {};
  rows.push(
    `<div class="lora-row" data-kind="distilled">` +
      `<label class="chk"><input type="checkbox" class="lora-en"${dl.enabled ? " checked" : ""}/> <span class="lora-nm">${escapeHtml(dl.name || "distilled-lora")}</span></label>` +
      `<input type="number" class="lora-str" step="0.05" min="0" max="2" value="${dl.strength}" title="strength"/>` +
      `</div>`
  );
  rows.push(
    `<div class="lora-row" data-kind="db">` +
      `<label class="chk"><input type="checkbox" class="lora-en"${lc.use_lora_db ? " checked" : ""}/> <span class="lora-nm">Auto-pick 1 LoRA from DB</span></label>` +
      `</div>`
  );
  el.innerHTML =
    rows.join("") + `<div class="hint" id="ltxLoraSaveStatus">Changes apply to the next run.</div>`;

  const save = async () => {
    const enhancers = [];
    let distilled = null;
    let use_db = null;
    el.querySelectorAll(".lora-row").forEach((row) => {
      const en = row.querySelector(".lora-en");
      const str = row.querySelector(".lora-str");
      const s = str ? parseFloat(str.value) : undefined;
      if (row.dataset.kind === "enh") {
        enhancers.push({ name: row.dataset.name, enabled: en.checked, strength: s });
      } else if (row.dataset.kind === "distilled") {
        distilled = { enabled: en.checked, strength: s };
      } else if (row.dataset.kind === "db") {
        use_db = en.checked;
      }
    });
    const st = $("#ltxLoraSaveStatus");
    if (st) st.textContent = "Saving…";
    try {
      await api("/api/ltx/lora-config", {
        method: "POST",
        body: JSON.stringify({ enhancers, distilled_lora: distilled, use_lora_db: use_db }),
      });
      if (st) st.textContent = "Saved ✓ — applies to the next run.";
    } catch (e) {
      if (st) st.textContent = "Save error: " + e.message;
    }
  };
  el.querySelectorAll(".lora-en, .lora-str").forEach((c) => c.addEventListener("change", save));
}

async function loadLtxStack() {
  // Saved folders appear as options in the Run dropdown (not dumped below).
  refreshLtxRuns();
  loadLtxLoraPanel();
  const sf = $("#ltxSavedFolders");
  if (sf) sf.innerHTML = "";
  try {
    ltxStackData = await api("/api/ltx/stack");
    const model = ltxStackData.model || {};
    const clip = ltxStackData.dual_clip || {};
    const vae = ltxStackData.vae || {};
    const i2v = ltxStackData.i2v || {};
    const out = ltxStackData.output || {};
    $("#ltxModelInfo").textContent = [
      `UNET GGUF: ${model.comfy_name || model.name || "?"}`,
      `CLIP: ${clip.clip_name1 || "?"} + ${clip.clip_name2 || "?"} (${clip.type || "ltxv"})`,
      `VAE: ${vae.name || "?"}`,
      `I2V: ${i2v.width || 832}×${i2v.height || 480} len=${i2v.length || 97} @ ${i2v.frame_rate || 12}fps`,
      `Out budget: ≤${out.max_duration_sec || 10}s / ≤${out.max_filesize_mb || 10}MB`,
      `max LoRAs: ${ltxStackData.max_total || 3}`,
    ].join("\n");

    const stackEl = $("#ltxStack");
    if (!stackEl) return; // LoRA UI removed — stack is baked always-on
    stackEl.innerHTML = (ltxStackData.stack || [])
      .map((s) => {
        const tag = s.is_base_stack || s.source === "enhancer" ? "enhancer" : s.source || "db";
        return `<div class="ltx-slot">
          <span class="tag ${tag}">${tag}</span>
          <span class="name">${s.name}</span>
          <div class="meta">str=${s.strength} vs=${s.vs} · ${s.comfy_ref || ""}</div>
        </div>`;
      })
      .join("") || "<div class='hint'>No enhancers in config</div>";

    const sel = $("#ltxExtraLora");
    const cur = sel.value;
    const enh = new Set((ltxStackData.stack || []).map((s) => (s.name || "").toLowerCase()));
    // Prefer catalog (installed + Civitai extras); fall back to DB candidates
    const catalog = ltxStackData.catalog || (ltxStackData.candidates || []).map((c) => ({
      name: c.name,
      installed: true,
      selectable: true,
      source: "installed",
    }));
    const selectable = catalog.filter(
      (c) => c.selectable && !enh.has((c.name || "").toLowerCase())
    );
    const downloadOnly = catalog.filter(
      (c) => !c.selectable && !c.installed && !enh.has((c.name || "").toLowerCase())
    );
    sel.innerHTML =
      `<option value="">— none (enhancers only: ${Math.min(2, (ltxStackData.stack || []).length)}/${ltxStackData.max_total || 3}) —</option>` +
      selectable
        .map((c) => {
          const mark = c.source === "installed" || c.installed ? "✓ " : "";
          return `<option value="${escapeHtml(c.name)}">${mark}${escapeHtml(c.name)}</option>`;
        })
        .join("") +
      (downloadOnly.length
        ? `<optgroup label="— not installed (download first) —">` +
          downloadOnly
            .slice(0, 60)
            .map((c) => {
              const label = c.model_name
                ? `${c.name} · ${c.creator || "?"} ★${c.thumbs_up || 0}`
                : c.name;
              // disabled: not runnable until file is on disk / scanned into DB
              return `<option value="" disabled>⬇ ${escapeHtml(label)}</option>`;
            })
            .join("") +
          `</optgroup>`
        : "");
    if (cur) sel.value = cur;

    // Essential + popular download links panel
    const linksEl = $("#ltxLoraLinks");
    if (linksEl) {
      const ess = ltxStackData.essential || [];
      const top = (ltxStackData.catalog || [])
        .filter((c) => c.url)
        .slice(0, 12);
      const essHtml = ess
        .map((e) => {
          const req = e.required || e.essential ? " [essential]" : "";
          const href = e.url || e.page || "#";
          return `<li><a href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(e.filename || e.name || e.id)}</a>${req}${
            e.page && e.page !== href
              ? ` · <a href="${escapeHtml(e.page)}" target="_blank" rel="noopener">page</a>`
              : ""
          }</li>`;
        })
        .join("");
      const catHtml = top
        .map((c) => {
          const st = c.installed ? "✓" : "⬇";
          return `<li>${st} <a href="${escapeHtml(c.url)}" target="_blank" rel="noopener">${escapeHtml(c.filename || c.name)}</a>${
            c.page ? ` · <a href="${escapeHtml(c.page)}" target="_blank" rel="noopener">page</a>` : ""
          }</li>`;
        })
        .join("");
      linksEl.innerHTML =
        `<div class="hint">LTX LoRA downloads → <code>models/loras/LTX-2.3/</code>` +
        (ltxStackData.manifest_fetched_at
          ? ` · catalog ${escapeHtml(ltxStackData.manifest_fetched_at)}`
          : "") +
        (ltxStackData.manifest_source
          ? ` · <a href="${escapeHtml(ltxStackData.manifest_source)}" target="_blank" rel="noopener">Civitai search</a>`
          : "") +
        `</div>` +
        (essHtml ? `<div class="ltx-links-block"><strong>Essential</strong><ul>${essHtml}</ul></div>` : "") +
        (catHtml ? `<div class="ltx-links-block"><strong>Catalog (top)</strong><ul>${catHtml}</ul></div>` : "");
    }
  } catch (e) {
    $("#ltxModelInfo").textContent = "ERROR: " + e.message;
  }
}

async function refreshLtxRuns() {
  const sel = $("#ltxSourceRun");
  if (!sel) return;
  const cur = sel.value;
  let runsHtml = "";
  let foldersHtml = "";
  try {
    const data = await api("/api/runs");
    runsHtml = (data.runs || [])
      .map((r) => `<option value="${escapeHtml(r.run_id)}">${escapeHtml(r.run_id)}</option>`)
      .join("");
  } catch (_) {}
  try {
    const fd = await api("/api/ltx/folders");
    foldersHtml = (fd.folders || [])
      .map((f) => {
        const p = f.path || f;
        const base = String(p).split(/[\\/]/).filter(Boolean).pop() || p;
        const miss = f.exists === false ? " (missing)" : "";
        // Subfolders are chosen via checkboxes (rendered below when selected),
        // not as dropdown options — the dropdown only picks the folder itself.
        return `<option value="folder:${escapeHtml(p)}">📁 ${escapeHtml(base)}${miss}</option>`;
      })
      .join("");
  } catch (_) {}
  sel.innerHTML =
    `<option value="">All runs</option>` +
    (foldersHtml ? `<optgroup label="Saved folders">${foldersHtml}</optgroup>` : "") +
    (runsHtml ? `<optgroup label="Runs">${runsHtml}</optgroup>` : "");
  if (cur) sel.value = cur;
}

// Re-order the subfolder list in place per the current sort mode.
function sortLtxSubfolders() {
  const mt = (s) => (typeof s.mtime === "number" ? s.mtime : 0);
  if (ltxSubSort === "oldest") {
    ltxSubfolders.sort((a, b) => mt(a) - mt(b));
  } else if (ltxSubSort === "name") {
    ltxSubfolders.sort((a, b) =>
      String(a.rel).localeCompare(String(b.rel), undefined, { numeric: true })
    );
  } else {
    // newest
    ltxSubfolders.sort((a, b) => mt(b) - mt(a));
  }
}

// Checkbox list of subfolders for the active saved folder. Master checkbox
// (📁 name) = select/deselect all; individual boxes enable multiple at once.
function renderLtxFolderTree() {
  const el = $("#ltxSavedFolders");
  if (!el) return;
  if (!ltxFolderPath) {
    el.innerHTML = "";
    return;
  }
  const base = String(ltxFolderPath).split(/[\\/]/).filter(Boolean).pop() || ltxFolderPath;
  sortLtxSubfolders();
  const sortLabel =
    ltxSubSort === "newest" ? "Newest" : ltxSubSort === "oldest" ? "Oldest" : "A–Z";
  const rows = ltxSubfolders
    .map((s) => {
      const rel = s.rel;
      const checked = ltxFolderAll || ltxSelectedSubs.has(rel);
      return `<label class="ltx-subrow"><input type="checkbox" class="ltx-sub" data-rel="${escapeHtml(rel)}"${checked ? " checked" : ""}/> <span class="nm">↳ ${escapeHtml(rel)}</span> <span class="c">${s.count}</span></label>`;
    })
    .join("");
  el.innerHTML =
    `<div class="ltx-subtree">` +
    `<div class="ltx-subrow master">` +
    `<input type="checkbox" id="ltxSubAll"${ltxFolderAll ? " checked" : ""}/> <span class="nm">📁 ${escapeHtml(base)} (all)</span>` +
    `<button type="button" id="ltxSubSortBtn" class="ltx-sort-btn" title="Toggle subfolder order">Sort: ${sortLabel} ⇅</button>` +
    `</div>` +
    rows +
    `</div>`;
  const sortBtn = $("#ltxSubSortBtn");
  if (sortBtn) {
    sortBtn.onclick = (ev) => {
      ev.preventDefault();
      ltxSubSort =
        ltxSubSort === "newest" ? "oldest" : ltxSubSort === "oldest" ? "name" : "newest";
      renderLtxFolderTree();
    };
  }
  const master = $("#ltxSubAll");
  if (master) {
    master.onchange = () => {
      ltxFolderAll = master.checked;
      ltxSelectedSubs = master.checked ? new Set() : new Set(); // all vs none
      renderLtxFolderTree();
      loadLtxFolderImages();
    };
  }
  el.querySelectorAll(".ltx-sub").forEach((cb) => {
    cb.onchange = () => {
      const sel = new Set();
      el.querySelectorAll(".ltx-sub").forEach((c) => {
        if (c.checked) sel.add(c.dataset.rel);
      });
      // All individually checked → treat as "all"; otherwise explicit subset.
      ltxFolderAll = ltxSubfolders.length > 0 && sel.size === ltxSubfolders.length;
      ltxSelectedSubs = ltxFolderAll ? new Set() : sel;
      renderLtxFolderTree();
      loadLtxFolderImages();
    };
  });
}

async function loadLtxFolderImages() {
  ltxGroups = null;
  if (!ltxFolderPath) return;
  // Not "all" and nothing checked → show nothing (don't fall back to all).
  if (!ltxFolderAll && ltxSelectedSubs.size === 0) {
    ltxStills = [];
    renderLtxSources();
    return;
  }
  const params = new URLSearchParams();
  params.set("path", ltxFolderPath);
  if (!ltxFolderAll) {
    [...ltxSelectedSubs].forEach((s) => params.append("sub", s));
  }
  try {
    const data = await api("/api/ltx/folder-images?" + params.toString());
    ltxStills = data.items || [];
  } catch (e) {
    ltxStills = [];
  }
  renderLtxSources();
}

async function loadLtxStills() {
  await refreshLtxRuns();
  const val = $("#ltxSourceRun").value || "";
  // Saved-folder source: show a subfolder checkbox list; default = whole folder.
  if (val.startsWith("folder:")) {
    ltxGroups = null;
    ltxFolderPath = val.slice(7);
    ltxFolderAll = true;
    ltxSelectedSubs = new Set();
    try {
      const fd = await api("/api/ltx/folders");
      const f = (fd.folders || []).find((x) => (x.path || x) === ltxFolderPath);
      ltxSubfolders = (f && f.subfolders) || [];
    } catch (e) {
      ltxSubfolders = [];
    }
    renderLtxFolderTree();
    await loadLtxFolderImages();
    return;
  }
  // Runs / gallery: flat view — clear any folder checkbox tree.
  ltxFolderPath = null;
  ltxSubfolders = [];
  if ($("#ltxSavedFolders")) $("#ltxSavedFolders").innerHTML = "";
  ltxGroups = null;
  const run_id = val || null;
  const q = new URLSearchParams();
  if (run_id) q.set("run_id", run_id);
  q.set("source", "all");
  const data = await api("/api/gallery?" + q.toString());
  // Prefer stills: exclude already-animated ltx outputs (meta.kind or path /ltx/)
  ltxStills = (data.items || []).filter((it) => {
    const meta = it.meta || {};
    if (meta.kind === "ltx_i2v_animated_webp") return false;
    const rel = (it.rel_path || "").replace(/\\/g, "/");
    if (rel.includes("/ltx/")) return false;
    if ((it.filename || "").includes("_anim")) return false;
    return true;
  });
  renderLtxSources();
}

function ltxTileHtml(it) {
  const id = it.path;
  const sel = ltxSelected.has(id) ? "selected" : "";
  const src = fileUrl(it);
  const bucket = it.bucket || (it.external ? "import" : "");
  const sub = it.run_id || it.source_original || "";
  const tag = it.external || bucket === "import" ? " · external" : "";
  return `<div class="tile ${sel}" data-path="${escapeHtml(it.path)}">
    <img src="${src}" loading="lazy" alt="" onerror="pfImgRetry(this)" />
    <div class="cap">${escapeHtml(it.display_name || it.filename || "")}<br/><span>${escapeHtml(bucket)}${tag}${sub ? " · " + escapeHtml(String(sub).slice(-40)) : ""}</span></div>
  </div>`;
}

/** Drop one still from the LTX source list (right-click > Remove).
 *  Only removes it from THIS list — the file on disk is untouched. */
function removeLtxStill(path) {
  const before = ltxStills.length;
  ltxStills = ltxStills.filter((x) => x.path !== path);
  ltxSelected.delete(path);
  if (ltxLastClicked === path) ltxLastClicked = null;
  renderLtxSources();
  const status = $("#ltxImportStatus");
  if (status && ltxStills.length !== before) {
    status.textContent = `Removed 1. ${ltxStills.length} image(s) left, ${ltxSelected.size} selected.`;
  }
}

/** Small right-click menu for an LTX source tile. */
function showLtxTileMenu(ev, path) {
  document.querySelectorAll(".ltx-tile-menu").forEach((n) => n.remove());
  const m = document.createElement("div");
  m.className = "img-ctx-menu ltx-tile-menu";
  m.style.cssText = "position:fixed;z-index:9600";
  m.innerHTML =
    '<button type="button" data-a="rm">Remove from list</button>' +
    '<button type="button" data-a="rmothers">Remove all others</button>' +
    '<button type="button" data-a="clear">Clear the whole list</button>';
  document.body.appendChild(m);
  const pad = 8;
  m.style.left = Math.max(pad, Math.min(ev.clientX, window.innerWidth - m.offsetWidth - pad)) + "px";
  m.style.top = Math.max(pad, Math.min(ev.clientY, window.innerHeight - m.offsetHeight - pad)) + "px";
  const close = () => m.remove();
  m.addEventListener("click", (e) => {
    e.stopPropagation();
    const a = (e.target.closest("button[data-a]") || {}).dataset;
    if (!a) return;
    if (a.a === "rm") removeLtxStill(path);
    else if (a.a === "rmothers") {
      ltxStills = ltxStills.filter((x) => x.path === path);
      ltxSelected.clear(); ltxSelected.add(path);
      renderLtxSources();
    } else if (a.a === "clear") {
      ltxStills = []; ltxSelected.clear(); ltxLastClicked = null;
      renderLtxSources();
    }
    close();
  });
  setTimeout(() => document.addEventListener("click", close, { once: true }), 0);
}

function wireLtxTileClicks(container) {
  container.querySelectorAll(".tile").forEach((tile) => {
    tile.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      showLtxTileMenu(ev, tile.dataset.path);
    });
    tile.addEventListener("click", (ev) => {
      const id = tile.dataset.path;
      if (ev.shiftKey && ltxLastClicked != null) {
        const ids = ltxStills.map((x) => x.path);
        const a = ids.indexOf(ltxLastClicked);
        const b = ids.indexOf(id);
        const [lo, hi] = a < b ? [a, b] : [b, a];
        for (let i = lo; i <= hi; i++) ltxSelected.add(ids[i]);
      } else if (ev.ctrlKey || ev.metaKey) {
        if (ltxSelected.has(id)) ltxSelected.delete(id);
        else ltxSelected.add(id);
      } else {
        ltxSelected.clear();
        ltxSelected.add(id);
      }
      ltxLastClicked = id;
      renderLtxSources();
      // Show vision prompt for primary selection
      const primary = [...ltxSelected][0];
      if (primary && ltxVisionByPath[primary] && $("#ltxVisionPrompt")) {
        $("#ltxVisionPrompt").value = ltxVisionByPath[primary];
      } else if (primary && $("#ltxVisionPrompt") && !$("#ltxVisionPrompt").value) {
        // auto-fetch once when selecting
        refreshLtxVisionPrompt(false);
      }
    });
  });
}

function renderLtxSources() {
  const g = $("#ltxSourceGrid");
  // Grouped (collapsible subfolder) view — used for saved-folder sources.
  if (ltxGroups && ltxGroups.length) {
    g.innerHTML = ltxGroups
      .map((grp) => {
        const name = grp.subfolder || "(root)";
        const collapsed = ltxCollapsedGroups.has(name);
        const paths = grp.images.map((i) => i.path);
        const allSel = paths.length > 0 && paths.every((p) => ltxSelected.has(p));
        const tiles = grp.images.map(ltxTileHtml).join("");
        return `<div class="ltx-group${collapsed ? " collapsed" : ""}" data-group="${escapeHtml(name)}">
          <div class="ltx-group-head">
            <span class="tw">${collapsed ? "▶" : "▼"}</span>
            <input type="checkbox" class="grp-chk"${allSel ? " checked" : ""} title="Select/deselect all in this subfolder" />
            <span class="gname">${escapeHtml(name)}</span>
            <span class="gcount">${grp.count}</span>
          </div>
          <div class="grid ltx-group-grid"${collapsed ? ' style="display:none"' : ""}>${tiles}</div>
        </div>`;
      })
      .join("");
    // Toggle collapse when the header (not the checkbox) is clicked.
    g.querySelectorAll(".ltx-group-head").forEach((h) => {
      h.addEventListener("click", (ev) => {
        if (ev.target.classList.contains("grp-chk")) return;
        const name = h.parentElement.dataset.group;
        if (ltxCollapsedGroups.has(name)) ltxCollapsedGroups.delete(name);
        else ltxCollapsedGroups.add(name);
        renderLtxSources();
      });
    });
    // Subfolder checkbox → select/deselect every image in that group.
    g.querySelectorAll(".grp-chk").forEach((cb) => {
      cb.addEventListener("click", (ev) => ev.stopPropagation());
      cb.addEventListener("change", () => {
        const name = cb.closest(".ltx-group").dataset.group;
        const grp = ltxGroups.find((x) => (x.subfolder || "(root)") === name);
        if (!grp) return;
        grp.images.forEach((i) => {
          if (cb.checked) ltxSelected.add(i.path);
          else ltxSelected.delete(i.path);
        });
        renderLtxSources();
      });
    });
    wireLtxTileClicks(g);
    return;
  }
  // Flat grid — runs / gallery sources.
  g.innerHTML = ltxStills.map(ltxTileHtml).join("");
  wireLtxTileClicks(g);
}

/** Merge imported / external stills into the LTX source grid (dedupe by path). */
function mergeLtxStills(items, { selectNew = true, replace = false } = {}) {
  if (!items || !items.length) return;
  if (replace) {
    ltxStills = [];
    ltxSelected.clear();
  }
  const byPath = new Map(ltxStills.map((x) => [x.path, x]));
  const added = [];
  items.forEach((it) => {
    if (!it || !it.path) return;
    byPath.set(it.path, it);
    added.push(it.path);
  });
  ltxStills = [...byPath.values()];
  if (selectNew) {
    added.forEach((p) => ltxSelected.add(p));
  }
  renderLtxSources();
  const status = $("#ltxImportStatus");
  if (status) {
    status.textContent = `Loaded ${items.length} image(s). Selected: ${ltxSelected.size}.`;
  }
}

async function uploadLtxFiles(fileList) {
  const status = $("#ltxImportStatus");
  const files = [...(fileList || [])].filter((f) => f && f.size > 0);
  if (!files.length) {
    alert("No image files selected");
    return;
  }
  if (status) status.textContent = `Uploading ${files.length} file(s)…`;
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f, f.webkitRelativePath || f.name));
  try {
    const res = await fetch("/api/ltx/import-upload", { method: "POST", body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.message || res.statusText);
    mergeLtxStills(data.items || [], { selectNew: true });
    if (status) {
      status.textContent =
        `Imported ${data.count || 0} image(s)` +
        (data.import_dir ? ` → ${data.import_dir}` : "");
    }
    // prime vision prompt for first new selection
    if (ltxSelected.size) refreshLtxVisionPrompt(false);
  } catch (e) {
    if (status) status.textContent = "Import ERROR: " + e.message;
    alert("Import failed: " + e.message);
  }
}

async function importLtxLocalPath(path) {
  const status = $("#ltxImportStatus");
  const p = (path || "").trim().replace(/^["']|["']$/g, "");
  if (!p) return;
  if (status) status.textContent = `Importing from path…`;
  try {
    const data = await api("/api/ltx/import-local", {
      method: "POST",
      body: JSON.stringify({ path: p, recursive: true, stage_copy: true }),
    });
    mergeLtxStills(data.items || [], { selectNew: true });
    if (status) {
      let msg = `Imported ${data.count || 0} from ${data.source_path || p}`;
      if (data.truncated) msg += " (capped at 200)";
      status.textContent = msg;
    }
    if (ltxSelected.size) refreshLtxVisionPrompt(false);
  } catch (e) {
    if (status) status.textContent = "Path import ERROR: " + e.message;
    alert("Path import failed: " + e.message);
  }
}

// ── Permanent LTX source folders (persisted in config) ──────────────────────
function renderLtxSavedFolders(folders) {
  const el = $("#ltxSavedFolders");
  if (!el) return;
  const list = folders || [];
  if (!list.length) {
    el.innerHTML = "<span class='hint'>No saved folders. Use “Add folder…” to keep a directory permanently.</span>";
    return;
  }
  el.innerHTML = list
    .map((f) => {
      const p = f.path || f;
      const missing = f.exists === false ? " · missing" : "";
      const safe = p.replace(/"/g, "&quot;");
      return `<span class="ltx-folder-chip${f.exists === false ? " missing" : ""}">
        <span class="fp" title="${safe}">${p}${missing}</span>
        <button type="button" class="rm" data-path="${safe}" title="Remove folder">✕</button>
      </span>`;
    })
    .join("");
  el.querySelectorAll(".rm").forEach((b) => {
    b.addEventListener("click", () => removeLtxFolder(b.dataset.path));
  });
}

async function loadLtxSavedFolders() {
  // Folders are surfaced in the Run dropdown (refreshLtxRuns); this just
  // returns the raw list (used by the Remove picker).
  try {
    return await api("/api/ltx/folders");
  } catch (e) {
    return null;
  }
}

async function addLtxFolder() {
  const status = $("#ltxImportStatus");
  let path = "";
  // Prefer the OS-native folder chooser on the PF host (works on any OS).
  try {
    if (status) status.textContent = "Opening folder chooser on the PF host…";
    const pick = await api("/api/ltx/folders/pick", { method: "POST" });
    path = (pick && pick.path) || "";
    if (!path) {
      if (status) status.textContent = "Folder selection cancelled.";
      return; // user cancelled the native dialog
    }
  } catch (e) {
    // Native picker unavailable (e.g. headless host) — fall back to typed path.
    path =
      (await skPrompt(
        "Absolute folder path to add permanently (scanned recursively).\nExample: D:\\Photos\\refs  or  /home/me/stills",
        { title: "🗂 Add folder", placeholder: "D:\\path\\to\\stills", okText: "Add" }
      )) || "";
    if (!path.trim()) {
      if (status) status.textContent = "";
      return;
    }
  }
  if (status) status.textContent = "Adding folder…";
  try {
    const data = await api("/api/ltx/folders/add", {
      method: "POST",
      body: JSON.stringify({ path: path.trim() }),
    });
    // Surface the new folder in the Run dropdown (rebuild first so the option
    // exists), select it, then show its pictures.
    await refreshLtxRuns();
    const sel = $("#ltxSourceRun");
    if (sel && data.added) sel.value = "folder:" + data.added;
    await loadLtxStills();
    if (status) {
      status.textContent = `Saved folder added: ${data.added} (${data.count || 0} image(s)) — selected in the Run dropdown.`;
    }
  } catch (e) {
    if (status) status.textContent = "Add folder ERROR: " + e.message;
    alert("Add folder failed: " + e.message);
  }
}

async function removeLtxFolder(path) {
  const status = $("#ltxImportStatus");
  let target = path;
  if (!target) {
    // Remove-button flow: pick from the saved list
    const data = await loadLtxSavedFolders(false);
    const folders = (data && data.folders) || [];
    if (!folders.length) {
      alert("No saved folders to remove.");
      return;
    }
    const menu = folders.map((f, i) => `${i + 1}. ${f.path}`).join("\n");
    const pick = await skPrompt(`Remove which saved folder? Enter a number:\n\n${menu}`, {
      title: "🗂 Unlink folder",
      placeholder: "1",
    });
    if (!pick) return;
    const idx = parseInt(pick, 10) - 1;
    if (isNaN(idx) || idx < 0 || idx >= folders.length) {
      alert("Invalid selection.");
      return;
    }
    target = folders[idx].path;
  }
  if (
    !(await skConfirm(`Remove saved folder?\n\n${target}\n\n(Files are NOT deleted — only unlinked from LTX.)`, {
      title: "🗂 Unlink folder?",
      okText: "Unlink",
    }))
  ) {
    return;
  }
  try {
    await api("/api/ltx/folders/remove", {
      method: "POST",
      body: JSON.stringify({ path: target }),
    });
    // Update the Run dropdown; if the removed folder was selected, reset to All
    // runs and reload the grid.
    const sel = $("#ltxSourceRun");
    const wasSelected = sel && sel.value === "folder:" + target;
    await refreshLtxRuns();
    if (wasSelected && sel) {
      sel.value = "";
      await loadLtxStills();
    }
    if (status) status.textContent = `Removed saved folder: ${target}`;
  } catch (e) {
    if (status) status.textContent = "Remove folder ERROR: " + e.message;
    alert("Remove folder failed: " + e.message);
  }
}

// VRAM handoff: Gemma (text) and LTX video can't comfortably co-reside.
// Stop Gemma before a video gen; auto-start it when a prompt is requested.
async function stopGemmaForVram(log) {
  try {
    const h = await api("/api/health");
    if (!h.llm) return; // already stopped
  } catch (_) {}
  try {
    await api("/api/llm/stop", { method: "POST" });
    if (log) log.textContent += "Freed VRAM: stopped Qwen before the video gen.\n";
  } catch (_) {}
}

async function ensureGemmaUp(setStatus) {
  try {
    const h = await api("/api/health");
    if (h.llm) return true; // already up
  } catch (_) {}
  if (setStatus) setStatus("Starting Qwen (loading model)…");
  try {
    await api("/api/llm/start", { method: "POST" });
  } catch (_) {}
  // Poll until the LLM reports alive (~50s max for the model to load).
  for (let i = 0; i < 25; i++) {
    await new Promise((r) => setTimeout(r, 2000));
    try {
      const h = await api("/api/health");
      if (h.llm) return true;
    } catch (_) {}
  }
  return false;
}

async function refreshLtxVisionPrompt(forceRefresh) {
  const paths = [...ltxSelected];
  const status = $("#ltxVisionStatus");
  const ta = $("#ltxVisionPrompt");
  if (!paths.length) {
    alert("Select one or more stills first");
    return;
  }
  // NO inline Gemma start — the prompt writing is now a QUEUE job. Qwen loads
  // only when the queue worker reaches it (GPU free), so it never collides with
  // a render. It jumps the line, so you get the prompt in minutes even behind
  // hours of queued work.
  const prev = {};
  paths.forEach((p) => {
    if (ltxVisionByPath[p]) prev[p] = ltxVisionByPath[p];
  });
  const primary = paths[0];
  if (forceRefresh && ta && ta.value.trim()) prev[primary] = ta.value.trim();
  let jobId;
  try {
    const r = await api("/api/ltx/vision-prompt", {
      method: "POST",
      body: JSON.stringify({
        paths,
        dry_run: $("#ltxDryRun") ? $("#ltxDryRun").checked : true,
        refresh: !!forceRefresh,
        previous_prompts: prev,
        // Steering, on top of the style preset. The server hoists this into
        // the user message as "the user wants this to happen".
        guidance: ($("#ltxVisionGuidance") && $("#ltxVisionGuidance").value || "").trim(),
      }),
    });
    jobId = r.job_id;
    if (status)
      status.textContent =
        r.position > 0
          ? `✍ Prompt queued (jumped ahead of ${r.position} job(s)) — writing when GPU is free…`
          : "✍ Writing prompt…";
  } catch (e) {
    if (status) status.textContent = "ERROR: " + e.message;
    return;
  }
  // poll the shared queue for THIS job's result
  const rows = await new Promise((resolve) => {
    const t = setInterval(async () => {
      let q;
      try {
        q = await vqFetch();        // shared reader: no pile-up with a big queue
      } catch (_) {
        return;
      }
      const j = (q.jobs || []).find((x) => x.id === jobId);
      if (!j) return;
      if (j.status === "running" && status)
        status.textContent = "✍ Qwen is writing the prompt…";
      if (["done", "error", "cancelled"].includes(j.status)) {
        clearInterval(t);
        if (j.status !== "done") {
          if (status) status.textContent = `Prompt ${j.status}: ${j.error || ""}`;
          resolve(null);
        } else {
          resolve((j.result && j.result.prompts) || []);
        }
      }
    }, 2000);
  });
  if (!rows) return;
  rows.forEach((row) => {
    if (row.error || !row.vision_prompt) return;
    ltxVisionByPath[row.source] = row.vision_prompt;
    paths.forEach((p) => {
      if (p === row.source || p.replace(/\\/g, "/") === String(row.source).replace(/\\/g, "/")) {
        ltxVisionByPath[p] = row.vision_prompt;
      }
    });
  });
  const shown = ltxVisionByPath[primary] || (rows[0] && rows[0].vision_prompt) || "";
  if (ta) ta.value = shown;
  if (status)
    status.textContent = `${forceRefresh ? "New prompt" : "Prompt"} ready (${rows.length} still(s))`;
}

function useGallerySelectionForLtx() {
  const items = galleryItems.filter((i) => selected.has(i.rel_path));
  if (!items.length) {
    alert("Select stills in Gallery first, then click Use Gallery selection");
    return;
  }
  // Merge with any external imports already loaded (don't wipe Open file/folder)
  mergeLtxStills(
    items.map((i) => ({ ...i, external: false })),
    { selectNew: true, replace: false }
  );
  $$(".tabs button").forEach((b) => b.classList.remove("active"));
  $$(".tab").forEach((t) => t.classList.remove("active"));
  document.querySelector('.tabs button[data-tab="ltx"]').classList.add("active");
  $("#tab-ltx").classList.add("active");
  loadLtxStack();
  loadLtxLogging();
  loadLtxHistory();
}

async function loadLtxLogging() {
  const cb = $("#ltxLogging");
  if (!cb) return;
  try {
    const s = await api("/api/ltx/logger");
    cb.checked = !!s.enabled;
    const st = $("#ltxLoggingState");
    if (st) st.textContent = s.enabled ? (s.running ? "(on · running)" : "(on · starting…)") : "(off)";
  } catch (e) {
    /* leave unchecked */
  }
}

function renderLtxOutputs(results) {
  const g = $("#ltxOutGrid");
  if (!results || !results.length) {
    g.innerHTML = "";
    return;
  }
  g.innerHTML = results
    .map((r) => {
      if (r.error || !r.out) {
        return `<div class="tile"><div class="cap" style="color:var(--danger)">${r.error || "no output"}<br/>${r.source || ""}</div></div>`;
      }
      const src = fileUrl({ path: r.out, rel_path: r.rel_path || null });
      return `<div class="tile">
        <img src="${src}" loading="lazy" alt="" onerror="pfImgRetry(this)" />
        <div class="cap">${r.pretty || "anim"}<br/><span>${(r.loras || []).length} LoRAs</span></div>
      </div>`;
    })
    .join("");
}

// ── LTX video history + right-click menu ──────────────────────────────
let _ltxVidItem = null;
function hideLtxVidMenu() {
  const m = $("#ltxVidCtxMenu");
  if (!m) return;
  m.hidden = true; m.classList.add("hidden"); _ltxVidItem = null;
}
function showLtxVidMenu(ev, item) {
  const m = $("#ltxVidCtxMenu");
  if (!m) return;
  _ltxVidItem = item;
  m.hidden = false; m.classList.remove("hidden");
  const pad = 8, mw = m.offsetWidth || 170, mh = m.offsetHeight || 130;
  let x = ev.clientX, y = ev.clientY;
  if (x + mw > window.innerWidth - pad) x = window.innerWidth - mw - pad;
  if (y + mh > window.innerHeight - pad) y = window.innerHeight - mh - pad;
  m.style.left = Math.max(pad, x) + "px";
  m.style.top = Math.max(pad, y) + "px";
}

async function loadLtxHistory(gridId, countId) {
  const g = $(gridId || "#ltxHistGrid");
  if (!g) return;
  let data;
  try {
    data = await api("/api/ltx/history?limit=200");
  } catch (e) {
    g.innerHTML = `<div class="cap" style="color:var(--danger)">history error: ${escapeHtml(e.message)}</div>`;
    return;
  }
  // Animated WebP is not in the history database — it is found on disk, and
  // only listed when you tick the box.
  const wantWebp = (gridId === "#t2vHistGrid")
    ? !!($("#t2vShowWebp") && $("#t2vShowWebp").checked)
    : !!($("#ltxShowWebp") && $("#ltxShowWebp").checked);
  if (wantWebp) {
    try {
      const w = await api("/api/video/webp?limit=200&webp=1&video=0");
      const merged = (data.items || []).concat(w.items || [])
        .sort((x, y) => (y.finished_ts || 0) - (x.finished_ts || 0));
      data = { count: merged.length, items: merged };
    } catch (_) { /* the mp4 list is still worth showing */ }
  }
  const cnt = $(countId || "#ltxHistCount");
  if (cnt) cnt.textContent = `${data.count} video${data.count === 1 ? "" : "s"}`;
  if (!data.items.length) { g._ltxSig = ""; g.innerHTML = `<div class="cap hint">No generations logged yet.</div>`; return; }
  // Rewriting innerHTML throws away every <video> and makes the browser fetch
  // all of them again. Only do it when the list has actually changed.
  const sig = data.items.map((it) => `${it.prompt_id || it.path || ""}|${it.src || ""}`).join("\n");
  if (g._ltxSig === sig && g.children.length) return;
  g._ltxSig = sig;
  g.innerHTML = data.items.map((it, i) => {
    const dur = it.render_s ? `${Math.floor(it.render_s / 60)}:${String(Math.round(it.render_s % 60)).padStart(2, "0")}` : "—";
    const meta = [it.size, it.fps ? it.fps + "fps" : null, it.frames ? it.frames + "f" : null, `⏱${dur}`].filter(Boolean).join(" · ");
    // An animated webp is an image element, not a video element.
    const body = !it.src
      ? `<div class="cap" style="color:var(--danger)">file missing</div>`
      : (it.webp
        ? `<img src="${it.src}" loading="lazy" alt="" data-idx="${i}" />`
        : `<video src="${it.src}" preload="metadata" muted loop playsinline data-idx="${i}"
             onmouseover="this.play()" onmouseout="this.pause()"></video>`);
    return `<div class="tile" data-idx="${i}">${body}<div class="cap">${meta}</div></div>`;
  }).join("");
  // attach right-click + click-to-enlarge on each tile
  g.querySelectorAll(".tile").forEach((tile) => {
    const it = data.items[parseInt(tile.dataset.idx, 10)];
    tile.addEventListener("contextmenu", (ev) => { ev.preventDefault(); showLtxVidMenu(ev, it); });
    const vid = tile.querySelector("video");
    if (vid && it.src) vid.addEventListener("click", () => openVidLightbox(it));
  });
  attachRowScroll(g);
}

// Full-size (or viewport-scaled) video lightbox
function openVidLightbox(it) {
  document.querySelectorAll(".vid-lightbox").forEach((n) => n.remove());
  const ov = document.createElement("div");
  ov.className = "vid-lightbox";
  const dur = it.render_s ? `${Math.floor(it.render_s / 60)}:${String(Math.round(it.render_s % 60)).padStart(2, "0")}` : "—";
  const meta = [it.size, it.fps ? it.fps + "fps" : null, it.frames ? it.frames + "f" : null, `⏱${dur}`].filter(Boolean).join(" · ");
  ov.innerHTML =
    `<div class="vid-lightbox-inner">` +
    `<video src="${escapeHtml(it.src)}" autoplay loop controls playsinline></video>` +
    `<div class="vid-lightbox-cap">${escapeHtml(meta)}${it.file ? " · " + escapeHtml(it.file) : ""}</div>` +
    `</div>`;
  document.body.appendChild(ov);
  const close = () => ov.remove();
  ov.addEventListener("click", (e) => { if (!e.target.closest(".vid-lightbox-inner") || e.target.tagName !== "VIDEO") { if (e.target === ov || e.target.closest(".vid-lightbox-inner") === e.target) close(); } });
  ov.addEventListener("click", (e) => { if (e.target === ov) close(); });
  document.addEventListener("keydown", function esc(e) {
    if (e.key === "Escape") { close(); document.removeEventListener("keydown", esc); }
  });
}

// One full row per wheel tick — no slow momentum scroll
function attachRowScroll(grid) {
  if (grid._rowScroll) return;          // once per element
  grid._rowScroll = true;
  let locked = false;
  grid.addEventListener("wheel", (e) => {
    if (grid.scrollHeight <= grid.clientHeight + 2) return;   // nothing to scroll
    e.preventDefault();
    if (locked) return;
    const tile = grid.querySelector(".tile");
    if (!tile) return;
    const cs = getComputedStyle(grid);
    const gap = parseFloat(cs.rowGap || cs.gap || "0") || 0;
    const rowH = tile.getBoundingClientRect().height + gap;
    grid.scrollBy({ top: e.deltaY > 0 ? rowH : -rowH, behavior: "smooth" });
    locked = true;
    setTimeout(() => { locked = false; }, 170);
  }, { passive: false });
}

if ($("#ltxVidCtxMenu")) {
  $("#ltxVidCtxMenu").addEventListener("click", async (e) => {
    e.stopPropagation();
    const btn = e.target.closest("button[data-act]");
    if (!btn || !_ltxVidItem) return;
    const act = btn.dataset.act, it = _ltxVidItem;
    hideLtxVidMenu();
    if (act === "download") {
      const a = document.createElement("a");
      a.href = it.src + "&download=1"; a.download = it.file || "video.mp4";
      document.body.appendChild(a); a.click(); a.remove();
    } else if (act === "copy") {
      // Prefer the full recipe card; fall back to the raw prompt when the
      // clip has no sidecar (older videos, or LTX output without meta).
      const rel = it.rel || it.rel_path || it.path || "";
      let done = false;
      if (rel) {
        try {
          const r = await api("/api/gallery/prompt?path=" + encodeURIComponent(rel));
          if (r && r.text) { await copyText(r.text); done = true; }
        } catch (_) {}
      }
      if (!done) {
        await copyText(it.prompt || "");
      }
      skToast("Prompt copied", "ok");
    } else if (act === "copyonly") {
      // Just the positive line — what you paste into another prompt box.
      const rel = it.rel || it.rel_path || it.path || "";
      let text = "";
      if (rel) {
        try {
          const r = await api("/api/gallery/prompt-fields?path=" + encodeURIComponent(rel));
          text = ((r && r.positive) || "").trim();
        } catch (_) {}
      }
      if (!text) text = (it.prompt || "").trim();
      if (!text) { skToast("No prompt saved for that clip"); return; }
      await copyText(text);
      skToast("Prompt copied", "ok");
    } else if (act === "tolab") {
      sendVideoToMonsterLab(it);
    } else if (act === "remove") {
      await api("/api/ltx/history/remove", { method: "POST", body: JSON.stringify({ prompt_id: it.prompt_id }) });
      loadLtxHistory();
      loadT2vHistory(); // both grids share the same history — keep them in sync
    } else if (act === "delete") {
      if (!(await confirmDelete("Destroy this video? It goes to the Spawning Pool and can be brought back from the Vault.\n\n"))) return;
      await api("/api/ltx/history/delete", { method: "POST", body: JSON.stringify({ prompt_id: it.prompt_id }) });
      loadLtxHistory();
      loadT2vHistory();
    }
  });
  $("#ltxVidCtxMenu").addEventListener("contextmenu", (e) => e.preventDefault());
}
document.addEventListener("click", () => hideLtxVidMenu());
{ const _hr = $("#btnLtxHistRefresh"); if (_hr) _hr.onclick = () => loadLtxHistory(); }

// ── Text → Video ────────────────────────────────────────────────────
function loadT2vHistory() { loadLtxHistory("#t2vHistGrid", "#t2vHistCount"); }
{ const b = $("#btnT2vHistRefresh"); if (b) b.onclick = loadT2vHistory; }

let _t2vPollTimer = null;
// ══ Quick Conjure: raw prompt → image, no master/transmute ══════════

/* LoRA picks survive F5: the chips only lived in page memory, so a refresh
 * silently emptied them — weights and all. */
function saveLoraPicks(key, list) {
  try { localStorage.setItem(key, JSON.stringify(list)); } catch (_) {}
}
function loadLoraPicks(key) {
  try { return JSON.parse(localStorage.getItem(key) || "[]") || []; } catch (_) { return []; }
}

let _qgLoras = loadLoraPicks("pf_qg_loras"); // [{name, weight}]

async function loadQuickGen() {
  // checkpoint list + friendly names + res presets (reuse The Mountain data)
  const showAll = $("#qgCkptShowAll") && $("#qgCkptShowAll").checked;
  qgLoadSampling().then(() => {
    let set = null;
    try { set = localStorage.getItem("pf_qg_sampling_set"); } catch (_) {}
    const ck = $("#qgCkpt") && $("#qgCkpt").value;
    if (set !== "1" && ck) qgApplyFamilySampling((window.__archByName || {})[ck] || inferProfileFromModel(ck));
  });
  const view = _qgView;
  try {
    const data = await apiCached("/api/generation?filter=all" + instQS("quickgen"), () => loadQuickGen(), true);
    if (view !== _qgView) return;       // you went to another tab meanwhile: that tab loads its own list
    const friendly = data.friendly_names || {};
    window.__archByName = data.arch_by_name || window.__archByName || {};
    const list = data.checkpoints || [];
    let cur = data.current || (data.generation && data.generation.checkpoint) || "";
    const opts = list.slice();
    // Only offer "current" if THIS box actually has it. The saved default
    // belongs to one machine; injecting it into another box's list made the
    // dropdown offer models the box cannot load ("model not found" on gen).
    if (cur && !opts.includes(cur)) {
      const onDefaultBox = !instanceForTab("quickgen");
      if (onDefaultBox) opts.unshift(cur);
      else cur = "";
    }
    const sel = $("#qgCkpt");
    if (sel) {
      // On a fresh page load the saved choice was put on an EMPTY <select> and
      // thrown away, so the checkpoint fell back to the server default every
      // refresh. Read it straight from the saved copy instead.
      const prev = sel.value || _qgSavedField("qgCkpt");
      sel.innerHTML = ckptOptionsHtml(opts, friendly, window.__archByName);
      sel.value = prev && opts.includes(prev) ? prev : cur && opts.includes(cur) ? cur : opts[0] || "";
    }
    // Face model: same per-box list, plus "same as image model" as the default.
    const fsel = $("#qgFaceModel");
    if (fsel) {
      const fprev = fsel.value || _qgSavedField("qgFaceModel");
      fsel.innerHTML = `<option value="">— same as image model —</option>` +
        ckptOptionsHtml(opts, friendly, window.__archByName);
      fsel.value = fprev && opts.includes(fprev) ? fprev : "";
    }
    if ($("#qgCkptHint")) $("#qgCkptHint").textContent = `${opts.length} checkpoints · source=${data.source || "?"}`;
  } catch (e) {
    if ($("#qgCkptHint")) $("#qgCkptHint").textContent = "Failed to load checkpoints: " + e.message;
  }
  // resolution presets
  const rp = $("#qgResPreset");
  if (rp && rp.dataset.filled !== "1") {
    rp.innerHTML =
      SWARM_RES_PRESETS.map((p) => `<option value="${p.w}x${p.h}">${p.label} — ${p.w}×${p.h}</option>`).join("") +
      `<option value="custom">Custom</option>`;
    rp.dataset.filled = "1";
    // Keep the saved resolution choice (width / height were already restored).
    const wantRes = _qgSavedField("qgResPreset");
    rp.value = wantRes && [...rp.options].some((o) => o.value === wantRes) ? wantRes : "832x1216";
  }
  loadQgLoras();
}

/** A Quick Conjure field's saved value (same key the field-saver writes). */
function _qgSavedField(id) {
  try { return localStorage.getItem("pf_gen_" + id) || ""; } catch (_) { return ""; }
}

/* LoRA type override (Quick Conjure).
 *
 * A LoRA's family is guessed from its FILE NAME, and the checkpoint's from its
 * detected architecture. Either guess can be wrong — an Anima LoRA with no
 * "anima" in its name gets filed under SDXL, and an Anima checkpoint can read
 * as SD — so the list shows the wrong LoRAs. This lets the user say which
 * family to list. It is remembered PER CHECKPOINT: one global setting would
 * keep listing Anima LoRAs after switching to an Illustrious model, silently. */
const _QG_LORA_TYPE_KEY = "pf_qg_lora_type_by_ckpt";

function _qgLoraTypeMap() {
  try { return JSON.parse(localStorage.getItem(_QG_LORA_TYPE_KEY) || "{}") || {}; }
  catch (_) { return {}; }
}

function _qgCkptName() {
  const el = $("#qgCkpt");
  return (el && el.value) || "";
}

/** Show the saved override for the current checkpoint (blank = Auto). */
function qgSyncLoraType() {
  const sel = $("#qgLoraType");
  if (!sel) return;
  const want = _qgLoraTypeMap()[_qgCkptName()] || "";
  sel.value = [...sel.options].some((o) => o.value === want) ? want : "";
}

/** Fill the type-to-search list. entries: [{ name, tag }] */
function qgFillLoraList(entries, noun) {
  const dl = $("#qgLoraList");
  if (dl) {
    dl.innerHTML = entries
      .map((e) => `<option value="${escapeHtml(e.name)}">${escapeHtml(e.tag || "")}</option>`)
      .join("");
  }
  const inp = $("#qgLoraPick");
  if (inp) {
    inp.placeholder = entries.length
      ? `type to search ${entries.length} ${noun || "LoRAs"}…`
      : "no LoRAs for this type — try All";
  }
}

/** Load-balance mode: LoRAs that exist on EVERY box, optionally narrowed to a type. */
async function qgFillBalancedLoras(picked) {
  let d = null;
  try { d = _matchedCache; } catch (_) {}            // declared further down the file
  const lentries = (d && d.types && d.types.loras && d.types.loras.matched) || [];
  let entries = lentries.map((e) => ({
    name: e.per_box.local || e.key,
    tag: e.by === "fuzzy" ? `guessed ${Math.round(e.score * 100)}%` : "",
  }));
  const narrowed = !!picked && picked !== "all";
  if (narrowed) {
    try {
      const r = await apiCached(
        "/api/loras/local?profile=" + encodeURIComponent(picked) + instQS("quickgen"));
      // Compare by bare file name: the matched list and the server may spell
      // the folder differently, and the file is what identifies a LoRA.
      const bare = (s) => String(s || "").replace(/\\/g, "/").split("/").pop()
        .replace(/\.(safetensors|pt|ckpt|gguf)$/i, "").toLowerCase();
      const ok = new Set((r.compatible || []).map((l) => bare(l.comfy_ref || l.name)));
      entries = entries.filter((e) => ok.has(bare(e.name)));
    } catch (_) { /* leave it unfiltered rather than empty */ }
  }
  qgFillLoraList(entries, narrowed ? "matching LoRAs on every box" : "LoRAs on every box");
  return entries.length;
}

/* The LoRA list scan retries on its own, silently.
 * One try used to be all it got: if the box was slow or not ready right after a
 * refresh, the list stayed empty for good. Now a scan that fails (error or an
 * empty list) is tried again 30 seconds later, and the retrying stops when a
 * scan works or after 5 failures in a row. A new load (another box tab, another
 * model, the Refresh button) starts a fresh run. Nothing is shown to the user. */
const QG_LORA_SCAN_GAP_MS = 30000;
const QG_LORA_SCAN_MAX_FAILS = 5;
var _qgLoraScanGen = 0, _qgLoraScanTimer = null;

async function loadQgLoras() {
  _qgLoraScanGen++;
  clearTimeout(_qgLoraScanTimer);
  const gen = _qgLoraScanGen;
  let fails = 0;
  const attempt = async () => {
    if (gen !== _qgLoraScanGen) return;                 // a newer load took over
    let ok = false;
    try { ok = await _qgLoraScanOnce(); } catch (_) { ok = false; }
    if (gen !== _qgLoraScanGen || ok) return;           // superseded, or it worked: stop
    fails++;
    if (fails >= QG_LORA_SCAN_MAX_FAILS) return;        // 5 in a row: stop quietly
    _qgLoraScanTimer = setTimeout(() => {
      _instListCache.clear();                           // re-ask the server, but keep the saved copy on the device
      attempt();
    }, QG_LORA_SCAN_GAP_MS);
  };
  await attempt();
}

/** One scan. Returns true when the list got at least one LoRA. */
async function _qgLoraScanOnce() {
  qgSyncLoraType();
  const picked = ($("#qgLoraType") && $("#qgLoraType").value) || "";
  // In Load balance mode the checkpoint list holds MATCHED names, which the
  // architecture table has never heard of — so this used to fall through to
  // "illustrious" and quietly replace the balanced list with the SDXL one
  // every time the checkpoint changed. Stay on the balanced list instead.
  let haveMatched = false;
  try { haveMatched = !!_matchedCache; } catch (_) {}
  if (typeof qgBalanceOn === "function" && qgBalanceOn() && haveMatched) {
    return (await qgFillBalancedLoras(picked)) > 0;
  }
  const arch = (window.__archByName || {})[_qgCkptName()] || "";
  // An explicit pick beats the guess; "all" asks the server for no filtering.
  const prof = picked || arch || "illustrious";
  try {
    const r = await apiCached("/api/loras/local?profile=" + encodeURIComponent(prof) + instQS("quickgen"), () => loadQgLoras());
    const items = (r.compatible && r.compatible.length ? r.compatible : r.loras) || [];
    qgFillLoraList(
      items.map((l) => ({
        name: l.name || l.filename || l,
        tag: l.family || "",
      })),
      picked === "all" ? "LoRAs" : "compatible LoRAs"
    );
    return items.length > 0;
  } catch (_) { return false; }
}

function renderQgLoraPicks() {
  const box = $("#qgLoraPicks");
  if (!box) return;
  // Weight is EDITABLE on the chip — a LoRA without its weight does nothing,
  // and until now the number shown here was never even sent.
  box.innerHTML = _qgLoras
    .map((l, i) => `<span class="vq-chip">🧩 ${escapeHtml(l.name)}
      <input type="text" inputmode="decimal" class="lora-w" data-i="${i}" value="${l.weight}"
             title="LoRA weight (usually -2 to 2)" />
      <button type="button" class="vq-x" data-i="${i}" title="remove">✖</button></span>`)
    .join("");
  box.querySelectorAll(".lora-w").forEach((inp) => {
    wireLoraWeightInput(inp, (v) => {
      _qgLoras[parseInt(inp.dataset.i, 10)].weight = v;
      saveLoraPicks("pf_qg_loras", _qgLoras);
    });
  });
  box.querySelectorAll(".vq-x").forEach((b) => {
    b.onclick = () => {
      const gone = _qgLoras.splice(parseInt(b.dataset.i, 10), 1)[0];
      qgStripInlineLoraTag(gone && gone.name);   // the chip AND its tag in the prompt text
      renderQgLoraPicks();
    };
  });
  saveLoraPicks("pf_qg_loras", _qgLoras);
  qgInlineLoraHint();
  if (typeof qgStashSoon === "function") qgStashSoon();
}

/* A <lora:name:weight> tag typed or pasted into the prompt is a LoRA too: the
 * server reads it from the text, whatever the chips say. Prompts copied from an
 * earlier picture carry that tag with them, so removing the chip alone did NOT
 * turn the LoRA off. Removing the chip now removes its tag, and the line under
 * the chips names any tag still left in the text. */
function qgStripInlineLoraTag(name) {
  const ta = $("#qgPositive");
  if (!ta || !name) return;
  const stem = String(name).replace(/.*[\\/]/, "").replace(/\.(safetensors|pt|ckpt)$/i, "");
  const esc = stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const out = ta.value.replace(new RegExp(",?[ \\t]*<lora:[^>]*" + esc + "[^>]*>", "gi"), "");
  if (out !== ta.value) {
    ta.value = out.replace(/[ \t]+$/g, "");
    ta.dispatchEvent(new Event("change"));      // so the field-saver stores it
  }
}

function qgInlineLoraHint() {
  const ta = $("#qgPositive");
  const box = $("#qgLoraPicks");
  if (!ta || !box) return;
  let hint = $("#qgInlineLoraHint");
  if (!hint) {
    hint = document.createElement("div");
    hint.id = "qgInlineLoraHint";
    hint.className = "hint";
    hint.style.color = "#e5a24b";
    box.insertAdjacentElement("afterend", hint);
    ta.addEventListener("input", qgInlineLoraHint);
  }
  const tags = [...String(ta.value || "").matchAll(/<lora:([^>]+)>/gi)].map((m) => m[1]);
  hint.textContent = tags.length
    ? "⚠ The prompt text also holds LoRA tag(s): " + tags.join(", ") +
      " — they apply even with no chip. Delete the tag from the prompt to turn it off."
    : "";
}

/* ── Quick Conjure: which folder the pictures land in ────────────────
 *
 * Blank means today's date folder, which is where a run with no character
 * has always gone. Typing a name puts them in outputs/<date>/<Name>/.
 *
 * The suggestions are the folders that already exist, and matching is
 * case-insensitive on purpose: type "Tom" when "toM" is on disk and the
 * server snaps you onto "toM", so you get one folder instead of two that
 * only a careful eye can tell apart. The hint line says which folder you
 * are actually about to write to, before you press Conjure.
 */
let _qgCharacterNames = [];

async function loadCharacterFolders() {
  try {
    const r = await api("/api/character/folders?t=" + Date.now());
    _qgCharacterNames = r.names || [];
  } catch (_) { return; }          // endpoint arrives with the next restart
  const dl = $("#qgCharacterList");
  if (dl) {
    dl.innerHTML = _qgCharacterNames
      .map((n) => `<option value="${escapeHtml(n)}"></option>`).join("");
  }
  qgCharacterHint();
}

/** Say plainly where this run will be written. */
function qgCharacterHint() {
  const el = $("#qgCharacter"), hint = $("#qgCharacterHint");
  if (!el || !hint) return;
  const typed = String(el.value || "").trim();
  const today = new Date().toISOString().slice(0, 10);
  if (!typed) {
    hint.textContent = `→ outputs/${today}/  (no character folder)`;
    hint.classList.remove("qg-char-match");
    return;
  }
  const hit = _qgCharacterNames.find((n) => n.toLowerCase() === typed.toLowerCase());
  if (hit && hit !== typed) {
    // The whole point of the case-insensitive match, made visible.
    hint.textContent = `→ outputs/${today}/${hit}/  (existing folder — "${typed}" joins it)`;
    hint.classList.add("qg-char-match");
  } else if (hit) {
    hint.textContent = `→ outputs/${today}/${hit}/  (existing folder)`;
    hint.classList.add("qg-char-match");
  } else {
    hint.textContent = `→ outputs/${today}/${typed}/  (new folder)`;
    hint.classList.remove("qg-char-match");
  }
}

if ($("#qgCharacter")) {
  $("#qgCharacter").addEventListener("input", qgCharacterHint);
  // Remember the last one — most people work on one character at a time.
  try {
    const last = localStorage.getItem("pf_qg_character");
    if (last) $("#qgCharacter").value = last;
  } catch (_) {}
  $("#qgCharacter").addEventListener("change", () => {
    try { localStorage.setItem("pf_qg_character", $("#qgCharacter").value.trim()); } catch (_) {}
  });
  loadCharacterFolders();
}

/* ⚖ Rebalance — hand the waiting jobs back to whichever box frees up first.
 *
 * Queueing with the Render box picker set to one machine PINS every job to
 * it, so the other box can sit idle while the line backs up. This unpins the
 * ones still waiting. Nothing is cancelled and nothing re-renders: the jobs
 * keep their place, they just stop being one box's private property. The
 * running job is left alone — it is already on a GPU. */
// Rebalance: same button on The Mountain and Quick Conjure. The queue is
// shared, so it does the same thing from either tab — unpin every WAITING
// image job onto the shared line. The running job is never touched.
function wireRebalance(sel) {
  const btn = $(sel);
  if (!btn) return;
  btn.onclick = async () => {
    const b = btn;
    b.disabled = true;
    try {
      const r = await api("/api/video/queue/rebalance", {
        method: "POST", body: JSON.stringify({}),
      });
      const n = r.count || 0;
      const sk = (r.skipped || []).length;
      skToast(
        n
          ? `${n} job(s) now on the shared line` +
            (sk ? ` · ${sk} left pinned (video jobs cannot balance)` : "")
          : (r.already_shared
              ? "Already shared — nothing to move"
              : "Nothing waiting to rebalance"),
        "ok"
      );
    } catch (e) {
      if (/not found/i.test(e.message)) {
        skToast("Rebalance needs a Forge restart to switch on", "err");
      } else {
        skToast("Rebalance failed: " + e.message, "err");
      }
    } finally {
      b.disabled = false;
    }
  };
}

wireRebalance("#btnQgRebalance");
wireRebalance("#btnGenRebalance");

if ($("#btnQgCancelAll")) {
  $("#btnQgCancelAll").onclick = async () => {
    const b = $("#btnQgCancelAll");
    // Same skull-slider guard every other cancel uses (Vault can disable it).
    const sure = await skCancelGuard(
      "Stop every Quick Conjure job? Queued ones leave the line; running renders are interrupted.",
      "🛑 Cancel all?"
    );
    if (!sure) return;
    b.disabled = true;
    try {
      const r = await api("/api/quickgen/cancel-all", { method: "POST" });
      const n = (r.cancelled || []).length;
      const irq = (r.interrupted || []).length;
      skToast(
        n || irq
          ? `Cancelled ${n} queued` + (irq ? ` · interrupted ${irq} running` : "")
          : "Nothing to cancel",
        "ok"
      );
      if ($("#qgStatus")) $("#qgStatus").textContent = n || irq ? "Cancelled" : "";
      // Kill the batch tracker too, so no stats popup fires for a dead batch.
      _qgJobId = null; _qgJobIds = null; _qgBatch = null; saveQgBatch();
    } catch (e) {
      if (/not found/i.test(e.message)) {
        // Backend endpoint not live yet (activates at the next restart) —
        // cancel the long way with the endpoints that DO exist.
        const ids = (_qgBatch && _qgBatch.ids) || [];
        for (const id of ids) {
          try { await api(`/api/video/queue/${id}/remove`, { method: "POST" }); } catch (_) {}
        }
        try { await api("/api/gen/cancel-all", { method: "POST" }); } catch (_) {}
        skToast("Cancelled (compatibility mode)", "ok");
        _qgJobId = null; _qgJobIds = null; _qgBatch = null; saveQgBatch();
      } else {
        skToast("Cancel failed: " + e.message, "bad");
      }
    } finally {
      b.disabled = false;
    }
  };
}

if ($("#qgLoraPick")) {
  // The picker is a type-to-search box over a <datalist>. The name has to be
  // added at the moment a suggestion is CHOSEN, never while it is merely being
  // typed: with a list holding both "foo" and "foo_v2", adding on every
  // keystroke would grab "foo" the instant it was spelled out.
  const inp = $("#qgLoraPick");
  const commit = () => {
    const v = (inp.value || "").trim();
    if (!v) return;
    const known = [...$("#qgLoraList").options].some((o) => o.value === v);
    if (known && !_qgLoras.some((l) => l.name === v)) {
      _qgLoras.push({ name: v, weight: 1.0 });
      renderQgLoraPicks();
    }
    if (known) inp.value = "";           // an unfinished search is left to finish
  };
  // Choosing from the list reports as a "replacement" (or no inputType at all);
  // typing reports insertText / deleteContent and is ignored here.
  inp.addEventListener("input", (ev) => {
    if (!ev.inputType || ev.inputType === "insertReplacementText") commit();
  });
  inp.addEventListener("change", commit);                 // Enter / leaving the box
  inp.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") inp.value = "";
  });
}
if ($("#qgLoraType")) {
  $("#qgLoraType").onchange = () => {
    const map = _qgLoraTypeMap();
    const ck = _qgCkptName();
    const v = $("#qgLoraType").value;
    if (v) map[ck] = v; else delete map[ck];          // Auto = no override stored
    try { localStorage.setItem(_QG_LORA_TYPE_KEY, JSON.stringify(map)); } catch (_) {}
    loadQgLoras();
  };
}
if ($("#qgCkpt"))
  $("#qgCkpt").onchange = () => {
    // Same CFG rule as the Generate tab: Krea 2 wants 1, the rest 4.
    const ck = $("#qgCkpt").value;
    const prof = (window.__archByName || {})[ck] || inferProfileFromModel(ck) || currentImageProfile();
    applyCfgForProfile(prof, "#qgCfg");
    qgApplyFamilySampling(prof);
    loadQgLoras();
  };

/* ── Sampler / scheduler (Quick Conjure) ──────────────────────────────────
 * A model change picks the pair its family is made for (GET /api/sampling,
 * from the server's model profiles); the user can pick another. */
const _QG_SAMPLING_FALLBACK = {
  samplers: ["euler", "euler_ancestral", "heun", "dpm_2", "dpm_2_ancestral", "lms", "dpm_fast",
    "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_sde", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_3m_sde",
    "ddpm", "lcm", "ipndm", "deis", "res_multistep", "er_sde", "uni_pc", "uni_pc_bh2", "ddim"],
  schedulers: ["simple", "normal", "karras", "exponential", "sgm_uniform", "ddim_uniform", "beta",
    "linear_quadratic", "kl_optimal"],
  families: {
    anima: { sampler_name: "euler", scheduler: "simple" },
    illustrious: { sampler_name: "euler_ancestral", scheduler: "normal" },
    fluxkrea2: { sampler_name: "euler", scheduler: "simple" },
    krea2: { sampler_name: "euler", scheduler: "simple" },
  },
};
window.__qgSampling = window.__qgSampling || _QG_SAMPLING_FALLBACK;
function qgFamilyKey(p) {
  p = String(p || "").toLowerCase().trim();
  if (["k2", "kroma", "chimera", "krea2"].includes(p)) return "krea2";
  if (["flux", "krea", "flux_krea", "fluxkrea2"].includes(p)) return "fluxkrea2";
  return p;
}
/** {sampler_name, scheduler} a model family is made for, or null. */
function qgSamplingFor(profile) {
  const f = ((window.__qgSampling || {}).families || {})[qgFamilyKey(profile)];
  return f && f.scheduler ? f : null;
}
/** Select a name; one the list does not have (a custom node's) is added, never lost. */
function qgSetOption(sel, want) {
  if (!sel || !want) return;
  if (![...sel.options].some((o) => o.value === want)) {
    const o = document.createElement("option");
    o.value = o.textContent = want;
    sel.appendChild(o);
  }
  sel.value = want;
}
function qgFillSampling() {
  const s = window.__qgSampling || _QG_SAMPLING_FALLBACK;
  [["#qgSampler", s.samplers], ["#qgScheduler", s.schedulers]].forEach(([id, names]) => {
    const sel = $(id);
    if (!sel) return;
    const keep = sel.value;
    sel.innerHTML = "";
    (names || []).forEach((n) => {
      const o = document.createElement("option");
      o.value = o.textContent = n;
      sel.appendChild(o);
    });
    if (keep) qgSetOption(sel, keep);
  });
}
async function qgLoadSampling() {
  try {
    const d = await api("/api/sampling");
    if (d && Array.isArray(d.samplers) && Array.isArray(d.schedulers) && d.samplers.length && d.schedulers.length) {
      window.__qgSampling = { samplers: d.samplers, schedulers: d.schedulers,
        families: d.families || _QG_SAMPLING_FALLBACK.families };
    }
  } catch (_) { /* older server: the built-in lists stay */ }
  qgFillSampling();
}
/** A model change: its family's pair. An unknown family keeps the pick. */
function qgApplyFamilySampling(profile) {
  const f = qgSamplingFor(profile);
  if (!f) return;
  qgSetOption($("#qgSampler"), f.sampler_name);
  qgSetOption($("#qgScheduler"), f.scheduler);
  try { localStorage.setItem("pf_qg_sampling_set", "1"); } catch (_) {}
  ["#qgSampler", "#qgScheduler"].forEach((id) => {
    const el = $(id);
    if (el) el.dispatchEvent(new Event("change", { bubbles: true }));
  });
}
qgFillSampling();
["#qgSampler", "#qgScheduler"].forEach((id) => {
  const el = $(id);
  if (el) el.addEventListener("change", () => { try { localStorage.setItem("pf_qg_sampling_set", "1"); } catch (_) {} });
});
if ($("#qgCkptRefresh"))
  $("#qgCkptRefresh").onclick = () => { clearInstListCache(); loadQuickGen(); };
if ($("#qgCkptShowAll")) $("#qgCkptShowAll").onchange = loadQuickGen;
if ($("#qgResPreset")) {
  $("#qgResPreset").onchange = () => {
    const m = String($("#qgResPreset").value || "").match(/^(\d+)x(\d+)$/);
    if (m) { $("#qgWidth").value = m[1]; $("#qgHeight").value = m[2]; }
  };
}

/** Rush on an older server (it ignores "front"): move each new job to the
 *  front one call at a time, in order. Slow with a big queue, but correct. */
async function qgRushFallback(ids) {
  let place = 1;
  for (const id of ids) {
    try {
      await api("/api/video/queue/reorder", { method: "POST", body: JSON.stringify({ job_id: id, position: place }) });
      place++;
    } catch (_) { /* already started (409) or gone: skip it */ }
  }
}

if ($("#btnQuickGen")) {
  $("#btnQuickGen").onclick = () => qgConjure(false);
  if ($("#btnQgRush")) $("#btnQgRush").onclick = () => qgConjure(true);
}

/** ✨ Conjure, or ⚡ Rush (rush = true: the front of the line, in order). */
async function qgConjure(rush) {
  {
    const pos = ($("#qgPositive") && $("#qgPositive").value || "").trim();
    if (!pos) { skToast("Enter a positive prompt."); return; }
    // Only on Conjure, never on the dropdown: switching family mid-render
    // recycles the engine and fails the jobs already in flight.
    const qgCkNow = $("#qgCkpt") ? $("#qgCkpt").value : "";
    const qgProfNow =
      (window.__archByName || {})[qgCkNow] ||
      inferProfileFromModel(qgCkNow) ||
      currentImageProfile();
    if (!(await confirmEngineSwitch(qgProfNow, instanceForTab("quickgen")))) return;
    await hermesGate();
    const seedRaw = ($("#qgSeed") && $("#qgSeed").value || "").trim();
    const fr = $("#qgFaceRedraw");
    const body = {
      instance: instanceForTab("quickgen"),
      face_redraw: fr ? fr.checked : null,
      face_strength: fr && fr.checked && $("#qgFaceStrength")
        ? parseFloat($("#qgFaceStrength").value || "0.45") : null,
      face_prompt: fr && fr.checked && $("#qgFacePrompt")
        ? ($("#qgFacePrompt").value.trim() || null) : null,
      face_checkpoint: fr && fr.checked && $("#qgFaceModel")
        ? ($("#qgFaceModel").value || null) : null,
      balance: qgBalanceOn(),
      positive: pos,
      negative: ($("#qgNegative") && $("#qgNegative").value || "").trim(),
      checkpoint: $("#qgCkpt") ? $("#qgCkpt").value : null,
      image_profile: (window.__archByName || {})[$("#qgCkpt") && $("#qgCkpt").value] || null,
      cfg: parseFloat($("#qgCfg").value) || null,
      sampler_name: ($("#qgSampler") && $("#qgSampler").value) || null,
      scheduler: ($("#qgScheduler") && $("#qgScheduler").value) || null,
      steps: parseInt($("#qgSteps").value, 10) || null,
      width: parseInt($("#qgWidth").value, 10) || null,
      height: parseInt($("#qgHeight").value, 10) || null,
      // Always sent, "" included — that is what tells the server "no folder,
      // use the day" instead of falling back to the character pack's name.
      character_name: ($("#qgCharacter") && $("#qgCharacter").value || "").trim(),
      count: parseInt($("#qgCount").value, 10) || 1,
      lora_names: _qgLoras.map((l) => `${l.name}::${l.weight}`),
      // Blank OR -1 both mean "random" — null tells the server to roll one.
      seed: (seedRaw === "" || seedRaw === "-1") ? null : parseInt(seedRaw, 10),
      // ⚡ Rush: the server puts them at the front, in order, in one call.
      front: !!rush,
      civitai: qgPay(),
    };
    // A model family with missing files (Anima): offer them instead of a ComfyUI error.
    if (window.forgeCheckRequirements && !(await window.forgeCheckRequirements(body.checkpoint))) return;
    const st = $("#qgStatus");
    if (rush && st) st.textContent = "⚡ Rushing to the front…";
    try {
      const r = await api("/api/quickgen", { method: "POST", body: JSON.stringify(body) });
      // Remember the job so the status line can keep tracking it. Without
      // this it froze on "Queued" and never showed running / done / failed.
      _qgJobId = r.job_id || null;
      _qgJobCount = r.count || 1;
      // Balanced: the batch is MANY single-image jobs. Track them all so the
      // status line counts the batch, not one meaningless 1-of-1 job.
      _qgJobIds = r.job_ids || null;
      _qgBatch = {
        ids: r.job_ids || (r.job_id ? [r.job_id] : []),
        bid: r.batch || null,   // server ledger id — the accurate stats source
        t0: Date.now(),
        count: r.count || 1,
        by: {},
      };
      saveQgBatch();
      if (rush && !r.front) {
        // Older server: it queued them at the back. Move them up one by one.
        if (st) st.textContent = `⚡ Moving ${r.count} image(s) to the front…`;
        await qgRushFallback(r.job_ids || (r.job_id ? [r.job_id] : []));
      }
      vqInvalidate();            // the new job shows on the next poll
      if (st) st.textContent = rush
        ? `⚡ Rushed — next in line · ${r.count} image(s)`
        : r.position > 0
          ? `Queued (${r.position} ahead) — ${r.count} image(s)`
          : `Conjuring ${r.count} image(s)…`;
      startGenPoll();
    } catch (e) {
      if (st) st.textContent = "Error: " + e.message;
    }
  }
}


// ── Quick Conjure: import many prompts from a file ──────────────────────────────────────────────────────────────
// The file is read here in the page. EVERY prompt is sent to /api/quickgen on its own, exactly like pressing
// ✨ Conjure for that one prompt, so each one is its own job in the queue. Nothing is bundled into one big job.
let _qgImportItems = [];     // each item = the file's defaults + that prompt's own fields (not yet merged with the page)
let _qgImportFileName = "";

const QG_ALIASES = {
  prompt: ["prompt", "positive", "text"],
  negative: ["negative", "negative_prompt"],
  count: ["count", "images", "image_count"],
  seed: ["seed"],
  checkpoint: ["checkpoint", "model", "ckpt"],
  loras: ["loras", "lora"],
  character: ["character", "character_name", "folder"],
  width: ["width"], height: ["height"], size: ["size", "resolution"],
  steps: ["steps"], cfg: ["cfg"],
  sampler_name: ["sampler", "sampler_name"],
  scheduler: ["scheduler", "schedule"],
  face_redraw: ["face_redraw", "repaint_faces", "face_repaint"],
  face_strength: ["face_strength"],
  face_prompt: ["face_prompt", "face_detail_prompt"],
  face_model: ["face_model", "face_checkpoint"],
  box: ["box", "machine", "render_box", "gpu_box"],
  civitai: ["civitai", "civitai_mode", "civitai_rating", "buzz"],
};
/** "nsfw" = yellow Buzz, "sfw" = blue and green Buzz, undefined = the switch on the Queue page. */
function qgCivitaiMode(v) {
  const s = String(v).trim().toLowerCase();
  if (["nsfw", "yellow", "mature"].includes(s)) return "nsfw";
  return ["sfw", "blue", "green"].includes(s) ? "sfw" : undefined;
}
function qgCanonField(k) {
  const key = String(k || "").trim().toLowerCase().replace(/[\s-]+/g, "_");
  for (const [canon, names] of Object.entries(QG_ALIASES)) if (names.includes(key)) return canon;
  return null;
}

function qgParseCsv(text) {
  const rows = []; let row = [], cell = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; }
      else if (c === '"') q = false;
      else cell += c;
    } else if (c === '"') q = true;
    else if (c === ",") { row.push(cell); cell = ""; }
    else if (c === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
    else if (c !== "\r") cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((r) => r.some((x) => String(x).trim() !== ""));
}

/** "name:0.8, other::1, third" or a list of strings / {name, weight} -> [{name, weight}]. [] means "no LoRAs". */
function qgParseLoras(v) {
  if (v === undefined || v === null) return undefined;
  const toks = Array.isArray(v) ? v : String(v).split(/[,;\n]+/);
  const out = [];
  toks.forEach((t) => {
    if (t && typeof t === "object") {
      const n = String(t.name || t.lora || "").trim();
      const w = parseFloat(t.weight);
      if (n) out.push({ name: n, weight: Number.isFinite(w) ? w : 1 });
      return;
    }
    const s = String(t == null ? "" : t).trim();
    if (!s || /^(none|no|-)$/i.test(s)) return;
    const m = s.match(/^(.*?)\s*(?:::|:|@)\s*(-?\d*\.?\d+)\s*$/);
    if (m && m[1]) out.push({ name: m[1].trim(), weight: parseFloat(m[2]) });
    else out.push({ name: s, weight: 1 });
  });
  return out;
}

/** One loose object (any aliases, any value types) -> clean fields. A field that is missing stays undefined. */
function qgNormalize(raw) {
  const o = {};
  Object.entries(raw || {}).forEach(([k, v]) => { const c = qgCanonField(k); if (c && v !== undefined && v !== null && v !== "") o[c] = v; });
  const int = (v) => { const n = parseInt(v, 10); return Number.isFinite(n) ? n : undefined; };
  const flt = (v) => { const n = parseFloat(v); return Number.isFinite(n) ? n : undefined; };
  const str = (v) => (v === undefined ? undefined : String(v).replace(/\r\n?/g, "\n").trim());
  const out = {};
  if (o.prompt !== undefined) out.prompt = String(o.prompt).replace(/\s+/g, " ").trim();
  if (o.negative !== undefined) out.negative = str(o.negative);
  if (o.count !== undefined) { const n = int(o.count); if (n !== undefined) out.count = Math.max(1, Math.min(32, n)); }
  if (o.seed !== undefined) out.seed = int(o.seed);
  if (o.checkpoint !== undefined) out.checkpoint = str(o.checkpoint);
  if (o.character !== undefined) out.character = str(o.character);
  if (o.width !== undefined) out.width = int(o.width);
  if (o.height !== undefined) out.height = int(o.height);
  if (o.size !== undefined) {
    const m = String(o.size).match(/(\d{3,4})\s*[x×*]\s*(\d{3,4})/i);
    if (m) { out.width = parseInt(m[1], 10); out.height = parseInt(m[2], 10); }
  }
  if (o.steps !== undefined) out.steps = int(o.steps);
  if (o.cfg !== undefined) out.cfg = flt(o.cfg);
  if (o.sampler_name !== undefined) out.sampler_name = str(o.sampler_name).toLowerCase();
  if (o.scheduler !== undefined) out.scheduler = str(o.scheduler).toLowerCase();
  if (o.face_redraw !== undefined) out.face_redraw = /^(1|true|yes|y|on)$/i.test(String(o.face_redraw).trim());
  if (o.face_strength !== undefined) out.face_strength = flt(o.face_strength);
  if (o.face_prompt !== undefined) out.face_prompt = str(o.face_prompt);
  if (o.face_model !== undefined) out.face_model = str(o.face_model);
  if (o.box !== undefined) out.box = str(o.box);
  if (o.loras !== undefined) out.loras = qgParseLoras(o.loras);
  if (o.civitai !== undefined) out.civitai = qgCivitaiMode(o.civitai);
  Object.keys(out).forEach((k) => { if (out[k] === undefined) delete out[k]; });
  return out;
}

/** Turn a file's text into { items, defaults, warns }. Throws a plain-words Error when it cannot. */
function qgParseImport(fileName, rawText) {
  const name = String(fileName || "").toLowerCase();
  const text = String(rawText || "").replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  const rawItems = []; let defaults = {};
  if (name.endsWith(".json")) {
    let data;
    try { data = JSON.parse(text); } catch (e) { throw new Error("That file is not valid JSON (" + e.message + ")."); }
    let list = data;
    if (data && !Array.isArray(data) && typeof data === "object") {
      if (data.defaults && typeof data.defaults === "object") defaults = qgNormalize(data.defaults);
      list = data.jobs || data.prompts || null;
    }
    if (!Array.isArray(list)) throw new Error('The JSON must be a list of prompts, or {"defaults": {...}, "jobs": [...]}.');
    list.forEach((it) => {
      if (typeof it === "string") rawItems.push({ prompt: it });
      else if (it && typeof it === "object") rawItems.push(it);
    });
  } else if (name.endsWith(".csv")) {
    const rows = qgParseCsv(text);
    if (rows.length < 1) throw new Error("The CSV is empty.");
    const head = rows[0].map((h) => qgCanonField(h));
    const hasHead = head.includes("prompt");
    rows.slice(hasHead ? 1 : 0).forEach((r) => {
      const o = {};
      if (hasHead) head.forEach((c, i) => { if (c && r[i] !== undefined) o[c] = r[i]; });
      else o.prompt = r[0];
      rawItems.push(o);
    });
  } else {
    const lines = text.split("\n").filter((l) => !/^\s*#/.test(l));
    const body = lines.join("\n");
    let blocks;
    if (/^\s*(-{3,}|={3,})\s*$/m.test(body)) blocks = body.split(/^\s*(?:-{3,}|={3,})\s*$/m);
    else if (/\n\s*\n/.test(body.trim())) blocks = body.trim().split(/\n\s*\n/);
    else blocks = body.split("\n");                      // one prompt per line
    blocks.forEach((blk) => {
      const o = {}; const rest = []; let isDefaults = false;
      blk.split("\n").forEach((ln) => {
        const m = ln.match(/^\s*([A-Za-z_ -]+?)\s*[:=]\s*(.*)$/);
        const canon = m ? qgCanonField(m[1]) : null;
        const key = m ? m[1].trim().toLowerCase() : "";
        const started = rest.some((x) => String(x).trim() !== "");   // blank lines before the first words do not count
        if (m && !started && key === "defaults") { isDefaults = true; }
        else if (m && !started && canon) {
          // a prompt line that merely contains "name:" is not a field: only known field names count, and only at the top
          if (canon === "prompt") rest.push(m[2]); else o[canon] = m[2];
        } else rest.push(ln);
      });
      const promptText = rest.join(" ").replace(/\s+/g, " ").trim();
      if (isDefaults) { defaults = Object.assign(defaults, qgNormalize(o)); return; }
      if (promptText) o.prompt = promptText;
      if (Object.keys(o).length) rawItems.push(o);
    });
  }
  const items = []; const warns = [];
  rawItems.forEach((r) => {
    const n = qgNormalize(r);
    if (!n.prompt) { warns.push("an entry with no prompt was skipped"); return; }
    items.push(n);
  });
  return { items, defaults, warns };
}

/** Item over file defaults. A missing field falls through; loras given as [] means "none". */
function qgMerge(def, it) {
  const out = Object.assign({}, def);
  Object.entries(it).forEach(([k, v]) => { if (v !== undefined && v !== null) out[k] = v; });
  return out;
}

/* ── Which render box runs each prompt ───────────────────────────────────
 * A prompt may carry a "box" field (a box id or name). No box field = the
 * box picked in the Render box bar. A job is PINNED to its box, so the other
 * box never takes it.
 *
 * Safety rule (edit this table to change it): model families a box must NOT
 * be given. Empty by default: every box runs everything. Example entry:
 *   box2: { krea2: "Krea 2 cannot run on this box" },
 * A refused prompt is skipped, never queued. */
const QG_BOX_BLOCK = {            // keyed by the box id from Settings > Render boxes
};

/** A box id or name -> a box id, or null if no such box. */
function qgBoxId(text) {
  const t = String(text || "").trim().toLowerCase();
  if (!t) return null;
  const list = (_instAll && _instAll.instances) || [];
  const hit = list.find((i) => String(i.id).toLowerCase() === t) ||
              list.find((i) => String(i.name || "").toLowerCase().includes(t));
  if (hit) return hit.id;
  return list.length ? null : t;    // box list not loaded yet: trust the text
}

/** Decide the box for one prompt and whether that box may run it. */
function qgBoxCheck(it, pageCk) {
  const ck = it.checkpoint || pageCk || "";
  const prof = ck ? ((window.__archByName || {})[ck] || inferProfileFromModel(ck) || null) : null;
  const explicit = it.box !== undefined && it.box !== "";
  // No box on the prompt: a box tab means that box; "All boxes" means the shared line (no single box, so no box rule).
  const box = explicit ? qgBoxId(it.box) : (_qgView || null);
  let blocked = null;
  if (explicit && !box) blocked = `no box called "${it.box}"`;
  else blocked = qgBlockReason(box, prof);
  return { box, prof, explicit, blocked };
}

/** Why this box refuses this model family, or null. The rules only apply when
 *  there is more than one box: a lone machine must be able to run anything. */
function qgBlockReason(box, prof) {
  if (!box || !prof) return null;
  const list = (_instAll && _instAll.instances) || [];
  if (list.filter((i) => i.enabled !== false).length < 2) return null;
  return (QG_BOX_BLOCK[box] && QG_BOX_BLOCK[box][prof]) || null;
}

function qgKnownNames(sel) {
  return new Set([...document.querySelectorAll(sel)].map((o) => String(o.value || o.textContent || "").trim().toLowerCase()).filter(Boolean));
}

/** Plain-words problems with the names in the file (never blocks: the Forge may know names this page has not listed). */
function qgImportChecks(merged) {
  const warns = [];
  const ck = qgKnownNames("#qgCkpt option");
  const unknownCk = {};
  const lo = qgKnownNames("#qgLoraList option");
  const unknownLo = {};
  merged.forEach((m) => {
    if (m.checkpoint && ck.size && !ck.has(m.checkpoint.toLowerCase())) unknownCk[m.checkpoint] = (unknownCk[m.checkpoint] || 0) + 1;
    (m.loras || []).forEach((l) => {
      const n = l.name.toLowerCase().replace(/\.(safetensors|pt|ckpt)$/, "");
      const found = [...lo].some((x) => x === n || x.replace(/\.(safetensors|pt|ckpt)$/, "") === n);
      if (lo.size && !found) unknownLo[l.name] = (unknownLo[l.name] || 0) + 1;
    });
  });
  Object.entries(unknownCk).forEach(([k, n]) => warns.push(`model "${k}" is not in this page's model list (${n} prompt(s)); tick "Show all" or check the spelling`));
  Object.entries(unknownLo).forEach(([k, n]) => warns.push(`LoRA "${k}" is not in the current LoRA list (${n} prompt(s))`));
  return warns;
}

function qgImportRender(info, fileName) {
  const st = $("#qgImportStatus"), pv = $("#qgImportPreview"), go = $("#btnQgImportGo");
  const per = Math.max(1, Math.min(32, parseInt(($("#qgCount") && $("#qgCount").value) || "1", 10) || 1));
  if (!info || !info.items.length) {
    _qgImportItems = []; _qgImportFileName = "";
    if (go) { go.disabled = true; go.textContent = "Queue all"; }
    _qgSyncJailBtn();
    if (st) st.textContent = "";
    if (pv) pv.textContent = info ? "No prompts found in " + fileName + "." : "";
    return;
  }
  _qgImportItems = info.items.map((it) => qgMerge(info.defaults || {}, it));
  _qgImportFileName = fileName;
  const imgs = _qgImportItems.reduce((a, it) => a + (it.count || per), 0);
  // which box runs each prompt, and which ones a box refuses
  const pageCkForBox = $("#qgCkpt") ? $("#qgCkpt").value : "";
  const boxChecks = _qgImportItems.map((it) => qgBoxCheck(it, pageCkForBox));
  const blockedN = boxChecks.filter((c) => c.blocked).length;
  const okN = _qgImportItems.length - blockedN;
  if (go) {
    go.disabled = okN === 0;
    go.textContent = blockedN
      ? `Queue ${okN} of ${_qgImportItems.length} (${blockedN} blocked)`
      : `Queue all ${_qgImportItems.length} (${imgs} images)`;
  }
  _qgSyncJailBtn();
  if (st) st.textContent = `${fileName}: ${_qgImportItems.length} prompt(s)`;
  const clip = (s) => (s.length > 90 ? s.slice(0, 90) + "…" : s);
  const uniq = (k) => [...new Set(_qgImportItems.map((m) => m[k]).filter(Boolean))];
  const loraSet = [...new Set(_qgImportItems.flatMap((m) => (m.loras || []).map((l) => l.name)))];
  const bits = [];
  if (uniq("checkpoint").length) bits.push("models: " + uniq("checkpoint").join(", "));
  if (loraSet.length) bits.push("LoRAs: " + loraSet.join(", "));
  if (uniq("character").length) bits.push("character folders: " + uniq("character").join(", "));
  const warns = [...new Set((info.warns || []).concat(qgImportChecks(_qgImportItems)))];
  // box summary: "12 → box2 · 1 → local · 1 blocked", then each blocked prompt
  const perBox = {};
  boxChecks.forEach((c) => { if (!c.blocked) { const n = instName(c.box) || "page box"; perBox[n] = (perBox[n] || 0) + 1; } });
  let boxHtml = "";
  if (Object.keys(perBox).length) {
    boxHtml = "<br>🖥 " + Object.entries(perBox).map(([n, c]) => `<strong>${c}</strong> → ${escapeHtml(n)}`).join(" · ") +
      (blockedN ? ` · <strong style="color:var(--danger)">${blockedN} blocked</strong>` : "");
  } else if (blockedN) boxHtml = `<br>🖥 <strong style="color:var(--danger)">${blockedN} blocked</strong>`;
  const blockedLines = [];
  boxChecks.forEach((c, i) => { if (c.blocked && blockedLines.length < 5) blockedLines.push(`prompt ${i + 1}: ${c.blocked}` + (c.box ? ` (${qgBoxShort(c.box)})` : "")); });
  if (blockedN > blockedLines.length) blockedLines.push(`…and ${blockedN - blockedLines.length} more`);
  if (blockedLines.length) boxHtml += `<br>⛔ ${escapeHtml(blockedLines.join(" · "))}. These are skipped, not queued.`;
  if (pv) pv.innerHTML =
    `${_qgImportItems.length} prompt(s), each its own job · ${per} image(s) each unless a prompt sets its own count = <strong>${imgs} images</strong>. ` +
    (bits.length ? escapeHtml(bits.join(" · ")) + ". " : "Everything else uses this page's settings. ") +
    `First: <em>${escapeHtml(clip(_qgImportItems[0].prompt))}</em>` +
    (_qgImportItems.length > 1 ? ` · Last: <em>${escapeHtml(clip(_qgImportItems[_qgImportItems.length - 1].prompt))}</em>` : "") +
    boxHtml +
    (warns.length ? `<br>⚠ ${escapeHtml(warns.join(" · "))}` : "");
}

if ($("#qgImportFile")) {
  $("#qgImportFile").addEventListener("change", async () => {
    const f = $("#qgImportFile").files && $("#qgImportFile").files[0];
    if (!f) { qgImportRender(null, ""); return; }
    try {
      qgImportRender(qgParseImport(f.name, await f.text()), f.name);
    } catch (e) {
      _qgImportItems = [];
      if ($("#btnQgImportGo")) { $("#btnQgImportGo").disabled = true; $("#btnQgImportGo").textContent = "Queue all"; _qgSyncJailBtn(); }
      if ($("#qgImportStatus")) $("#qgImportStatus").textContent = "";
      if ($("#qgImportPreview")) $("#qgImportPreview").textContent = "⚠ " + e.message;
    }
  });
  // the Images box changes the total, so re-count when it moves
  if ($("#qgCount")) $("#qgCount").addEventListener("input", () => {
    if (_qgImportItems.length) qgImportRender({ items: _qgImportItems, defaults: {}, warns: [] }, _qgImportFileName || "file");
  });
}

function qgDownload(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: type || "text/plain" }));
  a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}

if ($("#btnQgImportExample")) {
  $("#btnQgImportExample").onclick = () => {
    qgDownload("quick_conjure_import_template.json", JSON.stringify({
      defaults: {
        checkpoint: "krea_2_anime_v1.4_fp8.safetensors",
        loras: [{ name: "gothgirlface-krea-2-base-epoch-10", weight: 1 }],
        character: "MyCharacter",
        negative: "lowres, blurry, watermark",
        width: 896, height: 1152, steps: 8, cfg: 1,
        count: 1, face_redraw: false,
      },
      jobs: [
        { prompt: "FIRST PROMPT: write the whole prompt here" },
        { prompt: "SECOND PROMPT, with its own settings", count: 3, seed: 12345, loras: [{ name: "another-lora", weight: 0.7 }] },
        { prompt: "THIRD PROMPT, no LoRA, other folder", loras: [], character: "OtherFolder", size: "832x1216" },
      ],
    }, null, 2), "application/json");
  };
}

if ($("#btnQgImportCatalog")) {
  $("#btnQgImportCatalog").onclick = async () => {
    const out = [];
    const opt = (sel) => [...document.querySelectorAll(sel)].map((o) => String(o.value || "").trim()).filter(Boolean);
    out.push("FORGE QUICK CONJURE — what exists on this Forge (use these exact spellings in the import file)", "");
    out.push("PAGE SETTINGS RIGHT NOW (a field left out of the file uses these):");
    out.push(`  checkpoint: ${($("#qgCkpt") || {}).value || "?"}`);
    out.push(`  size: ${($("#qgWidth") || {}).value}x${($("#qgHeight") || {}).value}  steps: ${($("#qgSteps") || {}).value}  cfg: ${($("#qgCfg") || {}).value}  images per prompt: ${($("#qgCount") || {}).value}`);
    out.push(`  character folder: ${($("#qgCharacter") || {}).value || "(none: today's date folder)"}`);
    if ($("#qgPayWrap") && !$("#qgPayWrap").hidden) out.push(`  civitai: ${qgPay()}`);
    out.push(`  LoRAs on the page: ${(typeof _qgLoras !== "undefined" && _qgLoras.length) ? _qgLoras.map((l) => l.name + ":" + l.weight).join(", ") : "(none)"}`);
    out.push(`  negative prompt: ${($("#qgNegative") || {}).value || "(none)"}`, "");
    try {
      const r = await api("/api/generation?filter=all" + instQS("quickgen"));
      out.push("MODELS (the \"checkpoint\" field):");
      (r.checkpoints || []).forEach((n) => out.push("  " + n + ((window.__archByName || {})[n] ? "   [" + (window.__archByName || {})[n] + "]" : "")));
    } catch (e) { out.push("MODELS: could not load (" + e.message + ")"); }
    out.push("");
    try {
      const r = await api("/api/loras/local?profile=all" + instQS("quickgen"));
      const items = (r.compatible && r.compatible.length ? r.compatible : r.loras) || [];
      out.push("LORAS (the \"loras\" field; weight usually 0.5 to 1.0):");
      items.forEach((l) => out.push("  " + (l.name || l.filename || l) + (l.family ? "   [" + l.family + "]" : "") + (l.default_weight != null ? "   default weight " + l.default_weight : "")));
    } catch (e) { out.push("LORAS: could not load (" + e.message + ")"); }
    out.push("");
    const chars = opt("#qgCharacterList option");
    out.push("CHARACTER FOLDERS (the \"character\" field; blank = today's date folder):");
    (chars.length ? chars : ["(none listed yet; any new name makes a new folder)"]).forEach((c) => out.push("  " + c));
    out.push("");
    out.push("RESOLUTION PRESETS (the \"size\" field, width x height):");
    opt("#qgResPreset option").forEach((p) => out.push("  " + p));
    qgDownload("forge_model_and_lora_list.txt", out.join("\n") + "\n");
  };
}

if ($("#btnQgImportGo")) {
  // jail = true: every job is created already parked in the Jail (it runs only when released)
  // rush = true: every prompt to the FRONT of the line, in the file's order.
  // Each rushed call lands at the very front, so prompts go LAST first; an
  // older server ignores "front", so the jobs are moved up afterwards instead.
  const qgImportRun = async (jail, rush) => {
    rush = !!rush && !jail;
    // An old server would ignore the jail flag and queue everything live. Refuse instead.
    if (jail && (window.__vidqMeta || {}).jail_minutes == null) {
      skToast("The Jail is not live yet. The Forge needs a restart first.", "bad");
      return;
    }
    const allItems = _qgImportItems.slice();
    if (!allItems.length) return;
    const pageCk = $("#qgCkpt") ? $("#qgCkpt").value : "";
    // box check: a prompt its box refuses (see QG_BOX_BLOCK) is skipped, never queued
    const checks = allItems.map((it) => qgBoxCheck(it, pageCk));
    const items = allItems.filter((_, i) => !checks[i].blocked);
    const boxOf = new Map(items.map((it, i) => [it, checks[allItems.indexOf(it)]]));
    const skippedN = allItems.length - items.length;
    if (!items.length) { skToast(`Nothing queued: all ${skippedN} prompt(s) are blocked by the box check`, "bad"); return; }
    const profOf = (ck) => (window.__archByName || {})[ck] || inferProfileFromModel(ck) || currentImageProfile();
    // every different model family on every box may need an engine switch: ask once per pair, before anything is queued
    const pairs = [...new Set(items.map((it) => profOf(it.checkpoint || pageCk) + "|" + (boxOf.get(it).box || "")))];
    // jailed jobs do not render now, so there is no engine switch or Hermes check to ask about
    if (!jail) for (const p of pairs) { const [f, b] = p.split("|"); if (!(await confirmEngineSwitch(f, b || instanceForTab("quickgen")))) return; }
    if (!jail) await hermesGate();
    const go = $("#btnQgImportGo"), st = $("#qgImportStatus"), fileEl = $("#qgImportFile");
    go.disabled = true;
    if ($("#btnQgImportJail")) $("#btnQgImportJail").disabled = true;
    if ($("#btnQgImportRush")) $("#btnQgImportRush").disabled = true;
    const per = Math.max(1, Math.min(32, parseInt(($("#qgCount") && $("#qgCount").value) || "1", 10) || 1));
    const seedRaw = ($("#qgSeed") && $("#qgSeed").value || "").trim();
    const fr = $("#qgFaceRedraw");
    const ids = []; let okN = 0, imgs = 0, failN = 0, firstErr = "", lastBid = null;
    const order = items.map((_, k) => (rush ? items.length - 1 - k : k));
    const idsBy = new Map(); let serverRushed = true;
    for (let n = 0; n < order.length; n++) {
      const i = order[n];
      const it = items[i];
      const ck = it.checkpoint || pageCk || null;
      const prof = ck ? ((window.__archByName || {})[ck] || inferProfileFromModel(ck) || null) : null;
      const otherModel = it.checkpoint && it.checkpoint !== pageCk;
      const face = it.face_redraw !== undefined ? it.face_redraw : (fr ? fr.checked : false);
      const bx = boxOf.get(it) || {};
      const body = {
        instance: bx.box || instanceForTab("quickgen"),
        face_redraw: face,
        face_strength: face ? (it.face_strength != null ? it.face_strength : parseFloat(($("#qgFaceStrength") || {}).value || "0.45")) : null,
        face_prompt: face ? (it.face_prompt || (($("#qgFacePrompt") || {}).value || "").trim() || null) : null,
        face_checkpoint: face ? (it.face_model || ($("#qgFaceModel") || {}).value || null) : null,
        // a prompt with its own box is PINNED there: load balance must not spread it to the other box
        balance: bx.explicit ? false : qgBalanceOn(),
        jail: !!jail,
        front: rush,
        positive: it.prompt,
        negative: it.negative !== undefined ? it.negative : (($("#qgNegative") && $("#qgNegative").value) || "").trim(),
        checkpoint: ck,
        image_profile: prof,
        // a different model gets that family's usual CFG unless the file says otherwise (Krea 2 wants 1, the rest 4)
        cfg: it.cfg != null ? it.cfg : (otherModel && prof ? cfgForProfile(prof) : (parseFloat($("#qgCfg").value) || null)),
        // the prompt's own sampler / scheduler, else (another model) that family's pair, else the page's
        sampler_name: it.sampler_name || (otherModel && qgSamplingFor(prof) ? qgSamplingFor(prof).sampler_name : (($("#qgSampler") || {}).value || null)),
        scheduler: it.scheduler || (otherModel && qgSamplingFor(prof) ? qgSamplingFor(prof).scheduler : (($("#qgScheduler") || {}).value || null)),
        steps: it.steps != null ? it.steps : (parseInt($("#qgSteps").value, 10) || null),
        width: it.width != null ? it.width : (parseInt($("#qgWidth").value, 10) || null),
        height: it.height != null ? it.height : (parseInt($("#qgHeight").value, 10) || null),
        character_name: it.character !== undefined ? it.character : (($("#qgCharacter") && $("#qgCharacter").value) || "").trim(),
        count: it.count || per,
        lora_names: (it.loras !== undefined ? it.loras : _qgLoras).map((l) => `${l.name}::${l.weight}`),
        seed: it.seed != null ? it.seed : ((seedRaw === "" || seedRaw === "-1") ? null : parseInt(seedRaw, 10)),
        civitai: it.civitai || qgPay(),
      };
      if (st) st.textContent = `${rush ? "Rushing" : "Queueing"} ${n + 1} / ${items.length}…`;
      try {
        const r = await api("/api/quickgen", { method: "POST", body: JSON.stringify(body) });
        (r.job_ids || (r.job_id ? [r.job_id] : [])).forEach((x) => ids.push(x));
        if (rush) {
          idsBy.set(i, r.job_ids || (r.job_id ? [r.job_id] : []));
          if (!r.front) serverRushed = false;
        }
        lastBid = r.batch || lastBid;
        okN++; imgs += r.count || body.count;
      } catch (e) {
        failN++; if (!firstErr) firstErr = `prompt ${i + 1}: ${e.message}`;
      }
    }
    if (rush && !serverRushed && idsBy.size) {
      if (st) st.textContent = "Moving the jobs to the front…";
      const ordered = [];
      for (let k = 0; k < items.length; k++) (idsBy.get(k) || []).forEach((x) => ordered.push(x));
      await qgRushFallback(ordered);
    }
    // track the whole import so the status line counts it
    if (ids.length && !jail) {
      _qgJobId = ids[0]; _qgJobCount = imgs; _qgJobIds = ids.length > 1 ? ids : null;
      _qgBatch = { ids, bid: lastBid, t0: Date.now(), count: imgs, by: {} };
      saveQgBatch();
      startGenPoll();
    }
    const msg = `${jail ? "Put in jail:" : (rush ? "⚡ Rushed to the front:" : "Queued")} ${okN} prompt(s) = ${imgs} image(s)` + (skippedN ? ` · ${skippedN} blocked by the box check` : "") + (failN ? ` · ${failN} failed (${firstErr})` : "");
    if (st) st.textContent = msg;
    if ($("#qgStatus")) $("#qgStatus").textContent = msg;
    skToast(msg, failN ? "bad" : "ok");
    if (failN === 0) { _qgImportItems = []; if (fileEl) fileEl.value = ""; go.textContent = "Queue all"; go.disabled = true; }
    else go.disabled = false;
    _qgSyncJailBtn();
    if (jail) { try { _qRefresh(); } catch (_) {} }
  };
  $("#btnQgImportGo").onclick = () => qgImportRun(false);
  if ($("#btnQgImportJail")) $("#btnQgImportJail").onclick = () => qgImportRun(true);
  if ($("#btnQgImportRush")) $("#btnQgImportRush").onclick = () => qgImportRun(false, true);
}

/** The "Queue all to jail" button follows the "Queue all" button: on when there is something to queue. */
function _qgSyncJailBtn() {
  const go = $("#btnQgImportGo"), jb = $("#btnQgImportJail");
  if (!go || !jb) return;
  jb.disabled = go.disabled;
  jb.style.display = _qCanReorder() ? "" : "none";    // owner only
  const rb = $("#btnQgImportRush");
  if (rb) {
    rb.disabled = go.disabled;
    rb.style.display = _qCanReorder() ? "" : "none";  // moving jobs to the front = owner only
  }
}

// Quick Conjure's own job, so its status line can follow the real state.
var _qgJobId = null;
var _qgJobCount = 1;
var _qgJobIds = null;   // balanced batch: every job id in it
// The whole batch, remembered across F5 so the stats popup survives a
// refresh. by{} fills as each job finishes — done entries age out of the
// queue snapshot, so waiting until the end would lose the early ones.
var _qgBatch = null;    // {ids:[], t0:ms, count:N, by:{jobId:{inst,ok}}}

function saveQgBatch() {
  try {
    if (_qgBatch) localStorage.setItem("pf_qg_batch", JSON.stringify(_qgBatch));
    else localStorage.removeItem("pf_qg_batch");
  } catch (_) {}
}

(function restoreQgBatch() {
  try {
    const b = JSON.parse(localStorage.getItem("pf_qg_batch") || "null");
    if (b && Array.isArray(b.ids) && b.ids.length) {
      _qgBatch = b;
      _qgJobId = b.ids[0];
      _qgJobIds = b.ids.length > 1 ? b.ids : null;
      _qgJobCount = b.count || b.ids.length;
      startGenPoll();
    }
  } catch (_) {}
})();

/** Quick Conjure's batch summary — same popup, plus the worker breakdown.
 *
 *  The SERVER's ledger is the truth: it recorded every job's box and finish
 *  time as it happened. The page's own tally is only the fallback for
 *  batches submitted before the ledger existed. */
async function showQgDonePopup(b, doneN, failed, soloJob) {
  // RETIRED: replaced by the session report (checkSessionReport), which
  // counts the WHOLE queue drain instead of one batch. Kept as a no-op so
  // its old callers don't error — and so its "no image produced" card can
  // never orphan onto the results page again.
  return;
  /* eslint-disable no-unreachable */
  if (b && b.bid) {
    try {
      const s = await api("/api/quickgen/batch/" + encodeURIComponent(b.bid));
      if (s && (s.done || s.failed)) {
        showRunDonePopup({
          status: s.done ? "done" : "failed",
          started_at: s.started,
          finished_at: s.ended,
          completed_images: s.done,
          failed_images: s.failed,
          finished_images: window.__lastFinishedList || [],
          workers: s.workers || [],
        });
        return;
      }
    } catch (_) { /* ledger missing — fall back to the page's tally */ }
  }
  let workers = [];
  if (soloJob) {
    workers = [{ name: instName(soloJob.instance), count: doneN }];
  } else if (b) {
    const counts = {};
    Object.values(b.by || {}).forEach((v) => {
      if (v.ok) counts[v.inst] = (counts[v.inst] || 0) + 1;
    });
    workers = Object.keys(counts)
      .map((iid) => ({ name: instName(iid), count: counts[iid] }))
      .sort((x, y) => y.count - x.count);
  }
  // The clock: first item entering the queue → the LAST item completing.
  const ends = (b ? Object.values(b.by || {}) : [])
    .map((v) => v.t).filter(Boolean);
  let endAt = ends.length ? Math.max(...ends) : Date.now() / 1000;
  if (soloJob && soloJob.ended) endAt = soloJob.ended;
  try {
    showRunDonePopup({
      status: doneN ? "done" : "failed",
      started_at: b && b.t0 ? b.t0 / 1000 : null,
      finished_at: b && b.t0 ? endAt : null,
      completed_images: doneN,
      failed_images: failed,
      finished_images: window.__lastFinishedList || [],
      workers,
    });
  } catch (_) {}
}

/** Keep #qgStatus in step with the queue instead of freezing at submit. */
function updateQgStatus() {
  const st = $("#qgStatus");
  if (!st || !_qgJobId) return;
  // Balanced batch: ONE line, batch-level, same wording as solo. "4 of 10
  // left" always means images remaining from what the button submitted.
  if (_qgJobIds && _qgJobIds.length > 1) {
    const q = window.__vidq || [];
    const mine = q.filter((x) => _qgJobIds.includes(x.id));
    const b = _qgBatch;
    // Record every finish AS IT LANDS — done entries age out of the queue
    // snapshot (only the last 20 are kept), so an end-of-batch tally would
    // lose the early jobs' boxes.
    if (b) {
      mine.forEach((x) => {
        if (!b.by[x.id] && (x.status === "done" || x.status === "error")) {
          b.by[x.id] = {
            inst: x.instance || "?",
            ok: x.status === "done",
            // when THIS job finished — the batch clock stops at the last one
            t: x.ended || Date.now() / 1000,
          };
        }
      });
      // A job we never saw finish AND that is gone from the snapshot was
      // trimmed while this page was closed — count it, box unknown. Only
      // once the snapshot demonstrably knows about this batch, so a stale
      // pre-submit snapshot cannot declare the batch over.
      if (q.length && (mine.length || Object.keys(b.by).length)) {
        _qgJobIds.forEach((id) => {
          if (!b.by[id] && !q.some((x) => x.id === id)) {
            b.by[id] = { inst: "?", ok: true };
          }
        });
      }
      saveQgBatch();
    }
    if (!mine.length && !(b && Object.keys(b.by).length)) return;
    const total = _qgJobIds.length;
    const rec = b ? Object.values(b.by) : [];
    const doneN = b ? rec.filter((v) => v.ok).length
                    : mine.filter((x) => x.status === "done").length;
    const failed = b ? rec.length - doneN
                     : mine.filter((x) => x.status === "error").length;
    const boxes = new Set(mine.filter((x) => x.status === "running")
                              .map((x) => x.instance)).size;
    const left = total - doneN - failed;
    if (left <= 0) {
      st.textContent = failed
        ? `Done — ${doneN} of ${total} (${failed} failed)`
        : `Done — ${total} image(s)`;
      showQgDonePopup(b, doneN, failed);
      _qgJobId = null; _qgJobIds = null; _qgBatch = null; saveQgBatch();
    } else {
      st.textContent = `Conjuring — ${left} of ${total} left` +
        (boxes > 1 ? ` · ${boxes} boxes working` : "");
    }
    return;
  }
  const j = (window.__vidq || []).find((x) => x.id === _qgJobId);
  if (!j) return;                       // aged out of the queue — leave the text
  if (j.status === "queued") {
    const ahead = (window.__vidq || []).filter(
      (x) => x.status === "queued" && x.submitted < j.submitted).length;
    st.textContent = ahead > 0
      ? `Queued (${ahead} ahead) — ${_qgJobCount} image(s)`
      : `Next up — ${_qgJobCount} image(s)`;
  } else if (j.status === "running") {
    // Count down as each image lands. completed_images/total_images come from
    // the board and tick per image, not per job.
    const g = window.__lastProgress || {};
    const total = Number(g.total_images) || _qgJobCount;
    const doneN = Math.min(total, Number(g.completed_images) || 0);
    const left = Math.max(0, total - doneN);
    st.textContent = left === total
      ? `Conjuring ${total} image(s)…`
      : `Conjuring — ${left} of ${total} left…`;
  } else if (j.status === "done") {
    st.textContent = `Done — ${_qgJobCount} image(s)`;
    showQgDonePopup(_qgBatch, _qgJobCount, 0, j);
    _qgJobId = null; _qgBatch = null; saveQgBatch();
  } else if (j.status === "error") {
    st.textContent = "Failed: " + String(j.error || "unknown").slice(0, 70);
    showQgDonePopup(_qgBatch, 0, _qgJobCount, j);
    _qgJobId = null; _qgBatch = null; saveQgBatch();
  } else if (j.status === "cancelled") {
    st.textContent = "Cancelled";
    _qgJobId = null; _qgBatch = null; saveQgBatch();
  }
}

// Mirror the global gen board's preview + finished strip into Quick Conjure
/** Fetch the finished list, then redraw the Quick Conjure strip.
 *
 *  mirrorQuickGen is a renderer over window.__lastFinishedList; only the gen
 *  progress poll fills that, and it stops on "done". After-gen refreshes must
 *  therefore fetch for themselves or they redraw stale data forever. */
async function reloadFinishedStrip() {
  try {
    const p = await api("/api/gen/progress");
    applyGenProgress(p);
  } catch (_) {
    /* transient - mirror what we have and let the retry loop come back */
  }
  mirrorQuickGen();
}

function mirrorQuickGen(p) {
  updateQgStatus();
  const qImg = $("#qgPreviewImg");
  const qPh = $("#qgPreviewPlaceholder");
  const gImg = $("#genPreviewImg");
  if (qImg && gImg) {
    if (gImg.src && !gImg.hidden) {
      qImg.src = gImg.src; qImg.hidden = false; qImg.removeAttribute("hidden");
      if (qPh) qPh.setAttribute("hidden", "");
    } else {
      qImg.hidden = true; qImg.setAttribute("hidden", ""); qImg.removeAttribute("src");
      if (qPh) { qPh.hidden = false; qPh.removeAttribute("hidden"); }
    }
  }
  const root = $("#qgFinishedScroll");
  if (!root) return;
  const items = (window.__lastFinishedList || [])
    .filter((it) => !_finishedHiddenKeys.has(finishedKeyNorm(it)))
    .slice().reverse();
  if ($("#qgFinishedCount")) $("#qgFinishedCount").textContent = String(items.length);
  const sig = items.map((it) => (it.rel_path || it.path || "") + ":" + (it.v || "")).join("|");
  if (root.dataset.sig === sig) return;
  root.dataset.sig = sig;
  if (!items.length) {
    // The live board empties the moment a run ends. That is not "no history",
    // it just means nothing is rendering — so show the real recent conjures
    // instead of wiping the strip.
    qgShowHistory();
    return;
  }
  _qgHistoryShown = false;
  root.innerHTML = items.map((it, idx) => {
    const url = finishedFileUrl(it);
    const cap = escapeHtml(it.label || `${it.job_id || "?"}/${it.seed_index ?? 0}`);
    return url
      ? `<div class="gen-finished-item" data-idx="${idx}" title="${cap}"><img src="${escapeHtml(thumbUrl(url))}" loading="lazy" alt="${cap}" onerror="pfImgRetry(this)" /></div>`
      : "";
  }).join("");
  root.querySelectorAll(".gen-finished-item").forEach((el) => {
    const it = items[parseInt(el.dataset.idx, 10)];
    // Left click: expand. Right click: the same menu the gallery uses, so
    // Copy prompt / Download / Destroy work here too.
    el.addEventListener("click", () => {
      const u = finishedFileUrl(it);
      if (u) openImageLightbox(u, it.label || "");
    });
    el.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      showImgCtxMenu(ev, it, "finished");
    });
  });
}

// ▶ Run queue: release the held line
if ($("#btnStartQueue")) {
  $("#btnStartQueue").onclick = async () => {
    try {
      await api("/api/video/queue/resume", { method: "POST", body: "{}" });
      if ($("#genLog"))
        $("#genLog").textContent += "▶ Queue released — rendering in order.\n";
      startGenPoll();
    } catch (e) {
      alert("Start failed: " + e.message);
    }
  };
}

// ── SFW/NSFW checkpoint switch (LTX Anim + Text→Video) ──────────────
function initSfwSwitch(id, storeKey) {
  const el = $("#" + id);
  if (!el) return;
  const set = (nsfw) => {
    el.classList.toggle("nsfw-on", nsfw);
    localStorage.setItem(storeKey, nsfw ? "1" : "0");
  };
  set(localStorage.getItem(storeKey) !== "0"); // default: NSFW (current behavior)
  el.onclick = () => set(!el.classList.contains("nsfw-on"));
}
function sfwIsNsfw(id) {
  const el = $("#" + id);
  return !el || el.classList.contains("nsfw-on");
}
initSfwSwitch("t2vSfwSwitch", "pf_t2v_nsfw");
initSfwSwitch("ltxSfwSwitch", "pf_ltx_nsfw");

// ── Segmented LTX progress bar (shared by LTX Anim + Text→Video) ────
function renderSegBar(root, p) {
  if (!root) return;
  if (!root.dataset.built) {
    root.innerHTML = (p.segments || [])
      .map(
        (s) => `<div class="seg" data-key="${s.key}" style="flex:${s.weight}">
          <div class="seg-fill"></div>
          <span class="seg-label">${s.label}</span>
          <span class="seg-check">✓</span>
        </div>`
      )
      .join("");
    root.dataset.built = "1";
  }
  (p.segments || []).forEach((s) => {
    const seg = root.querySelector(`.seg[data-key="${s.key}"]`);
    if (!seg) return;
    seg.classList.toggle("seg-done", s.state === "done");
    seg.classList.toggle("seg-active", s.state === "active");
    const f = seg.querySelector(".seg-fill");
    if (f) f.style.width = Math.round(100 * s.frac) + "%";
  });
}

function segPhaseText(p) {
  const names = {
    engine: "Summoning the engine…",
    load: "Loading the video model…",
    sample: `Sampling ${p.value}/${p.max || "?"}…`,
    decode: `Weaving frames ${p.value}/${p.max || "?"}…`,
    save: "Saving…",
  };
  return names[p.segment] || "Rendering…";
}

// chips showing the shared video queue on both tabs
/** The Queue tab: live preview, finished strip, and a real row per job
 *  with its own cancel — the chips elsewhere are too small to aim at. */
const _QKIND = { img: "🎨 image", edit: "✏️ edit", i2v: "🎞 video",
                 t2v: "📝 text→video", story: "🎬 story", grow: "🔎 grow",
                 vprompt: "✍ prompt" };

/** A held queue must be obvious from ANY tab.
 *
 *  After a restart (or a power cut) the queue pauses itself on purpose and
 *  waits for Resume. The old banner was removed by request, so the only
 *  signal left was a pulse on one button on one tab — and a full queue sat
 *  there doing nothing. This is a small, dismissable bar that follows you,
 *  with the Resume button right on it. */
function renderHeldBar() {
  const meta = window.__vidqMeta || {};
  const waiting = (window.__vidq || []).filter((j) => j.status === "queued").length;
  const held = !!meta.paused && waiting > 0;
  let bar = document.getElementById("queueHeldBar");
  if (!held) { if (bar) bar.remove(); return; }
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "queueHeldBar";
    bar.style.cssText =
      "background:#7a5a1a;color:#fff;padding:.5rem .9rem;font-size:.9rem;" +
      "display:flex;gap:.75rem;align-items:center;justify-content:center;flex-wrap:wrap";
    const stack = document.querySelector(".app-header-stack");
    if (stack) stack.appendChild(bar); else document.body.prepend(bar);
  }
  const reason = String(meta.pause_reason || "the queue is paused");
  bar.innerHTML =
    `<span>⏸ <strong>${waiting}</strong> job(s) waiting — ${escapeHtml(reason)}</span>` +
    `<button type="button" id="heldResumeBtn" class="primary" ` +
    `style="padding:.2rem .8rem">▶ Resume</button>`;
  const b = bar.querySelector("#heldResumeBtn");
  if (b) {
    b.onclick = async () => {
      b.disabled = true;
      try {
        await api("/api/video/queue/resume", { method: "POST" });
        skToast("Queue running", "ok");
        bar.remove();
      } catch (e) {
        skToast("Resume failed: " + e.message, "bad");
        b.disabled = false;
      }
    };
  }
}

/* ── Queue tab: reorder by dragging, or by typing the number ───────────
 * The number is the place in the WAITING line. 1 means first in line, right
 * behind the picture that is rendering now; it never kicks the running job out.
 * People who are not the owner cannot reorder (it would let them jump the line). */
function _qCanReorder() {
  const r = document.body.dataset.role;
  return r !== "user";
}

async function _qMove(body) {
  window.__qDrag = false;
  try {
    await api("/api/video/queue/reorder", { method: "POST", body: JSON.stringify(body) });
  } catch (e) {
    skToast("Could not move it: " + e.message, "bad");
  }
  try { await vqFetch(true); } catch (_) {}
  renderQueueTab();
}

/** Typing in a number box (or dragging a row) must not be wiped by the poll. */
function _qRowsBusy(rows) {
  if (window.__qDrag) return true;
  const a = document.activeElement;
  return !!(a && rows.contains(a) && a.classList && (a.classList.contains("q-pos") || a.classList.contains("q-sel")));
}

function _wireQueueReorder(rows) {
  // Wired once on the list itself, so rows drawn later (when you scroll) work too.
  if (!_qCanReorder() || rows.__reorderWired) return;
  rows.__reorderWired = true;
  const rowOf = (e) => {
    const r = e.target && e.target.closest ? e.target.closest(".queue-row") : null;
    return r && rows.contains(r) ? r : null;
  };
  const clearMarks = () => rows.querySelectorAll(".q-drop-before, .q-drop-after, .q-dragging").forEach(
    (r) => r.classList.remove("q-drop-before", "q-drop-after", "q-dragging"));
  const posOf = (e) => {
    const t = e.target;
    return t && t.matches && t.matches("input.q-pos") && rows.contains(t) ? t : null;
  };
  rows.addEventListener("keydown", (e) => {
    const inp = posOf(e);
    if (!inp) return;
    if (e.key === "Enter") { e.preventDefault(); inp.blur(); }
    if (e.key === "Escape") { inp.value = inp.defaultValue; inp.blur(); }
  });
  rows.addEventListener("change", (e) => {
    const inp = posOf(e);
    if (!inp) return;
    const orig = inp.defaultValue;
    const want = parseInt(inp.value, 10);
    if (!(want >= 1) || String(want) === orig) { inp.value = orig; return; }
    // Work out "which waiting job do I go in front of" here, so this also
    // works against a server that only knows before_id. N = place in the
    // WAITING line (1 = next up); past the end means last. Counted from the
    // whole line, not just the rows drawn on screen.
    const others = vqWaitingIds().filter((id) => id !== inp.dataset.id);
    _qMove({ job_id: inp.dataset.id, before_id: want <= others.length ? others[want - 1] : null });
  });
  rows.addEventListener("dragstart", (e) => {
    const row = rowOf(e);
    if (!row || !row.matches('[draggable="true"]')) return;
    window.__qDrag = true;
    row.classList.add("q-dragging");
    e.dataTransfer.effectAllowed = "move";
    try { e.dataTransfer.setData("text/plain", row.dataset.id); } catch (_) {}
  });
  rows.addEventListener("dragend", () => { window.__qDrag = false; clearMarks(); });
  // A row dragged off screen is no longer drawn, so its "drag ended" can be lost.
  // The first mouse move after the drag clears it.
  document.addEventListener("mousemove", (e) => {
    if (window.__qDrag && !e.buttons) { window.__qDrag = false; clearMarks(); }
  }, { passive: true });
  rows.addEventListener("dragover", (e) => {
    if (!window.__qDrag) return;
    // Near the top or bottom edge: scroll the list, so a row can go anywhere in it.
    const box = rows.getBoundingClientRect(), edge = 48;
    if (e.clientY < box.top + edge) rows.scrollTop -= Math.ceil((box.top + edge - e.clientY) / 2);
    else if (e.clientY > box.bottom - edge) rows.scrollTop += Math.ceil((e.clientY - (box.bottom - edge)) / 2);
    const row = rowOf(e);
    if (!row || !row.matches('[draggable="true"]')) return;
    e.preventDefault();
    const r = row.getBoundingClientRect();
    const after = e.clientY > r.top + r.height / 2;
    rows.querySelectorAll(".q-drop-before, .q-drop-after").forEach((x) => {
      if (x !== row) x.classList.remove("q-drop-before", "q-drop-after");
    });
    row.classList.toggle("q-drop-after", after);
    row.classList.toggle("q-drop-before", !after);
  });
  rows.addEventListener("drop", (e) => {
    const row = rowOf(e);
    if (!row) return;
    e.preventDefault();
    const dragId = e.dataTransfer.getData("text/plain");
    const r = row.getBoundingClientRect();
    const after = e.clientY > r.top + r.height / 2;
    clearMarks();
    if (!dragId || dragId === row.dataset.id) { window.__qDrag = false; return; }
    let before = null;
    if (after) {
      // the next waiting job that is not the one being moved — from the whole
      // line, so dropping below the last drawn row does not send it to the end
      const ids = vqWaitingIds();
      const i = ids.indexOf(row.dataset.id);
      const nxt = i >= 0 ? ids.slice(i + 1).find((x) => x !== dragId) : null;
      before = nxt || null;
    } else {
      before = row.dataset.id;
    }
    _qMove({ job_id: dragId, before_id: before });
  });
}

/* ── Which boxes work ──────────────────────────────────────────────────
 * One tick per render box. CivitAI also has SFW / NSFW (which Buzz pays) and
 * shows the Buzz that is left. A box that switched itself off says why. */
let _qBuzz = null;
let _qBuzzAt = 0;

const _qTabOpen = () => { const t = $("#tab-queue"); return !!(t && t.classList.contains("active")); };

/* ── The pictures that are being made now ──────────────────────────────
 * One card for each running picture, in its own shape, with its half-done
 * picture and a percent. The server guesses the percent from the time the last
 * pictures took. */
let _qLiveBusy = false, _qLiveNoRoute = 0;
async function _qLivePoll() {
  const box = $("#queueLive");
  if (!box || _qLiveBusy || document.hidden || !_qTabOpen() || Date.now() - _qLiveNoRoute < 300000) return;
  if (box.hidden && !(window.__vidq || []).some((j) => j.status === "running")) return;
  _qLiveBusy = true;
  try {
    const r = await fetch("/api/gen/live", { credentials: "same-origin" });
    if (r.status === 404 || r.status === 403) _qLiveNoRoute = Date.now();      // an older Forge
    if (r.ok) _qLivePaint((await r.json()).items || []);
  } catch (_) {
  } finally { _qLiveBusy = false; }
}
function _qLivePaint(items) {
  window.__qLiveItems = items;
  const box = $("#queueLive");
  const old = new Map([...box.children].map((el) => [el.dataset.key, el]));
  for (const it of items) {
    const key = `${it.id}/${it.index}`;                    // a new picture starts a new card
    let card = old.get(key);
    if (!card) {
      card = document.createElement("div");
      card.className = "q-live-card wait";                 // black until the first half-done picture
      card.dataset.key = key;
      card.innerHTML = `<div class="q-live-pic"><img alt="" hidden /><span class="q-live-pct"></span></div>
        <div class="gen-bar-track"><div class="gen-bar-fill"></div></div><div class="q-live-name"></div>`;
      box.appendChild(card);
    }
    old.delete(key);
    card.style.setProperty("--r", it.w && it.h ? it.w / it.h : 0.75);
    const pct = Math.floor(it.pct) + "%";
    card.querySelector(".q-live-pct").textContent = pct;
    card.querySelector(".gen-bar-fill").style.width = pct;
    const name = card.querySelector(".q-live-name");
    name.textContent = [it.box, it.total > 1 ? `${it.index}/${it.total}` : "", it.label].filter(Boolean).join(" · ");
    name.title = it.label || "";
    if (it.seq && Number(card.dataset.seq || 0) !== it.seq) {
      card.dataset.seq = it.seq;
      const next = new Image();                            // swap only when it is loaded: no blinking
      next.onload = () => {
        const img = card.querySelector("img");
        if (Number(card.dataset.seq) === it.seq) { img.src = next.src; img.hidden = false; card.classList.remove("wait"); }
      };
      next.src = `/api/gen/live/picture?id=${encodeURIComponent(it.id)}&seq=${it.seq}`;
    }
  }
  old.forEach((el) => el.remove());
  box.hidden = !items.length;
}
setInterval(_qLivePoll, 1000);

async function _qLoadBuzz(force) {
  if (!force && Date.now() - _qBuzzAt < 60000) return;
  _qBuzzAt = Date.now();
  try { _qBuzz = await api("/api/civitai/buzz"); } catch (_) { _qBuzz = null; }
  _qPaintBoxes();
}

function _qPaintBoxes() {
  const el = $("#queueBoxes");
  if (!el) return;
  const boxes = (_vqData && _vqData.boxes) || [];
  el.hidden = !boxes.length;
  if (!boxes.length) return;
  const html = boxes.map((b) => {
    const id = escapeHtml(b.id);
    const pay = !b.paid ? "" : `
      <select data-box-mode="${id}" aria-label="SFW or NSFW">
        <option value="sfw"${b.mode === "sfw" ? " selected" : ""}>SFW</option>
        <option value="nsfw"${b.mode === "nsfw" ? " selected" : ""}>NSFW</option>
      </select>
      <select data-box-slots="${id}" aria-label="Jobs at once">${Array.from({ length: 20 }, (_, i) =>
        `<option value="${i + 1}"${b.slots === i + 1 ? " selected" : ""}>${i + 1} at once</option>`).join("")}</select>` + (!_qBuzz ? "" : ["blue", "green", "yellow"].map((c) =>
        `<span class="q-buzz ${c}">⚡ ${Number(_qBuzz[c] || 0).toLocaleString()}</span>`).join(""));
    return `<div class="q-box${b.on ? " on" : ""}">
      <label><input type="checkbox" data-box-on="${id}"${b.on ? " checked" : ""} /> ${escapeHtml(b.name)}</label>${pay}
      ${b.why ? `<span class="why">${escapeHtml(b.why)}</span>` : ""}</div>`;
  }).join("") + (boxes.length > 1 ? `<button type="button" id="btnQueueRebalance">⚖ Rebalance</button>` : "");
  if (el.__html === html || (el.contains(document.activeElement) && document.activeElement.tagName === "SELECT")) return;
  el.__html = html;
  el.innerHTML = html;
  wireRebalance("#btnQueueRebalance");
  if (boxes.some((b) => b.paid)) _qLoadBuzz();
}

document.addEventListener("change", async (ev) => {
  const t = ev.target;
  const d = (t && t.dataset) || {};
  const id = d.boxOn || d.boxMode || d.boxSlots;
  if (!id) return;
  const body = d.boxOn ? { on: t.checked } : d.boxMode ? { mode: t.value } : { slots: Number(t.value) || 1 };
  t.blur();
  try {
    const r = await api(`/api/instances/${encodeURIComponent(id)}/set`, { method: "POST", body: JSON.stringify(body) });
    const row = ((_vqData && _vqData.boxes) || []).find((b) => b.id === id);
    if (row) Object.assign(row, r.box);
    if (_instAll) _instAllAt = 0;
    _matchedCache = null;
    if (d.boxSlots) skToast("Saved", "ok");
  } catch (e) {
    skToast("Not saved: " + e.message, "err");
  }
  const el = $("#queueBoxes");
  if (el) el.__html = null;
  _qPaintBoxes();
  vqInvalidate();
});

/** "All | box 1 | box 2" chips above the queue rows, each with its waiting count. */
function _qPaintBoxChips(live) {
  const el = $("#queueBoxChips");
  if (!el) return;
  if (!_vqMulti || Object.keys(_vqLanes || {}).length < 2) { el.innerHTML = ""; return; }
  const lanes = Object.entries(_vqLanes);
  if (_qBoxFilter && !lanes.some(([id]) => id === _qBoxFilter)) _qBoxFilter = "";
  const count = (id) => live.filter((j) => (j.instance || _vqDefaultLane) === id).length;
  const chip = (id, label, n) =>
    `<button type="button" class="q-box-chip${_qBoxFilter === id ? " primary" : ""}" data-box="${escapeHtml(id)}">${escapeHtml(label)} <small>${n}</small></button>`;
  el.innerHTML = `<span class="hint">Show:</span> ` + chip("", "All boxes", live.length) +
    lanes.map(([id, name]) => chip(id, name, count(id))).join("");
  el.querySelectorAll(".q-box-chip").forEach((b) => {
    b.onclick = () => {
      _qBoxFilter = b.dataset.box || "";
      try { localStorage.setItem("pf_q_box_filter", _qBoxFilter); } catch (_) {}
      renderQueueTab();
    };
  });
}

/* ── Quick Conjure box views ───────────────────────────────────────────────
 * Tabs across the top of Quick Conjure: All boxes | one tab per box.
 * Picking a box tab points the Render box picker at that box, hides the models
 * that box cannot run, and shows only that box's jobs in the little queue at
 * the bottom of the page. Everything queued from the tab is PINNED to the box.
 * "All boxes" changes nothing: the Render box picker decides, as before. */
var _qgView = "";    // "" = all boxes, else a box id (var: qgBalanceOn reads it from code that can run early)
var _qgSynced = false;
try { _qgView = localStorage.getItem("pf_qg_view") || ""; } catch (_) {}
const QG_FAMILY_NAME = { krea2: "Krea 2", anima: "Anima", fluxkrea2: "Flux Krea", illustrious: "Illustrious / SDXL" };

/** The box's name exactly as set in Settings > Render boxes (falls back to the
 *  queue's lane name, then the id). */
function qgBoxShort(id) {
  const fromSettings = _instAll && (_instAll.instances || []).find((x) => x.id === id);
  return String((fromSettings && fromSettings.name) || (_vqLanes && _vqLanes[id]) || id || "");
}

function _qgLaneId(j) { return j.instance || _vqDefaultLane || ""; }

/** The box "All boxes" sends to: the default lane, else the first box listed. */
function _qgDefaultBox() {
  return _vqDefaultLane || Object.keys(_vqLanes || {})[0] || "";
}

/* Each tab has its OWN fields: both prompts, model, size, steps, CFG, seed,
 * image count, face settings, character folder, LoRA type and the LoRA picks.
 * Leaving a tab saves the lot under that tab; opening one loads its set. A tab
 * opened for the first time starts with empty prompts / seed / character /
 * LoRAs and keeps the current size, steps and CFG as a starting point.
 * (The old shared LoRA pick was how a LoRA that only one box has ended up on
 * another box's job, which then failed.) */
function _qgPromptKey(view) { return "pf_qg_prompts_" + (view || "all"); }
const QG_VIEW_FIELDS = [
  ["qgPositive", "value"], ["qgNegative", "value"], ["qgResPreset", "value"], ["qgWidth", "value"],
  ["qgHeight", "value"], ["qgSteps", "value"], ["qgCfg", "value"], ["qgSampler", "value"], ["qgScheduler", "value"],
  ["qgSeed", "value"], ["qgCount", "value"],
  ["qgFaceRedraw", "checked"], ["qgFaceStrength", "value"], ["qgFacePrompt", "value"], ["qgFaceModel", "value"],
  ["qgCharacter", "value"], ["qgLoraType", "value"], ["qgCkptShowAll", "checked"],
];
const QG_VIEW_BLANK = new Set(["qgPositive", "qgNegative", "qgSeed", "qgFacePrompt", "qgCharacter"]);
var _qgRestoring = false, _qgWantCkpt = "", _qgWantF = {}, _qgStashTimer = null;

function qgSnapshot() {
  const f = {};
  QG_VIEW_FIELDS.forEach(([id, prop]) => { const el = $("#" + id); if (el) f[id] = prop === "checked" ? !!el.checked : el.value; });
  const ck = $("#qgCkpt");
  return {
    positive: f.qgPositive || "", negative: f.qgNegative || "", f,
    ckpt: ck ? ck.value : "",
    loras: (typeof _qgLoras !== "undefined" ? _qgLoras : []).map((l) => ({ name: l.name, weight: l.weight })),
  };
}
function qgStashView(view) {
  try { localStorage.setItem(_qgPromptKey(view), JSON.stringify(qgSnapshot())); } catch (_) {}
}
/** Save the current tab's fields a moment after any edit, so a refresh keeps them. */
function qgStashSoon() {
  if (_qgRestoring) return;
  clearTimeout(_qgStashTimer);
  _qgStashTimer = setTimeout(() => { if (!_qgRestoring) qgStashView(_qgView); }, 1500);
}
{
  const tabEl = document.getElementById("tab-quickgen");
  if (tabEl) { tabEl.addEventListener("input", qgStashSoon); tabEl.addEventListener("change", qgStashSoon); }
  window.addEventListener("beforeunload", () => { if (!_qgRestoring) qgStashView(_qgView); });
}

function qgRestoreView(view) {
  let d = null;
  try { d = JSON.parse(localStorage.getItem(_qgPromptKey(view)) || "null"); } catch (_) {}
  const f = (d && d.f) || {};
  _qgRestoring = true;
  try {
    QG_VIEW_FIELDS.forEach(([id, prop]) => {
      const el = $("#" + id);
      if (!el) return;
      if (id === "qgPositive") el.value = (d && d.positive) || "";
      else if (id === "qgNegative") el.value = (d && d.negative) || "";
      else if (QG_VIEW_BLANK.has(id)) el.value = f[id] !== undefined ? f[id] : "";
      else if (f[id] !== undefined) { if (prop === "checked") el.checked = !!f[id]; else el.value = f[id]; }
      // a setting this tab never stored keeps its current value as the starting point
    });
    if (typeof _qgLoras !== "undefined") {
      _qgLoras = ((d && d.loras) || []).map((l) => ({ name: l.name, weight: l.weight }));
      try { saveLoraPicks("pf_qg_loras", _qgLoras); } catch (_) {}
      try { renderQgLoraPicks(); } catch (_) {}
    }
    _qgWantCkpt = (d && d.ckpt) || "";
    _qgWantF = f;
  } finally { _qgRestoring = false; }
  qgApplyWantedCkpt();
}

/** Put this tab's model back once that box's model list has loaded. */
function qgApplyWantedCkpt() {
  const sel = $("#qgCkpt");
  if (!sel || !_qgWantCkpt) return;
  const o = [...sel.options].find((x) => x.value === _qgWantCkpt && !x.disabled);
  if (!o) return;                       // list not loaded yet, or the model is not on this box
  const want = _qgWantCkpt;
  _qgWantCkpt = "";
  _qgRestoring = true;
  try {
    if (sel.value !== want) { sel.value = want; sel.dispatchEvent(new Event("change", { bubbles: true })); }
  } finally { _qgRestoring = false; }
  // the model's own change handler may reset size / steps / CFG: put this tab's saved numbers back
  const back = () => {
    _qgRestoring = true;
    try { ["qgResPreset", "qgWidth", "qgHeight", "qgSteps", "qgCfg"].forEach((id) => { const el = $("#" + id); if (el && _qgWantF[id] !== undefined) el.value = _qgWantF[id]; }); }
    finally { _qgRestoring = false; }
  };
  back(); setTimeout(back, 500);
}

/** One time, when the tabs first appear: the single set of fields that existed
 *  before the tabs belongs to the default box's tab; every other tab starts clean. */
function qgMigrateLegacy() {
  try {
    if (localStorage.getItem("pf_qg_views_v2") === "1") return;
    localStorage.setItem("pf_qg_views_v2", "1");
    const key = _qgPromptKey(_qgDefaultBox());
    const old = JSON.parse(localStorage.getItem(key) || "null");
    if (!old || !old.f) {
      const snap = qgSnapshot();
      if (old) { snap.positive = old.positive || snap.positive; snap.negative = old.negative || snap.negative; snap.f.qgPositive = snap.positive; snap.f.qgNegative = snap.negative; }
      localStorage.setItem(key, JSON.stringify(snap));
    }
  } catch (_) {}
}

function qgSetView(id) {
  const _prevView = _qgView;
  if (_prevView !== (id || "")) qgStashView(_prevView);        // keep every field of the tab we are leaving
  _qgView = id || "";
  if (_prevView !== _qgView) qgRestoreView(_qgView);           // and show the new tab's own fields
  try { localStorage.setItem("pf_qg_view", _qgView); } catch (_) {}
  // The Render box bar is hidden now, so the tab decides the box. "All boxes"
  // falls back to the default box (a prompt can still name another one).
  const target = _qgView || _qgDefaultBox();
  if (target) {
    _instTabState.quickgen = target;
    try { localStorage.setItem(_instTabKey("quickgen"), target); } catch (_) {}
    const sel = document.querySelector('.inst-bar-select[data-inst-for="quickgen"]');
    if (sel && sel.value !== target && [...sel.options].some((o) => o.value === target)) {
      sel.value = target;
      sel.dispatchEvent(new Event("change", { bubbles: true }));    // reloads that box's model + LoRA lists
    }
  }
  // The model list depends on the view: a box tab lists that box's models, "All boxes" lists
  // the models every box has (the shared line). Reload it for the new view.
  try { if (qgBalanceOn()) qgApplyBalanced(); else loadQuickGen(); } catch (_) {}
  qgPaintBoxViews(); qgApplyBoxToCkptList();
}

function qgPaintBoxViews() {
  qgPaintCivAdd();
  const el = $("#qgBoxViews");
  if (!el) return;
  const lanes = Object.entries(_vqLanes || {});
  if (lanes.length < 2) { el.innerHTML = ""; return; }          // one box: nothing to switch
  // First paint after load: make the picker and the lists agree with the saved tab.
  if (!_qgSynced) {
    _qgSynced = true;
    qgMigrateLegacy();
    qgRestoreView(_qgView);
    setTimeout(() => { try { qgPrewarmLists(); } catch (_) {} }, 6000);
    if (_qgView && instanceForTab("quickgen") !== _qgView) { qgSetView(_qgView); return; }
  }
  if (_qgView && !lanes.some(([id]) => id === _qgView)) _qgView = "";
  const jobs = (window.__vidq || []).filter((j) => j.status === "queued" || j.status === "running");
  const sub = (list) => {
    const w = list.filter((j) => j.status === "queued").length, r = list.filter((j) => j.status === "running").length;
    return `${w} waiting` + (r ? ` · ${r} running` : " · idle");
  };
  const tab = (id, title, small) =>
    `<button type="button" class="qg-bv-tab${_qgView === id ? " on" : ""}" data-box="${escapeHtml(id)}">${title}<small>${small}</small></button>`;
  let html = `<div class="qg-bv-strip">` + tab("", "👁 All boxes", sub(jobs)) +
    lanes.map(([id]) => tab(id, `🖥 ${escapeHtml(qgBoxShort(id))}`,
      sub(jobs.filter((j) => _qgLaneId(j) === id)))).join("") + `</div>`;
  if (_qgView) {
    html += `<div class="qg-bv-banner">Working view: <strong>${escapeHtml(qgBoxShort(_qgView))}</strong></div>`;
  }   // "All boxes" shows no banner
  el.innerHTML = html;
  el.querySelectorAll(".qg-bv-tab").forEach((b) => { b.onclick = () => qgSetView(b.dataset.box || ""); });
}

/** The model list shows only what the chosen box can run. */
let _qgCkptBusy = false;
function qgApplyBoxToCkptList() {
  const sel = $("#qgCkpt");
  if (!sel || _qgCkptBusy) return;
  const box = _qgView;        // "All boxes" shows every model: nothing is hidden
  _qgCkptBusy = true;
  try {
    let firstOk = null;
    [...sel.options].forEach((o) => {
      const prof = (window.__archByName || {})[o.value] || inferProfileFromModel(o.value);
      const bad = !!qgBlockReason(box, prof);
      o.hidden = bad; o.disabled = bad;
      if (!bad && !firstOk && o.value) firstOk = o;
    });
    const cur = sel.selectedOptions && sel.selectedOptions[0];
    if (cur && cur.disabled && firstOk) {
      sel.value = firstOk.value;
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
  } finally { _qgCkptBusy = false; }
}
if ($("#qgCkpt")) new MutationObserver(() => { qgApplyBoxToCkptList(); qgApplyWantedCkpt(); }).observe($("#qgCkpt"), { childList: true });
document.addEventListener("pf:instance-changed", (ev) => {
  const d = ev.detail || {};
  if (d.tab !== "quickgen") return;
  if (_qgView && d.instance && d.instance !== _qgView) {         // someone used the picker: the view follows it
    _qgView = d.instance;
    try { localStorage.setItem("pf_qg_view", _qgView); } catch (_) {}
  }
  qgPaintBoxViews(); qgApplyBoxToCkptList();
});

/** One Queue row. `x` is [job, place in the waiting line]. */
function _qRowHtml(x) {
  const [j, place] = x;
  const kind = _QKIND[j.kind] || j.kind || "job";
  const lane = (_vqMulti && j.instance && _vqLanes[j.instance])
    ? `<span class="vq-lane">${escapeHtml(_vqLanes[j.instance])}</span>` : "";
  let state, btn;
  if (j.status === "running" && j.saving) {
    state = '<span style="color:var(--accent)">💾 saving</span>';
    btn = "";                 // Cancel would stop the picture that is drawn now, not this one
  } else if (j.status === "running") {
    state = '<span style="color:var(--accent)">⚡ rendering</span>';
    btn = `<button type="button" class="danger q-btn" data-id="${escapeHtml(j.id)}" data-act="cancel">🛑 Cancel</button>`;
  } else if (j.status === "queued") {
    state = _qCanReorder()
      ? `waiting <span class="q-grip" title="Drag to reorder">⠿</span> #<input type="number" ` +
        `class="q-pos" min="1" value="${place}" data-id="${escapeHtml(j.id)}" ` +
        `title="Place in line. Type a number and press Enter. 1 = next up (the running one is never bumped)." />`
      : `waiting #${place}`;
    btn = `<button type="button" class="q-btn" data-id="${escapeHtml(j.id)}" data-act="remove">✖ Remove</button>`;
  } else {
    state = `<span style="color:var(--danger)">☠ failed${j.error ? ": " + escapeHtml(String(j.error).slice(0, 60)) : ""}</span>`;
    btn = `<button type="button" class="q-btn" data-id="${escapeHtml(j.id)}" data-act="retry">↻ Retry</button>` +
          `<button type="button" class="q-btn" data-id="${escapeHtml(j.id)}" data-act="remove">✖ Dismiss</button>`;
  }
  // How many pictures THIS row makes. Silent when it is just one.
  const nImg = Math.max(1, parseInt(j.images, 10) || 1);
  const qty = nImg > 1
    ? `<span class="q-qty" title="${nImg} pictures in this one job">×${nImg}</span>`
    : "";
  const drag = (j.status === "queued" && _qCanReorder()) ? ` draggable="true"` : "";
  const selBox = (j.status === "queued" && _qCanReorder())
    ? `<input type="checkbox" class="q-sel" data-id="${escapeHtml(j.id)}"${_qSelSet().has(j.id) ? " checked" : ""} ` +
      `title="Tick to select. Shift-click another box to tick everything between." /> `
    : "";
  return `<div class="queue-row" data-id="${escapeHtml(j.id)}"${drag}>
    <span class="q-id">${selBox}${escapeHtml(j.id)}</span>
    <span class="q-kind">${kind}${qty}</span>
    <span class="q-label" title="${escapeHtml(String(j.label || ""))}">${escapeHtml(String(j.label || "").slice(0, 70))}</span>
    <span class="q-state">${state} ${lane}</span>
    <span class="q-act">${btn}</span>
  </div>`;
}

/** Clicks in the Queue list. Wired once on the list itself, so rows drawn later work too. */
function _qWireRows(rows) {
  if (rows.__qRowsWired) return;
  rows.__qRowsWired = true;
  rows.addEventListener("click", async (ev) => {
    const b = ev.target.closest && ev.target.closest(".q-btn");
    if (b && rows.contains(b)) {
      ev.stopPropagation();
      b.blur();
      const id = b.dataset.id, act = b.dataset.act;
      try {
        if (act === "cancel") {
          if (!(await skCancelGuard(
            "Cancel the job that is rendering right now? Work already done on it is lost.",
            "🛑 Cancel running job?"))) return;
          await api("/api/gen/cancel", { method: "POST" });
          try { await api("/api/ltx/cancel", { method: "POST", body: "{}" }); } catch (_) {}
          skToast("Cancelling…", "ok");
        } else if (act === "remove") {
          await api(`/api/video/queue/${id}/remove`, { method: "POST" });
          skToast(`${id} removed`, "ok");
        } else if (act === "retry") {
          const r = await api(`/api/video/queue/${id}/retry`, { method: "POST" });
          skToast(`re-queued as ${r.retried_as || "?"}` + (r.resumed ? " - the held line was released" : ""), "ok");
        }
        vqInvalidate();          // show the change on the next poll, not 30 s later
      } catch (err) {
        skToast("Failed: " + err.message, "bad");
      }
      return;
    }
    // Click a row: a window with the positive prompt and nothing else.
    // Click anywhere on the window (or press a key) and it goes away.
    if (ev.target.closest("button, input, .q-grip, a")) return;
    const row = ev.target.closest(".queue-row");
    if (!row) return;
    let text = "";
    try {
      const r = await api(`/api/video/queue/${row.dataset.id}/prompt`);
      text = r.prompt || "";
    } catch (e) { text = "Could not load the prompt: " + e.message; }
    document.querySelectorAll(".q-promptwin").forEach((n) => n.remove());
    const win = document.createElement("div");
    win.className = "q-promptwin";
    const box = document.createElement("div");
    box.className = "q-promptbox";
    const pre = document.createElement("div");
    pre.className = "q-promptwin-text";
    pre.textContent = text || "(no prompt saved for this job)";
    box.appendChild(pre);
    const foot = document.createElement("div");
    foot.className = "q-promptfoot";
    const cp = document.createElement("button");
    cp.type = "button";
    cp.textContent = "Copy prompt";
    cp.disabled = !text;
    cp.onclick = async (e) => {
      e.stopPropagation();                 // copying must not close the window
      await copyText(text);
      cp.textContent = "Copied ✓";
    };
    foot.appendChild(cp);
    box.appendChild(foot);
    win.appendChild(box);
    const close = () => { win.remove(); document.removeEventListener("keydown", onKey, true); };
    // Ctrl+C / Ctrl+A must work in here, so only a plain key closes it.
    const onKey = (e) => { if (!e.ctrlKey && !e.metaKey && !e.altKey) close(); };
    win.addEventListener("click", () => {
      if (String(window.getSelection() || "")) return;   // finishing a text selection is not a close
      close();
    });
    document.addEventListener("keydown", onKey, true);
    document.body.appendChild(win);
  });
}

function renderQueueTab() {
  const all = window.__vidq || [];

  // ── summary line
  const sum = $("#queueSummary");
  const q = all.filter((j) => j.status === "queued").length;
  const r = all.filter((j) => j.status === "running").length;
  const e = all.filter((j) => j.status === "error").length;
  const meta = window.__vidqMeta || {};
  // The tab shows how many jobs are in the line (waiting + running), like the Jail tab does
  const qTabBtn = document.querySelector('.tabs button[data-tab="queue"]');
  if (qTabBtn) qTabBtn.textContent = (q + r) ? `📋 Queue (${q + r})` : "📋 Queue";
  const rba = $("#btnQueueRetryAll");
  if (rba) { rba.disabled = !e; rba.textContent = e ? `↻ Retry all (${e})` : "↻ Retry all"; }
  if (sum) {
    // Rows and pictures are different numbers: one row can hold four images.
    // Show both, so "1 waiting" never means "1 picture coming".
    const imgLeft = (meta.images_waiting || 0) + (meta.images_running || 0);
    const rowsLeft = q + r;
    const pics = (imgLeft && imgLeft !== rowsLeft)
      ? ` — ${imgLeft} picture${imgLeft === 1 ? "" : "s"} left` : "";
    sum.textContent = `${r} running · ${q} waiting` + pics + (e ? ` · ${e} failed` : "") +
      (meta.jailed ? ` · ${meta.jailed} in jail` : "") +
      (meta.paused && q ? "  — HELD, press ▶ Run queue" : "");
  }
  _qSelPrune(all);

  // ── live preview: mirror whatever the gen board is showing
  const running = all.find((j) => j.status === "running");
  const qImg = $("#queuePreviewImg");
  const qPh = $("#queuePreviewPlaceholder");
  const gImg = $("#genPreviewImg");
  if (qImg && qPh) {
    if (running && gImg && gImg.src && !gImg.hidden) {
      qImg.src = gImg.src;
      qImg.hidden = false; qImg.removeAttribute("hidden");
      qPh.setAttribute("hidden", "");
    } else {
      qImg.hidden = true; qImg.setAttribute("hidden", ""); qImg.removeAttribute("src");
      qPh.hidden = false; qPh.removeAttribute("hidden");
    }
  }
  const nowLbl = $("#queueNowLabel");
  if (nowLbl) {
    nowLbl.textContent = running
      ? `${running.id} · ${String(running.label || running.kind || "").slice(0, 40)}`
      : "";
  }

  // ── finished strip: reuse the shared finished list
  const fin = $("#queueFinishedScroll");
  if (fin) {
    const items = (window.__lastFinishedList || [])
      .filter((it) => !_finishedHiddenKeys.has(finishedKeyNorm(it)))
      .slice().reverse();
    const cnt = $("#queueFinishedCount");
    if (cnt) cnt.textContent = String(items.length);
    const sig = items.map((it) => (it.rel_path || it.path || "")).join("|");
    if (fin.dataset.sig !== sig) {
      fin.dataset.sig = sig;
      fin.innerHTML = items.length
        ? items.map((it) => {
            const u = finishedFileUrl(it);
            return u ? `<div class="gen-finished-item"><img src="${escapeHtml(u)}" ` +
                       `loading="lazy" alt="" onerror="pfImgRetry(this)" /></div>` : "";
          }).join("")
        : '<div class="gen-preview-placeholder">finished pictures appear here…</div>';
    }
  }

  // ── one row per job, each with its own control
  const rows = $("#queueRows");
  if (rows && !_qRowsBusy(rows)) {
    // What is rendering now goes first; the waiting rows follow in line order.
    const live = all.filter((j) => ["queued", "running", "error"].includes(j.status))
      .map((j, i) => [j, i])
      .sort((a, b) => ((a[0].status === "running" ? 0 : 1) - (b[0].status === "running" ? 0 : 1)) || (a[1] - b[1]))
      .map((x) => x[0]);
    let pos = 0;
    // Box filter chips (only when there is more than one box). Hidden rows still
    // count in the line number, so "#5" always means the real place in line.
    _qPaintBoxChips(live);
    const _qHide = (j) => !!(_vqMulti && _qBoxFilter && (j.instance || _vqDefaultLane) !== _qBoxFilter);
    const placed = live.map((j) => [j, j.status === "queued" ? ++pos : 0]).filter((x) => !_qHide(x[0]));
    // Redraw only when the list or the filter changed — not on every poll.
    const sig = [_vqVersion, _qBoxFilter, placed.length, live.length].join("|");
    if (rows.dataset.sig !== sig) {
      rows.dataset.sig = sig;
      // Every tickable job in list order: Shift-click ranges reach rows that are not drawn.
      rows.__vSelIds = _qCanReorder() ? placed.filter((x) => x[0].status === "queued").map((x) => x[0].id) : [];
      _vList(rows, placed, _qRowHtml, { navId: "queueNav", empty: '<p class="hint">nothing waiting — the line is empty</p>' });
      _qWireRows(rows);
      _wireQueueReorder(rows);
      _qSelWire(rows);
    }
  }

  // ── recently finished
  const done = $("#queueDone");
  if (done) {
    const rowsD = all.filter((j) => ["done", "cancelled"].includes(j.status)).slice(-12).reverse();
    done.innerHTML = rowsD.length
      ? rowsD.map((j) => {
          const ico = j.status === "done" ? "✅" : "🚫";
          return `<span class="vq-chip">${ico} ${escapeHtml(j.id)} · ` +
                 `${escapeHtml(String(j.label || j.kind || "").slice(0, 44))}</span>`;
        }).join("")
      : '<span class="hint">nothing finished yet this session</span>';
  }
}

/* ── Jail ────────────────────────────────────────────────────────────
 * Tick waiting jobs on the Queue tab (Shift-click ticks a whole range), then
 * "Move selected to jail" — or "Move all to jail". Jailed jobs do not run.
 * When the queue has been empty for the set minutes (default 30) the server
 * puts them all back in the line by itself. The Jail tab lists them and can
 * release or cancel them by hand. */
function _qSelSet() { return window.__qSel || (window.__qSel = new Set()); }
function _jSelSet() { return window.__jSel || (window.__jSel = new Set()); }

function _qSelButtons() {
  const n = _qSelSet().size;
  const b = $("#btnQueueJailSel");
  if (b) { b.disabled = !n; b.textContent = n ? `🔒 Move selected to jail (${n})` : "🔒 Move selected to jail"; }
  // People who are not the owner never see the jail controls
  const show = _qCanReorder();
  ["btnQueueSelAll", "btnQueueJailSel", "btnQueueJailAll", "tabBtnJail"].forEach((id) => {
    const el = $("#" + id);
    if (el) el.style.display = show ? "" : "none";
  });
}

/** Forget ticks on jobs that are no longer waiting (they started, or were cancelled). */
function _qSelPrune(all) {
  const s = _qSelSet();
  if (s.size) {
    const live = new Set(all.filter((j) => j.status === "queued").map((j) => j.id));
    [...s].forEach((id) => { if (!live.has(id)) s.delete(id); });
  }
  _qSelButtons();
}

/** Wire the tick boxes in `rows`. Shift-click ticks (or un-ticks) everything between the last click and this one. */
function _qSelWire(rows, set, lastKey, onChange) {
  // Wired once on the list itself, so rows drawn later work too. The range
  // uses rows.__vSelIds (every tickable id in list order), not only the drawn boxes.
  rows.__sel = { set: set || _qSelSet(), lastKey: lastKey || "__qSelLast", onChange: onChange || _qSelButtons };
  if (rows.__selWired) return;
  rows.__selWired = true;
  rows.addEventListener("click", (ev) => {
    const cb = ev.target;
    if (!cb || !cb.matches || !cb.matches("input.q-sel") || !rows.contains(cb)) return;
    ev.stopPropagation();
    const { set, lastKey, onChange } = rows.__sel;
    const id = cb.dataset.id;
    const last = window[lastKey];
    const ids = rows.__vSelIds || [];
    const a = (ev.shiftKey && last) ? ids.indexOf(last) : -1;
    const b = a >= 0 ? ids.indexOf(id) : -1;
    if (a >= 0 && b >= 0) {
      const lo = Math.min(a, b), hi = Math.max(a, b);
      for (let i = lo; i <= hi; i++) {
        if (cb.checked) set.add(ids[i]); else set.delete(ids[i]);
      }
      rows.querySelectorAll("input.q-sel").forEach((x) => { x.checked = set.has(x.dataset.id); });
    } else if (cb.checked) set.add(id);
    else set.delete(id);
    window[lastKey] = id;
    onChange();
    cb.blur();          // a focused tick box would freeze the live list
  });
}

async function _qRefresh() {
  try { await vqFetch(true); } catch (_) {}
  try { renderQueueControl(); renderQueueTab(); renderJailTab(); } catch (_) {}
}

async function _jailPost(url, body) {
  try {
    return await api(url, { method: "POST", body: JSON.stringify(body || {}) });
  } catch (e) {
    skToast("Jail: " + e.message, "bad");
    return null;
  }
}

/** One Jail row. */
function _jRowHtml(j) {
  const kind = _QKIND[j.kind] || j.kind || "job";
  const lane = (_vqMulti && j.instance && _vqLanes[j.instance])
    ? `<span class="vq-lane">${escapeHtml(_vqLanes[j.instance])}</span>` : "";
  const nImg = Math.max(1, parseInt(j.images, 10) || 1);
  const qty = nImg > 1 ? `<span class="q-qty">×${nImg}</span>` : "";
  return `<div class="queue-row" data-id="${escapeHtml(j.id)}">
    <span class="q-id"><input type="checkbox" class="q-sel" data-id="${escapeHtml(j.id)}"${_jSelSet().has(j.id) ? " checked" : ""} title="Tick to select. Shift-click another box to tick everything between." /> ${escapeHtml(j.id)}</span>
    <span class="q-kind">${kind}${qty}</span>
    <span class="q-label" title="${escapeHtml(String(j.label || ""))}">${escapeHtml(String(j.label || "").slice(0, 70))}</span>
    <span class="q-state">🔒 jailed ${lane}</span>
    <span class="q-act"><button type="button" class="q-btn" data-id="${escapeHtml(j.id)}" data-act="release">↩ Release</button>` +
    `<button type="button" class="q-btn" data-id="${escapeHtml(j.id)}" data-act="remove">✖ Cancel</button></span>
  </div>`;
}

/** Release / Cancel buttons in the Jail list. Wired once on the list itself. */
function _jWireRows(rows) {
  if (rows.__jRowsWired) return;
  rows.__jRowsWired = true;
  rows.addEventListener("click", async (ev) => {
    const b = ev.target.closest && ev.target.closest(".q-btn");
    if (!b || !rows.contains(b)) return;
    ev.stopPropagation();
    b.blur();
    const id = b.dataset.id;
    if (b.dataset.act === "release") {
      const r = await _jailPost("/api/video/queue/jail/release", { ids: [id] });
      if (r) skToast(`${id} is back in the queue`, "ok");
    } else {
      await _jailPost(`/api/video/queue/${id}/remove`, {});
      skToast(`${id} cancelled`, "ok");
    }
    _jSelSet().delete(id);
    _qRefresh();
  });
}

function renderJailTab() {
  const all = window.__vidq || [];
  const meta = window.__vidqMeta || {};
  const jailed = all.filter((j) => j.status === "jailed");
  const tabBtn = $("#tabBtnJail");
  if (tabBtn) tabBtn.textContent = jailed.length ? `🔒 Jail (${jailed.length})` : "🔒 Jail";
  const rows = $("#jailRows");
  if (!rows) return;
  const s = _jSelSet();
  const live = new Set(jailed.map((j) => j.id));
  [...s].forEach((id) => { if (!live.has(id)) s.delete(id); });
  const mins = $("#jailMinutes");
  if (mins && document.activeElement !== mins && meta.jail_minutes) mins.value = String(meta.jail_minutes);
  const sum = $("#jailSummary");
  if (sum) {
    let t = jailed.length ? `${jailed.length} in jail` : "jail is empty";
    if (jailed.length) {
      if (meta.paused) t += " — the queue is paused, so the jail stays shut";
      else if (meta.jail_release_in != null) t += ` — opens in ${fmtDuration(meta.jail_release_in)}`;
      else t += ` — opens ${meta.jail_minutes || 30} min after the queue goes empty`;
    }
    sum.textContent = t;
  }
  const relSel = $("#btnJailReleaseSel"), rmSel = $("#btnJailRemoveSel");
  if (relSel) { relSel.disabled = !s.size; relSel.textContent = s.size ? `↩ Release selected (${s.size})` : "↩ Release selected"; }
  if (rmSel) { rmSel.disabled = !s.size; rmSel.textContent = s.size ? `✖ Cancel selected (${s.size})` : "✖ Cancel selected"; }
  const ra = $("#btnJailReleaseAll"); if (ra) ra.disabled = !jailed.length;
  const a = document.activeElement;
  if (a && rows.contains(a) && a.classList && a.classList.contains("q-sel")) return;   // mid-click: leave the list alone
  // Redraw only when the list changed. Ticking a box calls this too (to update
  // the button counts); the box itself already shows the tick.
  const sig = [_vqVersion, jailed.length].join("|");
  if (rows.dataset.sig === sig) return;
  rows.dataset.sig = sig;
  rows.__vSelIds = jailed.map((j) => j.id);
  _vList(rows, jailed, _jRowHtml, { navId: "jailNav", empty: '<p class="hint">nothing in jail</p>' });
  _qSelWire(rows, s, "__jSelLast", renderJailTab);
  _jWireRows(rows);
}

(function wireJailButtons() {
  const on = (id, fn) => { const el = $("#" + id); if (el) el.onclick = fn; };
  on("btnQueueSelAll", () => {
    // Every waiting job (in the chosen box), not only the 100 on this page.
    const hide = (j) => !!(_vqMulti && _qBoxFilter && (j.instance || _vqDefaultLane) !== _qBoxFilter);
    const ids = (window.__vidq || []).filter((j) => j.status === "queued" && !hide(j)).map((j) => j.id);
    const s = _qSelSet();
    const allOn = ids.length && ids.every((id) => s.has(id));
    ids.forEach((id) => { if (allOn) s.delete(id); else s.add(id); });
    document.querySelectorAll("#queueRows input.q-sel").forEach((b) => { b.checked = s.has(b.dataset.id); });
    _qSelButtons();
  });
  on("btnQueueJailSel", async () => {
    const ids = [..._qSelSet()];
    if (!ids.length) return;
    const r = await _jailPost("/api/video/queue/jail", { ids });
    if (r) skToast(`${r.count} job${r.count === 1 ? "" : "s"} moved to jail`, "ok");
    _qSelSet().clear();
    _qRefresh();
  });
  on("btnQueueJailAll", async () => {
    const n = (window.__vidq || []).filter((j) => j.status === "queued").length;
    if (!n) { skToast("Nothing is waiting", "ok"); return; }
    if (!(await skConfirm(`Move all ${n} waiting job${n === 1 ? "" : "s"} to jail? The running job keeps going. ` +
      `They come back by themselves after the queue has been empty a while.`,
      { title: "🔒 Move all to jail?", okText: "Move them", cancelText: "Keep them" }))) return;
    const r = await _jailPost("/api/video/queue/jail", { all: true });
    if (r) skToast(`${r.count} job${r.count === 1 ? "" : "s"} moved to jail`, "ok");
    _qSelSet().clear();
    _qRefresh();
  });
  on("btnJailSelAll", () => {
    // Every jailed job, not only the 100 on this page.
    const ids = (window.__vidq || []).filter((j) => j.status === "jailed").map((j) => j.id);
    const s = _jSelSet();
    const allOn = ids.length && ids.every((id) => s.has(id));
    ids.forEach((id) => { if (allOn) s.delete(id); else s.add(id); });
    document.querySelectorAll("#jailRows input.q-sel").forEach((b) => { b.checked = s.has(b.dataset.id); });
    renderJailTab();
  });
  on("btnJailReleaseSel", async () => {
    const ids = [..._jSelSet()];
    if (!ids.length) return;
    const r = await _jailPost("/api/video/queue/jail/release", { ids });
    if (r) skToast(`${r.count} job${r.count === 1 ? "" : "s"} back in the queue`, "ok");
    _jSelSet().clear();
    _qRefresh();
  });
  on("btnJailReleaseAll", async () => {
    const r = await _jailPost("/api/video/queue/jail/release", { all: true });
    if (r) skToast(`${r.count} job${r.count === 1 ? "" : "s"} back in the queue`, "ok");
    _jSelSet().clear();
    _qRefresh();
  });
  on("btnJailRemoveSel", async () => {
    const ids = [..._jSelSet()];
    if (!ids.length) return;
    if (!(await skConfirm(`Cancel ${ids.length} jailed job${ids.length === 1 ? "" : "s"}? Cancelled jobs are saved and can be put back from the Queue tab.`,
      { title: "✖ Cancel jailed jobs?", okText: "Cancel them", cancelText: "Keep them" }))) return;
    for (const id of ids) await _jailPost(`/api/video/queue/${id}/remove`, {});
    skToast(`${ids.length} cancelled`, "ok");
    _jSelSet().clear();
    _qRefresh();
  });
  const mins = $("#jailMinutes");
  if (mins) mins.addEventListener("change", async () => {
    const m = parseInt(mins.value, 10);
    if (!(m >= 1)) { skToast("Minutes must be 1 or more", "bad"); return; }
    const r = await _jailPost("/api/video/jail/settings", { minutes: m });
    if (r) skToast(`The jail opens after ${r.minutes} min of an empty queue`, "ok");
    _qRefresh();
  });
  _qSelButtons();
})();

/** Queue control: the pill says what the queue IS, the button says what
 *  pressing it WILL DO. One control, never ambiguous. */
function renderQueueControl() {
  const pill = $("#queueStatePill");
  const btn = $("#btnQueueToggle");
  const why = $("#queueStateWhy");
  if (!pill || !btn) return;

  const all = window.__vidq || [];
  const meta = window.__vidqMeta || {};
  const waiting = all.filter((j) => j.status === "queued").length;
  const running = all.filter((j) => j.status === "running").length;
  const paused = !!meta.paused;

  pill.classList.remove("paused", "running", "idle");
  if (paused) {
    pill.classList.add("paused");
    pill.textContent = "⏸ Paused";
    btn.textContent = waiting ? `▶ Resume (${waiting})` : "▶ Resume";
    btn.className = "primary";
    btn.dataset.act = "resume";
    btn.disabled = false;
    if (why) why.textContent = meta.pause_reason || "nothing new will start";
  } else if (running || waiting) {
    pill.classList.add("running");
    pill.textContent = "▶ Running";
    btn.textContent = "⏸ Pause";
    btn.className = "";
    btn.dataset.act = "pause";
    btn.disabled = false;
    if (why) why.textContent = "the job running now will still finish";
  } else {
    pill.classList.add("idle");
    pill.textContent = "Idle";
    btn.textContent = "⏸ Hold the queue";
    btn.className = "";
    btn.dataset.act = "pause";
    btn.disabled = false;
    if (why) why.textContent = "nothing waiting — pause now and new jobs just line up";
  }
}

if ($("#btnQueueToggle")) {
  $("#btnQueueToggle").onclick = async () => {
    const btn = $("#btnQueueToggle");
    const act = btn.dataset.act || "resume";
    btn.disabled = true;
    const prev = btn.textContent;
    btn.textContent = act === "resume" ? "resuming…" : "pausing…";
    try {
      if (act === "resume") {
        await api("/api/video/queue/resume", { method: "POST" });
        skToast("Queue running", "ok");
      } else {
        await api("/api/video/queue/pause", {
          method: "POST", body: JSON.stringify({ reason: "you paused it" }),
        });
        skToast("Queue paused — nothing new will start", "ok");
      }
      // reflect it at once instead of waiting for the next poll
      window.__vidqMeta = { ...(window.__vidqMeta || {}),
                            paused: act !== "resume",
                            pause_reason: act === "resume" ? "" : "you paused it" };
      renderQueueControl();
      renderHeldBar();
    } catch (e) {
      if (/not found|404/i.test(e.message) && act === "pause") {
        skToast("Pause needs a Forge restart to switch on — resume works now", "bad");
      } else {
        skToast("Failed: " + e.message, "bad");
      }
      btn.textContent = prev;
    } finally {
      btn.disabled = false;
    }
  };
}

if ($("#btnQueueCancelAll")) {
  $("#btnQueueCancelAll").onclick = async () => {
    if (!(await skCancelGuard(
      "Stop EVERYTHING in the queue? Running jobs are interrupted.",
      "🛑 Cancel everything?"))) return;
    try {
      await api("/api/gen/cancel-all", { method: "POST" });
      try { await api("/api/edit/cancel-all", { method: "POST" }); } catch (_) {}
      skToast("Cancelled everything", "ok");
    } catch (e) { skToast("Cancel failed: " + e.message, "bad"); }
  };
}

function renderVidQueue() {
  const all = window.__vidq || [];
  // ▶ Run queue button: live count + held/running state
  const sb = $("#btnStartQueue");
  if (sb) {
    const nq = all.filter((j) => j.status === "queued").length;
    const meta = window.__vidqMeta || {};
    const running = all.some((j) => j.status === "running");
    sb.textContent = nq ? `▶ Run queue (${nq})` : "▶ Run queue";
    sb.disabled = !nq || (!meta.paused && running) || (!meta.paused && !running && !nq);
    if (meta.paused && nq) sb.classList.add("queue-held");
    else sb.classList.remove("queue-held");
  }
  // The job that is rendering goes first; waiting ones follow in line order.
  const jobs = all.filter((j) => ["queued", "running", "error"].includes(j.status))
    .map((j, i) => [j, i])
    .sort((a, b) => ((a[0].status === "running" ? 0 : 1) - (b[0].status === "running" ? 0 : 1)) || (a[1] - b[1]))
    .map((x) => x[0]);
  // Real place in line for every waiting job, worked out once.
  const posOf = new Map();
  let qpos = 0;
  jobs.forEach((j) => { if (j.status === "queued") posOf.set(j.id, ++qpos); });
  // This strip shows what is rendering plus the next few. The Queue tab holds
  // the full list: thousands of chips here, in four places, froze the page.
  const VQ_CHIPS = 12;
  const capped = (list) => {
    const out = [];
    let shown = 0, more = 0;
    list.forEach((j) => {
      if (j.status === "running") out.push(j);
      else if (shown < VQ_CHIPS) { shown++; out.push(j); }
      else more++;
    });
    return [out, more];
  };
  const moreNote = (n) => n
    ? `<span class="hint" style="margin-left:.4rem">+${n.toLocaleString()} more — see the 📋 Queue tab</span>` : "";
  const chipFor = (j) => {
      const pos = posOf.get(j.id) || 0;
      const ico =
        j.kind === "t2v" ? "📝"
        : j.kind === "img" ? "🎨"
        : j.kind === "vprompt" ? "✍"
        : "🖼";
      // Which box is doing it. Hidden when there is only one — nothing to say.
      const lane = (_vqMulti && j.instance && _vqLanes[j.instance])
        ? ` <span class="vq-lane">${escapeHtml(_vqLanes[j.instance])}</span>` : "";
      let state, x;
      if (j.status === "running") {
        // Qwen prompt jobs write text, they don't render pixels.
        state = j.kind === "vprompt" ? "⚡ generating" : j.saving ? "💾 saving" : "⚡ rendering";
        // The running job cannot be "removed" (the API 409s) — it must be
        // cancelled. Routed through skCancelGuard so it needs the slide,
        // same as the main Cancel button.
        x = j.saving ? "" : ` <button type="button" class="vq-x vq-x-run" data-id="${escapeHtml(j.id)}" data-act="cancel" data-kind="${escapeHtml(j.kind || "")}" title="Cancel this running job">✖</button>`;
      } else if (j.status === "queued") {
        state = "queued #" + pos;
        x = ` <button type="button" class="vq-x" data-id="${escapeHtml(j.id)}" data-act="remove" title="Remove from queue">✖</button>`;
      } else {
        state = `☠ failed${j.error ? ": " + escapeHtml(String(j.error).slice(0, 40)) : ""}`;
        x =
          ` <button type="button" class="vq-x" data-id="${escapeHtml(j.id)}" data-act="retry" title="Retry — re-queue at the front">↻</button>` +
          ` <button type="button" class="vq-x" data-id="${escapeHtml(j.id)}" data-act="remove" title="Dismiss">✖</button>`;
      }
      const drag = j.status === "queued" ? ` draggable="true"` : "";
      const grip = j.status === "queued" ? `<span class="vq-grip" title="Drag to reorder">⠿</span>` : "";
      return `<span class="vq-chip vq-${j.status}" data-id="${escapeHtml(j.id)}" data-status="${j.status}"${drag}>${grip}${ico} ${escapeHtml((j.label || "").slice(0, 46))}${lane} — ${state}${x}</span>`;
  };

  /** The live line for one box: WHAT it is doing, never a count. The board's
   *  per-image numbers describe one job, and in balance mode a job is one
   *  image — "0 of 1 left" while still rendering was the result. Counts live
   *  with the queue chips, where they are actually true. */
  const laneLine = (laneId) => {
    const b = _vqLaneProgress[laneId || _vqDefaultLane];
    if (!b || !b.running) return "";
    return `<span class="vq-lane-live">⚡ Conjuring…</span>`;
  };

  let html;
  if (!_vqMulti) {
    // One box: no headings to add, just the chips and its own live line.
    const live = laneLine(_vqDefaultLane);
    const [few, more] = capped(jobs);
    html = (live ? `<div class="vq-lane-head">${live}</div>` : "") +
           few.map(chipFor).join("") + moreNote(more);
  } else {
    // Several boxes: one block per box, each with its OWN live line on top.
    // A box with nothing to do is left out rather than shown as an empty row.
    const order = [];
    jobs.forEach((j) => {
      const id = j.instance || _vqDefaultLane;
      if (!order.includes(id)) order.push(id);
    });
    Object.keys(_vqLaneProgress).forEach((id) => {
      if (_vqLaneProgress[id] && _vqLaneProgress[id].running && !order.includes(id)) order.push(id);
    });
    html = order.map((id) => {
      const mine = jobs.filter((j) => (j.instance || _vqDefaultLane) === id);
      const name = _vqLanes[id] || id;
      const live = laneLine(id);
      if (!mine.length && !live) return "";
      const nq = mine.filter((j) => j.status === "queued").length;
      const depth = nq ? `<span class="hint">· ${nq.toLocaleString()} waiting</span>` : "";
      const [few, more] = capped(mine);
      return `<div class="vq-lane-block">
        <div class="vq-lane-head"><span class="vq-lane-name">${escapeHtml(name)}</span>${live}${depth}</div>
        <div class="vq-lane-chips">${(few.map(chipFor).join("") + moreNote(more)) ||
          '<span class="hint">nothing waiting</span>'}</div>
      </div>`;
    }).join("");
  }
  ["#vidQueueT2v", "#vidQueueLtx", "#vidQueueGen",
   "#vidQueueMain"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    if (el.__vqHtml === html) return;     // nothing changed: keep the chips (and any drag) as they are
    el.__vqHtml = html;
    el.innerHTML = html;
    el.querySelectorAll(".vq-x").forEach((b) => {
      b.onclick = async (ev) => {
        ev.stopPropagation();
        b.blur();   // never leave a cancel button focused — Space would re-fire it
        try {
          if (b.dataset.act === "cancel") {
            // Running job: slide-to-confirm, then hit the right cancel route.
            const ok = await skCancelGuard(
              "Cancel the job that is rendering right now?\n\nWork already done on it is lost.",
              "🛑 Cancel running job?",
            );
            if (!ok) return;
            const url = b.dataset.kind === "img" ? "/api/gen/cancel" : "/api/ltx/cancel";
            await api(url, { method: "POST", body: "{}" });
            skToast("Cancelling the running job…");
          } else {
            await api(`/api/video/queue/${b.dataset.id}/${b.dataset.act}`, { method: "POST", body: "{}" });
          }
          vqInvalidate();          // show the change on the next poll, not 30 s later
        } catch (e) {
          skToast(e.message);
        }
      };
    });
    attachQueueDrag(el);
  });
}

// Drag-and-drop queue reorder. Running job (#1) is immovable; a queued chip
// dropped on another queued chip lands just before it. The move is applied to
// the backend order; the running job can never be displaced from the front.
let _vqDragId = null;
function attachQueueDrag(el) {
  el.querySelectorAll('.vq-chip[draggable="true"]').forEach((chip) => {
    chip.addEventListener("dragstart", (e) => {
      _vqDragId = chip.dataset.id;
      chip.classList.add("vq-dragging");
      try { e.dataTransfer.effectAllowed = "move"; } catch (_) {}
    });
    chip.addEventListener("dragend", () => {
      _vqDragId = null;
      el.querySelectorAll(".vq-chip").forEach((c) => c.classList.remove("vq-dragging", "vq-drop-before"));
    });
    chip.addEventListener("dragover", (e) => {
      if (!_vqDragId || chip.dataset.id === _vqDragId) return;
      // can't drop onto the running job (nothing goes ahead of #1)
      if (chip.dataset.status !== "queued") return;
      e.preventDefault();
      chip.classList.add("vq-drop-before");
    });
    chip.addEventListener("dragleave", () => chip.classList.remove("vq-drop-before"));
    chip.addEventListener("drop", async (e) => {
      e.preventDefault();
      chip.classList.remove("vq-drop-before");
      if (!_vqDragId || chip.dataset.status !== "queued" || chip.dataset.id === _vqDragId) return;
      const dragId = _vqDragId;
      try {
        await api("/api/video/queue/reorder", {
          method: "POST",
          body: JSON.stringify({ job_id: dragId, before_id: chip.dataset.id }),
        });
        vqInvalidate();
        pollLtxProgress(); // refresh chip order immediately
      } catch (err) {
        alert(err.message);
      }
    });
  });
}

// ── "Go big?" — the workflow: gen SMALL first because it is fast, then when
// the preview lands, offer a full-size rerun of the same clip. The rerun is
// a fresh render at the new size (same still, prompt, seed family) — never
// an upscale; upscaling video was proven a dead end.
const _GOBIG_SIZES = [
  { v: "832x1216", label: "Tall 832×1216 (2:3)" },
  { v: "1216x832", label: "Wide 1216×832 (3:2)" },
  { v: "960x960", label: "Square 960×960" },
];
// sizes that count as "a small preview" (blank = the config default, 512x320)
const _GOBIG_SMALL = new Set(["", "512x320", "384x576", "576x384", "320x512"]);

// key v2: v1 stamped jobs as "asked" merely for SHOWING the card, which
// buried unanswered offers forever — the new contract is answered-only
function _gobigAsked() {
  try { return new Set(JSON.parse(localStorage.getItem("pf_gobig_answered") || "[]")); }
  catch (_) { return new Set(); }
}

// ── Session report: ONE popup per queue drain, session totals ───────
// Server tracks: first image queued -> start; each finished image -> +1 and
// credit its worker; a finish that empties the queue -> final end time. When
// that closed session appears with a NEW seq, report it once and ack (zero).
let _sessReportedSeq = -1;
async function checkSessionReport() {
  let s;
  try { s = await api("/api/session/stats"); } catch (_) { return; }
  window.__sessStats = s;                      // the Queue tab's overall timer reads this
  if (!s || !s.closed) return;
  if (s.seq === _sessReportedSeq) return;      // already shown this drain
  _sessReportedSeq = s.seq;
  try {
    if ((s.count || 0) + (s.failed || 0) > 0 &&
        !document.querySelector(".run-done-overlay")) {
      showSessionPopup(s);
    }
  } finally {
    try { await api("/api/session/stats/ack", { method: "POST" }); } catch (_) {}
  }
}

function showSessionPopup(s) {
  const total = (s.elapsed != null) ? fmtDuration(s.elapsed) : "—";
  const per = (s.count && s.elapsed) ? fmtDuration(s.elapsed / s.count) : null;
  const workers = (s.workers || []).filter((w) => w && w.count > 0);
  const mvpSrc = s.mvp
    ? "/api/file?path=" + encodeURIComponent(s.mvp)
    : "";
  document.querySelectorAll(".run-done-overlay").forEach((n) => n.remove());
  const ov = document.createElement("div");
  ov.className = "run-done-overlay done";
  ov.innerHTML =
    `<div class="run-done-card">` +
    `<h2>Queue complete</h2>` +
    `<div class="run-done-time">${total}</div>` +
    `<div class="run-done-stats">` +
    `<span><strong>${s.count || 0}</strong> image${s.count === 1 ? "" : "s"}</span>` +
    (s.failed ? `<span class="bad"><strong>${s.failed}</strong> failed</span>` : "") +
    (per ? `<span>${per} / image</span>` : "") +
    `</div>` +
    (mvpSrc
      ? `<img class="run-done-img" src="${mvpSrc}" alt="best of the batch" ` +
        `onerror="this.style.display='none'" />`
      : "") +
    (workers.length
      ? `<div class="run-done-workers">` +
        workers.map((w) =>
          `<span><strong>${escapeHtml(String(w.name))}</strong> · ${w.count}</span>`
        ).join("") + `</div>`
      : "") +
    `<button type="button" class="primary run-done-close">Close</button>` +
    `</div>`;
  document.body.appendChild(ov);
  const close = () => ov.remove();
  ov.querySelector(".run-done-close").onclick = close;
  ov.onclick = (e) => { if (e.target === ov) close(); };
  document.addEventListener("keydown", function esc(e) {
    if (e.key === "Escape") { close(); document.removeEventListener("keydown", esc); }
  });
}

/** Did this job actually produce a clip? */
function _vidJobProduced(j) {
  const r = (j || {}).result || {};
  const outs = (r.results || []).map((x) => x && (x.out || x.mp4 || "")).filter(Boolean);
  return outs.length > 0;
}


/** The card shown when a video job finished having produced nothing.
 *
 *  Separate from the "grow it?" card on purpose: this one has no clip to
 *  show, no decision to offer, and one job — telling you why. */
function showVideoFailedCard(j) {
  if (document.querySelector(".gobig-overlay")) return;
  const r = j.result || {};
  const errs = [...new Set((r.results || [])
    .map((x) => (x && x.error) || "").filter(Boolean))];
  const markAnswered = () => {
    try {
      localStorage.setItem("pf_gobig_answered",
        JSON.stringify([..._gobigAsked(), j.id].slice(-60)));
    } catch (_) {}
  };
  const ov = document.createElement("div");
  ov.className = "run-done-overlay gobig-overlay failed";
  ov.innerHTML =
    `<div class="run-done-card" style="position:relative">` +
    `<button type="button" class="vfx" title="Dismiss" ` +
    `style="position:absolute;top:.5rem;right:.6rem;min-width:2rem">✖</button>` +
    `<h2>🚫 Video did not render</h2>` +
    `<div class="run-done-stats"><span>${escapeHtml(j.label || j.id)}</span></div>` +
    `<div class="run-done-noimg run-done-failed">` +
      (errs.length
        ? escapeHtml(errs.join(" · "))
        : "No reason was recorded. Check the video history.") +
    `</div>` +
    `<div class="row" style="justify-content:flex-end;gap:.5rem;margin-top:.8rem">` +
    `<button type="button" class="vfclose primary">Close</button></div></div>`;
  document.body.appendChild(ov);
  const close = () => { markAnswered(); ov.remove(); };
  ov.querySelector(".vfclose").onclick = close;
  ov.querySelector(".vfx").onclick = close;
  ov.onclick = (e) => { if (e.target === ov) close(); };
}

function checkGoBigOffers() {
  if (document.querySelector(".gobig-overlay")) return;   // one ask at a time
  const asked = _gobigAsked();

  // A job that produced nothing gets its OWN card. Offering "like it? grow it"
  // over a render that never happened is nonsense — there is nothing to like
  // and nothing to grow, and it buries the reason it failed.
  const bad = (window.__vidq || []).find((x) =>
    ["i2v", "t2v", "ltx"].includes(x.kind) && x.status === "done" &&
    !_vidJobProduced(x) && !asked.has(x.id));
  if (bad) { showVideoFailedCard(bad); return; }

  const j = (window.__vidq || []).find((x) =>
    x.kind === "i2v" && x.status === "done" &&
    _vidJobProduced(x) &&
    _GOBIG_SMALL.has(String(x.size || "").toLowerCase()) &&
    !asked.has(x.id));
  if (!j) return;
  // The offer stays until it is ANSWERED. Only Yes / No / ✖ (✖ = No) mark it
  // handled — an F5 or a closed browser tab brings the card right back.
  const markAnswered = () => {
    try {
      localStorage.setItem("pf_gobig_answered",
        JSON.stringify([..._gobigAsked(), j.id].slice(-60)));
    } catch (_) {}
  };
  const remembered = localStorage.getItem("pf_gobig_size") || "832x1216";
  // The point of the card is JUDGING the clip — it must show the clip.
  // The finished job's result carries the animated webp; serve it through
  // /api/file like the gallery does. Animated webp plays in a plain <img>.
  const outs = (((j.result || {}).results) || [])
    .map((r) => r && (r.out || r.mp4 || ""))
    .filter(Boolean);
  const preview = outs.length
    ? outs.map((o) => {
        const src = "/api/file?path=" + encodeURIComponent(o);
        return /\.(mp4|webm|mkv|mov)$/i.test(o)
          ? `<video class="run-done-img" src="${escapeHtml(src)}" autoplay loop muted playsinline controls></video>`
          : `<img class="run-done-img" src="${escapeHtml(src)}" alt="clip preview" />`;
      }).join("")
    : (() => {
        // "No preview" is not the same as "it failed", and saying the former
        // when the latter is true wastes the reader's time. The job's own
        // result carries the reason — show it.
        const rs = ((j.result || {}).results) || [];
        const errs = [...new Set(rs.map((r) => (r && r.error) || "").filter(Boolean))];
        const failed = Number((j.result || {}).fail || 0);
        if (errs.length) {
          return `<div class="run-done-noimg run-done-failed">` +
            `<strong>This clip did not render.</strong><br/>` +
            escapeHtml(errs.join(" · ")) + `</div>`;
        }
        if (failed) {
          return `<div class="run-done-noimg run-done-failed">` +
            `<strong>${failed} clip(s) failed</strong> — no reason was recorded. ` +
            `Check the video history.</div>`;
        }
        // Rendered, but the file could not be shown: a real distinction, and
        // the one a wrong output path produces.
        return `<div class="run-done-noimg">The render reported success but no ` +
          `file could be read. Check the video history and the ComfyUI output ` +
          `folder.</div>`;
      })();
  const ov = document.createElement("div");
  ov.className = "run-done-overlay gobig-overlay done";
  ov.innerHTML =
    `<div class="run-done-card" style="position:relative">` +
    `<button type="button" id="gobigX" title="Same as Good Enough" ` +
    `style="position:absolute;top:.5rem;right:.6rem;min-width:2rem">✖</button>` +
    `<h2>🎬 Small clip finished</h2>` +
    `<div class="run-done-stats"><span>${escapeHtml(j.label || j.id)}</span>` +
    `<span>${escapeHtml(String(j.size || "512×320"))}</span></div>` +
    preview +
    `<p class="hint" style="margin:.4rem 0 .8rem">Like it? Grow it, ` +
    `re-run the same prompt at full size.</p>` +
    `<div class="row" style="justify-content:center;gap:.6rem;flex-wrap:wrap">` +
    `<select id="gobigSize">` +
    _GOBIG_SIZES.map((s) =>
      `<option value="${s.v}"${s.v === remembered ? " selected" : ""}>${s.label}</option>`
    ).join("") +
    `</select>` +
    `<button type="button" class="primary" id="gobigYes">🧪 Grow</button>` +
    `<button type="button" id="gobigNo">Spare It</button>` +
    `<button type="button" class="danger" id="gobigKill">💀 Destroy It</button>` +
    `</div></div>`;
  document.body.appendChild(ov);
  const closeNo = () => { markAnswered(); ov.remove(); };   // ✖ / Spare / backdrop
  ov.querySelector("#gobigNo").onclick = closeNo;
  ov.querySelector("#gobigX").onclick = closeNo;   // ✖ = Spare It
  ov.onclick = (e) => { if (e.target === ov) closeNo(); };
  ov.querySelector("#gobigKill").onclick = async () => {
    if (!(await confirmDelete(
      "Destroy this clip? It goes to the Spawning Pool and can be brought back from the Vault.\n\n"
    ))) return;
    let gone = 0;
    for (const o of outs) {
      // the clip is a webp + an mp4 twin with the same stem — destroy both
      const targets = [o];
      if (/\.webp$/i.test(o)) targets.push(o.replace(/\.webp$/i, ".mp4"));
      for (const t of targets) {
        try {
          await api("/api/video/webp/delete", {
            method: "POST", body: JSON.stringify({ path: t }),
          });
          gone++;
        } catch (_) { /* twin may not exist — fine */ }
      }
    }
    skToast(gone ? `Destroyed (${gone} file${gone === 1 ? "" : "s"})` : "Nothing deleted", gone ? "ok" : "bad");
    if (typeof refreshGallery === "function") try { refreshGallery(); } catch (_) {}
    markAnswered();
    ov.remove();
  };
  ov.querySelector("#gobigYes").onclick = async () => {
    const size = ov.querySelector("#gobigSize").value;
    try { localStorage.setItem("pf_gobig_size", size); } catch (_) {}
    try {
      const r = await api(`/api/video/queue/${j.id}/rerun-size`, {
        method: "POST",
        body: JSON.stringify({ size }),
      });
      skToast(`Full-size rerun queued (${r.job_id} · ${size}) — expect ~35-45 min`, "ok");
      markAnswered();
      ov.remove();
    } catch (e) {
      // rerun failed → NOT answered; the card survives so you can retry
      skToast("Rerun failed: " + e.message, "bad");
    }
  };
}

// Never start a second round while one is still out: with a big queue a round
// can take longer than the 2 s timer, and overlapping rounds piled up.
let _ltxPollBusy = false;
async function pollLtxProgress() {
  if (_ltxPollBusy) return;
  _ltxPollBusy = true;
  try { await _pollLtxProgressOnce(); } finally { _ltxPollBusy = false; }
}

async function _pollLtxProgressOnce() {
  // The queue poll below is what drives EVERY finished-job refresh: the
  // gallery, the finished strip, the video history grids. It must not depend
  // on the LTX progress call. One error from /api/ltx/progress used to return
  // early here and silently stop the whole auto-refresh chain until the page
  // was reloaded by hand. An empty progress object is harmless - every reader
  // below already tests p.active / p.kind before using it.
  let p = {};
  try {
    p = (await api("/api/ltx/progress")) || {};
  } catch (_) {
    p = {};
  }
  try {
    const q = await vqFetch();          // shared, one at a time, slower when the queue is big
    _vqLanes = q.lanes || {};
    _vqMulti = !!q.multi;
    // Per-box boards, so a live line can sit above EVERY busy lane rather
    // than only the first one that happens to be rendering.
    try {
      const lp = await api("/api/gen/progress/lanes");
      _vqLaneProgress = lp.lanes || {};
      _vqDefaultLane = lp.default || "";
    } catch (_) {}
    renderVidQueue();
    renderHeldBar();
    renderQueueControl();
    try { _qPaintBoxes(); if (_qTabOpen() && (q.boxes || []).some((b) => b.paid && b.on)) _qLoadBuzz(); } catch (_) {}
    renderQueueTab();
    try { _qPaintJob(); } catch (_) {}
    try { renderJailTab(); } catch (_) {}
    try { qgPaintBoxViews(); qgApplyBoxToCkptList(); } catch (_) {}
    // Keep the progress box counting. Its own poll only started when you pressed Run on THIS page, or when the page
    // loaded while a run was already going. A job the queue starts later (the normal case) never started it, so the
    // box sat at 0 / 4 for good. Any running picture job starts it now.
    if (!genPollTimer && (window.__vidq || []).some((j) => j.status === "running" && j.kind === "img")) startGenPoll();
    updateEditStatus();
    checkGoBigOffers();
    checkSessionReport();
    renderResumeBanner(q.meta);
  } catch (_) {}
  // Text→Video bar (its panel is managed by pollT2v)
  const t2vBar = $("#t2vSegBar");
  if (t2vBar && (p.kind === "t2v" || !p.kind)) {
    if (p.active || p.done) renderSegBar(t2vBar, p);
  }
  // LTX Anim (i2v) panel with the weaving chibi
  const panel = $("#ltxSegPanel");
  const showI2v = p.active && p.kind === "i2v";
  if (panel) panel.style.display = showI2v ? "" : "none";
  if (showI2v) {
    renderSegBar($("#ltxSegBar"), p);
    if ($("#ltxSegLabel")) $("#ltxSegLabel").textContent = segPhaseText(p);
    if ($("#ltxSegElapsed"))
      $("#ltxSegElapsed").textContent = `${p.elapsed}s · ${Math.round(p.overall_pct)}%`;
  }
  // enrich the t2v head with segment detail + percent while it runs.
  // While the board is active for t2v, THIS poller is the only writer of the
  // status label/elapsed — pollT2v stays hands-off (no 2-poller flicker).
  window.__ltxProgT2vActive = !!(p.active && p.kind === "t2v");
  if (p.active && p.kind === "t2v") {
    if ($("#t2vStatusLabel")) $("#t2vStatusLabel").textContent = segPhaseText(p);
    if ($("#t2vElapsed"))
      $("#t2vElapsed").textContent = `${p.elapsed}s · ${Math.round(p.overall_pct)}%`;
  }
}
setInterval(pollLtxProgress, 2000);

async function pollT2v() {
  let st;
  try { st = await api("/api/ltx/t2v/status"); } catch (_) { return; }
  const panel = $("#t2vProgress"), lbl = $("#t2vStatusLabel"),
        el = $("#t2vElapsed"), ph = $("#t2vPlaceholder"), vid = $("#t2vResult");
  if (st.running) {
    if (panel) panel.style.display = "";
    // once real step data flows, the segmented poller owns these labels
    if (lbl && !window.__ltxProgT2vActive)
      lbl.textContent =
        st.phase === "freeing VRAM"
          ? "Freeing VRAM…"
          : st.phase === "generating"
            ? "Generating…"
            : st.phase || "Working…"; // e.g. "starting video engine… 12s"
    if (el && !window.__ltxProgT2vActive) el.textContent = `${st.elapsed || 0}s`;
    if (ph) ph.style.display = "";
    if (vid) vid.style.display = "none";
    // reflect the true state on the button, and make sure the poll loop is
    // alive even after a page refresh mid-run
    // queueing is allowed — the button stays clickable while rendering
    const btn = $("#btnT2vRun");
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Queue another video";
    }
    if ($("#btnT2vCancel")) $("#btnT2vCancel").disabled = false;
    if (!_t2vPollTimer) _t2vPollTimer = setInterval(pollT2v, 2000);
    return;
  }
  // not running — but is a t2v waiting in the shared queue behind something?
  const t2vPending = (window.__vidq || []).some(
    (j) => j.kind === "t2v" && ["queued", "running"].includes(j.status)
  );
  if (t2vPending) {
    if (panel) panel.style.display = "";
    if (lbl) lbl.textContent = "Queued — waiting for the GPU…";
    if (ph) ph.style.display = "";
    if (vid) vid.style.display = "none";
    if (!_t2vPollTimer) _t2vPollTimer = setInterval(pollT2v, 2000);
    return;
  }
  // finished
  clearInterval(_t2vPollTimer); _t2vPollTimer = null;
  if ($("#btnT2vRun")) { $("#btnT2vRun").disabled = false; $("#btnT2vRun").textContent = "Generate video"; }
  if ($("#btnT2vCancel")) $("#btnT2vCancel").disabled = true;
  if (st.error) {
    if (lbl) lbl.textContent = "Failed";
    if (ph) { ph.style.display = ""; ph.textContent = "Failed: " + st.error; }
    if (vid) vid.style.display = "none";
    return;
  }
  if (st.result) {
    if (lbl) lbl.textContent = `Done — ${st.result.render_s}s`;
    if (el) el.textContent = "";
    if (ph) ph.style.display = "none";
    if (vid) { vid.src = st.result.src; vid.style.display = ""; vid.play().catch(() => {}); }
    loadT2vHistory();
  }
}
if ($("#btnT2vCancel")) {
  $("#btnT2vCancel").onclick = async () => {
    if (!(await skCancelGuard("Cancel the current video render?"))) return;
    $("#btnT2vCancel").disabled = true;
    try {
      await api("/api/ltx/cancel", { method: "POST" });
      if ($("#t2vStatusLabel")) $("#t2vStatusLabel").textContent = "Cancelling…";
    } catch (e) {
      alert("Cancel failed: " + e.message);
    }
  };
}
if ($("#btnT2vRun")) {
  $("#btnT2vRun").onclick = async () => {
    const prompt = ($("#t2vPrompt") && $("#t2vPrompt").value || "").trim();
    if (!prompt) { skToast("Enter a prompt."); return; }
    await hermesGate();
    const seedRaw = ($("#t2vSeed") && $("#t2vSeed").value || "").trim();
    const body = {
      prompt,
      size: $("#t2vSize") ? $("#t2vSize").value : "384x576",
      seconds: $("#t2vSeconds") ? parseInt($("#t2vSeconds").value, 10) : 6,
      seed: (seedRaw === "" || seedRaw === "-1") ? null : parseInt(seedRaw, 10),
      smooth: $("#t2vSmooth") ? $("#t2vSmooth").checked : false,
      nsfw: sfwIsNsfw("t2vSfwSwitch"),
    };
    const btn = $("#btnT2vRun");
    btn.disabled = true; btn.textContent = "Queuing…";
    try {
      const r = await api("/api/ltx/t2v", { method: "POST", body: JSON.stringify(body) });
      const el = $("#t2vElapsed");
      if (el)
        el.textContent =
          `seed ${r.seed} · ${r.size} · ${r.seconds}s` +
          (r.position > 0 ? ` · queued (#${r.position} ahead)` : "");
      if (_t2vPollTimer) clearInterval(_t2vPollTimer);
      _t2vPollTimer = setInterval(pollT2v, 2000);
      pollT2v();
    } catch (e) {
      alert("Text-to-video failed to queue: " + e.message);
    }
    btn.disabled = false;
    btn.textContent = "Generate video";
  };
}

{ const _rs = $("#btnLtxRefreshStack"); if (_rs) _rs.onclick = loadLtxStack; }
{ const _lg = $("#ltxLogging"); if (_lg) _lg.onchange = async () => {
    const st = $("#ltxLoggingState"); if (st) st.textContent = "…";
    try { const r = await api("/api/ltx/logger", { method: "POST", body: JSON.stringify({ enabled: _lg.checked }) });
      if (st) st.textContent = r.enabled ? (r.running ? "(on · running)" : "(on · starting…)") : "(off)";
    } catch (e) { if (st) st.textContent = "(error)"; }
  };
}
$("#btnLtxLoadStills").onclick = loadLtxStills;
$("#ltxSourceRun").onchange = loadLtxStills;
$("#btnLtxUseGallerySel").onclick = useGallerySelectionForLtx;
$("#btnLtxSelectAll").onclick = () => {
  ltxStills.forEach((i) => ltxSelected.add(i.path));
  renderLtxSources();
};
$("#btnLtxClearSel").onclick = () => {
  ltxSelected.clear();
  renderLtxSources();
};
// External images (not from app gallery)
if ($("#btnLtxOpenFiles") && $("#ltxFileInput")) {
  $("#btnLtxOpenFiles").onclick = () => $("#ltxFileInput").click();
  $("#ltxFileInput").onchange = () => {
    uploadLtxFiles($("#ltxFileInput").files);
    $("#ltxFileInput").value = "";
  };
}
if ($("#btnLtxOpenFolder") && $("#ltxFolderInput")) {
  $("#btnLtxOpenFolder").onclick = () => $("#ltxFolderInput").click();
  $("#ltxFolderInput").onchange = () => {
    uploadLtxFiles($("#ltxFolderInput").files);
    $("#ltxFolderInput").value = "";
  };
}
if ($("#btnLtxOpenPath")) {
  $("#btnLtxOpenPath").onclick = () => {
    const p = window.prompt(
      "Absolute path on this PC (file or folder).\nExample: D:\\\\Photos\\\\ref.png  or  E:\\\\stills\\\\batch",
      ""
    );
    if (p) importLtxLocalPath(p);
  };
}
if ($("#btnLtxTop")) {
  $("#btnLtxTop").onclick = () => {
    // Very top of the page — shows the header (Restart SF, status, etc.).
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
}
if ($("#btnLtxBottom")) {
  $("#btnLtxBottom").onclick = () => {
    // Past the (possibly huge) image grid → land on the Vision/motion prompt.
    const vb = document.querySelector("#tab-ltx .ltx-vision-box");
    if (vb) vb.scrollIntoView({ behavior: "smooth", block: "start" });
    else window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
  };
}
if ($("#btnLtxAddFolder")) {
  $("#btnLtxAddFolder").onclick = addLtxFolder;
}
if ($("#btnLtxRemoveFolder")) {
  $("#btnLtxRemoveFolder").onclick = () => removeLtxFolder(null);
}
if ($("#btnLtxVisionRefresh")) {
  $("#btnLtxVisionRefresh").onclick = () => refreshLtxVisionPrompt(true);
}
if ($("#btnLtxVisionGen")) {
  $("#btnLtxVisionGen").onclick = () => refreshLtxVisionPrompt(false);
}
// Keep map in sync when user edits the textarea
if ($("#ltxVisionPrompt")) {
  $("#ltxVisionPrompt").addEventListener("change", () => {
    const primary = [...ltxSelected][0];
    if (primary) ltxVisionByPath[primary] = $("#ltxVisionPrompt").value;
  });
  $("#ltxVisionPrompt").addEventListener("blur", () => {
    const primary = [...ltxSelected][0];
    if (primary) ltxVisionByPath[primary] = $("#ltxVisionPrompt").value;
  });
}
$("#btnLtxRun").onclick = async () => {
  const log = $("#ltxLog");
  const paths = [...ltxSelected];
  if (!paths.length) {
    alert("Select one or more stills");
    return;
  }
  const backend = ($("#animBackendSelect") && $("#animBackendSelect").value) || "ltx";
  if (backend && backend !== "ltx") {
    log.textContent = `Animation backend "${backend}" is not available. Use LTX 2.3.\n`;
    return;
  }

  // Persist current textarea into map for primary selection
  const primary = paths[0];
  if ($("#ltxVisionPrompt") && $("#ltxVisionPrompt").value.trim()) {
    ltxVisionByPath[primary] = $("#ltxVisionPrompt").value.trim();
  }
  // Auto-generate missing prompts so run always has a motion string
  const missing = paths.filter((p) => !ltxVisionByPath[p] || !String(ltxVisionByPath[p]).trim());
  if (missing.length) {
    log.textContent = `Generating vision prompts for ${missing.length} still(s)…\n`;
    try {
      await refreshLtxVisionPrompt(false);
    } catch (_) {}
  }
  const vision_prompts = {};
  paths.forEach((p) => {
    if (ltxVisionByPath[p]) vision_prompts[p] = ltxVisionByPath[p];
  });
  const durEl = document.querySelector('input[name="ltxDuration"]:checked');
  const seconds = durEl ? parseInt(durEl.value, 10) : 6;
  const sizeEl = $("#ltxSize");
  const size = sizeEl ? sizeEl.value : "384x576";
  const fpsEl = document.querySelector('input[name="ltxFps"]:checked');
  const smooth = fpsEl ? fpsEl.value === "60" : false; // 60 = native30 + RIFE x2
  const body = {
    paths,
    run_id: $("#ltxRunId").value || null,
    dry_run: $("#ltxDryRun").checked,
    extra_lora_names: [],
    vision_prompts,
    seconds,
    size,
    smooth,
    nsfw: sfwIsNsfw("ltxSfwSwitch"),
  };
  log.textContent = `Running LTX on ${paths.length} still(s)… ${seconds}s @ ${size}${smooth ? " 2×fps" : ""} · ${body.nsfw ? "NSFW ckpt" : "SFW ckpt"} dry_run=${body.dry_run}\n`;
  if (vision_prompts[primary]) {
    log.textContent += "motion: " + vision_prompts[primary].slice(0, 160) + "…\n";
  }
  // Free VRAM for the video gen (stops Gemma if it's running). Any prompts were
  // already generated above (Gemma auto-starts for those).
  await stopGemmaForVram(log);
  if ($("#btnLtxCancel")) $("#btnLtxCancel").disabled = false;
  try {
    // Enqueues on the shared video queue and returns immediately — click Run
    // again any time to line up the next batch.
    const r = await api("/api/ltx/run", { method: "POST", body: JSON.stringify(body) });
    log.textContent += r.position > 0
      ? `Queued (${r.position} job(s) ahead) — job ${r.job_id}\n`
      : `Started — job ${r.job_id}\n`;
    watchVidJob(r.job_id, log);
  } catch (e) {
    log.textContent += "ERROR: " + e.message + "\n";
  }
};

// Poll the shared video queue until a job finishes, then log + refresh.
function watchVidJob(jobId, log) {
  const t = setInterval(async () => {
    let q;
    try {
      q = await vqFetch();          // shared reader: no pile-up with a big queue
    } catch (_) {
      return;
    }
    const j = (q.jobs || []).find((x) => x.id === jobId);
    if (j && !["done", "error", "cancelled"].includes(j.status)) return;
    clearInterval(t);
    if (!j) return;
    if (j.status === "done") {
      const r = j.result || {};
      if (log && r.run_id !== undefined) {
        log.textContent += `run_id=${r.run_id}  ok=${r.ok}  fail=${r.fail}\n`;
        (r.results || []).forEach((row) => {
          if (row.error) log.textContent += `FAIL ${row.source}: ${row.error}\n`;
          else {
            log.textContent += `OK ${row.pretty} → ${row.out}\n`;
            if (row.vision_prompt) log.textContent += `  vision: ${row.vision_prompt.slice(0, 120)}…\n`;
          }
        });
        // Do NOT copy r.run_id back into the Run id box. This used to, so the
        // NEXT press of Run silently re-used the last run's id and folder -
        // every later clip of the same still landed on the same file. The box
        // is for a run id you type on purpose; blank means "make a new one".
        renderLtxOutputs(r.results || []);
      }
      loadLtxHistory();
      loadT2vHistory();
      refreshRuns();
    } else if (log) {
      log.textContent += `Job ${j.status}: ${j.error || ""}\n`;
    }
    // grey the Cancel button only if nothing is left running
    const busy = (q.jobs || []).some((x) => x.status === "running");
    if ($("#btnLtxCancel")) $("#btnLtxCancel").disabled = !busy;
  }, 3000);
}

if ($("#btnLtxCancel")) {
  $("#btnLtxCancel").onclick = async () => {
    if (!(await skCancelGuard("Cancel the current video render?"))) return;
    const log = $("#ltxLog");
    $("#btnLtxCancel").disabled = true;
    if (log) log.textContent += "Cancelling… (interrupting Comfy job + clearing queue)\n";
    try {
      const r = await api("/api/ltx/cancel", { method: "POST" });
      if (log) {
        log.textContent += `Cancelled — interrupted=${r.interrupted} queue_cleared=${r.queue_cleared}\n`;
      }
    } catch (e) {
      if (log) log.textContent += "Cancel ERROR: " + e.message + "\n";
    }
    // The in-flight /api/ltx/run will return shortly with an interrupted result.
  };
}

// ── Resource bar (outline §7) ────────────────────────────────
let _profilesCache = null;
function pctClass(p) {
  if (p == null) return "";
  if (p >= 90) return "hot";
  if (p >= 75) return "warm";
  return "";
}

function applyResourceSample(r) {
  const cpu = r.cpu_percent != null ? `CPU ${Number(r.cpu_percent).toFixed(0)}%` : "CPU …";
  const ram =
    r.ram_used_gb != null
      ? `RAM ${r.ram_used_gb}/${r.ram_total_gb} GB (${r.ram_percent ?? "?"}%)`
      : "RAM …";
  const gpu = r.gpu_name
    ? `GPU ${r.gpu_name}${r.gpu_util_percent != null ? " · " + r.gpu_util_percent + "%" : ""}`
    : "GPU …";
  const vram =
    r.vram_total_gb != null
      ? `VRAM ${r.vram_used_gb ?? "?"}/${r.vram_total_gb} GB (${r.vram_percent ?? "?"}%)`
      : "VRAM …";
  if ($("#resCpu")) {
    $("#resCpu").textContent = cpu;
    $("#resCpu").className = pctClass(r.cpu_percent);
  }
  if ($("#resRam")) {
    $("#resRam").textContent = ram;
    $("#resRam").className = pctClass(r.ram_percent);
  }
  if ($("#resGpu")) $("#resGpu").textContent = gpu;
  if ($("#resVram")) {
    $("#resVram").textContent = vram;
    $("#resVram").className = pctClass(r.vram_percent);
  }
  if ($("#resTier") && r.efficiency) {
    const note = r.efficiency.force_tiled_vae ? " · tiled VAE" : "";
    const un = r.efficiency.force_model_unload ? " · unload" : "";
    $("#resTier").textContent = `eff${note}${un}`;
  }
}

async function refreshResources() {
  try {
    const r = await api("/api/resources");
    applyResourceSample(r);
  } catch (_) {
    if ($("#resCpu")) $("#resCpu").textContent = "CPU n/a";
  }
  try {
    const p = await api("/api/profiles");
    _profilesCache = p;
    const t = p.vram_tier;
    if ($("#resTier") && t) {
      const eff = p.efficiency || {};
      const flags = [
        eff.force_tiled_vae ? "tiledVAE" : null,
        eff.force_model_unload ? "unload" : null,
      ]
        .filter(Boolean)
        .join("+");
      $("#resTier").textContent =
        `Tier ${t.label || t.id} · ${p.vram_gb || "?"} GB` + (flags ? ` · ${flags}` : "");
    }
    fillProfileSelects(p);
  } catch (_) {}
}

function startResourceSSE() {
  try {
    const es = new EventSource("/api/resources/stream");
    es.onmessage = (ev) => {
      try {
        applyResourceSample(JSON.parse(ev.data));
      } catch (_) {}
    };
    es.onerror = () => {
      es.close();
      // fallback polling already running
    };
  } catch (_) {}
}

function fillProfileSelects(p) {
  const imgSel = $("#imageProfileSelect");
  if (imgSel && p.image) {
    // Prefer: user preference → current select → server saved → illustrious
    // Do NOT wipe user's anima choice on every resource poll.
    const cur =
      _preferredImageProfile ||
      imgSel.value ||
      (p.generation && p.generation.image_profile) ||
      "illustrious";
    const prevValue = imgSel.value;
    imgSel.innerHTML = p.image
      .map((row) => {
        const dis = row.available ? "" : " disabled";
        const mark = row.available ? "" : " (VRAM)";
        const st = row.status && row.status !== "production" ? ` [${row.status}]` : "";
        return `<option value="${escapeHtml(row.id)}"${dis}>${escapeHtml(row.label || row.id)}${st}${mark}</option>`;
      })
      .join("");
    const want = String(cur).toLowerCase();
    if ([...imgSel.options].some((o) => o.value === want && !o.disabled)) {
      imgSel.value = want;
    } else if ([...imgSel.options].some((o) => o.value === want)) {
      // Profile exists but greyed — still select it (user may force) so Run uses it
      imgSel.value = want;
    } else if (prevValue && [...imgSel.options].some((o) => o.value === prevValue)) {
      imgSel.value = prevValue;
    } else {
      const first = [...imgSel.options].find((o) => !o.disabled);
      if (first) imgSel.value = first.value;
    }
    _preferredImageProfile = imgSel.value || _preferredImageProfile;
    const chosen = (p.image || []).find((x) => x.id === imgSel.value);
    if ($("#imageProfileHint") && chosen) {
      $("#imageProfileHint").textContent = chosen.available
        ? `${chosen.architecture || ""} · LoRAs: ${(chosen.compatible_lora_families || []).join(", ")}`
        : "Greyed — not enough VRAM for this profile";
    }
  }
  const animSel = $("#animBackendSelect");
  if (animSel && p.anim) {
    const cur = animSel.value || "ltx";
    animSel.innerHTML = p.anim
      .map((row) => {
        const dis = row.available ? "" : " disabled";
        const mark = row.available ? "" : " (VRAM)";
        const st = row.status && row.status !== "production" ? ` [${row.status}]` : "";
        return `<option value="${escapeHtml(row.id)}"${dis}>${escapeHtml(row.label || row.id)}${st}${mark}</option>`;
      })
      .join("");
    if ([...animSel.options].some((o) => o.value === cur && !o.disabled)) animSel.value = cur;
    else {
      const first = [...animSel.options].find((o) => !o.disabled);
      if (first) animSel.value = first.value;
    }
    onAnimBackendChange();
  }
}

function onAnimBackendChange() {
  const b = ($("#animBackendSelect") && $("#animBackendSelect").value) || "ltx";
  const hint = $("#animBackendHint");
  const row = (_profilesCache && _profilesCache.anim || []).find((x) => x.id === b);
  if (hint && row) {
    const q = row.recommended_quant;
    hint.textContent = row.available
      ? (q && q.filename ? `quant: ${q.filename}` : row.status || "")
      : "Unavailable at this VRAM tier";
  }
  const btn = $("#btnLtxRun");
  if (btn) btn.textContent = "Run LTX I2V";
}

// ── Downloads keys + CivitAI search (Donut/Civicomfy guided) ─
async function loadDownloadKeys() {
  try {
    const k = await api("/api/downloads/keys");
    const st = $("#dlKeysStatus");
    if (st) {
      st.textContent =
        (k.message || "") +
        (k.civitai_set ? ` · CivitAI ${k.civitai_hint} (${k.civitai_source})` : " · CivitAI missing") +
        (k.hf_set ? ` · HF ${k.hf_hint} (${k.hf_source})` : " · HF missing");
    }
    // placeholders + tooltips reflect the ACTUAL key state
    const civ = $("#dlCivitKey");
    if (civ) {
      civ.placeholder = k.civitai_set
        ? `saved ${k.civitai_hint} (${k.civitai_source}) — enter to replace`
        : "NO KEY — paste your CivitAI key (civitai.com/user/account/security)";
      civ.title = k.civitai_set
        ? `CivitAI key saved (${k.civitai_source})`
        : "No CivitAI key sealed — downloads from CivitAI will fail";
    }
    const hf = $("#dlHfToken");
    if (hf) {
      hf.placeholder = k.hf_set
        ? `saved ${k.hf_hint} (${k.hf_source}) — enter to replace`
        : "NO TOKEN — paste your HuggingFace token (hf_…)";
      hf.title = k.hf_set
        ? `HuggingFace token saved (${k.hf_source})`
        : "No HuggingFace token sealed — gated/private HF downloads will fail";
    }
    const panel = $("#dlSearchPanel");
    if (panel) {
      panel.classList.toggle("dl-unlocked", !!k.tab_unlocked);
      panel.classList.toggle("dl-locked", !k.tab_unlocked);
    }
  } catch (e) {
    if ($("#dlKeysStatus")) $("#dlKeysStatus").textContent = "Keys error: " + e.message;
  }
}

if ($("#btnDlSaveKeys")) {
  $("#btnDlSaveKeys").onclick = async () => {
    const body = {};
    const c = ($("#dlCivitKey") && $("#dlCivitKey").value) || "";
    const h = ($("#dlHfToken") && $("#dlHfToken").value) || "";
    if (c) body.civitai_api_key = c;
    if (h) body.hf_token = h;
    if (!c && !h) {
      alert("Enter at least one key to save");
      return;
    }
    try {
      await api("/api/downloads/keys", { method: "PUT", body: JSON.stringify(body) });
      if ($("#dlCivitKey")) $("#dlCivitKey").value = "";
      if ($("#dlHfToken")) $("#dlHfToken").value = "";
      await loadDownloadKeys();
      alert("Keys saved to data/download_keys.json (local only, gitignored)");
    } catch (e) {
      alert(e.message);
    }
  };
}

async function loadDlRootHint() {
  try {
    const t = await api("/api/downloads/type-map");
    if ($("#dlRootHint")) {
      let msg =
        `Download root: ${t.download_root || t.download_root_hint || "?"} · max concurrent ${t.max_concurrent || 2}`;
      const vp = t.vram_plan;
      if (vp) {
        msg += ` · VRAM ${vp.vram_gb || "?"} GB`;
        if (vp.tier) msg += ` (${vp.tier.label || vp.tier.id})`;
        const r = vp.recommend || {};
        if (r.fluxkrea2) msg += ` · Flux: ${r.fluxkrea2}`;
      }
      $("#dlRootHint").textContent = msg;
    }
  } catch (_) {}
}

// Registry names (real file -> friendly). Kept 10 s so the 1-2 s job poll
// does not ask the server every time.
let _dlNames = {};
let _dlNamesAt = 0;
async function _dlLoadNames() {
  if (Date.now() - _dlNamesAt < 10000) return;
  _dlNamesAt = Date.now();
  try {
    const r = await api("/api/checkpoints/names");
    const m = {};
    Object.entries(r.names || {}).forEach(([k, v]) => {
      if (v && v.friendly) {
        m[k] = v.friendly;
        m[k.split(/[\\/]/).pop()] = v.friendly;
      }
    });
    _dlNames = m;
  } catch (_) {}
}
function _dlFriendly(j) {
  const base = String(j.filename || "").split(/[\\/]/).pop();
  return (j.meta && j.meta.friendly_name) || _dlNames[j.filename] || _dlNames[base] || j.filename;
}

const _dlSpeed = {}; // job id → [epoch_ms, bytes_done] for MB/s estimate

function _dlJobHtml(j, active) {
  const pct =
    j.bytes_total > 0
      ? Math.min(100, Math.round((100 * j.bytes_done) / j.bytes_total))
      : j.status === "done"
        ? 100
        : 0;
  const mb = (n) => (n / (1024 * 1024)).toFixed(1);
  // transfer speed from last poll delta
  let speed = "";
  if (j.status === "running") {
    const prev = _dlSpeed[j.id];
    const now = Date.now();
    if (prev && now > prev[0] && j.bytes_done >= prev[1]) {
      const bps = ((j.bytes_done - prev[1]) / (now - prev[0])) * 1000;
      if (bps > 0) speed = ` · ${(bps / (1024 * 1024)).toFixed(1)} MB/s`;
    }
    _dlSpeed[j.id] = [now, j.bytes_done];
  } else {
    delete _dlSpeed[j.id];
  }
  const stCls =
    j.status === "done" ? "dl-st-done"
    : j.status === "error" ? "dl-st-err"
    : j.status === "paused" ? "dl-st-paused"
    : j.status === "cancelled" ? "dl-st-err"
    : "dl-st-run";
  let controls = "";
  if (active) {
    // An upload cannot be paused or resumed from here (the page that is sending it does that); it can be cancelled.
    if ((j.status === "running" || j.status === "queued") && j.source !== "upload")
      controls += `<button type="button" class="dl-ctl" data-act="pause" data-id="${escapeHtml(j.id)}">⏸ Pause</button>`;
    if (j.status === "paused" && j.source !== "upload")
      controls += `<button type="button" class="dl-ctl" data-act="resume" data-id="${escapeHtml(j.id)}">▶ Resume</button>`;
    controls += `<button type="button" class="dl-ctl dl-ctl-danger" data-act="cancel" data-id="${escapeHtml(j.id)}">✖ Cancel</button>`;
  } else if (j.status === "cancelled" || j.status === "error") {
    controls += `<button type="button" class="dl-ctl" data-act="resume" data-id="${escapeHtml(j.id)}">↻ Retry</button>`;
  }
  const bar = active
    ? `<div class="bar${j.status === "paused" ? " bar-paused" : ""}"><i style="width:${pct}%"></i></div>`
    : "";
  return `<div class="dl-job">
    <div class="dl-job-head">
      <span class="dl-st ${stCls}">${escapeHtml(j.status)}</span>
      <b title="${escapeHtml(j.filename)}">${escapeHtml(_dlFriendly(j))}</b>
      <span class="dl-job-ctls">${controls}</span>
    </div>
    <div class="meta">${escapeHtml(j.subdir)} → ${escapeHtml(j.dest || "")}</div>
    <div class="meta">${pct}% · ${mb(j.bytes_done)} / ${j.bytes_total ? mb(j.bytes_total) : "?"} MB${speed}${
      j.error && j.status === "error" ? " · " + escapeHtml(j.error) : ""
    }</div>
    ${bar}
  </div>`;
}

function _bindDlCtls(box) {
  box.querySelectorAll(".dl-ctl").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/api/downloads/jobs/${b.dataset.id}/${b.dataset.act}`, {
          method: "POST",
          body: "{}",
        });
      } catch (e) {
        alert(e.message);
      }
      refreshDlJobs();
    };
  });
}

async function refreshDlJobs() {
  const box = $("#dlJobs");
  const doneBox = $("#dlJobsDone");
  if (!box) return;
  try {
    const r = await api("/api/downloads/jobs");
    const jobs = r.jobs || [];
    await _dlLoadNames();
    const active = jobs.filter((j) => ["queued", "running", "paused"].includes(j.status));
    const finished = jobs.filter((j) => !["queued", "running", "paused"].includes(j.status));
    box.innerHTML = active.length
      ? active.map((j) => _dlJobHtml(j, true)).join("")
      : "<p class='hint'>No rituals in progress</p>";
    _bindDlCtls(box);
    if (doneBox) {
      doneBox.innerHTML = finished.length
        ? finished.slice(0, 15).map((j) => _dlJobHtml(j, false)).join("")
        : "<p class='hint'>Nothing summoned yet</p>";
      _bindDlCtls(doneBox);
    }
  } catch (e) {
    box.innerHTML = `<p class="hint">${escapeHtml(e.message)}</p>`;
  }
}

async function enqueueDownload(payload) {
  if (!("box" in payload)) payload.box = dlTargetBox();
  if (!("all_boxes" in payload)) payload.all_boxes = dlAllBoxesOn();
  const res = await api("/api/downloads/enqueue", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  await refreshDlJobs();

  // "All boxes" answers with a list, not one job. Say what actually happened:
  // how many boxes got it, and which ones could not be sent to and why.
  if (res.jobs) {
    const n = res.jobs.length;
    const already = res.jobs.filter((j) => (j.meta || {}).skipped_existing).length;
    let msg = `Queued on ${n} box${n === 1 ? "" : "es"}`;
    if (already) msg += ` (${already} already had it)`;
    skToast(msg, "ok");
    (res.skipped || []).forEach((s) => skToast(`${s.name} skipped — ${s.why}`));
    // Callers log one job line. Hand back this PC's job so they keep working.
    return { ...res.jobs[0], fanned: res };
  }
  return res;
}

/* The Mountain load balance: ON unless you turned it off, same rule as
 * Quick Conjure. With one box it is greyed out — there is nothing to share
 * the work with — and it re-enables by itself when a second box appears. */
function genBalanceOn() {
  const el = $("#genBalanced");
  return !!(el && el.checked);
}

{
  const el = $("#genBalanced");
  if (el) {
    try {
      el.checked = localStorage.getItem("pf_gen_balanced") !== "0";
    } catch (_) { el.checked = true; }
    el.addEventListener("change", () => {
      try { localStorage.setItem("pf_gen_balanced", el.checked ? "1" : "0"); } catch (_) {}
    });
  }
}

/** Is "all boxes" ticked? */
function dlAllBoxesOn() {
  const c = $("#dlAllBoxes");
  return !!(c && c.checked);
}

(() => {
  // Ticking "all boxes" makes the single-box picker meaningless, so grey it
  // out rather than leaving two controls that seem to disagree.
  const c = $("#dlAllBoxes");
  const sel = $("#dlBox");
  if (!c || !sel) return;
  const sync = () => { sel.disabled = c.checked; };
  c.addEventListener("change", sync);
  sync();
})();

// SwarmUI-style model card (thumbnail + Summon) — shared by search & by-link
function civCardHtml(it) {
  const size = it.size_kb != null && it.size_kb > 0 ? (it.size_kb / 1024).toFixed(1) + " MB" : "?";
  const thumb = it.thumbnail
    ? `<div class="dl-thumb"><img src="${escapeHtml(it.thumbnail)}" loading="lazy" alt="" onerror="this.parentNode.remove()" /></div>`
    : `<div class="dl-thumb dl-thumb-empty">💀</div>`;
  return `<div class="dl-card">
    ${thumb}
    <div class="dl-card-body">
      <strong>${escapeHtml(it.name || "?")}</strong>
      <div class="meta">${escapeHtml(it.type || "")} · ${escapeHtml(it.base_model || "")} · family <b>${escapeHtml(it.family || "")}</b></div>
      <div class="meta">→ <code>${escapeHtml(it.subdir || "")}</code> · ${size}</div>
      <div class="meta">${escapeHtml(it.filename || "")}</div>
      <div class="meta">
        ${it.page ? `<a href="${escapeHtml(it.page)}" target="_blank" rel="noopener">CivitAI page</a>` : ""}
      </div>
      ${
        it.download_url
          ? `<button type="button" class="btnCivDl primary" data-url="${escapeHtml(it.download_url)}" data-name="${escapeHtml(it.filename || "model.safetensors")}" data-subdir="${escapeHtml(it.subdir || "loras")}" data-family="${escapeHtml(it.family || "")}" data-type="${escapeHtml(it.type || "")}" data-friendly="${escapeHtml([it.name, it.version_name].filter(Boolean).join(" · "))}">⛧ Summon</button>`
          : `<span class="hint">no downloadable file</span>`
      }
    </div>
  </div>`;
}

function bindCivDlButtons(box, log) {
  box.querySelectorAll(".btnCivDl").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        const job = await enqueueDownload({
          source: "civitai",
          url: b.dataset.url,
          filename: b.dataset.name,
          subdir: b.dataset.subdir,
          family: b.dataset.family || null,
          model_type: b.dataset.type || null,
          friendly_name: b.dataset.friendly || null,
        });
        if (log) log.textContent = `Summoning ${job.id}: ${job.status} → ${job.dest}`;
        b.textContent = "⛧ Summoned";
      } catch (e) {
        alert(e.message);
        b.disabled = false;
      }
      refreshDlJobs();
    };
  });
}

// Summon by link — paste a CivitAI page URL, get one resolved card
if ($("#btnDlResolve")) {
  $("#btnDlResolve").onclick = async () => {
    const url = ($("#dlUrl") && $("#dlUrl").value.trim()) || "";
    const log = $("#dlSearchLog");
    const box = $("#dlResults");
    if (!url) {
      alert("Paste a CivitAI model page URL first");
      return;
    }
    if (log) log.textContent = "Consulting the spirits…";
    try {
      const it = await api("/api/downloads/civitai/resolve", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      if (log) log.textContent = `Resolved: ${it.name || "?"} (${it.type || "?"})`;
      if (box) {
        box.innerHTML = civCardHtml(it);
        bindCivDlButtons(box, log);
      }
    } catch (e) {
      if (log) log.textContent = "ERROR: " + e.message;
    }
  };
  if ($("#dlUrl"))
    $("#dlUrl").addEventListener("keydown", (e) => {
      if (e.key === "Enter") $("#btnDlResolve").click();
    });
}

// ── The Vault: eye toggles + system paths ────────────────────
async function eyeToggle(inputId, which, btn) {
  const inp = $("#" + inputId);
  if (!inp) return;
  const ico = btn.querySelector("img");
  if (inp.dataset.revealed === "1") {
    // hide again — clear the value only if it's still the fetched secret
    if (inp.value === (inp.dataset.secret || "")) inp.value = "";
    inp.type = "password";
    inp.dataset.revealed = "0";
    btn.classList.remove("eye-on");
    if (ico) ico.src = "/static/img/eye_open.webp";
  } else {
    if (!inp.value) {
      try {
        const r = await api("/api/settings/keys/reveal");
        inp.dataset.secret = which === "civ" ? r.civitai || "" : r.hf || "";
        inp.value = inp.dataset.secret;
      } catch (_) {}
    }
    inp.type = "text";
    inp.dataset.revealed = "1";
    btn.classList.add("eye-on");
    if (ico) ico.src = "/static/img/eye_closed.webp";
  }
}
if ($("#eyeCiv")) $("#eyeCiv").onclick = () => eyeToggle("dlCivitKey", "civ", $("#eyeCiv"));
if ($("#eyeHf")) $("#eyeHf").onclick = () => eyeToggle("dlHfToken", "hf", $("#eyeHf"));

// Foundry Paths are SEALED by default — the skull padlock must be clicked
// (with a warning) before anything is editable. Re-seals on every tab load.
let _sysLocked = true;

function applySysLock() {
  document
    .querySelectorAll("#sysFields input[data-syskey]")
    .forEach((i) => (i.disabled = _sysLocked));
  const save = $("#btnSysSave");
  if (save) save.disabled = _sysLocked;
  const btn = $("#sysLock");
  if (btn) {
    btn.classList.toggle("lock-open", !_sysLocked);
    btn.title = _sysLocked ? "Sealed — click to unlock editing" : "Unsealed — click to re-seal";
    const ico = btn.querySelector("img");
    if (ico) ico.src = _sysLocked ? "/static/img/lock_closed.webp" : "/static/img/lock_open.webp";
  }
  const h = $("#sysLockHint");
  if (h)
    h.textContent = _sysLocked
      ? "Sealed — click the lock to edit"
      : "⚠ UNSEALED — tread carefully";
}

if ($("#sysLock")) {
  $("#sysLock").onclick = async () => {
    if (_sysLocked) {
      const ok = await skConfirm(
        "You are about to unseal the Foundry Paths.\n\n" +
          "Only change these if you know what you're doing — a wrong path or URL " +
          "can break generation, downloads, or the Forge itself.\n\n" +
          "(A backup of config.yaml is kept on every save, and nothing applies " +
          "until you restart the Forge.)",
        { title: "⚠ Break the seal?", okText: "Break the seal", cancelText: "Leave it sealed" }
      );
      if (!ok) return;
      _sysLocked = false;
    } else {
      _sysLocked = true;
    }
    applySysLock();
  };
}

async function loadSystemSettings() {
  const box = $("#sysFields");
  if (!box) return;
  _sysLocked = true; // always re-seal when the tab loads
  try {
    const r = await api("/api/settings/system");
    box.innerHTML = (r.fields || [])
      .filter((f) => !f.choices)          // those have their own list in Decrees
      .map(
        (f) => `<label class="sys-field" title="${escapeHtml(f.hint || "")}">${escapeHtml(f.label)}
        <input data-syskey="${escapeHtml(f.key)}" value="${escapeHtml(f.value)}" spellcheck="false" />
      </label>`
      )
      .join("");
    const t = $("#sysInfoTable");
    if (t)
      t.innerHTML = (r.info || [])
        .map((row) => `<tr><th>${escapeHtml(row[0])}</th><td>${escapeHtml(row[1])}</td></tr>`)
        .join("");
  } catch (e) {
    box.innerHTML = `<p class="hint">Error: ${escapeHtml(e.message)}</p>`;
  }
  applySysLock();
}

// ── The Registry: friendly checkpoint names ──────────────────
async function loadRegistry() {
  const box = $("#regRows");
  if (!box) return;
  try {
    const [gen, reg] = await Promise.all([
      api("/api/generation?filter=all"),
      api("/api/checkpoints/names"),
    ]);
    const files = gen.checkpoints || [];
    const names = reg.names || {};
    if (!files.length) {
      box.innerHTML = "<p class='hint'>No checkpoints found (Comfy offline?)</p>";
      return;
    }
    box.innerHTML = files
      .map((f) => {
        const e = names[f] || {};
        const src = e.source ? ` <span class="reg-src reg-src-${escapeHtml(e.source)}">${escapeHtml(e.source)}</span>` : "";
        const famSel = `<select class="reg-fam" data-file="${escapeHtml(f)}" title="What kind of model this is. Auto = the Forge reads the file. Pick one to force it.">${
          [["", "Auto"], ["krea2", "Krea 2"], ["anima", "Anima"], ["illustrious", "Illustrious / SDXL"], ["flux", "Flux"]]
            .map(([v, t]) => `<option value="${v}"${(e.family || "") === v ? " selected" : ""}>${t}</option>`).join("")
        }</select>`;
        return `<div class="reg-row">
          <div class="reg-main">
            <input class="reg-input" data-file="${escapeHtml(f)}" value="${escapeHtml(e.friendly || "")}" placeholder="${escapeHtml(f)}" spellcheck="false" />
            <div class="reg-real" title="${escapeHtml(f)}">${escapeHtml(f)}${src}</div>
          </div>
          ${famSel}
          <button type="button" class="reg-save" data-file="${escapeHtml(f)}">Save</button>
        </div>`;
      })
      .join("");
    box.querySelectorAll(".reg-save").forEach((b) => {
      b.onclick = async () => {
        const inp = box.querySelector(`.reg-input[data-file="${CSS.escape(b.dataset.file)}"]`);
        const fam = box.querySelector(`.reg-fam[data-file="${CSS.escape(b.dataset.file)}"]`);
        b.disabled = true;
        try {
          const r = await api("/api/checkpoints/names", {
            method: "PUT",
            body: JSON.stringify({ file: b.dataset.file, friendly: (inp && inp.value) || "", family: fam ? fam.value : null }),
          });
          b.textContent = "Saved";
          setTimeout(() => (b.textContent = "Save"), 1200);
          if (r.moved) {
            skToast(`Moved to ${r.moved.to}`, "ok");
            loadRegistry(); // the file now has a new name
          }
          loadCheckpoints(); // dropdown follows immediately
        } catch (e) {
          alert(e.message);
        }
        b.disabled = false;
      };
    });
    // Enter in an input = save that row
    box.querySelectorAll(".reg-input").forEach((i) => {
      i.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          const b = box.querySelector(`.reg-save[data-file="${CSS.escape(i.dataset.file)}"]`);
          if (b) b.click();
        }
      });
    });
  } catch (e) {
    box.innerHTML = `<p class="hint">Error: ${escapeHtml(e.message)}</p>`;
  }
}

let _regPoll = null;
function pollRegAuto() {
  if (_regPoll) return;
  _regPoll = setInterval(async () => {
    try {
      const s = await api("/api/checkpoints/names/auto/status");
      const el = $("#regAutoStatus");
      if (s.running) {
        if (el) el.textContent = `⏳ divining ${s.done}/${s.total}… ${s.current || ""}`;
      } else {
        clearInterval(_regPoll);
        _regPoll = null;
        if (el) el.textContent = s.total ? `✓ divined ${s.done}/${s.total}` : "";
        loadRegistry();
        loadCheckpoints();
      }
    } catch (_) {
      clearInterval(_regPoll);
      _regPoll = null;
    }
  }, 1500);
}

// lazy-load the (potentially long) registry list on first expand,
// refresh on later expands
if ($("#regDetails")) {
  $("#regDetails").addEventListener("toggle", () => {
    if ($("#regDetails").open) loadRegistry();
  });
}

if ($("#btnRegAuto")) {
  $("#btnRegAuto").onclick = async () => {
    const el = $("#regAutoStatus");
    if (el) el.textContent = "⏳ starting…";
    try {
      const r = await api("/api/checkpoints/names/auto", {
        method: "POST",
        body: JSON.stringify({ files: [], force: false }),
      });
      if (!r.started && r.auto && r.auto.running) {
        if (el) el.textContent = "already running…";
      }
      pollRegAuto();
    } catch (e) {
      if (el) el.textContent = "Error: " + e.message;
    }
  };
}

if ($("#btnSysSave")) {
  $("#btnSysSave").onclick = async () => {
    const hint = $("#sysSaveHint");
    const values = {};
    document.querySelectorAll("#sysFields input[data-syskey]").forEach((i) => {
      values[i.dataset.syskey] = i.value;
    });
    try {
      const r = await api("/api/settings/system", {
        method: "PUT",
        body: JSON.stringify({ values }),
      });
      if (hint)
        hint.textContent = r.changed && r.changed.length
          ? `Etched ${r.changed.length} change(s) into config.yaml — restart the Forge to apply.`
          : "No changes to etch.";
    } catch (e) {
      if (hint) hint.textContent = "Save failed: " + e.message;
    }
  };
}

if ($("#btnDlSearch")) {
  $("#btnDlSearch").onclick = async () => {
    const log = $("#dlSearchLog");
    const box = $("#dlResults");
    if (log) log.textContent = "Searching…";
    if (box) box.innerHTML = "";
    const source = ($("#dlSource") && $("#dlSource").value) || "civitai";
    try {
      if (source === "huggingface") {
        const r = await api("/api/downloads/hf/search", {
          method: "POST",
          body: JSON.stringify({
            query: ($("#dlQuery") && $("#dlQuery").value) || "",
            limit: 20,
          }),
        });
        if (log) log.textContent = `HF: ${r.count || 0} repos`;
        if (box) {
          box.innerHTML = (r.items || [])
            .map((it) => {
              return `<div class="dl-card" data-repo="${escapeHtml(it.repo_id)}">
                <strong>${escapeHtml(it.repo_id)}</strong>
                <div class="meta">${escapeHtml(it.pipeline_tag || "")} · family <b>${escapeHtml(it.family || "")}</b></div>
                <div class="meta">→ <code>${escapeHtml(it.subdir || "")}</code> · ↓${it.downloads ?? "?"}</div>
                <div class="meta"><a href="${escapeHtml(it.page)}" target="_blank" rel="noopener">HF page</a></div>
                <button type="button" class="btnHfFiles" data-repo="${escapeHtml(it.repo_id)}" data-subdir="${escapeHtml(it.subdir || "other")}" data-family="${escapeHtml(it.family || "")}">List files</button>
              </div>`;
            })
            .join("") || "<p class='hint'>No results</p>";
          box.querySelectorAll(".btnHfFiles").forEach((btn) => {
            btn.onclick = async () => {
              if (log) log.textContent = "Listing " + btn.dataset.repo + "…";
              try {
                const files = await api("/api/downloads/hf/files", {
                  method: "POST",
                  body: JSON.stringify({ repo_id: btn.dataset.repo }),
                });
                const list = (files.files || [])
                  .filter((f) => /\.(safetensors|gguf|ckpt|pt|bin|pth)$/i.test(f.path))
                  .slice(0, 40);
                if (log) log.textContent = `${list.length} model files in ${btn.dataset.repo}`;
                box.innerHTML =
                  `<p class="hint"><button type="button" id="btnHfBack">← back</button> ${escapeHtml(btn.dataset.repo)}</p>` +
                  list
                    .map(
                      (f) => `<div class="dl-card">
                      <strong>${escapeHtml(f.path)}</strong>
                      <div class="meta">${f.size_mb} MB → <code>${escapeHtml(f.subdir || btn.dataset.subdir)}</code></div>
                      <button type="button" class="btnHfDl primary" data-repo="${escapeHtml(btn.dataset.repo)}" data-file="${escapeHtml(f.path)}" data-subdir="${escapeHtml(f.subdir || btn.dataset.subdir)}" data-family="${escapeHtml(btn.dataset.family || "")}">⛧ Summon</button>
                    </div>`
                    )
                    .join("");
                if ($("#btnHfBack")) $("#btnHfBack").onclick = () => $("#btnDlSearch").click();
                box.querySelectorAll(".btnHfDl").forEach((b) => {
                  b.onclick = async () => {
                    b.disabled = true;
                    try {
                      const job = await enqueueDownload({
                        source: "huggingface",
                        repo_id: b.dataset.repo,
                        repo_file: b.dataset.file,
                        filename: b.dataset.file.split("/").pop(),
                        subdir: b.dataset.subdir,
                        family: b.dataset.family || null,
                      });
                      if (log) log.textContent = `Queued ${job.id}: ${job.status} → ${job.dest}`;
                    } catch (e) {
                      alert(e.message);
                    }
                    b.disabled = false;
                    refreshDlJobs();
                  };
                });
              } catch (e) {
                if (log) log.textContent = "ERROR: " + e.message;
              }
            };
          });
        }
      } else {
        const types = $("#dlType") && $("#dlType").value ? [$("#dlType").value] : [];
        const body = {
          query: ($("#dlQuery") && $("#dlQuery").value) || "",
          types,
          family: ($("#dlFamily") && $("#dlFamily").value) || null,
          nsfw: !($("#dlNsfw") && !$("#dlNsfw").checked),
          limit: 24,
          page: 1,
        };
        const r = await api("/api/downloads/civitai/search", {
          method: "POST",
          body: JSON.stringify(body),
        });
        if (log)
          log.textContent = `CivitAI: ${r.count || (r.items || []).length} results`;
        if (box) {
          box.innerHTML =
            (r.items || []).map(civCardHtml).join("") || "<p class='hint'>No results</p>";
          bindCivDlButtons(box, log);
        }
      }
    } catch (e) {
      if (log) log.textContent = "ERROR: " + e.message;
    }
  };
}

if ($("#btnDlRefreshScan")) {
  $("#btnDlRefreshScan").onclick = async () => {
    try {
      const r = await api("/api/downloads/refresh", { method: "POST", body: "{}" });
      alert(JSON.stringify(r, null, 2));
    } catch (e) {
      alert(e.message);
    }
  };
}

// boot
if ($("#animBackendSelect")) {
  $("#animBackendSelect").onchange = onAnimBackendChange;
}
// Generate-tab settings PERSIST across refresh (localStorage) — set rounds
// to 10 once, it's still 10 tomorrow.
const _PERSIST_FIELDS = [
  ["numRounds", "value"],
  ["jobsPerRound", "value"],
  ["imagesPerJob", "value"],
  ["multiGen", "checked"],
  ["batchName", "value"],
  // Quick Conjure remembers its settings too — prompts included, so a refresh
  // mid-thought does not lose what you were writing.
  ["qgPositive", "value"],
  ["qgNegative", "value"],
  ["qgCkpt", "value"],
  ["qgCkptShowAll", "checked"],
  ["qgResPreset", "value"],
  ["qgWidth", "value"],
  ["qgHeight", "value"],
  ["qgSteps", "value"],
  ["qgCfg", "value"],
  ["qgSampler", "value"],
  ["qgScheduler", "value"],
  ["qgSeed", "value"],
  ["qgCount", "value"],
  ["qgFaceRedraw", "checked"],
  ["qgFaceStrength", "value"],
  ["qgFacePrompt", "value"],
  ["qgFaceModel", "value"],
  // Repair Bay edit box — a refresh mid-thought must not eat what you typed.
  ["editInstruction", "value"],
  ["editNegative", "value"],
  ["editSeed", "value"],
  ["editQty", "value"],
  ["editSteps", "value"],
  ["editCfg", "value"],
  ["editDenoise", "value"],
  ["detKind1", "value"],
  ["detModel1", "value"],
];
// Persist on EXIT, not on every keystroke.
//   change / blur  -> save now (you are done with the field)
//   typing         -> schedule one save 30s out, reset on each new keystroke
//   leaving page   -> flush anything still pending
// A whole prompt used to write once per character; now it writes once.
const _PERSIST_IDLE_MS = 3000;
const _persistTimers = new Map();

function _persistNow(el, key, prop) {
  const t = _persistTimers.get(key);
  if (t) { clearTimeout(t); _persistTimers.delete(key); }
  try {
    localStorage.setItem(key, prop === "checked" ? (el.checked ? "1" : "0") : el.value);
  } catch (_) {}
}

_PERSIST_FIELDS.forEach(([id, prop]) => {
  const el = $("#" + id);
  if (!el) return;
  const key = "pf_gen_" + id;
  const saved = localStorage.getItem(key);
  if (saved !== null) {
    if (prop === "checked") el.checked = saved === "1";
    else el.value = saved;
  }
  // Exit events: commit straight away.
  el.addEventListener("change", () => _persistNow(el, key, prop));
  el.addEventListener("blur", () => _persistNow(el, key, prop));
  // Still typing: hold one timer per field, restarted on each keystroke, so a
  // long prompt costs a single write instead of hundreds.
  el.addEventListener("input", () => {
    const prev = _persistTimers.get(key);
    if (prev) clearTimeout(prev);
    _persistTimers.set(key, setTimeout(() => _persistNow(el, key, prop), _PERSIST_IDLE_MS));
  });
});

// Never lose a pending value to a refresh or a tab close.
window.addEventListener("beforeunload", () => {
  _PERSIST_FIELDS.forEach(([id, prop]) => {
    const el = $("#" + id);
    if (el && _persistTimers.has("pf_gen_" + id)) _persistNow(el, "pf_gen_" + id, prop);
  });
});

// Generate tab: batch / size / steps / cfg label live update
["imagesPerJob", "numRounds"].forEach((id) => {
  const el = $("#" + id);
  if (el) el.addEventListener("input", updateGenBatchLabel);
});
// Rounds field drives the round-tab strip too
if ($("#numRounds")) {
  ["input", "change"].forEach((ev) =>
    $("#numRounds").addEventListener(ev, renderRoundTabs)
  );
}
if ($("#multiGen")) {
  $("#multiGen").addEventListener("change", updateGenBatchLabel);
}
// Jobs field: update label AND expand/shrink job cards (j01..jN)
if ($("#jobsPerRound")) {
  $("#jobsPerRound").addEventListener("input", scheduleJobsReloadFromCount);
  $("#jobsPerRound").addEventListener("change", scheduleJobsReloadFromCount);
}
renderRoundTabs();
// The Forge can take many seconds to answer after a refresh while it renders, and until it did the boxes showed the
// page's stock numbers (832x1216, 30 steps, CFG 4). Put YOUR numbers back at once, from the profile you used last.
try {
  const _lastProf = localStorage.getItem("pf_gen_last_profile");
  if (_lastProf) {
    if (!_preferredImageProfile) _preferredImageProfile = _lastProf;
    genTuneRestore(_lastProf);
  }
} catch (_) { /* optional */ }
fillResPresetSelect();
if ($("#genResPreset")) {
  $("#genResPreset").addEventListener("change", () => {
    applyResPresetFromSelect();
  });
}
["genWidth", "genHeight"].forEach((id) => {
  const el = $("#" + id);
  if (el) el.addEventListener("input", syncResPresetFromFields);
});
// Remember what you type, per profile (typing fires these; code that fills the boxes does not).
_GEN_TUNE_IDS.forEach((id) => {
  const el = $("#" + id);
  if (el) ["input", "change"].forEach((ev) => el.addEventListener(ev, () => genTuneSave(id)));
});
syncResPresetFromFields();
updateGenBatchLabel();
refreshHealth();
refreshResources();
startResourceSSE();
loadDownloadKeys();
loadDlRootHint();
loadJobs();
loadCheckpoints();
loadIllustLoras();
loadDlLtxCatalog();
loadMasterPrompt().then(() => loadSceneGuidance());
loadFaceRedrawSettings();
loadCharacter();
refreshRuns();
setInterval(refreshHealth, 10000);
setInterval(refreshResources, 5000);
setInterval(refreshDlJobs, 2000);

// ── STORYBOARD: a short plot in, one movie out ──────────────────────────
// Stage 1 writes (nothing renders); stage 2 reviews then queues the movie.
let _sbLast = null;   // last write result, so "Different take" can refuse repeats

async function sbOpen() {
  // Box pickers: only boxes whose features include the job.
  try {
    const d = _instAll || (await api("/api/instances"));
    const rows = (d.instances || []).filter((i) => i.enabled !== false);
    const fill = (sel, feat) => {
      const el = $(sel);
      if (!el) return;
      const ok = rows.filter((i) => !i.features || i.features[feat] !== false);
      el.innerHTML = ok.map((i) => `<option value="${i.id}">${escapeHtml(i.name)}</option>`).join("");
    };
    fill("#sbImgBox", "images");
    fill("#sbVidBox", "video");
    const box = $("#sbImgBox");
    if (box && !box.dataset.wired) {
      box.dataset.wired = "1";
      box.onchange = sbLoadModels;
    }
  } catch (_) {}
  sbBuildPromptBoxes($("#sbScenes") ? $("#sbScenes").value : 6);
  { const sc = $("#sbScenes");
    if (sc && !sc.dataset.countWired) {
      sc.dataset.countWired = "1";
      sc.addEventListener("change", () => sbBuildPromptBoxes(sc.value));
      sc.addEventListener("input", () => sbBuildPromptBoxes(sc.value));
    } }
  sbRestoreDraft();
  sbWatchDraft();     // capture typing even before the first Write
  sbLoadModels();
  sbDefaultImage();
  sbRefreshStories();
}

/** Start with the newest picture in the tile rather than an empty box.
 *  Clear puts it back to "the Forge renders scene 1". Only fills once, so it
 *  never stomps a picture you chose yourself. */
async function sbDefaultImage() {
  const el = $("#sbImage");
  if (!el || el.value || el.dataset.defaulted === "1") return;
  try {
    const d = await api("/api/gallery?source=all");
    // /api/gallery is newest-first, so the newest still is the FIRST match.
    const newest = (d.items || [])
      .find((it) => !/_anim\.webp$|\.mp4$|\.webm$/i.test(it.rel_path || ""));
    if (newest) { el.dataset.defaulted = "1"; sbSetImage(newest); }
  } catch (_) {}
}

/** Scene-1 model + LoRA lists, always from the chosen IMAGE box. */
async function sbLoadModels() {
  const iid = $("#sbImgBox") ? $("#sbImgBox").value : "";
  const qs = iid ? "&instance=" + encodeURIComponent(iid) : "";
  try {
    const d = await apiCached("/api/generation?filter=all" + qs);
    const friendly = d.friendly_names || {};
    const opts = d.checkpoints || [];
    const draw = (sel, lead) => {
      const el = $(sel);
      if (!el) return;
      const prev = el.value;
      el.innerHTML = (lead || "") + ckptOptionsHtml(opts, friendly, d.arch_by_name);
      el.value = opts.includes(prev) ? prev : (lead ? "" : (opts[0] || ""));
    };
    draw("#sbCkpt", "");
    draw("#sbFaceModel", `<option value="">— same as scene-1 model —</option>`);
  } catch (_) {}
  try {
    const l = await apiCached("/api/loras/local" + qs);
    const names = (l.loras || l.names || []).map((x) => (typeof x === "string" ? x : x.name)).filter(Boolean);
    const el = $("#sbLoraPick");
    if (el) {
      el.innerHTML = `<option value="">— pick a LoRA to add (${names.length}) —</option>` +
        names.map((n) => `<option value="${n.replace(/"/g, "&quot;")}">${escapeHtml(n)}</option>`).join("");
    }
  } catch (_) {}
}

/** Wipe the whole storyboard back to empty — idea, plot, scenes, picture,
 *  and the saved draft. Without this the only way to drop an old story was
 *  to hand-clear every box. */
if ($("#btnSbNew")) {
  $("#btnSbNew").onclick = async () => {
    if (!(await skConfirm(
      "Clear the idea, plot, all scene prompts and the picture?",
      { title: "🆕 New story", okText: "Clear it" }))) return;
    ["#sbIdea", "#sbPlot"].forEach((s) => { const el = $(s); if (el) el.value = ""; });
    if (typeof sbSetImage === "function") sbSetImage(null);
    const img = $("#sbImage");
    if (img) { img.value = ""; delete img.dataset.defaulted; }
    _sbLast = null;
    try { localStorage.removeItem(_SB_DRAFT); } catch (_) {}
    sbBuildPromptBoxes($("#sbScenes") ? $("#sbScenes").value : 6, []);
    const rw = $("#btnSbRewrite"); if (rw) rw.style.display = "none";
    if ($("#sbWriteHint")) $("#sbWriteHint").textContent = "cleared — start fresh";
    sbWatchDraft();
    skToast("Storyboard cleared", "ok");
  };
}

async function sbWrite(rewrite) {
  const hint = $("#sbWriteHint");
  hint.textContent = "Qwen is writing… this takes a minute or two.";
  $("#btnSbWrite").disabled = true;
  try {
    const out = await api("/api/storyboard/write", {
      method: "POST",
      body: JSON.stringify({
        idea: $("#sbIdea").value.trim(),
        image_path: $("#sbImage").value.trim() || null,
        scenes: parseInt($("#sbScenes").value, 10) || 6,
        seconds: parseInt($("#sbSeconds").value, 10) || 10,
        nsfw: $("#sbNsfw").checked,
        previous_plot: rewrite && _sbLast ? _sbLast.plot : null,
      }),
    });
    _sbLast = out;
    $("#sbPlot").value = out.plot;
    sbBuildPromptBoxes(out.prompts.length, out.prompts);
    $("#btnSbRewrite").style.display = "";
    hint.textContent = "Review below. Edit anything.";
    sbSaveDraft();
    sbWatchDraft();
  } catch (e) {
    hint.textContent = "✗ " + e.message;
  } finally {
    $("#btnSbWrite").disabled = false;
  }
}

/** Build (or rebuild) the scene boxes, keeping whatever text is already in them.
 *
 *  The boxes exist from the moment the tab opens - they follow the Scenes
 *  number, never appear or vanish. Writing only fills them in. */
function sbBuildPromptBoxes(count, fill) {
  const host = $("#sbPrompts");
  if (!host) return;
  const keep = [...host.querySelectorAll(".sb-prompt")].map((x) => x.value);
  const n = Math.max(1, Math.min(12, parseInt(count, 10) || 6));
  host.innerHTML = Array.from({ length: n }, (_, i) => {
    const text = (fill && fill[i] != null) ? fill[i] : (keep[i] || "");
    return `<label>Scene ${i + 1}</label>
      <textarea class="sb-prompt" id="sbP${i}" rows="3"
        placeholder="Scene ${i + 1} - press Write it, or type it yourself">${escapeHtml(text)}</textarea>
      <div class="row" style="margin:0 0 0.6rem 0;gap:0.5rem">
        <button type="button" class="primary evolve-btn" id="sbTx${i}"
          title="Qwen rewrites THIS scene using the Forge's video prompt rules. Replaces the text in place — ⟲ Undo restores it.">
          <img src="/static/img/evolve_sigil.webp" alt="" class="evolve-ico" onerror="this.remove()" /><span id="sbTxL${i}">Transmute</span>
        </button>
        <button type="button" id="sbTxU${i}" style="display:none" title="Put this scene back the way it was">⟲ Undo</button>
      </div>`;
  }).join("");
  for (let i = 0; i < n; i++) {
    wireTransmute(`#sbTx${i}`, `#sbTxL${i}`, `#sbTxU${i}`, `#sbP${i}`, "video");
  }
  sbWatchDraft();
}

// ── Storyboard draft: survive a refresh ────────────────────────────────
// A reviewed plot and six edited prompts are real work. Losing them to an
// accidental refresh is not acceptable, so the draft lives in localStorage.
var _SB_DRAFT = "pf_sb_draft";

function sbSaveDraft() {
  try {
    const prompts = [...document.querySelectorAll("#sbPrompts .sb-prompt")].map((x) => x.value);
    // No early-out on empty prompts: a freshly typed idea (before you press
    // Write it) has to be saved too, or the next restore overwrites it with
    // the previous story's idea.
    localStorage.setItem(_SB_DRAFT, JSON.stringify({
      idea: $("#sbIdea") ? $("#sbIdea").value : "",
      plot: $("#sbPlot") ? $("#sbPlot").value : "",
      prompts,
      image: $("#sbImage") ? $("#sbImage").value : "",
      seconds: $("#sbSeconds") ? $("#sbSeconds").value : "",
      scenes: $("#sbScenes") ? $("#sbScenes").value : "",
      nsfw: $("#sbNsfw") ? $("#sbNsfw").checked : false,
      upscale: $("#sbUpscale") ? $("#sbUpscale").value : "",
    }));
  } catch (_) {}
}

/** Save on every edit, debounced - typing should not thrash localStorage. */
let _sbDraftTimer = null;
function sbWatchDraft() {
  const soon = () => {
    if (_sbDraftTimer) clearTimeout(_sbDraftTimer);
    _sbDraftTimer = setTimeout(sbSaveDraft, 400);
  };
  ["#sbIdea", "#sbPlot", "#sbSeconds", "#sbScenes", "#sbNsfw", "#sbUpscale"].forEach((sel) => {
    const el = $(sel);
    if (el && !el.dataset.draftWired) { el.dataset.draftWired = "1"; el.oninput = soon; el.onchange = soon; }
  });
  document.querySelectorAll("#sbPrompts .sb-prompt").forEach((ta) => {
    if (!ta.dataset.draftWired) { ta.dataset.draftWired = "1"; ta.oninput = soon; }
  });
}

/** Put a saved draft back on screen. Called when the tab opens. */
let _sbRestored = false;
function sbRestoreDraft() {
  // Once per page load. It used to run on EVERY visit to the tab, so the
  // saved story kept reappearing over whatever you were typing.
  if (_sbRestored) return;
  _sbRestored = true;
  let d;
  try { d = JSON.parse(localStorage.getItem(_SB_DRAFT) || "null"); } catch (_) { return; }
  if (!d) return;
  if ($("#sbIdea") && !$("#sbIdea").value) $("#sbIdea").value = d.idea || "";
  if (!(d.prompts || []).length) { sbWatchDraft(); return; }
  if ($("#sbPlot") && !$("#sbPlot").value) $("#sbPlot").value = d.plot || "";
  if ($("#sbSeconds") && d.seconds) $("#sbSeconds").value = d.seconds;
  if ($("#sbScenes") && d.scenes) $("#sbScenes").value = d.scenes;
  if ($("#sbNsfw")) $("#sbNsfw").checked = !!d.nsfw;
  if ($("#sbUpscale")) $("#sbUpscale").value = d.upscale || "";
  sbBuildPromptBoxes(d.prompts.length, d.prompts);
  $("#btnSbRewrite").style.display = "";
  if ($("#sbWriteHint")) $("#sbWriteHint").textContent = "restored your last draft";
  if (d.image && $("#sbImage")) {
    $("#sbImage").value = d.image;
    $("#sbImage").dataset.defaulted = "1";     // do not stomp it with the newest
    const thumb = $("#sbImageThumb"), plus = $("#sbImagePlus"), cap = $("#sbImageChosen"), clr = $("#btnSbClearImage");
    if (thumb) { thumb.src = "/api/file?path=" + encodeURIComponent(d.image); thumb.hidden = false; thumb.removeAttribute("hidden"); }
    if (plus) plus.hidden = true;
    if (cap) cap.textContent = d.image.split(/[\/]/).pop();
    if (clr) { clr.hidden = false; clr.removeAttribute("hidden"); }
  }
  sbWatchDraft();
}

async function sbStart() {
  const hint = $("#sbStartHint");
  const prompts = [...document.querySelectorAll("#sbPrompts .sb-prompt")].map((t) => t.value.trim());
  hint.textContent = "queueing…";
  try {
    const out = await api("/api/storyboard/start", {
      method: "POST",
      body: JSON.stringify({
        plot: $("#sbPlot").value.trim(),
        prompts,
        image_path: $("#sbImage").value.trim() || null,
        image_instance: $("#sbImgBox").value || null,
        video_instance: $("#sbVidBox").value || null,
        seconds: parseInt($("#sbSeconds").value, 10) || 10,
        nsfw: $("#sbNsfw").checked,
        upscale: $("#sbUpscale") ? $("#sbUpscale").value : "",
        hold: true,
        checkpoint: $("#sbCkpt") ? ($("#sbCkpt").value || null) : null,
        extra_lora_names: _sbLoras.map((l) => `${l.name}::${l.weight}`),
        face_redraw: $("#sbFaceRedraw") ? $("#sbFaceRedraw").checked : null,
        face_checkpoint: $("#sbFaceRedraw") && $("#sbFaceRedraw").checked && $("#sbFaceModel")
          ? ($("#sbFaceModel").value || null) : null,
        face_prompt: $("#sbFaceRedraw") && $("#sbFaceRedraw").checked && $("#sbFacePrompt")
          ? ($("#sbFacePrompt").value.trim() || null) : null,
        face_strength: $("#sbFaceRedraw") && $("#sbFaceRedraw").checked && $("#sbFaceStrength")
          ? parseFloat($("#sbFaceStrength").value || "0.45") : null,
      }),
    });
    hint.textContent = `queued as ${out.story_id} — press ▶ Run queue to start it`;
    _sbLiveId = out.story_id;
    sbPollLive();
    sbRefreshStories();
  } catch (e) {
    hint.textContent = "✗ " + e.message;
  }
}

// ── Storyboard: watch it being made ────────────────────────────────────
// Polls the story that is actually running and shows each still and clip the
// moment it lands on disk, so a 20-minute run is watchable.
var _sbLiveId = null;

async function sbPollLive() {
  const card = $("#sbLiveCard");
  if (!card) return;
  if (!_sbLiveId) { card.style.display = "none"; return; }
  let d;
  try {
    d = await api("/api/storyboard/progress?story_id=" + encodeURIComponent(_sbLiveId));
  } catch (_) {
    card.style.display = "none";
    return;
  }
  card.style.display = "";
  if ($("#sbLiveWhich")) $("#sbLiveWhich").textContent = `${d.id} · ${d.done_count}/${(d.scenes || []).length} clips`;
  if ($("#sbLiveStep")) {
    $("#sbLiveStep").textContent = d.status === "done"
      ? "✔ finished"
      : `${d.status} — scene ${d.scene}, ${d.step}`;
  }

  const host = $("#sbLiveScenes");
  if (host) {
    const cells = [];
    if (d.still) {
      cells.push(`<div class="scene"><img src="/api/file?path=${encodeURIComponent(d.still)}" alt="" />
        <div class="lbl"><span>first frame</span></div></div>`);
    }
    (d.scenes || []).forEach((s) => {
      const active = !s.done && d.scene === s.n;
      const body = s.clip
        ? `<video src="/api/file?path=${encodeURIComponent(s.clip)}" muted loop playsinline
             onmouseover="this.play()" onmouseout="this.pause()"></video>`
        : `<div class="waiting">${active ? d.step + "…" : "waiting"}</div>`;
      cells.push(`<div class="scene ${s.done ? "" : active ? "active" : "pending"}">
        ${body}<div class="lbl"><span>scene ${s.n}</span><span>${s.done ? "✔" : ""}</span></div></div>`);
    });
    if (d.movie) {
      cells.push(`<div class="scene"><video src="/api/file?path=${encodeURIComponent(d.movie)}" controls loop playsinline></video>
        <div class="lbl"><span><strong>the movie</strong></span><span>✔</span></div></div>`);
    }
    // Only touch the DOM when something changed - otherwise a playing video
    // restarts every few seconds.
    const sig = cells.join("|").length + ":" + d.done_count + ":" + d.step + ":" + (d.movie || "");
    if (host.dataset.sig !== sig) { host.dataset.sig = sig; host.innerHTML = cells.join(""); }
  }
  if (d.status === "done" || d.status === "cancelled") _sbLiveId = null;
}

/** Follow whichever story is alive, so it starts showing without being asked. */
async function sbFindLive() {
  if (_sbLiveId) return;
  try {
    const d = await api("/api/storyboard/stories");
    const live = (d.stories || []).find((s) => s.status === "running" || s.status === "queued");
    if (live) _sbLiveId = live.id;
  } catch (_) {}
}

async function sbRefreshStories() {
  const el = $("#sbStories");
  if (!el) return;
  try {
    const d = await api("/api/storyboard/stories");
    const rows = d.stories || [];
    if (!rows.length) { el.textContent = "nothing yet"; return; }
    el.innerHTML = rows.map((s) => {
      const live = s.status === "running" || s.status === "queued";
      const state = s.status === "done"
        ? "✔ done"
        : `${s.status} — scene ${s.scene}/${(s.prompts || []).length}, ${s.step}`;
      const link = s.movie
        ? ` · <a href="/api/file?path=${encodeURIComponent(s.movie)}" target="_blank">movie</a>`
        : "";
      // Cancel while it is alive; Delete once it is not. Finished clips are
      // kept either way, so a cancelled story can be restarted.
      const btn = live
        ? `<button type="button" class="danger" data-sbcancel="${escapeHtml(s.id)}">Cancel</button>`
        : `<button type="button" data-sbdelete="${escapeHtml(s.id)}">Delete</button>`;
      return `<div class="row" style="align-items:center;gap:0.6rem">
        <span class="cap grow">${escapeHtml(s.id)} · ${escapeHtml(state)}${link}</span>${btn}
      </div>`;
    }).join("");

    el.querySelectorAll("[data-sbcancel]").forEach((b) => {
      b.onclick = async () => {
        b.disabled = true;
        b.textContent = "cancelling…";
        try {
          await api("/api/storyboard/cancel", {
            method: "POST",
            body: JSON.stringify({ story_id: b.dataset.sbcancel }),
          });
        } catch (e) {
          b.textContent = "failed";
          b.title = e.message;
        }
        sbRefreshStories();
      };
    });
    el.querySelectorAll("[data-sbdelete]").forEach((b) => {
      b.onclick = async () => {
        if (!(await confirmDelete(`Delete ${b.dataset.sbdelete} and everything it made?`))) return;
        b.disabled = true;
        try {
          await api("/api/storyboard/delete", {
            method: "POST",
            body: JSON.stringify({ story_id: b.dataset.sbdelete }),
          });
        } catch (e) {
          b.textContent = "failed";
          b.title = e.message;
        }
        sbRefreshStories();
      };
    });
  } catch (_) {}
}

// ── Storyboard: pick the first frame from the gallery ───────────────────
// A 1x1 tile on the tab opens a scrolling, filterable browser. One pick only:
// clicking a thumbnail makes it scene 1's still instead of rendering one.
let _sbPickAll = [];    // everything fetched once per open
let _sbPickShown = [];  // what the filters currently allow

function sbSetImage(item) {
  const path = item ? (item.path || item.rel_path || "") : "";
  if ($("#sbImage")) $("#sbImage").value = path;
  const thumb = $("#sbImageThumb");
  const plus = $("#sbImagePlus");
  const cap = $("#sbImageChosen");
  const clr = $("#btnSbClearImage");
  if (item && path) {
    if (thumb) {
      thumb.src = "/api/file?path=" + encodeURIComponent(item.rel_path || path);
      thumb.hidden = false;
      thumb.removeAttribute("hidden");
    }
    if (plus) plus.hidden = true;
    if (cap) cap.textContent = item.display_name || item.filename || path.split(/[\/]/).pop();
    if (clr) { clr.hidden = false; clr.removeAttribute("hidden"); }
  } else {
    if (thumb) { thumb.hidden = true; thumb.setAttribute("hidden", ""); thumb.removeAttribute("src"); }
    if (plus) plus.hidden = false;
    if (cap) cap.textContent = "blank = the Forge renders scene 1";
    if (clr) clr.hidden = true;
  }
}

/** Redraw the grid from _sbPickAll using the current filters.
 *
 *  Every match gets a placeholder tile at the right shape, so the scrollbar
 *  is honest about how much there is. Images are attached and detached by
 *  sbPumpImages as you scroll - never all at once. */
function sbRenderPicker() {
  const q = ($("#sbPickSearch") ? $("#sbPickSearch").value : "").trim().toLowerCase();
  const run = $("#sbPickRun") ? $("#sbPickRun").value : "";
  const box = $("#sbPickBox") ? $("#sbPickBox").value : "";
  const kind = $("#sbPickKind") ? $("#sbPickKind").value : "stills";

  _sbPickShown = _sbPickAll.filter((it) => {
    if (kind === "stills" && /_anim\.webp$|\.mp4$|\.webm$/i.test(it.rel_path || "")) return false;
    if (run && (it.run_id || "") !== run) return false;
    if (box && (it.instance || "") !== box) return false;
    if (q) {
      const hay = ((it.display_name || "") + " " + (it.filename || "") + " " + (it.rel_path || "")).toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const hint = $("#sbPickerHint");
  if (hint) hint.textContent = `${_sbPickShown.length} of ${_sbPickAll.length} pictures`;
  const grid = $("#sbPickerGrid");
  if (!grid) return;

  grid.innerHTML = _sbPickShown.map((it, i) =>
    `<div class="tile" data-sbpick="${i}">
       <img alt="" />
       <div class="cap">${escapeHtml(it.display_name || it.filename || "")}</div>
     </div>`).join("") || `<div class="hint">nothing matches those filters</div>`;
  grid.querySelectorAll("[data-sbpick]").forEach((el) => {
    el.onclick = () => { sbSetImage(_sbPickShown[parseInt(el.dataset.sbpick, 10)]); sbClosePicker(); };
  });
  grid.scrollTop = 0;
  sbPumpImages();
}

/** Attach images near the viewport, detach ones far away.
 *
 *  Keeps at most SB_WINDOW pictures in memory: as you scroll past that many,
 *  the ones left behind release their src. Debounced, so it runs after the
 *  scroll settles rather than on every pixel. */
const SB_WINDOW = 300;     // most images held at once
const SB_MARGIN = 1400;    // px above/below the viewport kept loaded
function sbPumpImages() {
  const grid = $("#sbPickerGrid");
  if (!grid) return;
  const top = grid.scrollTop - SB_MARGIN;
  const bottom = grid.scrollTop + grid.clientHeight + SB_MARGIN;
  const tiles = grid.querySelectorAll("[data-sbpick]");
  let loaded = 0;
  tiles.forEach((el) => {
    const img = el.firstElementChild;
    if (!img || img.tagName !== "IMG") return;
    const y = el.offsetTop;
    const near = y + el.offsetHeight >= top && y <= bottom;
    if (near && loaded < SB_WINDOW) {
      const it = _sbPickShown[parseInt(el.dataset.sbpick, 10)];
      const want = "/api/file?path=" + encodeURIComponent(it.rel_path || it.path);
      if (img.getAttribute("src") !== want) img.setAttribute("src", want);
      loaded++;
    } else if (!near && img.hasAttribute("src")) {
      img.removeAttribute("src");   // let the browser reclaim it
    }
  });
}

let _sbPumpTimer = null;
function sbPumpSoon() {
  if (_sbPumpTimer) clearTimeout(_sbPumpTimer);
  _sbPumpTimer = setTimeout(() => { _sbPumpTimer = null; sbPumpImages(); }, 120);
}

async function sbOpenPicker() {
  const ov = $("#sbPickerOverlay");
  if (ov) { ov.hidden = false; ov.removeAttribute("hidden"); }
  const hint = $("#sbPickerHint");
  if (hint) hint.textContent = "loading…";
  try {
    const d = await api("/api/gallery?source=all");
    _sbPickAll = (d.items || []).slice();   // already newest-first from the API
    // Fill the Run and Box filters from what actually exists.
    const fill = (sel, key, label) => {
      const el = $(sel);
      if (!el) return;
      const prev = el.value;
      const vals = [...new Set(_sbPickAll.map((x) => x[key]).filter(Boolean))].sort().reverse();
      el.innerHTML = `<option value="">${label}</option>` +
        vals.map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join("");
      el.value = vals.includes(prev) ? prev : "";
    };
    fill("#sbPickRun", "run_id", "All runs");
    fill("#sbPickBox", "instance", "All boxes");
    sbRenderPicker();
  } catch (e) {
    if (hint) hint.textContent = "could not load the gallery: " + e.message;
  }
}

function sbClosePicker() {
  const ov = $("#sbPickerOverlay");
  if (ov) { ov.hidden = true; ov.setAttribute("hidden", ""); }
}

{ const b = $("#sbImageTile");      if (b) b.onclick = sbOpenPicker; }
{ const b = $("#btnSbPickRefresh"); if (b) b.onclick = sbOpenPicker; }
{ const b = $("#btnSbPickClose");   if (b) b.onclick = sbClosePicker; }
{ const b = $("#btnSbClearImage");  if (b) b.onclick = (e) => { e.stopPropagation(); sbSetImage(null); }; }
{ const ov = $("#sbPickerOverlay"); if (ov) ov.onclick = (e) => { if (e.target === ov) sbClosePicker(); }; }
{ const g = $("#sbPickerGrid"); if (g) g.addEventListener("scroll", sbPumpSoon, { passive: true }); }
["#sbPickSearch", "#sbPickRun", "#sbPickBox", "#sbPickKind"].forEach((sel) => {
  const el = $(sel);
  if (el) { el.oninput = sbRenderPicker; el.onchange = sbRenderPicker; }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("#sbPickerOverlay") && !$("#sbPickerOverlay").hidden) sbClosePicker();
});

{ const b = $("#btnSbWrite");   if (b) b.onclick = () => sbWrite(false); }
{ const b = $("#btnSbRewrite"); if (b) b.onclick = () => sbWrite(true); }
{ const b = $("#btnSbStart");   if (b) b.onclick = sbStart; }
{ const b = $("#btnSbRun");     if (b) b.onclick = async () => {
    try { await api("/api/video/queue/resume", { method: "POST", body: "{}" });
          $("#sbStartHint").textContent = "queue released"; } catch (e) {
          $("#sbStartHint").textContent = "✗ " + e.message; } }; }
setInterval(() => {
  const tab = document.querySelector('#tab-storyboard.active');
  if (!tab) return;
  sbRefreshStories();
  sbFindLive();
  sbPollLive();
}, 5000);


// ── Come back to the tab you were on ───────────────────────────────────
// A refresh used to always land on The Mountain. Re-click the remembered
// tab so its own load hooks run exactly as if you had pressed it.
(() => {
  let want;
  try { want = localStorage.getItem("pf_active_tab"); } catch (_) { return; }
  if (!want || want === "generate") return;
  // After the WHOLE script has run: a tab's own code may use variables declared
  // further down. Clicking right here threw "Cannot access ... before
  // initialization" (Quick Conjure's history), and that error stopped every line
  // of this file below it (feature hiding, Summon from this PC, ...).
  setTimeout(() => {
    const btn = document.querySelector(`.tabs button[data-tab="${want}"]`);
    if (btn && !btn.classList.contains("feature-off")) btn.click();
  }, 0);
})();

// ── Decree: bounce the GPU driver after video gens ─────────────────────
// Unlike the other decrees this is a SERVER setting, not a browser pref - the
// bounce happens in the queue worker, so the phone and desktop share one
// answer. Read it from the settings API and write it back on toggle.
async function loadGpuBounceDecree() {
  const el = $("#prefGpuBounce");
  if (!el) return;
  try {
    const d = await api("/api/settings/system");
    const f = (d.fields || []).find((x) => x.key === "vram.gpu_reset.enabled");
    el.checked = String(f && f.value).toLowerCase() === "true";
  } catch (_) {}
  if (el.dataset.wired) return;
  el.dataset.wired = "1";
  el.onchange = async () => {
    const want = el.checked;
    el.disabled = true;
    try {
      await api("/api/settings/system", {
        method: "PUT",
        body: JSON.stringify({ values: { "vram.gpu_reset.enabled": want ? "true" : "false" } }),
      });
      skToast(want ? "GPU bounce ON — fires after each video gen" : "GPU bounce off", "ok");
    } catch (e) {
      el.checked = !want;          // put it back; the server is the truth
      skToast("Could not save: " + e.message, "err");
    } finally {
      el.disabled = false;
    }
  };
}
loadGpuBounceDecree();

// "Krea 2 memory" is saved on The Forge, so every phone and PC shares it.
async function loadKreaMemoryDecree() {
  const el = $("#prefKreaMemory");
  if (!el) return;
  try {
    const f = ((await api("/api/settings/system")).fields || []).find((x) => x.key === "krea2.memory");
    if (!f) return;
    el.innerHTML = (f.choices || []).map(([v, t]) => `<option value="${escapeHtml(v)}">${escapeHtml(t)}</option>`).join("");
    el.value = el.dataset.saved = f.value;
    el.disabled = false;
  } catch (_) {}
  if (el.dataset.wired) return;
  el.dataset.wired = "1";
  el.onchange = async () => {
    el.disabled = true;
    try {
      await api("/api/settings/system", { method: "PUT", body: JSON.stringify({ values: { "krea2.memory": el.value } }) });
      el.dataset.saved = el.value;
      skToast("Krea 2 memory: " + el.options[el.selectedIndex].text, "ok");
    } catch (e) {
      el.value = el.dataset.saved;      // put it back; the server is the truth
      skToast("Could not save: " + e.message, "err");
    } finally {
      el.disabled = false;
    }
  };
}
loadKreaMemoryDecree();

/* ── MAKE MY MONSTER GROW ────────────────────────────────────────────
 *
 * Pick finished videos, choose a size, queue them. The growing queue is its
 * own thing server-side, so it never waits behind a long render and never
 * holds one up. Polling only runs while the tab is open AND something is
 * still working — an idle tab costs nothing.
 */
let _growItems = [];
let _growUploads = [];      // videos you brought in yourself, not from the library
const _growSel = new Set();
let _growTimer = null;

/** One id for both kinds of row: library videos have a prompt_id, uploaded
 *  ones only have a path. */
function growKey(it) {
  if (it.upload) return "up:" + (it.path || "");
  if (it.webp) return "wp:" + (it.path || "");
  return String(it.prompt_id || "");
}

function growTabOpen() {
  const t = $("#tab-grow");
  return !!(t && t.classList.contains("active"));
}

// When this browser session began. Anything finished at or after this is
// "made this session" for the Monster Lab history.
window._labSessionStart = Math.floor(Date.now() / 1000);
window._labMade = window._labMade || [];

async function growOpen() {
  const tog = $("#growAllHistory");
  if (tog && !tog._wired) { tog._wired = true; tog.onchange = () => growLoadHistory(); }
  await growLoadHistory();
  growPollQueue();
}

async function growLoadHistory() {
  const g = $("#growGrid");
  if (!g) return;
  let data;
  try {
    data = await api("/api/ltx/history?limit=200");
  } catch (e) {
    g.innerHTML = `<div class="cap" style="color:var(--danger)">history error: ${escapeHtml(e.message)}</div>`;
    return;
  }
  // Uploaded videos stay at the top of the list across refreshes.
  let libr = (data.items || []).filter((it) => it.exists && it.src);
  // Videos that live only on disk — grown files, engine runs, your uploads —
  // are ALWAYS listed here. This tab is where they are made, so hiding them
  // behind a checkbox meant a finished grow appeared nowhere at all.
  // The checkbox controls the animated-webp half only.
  const wantWebp = !!($("#growShowWebp") && $("#growShowWebp").checked);
  try {
    const w = await api(`/api/video/webp?limit=200&webp=${wantWebp ? 1 : 0}&video=1`);
    libr = libr.concat(w.items || [])
      .sort((x, y) => (y.finished_ts || 0) - (x.finished_ts || 0));
  } catch (_) { /* keep the history list */ }
  // "History" means THIS SESSION, not the whole library. The tab is where
  // monsters get made, so its history should show what you made here - the
  // full library is still one tick away because this grid is also the picker
  // you choose older videos from.
  if (!($("#growAllHistory") && $("#growAllHistory").checked)) {
    const since = window._labSessionStart || 0;
    const mine = new Set(window._labMade || []);
    libr = libr.filter((it) => (it.finished_ts || 0) >= since || mine.has(growKey(it)));
  }
  _growItems = _growUploads.concat(libr);
  const hint = $("#growHistHint");
  if (hint) {
    const all = !!($("#growAllHistory") && $("#growAllHistory").checked);
    hint.textContent = all
      ? `whole library — ${_growItems.length} item(s)`
      : `${_growItems.length} from this session`;
  }
  // Drop selections whose video has since gone away.
  const live = new Set(_growItems.map(growKey));
  [..._growSel].forEach((pid) => { if (!live.has(pid)) _growSel.delete(pid); });
  growRenderHistory();
}

function growRenderHistory() {
  const g = $("#growGrid");
  if (!g) return;
  if (!_growItems.length) {
    g._growSig = "";
    g.innerHTML = `<div class="cap hint">No finished videos yet.</div>`;
    growUpdateSelHint();
    return;
  }
  // Same trick as the LTX history grid: only rebuild when the list really
  // changed, or every poll re-downloads every video.
  const sig = _growItems.map((it) => `${growKey(it)}|${it.src}`).join("\n");
  if (g._growSig !== sig || !g.children.length) {
    g._growSig = sig;
    g.innerHTML = _growItems.map((it, i) => {
      const meta = [it.size, it.fps ? it.fps + "fps" : null,
                    it.frames ? it.frames + "f" : null].filter(Boolean).join(" · ");
      return `<div class="tile grow-tile" data-idx="${i}" data-pid="${escapeHtml(growKey(it))}">
        ${it.webp
          ? `<img src="${escapeHtml(it.src)}" loading="lazy" alt="" />`
          : `<video src="${escapeHtml(it.src)}" preload="metadata" muted loop playsinline
               onmouseover="this.play()" onmouseout="this.pause()"></video>`}
        <div class="cap">${escapeHtml(meta)}</div>
      </div>`;
    }).join("");
    g.querySelectorAll(".grow-tile").forEach((tile) => {
      tile.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const it = _growItems[parseInt(tile.dataset.idx, 10)];
        if (it) showGrowMenu(ev, it);
      });
      tile.addEventListener("click", (ev) => {
        // The video swallows plain clicks otherwise.
        ev.preventDefault();
        const pid = tile.dataset.pid;
        if (_growSel.has(pid)) _growSel.delete(pid);
        else _growSel.add(pid);
        growPaintSelection();
      });
    });
  }
  growPaintSelection();
}

function growPaintSelection() {
  const g = $("#growGrid");
  if (g) g.querySelectorAll(".grow-tile").forEach((tile) => {
    tile.classList.toggle("selected", _growSel.has(tile.dataset.pid));
  });
  growUpdateSelHint();
}

function growUpdateSelHint() {
  const hint = $("#growSelHint");
  if (!hint) return;
  const n = _growSel.size;
  hint.textContent = n ? `${n} video${n === 1 ? "" : "s"} picked` : "nothing picked";
}

async function growStart() {
  if (!_growSel.size) { skToast("Pick some videos first", "err"); return; }
  const mode = $("#growMode") ? $("#growMode").value : "match";
  const items = _growItems
    .filter((it) => _growSel.has(growKey(it)))
    // Library videos are named by prompt_id; uploaded ones only have a path.
    .map((it) => ((it.upload || it.webp)
      ? { path: it.path, label: it.file || it.path }
      : { prompt_id: it.prompt_id, label: it.file || it.prompt_id }));
  const btn = $("#btnGrowStart");
  if (btn) btn.disabled = true;
  try {
    const r = await api("/api/upscale/video/add", {
      method: "POST",
      body: JSON.stringify({ items, mode }),
    });
    const n = (r.added || []).length;
    if (n) skToast(`${n} video${n === 1 ? "" : "s"} queued to grow`, "ok");
    if ((r.errors || []).length) skToast(r.errors.join("\n"), "err");
    if (n) _growSel.clear();
    growPaintSelection();
    growPollQueue();
  } catch (e) {
    skToast("Could not queue: " + e.message, "err");
  } finally {
    if (btn) btn.disabled = false;
  }
}

function growRenderQueue(snap) {
  const box = $("#growQueue");
  const hint = $("#growQueueHint");
  if (!box) return;
  // What is happening NOW goes on top: running, then the waiting ones in line
  // order (next up first). Finished and failed rows sink to the bottom, newest
  // first, so a finished grow no longer sits at the front of the list.
  const _rank = { running: 0, queued: 1 };
  const jobs = (snap.jobs || [])
    .map((j, i) => [j, i])
    .sort((a, b) => {
      const ra = _rank[a[0].status] ?? 2, rb = _rank[b[0].status] ?? 2;
      if (ra !== rb) return ra - rb;
      return ra === 2 ? b[1] - a[1] : a[1] - b[1];
    })
    .map((x) => x[0]);
  if (hint) {
    // Same queue as every render now, so "waiting" can mean the queue is held.
    hint.textContent = snap.busy
      ? `growing now · ${snap.queued} waiting`
      : (snap.queued
          ? `${snap.queued} waiting${snap.paused ? " · queue is paused, press ▶ Resume" : ""}`
          : "idle");
  }
  if (!jobs.length) {
    box.innerHTML = `<div class="hint">Nothing queued.</div>`;
    return;
  }
  box.innerHTML = jobs.map((j) => {
    const last = (j.log || [])[(j.log || []).length - 1] || "";
    const badge = {
      queued: "waiting", running: "growing", done: "done",
      failed: "failed", cancelled: "cancelled",
    }[j.status] || j.status;
    const cls = j.status === "failed" ? "err" : (j.status === "done" ? "ok" : "");
    const canStop = j.status === "queued" || j.status === "running";
    const canRetry = j.status === "failed" || j.status === "cancelled";
    return `<div class="grow-job ${cls}">
      <div class="grow-job-main">
        <strong>${escapeHtml(j.label || j.id)}</strong>
        <span class="hint">${escapeHtml(j.from || "")} → ${escapeHtml(j.to || "")}</span>
      </div>
      <div class="grow-job-state">
        <span class="grow-badge">${escapeHtml(badge)}</span>
        <span class="hint">${escapeHtml(j.error || last)}</span>
        ${canStop ? `<button type="button" class="danger" data-growstop="${escapeHtml(j.id)}">Stop</button>` : ""}
        ${canRetry ? `<button type="button" data-growretry="${escapeHtml(j.id)}">Try again</button>` : ""}
        ${!canStop ? `<button type="button" data-growdismiss="${escapeHtml(j.id)}" title="Hide this row">✕</button>` : ""}
      </div>
    </div>`;
  }).join("");
  box.querySelectorAll("[data-growretry]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      const j = jobs.find((x) => x.id === b.dataset.growretry);
      try {
        // Re-add the same source rather than reviving a dead row, so it goes
        // to the back of the line like any other new job.
        if (j && j.kind === "pgrow") {
          await api("/api/upscale/image/add", {
            method: "POST",
            body: JSON.stringify({ items: [{ path: j.source, run_id: j.run_id }], scale: j.scale || 2 }),
          });
        } else {
          await api("/api/upscale/video/add", {
            method: "POST",
            body: JSON.stringify({ items: [{ path: j && j.source }], mode: (j && j.mode) || "match" }),
          });
        }
        await api("/api/upscale/video/cancel", {
          method: "POST", body: JSON.stringify({ id: b.dataset.growretry }) });
        skToast("Queued again", "ok");
      } catch (e) { skToast("Could not retry: " + e.message, "err"); }
      growPollQueue();
    };
  });
  box.querySelectorAll("[data-growdismiss]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try { await api("/api/upscale/video/cancel", {
        method: "POST", body: JSON.stringify({ id: b.dataset.growdismiss }) }); }
      catch (_) {}
      growPollQueue();
    };
  });
  box.querySelectorAll("[data-growstop]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try { await api("/api/upscale/video/cancel", {
        method: "POST", body: JSON.stringify({ id: b.dataset.growstop }) }); }
      catch (e) { skToast("Could not stop: " + e.message, "err"); }
      growPollQueue();
    };
  });
}

async function growPollQueue() {
  if (_growTimer) { clearTimeout(_growTimer); _growTimer = null; }
  let snap;
  try {
    snap = await api("/api/upscale/video/queue");
  } catch (_) {
    return;
  }
  // The server learns the real speed from finished jobs; use it.
  if (snap.secs_per_frame_pixel > 0) _GROW_SECS_PER_FRAME_PIXEL = snap.secs_per_frame_pixel;
  growRenderQueue(snap);
  renderGrowProgress(snap);
  const working = snap.busy || snap.queued > 0;
  // A finished job means a new file exists — refresh the list once.
  if (_growWasWorking && !working) growLoadHistory();
  _growWasWorking = working;
  if (growTabOpen() && working) _growTimer = setTimeout(growPollQueue, snap.busy ? 1500 : 4000);
  // Tick the bar between polls so it creeps smoothly instead of stepping.
  if (_growTick) { clearInterval(_growTick); _growTick = null; }
  if (growTabOpen() && snap.busy) {
    _growTick = setInterval(() => {
      if (!growTabOpen()) { clearInterval(_growTick); _growTick = null; return; }
      renderGrowProgress(snap);
    }, 1000);
  }
}
var _growWasWorking = false;

{ const b = $("#btnGrowRefresh");   if (b) b.onclick = growLoadHistory; }
{ const b = $("#btnGrowStart");     if (b) b.onclick = growStart; }
{ const b = $("#btnGrowSelectAll"); if (b) b.onclick = () => {
    _growItems.forEach((it) => _growSel.add(it.prompt_id)); growPaintSelection(); }; }
{ const b = $("#btnGrowClearSel");  if (b) b.onclick = () => {
    _growSel.clear(); growPaintSelection(); }; }
{ const b = $("#btnGrowClearDone"); if (b) b.onclick = async () => {
    try { await api("/api/upscale/video/clear", { method: "POST", body: "{}" }); }
    catch (e) { skToast("Could not clear: " + e.message, "err"); }
    growPollQueue(); }; }

/* ── Right-click a picture → hand it to another tab ────────────────
 *
 * One picture, three destinations. Each destination already has a way to
 * take an image; this just fills it in and opens that tab, so you never
 * have to hunt for the same file twice.
 */
function switchToTab(name) {
  const btn = document.querySelector(`.tabs button[data-tab="${name}"]`);
  if (!btn) return false;
  btn.click();          // click, so the tab's own load hooks run
  return true;
}

/** Load a gallery image's recipe BACK into Quick Conjure and switch there.
 *  Fills prompt, negative, seed, size, checkpoint and LoRAs from its sidecar
 *  so you can re-roll or tweak it. */
async function sendToQuickConjure(item) {
  if (!item) return;
  const rel = item.rel_path || item.path || item.rel || item.file || "";
  if (!rel) { skToast("No path for that image"); return; }
  let f;
  try {
    f = await api("/api/gallery/prompt-fields?path=" + encodeURIComponent(rel));
  } catch (e) {
    skToast("No recipe saved for that image"); return;
  }
  const set = (sel, val) => {
    const el = $(sel);
    if (el && val != null && val !== "") el.value = val;
  };
  // Inline <lora:…> tags must NOT ride along in the prompt text: the LoRAs
  // are loaded into the chips separately, and a leftover inline tag
  // silently OVERRIDES the chip's weight (an inline 0.1 beat a chip -0.4).
  set("#qgPositive", String(f.positive || "").replace(/<lora:[^>]+>/gi, "").replace(/\s{2,}/g, " ").trim());
  set("#qgNegative", f.negative);
  set("#qgSeed", f.seed != null ? String(f.seed) : "");
  set("#qgWidth", f.width);
  set("#qgHeight", f.height);
  set("#qgSteps", f.steps);
  set("#qgCfg", f.cfg);
  // checkpoint: only if this box actually lists it (set by loadQuickGen)
  if (f.checkpoint && $("#qgCkpt")) {
    const opt = [...$("#qgCkpt").options].find((o) => o.value === f.checkpoint);
    if (opt) $("#qgCkpt").value = f.checkpoint;
  }
  // LoRAs → the QC chip list (name + weight), then persist + redraw
  if (Array.isArray(f.loras) && typeof _qgLoras !== "undefined") {
    _qgLoras = f.loras.map((l) => ({ name: l.name, weight: l.weight ?? 1.0 }));
    try { saveLoraPicks("pf_qg_loras", _qgLoras); } catch (_) {}
    if (typeof renderQgLoraPicks === "function") renderQgLoraPicks();
  }
  switchToTab("quickgen");
  if (typeof loadQgLoras === "function") loadQgLoras();
  skToast("Loaded into Quick Conjure", "ok");
}

function sendPictureTo(act, item) {
  if (!item) return;
  if (act === "tolab") {
    detailSelection = [item];
    if (item.run_id && $("#detailRunId")) $("#detailRunId").value = item.run_id;
    renderDetailSelection();
    switchToTab("detail");
    skToast("Sent to Repair Bay", "ok");
    return;
  }
  if (act === "toltx") {
    // Merge, never replace — anything already loaded stays put.
    mergeLtxStills([{ ...item, external: false }], { selectNew: true, replace: false });
    switchToTab("ltx");
    skToast("Sent to LTX Anim", "ok");
    return;
  }
  if (act === "tosb") {
    if (typeof sbSetImage !== "function") return;
    sbSetImage(item);
    switchToTab("storyboard");
    skToast("Sent to Storyboard", "ok");
  }
}

/* ── Repair Bay settings ──────────────────────────────────────────
 *
 * Every box is optional. Blank means "use the saved default", so the tab
 * behaves exactly as it always did until you change something. The hint
 * line names the model that will actually be used, because until now the
 * answer lived only in config.yaml.
 */
function rbNum(sel) {
  const el = $(sel);
  if (!el) return null;
  const v = (el.value || "").trim();
  if (!v) return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function rbOverrides() {
  const txt = (sel) => {
    const el = $(sel);
    const v = el ? (el.value || "").trim() : "";
    return v || null;
  };
  return {
    checkpoint: txt("#rbCkpt"),
    extra_prompt: txt("#rbExtra"),
    negative: txt("#rbNeg"),
    denoise: rbNum("#rbDenoise"),
    steps: rbNum("#rbSteps"),
    cfg: rbNum("#rbCfg"),
    conf: rbNum("#rbConf"),
    max_detections: rbNum("#rbMaxDet"),
  };
}

async function rbLoadModels() {
  // Repaint model — same list The Mountain uses, plus a "leave it alone" row
  // that names the current default so you can see what you would get.
  try {
    const d = await apiCached("/api/generation?filter=all" + instQS("detail"));
    const friendly = d.friendly_names || {};
    const opts = d.checkpoints || [];
    const current = (d.generation && d.generation.checkpoint) || "";
    const sel = $("#rbCkpt");
    if (sel) {
      const prev = sel.value;
      const label = current ? (friendly[current] || current) : "the saved default";
      sel.innerHTML =
        `<option value="">— keep the default (${escapeHtml(label)}) —</option>` +
        opts.map((n) => `<option value="${n.replace(/"/g, "&quot;")}">${escapeHtml(friendly[n] || n)}</option>`).join("");
      sel.value = opts.includes(prev) ? prev : "";
    }
    const hint = $("#rbCkptHint");
    if (hint) {
      hint.textContent = current
        ? `Face redraw repaints with: ${friendly[current] || current}`
        : "No default model saved — The Mountain's model is used.";
    }
  } catch (_) {}
  // Upscale model — whatever ComfyUI can actually see.
  try {
    const u = await apiCached("/api/detail/upscale/models");
    const sel = $("#detailUpscaleModel");
    if (sel) {
      const names = u.models || [];
      const prev = sel.value;
      sel.innerHTML = names.length
        ? names.map((n) => `<option value="${n.replace(/"/g, "&quot;")}">${escapeHtml(n)}</option>`).join("")
        : `<option value="">no upscale models found</option>`;
      if (names.includes(prev)) sel.value = prev;
      else if (names.includes(u.default)) sel.value = u.default;
    }
  } catch (_) {}
}

/* ── Sticky model pickers ─────────────────────────────────────────
 *
 * Every model dropdown remembers what you last chose, per box, and puts it
 * back after a tab switch or an F5. The lists are rebuilt by loaders that
 * run at their own pace, so instead of patching each loader we watch each
 * select: whenever its options are replaced, the remembered choice goes back
 * in — if that model still exists. If it does not, the loader's own default
 * stands, so a deleted model can never leave you stuck on a dead name.
 */
const STICKY_SELECTS = [
  "#ckptSelect",            // The Mountain model
  "#faceRedrawCheckpoint",  // The Mountain face model
  "#qgCkpt",                // Quick Conjure model
  "#qgFaceModel",           // Quick Conjure face model
  "#sbCkpt",                // Storyboard scene-1 model
  "#sbFaceModel",           // Storyboard face model
  "#rbCkpt",                // Repair Bay repaint model
  "#detModel1", "#detModel2",   // Repair Bay detectors
  "#detailUpscaleModel",    // Repair Bay upscale model
  "#animBackendSelect",     // LTX backend
  "#growMode",              // Monster Lab size
  "#sbUpscale",             // Storyboard grow-clips size
];

function stickyKey(sel) {
  return "pf_pick_" + sel.replace(/[^\w]/g, "");
}

function applySticky(sel) {
  const el = $(sel);
  if (!el) return;
  let want = null;
  try { want = localStorage.getItem(stickyKey(sel)); } catch (_) { return; }
  if (want === null || el.value === want) return;
  // Only restore a choice that is still on the list.
  if ([...el.options].some((o) => o.value === want)) el.value = want;
}

function wireStickySelects() {
  STICKY_SELECTS.forEach((sel) => {
    const el = $(sel);
    if (!el || el.dataset.stickyWired) return;
    el.dataset.stickyWired = "1";
    el.addEventListener("change", () => {
      try { localStorage.setItem(stickyKey(sel), el.value); } catch (_) {}
    });
    // Options arrive later, and can be replaced many times. Re-apply on each.
    new MutationObserver(() => applySticky(sel)).observe(el, { childList: true });
    applySticky(sel);
  });
}

wireStickySelects();

/* ── Quick Conjure history strip ──────────────────────────────────
 *
 * The live board only knows about the run happening NOW. When a run ends its
 * list empties, which used to blank the strip and look like the history was
 * thrown away. So whenever the live list is empty, fall back to the real
 * recent images for this tab's render box. Live images always win while a
 * run is going; history fills the quiet.
 */
let _qgHistory = [];
var _qgHistoryShown = false;
var _qgHistoryAt = 0;
const _QG_HISTORY_MAX = 60;
const _QG_HISTORY_TTL = 20000;

async function qgLoadHistory(force) {
  if (!force && Date.now() - _qgHistoryAt < _QG_HISTORY_TTL) return _qgHistory;
  try {
    const d = await api("/api/gallery?source=generated");
    const box = instanceForTab("quickgen");
    let items = (d.items || []);   // API is newest-first
    // Only this box's work, unless that leaves nothing to show.
    if (box) {
      const mine = items.filter((it) => (it.instance || "") === box);
      if (mine.length) items = mine;
    }
    _qgHistory = items.slice(0, _QG_HISTORY_MAX);
    _qgHistoryAt = Date.now();
  } catch (_) {
    /* leave whatever we had — an empty strip is worse than a stale one */
  }
  return _qgHistory;
}

function qgRenderHistory() {
  const root = $("#qgFinishedScroll");
  if (!root) return;
  const items = _qgHistory;
  if ($("#qgFinishedCount")) $("#qgFinishedCount").textContent = String(items.length);
  if (!items.length) {
    root.dataset.sig = "hist-empty";
    root.innerHTML = '<div class="gen-preview-placeholder">Conjured images appear here…</div>';
    return;
  }
  const sig = "hist:" + items.map((it) => it.rel_path || it.path || "").join("|");
  if (root.dataset.sig === sig) return;
  root.dataset.sig = sig;
  root.innerHTML = items.map((it, idx) => {
    const url = fileUrl(it);
    const cap = escapeHtml(it.display_name || it.filename || "");
    return url
      ? `<div class="gen-finished-item" data-idx="${idx}" title="${cap}"><img src="${escapeHtml(thumbUrl(url))}" loading="lazy" alt="${cap}" onerror="pfImgRetry(this)" /></div>`
      : "";
  }).join("");
  root.querySelectorAll(".gen-finished-item").forEach((el) => {
    const it = items[parseInt(el.dataset.idx, 10)];
    el.addEventListener("click", () => {
      const u = fileUrl(it);
      if (u) openImageLightbox(u, it.display_name || it.filename || "");
    });
    el.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      showImgCtxMenu(ev, it, "gallery");
    });
  });
}

/** Draw history into the strip, fetching it if it is stale. */
function qgShowHistory(force) {
  _qgHistoryShown = true;
  if (_qgHistory.length) qgRenderHistory();
  qgLoadHistory(force).then(() => { if (_qgHistoryShown) qgRenderHistory(); });
}

/* Upload a video that is not in the library, then grow it like any other. */
if ($("#btnGrowUpload") && $("#growFileInput")) {
  $("#btnGrowUpload").onclick = () => $("#growFileInput").click();
  $("#growFileInput").onchange = async () => {
    const input = $("#growFileInput");
    const files = input.files;
    if (!files || !files.length) return;
    const btn = $("#btnGrowUpload");
    if (btn) { btn.disabled = true; btn.textContent = "Uploading…"; }
    try {
      const fd = new FormData();
      [...files].forEach((f) => fd.append("files", f));
      // No Content-Type header: the browser must set the multipart boundary.
      const r = await fetch("/api/upscale/video/upload", { method: "POST", body: fd });
      if (!r.ok) throw new Error(await r.text());
      const d = await r.json();
      const added = (d.items || []).map((it) => ({
        upload: true,
        // An uploaded webp must draw as an image, not a video element.
        webp: /\.webp$/i.test(it.filename || it.path || ""),
        path: it.path,
        file: it.filename,
        size: it.size,
        fps: it.fps,
        frames: it.frames,
        exists: true,
        src: "/api/file?path=" + encodeURIComponent(it.path),
      }));
      // Newest upload first, and never list the same file twice.
      const seen = new Set(added.map((x) => x.path));
      _growUploads = added.concat(_growUploads.filter((x) => !seen.has(x.path)));
      added.forEach((x) => _growSel.add(growKey(x)));   // ready to grow
      if ((d.errors || []).length) skToast(d.errors.join("\n"), "err");
      if (added.length) skToast(`${added.length} video(s) ready to grow`, "ok");
      await growLoadHistory();
    } catch (e) {
      skToast("Upload failed: " + e.message, "err");
    } finally {
      input.value = "";
      if (btn) { btn.disabled = false; btn.textContent = "Upload video…"; }
    }
  };
}

/* "Show webp" on the three video tabs.
 *
 * Animated WebP lives on disk, not in the history database, so it is fetched
 * separately and only when asked. The choice sticks per tab across refreshes. */
[["#ltxShowWebp", () => loadLtxHistory()],
 ["#t2vShowWebp", () => loadLtxHistory("#t2vHistGrid", "#t2vHistCount")],
 ["#growShowWebp", () => growLoadHistory()],
].forEach(([sel, reload]) => {
  const el = $(sel);
  if (!el) return;
  const key = "pf_showwebp_" + sel.replace(/[^\w]/g, "");
  try { el.checked = localStorage.getItem(key) === "1"; } catch (_) {}
  el.addEventListener("change", () => {
    try { localStorage.setItem(key, el.checked ? "1" : "0"); } catch (_) {}
    // The grids skip a redraw when the list looks unchanged; clear the
    // signature so ticking the box always redraws.
    ["#ltxHistGrid", "#t2vHistGrid"].forEach((g) => {
      const n = $(g); if (n) n._ltxSig = "";
    });
    const gg = $("#growGrid"); if (gg) gg._growSig = "";
    reload();
  });
});

/* Gallery "Show webp": animated WebP lives on disk, not in the gallery index,
 * so it is fetched separately and pinned to the front (newest work first).
 * Off by default — most webp files in outputs/ are still images, and only the
 * moving ones are listed. */
var _galWebpItems = _galWebpItems || [];

async function galLoadWebp() {
  const on = !!($("#galShowWebp") && $("#galShowWebp").checked);
  if (!on) { _galWebpItems = []; return; }
  try {
    const w = await api("/api/video/webp?limit=200&webp=1&video=1");
    _galWebpItems = (w.items || []).map((it) => ({
      // Shaped like a gallery row so selection, preview and the right-click
      // menu all work without special cases.
      rel_path: it.path,
      path: it.path,
      filename: it.file,
      display_name: it.file,
      bucket: it.webp ? "animated webp" : "video on disk",
      run_id: "",
      meta: { size: it.size, frames: it.frames, fps: it.fps },
      webp: true,
      src_url: it.src,
    }));
  } catch (_) {
    _galWebpItems = [];
  }
}

{
  const el = $("#galShowWebp");
  if (el) {
    try { el.checked = localStorage.getItem("pf_showwebp_gallery") === "1"; } catch (_) {}
    el.addEventListener("change", async () => {
      try { localStorage.setItem("pf_showwebp_gallery", el.checked ? "1" : "0"); } catch (_) {}
      await galLoadWebp();
      renderGallery();
    });
    // Load once at start so a ticked box survives a refresh.
    if (el.checked) galLoadWebp().then(() => renderGallery());
  }
}

/** Hand a finished video to Monster Lab, selected and ready to grow.
 *
 *  Works for both kinds of row: a history mp4 (known by its job id) and an
 *  animated webp (known only by its path). Ticks "Show webp" for you when
 *  you send a webp, or the tab would open without it in the list. */
function sendVideoToMonsterLab(it) {
  if (!it) return;
  const isWebp = !!it.webp || /\.webp$/i.test(String(it.file || it.path || it.filename || ""));
  if (isWebp) {
    const box = $("#growShowWebp");
    if (box && !box.checked) {
      box.checked = true;
      try { localStorage.setItem("pf_showwebp_growShowWebp", "1"); } catch (_) {}
    }
  }
  const key = isWebp
    ? "wp:" + (it.path || it.rel_path || "")
    : String(it.prompt_id || "");
  if (!key || key === "wp:") { skToast("That one has no file to grow", "err"); return; }
  _growSel.add(key);
  switchToTab("grow");
  const g = $("#growGrid");
  if (g) g._growSig = "";        // force a redraw with the new row included
  growLoadHistory().then(() => {
    growPaintSelection();
    skToast("Sent to Monster Lab — pick a size and press Make My Monster Grow", "ok");
  });
}

/* "Fix file types" — run the repair now.
 *
 * It also runs itself every time Forge starts, so this button is only for
 * when you have just dropped files in by hand and do not want to wait. It
 * applies straight away: asking first would defeat the point. */
{
  const b = $("#btnFixExts");
  if (b) b.onclick = async () => {
    b.disabled = true;
    const was = b.textContent;
    b.textContent = "Fixing…";
    try {
      const res = await api("/api/gallery/repair-extensions", {
        method: "POST", body: JSON.stringify({ apply: true }),
      });
      const n = (res.renamed || []).length;
      skToast(n
        ? `Fixed ${n} file name(s)`
        : `Checked ${res.checked} files — all names already correct`, "ok");
      if ((res.errors || []).length) skToast(res.errors.join(String.fromCharCode(10)), "err");
      if (n) refreshGallery();
    } catch (e) {
      skToast("Could not fix: " + e.message, "err");
    } finally {
      b.disabled = false;
      b.textContent = was;
    }
  };
}

/* ── Monster Lab tile menu ────────────────────────────────────────
 *
 * The tiles are for picking, so a plain click selects. Everything else you
 * might want to do with a file lives here. It works for all three kinds of
 * row: history mp4s, animated webp found on disk, and your own uploads. */
let _growMenuItem = null;

function hideGrowMenu() {
  const m = $("#growCtxMenu");
  if (m) { m.hidden = true; m.classList.add("hidden"); }
}

function showGrowMenu(ev, item) {
  const m = $("#growCtxMenu");
  if (!m) return;
  _growMenuItem = item;
  m.hidden = false;
  m.classList.remove("hidden");
  const pad = 8, mw = m.offsetWidth || 190, mh = m.offsetHeight || 190;
  let x = ev.clientX, y = ev.clientY;
  if (x + mw > window.innerWidth - pad) x = window.innerWidth - mw - pad;
  if (y + mh > window.innerHeight - pad) y = window.innerHeight - mh - pad;
  m.style.left = Math.max(pad, x) + "px";
  m.style.top = Math.max(pad, y) + "px";
}

/** Where this row's file lives. History rows only know a job id, so the
 *  server is asked for the path in that case. */
function growItemPath(it) {
  return it ? (it.path || "") : "";
}

document.addEventListener("click", () => hideGrowMenu());

if ($("#growCtxMenu")) {
  $("#growCtxMenu").addEventListener("contextmenu", (e) => e.preventDefault());
  $("#growCtxMenu").addEventListener("click", async (e) => {
    e.stopPropagation();
    const btn = e.target.closest("button[data-act]");
    if (!btn || !_growMenuItem) return;
    const it = _growMenuItem;
    const act = btn.dataset.act;
    hideGrowMenu();
    const path = growItemPath(it);

    if (act === "play") {
      if (it.webp) {
        // A webp is an image element; the video lightbox cannot show it.
        openImageLightbox(it.src, it.file || "");
      } else {
        openVidLightbox(it);
      }
    } else if (act === "grow") {
      _growSel.clear();
      _growSel.add(growKey(it));
      growPaintSelection();
      growStart();
    } else if (act === "download") {
      const a = document.createElement("a");
      a.href = it.src + (it.src.includes("?") ? "&" : "?") + "download=1";
      a.download = it.file || "video";
      document.body.appendChild(a);
      a.click();
      a.remove();
    } else if (act === "reveal") {
      if (!path) { skToast("No path for that one", "err"); return; }
      try {
        await api("/api/reveal-path", { method: "POST", body: JSON.stringify({ path }) });
      } catch (err) { skToast("Could not open: " + err.message, "err"); }
    } else if (act === "copypath") {
      if (!path) { skToast("No path for that one", "err"); return; }
      await copyText(path);
      skToast("Path copied", "ok");
    } else if (act === "delete") {
      const label = it.file || path || it.prompt_id || "this file";
      if (!(await confirmDelete(
        "Destroy this video? It goes to the Spawning Pool and can be brought back from the Vault.\n\n" + label +
        "\n\n"))) return;
      try {
        if (it.prompt_id) {
          // A history row: this also clears PF's own copies.
          await api("/api/ltx/history/delete", {
            method: "POST", body: JSON.stringify({ prompt_id: it.prompt_id }) });
        } else if (path) {
          await api("/api/video/webp/delete", {
            method: "POST", body: JSON.stringify({ path }) });
          _growUploads = _growUploads.filter((x) => x.path !== path);
        }
        _growSel.delete(growKey(it));
        const g = $("#growGrid");
        if (g) g._growSig = "";
        growLoadHistory();
        skToast("Destroyed", "ok");
      } catch (err) {
        skToast("Delete failed: " + err.message, "err");
      }
    }
  });
}

/* ── Monster Lab progress ─────────────────────────────────────────
 *
 * A grow job has real, knowable stages, so show them instead of a spinner:
 *   convert  — only for webp sources, which must become mp4 first
 *   pass N   — the upscale itself, one bar segment per pass
 *   join     — chunks concatenated and the original sound put back
 *
 * The pass count comes from the job's own log lines, which already say
 * "N pass(es)" and "pass X/Y done", so nothing new is needed server-side.
 */
let _growProgStart = 0;
var _growTick = null;

/** Read a grow job's own log into a progress picture.
 *
 *  The upscale pass emits nothing until it finishes, so its bar is driven by
 *  ELAPSED TIME against an estimate, not by events. The estimate comes from
 *  measured throughput on this box: one 109-frame pass at 512x320 took about
 *  1073 seconds, which is ~6e-5 seconds per frame-pixel at the model's 4x
 *  working size. It is only an estimate, so the bar is capped just short of
 *  full and only completes when the pass really reports done.
 */
var _GROW_SECS_PER_FRAME_PIXEL = 6.0e-5;   // replaced by the server's learned value

function growProgressFrom(job, elapsedSecs) {
  const log = (job && job.log) || [];
  const text = log.join(String.fromCharCode(10));

  const totalPasses = (() => {
    const m = text.match(/(\d+)\s+pass\(es\)/);
    return m ? Math.max(1, parseInt(m[1], 10)) : 1;
  })();
  const doneM = [...text.matchAll(/pass\s+(\d+)\/(\d+)\s+done/g)];
  const passesDone = doneM.length ? parseInt(doneM[doneM.length - 1][1], 10) : 0;

  const frames = (() => {
    const m = text.match(/(\d+)\s+frames/);
    return m ? parseInt(m[1], 10) : 0;
  })();
  const srcPixels = (() => {
    const m = String(job.from || "").match(/(\d+)x(\d+)/);
    return m ? parseInt(m[1], 10) * parseInt(m[2], 10) : 0;
  })();

  const isWebp = /webp/i.test(text);
  const converting = isWebp && !/frames pulled out/i.test(text);
  const joining = /grown:/i.test(text);
  const upscaling = !converting && !joining && passesDone < totalPasses;

  // Seconds one pass should take, and how far into the current one we are.
  const perPass = (frames && srcPixels)
    ? (frames / totalPasses) * srcPixels * _GROW_SECS_PER_FRAME_PIXEL
    : 0;
  const spent = Math.max(0, elapsedSecs - (passesDone * perPass));
  const guess = perPass > 0 ? Math.min(0.97, spent / perPass) : 0.05;

  const segments = [];
  if (isWebp) {
    segments.push({
      key: "convert", label: "convert", weight: 1,
      state: converting ? "active" : "done", frac: converting ? 0.5 : 1,
    });
  }
  for (let i = 1; i <= totalPasses; i++) {
    const done = passesDone >= i;
    const active = upscaling && passesDone === i - 1;
    segments.push({
      key: "p" + i,
      label: totalPasses > 1 ? `pass ${i}` : "upscale",
      weight: 3,
      state: done ? "done" : (active ? "active" : ""),
      frac: done ? 1 : (active ? guess : 0),
    });
  }
  segments.push({
    key: "join", label: "join + sound", weight: 1,
    state: joining ? "done" : "", frac: joining ? 1 : 0,
  });

  // Whole-job estimate, for the "about N left" caption.
  const totalEst = perPass * totalPasses;
  const left = totalEst > 0 ? Math.max(0, Math.round(totalEst - elapsedSecs)) : 0;
  return {
    segments, passesDone, totalPasses, left, totalEst,
    stage: converting ? "converting" : (joining ? "finishing" : "upscaling"),
    last: log[log.length - 1] || "",
  };
}

function renderGrowProgress(snap) {
  const panel = $("#growProgPanel");
  if (!panel) return;
  const job = (snap.jobs || []).find((j) => j.status === "running");
  if (!job) {
    panel.style.display = "none";
    _growProgStart = 0;
    return;
  }
  panel.style.display = "";
  if (!_growProgStart) _growProgStart = Date.now();
  const elapsed = Math.floor((Date.now() - _growProgStart) / 1000);
  const p = growProgressFrom(job, elapsed);
  renderSegBar($("#growSegBar"), p);

  const mmss = (n) => `${Math.floor(n / 60)}:${String(Math.round(n % 60)).padStart(2, "0")}`;
  const label = $("#growProgLabel");
  if (label) {
    label.textContent = p.stage === "converting"
      ? "Converting webp to video…"
      : p.stage === "finishing"
        ? "Joining and putting the sound back…"
        : (p.totalPasses > 1
            ? `Upscaling — pass ${Math.min(p.passesDone + 1, p.totalPasses)} of ${p.totalPasses}`
            : "Upscaling…");
  }
  const el = $("#growProgElapsed");
  if (el) {
    const eta = p.left > 0 ? ` · about ${mmss(p.left)} left` : "";
    el.textContent = `${mmss(elapsed)}${eta} · ${job.from || ""} → ${job.to || ""}`;
  }
  const note = $("#growProgNote");
  if (note) {
    note.textContent = p.totalEst > 0
      ? `${p.last || ""}  (estimate only — the bar completes when the pass really does)`
      : (p.last || "The Forge is feeding your monster…");
  }
}

/* ── The Record ───────────────────────────────────────────────────
 *
 * VRAM frees, GPU bounces and engine recycles happen on their own. Until now
 * the bounce's messages were thrown away entirely, so a failed bounce left no
 * trace and the only symptom was a rainbow render an hour later. */
async function loadEvents() {
  const box = $("#eventsLog");
  if (!box) return;
  try {
    const d = await api("/api/events?limit=250");
    const items = d.items || [];
    const hint = $("#eventsHint");
    if (hint) hint.textContent = items.length ? `${items.length} entries` : "nothing recorded yet";
    if (!items.length) {
      box.textContent = "Nothing recorded yet. Free VRAM or finish a video and it will fill up.";
      return;
    }
    box.textContent = items.map((e) => {
      const t = new Date((e.ts || 0) * 1000);
      const hh = String(t.getHours()).padStart(2, "0");
      const mm = String(t.getMinutes()).padStart(2, "0");
      const ss = String(t.getSeconds()).padStart(2, "0");
      const tag = (e.kind || "?").toUpperCase().padEnd(5);
      const job = e.job ? ` [${e.job}]` : "";
      return `${hh}:${mm}:${ss}  ${tag}${job}  ${e.message}`;
    }).join("\n");
  } catch (e) {
    box.textContent = "Could not read the record: " + e.message;
  }
}

{ const b = $("#btnEventsRefresh"); if (b) b.onclick = loadEvents; }
{ const b = $("#btnEventsClear"); if (b) b.onclick = async () => {
    if (!confirm("Clear the record? The history of VRAM frees and GPU bounces is lost.")) return;
    try { await api("/api/events/clear", { method: "POST", body: "{}" }); } catch (_) {}
    loadEvents();
  }; }

/* ── Summon into any box ──────────────────────────────────────────
 *
 * The picker lists every enabled box. Choosing a remote one makes the box
 * download the file itself over SSH; readiness (SSH + models folder) is
 * checked by the server at queue time, and the error names the fix.
 */
async function dlLoadBoxes() {
  const sel = $("#dlBox");
  // Reload every time this tab opens: a dial-in box that connected a minute
  // ago must be offered without a page refresh.
  if (!sel) return;
  try {
    const d = await api("/api/instances");
    const rows = (d.instances || []).filter((i) => i.enabled);
    const prev = sel.value;
    sel.innerHTML = rows.map((i) =>
      `<option value="${i.id === "local" ? "" : escapeHtml(i.id)}">${escapeHtml(i.name)}</option>`
    ).join("") || `<option value="">this PC</option>`;
    sel.value = prev;
    sel.dataset.loaded = "1";
  } catch (_) {}
}

/** The chosen target box, "" meaning this PC. Read at every enqueue. */
function dlTargetBox() {
  const sel = $("#dlBox");
  return sel ? (sel.value || "") : "";
}

/* ── ⚖ Both boxes: matched-model lists ────────────────────────────
 *
 * Ticked, the model and LoRA pickers show only models that exist on EVERY
 * box — matched by best-guess name, so anima/pearlySapphireThe_v10 and
 * Pearly_Sapphire_-the_flexible_one- count as one model. The dropdown holds
 * the LOCAL spelling; at dispatch each box is sent its own real name.
 */
let _matchedCache = null;
let _matchedAt = 0;

async function loadMatchedModels(force) {
  if (_matchedCache && !force && Date.now() - _matchedAt < 120000) return _matchedCache;
  const d = await api("/api/instances/matched?types=checkpoints,loras");
  _matchedCache = d;
  _matchedAt = Date.now();
  return d;
}

{
  const b = $("#qgCkptRefresh");
  if (b) {
    const orig = b.onclick;
    b.onclick = (ev) => {
      if (qgBalanceOn()) { _matchedCache = null; qgApplyBalanced(); }
      else if (typeof orig === "function") orig.call(b, ev);
      else loadQuickGen();
    };
  }
}

/* Models on CivitAI, added with a link: no download. The button shows on the CivitAI tab only. */
function qgPaintCivAdd() {
  const b = $("#qgCivAdd");
  const boxes = [...((_instAll && _instAll.instances) || []), ...((_vqData && _vqData.boxes) || [])];
  if (b) b.hidden = !(_qgView && boxes.some((i) => i.id === _qgView && i.paid));
  const w = $("#qgPayWrap");
  // A box tab that is not CivitAI: the job never goes there, so no SFW / NSFW choice.
  if (w) { w.hidden = !boxes.some((i) => i.paid && (!_qgView || i.id === _qgView)); w.style.display = w.hidden ? "none" : ""; }
}

/** How CivitAI is paid for the jobs from this page: "sfw" or "nsfw". Each job carries it; the switch on the Queue
 *  page is only for jobs without it. One choice for all box tabs: a job can move to another box later. */
function qgPay() {
  return ($("#qgPay") || {}).value === "nsfw" ? "nsfw" : "sfw";
}
if ($("#qgPay")) {
  try { if (localStorage.getItem("pf_qg_pay") === "nsfw") $("#qgPay").value = "nsfw"; } catch (_) {}
  $("#qgPay").addEventListener("change", () => { try { localStorage.setItem("pf_qg_pay", qgPay()); } catch (_) {} });
}

function civPaint(models) {
  const el = $("#civList");
  el.innerHTML = (models || []).map((m, i) => `<div class="civ-item"><div>
      <a href="${escapeHtml(m.page)}" target="_blank" rel="noopener noreferrer">${escapeHtml(m.title)}</a>
      <small>${m.kind === "loras" ? "LoRA" : "Model"}</small>
      ${(m.words || []).length ? `<small>${escapeHtml(m.words.join(", "))}</small>` : ""}</div>
      <button type="button" class="danger" data-i="${i}" aria-label="Remove ${escapeHtml(m.title)}">✖</button></div>`).join("");
  el.querySelectorAll("button").forEach((b) => {
    b.onclick = () => {
      const m = models[Number(b.dataset.i)];
      civSend(b, "/api/civitai/models/remove", { kind: m.kind, name: m.name }, () => "Removed: " + m.title);
    };
  });
}

function civSay(text) {
  const p = $("#civErr");
  p.textContent = text || "";
  p.hidden = !text;
}

async function civSend(button, url, body, done) {
  button.disabled = true;
  civSay("");
  try {
    const r = await api(url, { method: "POST", body: JSON.stringify(body) });
    civPaint(r.models);
    skToast(done(r), "ok");
    clearInstListCache();
    loadQuickGen();
    return true;
  } catch (e) {
    civSay(e.message);
    return false;
  } finally { button.disabled = false; }
}

if ($("#qgCivAdd")) {
  const box = $("#civModels"), close = () => box.classList.add("hidden");
  $("#qgCivAdd").onclick = async () => {
    civSay("");
    $("#civList").innerHTML = "";
    box.classList.remove("hidden");
    $("#civLink").focus();
    try { civPaint((await api("/api/civitai/models")).models); } catch (e) { civSay(e.message); }
  };
  $("#civForm").onsubmit = async (ev) => {
    ev.preventDefault();
    const link = $("#civLink").value.trim();
    if (!link || $("#civAdd").disabled) return;
    if (await civSend($("#civAdd"), "/api/civitai/models", { link },
      (r) => (r.old ? "Already in the list: " : "Added: ") + r.model.title)) $("#civLink").value = "";
  };
  $("#civClose").onclick = close;
  box.addEventListener("click", (ev) => { if (ev.target === box) close(); });
  box.addEventListener("keydown", (ev) => { if (ev.key === "Escape") close(); });
}

function qgBalanceOn() {
  // The box tabs decide now (the tick itself is hidden): "All boxes" = the
  // shared line, where either box takes the next job; a box tab = pinned to
  // that box. One box only = nothing to share.
  const el = $("#qgBalanced");
  return !!(el && !el.disabled && !_qgView);
}

/** Swap the Quick Conjure checkpoint list to matched-only entries. */
async function qgApplyBalanced() {
  const sel = $("#qgCkpt");
  if (!sel) return;
  if (!qgBalanceOn()) {
    loadQuickGen();                    // back to the box's own full list
    return;
  }
  try {
    const d = await loadMatchedModels(true);
    if (!qgBalanceOn()) return;         // you went to a box tab meanwhile: its list stays
    const entries = (d.types.checkpoints && d.types.checkpoints.matched) || [];
    _qgMatchedEntries = entries;
    const prev = sel.value;
    sel.innerHTML = entries.map((e) => {
      const names = Object.values(e.per_box);
      const differ = new Set(names.map((n) => n.split(String.fromCharCode(92)).join("/"))).size > 1;
      const local = e.per_box.local || e.key;
      const tag = e.by === "fuzzy" ? ` · guessed ${Math.round(e.score * 100)}%` : "";
      // A differing pair shows BOTH spellings right in the list, so a wrong
      // guess is visible before anything renders.
      const label = differ
        ? `${shortModel(local)} ⇄ ${shortModel(names.find((n) => n !== local) || "")}${tag}`
        : `${local}${tag}`;
      return `<option value="${local.replace(/"/g, "&quot;")}">${escapeHtml(label)}</option>`;
    }).join("") || `<option value="">— no model is on two boxes —</option>`;
    if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
    const hint = $("#qgCkptHint");
    if (hint) hint.textContent =
      `${entries.length} model(s) the boxes share`;
    qgRenderPairCard();
    // The LoRA picker too — skipping loadQuickGen() in balance mode left it
    // BLANK, which read as "0 matching loras". There are plenty; list them.
    if ($("#qgLoraPick")) {
      qgSyncLoraType();       // the checkpoint may have just changed
      await qgFillBalancedLoras(($("#qgLoraType") && $("#qgLoraType").value) || "");
    }
  } catch (e) {
    skToast("Could not load the matched list: " + e.message, "err");
  }
}

/* Load balance: ON unless you turned it off.
 *
 * Using every box you own is the sane default — the old default left one GPU
 * idle while the other worked through the whole batch, and you had to know
 * the tick existed to fix it. Only an explicit "0" in storage turns it off,
 * so a first run balances.
 *
 * With a single render box there is nothing to spread work across, so the
 * control is disabled and says why rather than sitting there implying a
 * choice that changes nothing. It re-enables by itself the moment a second
 * box appears. */
{
  const el = $("#qgBalanced");
  if (el) {
    try {
      // One-time reset (2026-08-31): balancing is meant to be on, and a
      // browser still holding an old "off" was hiding that. A deliberate
      // toggle after this point is remembered as usual.
      if (localStorage.getItem("pf_qg_balanced_default_v2") !== "1") {
        localStorage.setItem("pf_qg_balanced", "1");
        localStorage.setItem("pf_qg_balanced_default_v2", "1");
      }
      el.checked = localStorage.getItem("pf_qg_balanced") !== "0";
    } catch (_) { el.checked = true; }
    el.addEventListener("change", () => {
      try { localStorage.setItem("pf_qg_balanced", el.checked ? "1" : "0"); } catch (_) {}
      qgApplyBalanced();
    });
    syncBalanceAvailability();
  }
}

/** Grey the balance tick out when there is only one box that can render
 *  images. Called on load and whenever the instance list is refreshed. */
async function syncBalanceAvailability() {
  const el = $("#qgBalanced");
  if (!el) return;
  let boxes = [];
  try {
    boxes = ((await _instPayload()).instances || [])
      .filter((i) => i.enabled && (i.features || []).includes("images"));
  } catch (_) { return; }          // offline: leave the control alone
  const solo = boxes.length < 2;
  el.disabled = solo;
  // The Mountain's tick follows the same rule — one box, nothing to share.
  const gen = $("#genBalanced");
  if (gen) {
    gen.disabled = solo;
    const gl = gen.closest("label");
    if (gl) gl.classList.toggle("chk-disabled", solo);
  }
  const label = el.closest("label");
  if (label) {
    label.classList.toggle("chk-disabled", solo);
    label.title = solo
      ? `Only one render box (${boxes[0] ? boxes[0].name : "this machine"}) — ` +
        "nothing to balance across. Add a second box in Settings to use this."
      : "Split the batch across every render box that has the model — matched " +
        "by name, best guess. Each box is sent its own real file name at render time.";
  }
}

/* ── The pairing card ─────────────────────────────────────────────
 *
 * Under the model picker while balancing: which real file each box will be
 * sent for the SELECTED entry, box by box. This is the verification step —
 * if a guessed pair is wrong, the user fixes the name in settings and hits
 * Refresh, which reparses the matches from scratch.
 */
var _qgMatchedEntries = _qgMatchedEntries || [];

function shortModel(name) {
  const n = String(name).split(String.fromCharCode(92)).join("/");
  const base = n.slice(n.lastIndexOf("/") + 1).replace(/\.safetensors$/i, "");
  return base.length > 34 ? base.slice(0, 32) + "…" : base;
}

function qgRenderPairCard() {
  let card = $("#qgPairCard");
  if (!card) {
    const sel = $("#qgCkpt");
    if (!sel) return;
    card = document.createElement("div");
    card.id = "qgPairCard";
    card.className = "pair-card";
    sel.closest(".row").insertAdjacentElement("afterend", card);
    sel.addEventListener("change", qgRenderPairCard);
  }
  if (!qgBalanceOn() || !_qgMatchedEntries.length) {
    card.hidden = true;
    return;
  }
  const sel = $("#qgCkpt");
  const val = (sel && sel.value || "").split(String.fromCharCode(92)).join("/");
  const entry = _qgMatchedEntries.find((e) => {
    const names = Object.values(e.per_box).map((n) => n.split(String.fromCharCode(92)).join("/"));
    return e.key.split(String.fromCharCode(92)).join("/") === val || names.includes(val);
  });
  if (!entry) { card.hidden = true; return; }
  // No header. The card is the review itself: every box, and the file it
  // will be sent. The names only have to be the SAME MODEL, not the same
  // spelling — lemon pie vs blue berry pie is a wrong pair; the user fixes
  // the name in settings and presses Refresh to reparse.
  const boxNames = { local: "This PC" };
  const badge = entry.by === "fuzzy"
    ? ` <span class="pair-badge pair-guess">guessed ${Math.round(entry.score * 100)}%</span>`
    : "";
  card.hidden = false;
  const rows = Object.entries(entry.per_box);
  card.innerHTML =
    `<div class="pair-head">Review the names below — verify they are the same checkpoint.</div>` +
    rows.map(([box, name], i) => `
      <div class="pair-row">
        <span class="pair-box">${escapeHtml(boxNames[box] || box)}</span>
        <span class="pair-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>${i === 0 ? badge : ""}
      </div>`).join("");
}

/* Storyboard LoRAs: the same pick-then-weight chips The Mountain uses —
 * a LoRA without its weight does nothing, and the old Ctrl-click multi-select
 * had nowhere to put one. */
var _sbLoras = loadLoraPicks("pf_sb_loras"); // [{name, weight}]

function renderSbLoraPicks() {
  const box = $("#sbLoraPicks");
  if (!box) return;
  box.innerHTML = _sbLoras.map((l, i) => `<span class="vq-chip">🧩 ${escapeHtml(l.name)}
    <input type="text" inputmode="decimal" class="lora-w" data-i="${i}" value="${l.weight}"
           title="LoRA weight (usually -2 to 2)" />
    <button type="button" class="vq-x" data-i="${i}" title="remove">✖</button></span>`).join("");
  box.querySelectorAll(".lora-w").forEach((inp) => {
    wireLoraWeightInput(inp, (v) => {
      _sbLoras[parseInt(inp.dataset.i, 10)].weight = v;
      saveLoraPicks("pf_sb_loras", _sbLoras);
    });
  });
  box.querySelectorAll(".vq-x").forEach((b) => {
    b.onclick = () => { _sbLoras.splice(parseInt(b.dataset.i, 10), 1); renderSbLoraPicks(); };
  });
  saveLoraPicks("pf_sb_loras", _sbLoras);
}

{
  const sel = $("#sbLoraPick");
  if (sel) sel.onchange = () => {
    const v = sel.value;
    if (v && !_sbLoras.some((l) => l.name === v)) {
      _sbLoras.push({ name: v, weight: 1.0 });
      renderSbLoraPicks();
    }
    sel.value = "";
  };
}

renderQgLoraPicks();
if (typeof renderSbLoraPicks === "function") renderSbLoraPicks();
renderExtraLoraPicks();           // The Mountain's picks, restored from the last visit

// ── Mix pictures: several in, ONE out ──────────────────────────────────
// Its own endpoint (/api/merge/run) and its own engine graph, so the
// single-image Repair Bay edit path is untouched by any of this.
let _mixPicks = [];          // {name, path?, dataUrl?}
const MIX_MAX = 5;

function mixRender() {
  const strip = $("#mixStrip");
  const count = $("#mixCount");
  if (!strip) return;
  strip.innerHTML = _mixPicks.map((p, i) => `
    <div class="mix-slot${i === 0 ? " first" : ""}" title="${escapeHtml(p.name)}">
      <span class="mix-num">${i + 1}</span>
      <button type="button" class="mix-del" data-i="${i}" title="remove">x</button>
      <img src="${p.dataUrl || fileUrl({ path: p.path })}" alt="" />
    </div>`).join("");
  strip.querySelectorAll(".mix-del").forEach((b) => {
    b.onclick = () => { _mixPicks.splice(parseInt(b.dataset.i, 10), 1); mixRender(); };
  });
  if (count) {
    count.textContent = _mixPicks.length
      ? `${_mixPicks.length} picked${_mixPicks.length < 2 ? " — need at least 2" : ""}`
      : "nothing picked";
  }
}

if ($("#btnMixPick")) {
  $("#btnMixPick").onclick = () => $("#mixFileInput").click();
  $("#mixFileInput").onchange = async (ev) => {
    for (const f of [...ev.target.files].slice(0, MIX_MAX - _mixPicks.length)) {
      const dataUrl = await new Promise((res) => {
        const r = new FileReader(); r.onload = () => res(r.result); r.readAsDataURL(f);
      });
      _mixPicks.push({ name: f.name, file: f, dataUrl });
    }
    ev.target.value = "";
    mixRender();
  };
}
if ($("#btnMixFromGallery")) {
  $("#btnMixFromGallery").onclick = () => {
    const items = galleryItems.filter((i) => selected.has(i.rel_path));
    if (!items.length) { alert("Select pictures in the Gallery tab first"); return; }
    for (const it of items.slice(0, MIX_MAX - _mixPicks.length)) {
      _mixPicks.push({ name: it.display_name || it.filename, path: it.path });
    }
    mixRender();
  };
}
if ($("#btnMixClear")) {
  $("#btnMixClear").onclick = () => { _mixPicks = []; mixRender(); };
}

if ($("#btnMixRun")) {
  $("#btnMixRun").onclick = async () => {
    const instruction = ($("#mixInstruction") && $("#mixInstruction").value || "").trim();
    if (_mixPicks.length < 2) { alert("Pick at least 2 pictures"); return; }
    if (!instruction) { alert("Say what to build from them"); return; }
    const btn = $("#btnMixRun");
    const st = $("#mixStatus");
    btn.disabled = true;
    if (st) st.textContent = "uploading…";
    try {
      // Anything chosen from disk has to land somewhere the engine can read.
      const paths = [];
      for (const p of _mixPicks) {
        if (p.path) { paths.push(p.path); continue; }
        // The endpoint takes a "files" list and answers with {items:[{path}]}
        const fd = new FormData();
        fd.append("files", p.file);
        const up = await fetch("/api/edit/upload", { method: "POST", body: fd });
        if (!up.ok) throw new Error(`upload failed: ${p.name}`);
        const j = await up.json();
        const got = (j.items || [])[0];
        if (!got || !got.path) throw new Error(`upload gave no path: ${p.name}`);
        paths.push(got.path);
      }
      const r = await api("/api/merge/run", {
        method: "POST",
        body: JSON.stringify({
          paths,
          instruction,
          qty: parseInt(($("#mixQty") && $("#mixQty").value) || "1", 10),
        }),
      });
      if (st) st.textContent = `queued (${r.job_id}) — ${paths.length} in, 1 out`;
      skToast("Mix queued — watch the Lab queue", "ok");
      growPollQueue();
    } catch (e) {
      if (st) st.textContent = "";
      skToast("Mix failed: " + e.message, "bad");
    } finally {
      btn.disabled = false;
    }
  };
}

// ── Checkpoint lists open DOWNWARD ─────────────────────────────────────
// A native <select> list opens on whichever side of the box has more room.
// A checkpoint box sitting low on the screen therefore opened UP. Before it
// opens, scroll the box high enough that the room below is the bigger side,
// then open the list by hand.
document.addEventListener("mousedown", (ev) => {
  const sel = ev.target && ev.target.closest
    ? ev.target.closest("#ckptSelect, #qgCkpt, #faceRedrawCheckpoint, #rbCkpt, #sbCkpt") : null;
  if (!sel || sel.tagName !== "SELECT" || sel.disabled || ev.button !== 0) return;
  if (typeof sel.showPicker !== "function") return;
  const r = sel.getBoundingClientRect();
  const room = document.documentElement.scrollHeight - window.innerHeight - window.scrollY;
  if (r.top < window.innerHeight * 0.4 || room < 40) return;   // already high, or page cannot move
  ev.preventDefault();
  const want = Math.min(room, r.top - 150);                    // leave the sticky headers visible
  window.scrollBy({ top: want, left: 0, behavior: "instant" });
  sel.focus({ preventScroll: true });
  try { sel.showPicker(); } catch (_) {}
}, true);

/* ── Upload LoRAs from this computer ─────────────────────────────────────
 *
 * Three steps, all shown on screen with a live clock, so it is never a silent wait:
 *   1  Asking the Forge to get ready        (start)
 *   2  Sending, in 8 MB pieces              (PUT /api/loras/upload/<id>?offset=N — resumes after a dropped link)
 *   3  Checking and filing the file         (the Forge does this in the background; we watch its progress)
 * Uploads also appear under "Active rituals" (read from the server), so you can watch from any page or device.
 */
(function loraUpload() {
  const box = document.getElementById("loraUpBox");
  if (!box) return;
  const $ = (s) => box.querySelector(s);
  const rows = [];
  let running = false;
  let ticker = null;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const fmt = (n) => (n >= 1073741824 ? (n / 1073741824).toFixed(2) + " GB" : (n / 1048576).toFixed(n < 10485760 ? 2 : 1) + " MB");
  const secs = (ms) => { const s = Math.max(0, Math.round(ms / 1000)); return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`; };
  const famLabel = {
    illustrious: "Illustrious / SDXL / Pony", anima: "Anima", krea2: "Krea 2", flux: "Flux",
    ltx: "LTX video", other: "Other / not sure",
  };
  const ACTIVE = ["starting", "sending", "finishing"];
  const isActive = (r) => ACTIVE.includes(r.state);

  /** What this row says right now: which step of 3, the words, how far along (null = unknown: show a moving bar). */
  function describe(r) {
    const now = Date.now();
    if (r.state === "starting") {
      return { step: 1, text: "Asking the Forge to get ready…", frac: null, since: r.stageT };
    }
    if (r.state === "sending") {
      const pct = r.size ? Math.min(100, Math.floor((100 * r.sent) / r.size)) : 0;
      const dt = (now - r.sendT0) / 1000;
      const speed = dt > 1 && r.sent > r.sent0 ? (r.sent - r.sent0) / dt : 0;
      const left = speed > 0 ? ` · about ${secs(((r.size - r.sent) / speed) * 1000)} left` : "";
      const piece = r.pieces ? ` · piece ${Math.min(r.pieceNo, r.pieces)} of ${r.pieces}` : "";
      return {
        step: 2,
        text: `Sending ${pct}% — ${fmt(r.sent)} of ${fmt(r.size)}${speed ? ` · ${fmt(speed)}/s` : ""}${left}${piece}`,
        frac: r.size ? r.sent / r.size : 0, since: r.stageT, byteProgress: true,
      };
    }
    if (r.state === "finishing") {
      const label = r.stageLabel || "Checking the file";
      const hashing = r.stage === "hashing" && r.total;
      return {
        step: 3,
        text: `${label}…` + (hashing ? ` ${fmt(r.done)} of ${fmt(r.total)}` : ""),
        frac: hashing ? r.done / r.total : null, since: r.stageT,
      };
    }
    return null;
  }

  function render() {
    const host = $("#luRows");
    host.innerHTML = rows.map((r, i) => {
      const canEdit = r.state === "ready" || r.state === "failed";
      const d = describe(r);
      const bad = r.state === "failed";
      const done = r.state === "done";
      let live = "";
      if (d) {
        const stuck = Date.now() - d.since > 12000 && !d.byteProgress;
        live = `<div class="lu-step"><b>Step ${d.step} of 3</b> · ${escapeHtml(d.text)}
            <span class="hint"> · ${secs(Date.now() - r.t0)} so far</span></div>
          <div class="lu-bar ${d.frac === null ? "indet" : ""}"><i style="width:${d.frac === null ? 40 : Math.round(d.frac * 100)}%"></i></div>
          ${stuck ? `<div class="hint">Still waiting. The Forge answers slowly while it renders. Nothing is wrong; keep this page open.</div>` : ""}`;
      }
      return `<div class="lu-row ${bad ? "bad" : ""} ${done ? "ok" : ""} ${d ? "live" : ""}" data-i="${i}">
        <div class="lu-top"><strong>${escapeHtml(r.file.name)}</strong>
          <span class="hint">${fmt(r.file.size)}</span>
          ${canEdit ? `<button type="button" class="lu-x" data-act="drop" title="Take it off the list">✕</button>` : ""}
        </div>
        ${canEdit ? `<input class="lu-trig" data-act="trig" placeholder="trigger words (optional), e.g. mystyle, painterly" value="${escapeHtml(r.triggers)}" />` : ""}
        ${live}
        <div class="lu-msg ${bad ? "err" : ""}">${r.html || escapeHtml(r.msg || "")}</div>
      </div>`;
    }).join("");

    const act = rows.filter(isActive);
    const n = rows.filter((r) => r.state !== "done" || running).length;
    const banner = $("#luStatus");
    if (act.length) {
      const r = act[0], d = describe(r);
      const idx = rows.indexOf(r) + 1;
      banner.className = "lu-status on";
      banner.innerHTML = `⬆ Uploading ${idx} of ${rows.length}: <b>${escapeHtml(r.file.name)}</b> — step ${d.step} of 3 · ${escapeHtml(d.text)}`;
    } else if (rows.length && rows.every((r) => r.state === "done")) {
      banner.className = "lu-status ok";
      banner.textContent = `✔ ${rows.length === 1 ? "Uploaded." : "All " + rows.length + " uploaded."}`;
    } else {
      banner.className = "lu-status";
      banner.textContent = "";
    }
    $("#luGo").disabled = running || !rows.some((r) => r.state === "ready" || r.state === "failed");
    $("#luGo").textContent = running ? "Uploading…" : "Upload";
  }

  function startTicker() {
    if (ticker) return;
    let n = 0;
    ticker = setInterval(() => {
      render();                                                      // keeps the clocks moving, even with no new data
      if (++n % 2 === 0 && typeof refreshDlJobs === "function") { try { refreshDlJobs(); } catch (_) { /* optional */ } }
    }, 1000);
  }
  function stopTicker() { if (ticker) { clearInterval(ticker); ticker = null; } }

  function addFiles(list) {
    for (const f of list) {
      if (!/\.safetensors$/i.test(f.name)) {
        skToast(`${f.name}: only .safetensors files are accepted (older .pt / .ckpt files can run code)`, "err");
        continue;
      }
      if (rows.some((r) => r.file.name === f.name && r.file.size === f.size && r.state !== "done")) continue;
      rows.push({ file: f, size: f.size, state: "ready", sent: 0, sent0: 0, msg: "", html: "", triggers: "", pieces: 0, pieceNo: 0 });
    }
    render();
  }

  function putPiece(id, off, blob, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("PUT", `/api/loras/upload/${id}?offset=${off}`);
      x.upload.onprogress = (e) => onProgress(e.loaded);
      x.onload = () => {
        let j = {};
        try { j = JSON.parse(x.responseText); } catch (_) { /* not JSON */ }
        if (x.status === 200) resolve(j); else reject({ status: x.status, j });
      };
      x.onerror = () => reject({ status: 0, j: {} });
      x.ontimeout = () => reject({ status: 0, j: {} });
      x.timeout = 10 * 60 * 1000;
      x.send(blob);
    });
  }

  function setStage(r, state) { r.state = state; r.stageT = Date.now(); }

  async function uploadOne(r) {
    const fam = $("#luFamily").value;
    const over = $("#luOverwrite").checked;
    r.t0 = Date.now(); r.sent = 0; r.msg = ""; r.html = "";
    setStage(r, "starting"); render();
    $("#luRows").children[rows.indexOf(r)]?.scrollIntoView({ block: "nearest", behavior: "smooth" });

    const s = await api("/api/loras/upload/start", {
      method: "POST",
      body: JSON.stringify({ name: r.file.name, size: r.file.size, family: fam, overwrite: over, triggers: r.triggers }),
    });
    const size = r.file.size;
    const piece = s.chunk || 8 * 1024 * 1024;
    let off = s.received || 0;
    r.pieces = Math.max(1, Math.ceil(size / piece));
    r.sent = off; r.sent0 = off; r.sendT0 = Date.now(); r.pieceNo = Math.floor(off / piece) + 1;
    setStage(r, "sending"); render();

    let tries = 0;                       // bad answers IN A ROW: only a good piece resets it
    while (off < size) {
      const blob = r.file.slice(off, Math.min(off + piece, size));
      r.pieceNo = Math.floor(off / piece) + 1;
      for (;;) {
        try {
          const base = off;
          const j = await putPiece(s.id, base, blob, (loaded) => { r.sent = base + loaded; render(); });
          off = j.received;
          tries = 0;
          break;
        } catch (e) {
          if (e.status === 409 && e.j && typeof e.j.received === "number") { off = e.j.received; break; }   // resync
          if (e.status === 413 || e.status === 507 || e.status === 404) throw new Error((e.j && e.j.detail) || "The upload was refused.");
          tries++;
          if (tries >= 6) throw new Error((e.j && e.j.detail) || "The connection keeps failing. Press Upload to carry on later.");
          r.msg = `Connection problem, trying again (${tries} of 6)…`; render();
          await sleep(Math.min(2000 * tries, 15000));
          try { const st = await api(`/api/loras/upload/${s.id}`); off = st.received; break; } catch (_) { /* server not back yet */ }
        }
      }
      r.sent = off; r.msg = "";
      render();
    }

    // step 3: the Forge checks and files it in the background; we watch
    setStage(r, "finishing"); r.stage = "checking"; r.stageLabel = "Checking the file"; r.done = 0; r.total = size; render();
    const fin = await api(`/api/loras/upload/${s.id}/finish`, { method: "POST", body: "{}" });
    let lastStage = "", misses = 0;
    // A Forge that has not been restarted yet does the whole check inside this one request and answers with the result.
    if (fin && fin.ok && !fin.started) r.result = fin;
    while (!r.result) {
      let st;
      try { st = await api(`/api/loras/upload/${s.id}`); misses = 0; }
      catch (e) {
        if (++misses > 120) throw new Error("Lost contact with the Forge while it was checking the file. Press Upload to try again.");
        await sleep(1500); continue;
      }
      if (st.stage && st.stage !== lastStage) { lastStage = st.stage; r.stageT = Date.now(); }
      r.stage = st.stage; r.stageLabel = st.stage_label; r.done = st.done || 0; r.total = st.total || size;
      render();
      if (st.error) throw new Error(st.error.detail || "The Forge refused the file.");
      if (st.result) { r.result = st.result; break; }
      if (st.received !== undefined && !st.stage) {           // the Forge restarted and forgot it was checking: ask again
        await api(`/api/loras/upload/${s.id}/finish`, { method: "POST", body: "{}" });
      }
      await sleep(900);
    }

    const out = r.result;
    r.state = "done"; r.sent = size;
    if (out.duplicate) {
      r.html = `✔ ${escapeHtml(out.message)}`;
    } else {
      const d = out.detected || {};
      const sure = d.confidence === "high" ? "the file says so" : d.confidence === "medium" ? "judged from its layers" : d.confidence === "low" ? "guessed from its name" : "";
      r.html = `✔ Saved as <code>${escapeHtml(out.rel)}</code> · ${out.family ? escapeHtml(famLabel[out.family] || out.family) : "family unknown"}` +
        (sure && out.family ? ` <span class="hint">(${sure})</span>` : "") +
        `<div class="hint">Took ${secs(Date.now() - r.t0)}. The model lists are refreshing in the background.</div>` +
        (d.trigger_hints && d.trigger_hints.length && !r.triggers ? `<div class="hint">Its training tags (maybe trigger words): ${d.trigger_hints.map(escapeHtml).join(", ")}</div>` : "") +
        (out.warnings || []).map((w) => `<div class="err">⚠ ${escapeHtml(w)}</div>`).join("");
    }
    skToast(out.duplicate ? "You already had that LoRA." : `Uploaded ${out.name}`, "ok");
    render();
  }

  async function runAll() {
    if (running) return;
    running = true; startTicker(); render();
    for (const r of rows) {
      if (r.state !== "ready" && r.state !== "failed") continue;
      try { await uploadOne(r); }
      catch (e) {
        r.state = "failed"; r.html = ""; r.msg = e.message || String(e); render();
        skToast(`${r.file.name}: ${r.msg}`, "err");
      }
    }
    running = false; stopTicker(); render();
    if (typeof refreshDlJobs === "function") { try { refreshDlJobs(); } catch (_) { /* optional */ } }
    if (rows.some((r) => r.state === "done")) {
      try { if (typeof clearInstListCache === "function") clearInstListCache(); } catch (_) { /* optional */ }
      libLoad();
    }
  }

  // ── the list of what is already there ──
  let lib = [];
  async function libLoad() {
    try {
      const d = await api("/api/loras/library");
      lib = d.items || [];
      $("#luLibCount").textContent = `· ${d.count} files`;
      libPaint();
    } catch (e) {
      $("#luLib").innerHTML = `<div class="err">${escapeHtml(e.message)}</div>`;
    }
  }
  function libPaint() {
    const q = ($("#luLibQ").value || "").toLowerCase().split(/\s+/).filter(Boolean);
    const shown = lib.filter((i) => q.every((t) => i.rel.toLowerCase().includes(t))).slice(0, 80);
    const opts = (cur) => `<option value="">— not set —</option>` +
      Object.entries(famLabel).map(([k, v]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${escapeHtml(v)}</option>`).join("");
    $("#luLib").innerHTML = shown.map((i) => `<div class="lu-lib" data-rel="${escapeHtml(i.rel)}">
        <span class="lu-name" title="${escapeHtml(i.rel)}">${escapeHtml(i.rel)}</span>
        <span class="hint">${fmt(i.size)}</span>
        <select data-act="fam">${opts(i.family)}</select>
        <button type="button" data-act="rm">Remove</button></div>`).join("") +
      (lib.length > shown.length ? `<div class="hint">…showing ${shown.length} of ${lib.length}. Search to narrow it.</div>` : "");
  }

  $("#luFile").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
  $("#luGo").onclick = runAll;
  $("#luClear").onclick = () => { for (let i = rows.length - 1; i >= 0; i--) if (!isActive(rows[i])) rows.splice(i, 1); render(); };
  const drop = $("#luDrop");
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));
  // clicking anywhere in the box (not just the label) opens the picker too
  drop.addEventListener("click", (e) => { if (!e.target.closest("label, input")) $("#luFile").click(); });
  $("#luRows").addEventListener("click", (e) => {
    const b = e.target.closest("[data-act=drop]");
    if (b) { rows.splice(parseInt(b.closest(".lu-row").dataset.i, 10), 1); render(); }
  });
  $("#luRows").addEventListener("input", (e) => {
    if (e.target.dataset.act === "trig") rows[parseInt(e.target.closest(".lu-row").dataset.i, 10)].triggers = e.target.value;
  });
  $("#luLibRefresh").onclick = libLoad;
  $("#luLibQ").oninput = libPaint;
  $("#luLibWrap").addEventListener("toggle", (e) => { if (e.target.open && !lib.length) libLoad(); });
  $("#luLib").addEventListener("change", async (e) => {
    if (e.target.dataset.act !== "fam" || !e.target.value) return;
    const rel = e.target.closest(".lu-lib").dataset.rel;
    try {
      await api("/api/loras/library/family", { method: "POST", body: JSON.stringify({ rel, family: e.target.value }) });
      try { if (typeof clearInstListCache === "function") clearInstListCache(); } catch (_) { /* optional */ }
      skToast("Family saved", "ok");
    } catch (err) { skToast(err.message, "err"); }
  });
  $("#luLib").addEventListener("click", async (e) => {
    if (e.target.dataset.act !== "rm") return;
    const rel = e.target.closest(".lu-lib").dataset.rel;
    if (!confirm(`Remove ${rel}?\n\nIt is moved to the _removed folder on the models drive, not erased.`)) return;
    try {
      await api("/api/loras/library/remove", { method: "POST", body: JSON.stringify({ rel }) });
      try { if (typeof clearInstListCache === "function") clearInstListCache(); } catch (_) { /* optional */ }
      skToast("Moved to _removed", "ok");
      libLoad();
    } catch (err) { skToast(err.message, "err"); }
  });
  window.addEventListener("beforeunload", (e) => { if (running) { e.preventDefault(); e.returnValue = ""; } });
  render();
})();

/* ── 🖼 Img2Img tab ───────────────────────────────────────────────────────
 * Quick Conjure that starts from a picture. Each start picture becomes its
 * own /api/quickgen call with init_image + denoise, so every picture is its
 * own row(s) in the queue. Lists (models, sizes, folders) come from the same
 * sources Quick Conjure uses, on the box Quick Conjure has open. No face
 * repaint, no import, no transmute: they do not fit a picture you chose.
 */
let _i2iPicks = [];      // [{path, rel_path, display_name, w, h}]
let _i2iLoras = [];      // [{name, weight}]
let _i2iLastIds = [];
const _I2I_KEY = "pf_i2i";
const _I2I_FIELDS = ["i2iCount", "i2iDenoise", "i2iWidth", "i2iHeight", "i2iSteps", "i2iCfg",
  "i2iSeed", "i2iCharacter", "i2iPositive", "i2iNegative", "i2iCkpt", "i2iKeepShape"];

function i2iSave() {
  try {
    const f = {};
    _I2I_FIELDS.forEach((id) => {
      const el = $("#" + id);
      if (el) f[id] = el.type === "checkbox" ? el.checked : el.value;
    });
    localStorage.setItem(_I2I_KEY, JSON.stringify({ f, picks: _i2iPicks, loras: _i2iLoras }));
  } catch (_) {}
}
function i2iRestore() {
  try {
    const d = JSON.parse(localStorage.getItem(_I2I_KEY) || "{}");
    _i2iPicks = Array.isArray(d.picks) ? d.picks : [];
    _i2iLoras = Array.isArray(d.loras) ? d.loras : [];
    return d.f || {};
  } catch (_) { return {}; }
}
const _i2iSavedFields = i2iRestore();
(function i2iApplySaved() {
  Object.entries(_i2iSavedFields).forEach(([id, v]) => {
    const el = $("#" + id);
    if (!el || id === "i2iCkpt") return;
    if (el.type === "checkbox") el.checked = !!v; else el.value = v;
  });
})();

function i2iStatus(t) { const s = $("#i2iStatus"); if (s) s.textContent = t || ""; }

function i2iBoxName() {
  const id = instanceForTab("quickgen");
  let names = {};
  try { names = _vqLanes || {}; } catch (_) {}
  return id ? (names[id] || id) : "the default box";
}

function i2iProfile() {
  const ck = $("#i2iCkpt") ? $("#i2iCkpt").value : "";
  return (window.__archByName || {})[ck] || inferProfileFromModel(ck) || currentImageProfile();
}

function i2iRenderPicks() {
  const box = $("#i2iThumbs");
  if (box) {
    box.innerHTML = _i2iPicks.map((p, i) => `<span style="position:relative;display:inline-block">
        <img src="${fileUrl(p)}" title="${escapeHtml(p.display_name || p.path)}${p.w ? ` — ${p.w}x${p.h}` : ""}"
             style="height:110px;border-radius:6px;display:block" />
        <button type="button" class="vq-x" data-i="${i}" title="remove" style="position:absolute;top:2px;right:2px">✖</button>
      </span>`).join("");
    box.querySelectorAll(".vq-x").forEach((b) => {
      b.onclick = () => { _i2iPicks.splice(parseInt(b.dataset.i, 10), 1); i2iRenderPicks(); };
    });
  }
  const h = $("#i2iPickedHint");
  if (h) h.textContent = _i2iPicks.length ? `${_i2iPicks.length} picked` : "none picked";
  i2iSave();
}

/** Read each picture's real size (needed for "keep each picture's shape"). */
function i2iMeasure(p) {
  return new Promise((res) => {
    if (p.w && p.h) { res(p); return; }
    const im = new Image();
    im.onload = () => { p.w = im.naturalWidth; p.h = im.naturalHeight; res(p); };
    im.onerror = () => res(p);
    im.src = fileUrl(p);
  });
}

async function i2iAddPicks(items) {
  for (const it of items) {
    if (!it || !it.path || _i2iPicks.some((x) => x.path === it.path)) continue;
    _i2iPicks.push({ path: it.path, rel_path: it.rel_path, display_name: it.display_name || it.filename || "" });
  }
  await Promise.all(_i2iPicks.map(i2iMeasure));
  i2iRenderPicks();
}

async function i2iUpload(files) {
  files = [...(files || [])].filter((f) => /^image\//.test(f.type) || /\.(png|jpe?g|webp|bmp|tiff?)$/i.test(f.name));
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f, f.name));
  i2iStatus(`Uploading ${files.length} picture(s)…`);
  try {
    const r = await fetch("/api/edit/upload", { method: "POST", body: fd });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || r.statusText);
    await i2iAddPicks(data.items || []);
    i2iStatus(`Uploaded ${data.count} picture(s)`);
  } catch (e) {
    i2iStatus("Upload failed: " + e.message);
    skToast("Upload failed: " + e.message, "bad");
  }
}

/** Size for one picture: its own shape at the area of Width x Height. */
function i2iSizeFor(p) {
  const W = parseInt($("#i2iWidth").value, 10) || 832;
  const H = parseInt($("#i2iHeight").value, 10) || 1216;
  if (!($("#i2iKeepShape") && $("#i2iKeepShape").checked) || !p.w || !p.h) return [W, H];
  const area = W * H, r = p.w / p.h;
  const snap = (v) => Math.max(256, Math.min(4096, Math.round(v / 64) * 64));
  return [snap(Math.sqrt(area * r)), snap(Math.sqrt(area / r))];
}

function i2iRenderLoras() {
  const box = $("#i2iLoraPicks");
  if (!box) return;
  box.innerHTML = _i2iLoras.map((l, i) => `<span class="vq-chip">🧩 ${escapeHtml(l.name)}
      <input type="text" inputmode="decimal" class="lora-w" data-i="${i}" value="${l.weight}" title="LoRA weight (usually -2 to 2)" />
      <button type="button" class="vq-x" data-i="${i}" title="remove">✖</button></span>`).join("");
  box.querySelectorAll(".lora-w").forEach((inp) => {
    wireLoraWeightInput(inp, (v) => { _i2iLoras[parseInt(inp.dataset.i, 10)].weight = v; i2iSave(); });
  });
  box.querySelectorAll(".vq-x").forEach((b) => {
    b.onclick = () => { _i2iLoras.splice(parseInt(b.dataset.i, 10), 1); i2iRenderLoras(); };
  });
  i2iSave();
}

async function i2iLoadLoras() {
  const dl = $("#i2iLoraList");
  if (!dl) return;
  try {
    const r = await api("/api/loras/local?profile=" + encodeURIComponent(i2iProfile() || "all") + instQS("quickgen"));
    const items = (r.compatible && r.compatible.length ? r.compatible : r.loras) || [];
    dl.innerHTML = items.map((l) => `<option value="${escapeHtml(l.name || l.filename || l)}"></option>`).join("");
  } catch (_) {}
}

/** Fill the lists from Quick Conjure's own loaders (same box, same data). */
async function i2iOpen() {
  const bn = $("#i2iBox");
  if (bn) bn.textContent = i2iBoxName();
  try { await loadQuickGen(); } catch (_) {}
  const src = $("#qgCkpt"), dst = $("#i2iCkpt");
  if (src && dst) {
    const prev = dst.value || _i2iSavedFields.i2iCkpt || src.value;
    dst.innerHTML = src.innerHTML;
    if ([...dst.options].some((o) => o.value === prev)) dst.value = prev;
  }
  const rs = $("#qgResPreset"), rd = $("#i2iResPreset");
  if (rs && rd && rd.dataset.filled !== "1" && rs.options.length) {
    rd.innerHTML = rs.innerHTML;
    rd.dataset.filled = "1";
  }
  try { if (typeof loadCharacterFolders === "function") await loadCharacterFolders(); } catch (_) {}
  const cl = $("#i2iCharacterList");
  if (cl) {
    let names = [];
    try { names = _qgCharacterNames || []; } catch (_) {}
    cl.innerHTML = names.map((n) => `<option value="${escapeHtml(n)}"></option>`).join("");
  }
  await i2iLoadLoras();
  await Promise.all(_i2iPicks.map(i2iMeasure));
  i2iRenderPicks();
  i2iRenderLoras();
}

if ($("#tab-img2img")) {
  $("#btnI2iUpload").onclick = () => $("#i2iFileInput").click();
  $("#i2iFileInput").onchange = async (ev) => { await i2iUpload(ev.target.files); ev.target.value = ""; };
  $("#btnI2iClear").onclick = () => { _i2iPicks = []; i2iRenderPicks(); };
  $("#btnI2iFromGallery").onclick = async () => {
    let items = [];
    try {
      if (selected && selected.size && galleryItems) {
        items = [...selected].map((rel) => galleryItems.find((x) => x.rel_path === rel)).filter(Boolean);
      }
    } catch (_) {}
    try { if (!items.length) items = (detailSelection || []).slice(); } catch (_) {}
    items = items.filter((x) => !/\.(mp4|webm)$/i.test(x.path || "") && !/_anim\.webp$/i.test(x.path || ""));
    if (!items.length) { skToast("Tick some pictures in the Gallery first."); return; }
    await i2iAddPicks(items);
    skToast(`Added ${items.length} picture(s)`, "ok");
  };
  const drop = $("#i2iDrop");
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.style.outline = "2px dashed #e5a24b"; });
  drop.addEventListener("dragleave", () => { drop.style.outline = ""; });
  drop.addEventListener("drop", (e) => {
    e.preventDefault(); drop.style.outline = "";
    i2iUpload(e.dataTransfer && e.dataTransfer.files);
  });
  $("#btnI2iRefresh").onclick = () => { try { clearInstListCache(); } catch (_) {} i2iOpen(); };
  $("#i2iCkpt").onchange = () => {
    applyCfgForProfile(i2iProfile(), "#i2iCfg");
    i2iLoadLoras();
    i2iSave();
  };
  $("#i2iResPreset").onchange = () => {
    const m = String($("#i2iResPreset").value || "").match(/^(\d+)x(\d+)$/);
    if (m) { $("#i2iWidth").value = m[1]; $("#i2iHeight").value = m[2]; i2iSave(); }
  };
  _I2I_FIELDS.forEach((id) => { const el = $("#" + id); if (el) el.addEventListener("change", i2iSave); });
  const lp = $("#i2iLoraPick");
  const commitLora = () => {
    const v = (lp.value || "").trim();
    if (!v) return;
    const known = [...$("#i2iLoraList").options].some((o) => o.value === v);
    if (known && !_i2iLoras.some((l) => l.name === v)) { _i2iLoras.push({ name: v, weight: 1.0 }); i2iRenderLoras(); }
    if (known) lp.value = "";
  };
  lp.addEventListener("input", (ev) => { if (!ev.inputType || ev.inputType === "insertReplacementText") commitLora(); });
  lp.addEventListener("change", commitLora);

  $("#btnI2iGo").onclick = async () => {
    const pos = ($("#i2iPositive").value || "").trim();
    if (!_i2iPicks.length) { skToast("Pick a start picture first."); return; }
    if (!pos) { skToast("Enter a positive prompt."); return; }
    const ck = $("#i2iCkpt").value;
    const prof = i2iProfile();
    const inst = instanceForTab("quickgen");
    if (!(await confirmEngineSwitch(prof, inst))) return;
    await hermesGate();
    const seedRaw = ($("#i2iSeed").value || "").trim();
    const btn = $("#btnI2iGo");
    btn.disabled = true;
    const ids = [];
    let fails = 0;
    try {
      await Promise.all(_i2iPicks.map(i2iMeasure));
      for (let i = 0; i < _i2iPicks.length; i++) {
        const p = _i2iPicks[i];
        const [w, h] = i2iSizeFor(p);
        i2iStatus(`Queueing picture ${i + 1} of ${_i2iPicks.length}…`);
        const body = {
          instance: inst,
          face_redraw: false,
          positive: pos,
          negative: ($("#i2iNegative").value || "").trim(),
          checkpoint: ck || null,
          image_profile: (window.__archByName || {})[ck] || null,
          cfg: parseFloat($("#i2iCfg").value) || null,
          steps: parseInt($("#i2iSteps").value, 10) || null,
          width: w,
          height: h,
          character_name: ($("#i2iCharacter").value || "").trim(),
          count: parseInt($("#i2iCount").value, 10) || 1,
          lora_names: _i2iLoras.map((l) => `${l.name}::${l.weight}`),
          seed: (seedRaw === "" || seedRaw === "-1") ? null : parseInt(seedRaw, 10),
          init_image: p.path,
          denoise: parseFloat($("#i2iDenoise").value) || 0.6,
        };
        try {
          const r = await api("/api/quickgen", { method: "POST", body: JSON.stringify(body) });
          (r.job_ids || (r.job_id ? [r.job_id] : [])).forEach((x) => ids.push(x));
        } catch (e) {
          fails++;
          skToast(`Picture ${i + 1} failed: ${e.message}`, "bad");
        }
      }
      _i2iLastIds = ids;
      i2iStatus(`Queued ${ids.length} job(s)` + (fails ? ` — ${fails} picture(s) failed` : ""));
      if (ids.length) { skToast(`Queued ${ids.length} Img2Img job(s)`, "ok"); startGenPoll(); }
    } finally {
      btn.disabled = false;
    }
  };
  $("#btnI2iCancel").onclick = async () => {
    if (!_i2iLastIds.length) { skToast("Nothing from this tab to cancel."); return; }
    let n = 0;
    for (const id of _i2iLastIds) {
      try { await api(`/api/video/queue/${id}/remove`, { method: "POST" }); n++; } catch (_) {}
    }
    i2iStatus(`Took ${n} job(s) out of the line`);
    skToast(`Cancelled ${n} Img2Img job(s)`, "ok");
    _i2iLastIds = [];
  };
}


/* ── Vault > Forge API keys ──────────────────────────────────────────── */
async function loadForgeKeys() {
  const box = $("#fkList");
  if (!box) return;
  try {
    const r = await api("/api/keys?t=" + Date.now());
    const keys = (r.keys || []).slice().sort((a, b) => (b.created || 0) - (a.created || 0));
    const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "never");
    box.innerHTML = keys.length
      ? `<table class="fk-table" style="width:100%;border-collapse:collapse">
          <tr><th align="left">Name</th><th align="left">Key</th><th align="left">Made</th><th align="left">Last used</th><th></th></tr>
          ${keys.map((k) => `<tr style="${k.revoked ? "opacity:.45" : ""}">
            <td>${escapeHtml(k.name || "")}</td>
            <td><code>${escapeHtml(k.hint || "")}</code></td>
            <td>${when(k.created)}</td>
            <td>${when(k.last_used)}</td>
            <td>${k.revoked ? "revoked" : `<button type="button" class="fk-revoke" data-id="${escapeHtml(k.id)}">Revoke</button>`}</td>
          </tr>`).join("")}
        </table>`
      : `<p class="hint">No keys yet.</p>`;
    box.querySelectorAll(".fk-revoke").forEach((b) => {
      b.onclick = async () => {
        if (!(await skCancelGuard("Revoke this key? Programs using it stop working at once.", "🔑 Revoke key?"))) return;
        try {
          await api(`/api/keys/${encodeURIComponent(b.dataset.id)}/revoke`, { method: "POST" });
          skToast("Key revoked", "ok");
          loadForgeKeys();
        } catch (e) { skToast("Revoke failed: " + e.message, "bad"); }
      };
    });
  } catch (e) {
    box.innerHTML = `<p class="hint">${/404|not found/i.test(e.message) ? "API keys need a Forge restart to switch on." : "Could not load keys: " + escapeHtml(e.message)}</p>`;
  }
}
if ($("#btnFkMake")) {
  $("#btnFkMake").onclick = async () => {
    const b = $("#btnFkMake");
    b.disabled = true;
    try {
      const r = await api("/api/keys", { method: "POST", body: JSON.stringify({ name: ($("#fkName").value || "").trim() }) });
      $("#fkNewKey").value = r.key || "";
      $("#fkNew").style.display = "";
      $("#fkName").value = "";
      loadForgeKeys();
    } catch (e) { skToast("Could not make a key: " + e.message, "bad"); }
    finally { b.disabled = false; }
  };
  $("#btnFkCopy").onclick = async () => {
    const v = $("#fkNewKey").value;
    try { await navigator.clipboard.writeText(v); skToast("Key copied", "ok"); }
    catch (_) { $("#fkNewKey").select(); document.execCommand("copy"); skToast("Key copied", "ok"); }
  };
  $("#btnFkHide").onclick = () => { $("#fkNewKey").value = ""; $("#fkNew").style.display = "none"; };
}

/* ── Optional features (The Vault > Features) ──────────────────────────────
 * The AI writer, upscaler, face finder, picture editing and video each need
 * parts that a new install does not have. What is not installed is hidden
 * (its tab, its sections, its buttons); the owner installs it in The Vault >
 * Features, which really downloads the files and adds the ComfyUI nodes. */
const FEATURE_TABS = {
  vision: ["writer"], storyboard: ["writer"], ltx: ["video"], t2v: ["video"],
  grow: ["upscale", "edit"], detail: ["faces", "edit", "upscale"],
};
let _featInstalled = null;
let _featTimer = null;

function _featureEls(f) {
  const q = (sel) => document.querySelector(sel);
  const near = (sel, up) => { const e = q(sel); return e ? e.closest(up) : null; };
  if (f === "writer") return [q("#btnQgTransmute"), q("#btnQgTransmuteUndo"), q("#btnEvolveAll"),
    q("#btnT2vTransmute"), q("#btnT2vTransmuteUndo"),
    q("#llmDot"), q("#llmLabel"), q("#btnLlmStart"), q("#btnLlmStop")];
  if (f === "edit") return [q("#editBox"), q("#mixPanel")];
  if (f === "faces") return [q("#tab-detail .detailers"), q("#rbSettings"), q("#btnDetect"),
    q("#btnDetailRun"), q("#btnDetailDry")];
  if (f === "upscale") {
    const grid = q("#growGrid");
    return [near("#btnDetailUpscale", ".btn-pair"), q("#tab-grow .grow-hero"), near("#growMode", ".row"),
      q("#picUpPanel"), grid, grid ? grid.previousElementSibling : null];
  }
  return [];
}

function applyFeatures(installed) {
  _featInstalled = installed || {};
  if (!document.getElementById("featureOffCss")) {
    const st = document.createElement("style");
    st.id = "featureOffCss";
    st.textContent = ".feature-off{display:none !important}";
    document.head.appendChild(st);
  }
  const on = (f) => _featInstalled[f] !== false;
  ["writer", "video", "edit", "faces", "upscale"].forEach((f) =>
    _featureEls(f).forEach((el) => { if (el) el.classList.toggle("feature-off", !on(f)); }));
  Object.entries(FEATURE_TABS).forEach(([tab, need]) => {
    const btn = document.querySelector(`.tabs button[data-tab="${tab}"]`);
    if (!btn) return;
    const show = need.some(on);
    btn.classList.toggle("feature-off", !show);
    if (!show && btn.classList.contains("active")) switchToTab("quickgen");
  });
}

async function loadFeatures(fresh) {
  let d = null;
  try { d = await api("/api/features" + (fresh ? "?fresh=1" : "")); } catch (_) { return null; }
  if (!d) return null;
  if (d.installed) applyFeatures(d.installed);
  if (Array.isArray(d.features)) renderFeaturesPane(d);     // owner only
  return d;
}

function _ensureFeaturesPane() {
  if (document.getElementById("vault-features")) return document.getElementById("vault-features");
  const rail = document.getElementById("vaultRail");
  const panes = document.querySelector(".vault-panes");
  if (!rail || !panes) return null;
  const b = document.createElement("button");
  b.type = "button";
  b.className = "vault-rail-btn";
  b.dataset.vault = "features";
  const n = document.createElement("span"); n.className = "vault-rail-name"; n.textContent = "Features";
  const sub = document.createElement("span"); sub.className = "vault-rail-sub"; sub.textContent = "AI writer, upscaler, editing…";
  b.append(n, sub);
  rail.insertBefore(b, rail.firstChild);
  const p = document.createElement("div");
  p.className = "vault-pane";
  p.id = "vault-features";
  panes.appendChild(p);
  return p;
}

function renderFeaturesPane(d) {
  const pane = _ensureFeaturesPane();
  if (!pane) return;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  pane.innerHTML = "";
  const head = el("div", "scene-box vault-box");
  head.append(el("h3", "vault-h", "Features"),
    el("p", "hint", "The Forge hides a feature until its parts are installed. Install one here: its files are downloaded into ComfyUI's models folder, and its ComfyUI nodes are added. Big downloads take a while; you can keep working meanwhile."),
    el("p", "hint", "Graphics card memory: " + (d.vram_gb > 0 ? d.vram_gb + " GB." : "unknown.")
      + (d.comfy_ours === false ? " This ComfyUI was not installed by The Forge: new ComfyUI nodes must be added with ComfyUI-Manager." : "")));
  pane.appendChild(head);
  let running = false;
  (d.features || []).forEach((f) => {
    const box = el("div", "scene-box vault-box");
    box.append(el("h3", "vault-h", f.title || f.id), el("p", "hint", f.about || ""));
    const job = f.job || null;
    const state = job ? job.state : "";
    if (state === "running") running = true;
    if (f.installed) {
      const ok = el("p", "", "✓ Installed");
      ok.style.color = "var(--ok, #9ae62b)";
      box.appendChild(ok);
    } else {
      const miss = (f.missing || []).length ? " Missing: " + f.missing.join(", ") + "." : "";
      const gb = f.download_gb > 0.05 ? ` Download: about ${f.download_gb.toFixed(1)} GB.` : "";
      box.appendChild(el("p", "", "Not installed." + miss + gb));
      if (f.warn) { const w = el("p", "hint", f.warn); w.style.color = "#f0b429"; box.appendChild(w); }
      if (!f.can_install) {
        box.appendChild(el("p", "hint", f.why_not || ""));
      } else {
        const btn = el("button", "primary", state === "error" ? "Try again" : "Install");
        btn.type = "button";
        btn.disabled = state === "running";
        btn.onclick = () => installFeature(f);
        box.appendChild(btn);
      }
    }
    if (state === "running") {
      const bar = el("progress");
      bar.max = 100; bar.value = job.percent || 0; bar.style.width = "100%";
      box.append(bar, el("p", "hint", job.step || ""));
    } else if (state === "error") {
      box.appendChild(el("p", "hint", "Install failed: " + (job.error || "")));
    } else if (state === "done" && !f.installed) {
      box.appendChild(el("p", "hint", job.step || ""));
    }
    pane.appendChild(box);
  });
  if (running && !_featTimer) {
    _featTimer = setInterval(() => loadFeatures(true), 2000);
  } else if (!running && _featTimer) {
    clearInterval(_featTimer);
    _featTimer = null;
  }
}

async function installFeature(f) {
  let text = `Install ${f.title}?\n\nThis downloads about ${(f.download_gb || 0).toFixed(1)} GB into ComfyUI's models folder.`
    + "\nWhen it adds ComfyUI nodes, ComfyUI restarts at the end: a picture being made stops, waiting pictures stay in the queue.";
  if (f.warn) text += "\n\n" + f.warn;
  if (!confirm(text)) return;
  try {
    await api(`/api/features/${encodeURIComponent(f.id)}/install`, { method: "POST", body: "{}" });
    try { skToast(`Installing ${f.title}…`); } catch (_) {}
  } catch (e) {
    alert("Could not start: " + (e && e.message ? e.message : e));
  }
  loadFeatures(true);
}

loadFeatures(false);
setInterval(() => loadFeatures(false), 60000);

/* ── Summon from this PC ───────────────────────────────────────────────────
 * A model the user downloaded (in the browser, say) is MOVED into the right
 * models folder: The Forge reads the file to know what it is (checkpoint,
 * LoRA + family, VAE, ...). Each move shows in the download list. */
(() => {
  const go = $("#btnDlLocal");
  if (!go) return;
  const out = $("#dlLocalOut");
  const say = (t) => { if (out) out.textContent = t; };
  api("/api/downloads/local/types").then((d) => {
    const sel = $("#dlLocalType");
    if (!sel || !d || !Array.isArray(d.types)) return;
    sel.innerHTML = "";
    d.types.forEach((t) => {
      const o = document.createElement("option");
      o.value = t.id;
      o.textContent = t.label;
      sel.appendChild(o);
    });
  }).catch(() => {});
  const pick = async (folder) => {
    say(folder ? "Choose a folder in the window that opened on the Forge PC…" : "Choose a file in the window that opened on the Forge PC…");
    try {
      const r = await api("/api/downloads/local/pick", { method: "POST", body: JSON.stringify({ folder }) });
      if (r.path) { $("#dlLocalPath").value = r.path; say(""); } else say("Nothing chosen.");
    } catch (e) {
      say("The file chooser does not work here: type the path instead. (" + e.message + ")");
    }
  };
  $("#btnDlLocalPick").onclick = () => pick(false);
  $("#btnDlLocalDir").onclick = () => pick(true);
  const describe = (it) => it.skip
    ? `• ${it.filename}: left where it is (${it.skip})`
    : `• ${it.filename} → ${it.subdir}/   (${it.why})`;
  go.onclick = async () => {
    const path = ($("#dlLocalPath").value || "").trim();
    const type = ($("#dlLocalType") || {}).value || "auto";
    if (!path) { say("Type or choose a file or folder first."); return; }
    say("Reading the file…");
    let plan;
    try {
      plan = await api("/api/downloads/local", { method: "POST", body: JSON.stringify({ path, type, dry_run: true }) });
    } catch (e) { say("ERROR: " + e.message); return; }
    const todo = (plan.items || []).filter((it) => !it.skip);
    const lines = (plan.items || []).map(describe).join("\n");
    if (!todo.length) { say("Nothing to move.\n" + lines); return; }
    if (!confirm(`Move ${todo.length} file(s) into ${plan.models_root}?\n\n${lines}\n\nThe file is MOVED (not copied).`)) {
      say("Not moved.");
      return;
    }
    try {
      const r = await api("/api/downloads/local", { method: "POST", body: JSON.stringify({ path, type }) });
      say(`Moving ${r.queued} file(s). Progress is in the download list.\n` + (r.items || []).map(describe).join("\n"));
      $("#dlLocalPath").value = "";
      if (typeof refreshDlJobs === "function") refreshDlJobs();
    } catch (e) { say("ERROR: " + e.message); }
  };
  $("#dlLocalPath").addEventListener("keydown", (e) => { if (e.key === "Enter") go.click(); });
})();
