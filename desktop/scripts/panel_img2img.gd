extends Control
## 🖼 Img2Img: Quick Conjure that starts from a picture (same as the web tab).
## Pick start pictures (upload, or the pictures ticked in the Gallery), write a
## prompt, and the model redraws each picture. Denoise says how much changes:
## 0.3 = small touch-up, 0.6 = clear change, 0.9 = almost a new picture.
## Every start picture is its own /api/quickgen call with init_image + denoise.
## The model list, sizes and folders come from the Conjure page, and it renders
## on the box the Conjure page has open. Owner only (the server says so).

const Art = preload("res://scripts/forge_art.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")
const UI = preload("res://scripts/ui_kit.gd")
const ImportFile = preload("res://scripts/qg_import.gd")
const Profiles = preload("res://scripts/forge_profiles.gd")
const Conjure = preload("res://scripts/panel_conjure.gd")
const SECTION := "img2img"

var desk: Control
var picks: Array = []        # [{path, rel_path, name, w, h}]
var loras: Array = []        # [{name, weight}]
var _last_ids: Array = []
var _catalog: Array = []
var _filling := false

var box_label: Label
var picked_hint: Label
var thumbs: HFlowContainer
var checkpoints: OptionButton
var count_spin: SpinBox
var denoise_spin: SpinBox
var preset: OptionButton
var width_spin: SpinBox
var height_spin: SpinBox
var keep_shape: CheckBox
var steps_spin: SpinBox
var cfg_spin: SpinBox
var seed_edit: LineEdit
var go_btn: Button
var status: Label
var character_edit: LineEdit
var character_menu: MenuButton
var prompt: TextEdit
var negative: TextEdit
var lora_filter: LineEdit
var lora_list: ItemList
var lora_chips: VBoxContainer
var file_dialog: FileDialog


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

	var intro := Label.new()
	intro.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	intro.add_theme_color_override("font_color", Art.MUTED)
	intro.text = "Pick a picture, write a prompt, and the model redraws it. Denoise says how much changes: 0.3 = small touch-up, 0.6 = clear change, 0.9 = almost a new picture."
	form.add_child(intro)
	box_label = Label.new()
	box_label.add_theme_color_override("font_color", Art.MUTED)
	form.add_child(box_label)

	var pick_row := HBoxContainer.new()
	pick_row.add_theme_constant_override("separation", 8)
	form.add_child(pick_row)
	pick_row.add_child(_button("📤 Upload picture(s)", _pick_files))
	pick_row.add_child(_button("🖼 Use Gallery picks", _from_gallery, "Use the pictures you ticked in the Gallery."))
	pick_row.add_child(_button("✖ Clear", func():
		picks.clear()
		_render_picks()
	))
	picked_hint = Label.new()
	picked_hint.add_theme_color_override("font_color", Art.MUTED)
	pick_row.add_child(picked_hint)
	thumbs = HFlowContainer.new()
	thumbs.add_theme_constant_override("h_separation", 6)
	thumbs.add_theme_constant_override("v_separation", 6)
	form.add_child(thumbs)

	var ck_row := HBoxContainer.new()
	ck_row.add_theme_constant_override("separation", 8)
	form.add_child(ck_row)
	checkpoints = OptionButton.new()
	checkpoints.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	checkpoints.clip_text = true
	checkpoints.item_selected.connect(func(_i): _on_checkpoint())
	ck_row.add_child(checkpoints)
	ck_row.add_child(_button("Refresh", func():
		if desk and desk.conjure:
			await desk.conjure._reload_lists(true)
		opened()
	, "Read the model and LoRA lists again from the render box."))

	var row := HFlowContainer.new()
	row.add_theme_constant_override("h_separation", 10)
	form.add_child(row)
	count_spin = _spin(row, "Images each", 1, 32, 1, 1)
	denoise_spin = _spin(row, "Denoise", 0.05, 1.0, 0.05, 0.6)
	denoise_spin.rounded = false
	preset = OptionButton.new()
	for p in Conjure.PRESETS:
		preset.add_item("%s — %d×%d" % [p[0], p[1], p[2]])
	preset.add_item("Custom")
	preset.item_selected.connect(_on_preset)
	_labeled(row, "Resolution", preset)
	width_spin = _spin(row, "Width", 256, 4096, 64, 832)
	height_spin = _spin(row, "Height", 256, 4096, 64, 1216)
	keep_shape = CheckBox.new()
	keep_shape.text = "Keep each picture's shape"
	keep_shape.button_pressed = true
	keep_shape.tooltip_text = "On: each start picture keeps its own shape; the size only sets how big. Off: every picture is cropped to Width x Height."
	keep_shape.toggled.connect(func(_on): _save())
	_labeled(row, " ", keep_shape)
	steps_spin = _spin(row, "Steps", 1, 150, 1, 12)
	cfg_spin = _spin(row, "CFG", 0, 30, 0.1, 4)
	cfg_spin.rounded = false
	seed_edit = LineEdit.new()
	seed_edit.placeholder_text = "random"
	seed_edit.custom_minimum_size = Vector2(120, 0)
	_labeled(row, "Seed", seed_edit)

	var act := HBoxContainer.new()
	act.add_theme_constant_override("separation", 8)
	form.add_child(act)
	go_btn = _button("🖼 Conjure", _go)
	go_btn.theme_type_variation = "PrimaryButton"
	act.add_child(go_btn)
	var cancel_these := _button("🛑 Cancel these", _cancel_these, "Take the jobs from your last Img2Img Conjure out of the line. A job that already started finishes.")
	cancel_these.theme_type_variation = "DangerButton"
	act.add_child(cancel_these)
	status = Label.new()
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	act.add_child(status)

	var char_row := HBoxContainer.new()
	char_row.add_theme_constant_override("separation", 8)
	form.add_child(char_row)
	character_edit = LineEdit.new()
	character_edit.placeholder_text = "Character folder (blank = today's date folder)"
	character_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	character_edit.text_changed.connect(func(_t): _save())
	char_row.add_child(character_edit)
	character_menu = MenuButton.new()
	character_menu.text = "Folders ▾"
	character_menu.flat = false
	character_menu.get_popup().index_pressed.connect(func(i: int):
		character_edit.text = character_menu.get_popup().get_item_text(i)
		_save()
	)
	char_row.add_child(character_menu)

	prompt = TextEdit.new()
	prompt.placeholder_text = "Positive prompt: describe the picture you want. The start picture gives the layout and colors."
	prompt.custom_minimum_size = Vector2(0, 120)
	prompt.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	prompt.text_changed.connect(_save)
	form.add_child(prompt)
	negative = TextEdit.new()
	negative.placeholder_text = "Negative prompt"
	negative.custom_minimum_size = Vector2(0, 56)
	negative.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	negative.text_changed.connect(_save)
	form.add_child(negative)

	var lora_row := HBoxContainer.new()
	lora_row.add_theme_constant_override("separation", 8)
	form.add_child(lora_row)
	lora_filter = LineEdit.new()
	lora_filter.placeholder_text = "Filter LoRAs"
	lora_filter.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	lora_filter.text_changed.connect(func(_t): _fill_lora_list())
	lora_row.add_child(lora_filter)
	lora_row.add_child(_button("Add LoRA", func():
		var sel := lora_list.get_selected_items()
		if not sel.is_empty():
			_add_lora(str(lora_list.get_item_metadata(sel[0])))
	))
	lora_list = ItemList.new()
	lora_list.custom_minimum_size = Vector2(0, 120)
	lora_list.item_activated.connect(func(i): _add_lora(str(lora_list.get_item_metadata(i))))
	form.add_child(lora_list)
	lora_chips = VBoxContainer.new()
	form.add_child(lora_chips)

	# Fill-in order: pictures → model → prompt → negative → settings → folder →
	# Conjure, with the optional LoRAs last. The main button comes after the
	# boxes you must fill, not before them.
	for n in [prompt, negative, row, char_row, act]:
		form.move_child(n, form.get_child_count() - 1)
	for n in [lora_row, lora_list, lora_chips]:
		form.move_child(n, form.get_child_count() - 1)

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp, *.bmp, *.tif, *.tiff ; Pictures"])
	file_dialog.files_selected.connect(_upload)
	add_child(file_dialog)
	_restore()


