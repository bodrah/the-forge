extends Control
## 👁 Vision (same as the web tab): a picture in, a generation prompt out.
## Upload a picture, drop one on the window, paste one (📋 Paste), or use a
## Gallery pick. The Forge's vision LLM writes the prompt.

const UI = preload("res://scripts/ui_kit.gd")
const Art = preload("res://scripts/forge_art.gd")
const SECTION := "vision"
const MAX_EDGE := 1536

var desk: Control
var image_bytes := PackedByteArray()
var image_mime := "image/png"
var _filling := false

var preview: TextureRect
var source_label: Label
var style_opt: OptionButton
var extra: LineEdit
var go_btn: Button
var status: Label
var output: TextEdit
var log_box: TextEdit
var file_dialog: FileDialog


func _ready() -> void:
	var form := UI.scroll_form(self)
	form.add_child(UI.hint("Upload, drop or paste a picture. The Forge's vision LLM writes a generation prompt from it."))
	var split := HBoxContainer.new()
	split.add_theme_constant_override("separation", 14)
	form.add_child(split)
	var left := VBoxContainer.new()
	left.custom_minimum_size = Vector2(360, 0)
	left.add_theme_constant_override("separation", 6)
	split.add_child(left)
	var frame := PanelContainer.new()
	var box := StyleBoxFlat.new()
	box.bg_color = Color(0, 0, 0, 0.3)
	box.border_color = Color(1, 1, 1, 0.15)
	box.set_border_width_all(2)
	box.set_corner_radius_all(8)
	frame.add_theme_stylebox_override("panel", box)
	left.add_child(frame)
	preview = TextureRect.new()
	preview.custom_minimum_size = Vector2(360, 360)
	preview.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	preview.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	frame.add_child(preview)
	source_label = UI.hint("Drop a picture on this window, or use the buttons.")
	left.add_child(source_label)
	var r1 := UI.row(left)
	r1.add_child(UI.button("📤 Upload…", func(): file_dialog.popup_centered_ratio(0.7)))
	r1.add_child(UI.button("📋 Paste", paste_image, "Use the picture on the clipboard."))
	r1.add_child(UI.button("🖼 Gallery pick", _from_gallery, "Use the first picture ticked in the Gallery."))
	r1.add_child(UI.button("✖ Clear", clear_image))
	style_opt = UI.options([["sd_tags", "Danbooru / SD tags"], ["natural", "Natural language"], ["anima", "Anima / photoreal prose"]])
	style_opt.item_selected.connect(func(_i): _save())
	UI.labeled(left, "Style", style_opt)
	extra = UI.line("e.g. emphasize lighting, keep outfit tags…")
	extra.text_changed.connect(func(_t): _save())
	UI.labeled(left, "Extra direction (optional)", extra)
	var r2 := UI.row(left)
	go_btn = UI.primary(UI.button("👁 Generate prompt from image", _go))
	r2.add_child(go_btn)
	status = UI.status_label()
	status.text = "Idle"
	r2.add_child(status)

	var right := VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", 6)
	split.add_child(right)
	output = UI.text_box("The prompt appears here…", 300)
	right.add_child(output)
	var r3 := UI.row(right)
	r3.add_child(UI.button("📋 Copy", func():
		DisplayServer.clipboard_set(output.text)
		ForgeApi.notify("Prompt copied", false)
	))
	r3.add_child(UI.button("✨ Send to Conjure", _to_conjure, "Put this prompt in the Conjure page's positive prompt."))
	r3.add_child(UI.button("⛰ Send to The Mountain", _to_snake, "Put this prompt in The Mountain's master prompt."))
	r3.add_child(UI.button("🐍 Send to job j01", _to_job, "Put this prompt in the first The Mountain job card's Positive and save it."))
	log_box = UI.log_box(70)
	right.add_child(log_box)

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp, *.bmp ; Pictures"])
	file_dialog.file_selected.connect(func(p: String): load_file(p))
	add_child(file_dialog)
	_restore()


func setup(owner: Control) -> void:
	desk = owner
	get_window().files_dropped.connect(_on_drop)


func opened() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/vision/styles", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	var rows = res.json.get("styles", [])
	if typeof(rows) != TYPE_ARRAY or rows.is_empty():
		return
	var want := UI.meta_of(style_opt)
	style_opt.clear()
	for r in rows:
		if typeof(r) == TYPE_DICTIONARY:
			style_opt.add_item(str(r.get("label", r.get("id", ""))))
			style_opt.set_item_metadata(style_opt.item_count - 1, str(r.get("id", "")))
	if not UI.select_meta(style_opt, want):
		style_opt.select(0)


func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "fields", {"style": UI.meta_of(style_opt), "extra": extra.text})


func _restore() -> void:
	_filling = true
	var f = ForgeApi.section_pref(SECTION, "fields", {})
	if typeof(f) == TYPE_DICTIONARY:
		UI.select_meta(style_opt, str(f.get("style", "sd_tags")))
		extra.text = str(f.get("extra", ""))
	_filling = false


