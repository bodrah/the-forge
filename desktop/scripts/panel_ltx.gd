extends Control
## 🎞 LTX Anim (same as the web tab): still → LTX 2.3 → video.
## Pick stills (upload, Gallery picks, a path or a saved folder on the Forge PC),
## let Qwen write the motion prompt (or write it yourself), then Run.
## Prompt writing is a queue job that jumps the line; the video joins the line.

const Art = preload("res://scripts/forge_art.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")
const VideoHistory = preload("res://scripts/video_history.gd")
const PromptPicker = preload("res://scripts/prompt_picker.gd")
const SECTION := "ltx"
const SIZES := [["384x576", "384×576 — portrait 2:3"], ["512x320", "512×320 — landscape 16:10"], ["576x384", "576×384 — landscape 3:2"]]
const LENGTHS := [6, 8, 10]

var desk: Control
var style_picker: HBoxContainer
var stills: Array = []          # [{path, rel_path, src_url, name}]
var selected: Array = []        # paths, in click order (the first one is the primary)
var prompts: Dictionary = {}    # path -> motion prompt
var _job := ""
var _following := false
var _filling := false
var _prog_busy := false

var stack_label: Label
var import_status: Label
var grid: HFlowContainer
var folders_menu: MenuButton
var remove_menu: MenuButton
var sel_hint: Label
var guidance: TextEdit
var vision_status: Label
var motion: TextEdit
var length_opt: OptionButton
var fps_opt: OptionButton
var size_opt: OptionButton
var run_id: LineEdit
var dry_run: CheckBox
var log_history: CheckBox
var nsfw: CheckButton
var run_btn: Button
var cancel_btn: Button
var prog_label: Label
var prog_bar: ProgressBar
var log_box: TextEdit
var outputs: VBoxContainer
var gobig_row: HBoxContainer
var gobig_size: OptionButton
var _gobig_id := ""
var history: VBoxContainer
var file_dialog: FileDialog
var _timer: Timer


