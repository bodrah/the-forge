extends Control
## 🛠 Repair Bay (same as the web tab): fix a finished still.
## 1. Edit: say in words what to change (Qwen-Image-Edit). It joins the line
##    like every render; "⚡ Rush edit" moves it to the front.
## 2. Detailers: find faces or parts (bbox / segm) and repaint them. The result
##    goes to a temp folder first. Accept saves it to the run's detailed/ folder
##    (and replaces the original when the source was already a detailed still).
##    Reject deletes the temp only. Re-run deletes the temp and makes a new one.
## 3. Upscale: make a still 2x or 4x bigger (ESRGAN in ComfyUI). It waits until
##    the line is idle, so it never cuts into a run.
## The source picture for detailers and upscale is the highlighted pick.
## Edit uses every pick.

const Art = preload("res://scripts/forge_art.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")
const UI = preload("res://scripts/ui_kit.gd")
const SECTION := "repair"
const KINDS := ["bbox", "segm"]

var desk: Control
# Sections hidden when their feature is not installed (apply_features).
var _sec_edit: Control
var _sec_faces: Control
var _sec_upscale: Control
var picks: Array = []           # [{path, rel_path, name, run_id}]
var source := 0                 # index in picks: the picture detailers / upscale use
var detectors: Dictionary = {}  # {bbox: [{name}], segm: [{name}]}
var temps: Array = []
var temp_id := ""               # the selected temp result
var _edit_job := ""
var _edit_seen := ""
var _filling := false
var _busy := false
var _lists_busy := false
var _watching := false
var _watch_n := 0

