extends VBoxContainer
## Video history (shared by LTX Anim and Text→Video, same list as the web).
## Every row: ▶ Play (opens your own video player), ⬇ Download, 📋 Copy prompt,
## 🐉 To Monster Lab, Remove from history, Destroy file.

const Art = preload("res://scripts/forge_art.gd")

var desk: Control
var rows_box: VBoxContainer
var count_label: Label
var _sig := ""
var _busy := false
var _save_dialog: FileDialog
var _save_bytes := PackedByteArray()
var items: Array = []
var show_webp: CheckBox


func _ready() -> void:
	add_theme_constant_override("separation", 6)
	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	add_child(head)
	head.add_child(Art.heading("History", 16))
	var refresh := Button.new()
	refresh.text = "↻ Refresh"
	refresh.pressed.connect(func(): reload(true))
	head.add_child(refresh)
	show_webp = CheckBox.new()
	show_webp.text = "Show webp"
	show_webp.tooltip_text = "Also list animated WebP files (found on disk, not in the history database)."
	show_webp.toggled.connect(func(_on): reload(true))
	head.add_child(show_webp)
	count_label = Label.new()
	count_label.add_theme_color_override("font_color", Art.MUTED)
	head.add_child(count_label)
	var hint := Label.new()
	hint.text = "Every video, newest first. ▶ Play opens the clip in your own video player."
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hint.add_theme_color_override("font_color", Art.MUTED)
	add_child(hint)
	rows_box = VBoxContainer.new()
	rows_box.add_theme_constant_override("separation", 4)
	add_child(rows_box)
	_save_dialog = FileDialog.new()
	_save_dialog.file_mode = FileDialog.FILE_MODE_SAVE_FILE
	_save_dialog.access = FileDialog.ACCESS_FILESYSTEM
	_save_dialog.use_native_dialog = true
	_save_dialog.file_selected.connect(_on_save_path)
	add_child(_save_dialog)


func reload(force := false) -> void:
	if _busy:
		return
	_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/history?limit=200", null, false, 60.0)
	_busy = false
	if not is_inside_tree():
		return
	if not res.ok:
		count_label.text = "History error: %s" % res.error
		return
	var rows: Array = res.json.get("items", []) if typeof(res.json.get("items")) == TYPE_ARRAY else []
	if show_webp.button_pressed:
		var w: Dictionary = await ForgeApi.request("GET", "/api/video/webp?limit=200&webp=1&video=0", null, false, 60.0)
		if not is_inside_tree():
			return
		if w.ok and typeof(w.json.get("items")) == TYPE_ARRAY:
			rows = merge_webp(rows, w.json["items"])
	paint(rows, force)


## History rows + animated WebP rows, newest first.
static func merge_webp(rows: Array, webps: Array) -> Array:
	var out: Array = rows.duplicate()
	out.append_array(webps)
	out.sort_custom(func(a, b): return float(a.get("finished_ts", 0) if a.get("finished_ts") != null else 0) > float(b.get("finished_ts", 0) if b.get("finished_ts") != null else 0))
	return out


func paint(rows: Array, force := false) -> void:
	var sig := ""
	for it in rows:
		sig += "%s|%s\n" % [str(it.get("prompt_id", "")), str(it.get("src", ""))]
	count_label.text = "%d video%s" % [rows.size(), "" if rows.size() == 1 else "s"]
	if sig == _sig and not force and rows_box.get_child_count() > 0:
		return
	_sig = sig
	items = rows
	for child in rows_box.get_children():
		rows_box.remove_child(child)
		child.queue_free()
	if rows.is_empty():
		var none := Label.new()
		none.text = "No videos logged yet."
		none.add_theme_color_override("font_color", Art.MUTED)
		rows_box.add_child(none)
		return
	for it in rows:
		if typeof(it) == TYPE_DICTIONARY:
			rows_box.add_child(_row(it))


static func meta_text(it: Dictionary) -> String:
	var bits: PackedStringArray = []
	if it.get("size") != null and str(it["size"]) != "":
		bits.append(str(it["size"]))
	if it.get("fps") != null:
		bits.append("%sfps" % str(it["fps"]).trim_suffix(".0"))
	if it.get("frames") != null:
		bits.append("%sf" % str(it["frames"]).trim_suffix(".0"))
	var rs = it.get("render_s")
	if rs != null:
		var s := int(float(rs))
		bits.append("⏱%d:%02d" % [s / 60, s % 60])
	if it.get("finished_ts") != null:
		bits.append(Time.get_datetime_string_from_unix_time(int(float(it["finished_ts"])) + _tz_bias_s(), true))
	return " · ".join(bits)


static func _tz_bias_s() -> int:
	return int(Time.get_time_zone_from_system().get("bias", 0)) * 60