func _ready() -> void:
	var scroll := ScrollContainer.new()
	scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	add_child(scroll)
	var margin := MarginContainer.new()
	margin.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	for side in ["left", "right"]:
		margin.add_theme_constant_override("margin_" + side, 12)
	margin.add_theme_constant_override("margin_top", 8)
	margin.add_theme_constant_override("margin_bottom", 12)
	scroll.add_child(margin)
	var form := VBoxContainer.new()
	form.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	form.add_theme_constant_override("separation", 8)
	margin.add_child(form)

	style_picker = PromptPicker.new("vision")
	form.add_child(style_picker)
	form.add_child(_hint("Still → LTX 2.3 → video. Pick stills, let Qwen write the motion prompt (or write it yourself), then Run. Dry-run makes a placeholder only."))
	var stack_box := VBoxContainer.new()
	stack_box.visible = false
	form.add_child(_toggle("Model stack", stack_box))
	form.add_child(stack_box)
	stack_label = _hint("Loading…")
	stack_box.add_child(stack_label)
	stack_box.add_child(_hint("LoRAs baked in, always on: DaSiWa Bodyphysics @ 0.8 + Multi-step reasoning @ 0.6."))

	# ── Source stills ──
	var src := _section(form, "Source stills")
	var src_row := HFlowContainer.new()
	src_row.add_theme_constant_override("h_separation", 8)
	src_row.add_theme_constant_override("v_separation", 6)
	src.add_child(src_row)
	src_row.add_child(_button("📤 Upload stills", func(): file_dialog.popup_centered_ratio(0.7)))
	src_row.add_child(_button("🖼 Use Gallery picks", _from_gallery, "Use the pictures you ticked in the Gallery."))
	src_row.add_child(_button("📂 From path…", _from_path, "A file or folder path on the Forge PC."))
	folders_menu = MenuButton.new()
	folders_menu.text = "Saved folders ▾"
	folders_menu.flat = false
	folders_menu.tooltip_text = "Load the stills of a saved folder on the Forge PC."
	folders_menu.get_popup().index_pressed.connect(func(i: int): _load_folder(str(folders_menu.get_popup().get_item_metadata(i))))
	src_row.add_child(folders_menu)
	src_row.add_child(_button("➕ Add folder…", _add_folder, "Save a folder path on the Forge PC for later."))
	remove_menu = MenuButton.new()
	remove_menu.text = "➖ Remove folder ▾"
	remove_menu.flat = false
	remove_menu.get_popup().index_pressed.connect(func(i: int): _remove_folder(str(remove_menu.get_popup().get_item_metadata(i))))
	src_row.add_child(remove_menu)
	src_row.add_child(_button("Select all", func():
		selected.clear()
		for s in stills:
			selected.append(str(s["path"]))
		_after_selection()
	))
	src_row.add_child(_button("Clear selection", func():
		selected.clear()
		_after_selection()
	))
	src_row.add_child(_button("✖ Clear list", func():
		stills.clear()
		selected.clear()
		_render_stills()
		_after_selection()
	))
	import_status = _hint("")
	src.add_child(import_status)
	grid = HFlowContainer.new()
	grid.add_theme_constant_override("h_separation", 6)
	grid.add_theme_constant_override("v_separation", 6)
	src.add_child(grid)
	sel_hint = _hint("")
	src.add_child(sel_hint)

	# ── Motion prompt ──
	var vis := _section(form, "Vision / motion prompt")
	vis.add_child(_hint("The LTX text prompt for the first selected still. Edit it freely, or ask Qwen for a new one."))
	guidance = TextEdit.new()
	guidance.placeholder_text = "🎯 Direction (optional): what you want to happen, e.g. she turns to look over her shoulder and the camera pushes in slowly"
	guidance.custom_minimum_size = Vector2(0, 52)
	guidance.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	guidance.text_changed.connect(_save)
	vis.add_child(guidance)
	var vrow := HBoxContainer.new()
	vrow.add_theme_constant_override("separation", 8)
	vis.add_child(vrow)
	vrow.add_child(_button("Refresh prompt", func(): _vision(true), "Ask Qwen for a NEW prompt for the selected stills."))
	vrow.add_child(_button("Generate from still meta", func(): _vision(false), "Write a prompt from each still's own settings."))
	vrow.add_child(_button("✖ Clear direction", func():
		guidance.text = ""
		_save()
	))
	vision_status = Label.new()
	vision_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vision_status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	vrow.add_child(vision_status)
	motion = TextEdit.new()
	motion.placeholder_text = "Select a still, then Refresh prompt…"
	motion.custom_minimum_size = Vector2(0, 110)
	motion.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	motion.text_changed.connect(func():
		if not _filling and not selected.is_empty():
			prompts[str(selected[0])] = motion.text
			_save()
	)
	vis.add_child(motion)

	# ── Settings + run ──
	var opts := HFlowContainer.new()
	opts.add_theme_constant_override("h_separation", 12)
	opts.add_theme_constant_override("v_separation", 6)
	form.add_child(opts)
	length_opt = OptionButton.new()
	for n in LENGTHS:
		length_opt.add_item("%d seconds" % n)
	length_opt.item_selected.connect(func(_i): _save())
	_labeled(opts, "Video length", length_opt)
	fps_opt = OptionButton.new()
	fps_opt.add_item("30 fps")
	fps_opt.add_item("60 fps (smooth)")
	fps_opt.tooltip_text = "60 = made at 30 fps, then doubled (RIFE)."
	fps_opt.item_selected.connect(func(_i): _save())
	_labeled(opts, "FPS", fps_opt)
	size_opt = OptionButton.new()
	for s in SIZES:
		size_opt.add_item(s[1])
	size_opt.item_selected.connect(func(_i): _save())
	_labeled(opts, "Size", size_opt)
	run_id = LineEdit.new()
	run_id.placeholder_text = "blank = new"
	run_id.custom_minimum_size = Vector2(150, 0)
	run_id.tooltip_text = "Only for a run id you want on purpose. Blank makes a new one."
	_labeled(opts, "Run id", run_id)
	dry_run = CheckBox.new()
	dry_run.text = "Dry-run"
	dry_run.toggled.connect(func(_on): _save())
	_labeled(opts, " ", dry_run)
	log_history = CheckBox.new()
	log_history.text = "Log history"
	log_history.tooltip_text = "Log every LTX video to the history database (render time, file, size, prompt)."
	log_history.toggled.connect(_set_logging)
	_labeled(opts, " ", log_history)
	nsfw = CheckButton.new()
	nsfw.text = "NSFW model"
	nsfw.button_pressed = true
	nsfw.tooltip_text = "Off = SFW distilled base (cfg 1). On = NSFW dragonleap (cfg 3). Changing side costs about 90 s of model load on the next video."
	nsfw.toggled.connect(func(_on): _save())
	_labeled(opts, " ", nsfw)
	var act := HBoxContainer.new()
	act.add_theme_constant_override("separation", 8)
	form.add_child(act)
	run_btn = _button("🎞 Run animation", _run)
	run_btn.theme_type_variation = "PrimaryButton"
	act.add_child(run_btn)
	cancel_btn = _button("🛑 Cancel", _cancel, "Stop the video that is rendering now.")
	cancel_btn.theme_type_variation = "DangerButton"
	cancel_btn.disabled = true
	act.add_child(cancel_btn)
	prog_label = Label.new()
	prog_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	act.add_child(prog_label)
	prog_bar = ProgressBar.new()
	prog_bar.custom_minimum_size = Vector2(0, 12)
	prog_bar.show_percentage = false
	prog_bar.visible = false
	form.add_child(prog_bar)
	log_box = TextEdit.new()
	log_box.editable = false
	log_box.custom_minimum_size = Vector2(0, 110)
	log_box.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	log_box.placeholder_text = "Messages from LTX show here."
	form.add_child(log_box)
	var out_sec := _section(form, "Outputs of your last run")
	outputs = VBoxContainer.new()
	out_sec.add_child(outputs)
	gobig_row = HBoxContainer.new()
	gobig_row.add_theme_constant_override("separation", 8)
	gobig_row.visible = false
	out_sec.add_child(gobig_row)
	var gl := Label.new()
	gl.text = "🎬 Like it? Re-run the same clip at full size (about 35–45 min):"
	gobig_row.add_child(gl)
	gobig_size = OptionButton.new()
	for s in [["832x1216", "Tall 832×1216 (2:3)"], ["1216x832", "Wide 1216×832 (3:2)"], ["960x960", "Square 960×960"]]:
		gobig_size.add_item(s[1])
		gobig_size.set_item_metadata(gobig_size.item_count - 1, s[0])
	gobig_row.add_child(gobig_size)
	gobig_row.add_child(_button("🧪 Grow", _go_big, "Queue the same still, prompt and seed family again at this size. A full re-render, not an upscale."))
	gobig_row.add_child(_button("Spare it", func(): gobig_row.visible = false))
	history = VideoHistory.new()
	form.add_child(history)

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp, *.bmp, *.tif, *.tiff ; Pictures"])
	file_dialog.files_selected.connect(_upload)
	add_child(file_dialog)
	_timer = Timer.new()
	_timer.wait_time = 2.0
	_timer.timeout.connect(_poll_progress)
	add_child(_timer)
	_timer.start()
	_restore()