var box_label: Label
var picked_hint: Label
var thumbs: HFlowContainer
var run_edit: LineEdit
var runs_menu: MenuButton
# Edit
var edit_ready: Label
var instruction: TextEdit
var edit_more: VBoxContainer
var edit_negative: TextEdit
var edit_seed: LineEdit
var edit_steps: LineEdit
var edit_cfg: LineEdit
var edit_denoise: LineEdit
var edit_model_hint: Label
var edit_qty: SpinBox
var edit_btn: Button
var edit_rush_btn: Button
var edit_status: Label
var edit_results: HFlowContainer
# Detailers
var kind1: OptionButton
var model1: OptionButton
var det2_on: CheckBox
var kind2: OptionButton
var model2: OptionButton
# Repaint settings
var rb_more: VBoxContainer
var rb_ckpt: OptionButton
var rb_denoise: LineEdit
var rb_steps: LineEdit
var rb_cfg: LineEdit
var rb_conf: LineEdit
var rb_maxdet: LineEdit
var rb_extra: LineEdit
var rb_neg: LineEdit
# Actions
var detect_btn: Button
var run_btn: Button
var dry_btn: Button
var up_model: OptionButton
var up_factor: OptionButton
var up_btn: Button
var up_queue: Label
var log_box: TextEdit
var temp_grid: HFlowContainer
var temp_hint: Label
var file_dialog: FileDialog
var _viewer: Window
var _viewer_pic: TextureRect
var _viewer_zoom: Control
var _viewer_actions: HBoxContainer
var _watch: Timer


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

	form.add_child(_hint("Fix a finished still: change it with words, repair faces and parts, or make it bigger. Videos are not handled here."))
	box_label = _hint("")
	form.add_child(box_label)

	# ── Pictures ──
	var pick_row := HBoxContainer.new()
	pick_row.add_theme_constant_override("separation", 8)
	form.add_child(pick_row)
	pick_row.add_child(_button("📤 Upload picture(s)", _pick_files))
	pick_row.add_child(_button("🖼 Use Gallery picks", _from_gallery, "Use the pictures you ticked in the Gallery."))
	pick_row.add_child(_button("✖ Clear picks", func():
		picks.clear()
		source = 0
		_render_picks()
		_save()
	))
	picked_hint = _hint("", false)
	pick_row.add_child(picked_hint)
	thumbs = HFlowContainer.new()
	thumbs.add_theme_constant_override("h_separation", 6)
	thumbs.add_theme_constant_override("v_separation", 6)
	form.add_child(thumbs)
	var run_row := HBoxContainer.new()
	run_row.add_theme_constant_override("separation", 8)
	form.add_child(run_row)
	var run_caption := Label.new()
	run_caption.text = "Run folder"
	run_caption.tooltip_text = "The temp results and detailed/ folder live in this run folder under outputs."
	run_row.add_child(run_caption)
	run_edit = LineEdit.new()
	run_edit.placeholder_text = "run folder, e.g. 2026-12-01"
	run_edit.custom_minimum_size = Vector2(260, 0)
	run_edit.text_submitted.connect(func(_t):
		_save()
		_load_temps()
	)
	run_edit.focus_exited.connect(_save)
	run_row.add_child(run_edit)
	runs_menu = MenuButton.new()
	runs_menu.text = "Runs ▾"
	runs_menu.flat = false
	runs_menu.get_popup().index_pressed.connect(func(i: int):
		run_edit.text = runs_menu.get_popup().get_item_text(i)
		_save()
		_load_temps()
	)
	run_row.add_child(runs_menu)

	# ── 1. Edit ──
	var edit := _section(form, "✏️ Edit — say what to change")
	_sec_edit = edit
	edit_ready = Label.new()
	edit_ready.add_theme_color_override("font_color", Art.DANGER)
	edit_ready.visible = false
	edit.add_child(edit_ready)
	edit.add_child(_hint("No mask, no brush. It redraws every picked picture. Examples: remove the chair · make it night · give her a red jacket. The result is saved to today's folder and shows in the Gallery."))
	instruction = TextEdit.new()
	instruction.placeholder_text = "remove the chair and make it night"
	instruction.custom_minimum_size = Vector2(0, 64)
	instruction.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	instruction.text_changed.connect(_save)
	edit.add_child(instruction)
	edit_more = VBoxContainer.new()
	edit_more.visible = false
	edit.add_child(_toggle("More settings", edit_more))
	edit.add_child(edit_more)
	edit_negative = TextEdit.new()
	edit_negative.placeholder_text = "Negative (blank = the safe default)"
	edit_negative.custom_minimum_size = Vector2(0, 52)
	edit_negative.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	edit_negative.text_changed.connect(_save)
	edit_more.add_child(edit_negative)
	var edit_nums := HFlowContainer.new()
	edit_nums.add_theme_constant_override("h_separation", 10)
	edit_more.add_child(edit_nums)
	edit_seed = _num_edit(edit_nums, "Seed", "0 = random")
	edit_steps = _num_edit(edit_nums, "Steps", "default")
	edit_cfg = _num_edit(edit_nums, "CFG", "default")
	edit_denoise = _num_edit(edit_nums, "Strength", "default")
	edit_denoise.tooltip_text = "1.0 redraws freely. Lower keeps more of the original."
	edit_model_hint = _hint("")
	edit_more.add_child(edit_model_hint)
	var edit_act := HBoxContainer.new()
	edit_act.add_theme_constant_override("separation", 8)
	edit.add_child(edit_act)
	edit_qty = SpinBox.new()
	edit_qty.min_value = 1
	edit_qty.max_value = 16
	edit_qty.value = 1
	edit_qty.tooltip_text = "How many versions to make of EACH picture."
	edit_qty.value_changed.connect(func(_v): _save())
	var qty_label := Label.new()
	qty_label.text = "How many"
	edit_act.add_child(qty_label)
	edit_act.add_child(edit_qty)
	edit_btn = _button("✏️ Edit picks", func(): _edit(false), "Queue the edit at the back of the line.")
	edit_btn.theme_type_variation = "PrimaryButton"
	edit_act.add_child(edit_btn)
	edit_rush_btn = _button("⚡ Rush edit", func(): _edit(true), "Queue the edit and move it to the front of the line.")
	edit_act.add_child(edit_rush_btn)
	var cancel_edits := _button("🛑 Cancel edits", _cancel_edits, "Stop every edit: waiting ones leave the line, a running one stops.")
	cancel_edits.theme_type_variation = "DangerButton"
	edit_act.add_child(cancel_edits)
	edit_status = Label.new()
	edit_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	edit_status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	edit_act.add_child(edit_status)
	edit_results = HFlowContainer.new()
	edit_results.add_theme_constant_override("h_separation", 6)
	edit.add_child(edit_results)

	# ── 2. Face and part repair ──
	var det := _section(form, "🩹 Face and part repair")
	_sec_faces = det
	det.add_child(_hint("Max 2 detailers. Results go to temp until you Accept. Accept saves to detailed/ and REPLACES the original when the source was already a detailed still. Reject deletes the temp only."))
	var slots := HBoxContainer.new()
	slots.add_theme_constant_override("separation", 18)
	det.add_child(slots)
	var s1 := VBoxContainer.new()
	slots.add_child(s1)
	var h1 := Label.new()
	h1.text = "Detailer 1"
	s1.add_child(h1)
	kind1 = _kind_button()
	kind1.item_selected.connect(func(_i):
		_fill_det(kind1, model1, "")
		_save()
	)
	s1.add_child(kind1)
	model1 = OptionButton.new()
	model1.custom_minimum_size = Vector2(260, 0)
	model1.clip_text = true
	model1.item_selected.connect(func(_i): _save())
	s1.add_child(model1)
	var s2 := VBoxContainer.new()
	slots.add_child(s2)
	det2_on = CheckBox.new()
	det2_on.text = "Detailer 2 (optional)"
	det2_on.toggled.connect(func(on: bool):
		kind2.disabled = not on
		model2.disabled = not on
		_save()
	)
	s2.add_child(det2_on)
	kind2 = _kind_button()
	kind2.disabled = true
	kind2.item_selected.connect(func(_i):
		_fill_det(kind2, model2, "")
		_save()
	)
	s2.add_child(kind2)
	model2 = OptionButton.new()
	model2.custom_minimum_size = Vector2(260, 0)
	model2.clip_text = true
	model2.disabled = true
	model2.item_selected.connect(func(_i): _save())
	s2.add_child(model2)
	rb_more = VBoxContainer.new()
	rb_more.visible = false
	det.add_child(_toggle("Repaint settings (blank = the saved default)", rb_more))
	det.add_child(rb_more)
	var ck_row := HBoxContainer.new()
	ck_row.add_theme_constant_override("separation", 8)
	rb_more.add_child(ck_row)
	var ck_label := Label.new()
	ck_label.text = "Repaint model"
	ck_row.add_child(ck_label)
	rb_ckpt = OptionButton.new()
	rb_ckpt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rb_ckpt.clip_text = true
	rb_ckpt.item_selected.connect(func(_i): _save())
	ck_row.add_child(rb_ckpt)
	var rb_nums := HFlowContainer.new()
	rb_nums.add_theme_constant_override("h_separation", 10)
	rb_more.add_child(rb_nums)
	rb_denoise = _num_edit(rb_nums, "Strength", "0.35")
	rb_steps = _num_edit(rb_nums, "Steps", "20")
	rb_cfg = _num_edit(rb_nums, "CFG", "5")
	rb_conf = _num_edit(rb_nums, "Find confidence", "0.35")
	rb_maxdet = _num_edit(rb_nums, "Max per detector", "8")
	rb_extra = LineEdit.new()
	rb_extra.placeholder_text = "Extra prompt for the repaint, e.g. sharp green eyes, freckles"
	rb_extra.text_changed.connect(func(_t): _save())
	rb_more.add_child(rb_extra)
	rb_neg = LineEdit.new()
	rb_neg.placeholder_text = "Negative (replaces the default; blank = keep the character pack negative)"
	rb_neg.text_changed.connect(func(_t): _save())
	rb_more.add_child(rb_neg)
	var det_act := HBoxContainer.new()
	det_act.add_theme_constant_override("separation", 8)
	det.add_child(det_act)
	detect_btn = _button("Detect only", _detect, "Find faces / parts on the source picture. Nothing is drawn.")
	det_act.add_child(detect_btn)
	run_btn = _button("Run detail → temp", func(): _run_detail(false), "Repaint what the detailers find. The result goes to temp.")
	run_btn.theme_type_variation = "PrimaryButton"
	det_act.add_child(run_btn)
	dry_btn = _button("Dry-run detail", func(): _run_detail(true), "Make a placeholder temp only. No GPU work.")
	det_act.add_child(dry_btn)

	# ── 3. Upscale ──
	var up := _section(form, "🔍 Upscale")
	_sec_upscale = up
	up.add_child(_hint("Make the source picture bigger. It is saved to the run's detailed/ folder. When the line is busy, it waits until the line is idle."))
	var up_row := HBoxContainer.new()
	up_row.add_theme_constant_override("separation", 8)
	up.add_child(up_row)
	up_model = OptionButton.new()
	up_model.custom_minimum_size = Vector2(260, 0)
	up_model.clip_text = true
	up_model.item_selected.connect(func(_i): _save())
	up_row.add_child(up_model)
	up_factor = OptionButton.new()
	up_factor.add_item("2×")
	up_factor.add_item("4×")
	up_factor.item_selected.connect(func(_i): _save())
	up_row.add_child(up_factor)
	up_btn = _button("Upscale", _upscale)
	up_btn.theme_type_variation = "PrimaryButton"
	up_row.add_child(up_btn)
	up_queue = _hint("", false)
	up_row.add_child(up_queue)

	log_box = TextEdit.new()
	log_box.editable = false
	log_box.custom_minimum_size = Vector2(0, 96)
	log_box.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	log_box.placeholder_text = "Messages from the Repair Bay show here."
	form.add_child(log_box)

	# ── 4. Temp results: Accept / Reject ──
	var tr := _section(form, "Temp results")
	temp_hint = _hint("Click a result to pick it. Double-click shows it big.")
	tr.add_child(temp_hint)
	temp_grid = HFlowContainer.new()
	temp_grid.add_theme_constant_override("h_separation", 8)
	temp_grid.add_theme_constant_override("v_separation", 8)
	tr.add_child(temp_grid)
	var tr_act := HBoxContainer.new()
	tr_act.add_theme_constant_override("separation", 8)
	tr.add_child(tr_act)
	var accept := _button("Accept → detailed/", _accept, "Save the picked result to detailed/. It replaces the original when the source was already a detailed still.")
	accept.theme_type_variation = "PrimaryButton"
	tr_act.add_child(accept)
	var reject := _button("Reject (delete temp)", _reject, "Delete the picked temp result. The source is never touched.")
	reject.theme_type_variation = "DangerButton"
	tr_act.add_child(reject)
	tr_act.add_child(_button("Re-run", _rerun, "Delete the picked temp result and repair the source again."))
	tr_act.add_child(_button("↻ Refresh", _load_temps))

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp, *.bmp, *.tif, *.tiff ; Pictures"])
	file_dialog.files_selected.connect(_upload)
	add_child(file_dialog)
	_watch = Timer.new()
	_watch.wait_time = 5.0
	_watch.timeout.connect(_watch_edit)
	add_child(_watch)
	_watch.start()
	_restore()


