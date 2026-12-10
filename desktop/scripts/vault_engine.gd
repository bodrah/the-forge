extends VBoxContainer
## Settings ▸ "The Engine Room": the Vault parts the app was missing.
## • Update The Forge: check GitHub, update (server, web page, this app), restart.
## • Forge API keys: make / list / revoke (owner only; the full key shows once).
## • Qwen (the Forge's prompt LLM): start, stop, unload (free VRAM), resurrect.
## • Preflight: check the files a model family needs; self-heal copies local ones.
## • Resources: VRAM / RAM / CPU now.
## The only restart here is the one after an update, and it asks first (a picture
## being made is stopped; waiting jobs stay in the queue).

const UI = preload("res://scripts/ui_kit.gd")
const Art = preload("res://scripts/forge_art.gd")
const Profiles = preload("res://scripts/forge_profiles.gd")

var desk: Control
var key_name: LineEdit
var new_key_box: HBoxContainer
var new_key: LineEdit
var keys_box: VBoxContainer
var llm_status: Label
var llm_log: Label
var pf_profile: OptionButton
var pf_out: TextEdit
var res_out: Label
var upd_status: Label
var upd_changes: Label
var upd_log: Label
var upd_run: Button
var upd_restart: Button
var _upd_checked := false
var app_upd: Node
var app_status: Label
var app_check: Button
var app_run: Button
var app_restart: Button
var _app_info := {}
var _app_checked := false

const AppUpdate = preload("res://scripts/app_update.gd")


func _ready() -> void:
	add_theme_constant_override("separation", 12)
	# ── Update this app (this app, on this computer) ──
	var a := UI.section(self, "⬇ Update this app")
	a.add_child(UI.hint("Gets the newest version of THIS app from GitHub, for this computer only. The Forge server is updated below."))
	var ar := UI.row(a)
	app_check = UI.button("Check for update", check_app_update)
	ar.add_child(app_check)
	app_run = UI.primary(UI.button("Update now", _run_app_update))
	app_run.disabled = true
	ar.add_child(app_run)
	app_restart = UI.primary(UI.button("↻ Restart the app", func(): app_upd.restart()))
	app_restart.visible = false
	ar.add_child(app_restart)
	app_status = UI.hint("")
	a.add_child(app_status)
	app_upd = AppUpdate.new()
	add_child(app_upd)
	app_upd.progress.connect(func(t: String): app_status.text = t)
	# A quiet look soon after start: say so once if a new version is ready.
	if OS.get_environment("FORGE_DESK_SELFTEST") != "1":
		get_tree().create_timer(30.0).timeout.connect(_quiet_app_check)
	# ── Update The Forge ──
	var u := UI.section(self, "🔄 Update The Forge")
	u.add_child(UI.hint("Gets the newest version from GitHub: the server, the web page, and the desktop app on the server's computer. Your settings, keys, pictures and models stay as they are."))
	var ur := UI.row(u)
	ur.add_child(UI.button("Check GitHub", check_update))
	upd_run = UI.primary(UI.button("Update now", _run_update))
	upd_run.disabled = true
	ur.add_child(upd_run)
	upd_restart = UI.primary(UI.button("↻ Restart to finish", _restart_after_update))
	upd_restart.visible = false
	ur.add_child(upd_restart)
	upd_status = UI.hint("")
	u.add_child(upd_status)
	upd_changes = UI.hint("")
	u.add_child(upd_changes)
	upd_log = UI.hint("")
	u.add_child(upd_log)
	# ── Forge API keys ──
	var k := UI.section(self, "🔑 Forge API keys")
	k.add_child(UI.hint("A secret key lets a program send prompts to the Forge without a browser (header: Authorization: Bearer fk_…). A key can only queue Quick Conjure work, read the queue and remove a waiting job. The full key shows ONCE — copy it then."))
	var kr := UI.row(k)
	key_name = UI.line("Name, e.g. Claude import, phone script")
	key_name.max_length = 60
	kr.add_child(key_name)
	kr.add_child(UI.button("🔑 Make a key", _make_key))
	new_key_box = UI.row(k)
	new_key_box.visible = false
	new_key = UI.line("")
	new_key.editable = false
	new_key_box.add_child(new_key)
	new_key_box.add_child(UI.button("📋 Copy", func():
		DisplayServer.clipboard_set(new_key.text)
		ForgeApi.notify("Key copied", false)
	))
	new_key_box.add_child(UI.button("Done", func():
		new_key.text = ""
		new_key_box.visible = false
	, "Hide the key. The Forge cannot show it again."))
	keys_box = VBoxContainer.new()
	k.add_child(keys_box)

	# ── Qwen LLM ──
	var l := UI.section(self, "🧠 Qwen (the Forge's prompt writer)")
	llm_status = Label.new()
	l.add_child(llm_status)
	var lr := UI.row(l)
	lr.add_child(UI.button("▶ Start", func(): _llm("/api/llm/start", "Starting Qwen…")))
	lr.add_child(UI.button("⏹ Stop", func(): _llm("/api/llm/stop", "Stopping Qwen…")))
	lr.add_child(UI.button("🧹 Unload (free VRAM)", func(): _llm("/api/llm/unload", "Unloading every prompt model…"), "Unload every Ollama model and the llama-server, then wait for VRAM to free."))
	lr.add_child(UI.button("✨ Resurrect", func(): _llm("/api/llm/resurrect", "Bringing Ollama back…"), "Start Ollama again and wait for it to answer."))
	lr.add_child(UI.button("↻ Status", refresh_llm))
	llm_log = UI.hint("")
	l.add_child(llm_log)

	# ── Preflight ──
	var p := UI.section(self, "🩺 Preflight — are the files for a model family here?")
	var pr := UI.row(p)
	pf_profile = UI.options([["illustrious", "Illustrious"], ["anima", "Anima"], ["fluxkrea2", "Flux Krea 2"], ["krea2", "Krea 2"]])
	pr.add_child(pf_profile)
	pr.add_child(UI.button("🔎 Check", func(): _preflight(false)))
	pr.add_child(UI.button("⚕ Self-heal", func(): _preflight(true), "Copy needed files that are already on disk. It can also queue public downloads."))
	pf_out = UI.log_box(120)
	p.add_child(pf_out)

	# ── Resources ──
	var r := UI.section(self, "📈 Resources")
	var rr := UI.row(r)
	rr.add_child(UI.button("↻ Refresh", refresh_resources))
	res_out = Label.new()
	res_out.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	r.add_child(res_out)
	r.add_child(UI.hint("Restarting the Forge or the engine is not here on purpose: work may be queued, and the web's restart does not check first."))


