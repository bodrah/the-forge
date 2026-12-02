extends Control
## 🐉 Monster Lab (same as the web tab).
## • Grow videos: pick finished videos, choose how big, queue them (4x-UltraSharp,
##   original sound put back).
## • Grow pictures: stills 2x or 4x, saved next to the old one in detailed/.
## • Mix pictures: 2–5 pictures in, one picture out (Qwen merge).
## • Lab queue: the grow / mix jobs in the one shared line.

const UI = preload("res://scripts/ui_kit.gd")
const Art = preload("res://scripts/forge_art.gd")
const VideoHistory = preload("res://scripts/video_history.gd")
const MODES := [["match", "Match my picture size (832x1216)"], ["2x", "Double it (2x)"], ["4x", "Four times (4x)"]]

var desk: Control
# Sections hidden when their feature is not installed (apply_features).
var _sec_videos: Control
var _sec_pictures: Control
var _sec_mix: Control
var videos: Array = []          # [{key, prompt_id?, path?, file, meta, upload}]
var picked: Dictionary = {}     # key -> true
var pictures: Array = []        # [{path, rel_path, run_id, name}]
var mix_picks: Array = []       # [{path, rel_path, name}]
var _q_busy := false

var mode_opt: OptionButton
var video_list: VBoxContainer
var video_hint: Label
var grow_btn: Button
var show_webp: CheckBox
var pic_scale: OptionButton
var pic_strip: HFlowContainer
var pic_hint: Label
var pic_result: Label
var mix_strip: HFlowContainer
var mix_hint: Label
var mix_text: TextEdit
var mix_qty: SpinBox
var mix_status: Label
var queue_box: VBoxContainer
var queue_hint: Label
var video_dialog: FileDialog
var mix_dialog: FileDialog
var _timer: Timer
var _video_scroll: ScrollContainer
var _pic_btn: Button