func setup(owner: Control) -> void:
	desk = owner


# ── Small builders ───────────────────────────────────────────────────────
func _button(text: String, cb: Callable, tip := "") -> Button:
	var b := Button.new()
	b.text = text
	b.tooltip_text = tip
	b.pressed.connect(cb)
	return b


func _hint(text: String, wrap := true) -> Label:
	var l := Label.new()
	l.text = text
	if wrap:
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


func _num_edit(parent: Node, caption: String, placeholder: String) -> LineEdit:
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 2)
	var label := Label.new()
	label.text = caption
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Art.MUTED)
	col.add_child(label)
	var e := LineEdit.new()
	e.placeholder_text = placeholder
	e.custom_minimum_size = Vector2(110, 0)
	e.text_changed.connect(func(_t): _save())
	col.add_child(e)
	parent.add_child(col)
	return e


func _kind_button() -> OptionButton:
	var b := OptionButton.new()
	for k in KINDS:
		b.add_item(k)
	return b


## A number box: blank (or not a number) = null, so the server default is used.
static func num_or_null(text: String, as_int := false):
	var t := text.strip_edges()
	if t == "" or not t.is_valid_float():
		return null
	return int(t.to_float()) if as_int else t.to_float()


static func _meta(b: OptionButton) -> String:
	if b == null or b.selected < 0:
		return ""
	var m = b.get_item_metadata(b.selected)
	return "" if m == null else str(m)


static func _select_meta(b: OptionButton, want: String) -> bool:
	for i in b.item_count:
		if not b.is_item_separator(i) and str(b.get_item_metadata(i)) == want:
			b.select(i)
			return true
	return false


func _log(text: String) -> void:
	log_box.text = text


# ── Remembered between runs (like the web tab) ──────────────────────────
func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "fields", {
		"run": run_edit.text, "instruction": instruction.text, "negative": edit_negative.text,
		"seed": edit_seed.text, "steps": edit_steps.text, "cfg": edit_cfg.text,
		"denoise": edit_denoise.text, "qty": edit_qty.value,
		"kind1": kind1.selected, "model1": _meta(model1), "det2": det2_on.button_pressed,
		"kind2": kind2.selected, "model2": _meta(model2),
		"rb_ckpt": _meta(rb_ckpt), "rb_denoise": rb_denoise.text, "rb_steps": rb_steps.text,
		"rb_cfg": rb_cfg.text, "rb_conf": rb_conf.text, "rb_maxdet": rb_maxdet.text,
		"rb_extra": rb_extra.text, "rb_neg": rb_neg.text,
		"up_model": _meta(up_model), "up_factor": up_factor.selected,
	})
	ForgeApi.set_section_pref(SECTION, "picks", picks)
	ForgeApi.set_section_pref(SECTION, "source", source)