## ── Update this app ──────────────────────────────────────────────────────
func check_app_update() -> void:
	app_check.disabled = true
	app_run.disabled = true
	var info: Dictionary = await app_upd.check()
	if not is_inside_tree():
		return
	_app_checked = true
	app_check.disabled = false
	if not info.get("ok", false):
		app_status.text = str(info.get("error", "Could not check."))
		return
	_app_info = info
	if info.get("newer", false):
		app_status.text = "A new version of this app is ready (%d MB)." % (int(info.get("size", 0)) / 1048576)
		app_run.disabled = false
	else:
		app_status.text = "✓ This app is the newest version."


func _run_app_update() -> void:
	if _app_info.is_empty():
		return
	app_run.disabled = true
	app_check.disabled = true
	var err: String = await app_upd.install(_app_info)
	if not is_inside_tree():
		return
	app_check.disabled = false
	if err != "":
		app_status.text = "✗ " + err
		app_run.disabled = false
		return
	_app_info = {}
	app_status.text = "✓ Updated. Restart the app to use the new version."
	app_restart.visible = true


func _quiet_app_check() -> void:
	if not is_inside_tree() or _app_checked or AppUpdate.blocked_reason() != "":
		return
	var info: Dictionary = await app_upd.check()
	if not is_inside_tree() or _app_checked:
		return
	_app_checked = true
	app_status.text = ""
	if info.get("ok", false):
		_app_info = info
		if info.get("newer", false):
			app_status.text = "A new version of this app is ready (%d MB)." % (int(info.get("size", 0)) / 1048576)
			app_run.disabled = false
			ForgeApi.notify("A new version of this app is ready: Settings ▸ The Engine Room ▸ Update now.", false)


func opened() -> void:
	if not _app_checked:
		check_app_update()
	if desk and desk.conjure:
		var prof := Profiles.profile_of(desk.conjure._checkpoint(), desk.conjure.arch_by_name)
		if prof != "" and not UI.select_meta(pf_profile, prof):
			pf_profile.add_item(prof)
			pf_profile.set_item_metadata(pf_profile.item_count - 1, prof)
			pf_profile.select(pf_profile.item_count - 1)
	refresh_keys()
	refresh_llm()
	refresh_resources()
	if not _upd_checked:
		_upd_checked = true
		check_update()