func setup(owner: Control) -> void:
	desk = owner
	history.desk = owner


# ── Small builders ───────────────────────────────────────────────────────
func _button(text: String, cb: Callable, tip := "") -> Button:
	var b := Button.new()
	b.text = text
	b.tooltip_text = tip
	b.pressed.connect(cb)
	return b


func _hint(text: String) -> Label:
	var l := Label.new()
	l.text = text
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.add_theme_color_override("font_color", Art.MUTED)
	return l


func _section(parent: Node, title: String) -> VBoxContainer:
	var panel := PanelContainer.new()
	var box := StyleBoxFlat.new()
	box.bg_color = Color(1, 1, 1, 0.03)
	box.border_color = Color(1, 1, 1, 0.10)
	box.set_border_width_all(1)
	box.set_corner_radius_all(8)
	box.set_content_margin_all(10)
	panel.add_theme_stylebox_override("panel", box)
	parent.add_child(panel)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 6)
	panel.add_child(col)
	col.add_child(Art.heading(title, 16))
	return col


func _toggle(text: String, target: Control) -> Button:
	var b := Button.new()
	b.flat = true
	b.alignment = HORIZONTAL_ALIGNMENT_LEFT
	b.text = "▸ " + text
	b.pressed.connect(func():
		target.visible = not target.visible
		b.text = ("▾ " if target.visible else "▸ ") + text
	)
	return b


func _labeled(parent: Node, caption: String, control: Control) -> void:
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 2)
	var label := Label.new()
	label.text = caption
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Art.MUTED)
	col.add_child(label)
	col.add_child(control)
	parent.add_child(col)


func _log(text: String, append := true) -> void:
	log_box.text = (log_box.text + text) if append else text
	log_box.scroll_vertical = log_box.get_line_count()


# ── Remembered between runs ──────────────────────────────────────────────
func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "fields", {
		"length": length_opt.selected, "fps": fps_opt.selected, "size": size_opt.selected,
		"dry": dry_run.button_pressed, "nsfw": nsfw.button_pressed, "guidance": guidance.text,
	})
	ForgeApi.set_section_pref(SECTION, "stills", stills)
	ForgeApi.set_section_pref(SECTION, "selected", selected)
	ForgeApi.set_section_pref(SECTION, "prompts", prompts)