func _field(name: String, fallback = ""):
	var f = ForgeApi.section_pref(SECTION, "fields", {})
	return f.get(name, fallback) if typeof(f) == TYPE_DICTIONARY else fallback


func _restore() -> void:
	_filling = true
	run_edit.text = str(_field("run", ""))
	instruction.text = str(_field("instruction", ""))
	edit_negative.text = str(_field("negative", ""))
	edit_seed.text = str(_field("seed", ""))
	edit_steps.text = str(_field("steps", ""))
	edit_cfg.text = str(_field("cfg", ""))
	edit_denoise.text = str(_field("denoise", ""))
	edit_qty.value = float(_field("qty", 1))
	kind1.select(clampi(int(_field("kind1", 0)), 0, KINDS.size() - 1))
	kind2.select(clampi(int(_field("kind2", 0)), 0, KINDS.size() - 1))
	det2_on.button_pressed = bool(_field("det2", false))
	kind2.disabled = not det2_on.button_pressed
	model2.disabled = not det2_on.button_pressed
	rb_denoise.text = str(_field("rb_denoise", ""))
	rb_steps.text = str(_field("rb_steps", ""))
	rb_cfg.text = str(_field("rb_cfg", ""))
	rb_conf.text = str(_field("rb_conf", ""))
	rb_maxdet.text = str(_field("rb_maxdet", ""))
	rb_extra.text = str(_field("rb_extra", ""))
	rb_neg.text = str(_field("rb_neg", ""))
	up_factor.select(clampi(int(_field("up_factor", 0)), 0, 1))
	var p = ForgeApi.section_pref(SECTION, "picks", [])
	picks = p if typeof(p) == TYPE_ARRAY else []
	source = clampi(int(ForgeApi.section_pref(SECTION, "source", 0)), 0, maxi(0, picks.size() - 1))
	_fill_det(kind1, model1, str(_field("model1", "")))
	_fill_det(kind2, model2, str(_field("model2", "")))
	_filling = false
	_render_picks()


# ── Lists ────────────────────────────────────────────────────────────────
## Called when the page opens: every list is read again, so new models show.
func opened() -> void:
	if desk and desk.conjure:
		var c = desk.conjure
		var box_id: String = c._instance_id()
		var box_name := box_id
		for b in c._instances:
			if str(b.get("id", "")) == box_id:
				box_name = str(b.get("name", box_id))
		box_label.text = "Edits render on the box the Conjure page has open: %s" % (box_name if box_name != "" else "the default box")
		_copy_checkpoints(c.checkpoints)
	if _lists_busy:
		return
	_lists_busy = true
	await _load_detectors()
	await _load_runs()
	await _load_edit_defaults()
	await _load_upscale_models()
	await _load_upscale_queue()
	await _load_temps()
	_lists_busy = false


func _load_detectors() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/detail/detectors", null, false, 30.0)
	if not is_inside_tree() or not res.ok or typeof(res.json) != TYPE_DICTIONARY:
		return
	detectors = res.json
	var w1 := _meta(model1)
	if w1 == "":
		w1 = str(_field("model1", ""))
	var w2 := _meta(model2)
	if w2 == "":
		w2 = str(_field("model2", ""))
	_filling = true
	_fill_det(kind1, model1, w1)
	_fill_det(kind2, model2, w2)
	_filling = false


## Detector list for one slot. The first row "none" turns the slot off.
func _fill_det(kind_btn: OptionButton, model_btn: OptionButton, want: String) -> void:
	var kind: String = KINDS[clampi(kind_btn.selected, 0, KINDS.size() - 1)]
	model_btn.clear()
	model_btn.add_item("— none (no repair) —")
	model_btn.set_item_metadata(0, "")
	var rows = detectors.get(kind, [])
	if typeof(rows) == TYPE_ARRAY:
		for d in rows:
			var name := str(d.get("name", "")) if typeof(d) == TYPE_DICTIONARY else str(d)
			if name == "":
				continue
			model_btn.add_item(name)
			model_btn.set_item_metadata(model_btn.item_count - 1, name)
	if want == "" or not _select_meta(model_btn, want):
		model_btn.select(0)


func current_detailers() -> Array:
	var out: Array = []
	var n1 := _meta(model1)
	if n1 != "":
		out.append({"kind": KINDS[kind1.selected], "name": n1})
	if det2_on.button_pressed:
		var n2 := _meta(model2)
		if n2 != "":
			out.append({"kind": KINDS[kind2.selected], "name": n2})
	return out


func _load_runs() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/runs", null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	var pop := runs_menu.get_popup()
	pop.clear()
	var rows = res.json.get("runs", [])
	if typeof(rows) != TYPE_ARRAY:
		return
	for r in rows:
		var id := str(r.get("run_id", "")) if typeof(r) == TYPE_DICTIONARY else ""
		if id == "" or id.begins_with("_"):
			continue
		pop.add_item(id)
		if pop.item_count >= 60:
			break
	runs_menu.disabled = pop.item_count == 0
	if run_edit.text.strip_edges() == "" and pop.item_count > 0:
		run_edit.text = pop.get_item_text(0)
		_save()


func _load_edit_defaults() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/edit/defaults", null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	apply_edit_defaults(res.json)


func apply_edit_defaults(d: Dictionary) -> void:
	if d.get("steps") != null:
		edit_steps.placeholder_text = "default %s" % str(d["steps"])
	if d.get("cfg") != null:
		edit_cfg.placeholder_text = "default %s" % str(d["cfg"])
	if d.get("denoise") != null:
		edit_denoise.placeholder_text = "default %s" % str(d["denoise"])
	edit_model_hint.text = "Model %s · encoder %s%s" % [str(d.get("unet_name", "?")), str(d.get("clip_name", "?")), (" · " + str(d["lora_name"])) if str(d.get("lora_name", "")) != "" else ""]
	var ready := bool(d.get("ready", true))
	edit_ready.visible = not ready
	edit_ready.text = "The edit model is not on this render box: %s" % ", ".join(PackedStringArray(d.get("missing", [])))
	edit_btn.disabled = not ready
	edit_rush_btn.disabled = not ready


