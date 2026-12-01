extends Control
## 🎬 Storyboard (same as the web tab): a short plot in, one movie out.
## 1. The idea → Qwen writes the plot and one prompt per scene (renders nothing).
## 2. Edit anything, pick the boxes and the scene-1 model, then START.
## The Forge renders scene 1's still (or uses your picture), chains the clips
## and joins them into one movie. Watch it under "Making it now".
## The app starts the movie at once (no "hold"): a hold could pause your line.

const UI = preload("res://scripts/ui_kit.gd")
const Art = preload("res://scripts/forge_art.gd")
const LoraPicker = preload("res://scripts/lora_picker.gd")
const PromptPicker = preload("res://scripts/prompt_picker.gd")
const SECTION := "storyboard"

var desk: Control
var style_picker: HBoxContainer
var image_path := ""
var _last_plot := ""
var live_id := ""
var _filling := false
var _live_busy := false
var _live_sig := ""

var idea: TextEdit
var image_label: Label
var image_pic: TextureRect
var _frame_plus: Label
var scenes_spin: SpinBox
var seconds_spin: SpinBox
var nsfw: CheckBox
var write_btn: Button
var rewrite_btn: Button
var write_hint: Label
var plot: TextEdit
var prompts_box: VBoxContainer
var img_box: OptionButton
var vid_box: OptionButton
var ckpt: OptionButton
var loras: VBoxContainer
var start_btn: Button
var start_hint: Label
var live_card: VBoxContainer
var live_title: Label
var live_step: Label
var live_rows: VBoxContainer
var stories_box: VBoxContainer
var file_dialog: FileDialog
var _timer: Timer


func _ready() -> void:
	var form := UI.scroll_form(self)
	style_picker = PromptPicker.new("still")
	form.add_child(style_picker)
	# 1 · The idea
	var s1 := UI.section(form, "1 · The idea")
	idea = UI.text_box("Three sentences of plot. Or leave it thin and let Qwen invent.", 80)
	idea.text_changed.connect(_save)
	s1.add_child(idea)
	var irow := UI.row(s1)
	var frame := UI.picture_frame(84, "The first frame (optional)")
	irow.add_child(frame)
	image_pic = frame.get_node("Pic") as TextureRect
	_frame_plus = Label.new()
	_frame_plus.text = "＋"
	_frame_plus.add_theme_font_size_override("font_size", 30)
	_frame_plus.add_theme_color_override("font_color", Art.MUTED)
	_frame_plus.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_frame_plus.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_frame_plus.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(_frame_plus)
	var icol := VBoxContainer.new()
	irow.add_child(icol)
	image_label = UI.hint("Starting image (optional): blank = the Forge renders scene 1.")
	icol.add_child(image_label)
	var ibtns := UI.row(icol)
	ibtns.add_child(UI.button("🖼 Gallery pick", _image_from_gallery, "Use the first picture ticked in the Gallery as the first frame."))
	ibtns.add_child(UI.button("📤 Upload…", func(): file_dialog.popup_centered_ratio(0.7)))
	ibtns.add_child(UI.button("✖ Clear", func(): set_image("")))
	var opts := UI.flow(s1)
	scenes_spin = UI.spin(1, 12, 1, 6)
	scenes_spin.value_changed.connect(func(_v):
		_build_prompts(int(scenes_spin.value), scene_prompts())
		_save()
	)
	UI.labeled(opts, "Scenes", scenes_spin)
	seconds_spin = UI.spin(2, 10, 1, 10)
	seconds_spin.value_changed.connect(func(_v): _save())
	UI.labeled(opts, "Seconds each", seconds_spin)
	nsfw = CheckBox.new()
	nsfw.text = "NSFW"
	nsfw.toggled.connect(func(_on): _save())
	UI.labeled(opts, " ", nsfw)
	var wrow := UI.row(s1)
	write_btn = UI.primary(UI.button("✍ Write it", func(): _write(false)))
	wrow.add_child(write_btn)
	rewrite_btn = UI.button("↻ Different take", func(): _write(true), "Ask Qwen for a different plot.")
	rewrite_btn.visible = false
	wrow.add_child(rewrite_btn)
	wrow.add_child(UI.button("🆕 New story", _new_story, "Wipe the idea, plot, scenes and picture."))
	write_hint = UI.status_label()
	wrow.add_child(write_hint)

	# 2 · Scenes
	var s2 := UI.section(form, "2 · Scenes — edit anything, nothing renders yet")
	s2.add_child(UI.hint("The plot"))
	plot = UI.text_box("", 90)
	plot.text_changed.connect(_save)
	s2.add_child(plot)
	prompts_box = VBoxContainer.new()
	prompts_box.add_theme_constant_override("separation", 6)
	s2.add_child(prompts_box)
	var boxes := UI.flow(s2)
	img_box = OptionButton.new()
	img_box.item_selected.connect(func(_i): _save())
	UI.labeled(boxes, "Scene 1 still — image box", img_box)
	ckpt = OptionButton.new()
	ckpt.custom_minimum_size = Vector2(280, 0)
	ckpt.clip_text = true
	ckpt.item_selected.connect(func(_i):
		_save()
		_reload_loras()
	)
	UI.labeled(boxes, "Scene 1 model", ckpt)
	vid_box = OptionButton.new()
	vid_box.item_selected.connect(func(_i): _save())
	UI.labeled(boxes, "All clips — video box (the NSFW tick picks the model)", vid_box)
	s2.add_child(UI.hint("Scene 1 LoRAs"))
	loras = LoraPicker.new()
	loras.changed.connect(_save)
	s2.add_child(loras)
	var srow := UI.row(s2)
	start_btn = UI.primary(UI.button("▶ START — add the movie to the queue", _start))
	srow.add_child(start_btn)
	start_hint = UI.status_label()
	srow.add_child(start_hint)

	# Making it now
	live_card = UI.section(form, "Making it now")
	live_card.get_parent().visible = false
	live_title = UI.hint("")
	live_card.add_child(live_title)
	live_step = Label.new()
	live_card.add_child(live_step)
	live_rows = VBoxContainer.new()
	live_card.add_child(live_rows)

	# Stories
	var s3 := UI.section(form, "Stories")
	var hrow := UI.row(s3)
	hrow.add_child(UI.button("↻ Refresh", refresh_stories))
	stories_box = VBoxContainer.new()
	stories_box.add_theme_constant_override("separation", 4)
	s3.add_child(stories_box)

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp ; Pictures"])
	file_dialog.file_selected.connect(_upload)
	add_child(file_dialog)
	_timer = Timer.new()
	_timer.wait_time = 5.0
	_timer.timeout.connect(_poll_live)
	add_child(_timer)
	_timer.start()
	_restore()