func _ready() -> void:
	var form := UI.scroll_form(self)
	form.add_child(UI.hint("Grow finished videos and pictures bigger, or mix pictures into one. Everything joins the one shared line and waits its turn."))

	# ── Lab queue first: what is happening now matters most (same as the web) ──
	var lq := UI.section(form, "Lab queue")
	var r5 := UI.row(lq)
	queue_hint = UI.hint("", false)
	queue_hint.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	r5.add_child(queue_hint)
	r5.add_child(UI.button("Clear finished", _clear_done, "Drop finished grow rows. Nothing still to run is touched."))
	queue_box = VBoxContainer.new()
	queue_box.add_theme_constant_override("separation", 4)
	lq.add_child(queue_box)

	# ── Grow videos ──
	var gv := UI.section(form, "Grow videos")
	_sec_videos = gv.get_parent()
	gv.add_child(UI.hint("Tick finished videos, choose how big, then press Make My Monster Grow. The picture is grown with 4x-UltraSharp and the original sound is put back."))
	var r1 := UI.row(gv, 10)
	r1.add_child(UI.hint("How big", false))
	mode_opt = UI.options(MODES)
	mode_opt.custom_minimum_size = Vector2(300, 0)
	r1.add_child(mode_opt)
	r1.add_child(UI.button("↻ Refresh", reload_videos, "Read the video list again."))
	r1.add_child(UI.button("📤 Upload video…", func(): video_dialog.popup_centered_ratio(0.7), "Grow a video that is not in your library."))
	show_webp = CheckBox.new()
	show_webp.text = "Show webp"
	show_webp.tooltip_text = "Also list animated WebP files."
	show_webp.toggled.connect(func(_on): reload_videos())
	r1.add_child(show_webp)
	_video_scroll = ScrollContainer.new()
	_video_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_video_scroll.custom_minimum_size = Vector2(0, 60)
	gv.add_child(_video_scroll)
	video_list = VBoxContainer.new()
	video_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	video_list.add_theme_constant_override("separation", 2)
	_video_scroll.add_child(video_list)
	var r1b := UI.row(gv, 10)
	r1b.add_child(UI.button("Select all", func():
		for v in videos:
			picked[str(v["key"])] = true
		_paint_videos()
	))
	r1b.add_child(UI.button("Clear", func():
		picked.clear()
		_paint_videos()
	))
	video_hint = UI.hint("nothing picked", false)
	video_hint.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	video_hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	r1b.add_child(video_hint)
	grow_btn = UI.primary(UI.button("🐉 Make My Monster Grow", _grow))
	r1b.add_child(grow_btn)

	# ── Grow pictures ──
	var gp := UI.section(form, "Grow pictures — stills 2× or 4×")
	_sec_pictures = gp.get_parent()
	gp.add_child(UI.hint("The bigger picture is saved next to the old one in outputs/<run>/detailed. The old picture is not changed."))
	pic_strip = HFlowContainer.new()
	pic_strip.add_theme_constant_override("h_separation", 8)
	pic_strip.add_theme_constant_override("v_separation", 8)
	gp.add_child(pic_strip)
	var r2 := UI.row(gp, 10)
	r2.add_child(UI.button("🖼 Use Gallery picks", func(): add_pictures(_gallery_items()), "Add the pictures ticked in the Gallery."))
	r2.add_child(UI.button("✖ Clear", func():
		pictures.clear()
		_paint_pictures()
	))
	pic_hint = UI.hint("nothing picked", false)
	pic_hint.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	pic_hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	r2.add_child(pic_hint)
	pic_scale = UI.options([["2", "Double it (2×)"], ["4", "Four times (4×)"]])
	r2.add_child(pic_scale)
	_pic_btn = UI.primary(UI.button("🔍 Grow these pictures", _grow_pictures))
	r2.add_child(_pic_btn)
	pic_result = UI.hint("")
	pic_result.visible = false
	gp.add_child(pic_result)

	# ── Mix pictures ──
	var mx := UI.section(form, "Mix pictures — up to 5 into one")
	_sec_mix = mx.get_parent()
	mx.add_child(UI.hint("Pick 2 to 5 pictures, then say what to build. Refer to them by number: \"put the woman from picture 1 into the room from picture 2\". Picture 1 sets the shape of the result."))
	mix_strip = HFlowContainer.new()
	mix_strip.add_theme_constant_override("h_separation", 8)
	mix_strip.add_theme_constant_override("v_separation", 8)
	mx.add_child(mix_strip)
	var r3 := UI.row(mx, 10)
	r3.add_child(UI.button("📤 Choose pictures…", func(): mix_dialog.popup_centered_ratio(0.7)))
	r3.add_child(UI.button("🖼 Use Gallery picks", func(): add_mix(_gallery_items())))
	r3.add_child(UI.button("✖ Clear", func():
		mix_picks.clear()
		_paint_mix()
	))
	mix_hint = UI.hint("nothing picked", false)
	mix_hint.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	mix_hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	r3.add_child(mix_hint)
	mix_text = UI.text_box("What should it be? e.g. put the woman from picture 1 into the room from picture 2", 60)
	mx.add_child(mix_text)
	var r4 := UI.row(mx, 10)
	mix_status = UI.status_label()
	r4.add_child(mix_status)
	r4.add_child(UI.hint("How many tries", false))
	mix_qty = UI.spin(1, 8, 1, 1)
	r4.add_child(mix_qty)
	r4.add_child(UI.primary(UI.button("✨ Mix them", _mix)))

	video_dialog = FileDialog.new()
	video_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	video_dialog.access = FileDialog.ACCESS_FILESYSTEM
	video_dialog.use_native_dialog = true
	video_dialog.filters = PackedStringArray(["*.mp4, *.webm, *.mkv, *.mov, *.gif, *.webp ; Videos"])
	video_dialog.files_selected.connect(_upload_videos)
	add_child(video_dialog)
	mix_dialog = FileDialog.new()
	mix_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	mix_dialog.access = FileDialog.ACCESS_FILESYSTEM
	mix_dialog.use_native_dialog = true
	mix_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp ; Pictures"])
	mix_dialog.files_selected.connect(_upload_mix)
	add_child(mix_dialog)
	_timer = Timer.new()
	_timer.wait_time = 5.0
	_timer.timeout.connect(poll_queue)
	add_child(_timer)
	_timer.start()
	_paint_videos()
	_paint_pictures()
	_paint_mix()
	paint_queue({"jobs": []})