func _restore() -> void:
	_filling = true
	var f = ForgeApi.section_pref(SECTION, "fields", {})
	if typeof(f) == TYPE_DICTIONARY:
		length_opt.select(clampi(int(f.get("length", 0)), 0, LENGTHS.size() - 1))
		fps_opt.select(clampi(int(f.get("fps", 0)), 0, 1))
		size_opt.select(clampi(int(f.get("size", 0)), 0, SIZES.size() - 1))
		dry_run.button_pressed = bool(f.get("dry", false))
		nsfw.button_pressed = bool(f.get("nsfw", true))
		guidance.text = str(f.get("guidance", ""))
	var s = ForgeApi.section_pref(SECTION, "stills", [])
	stills = s if typeof(s) == TYPE_ARRAY else []
	var sel = ForgeApi.section_pref(SECTION, "selected", [])
	selected = sel if typeof(sel) == TYPE_ARRAY else []
	var pr = ForgeApi.section_pref(SECTION, "prompts", {})
	prompts = pr if typeof(pr) == TYPE_DICTIONARY else {}
	_filling = false
	_render_stills()
	_after_selection()


# ── Page open: lists ─────────────────────────────────────────────────────
func opened() -> void:
	style_picker.refresh()
	_load_stack()
	_load_folders()
	_load_logging()
	history.reload()
	if _job != "" and not _following:
		_follow_run()


func _load_stack() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/stack", null, false, 40.0)
	if not is_inside_tree():
		return
	if not res.ok:
		stack_label.text = "ERROR: %s" % res.error
		return
	stack_label.text = stack_text(res.json)


static func stack_text(d: Dictionary) -> String:
	var model: Dictionary = d.get("model", {}) if typeof(d.get("model")) == TYPE_DICTIONARY else {}
	var clip: Dictionary = d.get("dual_clip", {}) if typeof(d.get("dual_clip")) == TYPE_DICTIONARY else {}
	var vae: Dictionary = d.get("vae", {}) if typeof(d.get("vae")) == TYPE_DICTIONARY else {}
	var out: Dictionary = d.get("output", {}) if typeof(d.get("output")) == TYPE_DICTIONARY else {}
	return "\n".join(PackedStringArray([
		"UNET GGUF: %s" % str(model.get("comfy_name", model.get("name", "?"))),
		"CLIP: %s + %s (%s)" % [str(clip.get("clip_name1", "?")), str(clip.get("clip_name2", "?")), str(clip.get("type", "ltxv"))],
		"VAE: %s" % str(vae.get("name", "?")),
		"Out budget: ≤%ss / ≤%sMB" % [str(out.get("max_duration_sec", 10)), str(out.get("max_filesize_mb", 10))],
	]))


func _load_folders() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/folders", null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	var pop := folders_menu.get_popup()
	var rem := remove_menu.get_popup()
	pop.clear()
	rem.clear()
	for f in res.json.get("folders", []):
		if typeof(f) != TYPE_DICTIONARY:
			continue
		var p := str(f.get("path", ""))
		pop.add_item(p + ("" if bool(f.get("exists", true)) else "  (missing)"))
		pop.set_item_metadata(pop.item_count - 1, p)
		rem.add_item(p)
		rem.set_item_metadata(rem.item_count - 1, p)
	folders_menu.disabled = pop.item_count == 0
	remove_menu.disabled = rem.item_count == 0


func _load_logging() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/logger", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	log_history.set_pressed_no_signal(bool(res.json.get("enabled", true)))


func _set_logging(on: bool) -> void:
	if _filling:
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/logger", {"enabled": on})
	if not res.ok:
		ForgeApi.notify("Log history: %s" % res.error, true)
		log_history.set_pressed_no_signal(not on)
	else:
		ForgeApi.notify("Video history logging %s" % ("on" if on else "off"), false)


# ── Stills ───────────────────────────────────────────────────────────────
## Add stills (gallery, upload, path or folder rows). New ones are selected.
func add_stills(items: Array, select_new := true) -> int:
	var added := 0
	for it in items:
		if typeof(it) != TYPE_DICTIONARY or str(it.get("path", "")) == "":
			continue
		var p := str(it["path"])
		var dup := false
		for s in stills:
			if str(s["path"]) == p:
				dup = true
				break
		if not dup:
			stills.append({
				"path": p,
				"rel_path": str(it.get("rel_path", "")) if it.get("rel_path") != null else "",
				"src_url": str(it.get("src_url", "")) if it.get("src_url") != null else "",
				"name": str(it.get("display_name", it.get("filename", p.get_file()))),
			})
			added += 1
		if select_new and not selected.has(p):
			selected.append(p)
	_render_stills()
	_after_selection()
	return added


