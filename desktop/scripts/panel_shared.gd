extends Control
## 🤝 Shared: pictures other people sent you, and the ones you sent (same as
## the web tab). Sharing does not copy a picture: stop sharing and it is gone
## for them at once. Open a card to see it big, its prompt and settings (when
## the sender allows), save a copy into your own gallery, or download it.

const Art = preload("res://scripts/forge_art.gd")
const SEEN_KEY := "shared_seen"
const MAX_CARDS := 120        # per list; the newest first

var desk: Control
var inbox: Array = []
var sent: Array = []
var inbox_title: Label
var sent_title: Label
var inbox_grid: HFlowContainer
var sent_grid: HFlowContainer
var status: Label
var _viewer: Window
var _viewer_pic: TextureRect
var _viewer_zoom: Control
var _viewer_info: Label
var _viewer_actions: HBoxContainer
var _save_dialog: FileDialog
var _save_bytes := PackedByteArray()
var _load_token := 0


func _ready() -> void:
	var scroll := ScrollContainer.new()
	scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	add_child(scroll)
	var margin := MarginContainer.new()
	margin.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	for side in ["left", "right", "top", "bottom"]:
		margin.add_theme_constant_override("margin_" + side, 12)
	scroll.add_child(margin)
	var col := VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.add_theme_constant_override("separation", 10)
	margin.add_child(col)
	var intro := Label.new()
	intro.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	intro.add_theme_color_override("font_color", Art.MUTED)
	intro.text = "Pictures other people sent you, and the ones you sent. Sharing does not copy a picture: you can stop sharing any time and it disappears for them."
	col.add_child(intro)
	var top := HBoxContainer.new()
	top.add_theme_constant_override("separation", 8)
	col.add_child(top)
	var refresh := Button.new()
	refresh.text = "Refresh"
	refresh.pressed.connect(reload)
	top.add_child(refresh)
	status = Label.new()
	status.add_theme_color_override("font_color", Art.MUTED)
	top.add_child(status)
	inbox_title = _title(col, "Shared with me")
	inbox_grid = _grid(col)
	sent_title = _title(col, "I shared")
	sent_grid = _grid(col)

	_save_dialog = FileDialog.new()
	_save_dialog.file_mode = FileDialog.FILE_MODE_SAVE_FILE
	_save_dialog.access = FileDialog.ACCESS_FILESYSTEM
	_save_dialog.use_native_dialog = true
	_save_dialog.file_selected.connect(_on_save_path)
	add_child(_save_dialog)


func setup(owner: Control) -> void:
	desk = owner


func _title(parent: Node, text: String) -> Label:
	var label := Art.heading(text, 18, 2)
	parent.add_child(label)
	return label


func _grid(parent: Node) -> HFlowContainer:
	var g := HFlowContainer.new()
	g.add_theme_constant_override("h_separation", 10)
	g.add_theme_constant_override("v_separation", 10)
	parent.add_child(g)
	return g


## Called when the page opens.
func opened() -> void:
	ForgeApi.set_section_pref("shared", SEEN_KEY, int(Time.get_unix_time_from_system()))
	if desk and desk.has_method("set_nav_badge"):
		desk.set_nav_badge("shared", 0)
	reload()


func reload() -> void:
	status.text = "Loading…"
	_load_token += 1
	var token := _load_token
	var a: Dictionary = await ForgeApi.request("GET", "/api/shared/inbox", null, false, 60.0)
	var b: Dictionary = await ForgeApi.request("GET", "/api/shared/mine", null, false, 60.0)
	if not is_inside_tree() or token != _load_token:
		return
	inbox = a.json.get("items", []) if a.ok else []
	sent = b.json.get("items", []) if b.ok else []
	status.text = "" if a.ok else str(a.error)
	inbox_title.text = "Shared with me" + (" (%d)" % inbox.size() if inbox.size() else "")
	sent_title.text = "I shared" + (" (%d)" % sent.size() if sent.size() else "")
	_paint(inbox_grid, inbox, "Nothing has been shared with you yet.")
	_paint(sent_grid, sent, "You have not shared anything. In the Gallery, tick pictures and press 🤝 Share.")