func setup(owner: Control) -> void:
	desk = owner


func opened() -> void:
	reload_videos()
	poll_queue()


func _gallery_items() -> Array:
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		var items: Array = desk.gallery_panel.selected_items()
		if items.is_empty():
			ForgeApi.notify("Tick some pictures in the Gallery first.", true)
		return items
	return []


# ── Grow videos ──────────────────────────────────────────────────────────
func reload_videos() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/history?limit=200", null, false, 60.0)
	if not is_inside_tree() or not res.ok:
		return
	var keep: Array = []
	for v in videos:
		if bool(v.get("upload", false)):
			keep.append(v)
	for it in res.json.get("items", []):
		if typeof(it) == TYPE_DICTIONARY and str(it.get("src", "")) != "" and it.get("src") != null:
			keep.append(_video_row(it))
	if show_webp.button_pressed:
		var w: Dictionary = await ForgeApi.request("GET", "/api/video/webp?limit=200&webp=1&video=0", null, false, 60.0)
		if not is_inside_tree():
			return
		if w.ok:
			for it in w.json.get("items", []):
				if typeof(it) == TYPE_DICTIONARY and str(it.get("path", "")) != "":
					keep.append({"key": "path:" + str(it["path"]), "path": str(it["path"]), "file": str(it.get("file", "")), "src": str(it.get("src", "")), "meta": VideoHistory.meta_text(it), "upload": true})
	videos = keep
	_paint_videos()


func _video_row(it: Dictionary) -> Dictionary:
	return {
		"key": "pid:" + str(it.get("prompt_id", "")),
		"prompt_id": str(it.get("prompt_id", "")),
		"file": str(it.get("file", "video")),
		"src": str(it.get("src", "")),
		"meta": VideoHistory.meta_text(it),
		"upload": false,
	}


## From the video history (🐉 button): add it and pick it.
func add_video(it: Dictionary) -> void:
	var row := _video_row(it)
	var found := false
	for v in videos:
		if str(v["key"]) == str(row["key"]):
			found = true
	if not found:
		videos.push_front(row)
	picked[str(row["key"])] = true
	_paint_videos()
	if desk:
		desk._show("grow")
	ForgeApi.notify("Sent to Monster Lab. Pick the size and press Make My Monster Grow.", false)


func _paint_videos() -> void:
	UI.clear(video_list)
	for v in videos:
		var key := str(v["key"])
		var r := UI.row(video_list, 8)
		var cb := CheckBox.new()
		cb.button_pressed = picked.has(key)
		cb.toggled.connect(func(on: bool):
			if on:
				picked[key] = true
			else:
				picked.erase(key)
			_paint_hint()
		)
		r.add_child(cb)
		var l := Label.new()
		l.text = ("📤 " if v.get("upload") else "🎞 ") + str(v["file"])
		l.clip_text = true
		l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		l.tooltip_text = str(v["file"])
		l.mouse_filter = Control.MOUSE_FILTER_PASS
		r.add_child(l)
		var meta := UI.hint(str(v.get("meta", "")), false)
		meta.add_theme_font_size_override("font_size", 13)
		r.add_child(meta)
		if str(v.get("src", "")) != "":
			r.add_child(UI.chip(UI.button("▶ Play", func(): desk.play_video(str(v["src"]), str(v["file"])), "Open it in your video player")))
	if videos.is_empty():
		video_list.add_child(UI.hint("No videos yet. Make some on LTX Anim or Text→Video, or upload one."))
	# The list scrolls inside a box of at most ~8 rows, so 200 videos never push the rest of the page away.
	_video_scroll.custom_minimum_size.y = clampi(maxi(1, videos.size()) * 33 + 4, 40, 300)
	_paint_hint()


func _paint_hint() -> void:
	var n := picked.size()
	video_hint.text = "%d of %d picked" % [n, videos.size()] if n else "nothing picked"
	grow_btn.text = "🐉 Make My Monster Grow" + (" (%d)" % n if n else "")
	grow_btn.disabled = n == 0