func setup(owner: Control) -> void:
	desk = owner


func _button(text: String, cb: Callable, tip := "") -> Button:
	var b := Button.new()
	b.text = text
	b.tooltip_text = tip
	b.pressed.connect(cb)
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


func _spin(parent: Node, caption: String, lo: float, hi: float, step: float, value: float) -> SpinBox:
	var s := SpinBox.new()
	s.min_value = lo
	s.max_value = hi
	s.step = step
	s.rounded = step >= 1.0
	s.value = value
	s.custom_minimum_size = Vector2(96, 0)
	s.value_changed.connect(func(_v):
		_match_preset()
		_save()
	)
	_labeled(parent, caption, s)
	return s


# ── Remembered between runs (like the web tab) ──────────────────────────
func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "fields", {
		"count": count_spin.value, "denoise": denoise_spin.value, "width": width_spin.value,
		"height": height_spin.value, "keep": keep_shape.button_pressed, "steps": steps_spin.value,
		"cfg": cfg_spin.value, "seed": seed_edit.text, "character": character_edit.text,
		"prompt": prompt.text, "negative": negative.text, "ckpt": _checkpoint(),
	})
	ForgeApi.set_section_pref(SECTION, "picks", picks)
	ForgeApi.set_section_pref(SECTION, "loras", loras)