## How many shared-with-me pictures arrived since you last opened this page.
func new_count() -> int:
	var res: Dictionary = await ForgeApi.request("GET", "/api/shared/inbox", null, false, 30.0)
	if not res.ok:
		return 0
	var seen := int(ForgeApi.section_pref("shared", SEEN_KEY, 0))
	var n := 0
	for it in res.json.get("items", []):
		if typeof(it) == TYPE_DICTIONARY and float(it.get("created", 0)) > seen:
			n += 1
	return n


func _paint(grid: HFlowContainer, items: Array, empty_text: String) -> void:
	for child in grid.get_children():
		grid.remove_child(child)
		child.free()
	if items.is_empty():
		var empty := Label.new()
		empty.text = empty_text
		empty.add_theme_color_override("font_color", Art.MUTED)
		grid.add_child(empty)
		return
	for i in mini(items.size(), MAX_CARDS):
		grid.add_child(_card(items[i]))


func _card(it: Dictionary) -> Control:
	var card := PanelContainer.new()
	card.custom_minimum_size = Vector2(204, 0)
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(1, 1, 1, 0.035)
	sb.border_color = Color(1, 1, 1, 0.10)
	sb.set_border_width_all(1)
	sb.set_corner_radius_all(8)
	sb.set_content_margin_all(10)
	card.add_theme_stylebox_override("panel", sb)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 4)
	card.add_child(col)
	var pic := TextureRect.new()
	pic.custom_minimum_size = Vector2(180, 180)
	pic.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	pic.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	col.add_child(pic)
	var exists := bool(it.get("exists", true))
	if not exists:
		var gone := Label.new()
		gone.text = "no longer available"
		gone.add_theme_color_override("font_color", Art.MUTED)
		col.add_child(gone)
	elif _is_video(it):
		var vid := Label.new()
		vid.text = "🎬 " + str(it.get("name", "video"))
		col.add_child(vid)
	else:
		_load_small(str(it.get("url", "")), pic)
	var who := Label.new()
	who.clip_text = true
	who.text = ("to " + ", ".join(PackedStringArray(it.get("to_names", [])))) if it.get("mine", false) else ("from " + str(it.get("from", "")))
	col.add_child(who)
	var when := Label.new()
	when.add_theme_color_override("font_color", Art.MUTED)
	when.add_theme_font_size_override("font_size", 12)
	when.text = _when(it.get("created", 0))
	col.add_child(when)
	if str(it.get("note", "")) != "":
		var note := Label.new()
		note.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		note.text = "“%s”" % str(it["note"]).substr(0, 140)
		col.add_child(note)
	var row := HBoxContainer.new()
	col.add_child(row)
	if exists:
		var open := Button.new()
		open.text = "Open"
		open.pressed.connect(_open.bind(it))
		row.add_child(open)
	if it.get("mine", false):
		var stop := Button.new()
		stop.text = "Stop sharing"
		stop.pressed.connect(_revoke.bind(str(it.get("id", ""))))
		row.add_child(stop)
	return card


static func _is_video(it: Dictionary) -> bool:
	var n := str(it.get("name", "")).to_lower()
	return n.ends_with(".mp4") or n.ends_with(".webm")


static func _when(t) -> String:
	var secs := int(float(t))
	if secs <= 0:
		return ""
	var d := Time.get_datetime_dict_from_unix_time(secs + int(Time.get_time_zone_from_system().get("bias", 0)) * 60)
	return "%04d-%02d-%02d %02d:%02d" % [d.year, d.month, d.day, d.hour, d.minute]


## Fetch a picture and shrink it on a worker thread, so a page of cards never
## stalls the window.
func _load_small(url: String, target: TextureRect, edge := 360) -> void:
	if url == "":
		return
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
		var s := minf(1.0, float(edge) / maxf(w, h))
		if s < 1.0:
			img.resize(maxi(1, int(w * s)), maxi(1, int(h * s)), Image.INTERPOLATE_BILINEAR)
		box["img"] = img
	)
	while not WorkerThreadPool.is_task_completed(task):
		await get_tree().process_frame
	WorkerThreadPool.wait_for_task_completion(task)
	if box.has("img") and is_instance_valid(target):
		target.texture = ImageTexture.create_from_image(box["img"])