func setup(owner: Control) -> void:
	desk = owner


func opened() -> void:
	style_picker.refresh()
	if desk and desk.conjure:
		var c = desk.conjure
		_filling = true
		UI.copy_models(c.checkpoints, ckpt, "— box default —", str(_field("ckpt", "")) if ckpt.item_count == 0 else "")
		UI.copy_boxes(c._instances, img_box, str(_field("img_box", "")) if img_box.item_count == 0 else "")
		UI.copy_boxes(c._instances, vid_box, str(_field("vid_box", "")) if vid_box.item_count == 0 else "")
		_filling = false
		_reload_loras()
	refresh_stories()
	_poll_live()


func _reload_loras() -> void:
	if desk == null or desk.conjure == null:
		return
	var m := UI.meta_of(ckpt)
	if m == "":
		m = desk.conjure._checkpoint()
	var box := UI.meta_of(img_box)
	loras.load_for(m, desk.conjure.arch_by_name, ("&instance=" + box.uri_encode()) if box != "" else "")


# ── Draft (kept between runs, like the web) ──────────────────────────────
func _field(key: String, fallback = ""):
	var f = ForgeApi.section_pref(SECTION, "draft", {})
	return f.get(key, fallback) if typeof(f) == TYPE_DICTIONARY else fallback


func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "draft", {
		"idea": idea.text, "image": image_path, "scenes": scenes_spin.value,
		"seconds": seconds_spin.value, "nsfw": nsfw.button_pressed, "plot": plot.text,
		"prompts": scene_prompts(), "ckpt": UI.meta_of(ckpt), "img_box": UI.meta_of(img_box),
		"vid_box": UI.meta_of(vid_box), "loras": loras.loras, "last_plot": _last_plot,
	})