# ── The picture ──────────────────────────────────────────────────────────
func _on_drop(files: PackedStringArray) -> void:
	if not is_visible_in_tree() or files.is_empty():
		return
	load_file(files[0])


func load_file(path: String) -> void:
	var bytes := FileAccess.get_file_as_bytes(path)
	if bytes.is_empty():
		ForgeApi.notify("Could not read %s." % path.get_file(), true)
		return
	set_image_bytes(bytes, path.get_file())


## Any picture bytes → shrunk if big, kept as PNG (or JPG for photos).
func set_image_bytes(bytes: PackedByteArray, label: String) -> bool:
	var img := Image.new()
	if img.load_png_from_buffer(bytes) != OK and img.load_jpg_from_buffer(bytes) != OK and img.load_webp_from_buffer(bytes) != OK and img.load_bmp_from_buffer(bytes) != OK:
		ForgeApi.notify("That file is not a picture Godot can read.", true)
		return false
	return set_image(img, label)


func set_image(img: Image, label: String) -> bool:
	if img == null or img.is_empty():
		return false
	var w := img.get_width()
	var h := img.get_height()
	var k := minf(1.0, float(MAX_EDGE) / maxf(w, h))
	if k < 1.0:
		img.resize(maxi(1, int(w * k)), maxi(1, int(h * k)), Image.INTERPOLATE_LANCZOS)
	image_bytes = img.save_jpg_to_buffer(0.92)
	image_mime = "image/jpeg"
	preview.texture = ImageTexture.create_from_image(img)
	source_label.text = "%s · %d×%d" % [label, img.get_width(), img.get_height()]
	return true


func paste_image() -> void:
	if not DisplayServer.clipboard_has_image():
		ForgeApi.notify("There is no picture on the clipboard.", true)
		return
	set_image(DisplayServer.clipboard_get_image(), "pasted picture")


func _from_gallery() -> void:
	var items: Array = []
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		items = desk.gallery_panel.selected_items()
	if items.is_empty():
		ForgeApi.notify("Tick a picture in the Gallery first.", true)
		return
	set_from_item(items[0])


## Load one gallery row (path / rel_path) as the picture.
func set_from_item(it: Dictionary) -> void:
	var key := str(it.get("rel_path", it.get("path", "")))
	status.text = "Loading the picture…"
	var res: Dictionary = await ForgeApi.request("GET", "/api/file?path=%s" % key.uri_encode(), null, true, 120.0)
	if not is_inside_tree():
		return
	status.text = "Idle"
	if not res.ok:
		ForgeApi.notify("Could not load it: %s" % res.error, true)
		return
	set_image_bytes(res.bytes, str(it.get("filename", key.get_file())))


func clear_image() -> void:
	image_bytes = PackedByteArray()
	preview.texture = null
	source_label.text = "Drop a picture on this window, or use the buttons."


# ── Prompt ───────────────────────────────────────────────────────────────
func body() -> Dictionary:
	return {
		"image_base64": Marshalls.raw_to_base64(image_bytes),
		"mime": image_mime,
		"style": UI.meta_of(style_opt) if UI.meta_of(style_opt) != "" else "sd_tags",
		"extra": extra.text.strip_edges(),
		"ensure_server": true,
	}


func _go() -> void:
	if image_bytes.is_empty():
		ForgeApi.notify("Pick a picture first.", true)
		return
	go_btn.disabled = true
	status.text = "Running the vision LLM…"
	log_box.text = "Captioning… (the Forge starts the vision LLM if needed)\n"
	var res: Dictionary = await ForgeApi.request("POST", "/api/vision/caption", body(), false, 600.0)
	if not is_inside_tree():
		return
	go_btn.disabled = false
	if not res.ok:
		status.text = "Failed"
		log_box.text += "ERROR: %s\n" % res.error
		ForgeApi.notify("Vision failed: %s" % res.error, true)
		return
	output.text = str(res.json.get("prompt", ""))
	status.text = "Done"
	log_box.text += "OK · style=%s · model=%s\n" % [str(res.json.get("style", "?")), str(res.json.get("model", "?"))]


func _to_conjure() -> void:
	if output.text.strip_edges() == "" or desk == null:
		return
	desk.conjure.prompt.text = output.text.strip_edges()
	desk._show("conjure")
	ForgeApi.notify("Sent to Conjure", false)


func _to_job() -> void:
	if output.text.strip_edges() == "" or desk == null or desk.get("snake_panel") == null:
		ForgeApi.notify("Generate a prompt first.", true)
		return
	if await desk.snake_panel.set_first_job(output.text.strip_edges()):
		desk._show("snake")
		ForgeApi.notify("Sent to job j01", false)


func _to_snake() -> void:
	if output.text.strip_edges() == "" or desk == null or desk.get("snake_panel") == null:
		return
	desk.snake_panel.set_master(output.text.strip_edges())
	desk._show("snake")
	ForgeApi.notify("Sent to The Mountain", false)