# ── Update The Forge ──────────────────────────────────────────────────────
func check_update() -> void:
	upd_status.text = "Asking GitHub…"
	var res: Dictionary = await ForgeApi.request("GET", "/api/forge/update/check")
	if not is_inside_tree():
		return
	if not res.ok or typeof(res.json) != TYPE_DICTIONARY:
		upd_status.text = "Could not check: " + str(res.get("error", "")) \
			+ " (an older Forge cannot update itself: run the install command once)."
		upd_run.disabled = true
		return
	var j: Dictionary = res.json
	upd_status.text = update_status_text(j)
	var lines: Array = []
	for c in j.get("changes", []):
		lines.append("• " + str(c))
	upd_changes.text = "\n".join(lines)
	upd_run.disabled = not bool(j.get("ok", false)) or bool(j.get("up_to_date", false))


static func update_status_text(j: Dictionary) -> String:
	if not bool(j.get("ok", false)):
		return str(j.get("error", "GitHub could not be reached."))
	var here := str(j.get("local", "")).substr(0, 7)
	var there := str(j.get("remote", "")).substr(0, 7)
	if bool(j.get("up_to_date", false)):
		return "✓ You have the newest version (%s)." % here
	var n := int(j.get("behind_by", 0))
	var what := ("%d change%s" % [n, "" if n == 1 else "s"]) if n > 0 else "A newer version"
	return "New: %s on GitHub. This copy: %s, GitHub: %s." % [what, here if here != "" else "unknown", there]


func _run_update() -> void:
	upd_run.disabled = true
	upd_restart.visible = false
	upd_log.text = ""
	upd_status.text = "Updating… The Forge keeps working meanwhile."
	var res: Dictionary = await ForgeApi.request("POST", "/api/forge/update/run", {})
	if not is_inside_tree():
		return
	if not res.ok or not bool((res.json if typeof(res.json) == TYPE_DICTIONARY else {}).get("started", false)):
		upd_status.text = "Could not start the update: " + str(res.get("error", "") if not res.ok else res.json.get("error", ""))
		upd_run.disabled = false
		return
	while is_inside_tree():
		await get_tree().create_timer(1.5).timeout
		if not is_inside_tree():
			return
		var st: Dictionary = await ForgeApi.request("GET", "/api/forge/update/status")
		if not st.ok or typeof(st.json) != TYPE_DICTIONARY:
			continue
		var log_lines: Array = st.json.get("log", [])
		upd_log.text = "\n".join(log_lines)
		if bool(st.json.get("running", false)):
			continue
		upd_changes.text = ""
		if not bool(st.json.get("ok", false)):
			upd_status.text = "✗ " + str(st.json.get("step", "The update stopped."))
			upd_run.disabled = false
			return
		var restart := bool(st.json.get("restart_needed", false))
		upd_status.text = "✓ Updated. Restart The Forge to use the new version." if restart else "✓ " + str(st.json.get("step", "Done."))
		if "\n".join(log_lines).find("Desktop app updated") >= 0:
			upd_status.text += " Close and reopen this app to use its new version."
		upd_restart.visible = restart
		return


func _restart_after_update() -> void:
	if desk and desk.has_method("confirm") and not await desk.confirm("Restart The Forge?",
			"The new version starts in a moment. A picture being made right now is stopped; waiting jobs stay in the queue.",
			"Restart", "Not now"):
		return
	upd_restart.disabled = true
	upd_status.text = "Restarting The Forge… back in a moment."
	await ForgeApi.request("POST", "/api/restart", {})
	for i in 60:
		await get_tree().create_timer(2.0).timeout
		if not is_inside_tree():
			return
		var h: Dictionary = await ForgeApi.request("GET", "/api/health")
		if h.ok:
			upd_status.text = "✓ The Forge restarted with the new version."
			upd_restart.visible = false
			upd_restart.disabled = false
			return
	upd_restart.disabled = false
	upd_status.text = "The Forge did not come back within 2 minutes. Close and reopen this app: it starts The Forge."


# ── Keys ─────────────────────────────────────────────────────────────────
func refresh_keys() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/keys", null, false, 20.0)
	if not is_inside_tree():
		return
	UI.clear(keys_box)
	if not res.ok:
		keys_box.add_child(UI.hint("Only the owner can see keys." if res.status == 403 else "Keys did not load: %s" % res.error))
		return
	paint_keys(res.json.get("keys", []) if typeof(res.json.get("keys")) == TYPE_ARRAY else [])


func paint_keys(rows: Array) -> void:
	UI.clear(keys_box)
	if rows.is_empty():
		keys_box.add_child(UI.hint("No keys yet."))
		return
	for kd in rows:
		if typeof(kd) != TYPE_DICTIONARY:
			continue
		var row := UI.row(keys_box)
		var revoked := bool(kd.get("revoked", false))
		var l := Label.new()
		var used = kd.get("last_used")
		l.text = "%s · %s · %s%s" % [str(kd.get("name", "")), str(kd.get("hint", "")), "revoked" if revoked else "active", (" · last used %s" % Time.get_datetime_string_from_unix_time(int(float(used)), true)) if used != null and str(used) != "" else ""]
		l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		l.add_theme_color_override("font_color", Art.MUTED if revoked else Art.BONE)
		row.add_child(l)
		if not revoked:
			var id := str(kd.get("id", ""))
			row.add_child(UI.button("Revoke", func(): _revoke(id, str(kd.get("name", "")))))