func _restore() -> void:
	_filling = true
	var f = ForgeApi.section_pref(SECTION, "fields", {})
	if typeof(f) == TYPE_DICTIONARY:
		count_spin.value = float(f.get("count", 1))
		denoise_spin.value = float(f.get("denoise", 0.6))
		width_spin.value = float(f.get("width", 832))
		height_spin.value = float(f.get("height", 1216))
		keep_shape.button_pressed = bool(f.get("keep", true))
		steps_spin.value = float(f.get("steps", 12))
		cfg_spin.value = float(f.get("cfg", 4))
		seed_edit.text = str(f.get("seed", ""))
		character_edit.text = str(f.get("character", ""))
		prompt.text = str(f.get("prompt", ""))
		negative.text = str(f.get("negative", ""))
	var p = ForgeApi.section_pref(SECTION, "picks", [])
	picks = p if typeof(p) == TYPE_ARRAY else []
	var l = ForgeApi.section_pref(SECTION, "loras", [])
	loras = l if typeof(l) == TYPE_ARRAY else []
	_match_preset()
	_filling = false
	_render_picks()
	_render_loras()


# ── Lists: the Conjure page's models, box and folders ───────────────────
## Called when the page opens.
func opened() -> void:
	if desk == null or desk.conjure == null:
		return
	var c = desk.conjure
	var box_id: String = c._instance_id()
	var box_name := box_id
	for b in c._instances:
		if str(b.get("id", "")) == box_id:
			box_name = str(b.get("name", box_id))
	box_label.text = "Renders on the box the Conjure page has open: %s" % (box_name if box_name != "" else "the default box")
	_copy_checkpoints(c.checkpoints)
	var pop := character_menu.get_popup()
	pop.clear()
	for n in c._character_names:
		pop.add_item(str(n))
	character_menu.disabled = c._character_names.is_empty()
	_load_loras()


func _copy_checkpoints(src: OptionButton) -> void:
	var want := _checkpoint()
	if want == "":
		var f = ForgeApi.section_pref(SECTION, "fields", {})
		want = str(f.get("ckpt", "")) if typeof(f) == TYPE_DICTIONARY else ""
	_filling = true
	checkpoints.clear()
	var pick := -1
	var first := -1
	for i in src.item_count:
		if src.is_item_separator(i):
			checkpoints.add_separator(src.get_item_text(i))
			continue
		checkpoints.add_item(src.get_item_text(i))
		var idx := checkpoints.item_count - 1
		var meta = src.get_item_metadata(i)
		checkpoints.set_item_metadata(idx, meta)
		if first < 0:
			first = idx
		if str(meta) == want or (want == "" and i == src.selected):
			pick = idx
	if pick < 0:
		pick = first
	if pick >= 0:
		checkpoints.select(pick)
	_filling = false


func _checkpoint() -> String:
	if checkpoints == null or checkpoints.selected < 0:
		return ""
	var meta = checkpoints.get_item_metadata(checkpoints.selected)
	return "" if meta == null else str(meta)


func _arch() -> Dictionary:
	return desk.conjure.arch_by_name if desk and desk.conjure else {}


func _on_checkpoint() -> void:
	if _filling:
		return
	var profile := Profiles.profile_of(_checkpoint(), _arch())
	if profile != "":
		cfg_spin.value = Profiles.cfg_for(profile)
	_save()
	_load_loras()


func _load_loras() -> void:
	if desk == null or desk.conjure == null:
		return
	var family := Profiles.lora_profile(_checkpoint(), _arch(), "auto")
	var res: Dictionary = await ForgeApi.request("GET", "/api/loras/local?profile=%s%s" % [family.uri_encode(), desk.conjure._instance_query()], null, false, 40.0)
	if not is_inside_tree() or not res.ok:
		return
	var rows: Array = res.json.get("compatible", [])
	if rows.is_empty():
		rows = res.json.get("loras", [])
	_catalog.clear()
	for r in rows:
		_catalog.append(str(r.get("name", r.get("filename", ""))) if typeof(r) == TYPE_DICTIONARY else str(r))
	_fill_lora_list()