func _load_upscale_models() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/detail/upscale/models", null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	var want := _meta(up_model)
	if want == "":
		want = str(_field("up_model", ""))
	if want == "":
		want = str(res.json.get("default", ""))
	_filling = true
	up_model.clear()
	var names = res.json.get("models", [])
	if typeof(names) == TYPE_ARRAY:
		for n in names:
			up_model.add_item(str(n))
			up_model.set_item_metadata(up_model.item_count - 1, str(n))
	if up_model.item_count == 0:
		up_model.add_item("no upscale models found")
		up_model.set_item_metadata(0, "")
	elif not _select_meta(up_model, want):
		up_model.select(0)
	_filling = false


func _load_upscale_queue() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/detail/upscale/queue", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	var pending := int(res.json.get("pending", 0))
	var current := str(res.json.get("current", "")) if res.json.get("current") != null else ""
	var bits: PackedStringArray = []
	if current != "":
		bits.append("upscaling %s" % current.get_file())
	if pending > 0:
		bits.append("%d upscale(s) waiting for an idle line" % pending)
	up_queue.text = " · ".join(bits)


## Repaint model: the Conjure page's list, plus "keep the default" on top.
func _copy_checkpoints(src: OptionButton) -> void:
	var want := _meta(rb_ckpt)
	if want == "" and rb_ckpt.item_count == 0:
		want = str(_field("rb_ckpt", ""))
	_filling = true
	rb_ckpt.clear()
	rb_ckpt.add_item("— keep the default —")
	rb_ckpt.set_item_metadata(0, "")
	for i in src.item_count:
		if src.is_item_separator(i):
			rb_ckpt.add_separator(src.get_item_text(i))
			continue
		rb_ckpt.add_item(src.get_item_text(i))
		rb_ckpt.set_item_metadata(rb_ckpt.item_count - 1, src.get_item_metadata(i))
	if want == "" or not _select_meta(rb_ckpt, want):
		rb_ckpt.select(0)
	_filling = false


# ── Picks ────────────────────────────────────────────────────────────────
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
		_log("Could not read those files.")
		return
	_log("Uploading %d picture(s)…" % files.size())
	var form: Dictionary = ForgeApi.multipart(files, "files")
	var res: Dictionary = await ForgeApi.request_raw("POST", "/api/edit/upload", form["body"], form["content_type"], 600.0)
	if not is_inside_tree():
		return
	if not res.ok:
		_log("Upload failed: %s" % res.error)
		ForgeApi.notify("Upload failed: %s" % res.error, true)
		return
	add_picks(res.json.get("items", []))
	_log("Uploaded %d picture(s). Ready to repair." % int(res.json.get("count", 0)))


func _from_gallery() -> void:
	var items: Array = []
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		items = desk.gallery_panel.selected_items()
	if items.is_empty():
		ForgeApi.notify("Tick some pictures in the Gallery first.", true)
		return
	add_picks(items)
	ForgeApi.notify("Added %d picture(s) to the Repair Bay" % items.size(), false)


## Add pictures (gallery or upload rows). The first new one becomes the source.
func add_picks(items: Array) -> void:
	var first_new := -1
	for it in items:
		if typeof(it) != TYPE_DICTIONARY or str(it.get("path", "")) == "":
			continue
		var dup := false
		for p in picks:
			if str(p.get("path", "")) == str(it["path"]):
				dup = true
				break
		if dup:
			continue
		picks.append({
			"path": str(it["path"]),
			"rel_path": str(it.get("rel_path", "")),
			"name": str(it.get("display_name", it.get("filename", ""))),
			"run_id": str(it.get("run_id", "")) if it.get("run_id") != null else "",
		})
		if first_new < 0:
			first_new = picks.size() - 1
	if first_new >= 0:
		set_source(first_new)
	else:
		_render_picks()
	_save()


## Pick the picture that detailers and upscale work on.
func set_source(index: int) -> void:
	if index < 0 or index >= picks.size():
		return
	source = index
	var rid := str(picks[index].get("run_id", ""))
	if rid != "" and rid != run_edit.text:
		run_edit.text = rid
		temp_id = ""
		if is_inside_tree() and visible:
			_load_temps()
	_render_picks()
	_save()


func source_path() -> String:
	if source >= 0 and source < picks.size():
		return str(picks[source].get("path", ""))
	if desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		var items: Array = desk.gallery_panel.selected_items()
		if not items.is_empty():
			return str(items[0].get("path", ""))
	return ""


func _edit_paths() -> Array:
	var out: Array = []
	for p in picks:
		if str(p.get("path", "")) != "":
			out.append(str(p["path"]))
	if out.is_empty() and desk and desk.gallery_panel and desk.gallery_panel.has_method("selected_items"):
		for it in desk.gallery_panel.selected_items():
			if str(it.get("path", "")) != "":
				out.append(str(it["path"]))
	return out


func _render_picks() -> void:
	for child in thumbs.get_children():
		thumbs.remove_child(child)
		child.queue_free()
	for i in picks.size():
		var p: Dictionary = picks[i]
		var drop := func():
			picks.remove_at(i)
			if source >= picks.size():
				source = maxi(0, picks.size() - 1)
			_render_picks()
			_save()
		var tip := "%s\nClick: use this picture for repair and upscale." % str(p.get("name", p.get("path", "")))
		var tile := UI.pick_tile(110, tip, i == source, "source" if i == source else "", drop, func(): set_source(i))
		thumbs.add_child(tile)
		_load_thumb(str(p.get("rel_path", "")) if str(p.get("rel_path", "")) != "" else str(p.get("path", "")), tile.get_node("Pic") as TextureRect)
	if picks.is_empty():
		picked_hint.text = "No pictures picked. Edit can also use the pictures ticked in the Gallery."
	else:
		picked_hint.text = "%d picked · repair and upscale use the highlighted one" % picks.size()