func _restore() -> void:
	_filling = true
	idea.text = str(_field("idea", ""))
	scenes_spin.value = float(_field("scenes", 6))
	seconds_spin.value = float(_field("seconds", 10))
	nsfw.button_pressed = bool(_field("nsfw", false))
	plot.text = str(_field("plot", ""))
	_last_plot = str(_field("last_plot", ""))
	var pr = _field("prompts", [])
	_build_prompts(int(scenes_spin.value), pr if typeof(pr) == TYPE_ARRAY else [])
	loras.set_loras(_field("loras", []))
	rewrite_btn.visible = _last_plot != ""
	_filling = false
	set_image(str(_field("image", "")), false)


func _new_story() -> void:
	if desk and not await desk.confirm("🆕 New story", "Clear the idea, plot, all scene prompts and the picture?", "Clear it"):
		return
	_filling = true
	idea.text = ""
	plot.text = ""
	_last_plot = ""
	_build_prompts(int(scenes_spin.value), [])
	rewrite_btn.visible = false
	_filling = false
	set_image("")
	write_hint.text = "Cleared. Start fresh."


func scene_prompts() -> Array:
	var out: Array = []
	if prompts_box == null:
		return out
	for child in prompts_box.get_children():
		if child.is_queued_for_deletion():
			continue
		var t := child.find_child("Prompt", true, false) as TextEdit
		if t:
			out.append(t.text)
	return out


func _build_prompts(n: int, texts: Array) -> void:
	UI.clear(prompts_box)
	for i in n:
		var col := VBoxContainer.new()
		var l := Label.new()
		l.text = "Scene %d" % (i + 1)
		l.add_theme_color_override("font_color", Art.MUTED)
		col.add_child(l)
		var t := UI.text_box("Scene %d prompt (Qwen writes it, or type your own)" % (i + 1), 64)
		t.name = "Prompt"
		t.text = str(texts[i]) if i < texts.size() else ""
		t.text_changed.connect(_save)
		col.add_child(t)
		prompts_box.add_child(col)


# ── Starting image ───────────────────────────────────────────────────────
func set_image(path: String, save := true) -> void:
	image_path = path
	image_pic.texture = null
	_frame_plus.visible = path == ""
	if path == "":
		image_label.text = "Starting image (optional): blank = the Forge renders scene 1."
	else:
		image_label.text = "Starting image: %s" % path.get_file()
		UI.load_thumb(path, image_pic, 256)
	if save:
		_save()


func _image_from_gallery() -> void:
	var items: Array = []
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		items = desk.gallery_panel.selected_items()
	if items.is_empty():
		ForgeApi.notify("Tick a picture in the Gallery first.", true)
		return
	set_image(str(items[0].get("path", "")))


func _upload(path: String) -> void:
	var bytes := FileAccess.get_file_as_bytes(path)
	if bytes.is_empty():
		ForgeApi.notify("Could not read %s." % path.get_file(), true)
		return
	var form: Dictionary = ForgeApi.multipart([{"name": path.get_file(), "bytes": bytes, "mime": ForgeApi.mime_for(path.get_file())}], "files")
	var res: Dictionary = await ForgeApi.request_raw("POST", "/api/edit/upload", form["body"], form["content_type"], 600.0)
	if not is_inside_tree():
		return
	var items = res.json.get("items", []) if res.ok else []
	if not res.ok or typeof(items) != TYPE_ARRAY or items.is_empty():
		ForgeApi.notify("Upload failed: %s" % res.error, true)
		return
	set_image(str(items[0].get("path", "")))


# ── Stage 1: write ───────────────────────────────────────────────────────
func write_body(rewrite: bool) -> Dictionary:
	return {
		"idea": idea.text.strip_edges(),
		"image_path": image_path if image_path != "" else null,
		"scenes": int(scenes_spin.value),
		"seconds": int(seconds_spin.value),
		"nsfw": nsfw.button_pressed,
		"previous_plot": _last_plot if rewrite and _last_plot != "" else null,
	}