func _fill_lora_list() -> void:
	lora_list.clear()
	var needle := lora_filter.text.strip_edges().to_lower()
	for n in _catalog:
		if n == "" or (needle != "" and n.to_lower().find(needle) < 0):
			continue
		lora_list.add_item(n)
		lora_list.set_item_metadata(lora_list.item_count - 1, n)
		if lora_list.item_count >= 300:
			break


func _add_lora(name: String) -> void:
	if name == "":
		return
	for l in loras:
		if str(l.get("name", "")) == name:
			return
	loras.append({"name": name, "weight": 1.0})
	_render_loras()
	_save()


func _render_loras() -> void:
	for child in lora_chips.get_children():
		lora_chips.remove_child(child)
		child.queue_free()
	for i in loras.size():
		var row := HBoxContainer.new()
		var label := Label.new()
		label.text = "🧩 " + str(loras[i].get("name", ""))
		label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(label)
		var w := SpinBox.new()
		w.min_value = -2
		w.max_value = 2
		w.step = 0.05
		w.rounded = false
		w.value = float(loras[i].get("weight", 1.0))
		w.value_changed.connect(func(v: float):
			loras[i]["weight"] = v
			_save()
		)
		row.add_child(w)
		row.add_child(_button("✖", func():
			loras.remove_at(i)
			_render_loras()
			_save()
		))
		lora_chips.add_child(row)


# ── Start pictures ───────────────────────────────────────────────────────
func _pick_files() -> void:
	file_dialog.popup_centered_ratio(0.7)


func _upload(paths: PackedStringArray) -> void:
	var files: Array = []
	for p in paths:
		var bytes := FileAccess.get_file_as_bytes(p)
		if bytes.is_empty():
			continue
		files.append({"name": p.get_file(), "bytes": bytes, "mime": ForgeApi.mime_for(p.get_file())})
	if files.is_empty():
		status.text = "Could not read those files."
		return
	status.text = "Uploading %d picture(s)…" % files.size()
	var form: Dictionary = ForgeApi.multipart(files, "files")
	var res: Dictionary = await ForgeApi.request_raw("POST", "/api/edit/upload", form["body"], form["content_type"], 600.0)
	if not is_inside_tree():
		return
	if not res.ok:
		status.text = "Upload failed: %s" % res.error
		ForgeApi.notify(status.text, true)
		return
	add_picks(res.json.get("items", []))
	status.text = "Uploaded %d picture(s)" % int(res.json.get("count", 0))


func _from_gallery() -> void:
	var items: Array = []
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		items = desk.gallery_panel.selected_items()
	if items.is_empty():
		ForgeApi.notify("Tick some pictures in the Gallery first.", true)
		return
	add_picks(items)
	ForgeApi.notify("Added %d picture(s)" % items.size(), false)


## Add start pictures (gallery or upload rows: path, rel_path, display_name…).
func add_picks(items: Array) -> void:
	for it in items:
		if typeof(it) != TYPE_DICTIONARY or str(it.get("path", "")) == "":
			continue
		var dup := false
		for p in picks:
			if str(p.get("path", "")) == str(it["path"]):
				dup = true
				break
		if not dup:
			picks.append({"path": str(it["path"]), "rel_path": str(it.get("rel_path", "")), "name": str(it.get("display_name", it.get("filename", "")))})
	_render_picks()
	_save()


func _render_picks() -> void:
	for child in thumbs.get_children():
		thumbs.remove_child(child)
		child.queue_free()
	for i in picks.size():
		var p: Dictionary = picks[i]
		var tile := UI.pick_tile(110, str(p.get("name", p.get("path", ""))), false, "", func():
			picks.remove_at(i)
			_render_picks()
			_save()
		)
		thumbs.add_child(tile)
		_load_thumb(p, tile.get_node("Pic") as TextureRect)
	picked_hint.text = "%d picked" % picks.size() if picks.size() else "none picked"


## The small picture, and from it the picture's shape (for "keep its shape").
func _load_thumb(p: Dictionary, target: TextureRect) -> void:
	var key := str(p.get("rel_path", ""))
	if key == "":
		key = str(p.get("path", ""))
	var res: Dictionary = await ForgeApi.request("GET", "/api/thumb?path=%s&w=320" % key.uri_encode(), null, true, 45.0)
	if not res.ok or not is_instance_valid(target):
		return
	var t := Thumbs.decode_texture(res.bytes)
	if t == null:
		return
	target.texture = t
	if int(p.get("w", 0)) <= 0:
		p["w"] = t.get_width()
		p["h"] = t.get_height()