func _frame(on: bool) -> PanelContainer:
	var frame := PanelContainer.new()
	var box := StyleBoxFlat.new()
	box.bg_color = Color(0, 0, 0, 0.25)
	box.set_corner_radius_all(6)
	box.set_border_width_all(3 if on else 1)
	box.border_color = Art.ACID if on else Color(1, 1, 1, 0.12)
	box.set_content_margin_all(3)
	frame.add_theme_stylebox_override("panel", box)
	frame.mouse_filter = Control.MOUSE_FILTER_STOP
	return frame


func _load_thumb(key: String, target: TextureRect) -> void:
	if key == "":
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/thumb?path=%s&w=320" % key.uri_encode(), null, true, 45.0)
	if not res.ok or not is_instance_valid(target):
		return
	var t := Thumbs.decode_texture(res.bytes)
	if t != null:
		target.texture = t


# ── 1. Edit ──────────────────────────────────────────────────────────────
func edit_body(paths: Array) -> Dictionary:
	var inst: String = desk.conjure._instance_id() if desk and desk.conjure else ""
	var seed_v = num_or_null(edit_seed.text, true)
	return {
		"paths": paths,
		"instruction": instruction.text.strip_edges(),
		"negative": edit_negative.text.strip_edges(),
		"seed": seed_v if seed_v != null else 0,
		"qty": clampi(int(edit_qty.value), 1, 16),
		"steps": num_or_null(edit_steps.text, true),
		"cfg": num_or_null(edit_cfg.text),
		"denoise": num_or_null(edit_denoise.text),
		"instance": inst if inst != "" else null,
	}


func _edit(rush: bool) -> void:
	var paths := _edit_paths()
	if paths.is_empty():
		ForgeApi.notify("Pick a picture first (upload, or tick some in the Gallery).", true)
		return
	if instruction.text.strip_edges() == "":
		ForgeApi.notify("Say what to change.", true)
		return
	edit_btn.disabled = true
	edit_rush_btn.disabled = true
	edit_status.text = "Queueing…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/edit/run", edit_body(paths))
	if not is_inside_tree():
		return
	edit_btn.disabled = false
	edit_rush_btn.disabled = false
	if not res.ok:
		edit_status.text = "Error: %s" % res.error
		ForgeApi.notify("Edit failed: %s" % res.error, true)
		return
	_edit_job = str(res.json.get("job_id", ""))
	_edit_seen = ""
	var count := int(res.json.get("count", paths.size()))
	var ahead := int(res.json.get("position", 0))
	if rush and _edit_job != "" and desk and desk.conjure:
		var err: String = await desk.conjure._bring_to_front([_edit_job])
		if not is_inside_tree():
			return
		if err == "":
			edit_status.text = "⚡ At the front of the line: %d picture(s). The result goes to the Gallery." % count
		else:
			edit_status.text = "Queued (%d ahead), but it could not move to the front: %s" % [ahead, err]
	elif ahead > 0:
		edit_status.text = "Queued (%d ahead): %d picture(s). The result goes to the Gallery." % [ahead, count]
	else:
		edit_status.text = "Editing %d picture(s)…" % count
	ForgeApi.notify("Edit queued", false)
	if desk:
		desk.request_refresh()


func _cancel_edits() -> void:
	if desk and not await desk.confirm_cancel("🛑 Cancel edits?", "Stop every edit. Waiting edits leave the line. A running edit stops."):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/edit/cancel-all", {})
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Cancel failed: %s" % res.error, true)
		return
	var n: int = (res.json.get("cancelled", []) as Array).size() + (res.json.get("interrupted", []) as Array).size()
	edit_status.text = "Cancelled %d edit job(s)" % n if n else "Nothing to cancel"
	ForgeApi.notify(edit_status.text, false)
	_edit_job = ""
	if desk:
		desk.request_refresh()


## Follow the last edit. Reads only the queue copy the app already has (no
## extra request): it updates when the Queue page has read the line.
func _watch_edit() -> void:
	if _edit_job == "" or desk == null or not is_visible_in_tree() or _watching:
		return
	_watch_n += 1
	# Old server: the whole line is the only way to see one job, so once a minute.
	if not desk.job_route_live() and _watch_n % 12 != 1:
		return
	_watching = true
	var j: Dictionary = await desk.job_row(_edit_job, 60000)
	_watching = false
	if is_inside_tree() and not j.is_empty():
		show_edit_job(j)


func show_edit_job(j: Dictionary) -> void:
	var st := str(j.get("status", ""))
	var key := st + str(j.get("finished", ""))
	if key == _edit_seen:
		return
	_edit_seen = key
	match st:
		"queued":
			edit_status.text = "Waiting in the line…"
		"running":
			edit_status.text = "Editing…"
		"done":
			var result = j.get("result", {})
			var rows: Array = []
			if typeof(result) == TYPE_DICTIONARY and typeof(result.get("results", [])) == TYPE_ARRAY:
				for r in result["results"]:
					if typeof(r) == TYPE_DICTIONARY and str(r.get("out", "")) != "":
						rows.append(r)
			var failed := int(result.get("failed", 0)) if typeof(result) == TYPE_DICTIONARY else 0
			edit_status.text = "Done: %d picture(s)%s" % [rows.size(), (" (%d failed)" % failed) if failed else ""]
			_paint_edit_results(rows)
			_edit_job = ""
			if desk:
				desk.set("_gallery_stale", true)
		"error":
			edit_status.text = "Failed: %s" % str(j.get("error", "unknown")).left(90)
			_edit_job = ""
		"cancelled":
			edit_status.text = "Cancelled"
			_edit_job = ""
		"gone":
			edit_status.text = "Finished. The result is in the Gallery."
			_edit_job = ""
			if desk:
				desk.set("_gallery_stale", true)