func _revoke(id: String) -> void:
	if desk and not await desk.confirm("Stop sharing?", "Stop sharing this picture? It disappears for them right away.", "Stop sharing", "Keep it"):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/shared/revoke", {"id": id})
	if res.ok:
		ForgeApi.notify("Stopped sharing", false)
		reload()
	else:
		ForgeApi.notify(str(res.error), true)


# ── The big view: the picture, its settings, save a copy, download ──────
func _open(it: Dictionary) -> void:
	if _viewer == null:
		_viewer = Window.new()
		_viewer.size = Vector2i(1000, 720)
		_viewer.close_requested.connect(_viewer.hide)
		var split := HBoxContainer.new()
		split.set_anchors_preset(Control.PRESET_FULL_RECT)
		split.add_theme_constant_override("separation", 12)
		_viewer.add_child(split)
		# Mouse wheel up zooms in toward the mouse, down zooms back out to 100 %.
		_viewer_zoom = preload("res://scripts/zoom_view.gd").new()
		_viewer_zoom.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		_viewer_zoom.size_flags_vertical = Control.SIZE_EXPAND_FILL
		split.add_child(_viewer_zoom)
		_viewer_pic = _viewer_zoom.pic
		var side := VBoxContainer.new()
		side.custom_minimum_size = Vector2(320, 0)
		side.add_theme_constant_override("separation", 8)
		split.add_child(side)
		var info_scroll := ScrollContainer.new()
		info_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
		info_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
		side.add_child(info_scroll)
		_viewer_info = Label.new()
		_viewer_info.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_viewer_info.custom_minimum_size = Vector2(300, 0)
		info_scroll.add_child(_viewer_info)
		_viewer_actions = HBoxContainer.new()
		side.add_child(_viewer_actions)
		add_child(_viewer)
	_viewer.title = str(it.get("name", "Shared picture"))
	_viewer_pic.texture = null
	_viewer_zoom.reset()
	for child in _viewer_actions.get_children():
		_viewer_actions.remove_child(child)
		child.free()
	var head := ("to " + ", ".join(PackedStringArray(it.get("to_names", [])))) if it.get("mine", false) else ("from " + str(it.get("from", "")))
	_viewer_info.text = "%s · %s%s\n\n…" % [head, _when(it.get("created", 0)), ("\n\n“%s”" % it["note"]) if str(it.get("note", "")) != "" else ""]
	var dl := Button.new()
	dl.text = "⬇ Download"
	dl.pressed.connect(_download.bind(it))
	_viewer_actions.add_child(dl)
	if not it.get("mine", false) and it.get("can_copy", false):
		var cp := Button.new()
		cp.text = "💾 Save a copy to my gallery"
		cp.pressed.connect(_copy.bind(str(it.get("id", ""))))
		_viewer_actions.add_child(cp)
	_viewer.popup_centered()
	if not _is_video(it):
		_load_small(str(it.get("url", "")), _viewer_pic, 1600)
	var meta: Dictionary = await ForgeApi.request("GET", "/api/shared/meta/" + str(it.get("id", "")).uri_encode(), null, false, 30.0)
	if not is_instance_valid(_viewer_info) or not _viewer.visible:
		return
	var lines: PackedStringArray = [head + " · " + _when(it.get("created", 0))]
	if str(it.get("note", "")) != "":
		lines.append("“%s”" % it["note"])
	lines.append("")
	if meta.ok and meta.json.get("hidden", false):
		lines.append("The sender hid the prompt and settings.")
	elif meta.ok:
		var m: Dictionary = meta.json
		for pair in [["Prompt", "positive"], ["Negative", "negative"], ["Seed", "seed"], ["Model", "checkpoint"], ["Steps", "steps"], ["CFG", "cfg"]]:
			if m.get(pair[1], null) != null and str(m[pair[1]]) != "":
				lines.append("%s: %s" % [pair[0], str(m[pair[1]])])
		if m.get("width") and m.get("height"):
			lines.append("Size: %s×%s" % [m["width"], m["height"]])
		if lines.size() <= 3:
			lines.append("No settings saved for this picture.")
	_viewer_info.text = "\n".join(lines)