func grow_items() -> Array:
	var out: Array = []
	for v in videos:
		if not picked.has(str(v["key"])):
			continue
		if bool(v.get("upload", false)):
			out.append({"path": str(v["path"]), "label": str(v["file"])})
		else:
			out.append({"prompt_id": str(v["prompt_id"]), "label": str(v["file"])})
	return out


func _grow() -> void:
	var items := grow_items()
	if items.is_empty():
		ForgeApi.notify("Pick some videos first.", true)
		return
	grow_btn.disabled = true
	var res: Dictionary = await ForgeApi.request("POST", "/api/upscale/video/add", {"items": items, "mode": UI.meta_of(mode_opt)})
	if not is_inside_tree():
		return
	grow_btn.disabled = false
	if not res.ok:
		ForgeApi.notify("Could not queue: %s" % res.error, true)
		return
	var n: int = (res.json.get("added", []) as Array).size()
	var errs: Array = res.json.get("errors", [])
	if n:
		picked.clear()
		_paint_videos()
		ForgeApi.notify("%d video%s queued to grow" % [n, "" if n == 1 else "s"], false)
	if not errs.is_empty():
		ForgeApi.notify("\n".join(PackedStringArray(errs)), true)
	poll_queue()
	if desk:
		desk.request_refresh()


func _upload_videos(paths: PackedStringArray) -> void:
	var files: Array = []
	for p in paths:
		var bytes := FileAccess.get_file_as_bytes(p)
		if not bytes.is_empty():
			files.append({"name": p.get_file(), "bytes": bytes, "mime": "video/mp4" if p.get_extension().to_lower() == "mp4" else "application/octet-stream"})
	if files.is_empty():
		return
	video_hint.text = "Uploading %d video(s)…" % files.size()
	var form: Dictionary = ForgeApi.multipart(files, "files")
	var res: Dictionary = await ForgeApi.request_raw("POST", "/api/upscale/video/upload", form["body"], form["content_type"], 1800.0)
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Upload failed: %s" % res.error, true)
		_paint_hint()
		return
	for it in res.json.get("items", []):
		if typeof(it) != TYPE_DICTIONARY:
			continue
		var key := "path:" + str(it.get("path", ""))
		videos.push_front({"key": key, "path": str(it.get("path", "")), "file": str(it.get("filename", "")), "meta": "%s · %sf · %sfps" % [str(it.get("size", "")), str(it.get("frames", "")).trim_suffix(".0"), str(it.get("fps", ""))], "upload": true, "src": ""})
		picked[key] = true
	var errs: Array = res.json.get("errors", [])
	if not errs.is_empty():
		ForgeApi.notify("\n".join(PackedStringArray(errs)), true)
	_paint_videos()


# ── Grow pictures ────────────────────────────────────────────────────────
func add_pictures(items: Array) -> void:
	for it in items:
		if typeof(it) != TYPE_DICTIONARY or str(it.get("path", "")) == "":
			continue
		var dup := false
		for p in pictures:
			if str(p["path"]) == str(it["path"]):
				dup = true
		if not dup:
			pictures.append({"path": str(it["path"]), "rel_path": str(it.get("rel_path", "")), "run_id": str(it.get("run_id", "")) if it.get("run_id") != null else "", "name": str(it.get("filename", ""))})
	_paint_pictures()


func _paint_pictures() -> void:
	_paint_strip(pic_strip, pictures, func(i: int):
		pictures.remove_at(i)
		_paint_pictures()
	)
	pic_hint.text = "%d picture(s) picked" % pictures.size() if pictures.size() else "nothing picked — tick pictures in the Gallery, then 🖼 Use Gallery picks"
	_pic_btn.disabled = pictures.is_empty()
	pic_strip.visible = not pictures.is_empty()