## Size for one picture: its own shape at the area of Width x Height.
func size_for(p: Dictionary) -> Array:
	var w := int(width_spin.value)
	var h := int(height_spin.value)
	var pw := float(p.get("w", 0))
	var ph := float(p.get("h", 0))
	if not keep_shape.button_pressed or pw <= 0.0 or ph <= 0.0:
		return [w, h]
	var area := float(w * h)
	var ratio := pw / ph
	return [_snap(sqrt(area * ratio)), _snap(sqrt(area / ratio))]


static func _snap(v: float) -> int:
	return clampi(int(round(v / 64.0)) * 64, 256, 4096)


func _on_preset(index: int) -> void:
	if _filling or index >= Conjure.PRESETS.size():
		return
	_filling = true
	width_spin.value = float(Conjure.PRESETS[index][1])
	height_spin.value = float(Conjure.PRESETS[index][2])
	_filling = false
	_save()


func _match_preset() -> void:
	if preset == null or width_spin == null or height_spin == null:
		return
	for i in Conjure.PRESETS.size():
		if int(Conjure.PRESETS[i][1]) == int(width_spin.value) and int(Conjure.PRESETS[i][2]) == int(height_spin.value):
			preset.select(i)
			return
	preset.select(Conjure.PRESETS.size())


# ── Conjure: one job (or more) per start picture ───────────────────────
func _go() -> void:
	var text := prompt.text.strip_edges()
	if picks.is_empty():
		ForgeApi.notify("Pick a start picture first.", true)
		return
	if text == "":
		ForgeApi.notify("Enter a positive prompt.", true)
		return
	var ck := _checkpoint()
	var profile := Profiles.profile_of(ck, _arch())
	var inst: String = desk.conjure._instance_id() if desk and desk.conjure else ""
	if desk and desk.conjure and not await desk.conjure._engine_ok(profile, inst):
		return
	if desk and desk.has_method("hermes_gate"):
		await desk.hermes_gate()
	if not is_inside_tree():
		return
	go_btn.disabled = true
	var seed_text := seed_edit.text.strip_edges()
	var ids: Array = []
	var fails := 0
	for i in picks.size():
		var p: Dictionary = picks[i]
		var size := size_for(p)
		status.text = "Queueing picture %d of %d…" % [i + 1, picks.size()]
		var body := {
			"instance": inst if inst != "" else null,
			"face_redraw": false,
			"positive": text,
			"negative": negative.text.strip_edges(),
			"checkpoint": ck if ck != "" else null,
			"image_profile": profile if profile != "" else null,
			"cfg": cfg_spin.value,
			"steps": int(steps_spin.value),
			"width": size[0],
			"height": size[1],
			"character_name": character_edit.text.strip_edges(),
			"count": int(count_spin.value),
			"lora_names": ImportFile._lora_names(loras),
			"seed": null if seed_text == "" or seed_text == "-1" or not seed_text.is_valid_int() else int(seed_text),
			"init_image": str(p["path"]),
			"denoise": denoise_spin.value,
		}
		var res: Dictionary = await ForgeApi.request("POST", "/api/quickgen", body)
		if not is_inside_tree():
			return
		if res.ok:
			var got = res.json.get("job_ids", [])
			if typeof(got) == TYPE_ARRAY and not (got as Array).is_empty():
				ids.append_array(got)
			elif str(res.json.get("job_id", "")) != "":
				ids.append(str(res.json["job_id"]))
		else:
			fails += 1
			ForgeApi.notify("Picture %d failed: %s" % [i + 1, res.error], true)
	go_btn.disabled = false
	_last_ids = ids
	status.text = "Queued %d job(s)" % ids.size() + (" — %d picture(s) failed" % fails if fails else "")
	if not ids.is_empty():
		ForgeApi.notify("Queued %d Img2Img job(s)" % ids.size(), false)
		if desk:
			desk.request_refresh()


func _cancel_these() -> void:
	if _last_ids.is_empty():
		ForgeApi.notify("Nothing from this page to cancel.", true)
		return
	var n := 0
	for id in _last_ids:
		var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/%s/remove" % str(id).uri_encode(), {})
		if res.ok:
			n += 1
	status.text = "Took %d job(s) out of the line" % n
	ForgeApi.notify("Cancelled %d Img2Img job(s)" % n, false)
	_last_ids = []
	if desk:
		desk.request_refresh()