func _make_key() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/keys", {"name": key_name.text.strip_edges()})
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Could not make a key: %s" % res.error, true)
		return
	new_key.text = str(res.json.get("key", res.json.get("secret", "")))
	new_key_box.visible = new_key.text != ""
	key_name.text = ""
	ForgeApi.notify("Key made. Copy it now — it shows only once.", false)
	refresh_keys()


func _revoke(id: String, label: String) -> void:
	if desk and not await desk.confirm("Revoke key?", "Revoke the key \"%s\"? A program that uses it stops working at once." % label, "Revoke"):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/keys/%s/revoke" % id.uri_encode(), {})
	ForgeApi.notify("Key revoked" if res.ok else "Revoke failed: %s" % res.error, not res.ok)
	refresh_keys()


# ── Qwen ─────────────────────────────────────────────────────────────────
func refresh_llm() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/health", null, false, 20.0)
	if not is_inside_tree():
		return
	if not res.ok:
		llm_status.text = "Status unknown: %s" % res.error
		return
	var up := bool(res.json.get("llm", false))
	var loaded = res.json.get("llm_loaded", [])
	llm_status.text = "Qwen: %s%s · engine: %s" % ["up" if up else "down", (" · loaded: %s" % ", ".join(PackedStringArray(loaded))) if typeof(loaded) == TYPE_ARRAY and not loaded.is_empty() else "", "up" if res.json.get("comfy") else "down"]
	llm_status.add_theme_color_override("font_color", Art.ACID if up else Art.MUTED)


func _llm(path: String, doing: String) -> void:
	llm_log.text = doing
	var res: Dictionary = await ForgeApi.request("POST", path, {}, false, 180.0)
	if not is_inside_tree():
		return
	if not res.ok:
		llm_log.text = "Failed: %s" % res.error
		return
	var msgs = res.json.get("messages", res.json.get("log", []))
	llm_log.text = "\n".join(PackedStringArray(msgs)) if typeof(msgs) == TYPE_ARRAY and not msgs.is_empty() else "Done."
	refresh_llm()


# ── Preflight ────────────────────────────────────────────────────────────
func _preflight(heal: bool) -> void:
	var ck := ""
	if desk and desk.conjure:
		ck = desk.conjure._checkpoint()
	pf_out.text = "Checking…\n"
	var res: Dictionary = await ForgeApi.request("POST", "/api/preflight", {"profile": UI.meta_of(pf_profile), "checkpoint": ck if ck != "" else null, "self_heal": heal}, false, 300.0)
	if not is_inside_tree():
		return
	if not res.ok:
		pf_out.text = "ERROR: %s" % res.error
		return
	pf_out.text = preflight_text(res.json)


static func preflight_text(d: Dictionary) -> String:
	var lines: PackedStringArray = []
	lines.append(("✅ Ready" if d.get("ready") else "⚠ Not ready") + (" (self-healed)" if d.get("self_healed") else "") + (" · profile %s" % str(d["profile"]) if d.get("profile") else ""))
	for line in d.get("heal_log", []):
		lines.append("⚕ " + str(line))
	for a in d.get("ok_assets", []):
		if typeof(a) == TYPE_DICTIONARY:
			lines.append("✓ %s: %s" % [str(a.get("display_name", "")), str(a.get("comfy_name", ""))])
	for m in d.get("messages", []):
		lines.append("· " + str(m))
	return "\n".join(lines)


# ── Resources ────────────────────────────────────────────────────────────
func refresh_resources() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/resources", null, false, 20.0)
	if not is_inside_tree():
		return
	res_out.text = resources_text(res.json) if res.ok else "Did not load: %s" % res.error


static func resources_text(d: Dictionary) -> String:
	var lines: PackedStringArray = []
	for key in d.keys():
		var v = d[key]
		if typeof(v) == TYPE_FLOAT or typeof(v) == TYPE_INT:
			lines.append("%s: %s" % [str(key).replace("_", " "), ("%.1f" % float(v)).trim_suffix(".0")])
		elif typeof(v) == TYPE_STRING and str(v) != "":
			lines.append("%s: %s" % [str(key).replace("_", " "), str(v)])
	lines.sort()
	return "\n".join(lines)