func _paint_strip(strip: HFlowContainer, rows: Array, remove: Callable, numbered := false) -> void:
	UI.clear(strip)
	for i in rows.size():
		var p: Dictionary = rows[i]
		var tile := UI.pick_tile(110, str(p.get("name", p.get("path", ""))), false, ("%d" % (i + 1)) if numbered else "", remove.bind(i))
		strip.add_child(tile)
		var key := str(p.get("rel_path", ""))
		UI.load_thumb(key if key != "" else str(p.get("path", "")), tile.get_node("Pic") as TextureRect, 256)


func _grow_pictures() -> void:
	if pictures.is_empty():
		ForgeApi.notify("Pick a picture first.", true)
		return
	var items: Array = []
	for p in pictures:
		items.append({"path": str(p["path"]), "run_id": str(p.get("run_id", ""))})
	var res: Dictionary = await ForgeApi.request("POST", "/api/upscale/image/add", {"scale": float(UI.meta_of(pic_scale)), "items": items})
	if not is_inside_tree():
		return
	if not res.ok:
		pic_result.text = "❌ Could not queue: %s" % res.error
		return
	var n: int = (res.json.get("added", []) as Array).size()
	var errs: Array = res.json.get("errors", [])
	var lines: PackedStringArray = []
	if n:
		lines.append("✅ %d added to the line. Watch them in the Lab queue below." % n)
		var failed: Array = []
		for e in errs:
			failed.append(str(e).split(":")[0])
		var keep: Array = []
		for p in pictures:
			if failed.has(str(p["path"]).get_file()):
				keep.append(p)
		pictures = keep
		_paint_pictures()
	for e in errs:
		lines.append("❌ " + str(e))
	pic_result.text = "\n".join(lines)
	pic_result.visible = not lines.is_empty()
	poll_queue()


# ── Mix pictures ─────────────────────────────────────────────────────────
func add_mix(items: Array) -> void:
	for it in items:
		if mix_picks.size() >= 5:
			ForgeApi.notify("At most 5 pictures.", true)
			break
		if typeof(it) == TYPE_DICTIONARY and str(it.get("path", "")) != "":
			mix_picks.append({"path": str(it["path"]), "rel_path": str(it.get("rel_path", "")), "name": str(it.get("filename", it.get("display_name", "")))})
	_paint_mix()


func _paint_mix() -> void:
	_paint_strip(mix_strip, mix_picks, func(i: int):
		mix_picks.remove_at(i)
		_paint_mix()
	, true)
	mix_hint.text = "%d of 5 picked" % mix_picks.size() if mix_picks.size() else "nothing picked"
	mix_strip.visible = not mix_picks.is_empty()


func _upload_mix(paths: PackedStringArray) -> void:
	var files: Array = []
	for p in paths:
		var bytes := FileAccess.get_file_as_bytes(p)
		if not bytes.is_empty():
			files.append({"name": p.get_file(), "bytes": bytes, "mime": ForgeApi.mime_for(p.get_file())})
	if files.is_empty():
		return
	mix_status.text = "Uploading…"
	var form: Dictionary = ForgeApi.multipart(files, "files")
	var res: Dictionary = await ForgeApi.request_raw("POST", "/api/edit/upload", form["body"], form["content_type"], 600.0)
	if not is_inside_tree():
		return
	mix_status.text = ""
	if not res.ok:
		ForgeApi.notify("Upload failed: %s" % res.error, true)
		return
	add_mix(res.json.get("items", []))


func _mix() -> void:
	var text := mix_text.text.strip_edges()
	if mix_picks.size() < 2:
		ForgeApi.notify("Pick at least 2 pictures.", true)
		return
	if text == "":
		ForgeApi.notify("Say what to build from them.", true)
		return
	var paths: Array = []
	for p in mix_picks:
		paths.append(str(p["path"]))
	var res: Dictionary = await ForgeApi.request("POST", "/api/merge/run", {"paths": paths, "instruction": text, "qty": int(mix_qty.value)})
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Mix failed: %s" % res.error, true)
		return
	mix_status.text = "Queued (%s): %d in, 1 out." % [str(res.json.get("job_id", "")), paths.size()]
	ForgeApi.notify("Mix queued", false)
	if desk:
		desk.request_refresh()