func _from_gallery() -> void:
	var items: Array = []
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		items = desk.gallery_panel.selected_items()
	if items.is_empty():
		ForgeApi.notify("Tick some stills in the Gallery first.", true)
		return
	var n := add_stills(items)
	ForgeApi.notify("Added %d still(s) to LTX Anim" % n, false)


func _upload(paths: PackedStringArray) -> void:
	var files: Array = []
	for p in paths:
		var bytes := FileAccess.get_file_as_bytes(p)
		if not bytes.is_empty():
			files.append({"name": p.get_file(), "bytes": bytes, "mime": ForgeApi.mime_for(p.get_file())})
	if files.is_empty():
		import_status.text = "Could not read those files."
		return
	import_status.text = "Uploading %d still(s)…" % files.size()
	var form: Dictionary = ForgeApi.multipart(files, "files")
	var res: Dictionary = await ForgeApi.request_raw("POST", "/api/ltx/import-upload", form["body"], form["content_type"], 600.0)
	if not is_inside_tree():
		return
	if not res.ok:
		import_status.text = "Upload failed: %s" % res.error
		return
	add_stills(res.json.get("items", []))
	import_status.text = "Uploaded %d still(s)." % int(res.json.get("count", 0))


func _from_path() -> void:
	if desk == null:
		return
	var p: String = await desk.ask("Path on the Forge PC (a picture or a folder)", "D:\\pictures\\set1")
	p = p.strip_edges()
	if p == "":
		return
	import_status.text = "Reading %s…" % p
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/import-local", {"path": p, "recursive": true, "stage_copy": true}, false, 300.0)
	if not is_inside_tree():
		return
	if not res.ok:
		import_status.text = "Path failed: %s" % res.error
		return
	add_stills(res.json.get("items", []))
	import_status.text = "Loaded %d still(s)%s." % [int(res.json.get("count", 0)), " (first 200 only)" if bool(res.json.get("truncated", false)) else ""]


func _load_folder(path: String) -> void:
	if path == "":
		return
	import_status.text = "Loading %s…" % path
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/folder-images?path=%s" % path.uri_encode(), null, false, 120.0)
	if not is_inside_tree():
		return
	if not res.ok:
		import_status.text = "Folder failed: %s" % res.error
		return
	var n := add_stills(res.json.get("items", []), false)
	import_status.text = "Added %d still(s) from %s. Click stills to select them." % [n, path]


func _add_folder() -> void:
	if desk == null:
		return
	var p: String = await desk.ask("Folder path on the Forge PC to save", "D:\\pictures\\set1")
	p = p.strip_edges()
	if p == "":
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/folders/add", {"path": p}, false, 120.0)
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Add folder failed: %s" % res.error, true)
		return
	ForgeApi.notify("Saved folder %s" % str(res.json.get("added", p)), false)
	add_stills(res.json.get("items", []), false)
	_load_folders()


func _remove_folder(path: String) -> void:
	if path == "" or desk == null:
		return
	if not await desk.confirm("Remove saved folder?", "%s\nOnly the saved link goes. The pictures stay on disk." % path, "Remove"):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/folders/remove", {"path": path})
	if not res.ok:
		ForgeApi.notify("Remove failed: %s" % res.error, true)
		return
	ForgeApi.notify("Removed the saved folder", false)
	_load_folders()


func toggle_still(path: String) -> void:
	if selected.has(path):
		selected.erase(path)
	else:
		selected.append(path)
	_after_selection()


func _after_selection() -> void:
	var i := 0
	for cell in grid.get_children():
		if cell.is_queued_for_deletion() or i >= stills.size():
			continue
		var p := str(stills[i]["path"])
		_paint_frame(cell as PanelContainer, selected.find(p))
		i += 1
	sel_hint.text = "%d still(s) · %d selected%s" % [stills.size(), selected.size(), " · the motion prompt below is for #1" if selected.size() > 1 else ""]
	_filling = true
	motion.text = str(prompts.get(str(selected[0]), "")) if not selected.is_empty() else ""
	_filling = false
	_save()