func _copy(id: String) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/shared/copy", {"id": id})
	if res.ok:
		ForgeApi.notify("Saved to your gallery as %s" % str(res.json.get("saved_as", "")), false)
	else:
		ForgeApi.notify(str(res.error), true)


func _download(it: Dictionary) -> void:
	var res: Dictionary = await ForgeApi.request("GET", str(it.get("url", "")) + "?download=true", null, true, 300.0)
	if not res.ok:
		ForgeApi.notify("Download failed: %s" % res.error, true)
		return
	_save_bytes = res.bytes
	ForgeApi.aim_save(_save_dialog, str(it.get("name", "shared.png")))
	_save_dialog.popup_centered_ratio(0.7)


func _on_save_path(path: String) -> void:
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		ForgeApi.notify("Could not save %s." % path, true)
		return
	f.store_buffer(_save_bytes)
	f.close()
	ForgeApi.downloaded_to(path)
	ForgeApi.notify("Saved %s" % path, false)


# ── Share pictures (the Gallery's 🤝 Share button opens this) ───────────
## paths: gallery rel_paths. Asks who, note, and the two permissions.
func share_dialog(paths: Array) -> void:
	if paths.is_empty():
		ForgeApi.notify("Tick pictures first.", true)
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/shared/people", null, false, 30.0)
	if not res.ok:
		ForgeApi.notify(str(res.error), true)
		return
	var people: Array = res.json.get("people", [])
	var win := AcceptDialog.new()
	win.title = "🤝 Share %d picture(s)" % paths.size()
	win.ok_button_text = "Share"
	win.add_cancel_button("Cancel")
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 6)
	win.add_child(col)
	var mode := OptionButton.new()
	mode.add_item("Pick people")
	mode.add_item("All users")
	mode.add_item("Everyone")
	col.add_child(mode)
	var ticks: Array = []
	for p in people:
		var t := CheckBox.new()
		t.text = str(p.get("username", "")) + (" (owner)" if p.get("role", "") == "owner" else "")
		t.set_meta("id", str(p.get("id", "")))
		col.add_child(t)
		ticks.append(t)
	if people.is_empty():
		var none := Label.new()
		none.text = "There is nobody else to share with yet."
		none.add_theme_color_override("font_color", Art.MUTED)
		col.add_child(none)
	var note := LineEdit.new()
	note.placeholder_text = "Note (optional)"
	note.max_length = 300
	col.add_child(note)
	var show_prompt := CheckBox.new()
	show_prompt.text = "Show the prompt and settings"
	show_prompt.button_pressed = true
	col.add_child(show_prompt)
	var can_copy := CheckBox.new()
	can_copy.text = "Let them save a copy"
	can_copy.button_pressed = true
	col.add_child(can_copy)
	add_child(win)
	var done := {"ok": false, "closed": false}
	win.confirmed.connect(func():
		done["ok"] = true
		done["closed"] = true
	)
	win.canceled.connect(func():
		done["closed"] = true
	)
	win.popup_centered(Vector2i(420, 0))
	while not done["closed"] and is_instance_valid(win):
		await get_tree().process_frame
	if not done["ok"]:
		win.queue_free()
		return
	var to = ["pick", "users", "everyone"][mode.selected]
	if to == "pick":
		to = []
		for t in ticks:
			if t.button_pressed:
				to.append(t.get_meta("id"))
		if to.is_empty():
			win.queue_free()
			ForgeApi.notify("Pick at least one person.", true)
			return
	var body := {"paths": paths, "to": to, "note": note.text, "show_prompt": show_prompt.button_pressed, "can_copy": can_copy.button_pressed}
	win.queue_free()
	var made: Dictionary = await ForgeApi.request("POST", "/api/shared/create", body)
	if made.ok:
		ForgeApi.notify("Shared %d picture(s)" % int(made.json.get("shared", 0)), false)
	else:
		ForgeApi.notify(str(made.error), true)