# ── Lab queue ────────────────────────────────────────────────────────────
func poll_queue() -> void:
	if _q_busy or not is_visible_in_tree() or not ForgeApi.has_session():
		return
	_q_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/upscale/video/queue", null, false, 30.0)
	_q_busy = false
	if not is_inside_tree() or not res.ok:
		return
	paint_queue(res.json)


func paint_queue(snap: Dictionary) -> void:
	var jobs: Array = snap.get("jobs", []) if typeof(snap.get("jobs")) == TYPE_ARRAY else []
	var rank := {"running": 0, "queued": 1}
	var order: Array = []
	for i in jobs.size():
		order.append([int(rank.get(str(jobs[i].get("status", "")), 2)), i if int(rank.get(str(jobs[i].get("status", "")), 2)) < 2 else -i, jobs[i]])
	order.sort_custom(func(a, b): return a[0] < b[0] or (a[0] == b[0] and a[1] < b[1]))
	queue_hint.text = ("%d waiting%s%s" % [int(snap.get("queued", 0)), " · one running" if snap.get("busy") else "", " · the line is paused" if snap.get("paused") else ""]) if not jobs.is_empty() else ""
	UI.clear(queue_box)
	if jobs.is_empty():
		queue_box.add_child(UI.hint("Nothing growing or mixing right now."))
		return
	for o in order.slice(0, 60):
		var j: Dictionary = o[2]
		var st := str(j.get("status", ""))
		var row := PanelContainer.new()
		var box := StyleBoxFlat.new()
		box.bg_color = Color(1, 1, 1, 0.035) if st != "running" else Color(0.6, 0.9, 0.17, 0.10)
		box.set_corner_radius_all(6)
		box.content_margin_left = 10
		box.content_margin_right = 6
		box.content_margin_top = 4
		box.content_margin_bottom = 4
		row.add_theme_stylebox_override("panel", box)
		queue_box.add_child(row)
		var r := UI.row(row, 8)
		var icon: String = str({"running": "⏳", "queued": "🕒", "done": "✅", "error": "❌", "cancelled": "✖"}.get(st, "•"))
		var l := Label.new()
		var label := str(j.get("label", j.get("id", "")))
		var dims := ""
		if j.get("from") != null and j.get("to") != null and label.find("→") < 0 and label.find("->") < 0:
			dims = "  %s → %s" % [str(j["from"]), str(j["to"])]
		l.text = "%s  %s%s" % [icon, label, dims]
		l.clip_text = true
		l.tooltip_text = label
		l.mouse_filter = Control.MOUSE_FILTER_PASS
		l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		r.add_child(l)
		if j.get("error"):
			var e := Label.new()
			e.text = str(j["error"]).left(60)
			e.add_theme_color_override("font_color", Art.DANGER)
			r.add_child(e)
		var out := str(j.get("out", "")) if j.get("out") != null else ""
		if st == "done" and out != "" and str(j.get("kind", "")) == "grow":
			r.add_child(UI.chip(UI.button("▶ Play", func(): desk.play_video("/api/file?path=%s" % out.uri_encode(), out.get_file()), "Open it in your video player")))
		if st == "queued" or st == "running":
			var id := str(j.get("id", ""))
			r.add_child(UI.danger(UI.button("✖ Cancel", func(): _cancel(id))))


func _cancel(id: String) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/upscale/video/cancel", {"id": id})
	ForgeApi.notify("Cancelled" if res.ok else "Cancel failed: %s" % res.error, not res.ok)
	poll_queue()


func _clear_done() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/upscale/video/clear", {})
	ForgeApi.notify("Removed %d finished row(s)" % int(res.json.get("removed", 0)) if res.ok else "Clear failed: %s" % res.error, not res.ok)
	poll_queue()


## Optional features: growing needs the upscaler, mixing needs picture editing.
func apply_features() -> void:
	var gate = preload("res://scripts/feature_gate.gd")
	for pair in [[_sec_videos, "upscale"], [_sec_pictures, "upscale"], [_sec_mix, "edit"]]:
		if pair[0]:
			(pair[0] as Control).visible = gate.on(str(pair[1]))