func _render_stills() -> void:
	for child in grid.get_children():
		grid.remove_child(child)
		child.queue_free()
	for s in stills:
		var p := str(s["path"])
		var frame := PanelContainer.new()
		frame.mouse_filter = Control.MOUSE_FILTER_STOP
		frame.tooltip_text = str(s.get("name", p))
		frame.gui_input.connect(func(e: InputEvent):
			if e is InputEventMouseButton and e.pressed and e.button_index == MOUSE_BUTTON_LEFT:
				toggle_still.call_deferred(p)
		)
		var stack := Control.new()
		stack.custom_minimum_size = Vector2(118, 118)
		stack.mouse_filter = Control.MOUSE_FILTER_IGNORE
		frame.add_child(stack)
		var tex := TextureRect.new()
		tex.set_anchors_preset(Control.PRESET_FULL_RECT)
		tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
		stack.add_child(tex)
		var badge := Label.new()
		badge.name = "Badge"
		badge.add_theme_color_override("font_color", Art.ACID)
		badge.add_theme_font_size_override("font_size", 16)
		badge.mouse_filter = Control.MOUSE_FILTER_IGNORE
		stack.add_child(badge)
		grid.add_child(frame)
		_paint_frame(frame, selected.find(p))
		_load_thumb(s, tex)


func _paint_frame(frame: PanelContainer, order: int) -> void:
	if frame == null:
		return
	var box := StyleBoxFlat.new()
	box.bg_color = Color(0, 0, 0, 0.25)
	box.set_corner_radius_all(6)
	box.set_border_width_all(3 if order >= 0 else 1)
	box.border_color = Art.ACID if order >= 0 else Color(1, 1, 1, 0.12)
	box.set_content_margin_all(3)
	frame.add_theme_stylebox_override("panel", box)
	var badge := frame.find_child("Badge", true, false) as Label
	if badge:
		badge.text = (" %d" % (order + 1)) if order >= 0 else ""


func _load_thumb(s: Dictionary, target: TextureRect) -> void:
	var url := str(s.get("src_url", ""))
	if url == "":
		var key := str(s.get("rel_path", ""))
		if key == "":
			key = str(s.get("path", ""))
		if key == "":
			return
		url = "/api/thumb?path=%s&w=320" % key.uri_encode()
	var res: Dictionary = await ForgeApi.request("GET", url, null, true, 60.0)
	if not res.ok or not is_instance_valid(target):
		return
	var bytes: PackedByteArray = res.bytes
	var box := {}
	var task := WorkerThreadPool.add_task(func():
		var img := Image.new()
		if img.load_webp_from_buffer(bytes) != OK and img.load_png_from_buffer(bytes) != OK and img.load_jpg_from_buffer(bytes) != OK:
			return
		var w := img.get_width()
		var h := img.get_height()
		var k := minf(1.0, 240.0 / maxf(w, h))
		if k < 1.0:
			img.resize(maxi(1, int(w * k)), maxi(1, int(h * k)), Image.INTERPOLATE_BILINEAR)
		box["img"] = img
	)
	while not WorkerThreadPool.is_task_completed(task):
		await get_tree().process_frame
	WorkerThreadPool.wait_for_task_completion(task)
	if box.has("img") and is_instance_valid(target):
		target.texture = ImageTexture.create_from_image(box["img"])


# ── Motion prompts (a queue job that jumps the line) ────────────────────
## Wait for one job. Every few seconds with the one-job route; else the full
## list is read at most every 30 s (like the web). Returns the job row, or {}.
func _wait_job(id: String, label: Label, waiting_text: String, running_text: String, limit_s := 1800) -> Dictionary:
	var t0 := Time.get_ticks_msec()
	while is_inside_tree() and id != "":
		await get_tree().create_timer(3.0 if desk.job_route_live() else 10.0).timeout
		if not is_inside_tree():
			return {}
		var j: Dictionary = await desk.job_row(id, 30000)
		var st := str(j.get("status", ""))
		if st == "queued":
			label.text = waiting_text + (" (#%d in line)" % int(j["place"]) if j.has("place") else "")
		elif st == "running":
			label.text = running_text
		elif st in ["done", "error", "cancelled", "gone"]:
			return j
		if Time.get_ticks_msec() - t0 > limit_s * 1000:
			return {"status": "timeout"}
	return {}


func vision_body(refresh: bool) -> Dictionary:
	var prev := {}
	for p in selected:
		if str(prompts.get(p, "")).strip_edges() != "":
			prev[p] = str(prompts[p])
	if refresh and not selected.is_empty() and motion.text.strip_edges() != "":
		prev[str(selected[0])] = motion.text.strip_edges()
	return {
		"paths": selected.duplicate(),
		"dry_run": dry_run.button_pressed,
		"refresh": refresh,
		"previous_prompts": prev,
		"guidance": guidance.text.strip_edges(),
	}