func _paint_edit_results(rows: Array) -> void:
	for child in edit_results.get_children():
		edit_results.remove_child(child)
		child.queue_free()
	for r in rows:
		var out := str(r.get("out", ""))
		var frame := _frame(false)
		frame.tooltip_text = "Click to see it big.\n" + str(r.get("instruction", ""))
		frame.gui_input.connect(func(e: InputEvent):
			if e is InputEventMouseButton and e.pressed and e.button_index == MOUSE_BUTTON_LEFT:
				_view(out, out.get_file(), [])
		)
		var tex := TextureRect.new()
		tex.custom_minimum_size = Vector2(120, 120)
		tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
		frame.add_child(tex)
		edit_results.add_child(frame)
		_load_thumb(out, tex)


# ── 2. Face and part repair ─────────────────────────────────────────────
func _need_detailer() -> bool:
	if not current_detailers().is_empty():
		return true
	ForgeApi.notify("Detailer is set to none. Pick a detailer, or use the Edit box.", true)
	_log("Detailer 1 is 'none', so there is nothing to repair. Pick a detailer to repair faces or parts, or use the Edit box.")
	return false


func _need_source() -> String:
	var path := source_path()
	if path == "":
		ForgeApi.notify("Pick a source picture first (upload, or Gallery → 🛠 To Repair Bay).", true)
	return path


func _need_run() -> String:
	var rid := run_edit.text.strip_edges()
	if rid == "":
		ForgeApi.notify("Set the run folder first (Runs ▾).", true)
	return rid


## The body for /api/detail/run. Blank repaint settings = null = saved default.
func detail_body(path: String, run_id: String, dry: bool) -> Dictionary:
	var ck := _meta(rb_ckpt)
	return {
		"run_id": run_id,
		"image_path": path,
		"detailers": current_detailers(),
		"dry_run": dry,
		"checkpoint": ck if ck != "" else null,
		"extra_prompt": rb_extra.text.strip_edges() if rb_extra.text.strip_edges() != "" else null,
		"negative": rb_neg.text.strip_edges() if rb_neg.text.strip_edges() != "" else null,
		"denoise": num_or_null(rb_denoise.text),
		"steps": num_or_null(rb_steps.text, true),
		"cfg": num_or_null(rb_cfg.text),
		"conf": num_or_null(rb_conf.text),
		"max_detections": num_or_null(rb_maxdet.text, true),
	}


func _set_busy(on: bool) -> void:
	_busy = on
	for b in [detect_btn, run_btn, dry_btn, up_btn]:
		b.disabled = on


func _detect() -> void:
	if _busy or not _need_detailer():
		return
	var path := _need_source()
	if path == "":
		return
	_set_busy(true)
	_log("Looking for faces / parts…")
	var res: Dictionary = await ForgeApi.request("POST", "/api/detail/detect", {"image_path": path, "detailers": current_detailers()}, false, 180.0)
	if not is_inside_tree():
		return
	_set_busy(false)
	if not res.ok:
		_log("ERROR: %s" % res.error)
		return
	_log("Found: %d\n%s" % [int(res.json.get("count", 0)), JSON.stringify(res.json.get("boxes", []), "  ").left(1500)])


func _run_detail(dry: bool) -> void:
	if _busy or not _need_detailer():
		return
	var path := _need_source()
	if path == "":
		return
	var rid := _need_run()
	if rid == "":
		return
	_set_busy(true)
	_log("Dry run…" if dry else "Repairing… this can take a minute.")
	var res: Dictionary = await ForgeApi.request("POST", "/api/detail/run", detail_body(path, rid, dry), false, 900.0)
	if not is_inside_tree():
		return
	_set_busy(false)
	if not res.ok:
		_log("ERROR: %s" % res.error)
		return
	temp_id = str(res.json.get("temp_id", ""))
	_log("Temp result: %s · found %d" % [temp_id, (res.json.get("boxes", []) as Array).size()])
	_load_temps()


# ── 3. Upscale ───────────────────────────────────────────────────────────
func _upscale() -> void:
	if _busy:
		return
	var path := _need_source()
	if path == "":
		return
	var rid := _need_run()
	if rid == "":
		return
	var scale := 4.0 if up_factor.selected == 1 else 2.0
	var model := _meta(up_model)
	_set_busy(true)
	_log("Upscaling %d× (ESRGAN in ComfyUI)…" % int(scale))
	var res: Dictionary = await ForgeApi.request("POST", "/api/detail/upscale", {
		"run_id": rid, "image_path": path, "scale": scale,
		"model_name": model if model != "" else null,
	}, false, 900.0)
	if not is_inside_tree():
		return
	_set_busy(false)
	if not res.ok:
		_log("ERROR: %s" % res.error)
		return
	if bool(res.json.get("queued", false)):
		_log("Waiting: %s" % str(res.json.get("message", "it runs when the line is idle")))
	else:
		_log("Done → %s\n(model: %s)" % [str(res.json.get("out", "")), str(res.json.get("model", ""))])
		if desk:
			desk.set("_gallery_stale", true)
	_load_upscale_queue()
	_load_temps()


# ── 4. Temp results ─────────────────────────────────────────────────────
func _load_temps() -> void:
	var rid := run_edit.text.strip_edges()
	if rid == "":
		paint_temps([])
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/detail/temps?run_id=%s" % rid.uri_encode(), null, false, 30.0)
	if not is_inside_tree() or not res.ok or rid != run_edit.text.strip_edges():
		return
	var rows = res.json.get("temps", [])
	paint_temps(rows if typeof(rows) == TYPE_ARRAY else [])