func _write(rewrite: bool) -> void:
	if idea.text.strip_edges() == "" and image_path == "":
		ForgeApi.notify("Give me an idea, a picture, or both.", true)
		return
	write_btn.disabled = true
	rewrite_btn.disabled = true
	write_hint.text = "Qwen is writing… this takes a minute or two."
	var res: Dictionary = await ForgeApi.request("POST", "/api/storyboard/write", write_body(rewrite), false, 900.0)
	if not is_inside_tree():
		return
	write_btn.disabled = false
	rewrite_btn.disabled = false
	if not res.ok:
		write_hint.text = "✗ %s" % res.error
		return
	apply_written(res.json)
	write_hint.text = "Review below. Edit anything."


func apply_written(out: Dictionary) -> void:
	_filling = true
	plot.text = str(out.get("plot", ""))
	_last_plot = plot.text
	var pr = out.get("prompts", [])
	pr = pr if typeof(pr) == TYPE_ARRAY else []
	scenes_spin.set_value_no_signal(maxf(1.0, float(pr.size())))
	_build_prompts(pr.size(), pr)
	rewrite_btn.visible = true
	_filling = false
	_save()


# ── Stage 2: start ───────────────────────────────────────────────────────
func start_body() -> Dictionary:
	var prompts: Array = []
	for p in scene_prompts():
		if str(p).strip_edges() != "":
			prompts.append(str(p).strip_edges())
	var ck := UI.meta_of(ckpt)
	var ib := UI.meta_of(img_box)
	var vb := UI.meta_of(vid_box)
	return {
		"plot": plot.text.strip_edges(),
		"prompts": prompts,
		"image_path": image_path if image_path != "" else null,
		"image_instance": ib if ib != "" else null,
		"video_instance": vb if vb != "" else null,
		"seconds": int(seconds_spin.value),
		"nsfw": nsfw.button_pressed,
		"upscale": "",
		"hold": false,
		"checkpoint": ck if ck != "" else null,
		"extra_lora_names": loras.names(),
		"face_redraw": false,
	}


func _start() -> void:
	var body := start_body()
	if str(body["plot"]) == "" or (body["prompts"] as Array).is_empty():
		ForgeApi.notify("Write the plot and the scene prompts first (✍ Write it).", true)
		return
	start_btn.disabled = true
	start_hint.text = "Queueing…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/storyboard/start", body)
	if not is_inside_tree():
		return
	start_btn.disabled = false
	if not res.ok:
		start_hint.text = "✗ %s" % res.error
		return
	live_id = str(res.json.get("story_id", ""))
	start_hint.text = "Queued as %s (%d job(s) ahead)." % [live_id, int(res.json.get("position", 0))]
	ForgeApi.notify("Movie queued", false)
	_live_sig = ""
	_poll_live()
	refresh_stories()
	if desk:
		desk.request_refresh()


# ── Making it now ────────────────────────────────────────────────────────
func _poll_live() -> void:
	if _live_busy or not is_visible_in_tree() or not ForgeApi.has_session():
		return
	_live_busy = true
	if live_id == "":
		var st: Dictionary = await ForgeApi.request("GET", "/api/storyboard/stories", null, false, 20.0)
		if st.ok:
			for s in st.json.get("stories", []):
				if typeof(s) == TYPE_DICTIONARY and str(s.get("status", "")) in ["running", "queued"]:
					live_id = str(s.get("id", ""))
					break
	if live_id == "":
		_live_busy = false
		live_card.get_parent().visible = false
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/storyboard/progress?story_id=%s" % live_id.uri_encode(), null, false, 20.0)
	_live_busy = false
	if not is_inside_tree():
		return
	if not res.ok:
		live_card.get_parent().visible = false
		return
	show_live(res.json)