func _vision(refresh: bool) -> bool:
	if selected.is_empty():
		ForgeApi.notify("Select one or more stills first.", true)
		return false
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/vision-prompt", vision_body(refresh))
	if not is_inside_tree():
		return false
	if not res.ok:
		vision_status.text = "ERROR: %s" % res.error
		return false
	var ahead := int(res.json.get("position", 0))
	vision_status.text = "✍ Prompt queued (jumped ahead of %d job(s)). Qwen writes it when the GPU is free…" % ahead if ahead > 0 else "✍ Writing the prompt…"
	var j := await _wait_job(str(res.json.get("job_id", "")), vision_status, "✍ Prompt waiting for the GPU…", "✍ Qwen is writing the prompt…")
	var st := str(j.get("status", ""))
	if st != "done":
		vision_status.text = "Prompt %s: %s" % [st if st != "" else "stopped", str(j.get("error", ""))]
		return false
	var rows = j.get("result", {}).get("prompts", []) if typeof(j.get("result")) == TYPE_DICTIONARY else []
	var n := apply_prompts(rows if typeof(rows) == TYPE_ARRAY else [])
	vision_status.text = "%s ready (%d still(s))" % ["New prompt" if refresh else "Prompt", n]
	return n > 0


## Put Qwen's answers ({source, vision_prompt}) on the matching stills.
func apply_prompts(rows: Array) -> int:
	var n := 0
	for row in rows:
		if typeof(row) != TYPE_DICTIONARY or str(row.get("vision_prompt", "")) == "" or row.get("error"):
			continue
		var src := str(row.get("source", "")).replace("\\", "/")
		for p in selected:
			if str(p).replace("\\", "/") == src:
				prompts[p] = str(row["vision_prompt"])
				n += 1
	_filling = true
	motion.text = str(prompts.get(str(selected[0]), "")) if not selected.is_empty() else ""
	_filling = false
	_save()
	return n


# ── Run ──────────────────────────────────────────────────────────────────
func run_body() -> Dictionary:
	var vp := {}
	for p in selected:
		if str(prompts.get(p, "")).strip_edges() != "":
			vp[p] = str(prompts[p]).strip_edges()
	var rid := run_id.text.strip_edges()
	return {
		"paths": selected.duplicate(),
		"run_id": rid if rid != "" else null,
		"dry_run": dry_run.button_pressed,
		"extra_lora_names": [],
		"vision_prompts": vp,
		"seconds": LENGTHS[clampi(length_opt.selected, 0, LENGTHS.size() - 1)],
		"size": SIZES[clampi(size_opt.selected, 0, SIZES.size() - 1)][0],
		"smooth": fps_opt.selected == 1,
		"nsfw": nsfw.button_pressed,
	}


func _run() -> void:
	if selected.is_empty():
		ForgeApi.notify("Select one or more stills first.", true)
		return
	if motion.text.strip_edges() != "":
		prompts[str(selected[0])] = motion.text.strip_edges()
	var missing := 0
	for p in selected:
		if str(prompts.get(p, "")).strip_edges() == "":
			missing += 1
	run_btn.disabled = true
	if missing > 0:
		_log("Writing motion prompts for %d still(s)…\n" % missing, false)
		await _vision(false)
		if not is_inside_tree():
			return
	var body := run_body()
	_log("Running LTX on %d still(s)… %ss @ %s%s · %s · dry_run=%s\n" % [selected.size(), str(body["seconds"]), str(body["size"]), " 2×fps" if body["smooth"] else "", "NSFW" if body["nsfw"] else "SFW", str(body["dry_run"])], missing > 0)
	await _free_llm_if_idle()
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/run", body)
	if not is_inside_tree():
		return
	run_btn.disabled = false
	if not res.ok:
		_log("ERROR: %s\n" % res.error)
		return
	_job = str(res.json.get("job_id", ""))
	var ahead := int(res.json.get("position", 0))
	_log(("Queued (%d job(s) ahead) — job %s\n" % [ahead, _job]) if ahead > 0 else ("Started — job %s\n" % _job))
	if desk:
		desk.request_refresh()
	_follow_run()


## The web stops Qwen before a video to free VRAM. Only when the line is idle:
## a video that waits behind other work does not need it, and they may.
func _free_llm_if_idle() -> void:
	var st: Dictionary = await ForgeApi.request("GET", "/api/video/queue/state", null, false, 15.0)
	if not st.ok or int(st.json.get("waiting", 1)) > 0 or int(st.json.get("running", 1)) > 0:
		return
	var h: Dictionary = await ForgeApi.request("GET", "/api/health", null, false, 15.0)
	if h.ok and h.json.get("llm"):
		var stop: Dictionary = await ForgeApi.request("POST", "/api/llm/stop", {})
		if stop.ok:
			_log("Freed VRAM: stopped Qwen before the video.\n")