func _row(it: Dictionary) -> Control:
	var panel := PanelContainer.new()
	var box := StyleBoxFlat.new()
	box.bg_color = Color(1, 1, 1, 0.03)
	box.set_corner_radius_all(6)
	box.set_content_margin_all(6)
	panel.add_theme_stylebox_override("panel", box)
	var col := VBoxContainer.new()
	panel.add_child(col)
	var top := HBoxContainer.new()
	top.add_theme_constant_override("separation", 6)
	col.add_child(top)
	var title := Label.new()
	title.text = "🎞 %s" % str(it.get("file", "video"))
	title.clip_text = true
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top.add_child(title)
	var exists := str(it.get("src", "")) != "" and it.get("src") != null
	var play := _btn("▶ Play", func(): desk.play_video(str(it.get("src", "")), str(it.get("file", "video.mp4"))))
	play.disabled = not exists
	top.add_child(play)
	var dl := _btn("⬇", func(): _download(it), "Download")
	dl.disabled = not exists
	top.add_child(dl)
	top.add_child(_btn("📋", func(): _copy_prompt(it), "Copy the prompt"))
	if desk and desk.get("grow_panel") != null:
		var lab := _btn("🐉", func(): desk.grow_panel.add_video(it), "Send to Monster Lab (make it bigger / smoother)")
		lab.disabled = not exists
		top.add_child(lab)
	if not bool(it.get("webp", false)):
		top.add_child(_btn("Remove", func(): _remove(it), "Take it off this list. The file stays."))
	var kill := _btn("🗑", func(): _destroy(it), "Destroy the file (it goes to the Spawning Pool)")
	kill.theme_type_variation = "DangerButton"
	top.add_child(kill)
	var meta := Label.new()
	meta.text = meta_text(it) + ("" if exists else " · file missing")
	meta.add_theme_color_override("font_color", Art.MUTED if exists else Art.DANGER)
	meta.add_theme_font_size_override("font_size", 12)
	col.add_child(meta)
	var p := str(it.get("prompt", "")) if it.get("prompt") != null else ""
	if p != "":
		var pl := Label.new()
		pl.text = p.left(220) + ("…" if p.length() > 220 else "")
		pl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		pl.add_theme_font_size_override("font_size", 12)
		col.add_child(pl)
	return panel


func _btn(text: String, cb: Callable, tip := "") -> Button:
	var b := Button.new()
	b.text = text
	b.tooltip_text = tip
	b.pressed.connect(cb)
	return b


func _download(it: Dictionary) -> void:
	var res: Dictionary = await ForgeApi.request("GET", str(it.get("src", "")) + "&download=1", null, true, 900.0)
	if not res.ok:
		ForgeApi.notify("Download failed: %s" % res.error, true)
		return
	_save_bytes = res.bytes
	ForgeApi.aim_save(_save_dialog, str(it.get("file", "video.mp4")))
	_save_dialog.popup_centered_ratio(0.7)


func _on_save_path(path: String) -> void:
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		ForgeApi.notify("Could not save %s." % path, true)
		return
	f.store_buffer(_save_bytes)
	f.close()
	ForgeApi.downloaded_to(path)
	_save_bytes = PackedByteArray()
	ForgeApi.notify("Saved %s" % path, false)


func _copy_prompt(it: Dictionary) -> void:
	var text := ""
	var path := str(it.get("path", "")) if it.get("path") != null else ""
	if path != "":
		var res: Dictionary = await ForgeApi.request("GET", "/api/gallery/prompt-fields?path=%s" % path.uri_encode(), null, false, 20.0)
		if res.ok:
			text = str(res.json.get("positive", "")).strip_edges()
	if text == "" and it.get("prompt") != null:
		text = str(it["prompt"]).strip_edges()
	if text == "":
		ForgeApi.notify("No prompt saved for that clip.", true)
		return
	DisplayServer.clipboard_set(text)
	ForgeApi.notify("Prompt copied", false)


func _remove(it: Dictionary) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/history/remove", {"prompt_id": str(it.get("prompt_id", ""))})
	if not res.ok:
		ForgeApi.notify("Remove failed: %s" % res.error, true)
		return
	reload(true)


func _destroy(it: Dictionary) -> void:
	if desk and not await desk.confirm_destroy("Destroy this video?", "%s\nIt goes to the Spawning Pool. You can bring it back from the Vault." % str(it.get("file", ""))):
		return
	var res: Dictionary
	if bool(it.get("webp", false)):
		res = await ForgeApi.request("POST", "/api/video/webp/delete", {"path": str(it.get("path", ""))})
	else:
		res = await ForgeApi.request("POST", "/api/ltx/history/delete", {"prompt_id": str(it.get("prompt_id", ""))})
	if not res.ok:
		ForgeApi.notify("Destroy failed: %s" % res.error, true)
		return
	ForgeApi.notify("Video destroyed", false)
	reload(true)
