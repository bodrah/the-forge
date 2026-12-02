extends VBoxContainer
## Settings ▸ "Features" (owner only): the optional features and an Install
## button for each one that is missing. Installing really downloads the files
## into ComfyUI's models folder and adds the ComfyUI nodes (server side, see
## server/prompt_factory/features.py). The app hides a feature until it is installed.

const UI = preload("res://scripts/ui_kit.gd")
const Art = preload("res://scripts/forge_art.gd")

var desk: Control
var _note: Label
var _list: VBoxContainer
var _timer: Timer
var _rows: Dictionary = {}
var _was_running := false


func _ready() -> void:
	add_theme_constant_override("separation", 12)
	var head := UI.section(self, "Features")
	head.add_child(UI.hint("The Forge hides a feature until its parts are installed. Install one here: its files are downloaded into ComfyUI's models folder, and its ComfyUI nodes are added. Big downloads take a while; you can keep working meanwhile."))
	_note = UI.hint("Checking what is installed…")
	head.add_child(_note)
	_list = VBoxContainer.new()
	_list.add_theme_constant_override("separation", 12)
	add_child(_list)
	_timer = Timer.new()
	_timer.wait_time = 2.0
	_timer.timeout.connect(func() -> void: _load(false))
	add_child(_timer)
	_load(true)


func _load(fresh: bool) -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/features" + ("?fresh=1" if fresh else ""), null, false, 30.0)
	if not is_inside_tree():
		return
	if not res.ok or typeof(res.json.get("features", null)) != TYPE_ARRAY:
		_note.text = "This server cannot list its features. Update The Forge first (Settings ▸ The Engine Room)."
		return
	paint(res.json)


## Fill the rows from GET /api/features (public for the self-test).
func paint(data: Dictionary) -> void:
	var vram := float(data.get("vram_gb", 0))
	_note.text = "Graphics card memory: %s GB." % (str(vram) if vram > 0 else "unknown")
	if not bool(data.get("comfy_ours", true)):
		_note.text += " This ComfyUI was not installed by The Forge: new ComfyUI nodes must be added with ComfyUI-Manager."
	var running := false
	for f in data.get("features", []):
		if typeof(f) != TYPE_DICTIONARY:
			continue
		var id := str(f.get("id", ""))
		if not _rows.has(id):
			_rows[id] = _make_row(id)
		_fill_row(_rows[id], f)
		var job = f.get("job", null)
		if typeof(job) == TYPE_DICTIONARY and str(job.get("state", "")) == "running":
			running = true
	if running and _timer.is_stopped():
		_timer.start()
	elif not running and not _timer.is_stopped():
		_timer.stop()
	if _was_running and not running and desk and desk.has_method("refresh_features"):
		desk.refresh_features()          # an install finished: show its tabs and buttons
	_was_running = running


func _make_row(id: String) -> Dictionary:
	var box := UI.section(_list, id)
	var about := UI.hint("")
	box.add_child(about)
	var state := Label.new()
	state.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(state)
	var warn := UI.hint("")
	warn.add_theme_color_override("font_color", Art.WARN)
	box.add_child(warn)
	var row := UI.row(box)
	var install := UI.primary(UI.button("Install", _install.bind(id)))
	row.add_child(install)
	var bar := ProgressBar.new()
	bar.custom_minimum_size = Vector2(0, 16)
	bar.visible = false
	box.add_child(bar)
	var step := UI.hint("")
	box.add_child(step)
	return {"box": box, "about": about, "state": state, "warn": warn, "install": install, "bar": bar, "step": step, "data": {}}


func _fill_row(r: Dictionary, f: Dictionary) -> void:
	r["data"] = f
	var box: VBoxContainer = r["box"]
	# UI.section puts the title in its first Label.
	for c in box.get_children():
		if c is Label:
			(c as Label).text = str(f.get("title", f.get("id", "")))
			break
	(r["about"] as Label).text = str(f.get("about", ""))
	var state: Label = r["state"]
	var install: Button = r["install"]
	var bar: ProgressBar = r["bar"]
	var step: Label = r["step"]
	(r["warn"] as Label).text = str(f.get("warn", ""))
	(r["warn"] as Label).visible = str(f.get("warn", "")) != ""
	var job = f.get("job", null)
	var job_state := str(job.get("state", "")) if typeof(job) == TYPE_DICTIONARY else ""
	bar.visible = job_state == "running"
	step.visible = job_state != ""
	if job_state == "running":
		bar.value = float(job.get("percent", 0))
		step.text = str(job.get("step", ""))
	elif job_state == "error":
		step.text = "Install failed: " + str(job.get("error", ""))
	elif job_state == "done":
		step.text = str(job.get("step", "Installed."))
	if bool(f.get("installed", false)):
		state.text = "✓ Installed"
		state.add_theme_color_override("font_color", Art.ACID)
		install.visible = false
		return
	state.remove_theme_color_override("font_color")
	var missing: Array = f.get("missing", [])
	var gb := float(f.get("download_gb", 0))
	state.text = "Not installed." + (" Missing: " + ", ".join(PackedStringArray(missing)) + "." if not missing.is_empty() else "") \
		+ (" Download: about %.1f GB." % gb if gb > 0.05 else "")
	if not bool(f.get("can_install", false)):
		install.visible = false
		step.visible = true
		step.text = str(f.get("why_not", ""))
		return
	install.visible = true
	install.disabled = job_state == "running"
	install.text = "Try again" if job_state == "error" else "Install"


func _install(id: String) -> void:
	var f: Dictionary = _rows[id]["data"] if _rows.has(id) else {}
	var gb := float(f.get("download_gb", 0))
	var text := "%s\n\nThis downloads about %.1f GB into ComfyUI's models folder." % [str(f.get("title", id)), gb]
	text += "\nWhen it adds ComfyUI nodes, ComfyUI restarts at the end: a picture being made stops, waiting pictures stay in the queue."
	if str(f.get("warn", "")) != "":
		text += "\n\n" + str(f["warn"])
	if desk and not await desk.confirm("Install this feature?", text, "Install", "Not now"):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/features/%s/install" % id, {}, false, 30.0)
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Could not start: " + str(res.error), true)
		return
	ForgeApi.notify("Installing %s…" % str(f.get("title", id)), false)
	_load(true)