func show_live(d: Dictionary) -> void:
	live_card.get_parent().visible = true
	var scenes: Array = d.get("scenes", []) if typeof(d.get("scenes")) == TYPE_ARRAY else []
	live_title.text = "%s · %d/%d clips" % [str(d.get("id", "")), int(d.get("done_count", 0)), scenes.size()]
	var status := str(d.get("status", ""))
	live_step.text = "✔ Finished" if status == "done" else "%s — scene %s, %s" % [status, str(d.get("scene", "")), str(d.get("step", ""))]
	var sig := "%s|%s|%s|%s|%s" % [str(d.get("done_count", 0)), str(d.get("step", "")), str(d.get("scene", "")), str(d.get("movie", "")), str(d.get("still", ""))]
	if sig != _live_sig:
		_live_sig = sig
		UI.clear(live_rows)
		if d.get("still") != null and str(d["still"]) != "":
			var r := UI.row(live_rows)
			var pic := TextureRect.new()
			pic.custom_minimum_size = Vector2(96, 96)
			pic.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
			pic.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
			r.add_child(pic)
			r.add_child(UI.hint("First frame", false))
			UI.load_thumb(str(d["still"]), pic, 256)
		for s in scenes:
			if typeof(s) != TYPE_DICTIONARY:
				continue
			var r := UI.row(live_rows)
			var active := not bool(s.get("done", false)) and str(d.get("scene", "")) == str(s.get("n", ""))
			var l := Label.new()
			l.text = "Scene %s · %s" % [str(s.get("n", "")).trim_suffix(".0"), "✔ done" if s.get("done") else ("%s…" % str(d.get("step", "")) if active else "waiting")]
			l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			r.add_child(l)
			var clip := str(s.get("clip", "")) if s.get("clip") != null else ""
			if clip != "":
				r.add_child(UI.button("▶ Play", func(): desk.play_video("/api/file?path=%s" % clip.uri_encode(), clip.get_file())))
		var movie := str(d.get("movie", "")) if d.get("movie") != null else ""
		if movie != "":
			var r := UI.row(live_rows)
			var l := Label.new()
			l.text = "🎬 The movie"
			l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			r.add_child(l)
			r.add_child(UI.button("▶ Play", func(): desk.play_video("/api/file?path=%s" % movie.uri_encode(), "%s_movie.mp4" % str(d.get("id", "story")))))
	if status == "done" or status == "cancelled":
		live_id = ""
		refresh_stories()


# ── Stories ──────────────────────────────────────────────────────────────
func refresh_stories() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/storyboard/stories", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	var rows = res.json.get("stories", [])
	paint_stories(rows if typeof(rows) == TYPE_ARRAY else [])


func paint_stories(rows: Array) -> void:
	UI.clear(stories_box)
	if rows.is_empty():
		stories_box.add_child(UI.hint("Nothing yet."))
		return
	for s in rows:
		if typeof(s) != TYPE_DICTIONARY:
			continue
		var sid := str(s.get("id", ""))
		var status := str(s.get("status", ""))
		var live := status == "running" or status == "queued"
		var n: int = (s.get("prompts", []) as Array).size() if typeof(s.get("prompts")) == TYPE_ARRAY else 0
		var r := UI.row(stories_box)
		var l := Label.new()
		l.text = "%s · %s" % [sid, "✔ done" if status == "done" else "%s — scene %s/%d, %s" % [status, str(s.get("scene", 0)).trim_suffix(".0"), n, str(s.get("step", ""))]]
		l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		l.clip_text = true
		r.add_child(l)
		var movie := str(s.get("movie", "")) if s.get("movie") != null else ""
		if movie != "":
			r.add_child(UI.button("▶ Movie", func(): desk.play_video("/api/file?path=%s" % movie.uri_encode(), "%s_movie.mp4" % sid)))
		r.add_child(UI.button("👁 Watch", func():
			live_id = sid
			_live_sig = ""
			_poll_live()
		, "Show this story under Making it now."))
		if live:
			r.add_child(UI.button("🛑 Cancel", func(): _cancel_story(sid), "Stop it. Finished clips are kept, so it can start again later."))
		else:
			r.add_child(UI.button("🗑 Delete", func(): _delete_story(sid), "Delete the story and everything it made."))


func _cancel_story(sid: String) -> void:
	if desk and not await desk.confirm_cancel("🛑 Cancel %s?" % sid, "Its queue jobs leave the line. Finished clips are kept."):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/storyboard/cancel", {"story_id": sid})
	ForgeApi.notify("Cancelled %s" % sid if res.ok else "Cancel failed: %s" % res.error, not res.ok)
	refresh_stories()


func _delete_story(sid: String) -> void:
	if desk and not await desk.confirm_destroy("Delete %s?" % sid, "The story folder (prompts, stills, clips, movie) is deleted for good. The video engine's own copies go to the Spawning Pool."):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/storyboard/delete", {"story_id": sid})
	ForgeApi.notify("Deleted %s" % sid if res.ok else "Delete failed: %s" % res.error, not res.ok)
	refresh_stories()