func paint_temps(rows: Array) -> void:
	temps = rows
	var still := false
	for t in rows:
		if str(t.get("temp_id", "")) == temp_id:
			still = true
	if not still:
		temp_id = ""
	for child in temp_grid.get_children():
		temp_grid.remove_child(child)
		child.queue_free()
	for t in rows:
		if typeof(t) != TYPE_DICTIONARY:
			continue
		var id := str(t.get("temp_id", ""))
		var path := str(t.get("path", ""))
		var cell := VBoxContainer.new()
		var frame := _frame(id == temp_id)
		frame.tooltip_text = "Click: pick it. Double-click: see it big."
		frame.gui_input.connect(func(e: InputEvent):
			if e is InputEventMouseButton and e.pressed and e.button_index == MOUSE_BUTTON_LEFT:
				pick_temp(id)
				if e.double_click:
					_view(path, str(t.get("pretty", id)), [
						["Accept → detailed/", _accept],
						["Reject (delete temp)", _reject],
					])
		)
		var tex := TextureRect.new()
		tex.custom_minimum_size = Vector2(150, 150)
		tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
		frame.add_child(tex)
		cell.add_child(frame)
		var cap := Label.new()
		cap.text = str(t.get("pretty", id))
		cap.custom_minimum_size = Vector2(156, 0)
		cap.clip_text = true
		cap.add_theme_font_size_override("font_size", 12)
		cell.add_child(cap)
		temp_grid.add_child(cell)
		_load_thumb(path, tex)
	temp_hint.text = "No temp results in this run." if rows.is_empty() else "%d temp result(s). Click one to pick it. Double-click shows it big." % rows.size()


func pick_temp(id: String) -> void:
	temp_id = id
	var i := 0
	for cell in temp_grid.get_children():
		if i < temps.size() and cell.get_child_count() > 0:
			var frame := cell.get_child(0) as PanelContainer
			var on := str(temps[i].get("temp_id", "")) == temp_id
			var box := frame.get_theme_stylebox("panel").duplicate() as StyleBoxFlat
			box.set_border_width_all(3 if on else 1)
			box.border_color = Art.ACID if on else Color(1, 1, 1, 0.12)
			frame.add_theme_stylebox_override("panel", box)
		i += 1


func _need_temp() -> bool:
	if temp_id != "":
		return true
	ForgeApi.notify("Click a temp result first.", true)
	return false


func _accept() -> void:
	if not _need_temp():
		return
	var rid := _need_run()
	if rid == "":
		return
	if desk and not await desk.confirm("Accept this repair?", "It is saved to the run's detailed/ folder.\nIf the source was already a detailed still, it REPLACES the original.", "Accept"):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/detail/accept", {"run_id": rid, "temp_id": temp_id})
	if not is_inside_tree():
		return
	if not res.ok:
		_log("ERROR: %s" % res.error)
		return
	var msg := "Accepted → %s" % str(res.json.get("library_path", ""))
	if str(res.json.get("replaced_source", "")) != "" and res.json.get("replaced_source") != null:
		msg += "\nReplaced the original: %s" % str(res.json["replaced_source"])
	_log(msg)
	temp_id = ""
	if _viewer and _viewer.visible:
		_viewer.hide()
	if desk:
		desk.set("_gallery_stale", true)
	_load_temps()


func _reject() -> void:
	if not _need_temp():
		return
	var rid := _need_run()
	if rid == "":
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/detail/reject", {"run_id": rid, "temp_id": temp_id})
	if not is_inside_tree():
		return
	if not res.ok:
		_log("ERROR: %s" % res.error)
		return
	_log("Rejected: the temp result is deleted. The source is not touched.")
	temp_id = ""
	if _viewer and _viewer.visible:
		_viewer.hide()
	_load_temps()


func _rerun() -> void:
	if _busy or not _need_temp():
		return
	var rid := _need_run()
	if rid == "":
		return
	_set_busy(true)
	_log("Re-run: deleting the temp result and repairing again…")
	var res: Dictionary = await ForgeApi.request("POST", "/api/detail/rerun", {"run_id": rid, "temp_id": temp_id, "detailers": current_detailers()}, false, 900.0)
	if not is_inside_tree():
		return
	_set_busy(false)
	if not res.ok:
		_log("ERROR: %s" % res.error)
		return
	temp_id = str(res.json.get("temp_id", ""))
	_log("New temp result: %s" % temp_id)
	_load_temps()


# ── Big view ─────────────────────────────────────────────────────────────
## actions: [[label, Callable], …]
func _view(path: String, title: String, actions: Array) -> void:
	if path == "":
		return
	if _viewer == null:
		_viewer = Window.new()
		_viewer.size = Vector2i(1000, 760)
		_viewer.close_requested.connect(_viewer.hide)
		var col := VBoxContainer.new()
		col.set_anchors_preset(Control.PRESET_FULL_RECT)
		_viewer.add_child(col)
		# Mouse wheel up zooms in toward the mouse, down zooms back out to 100 %.
		_viewer_zoom = preload("res://scripts/zoom_view.gd").new()
		_viewer_zoom.size_flags_vertical = Control.SIZE_EXPAND_FILL
		col.add_child(_viewer_zoom)
		_viewer_pic = _viewer_zoom.pic
		_viewer_actions = HBoxContainer.new()
		_viewer_actions.alignment = BoxContainer.ALIGNMENT_CENTER
		_viewer_actions.add_theme_constant_override("separation", 8)
		col.add_child(_viewer_actions)
		add_child(_viewer)
	_viewer.title = title
	_viewer_pic.texture = null
	_viewer_zoom.reset()
	for child in _viewer_actions.get_children():
		_viewer_actions.remove_child(child)
		child.queue_free()
	for a in actions:
		_viewer_actions.add_child(_button(str(a[0]), a[1]))
	_viewer_actions.add_child(_button("Close", _viewer.hide))
	_viewer.popup_centered()
	var res: Dictionary = await ForgeApi.request("GET", "/api/file?path=%s" % path.uri_encode(), null, true, 120.0)
	if not res.ok or not is_instance_valid(_viewer_pic) or not _viewer.visible:
		return
	var t := Thumbs.decode_texture(res.bytes)
	if t != null:
		_viewer_pic.texture = t


## Optional features: edit, face repair and upscale each need their own feature.
func apply_features() -> void:
	var gate = preload("res://scripts/feature_gate.gd")
	for pair in [[_sec_edit, "edit"], [_sec_faces, "faces"], [_sec_upscale, "upscale"]]:
		if pair[0]:
			var sec: Control = pair[0]
			var outer: Control = sec.get_parent() if sec.get_parent() is PanelContainer else sec
			outer.visible = gate.on(str(pair[1]))