func _follow_run() -> void:
	if _following or _job == "":
		return
	_following = true
	while is_inside_tree() and _job != "":
		await get_tree().create_timer(5.0 if desk.job_route_live() else 60.0).timeout
		if not is_inside_tree():
			break
		if not is_visible_in_tree():
			continue
		var j: Dictionary = await desk.job_row(_job, 60000)
		var st := str(j.get("status", ""))
		if st in ["done", "error", "cancelled", "gone"]:
			show_result(j)
			_job = ""
	_following = false


func show_result(j: Dictionary) -> void:
	var st := str(j.get("status", ""))
	if st == "done":
		var r = j.get("result", {})
		if typeof(r) == TYPE_DICTIONARY:
			_log("run_id=%s  ok=%s  fail=%s\n" % [str(r.get("run_id", "")), str(r.get("ok", "")), str(r.get("fail", ""))])
			var rows: Array = r.get("results", []) if typeof(r.get("results")) == TYPE_ARRAY else []
			for row in rows:
				if row.get("error"):
					_log("FAIL %s: %s\n" % [str(row.get("source", "")), str(row["error"])])
				else:
					_log("OK %s → %s\n" % [str(row.get("pretty", "")), str(row.get("out", ""))])
			paint_outputs(rows)
			_gobig_id = str(j.get("id", ""))
			gobig_row.visible = _gobig_id != "" and _outputs_ok(rows) > 0
	elif st == "gone":
		_log("The job finished and left the line. See History.\n")
	else:
		_log("Job %s: %s\n" % [st, str(j.get("error", ""))])
	history.reload(true)
	if desk:
		desk.set("_gallery_stale", true)


static func _outputs_ok(rows: Array) -> int:
	var n := 0
	for row in rows:
		if typeof(row) == TYPE_DICTIONARY and not row.get("error") and str(row.get("out", "")) != "":
			n += 1
	return n


func _go_big() -> void:
	if _gobig_id == "":
		return
	var size := str(gobig_size.get_item_metadata(gobig_size.selected))
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/%s/rerun-size" % _gobig_id.uri_encode(), {"size": size})
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Rerun failed: %s" % res.error, true)
		return
	gobig_row.visible = false
	_log("Full-size rerun queued (%s · %s).\n" % [str(res.json.get("job_id", "")), size])
	ForgeApi.notify("Full-size rerun queued", false)
	if desk:
		desk.request_refresh()


func paint_outputs(rows: Array) -> void:
	for child in outputs.get_children():
		outputs.remove_child(child)
		child.queue_free()
	for row in rows:
		if typeof(row) != TYPE_DICTIONARY or row.get("error") or str(row.get("out", "")) == "":
			continue
		var out := str(row["out"])
		var line := HBoxContainer.new()
		var l := Label.new()
		l.text = "🎞 " + str(row.get("pretty", out.get_file()))
		l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		l.clip_text = true
		line.add_child(l)
		line.add_child(_button("▶ Play", func(): desk.play_video("/api/file?path=%s" % out.uri_encode(), out.get_file())))
		outputs.add_child(line)


func _cancel() -> void:
	if desk and not await desk.confirm_cancel("🛑 Cancel the video?", "Stop the video that is rendering now. Your waiting line stays."):
		return
	cancel_btn.disabled = true
	_log("Cancelling…\n")
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/cancel", {})
	if not res.ok:
		_log("Cancel ERROR: %s\n" % res.error)
		return
	_log("Cancelled — interrupted=%s\n" % str(res.json.get("interrupted", false)))


func _poll_progress() -> void:
	if _prog_busy or not is_visible_in_tree() or not ForgeApi.has_session():
		return
	_prog_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/progress", null, false, 10.0)
	_prog_busy = false
	if not is_inside_tree() or not res.ok:
		return
	show_progress(res.json)


func show_progress(p: Dictionary) -> void:
	var active := bool(p.get("active", false))
	prog_bar.visible = active
	cancel_btn.disabled = not active
	if not active:
		prog_label.text = ""
		return
	prog_bar.value = float(p.get("overall_pct", 0.0))
	var seg := str(p.get("segment", ""))
	for s in p.get("segments", []):
		if typeof(s) == TYPE_DICTIONARY and str(s.get("state", "")) == "active":
			seg = str(s.get("label", seg))
	var el := int(p.get("elapsed", 0))
	prog_label.text = "%s %s · %s · %d%% · %d:%02d" % ["🎞" if str(p.get("kind", "")) != "t2v" else "📝", str(p.get("label", "Rendering")), seg, int(p.get("overall_pct", 0.0)), el / 60, el % 60]
