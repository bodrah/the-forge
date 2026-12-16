extends Control

const Art = preload("res://scripts/forge_art.gd")
const Profiles = preload("res://scripts/forge_profiles.gd")
const ImportFile = preload("res://scripts/qg_import.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")
const CivitaiModels = preload("res://scripts/civitai_models.gd")

# Same list as the web page (SwarmUI's aspect presets at ~1 MP).
const PRESETS := [
	["1:1 (Square)", 1024, 1024],
	["4:3 (Old PC)", 1152, 896],
	["3:2 (Semi-wide)", 1216, 832],
	["8:5 (Wide)", 1280, 800],
	["16:9 (Standard Widescreen)", 1344, 768],
	["21:9 (Ultra-Widescreen)", 1536, 640],
	["3:4 (Portrait)", 896, 1152],
	["2:3 (Semi-tall)", 832, 1216],
	["5:8 (Tall)", 800, 1280],
	["9:16 (Very Tall)", 768, 1344],
	["9:21 (Ultra-Tall)", 640, 1536],
]
# Model list groups, in this order (same as the web page).
const FAMILIES := [
	["krea2", "Krea 2"],
	["anima", "Anima"],
	["illustrious", "Illustrious / SDXL"],
	["flux", "Flux"],
	["other", "Other"],
]
const LORA_TYPES := [
	["Auto (from model)", "auto"],
	["Anima", "anima"],
	["Illustrious / SDXL", "illustrious"],
	["Flux", "flux"],
	["All (no filter)", "all"],
]

var desk: Control
var prompt: TextEdit
var negative: TextEdit
var checkpoints: OptionButton
var boxes: OptionButton
var add_model_btn: Button
var pay: OptionButton              # CivitAI: SFW or NSFW, goes with each job
var civitai_win: Window
var preset: OptionButton
var width_spin: SpinBox
var height_spin: SpinBox
var steps_spin: SpinBox
var cfg_spin: SpinBox
## Sampler and scheduler. A model change sets the family's default pair
## (GET /api/sampling); the user can pick another for this page.
var sampler_opt: OptionButton
var scheduler_opt: OptionButton
var _family_sampling: Dictionary = {}
var count_spin: SpinBox
var seed_edit: LineEdit
var field_labels: Dictionary = {}
var character_edit: LineEdit
var lora_filter: LineEdit
var lora_family: OptionButton
var lora_list: ItemList
var lora_chips: VBoxContainer
var balance_box: CheckBox
var jail_box: CheckBox
var status: Label
var bar: ProgressBar
var preview: TextureRect
var _idle_art: Control
var file_dialog: FileDialog

var arch_by_name: Dictionary = {}
var friendly: Dictionary = {}
var catalog: Array = []
var picked: Array = []
var _filling := false
var _preview_seq := 0
var _preview_token := 0
var _import_to_jail := false
var _import_rush := false
var _load_gen := 0
var _lora_gen := 0
var _loras_at := 0
var character_menu: MenuButton
var character_hint: Label
var lora_tag_hint: Label
var transmute_btn: Button
var undo_btn: Button
var save_dialog: FileDialog
var _character_names: Array = []
var _instances: Array = []
var _before_transmute := ""
var _save_text := ""


func _ready() -> void:
	var scroll := ScrollContainer.new()
	scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO  # too wide: a side bar, never cut off
	add_child(scroll)
	var box := VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", 8)
	scroll.add_child(box)
	var margin := MarginContainer.new()
	margin.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	margin.add_theme_constant_override("margin_left", 12)
	margin.add_theme_constant_override("margin_right", 12)
	margin.add_theme_constant_override("margin_top", 8)
	margin.add_theme_constant_override("margin_bottom", 12)
	box.add_child(margin)
	var form := VBoxContainer.new()
	form.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	form.add_theme_constant_override("separation", 8)
	margin.add_child(form)

	var row1 := HBoxContainer.new()
	row1.add_theme_constant_override("separation", 8)
	form.add_child(row1)
	checkpoints = OptionButton.new()
	checkpoints.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	checkpoints.clip_text = true
	checkpoints.item_selected.connect(func(_i): _on_checkpoint())
	row1.add_child(checkpoints)
	boxes = OptionButton.new()
	boxes.custom_minimum_size = Vector2(180, 0)
	boxes.item_selected.connect(func(_i):
		_paint_add_model()
		if not _filling:
			_reload_lists()
	)
	row1.add_child(boxes)
	pay = OptionButton.new()
	pay.add_item("CivitAI: SFW")
	pay.add_item("CivitAI: NSFW")
	pay.select(1 if str(ForgeApi.pref("civitai", "sfw")) == "nsfw" else 0)
	pay.visible = false
	pay.item_selected.connect(func(_i): ForgeApi.set_pref("civitai", _pay()))
	row1.add_child(pay)
	var refresh := Button.new()
	refresh.text = "Refresh"
	refresh.tooltip_text = "Read the model and LoRA lists again from the render box."
	# fresh = the server re-reads the box now. Without it, the server hands
	# back its saved copy, and a new LoRA did not show until much later.
	refresh.pressed.connect(func(): _reload_lists(true))
	row1.add_child(refresh)
	add_model_btn = Button.new()
	add_model_btn.text = "Add model"
	add_model_btn.visible = false
	add_model_btn.pressed.connect(_open_civitai_models)
	row1.add_child(add_model_btn)

	# Wraps onto a new line when space is short (big text size, small window).
	var row2 := HFlowContainer.new()
	row2.add_theme_constant_override("h_separation", 8)
	row2.add_theme_constant_override("v_separation", 6)
	form.add_child(row2)
	preset = OptionButton.new()
	for item in PRESETS:
		preset.add_item("%s — %d×%d" % [item[0], item[1], item[2]])
	preset.add_item("Custom")
	preset.item_selected.connect(_on_preset)
	_labeled(row2, "Size", "Preset shape. The numbers beside it are the width and height.", preset)
	width_spin = _spin(row2, "Width", "How wide the picture is, in pixels.", 256, 4096, 64, 832)
	height_spin = _spin(row2, "Height", "How tall the picture is, in pixels.", 256, 4096, 64, 1216)
	steps_spin = _spin(row2, "Steps", "Sampling steps. More steps take longer.", 1, 150, 1, 12)
	cfg_spin = _spin(row2, "CFG", "How strongly the prompt is followed.", 0, 30, 0.1, 4)
	cfg_spin.rounded = false
	sampler_opt = OptionButton.new()
	sampler_opt.custom_minimum_size = Vector2(160, 0)
	_labeled(row2, "Sampler", "How each step is taken. A model change picks the one its family is made for.", sampler_opt)
	scheduler_opt = OptionButton.new()
	scheduler_opt.custom_minimum_size = Vector2(150, 0)
	_labeled(row2, "Scheduler", "How the noise steps are spread. A model change picks the one its family is made for (Anima, Flux, Krea 2: simple; Illustrious: normal).", scheduler_opt)
	_fill_sampling(Profiles.SAMPLERS, Profiles.SCHEDULERS)
	count_spin = _spin(row2, "Qty", "How many pictures to make.", 1, 32, 1, 1)
	seed_edit = LineEdit.new()
	seed_edit.placeholder_text = "seed (blank = random)"
	seed_edit.custom_minimum_size = Vector2(160, 0)
	_labeled(row2, "Seed", "The same number repeats the picture. Blank is random.", seed_edit)

	var character_row := HBoxContainer.new()
	character_row.add_theme_constant_override("separation", 8)
	form.add_child(character_row)
	character_edit = LineEdit.new()
	character_edit.placeholder_text = "Character folder (blank = today's date folder)"
	character_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	character_edit.text_changed.connect(func(_t): _paint_character_hint())
	character_row.add_child(character_edit)
	character_menu = MenuButton.new()
	character_menu.text = "Folders ▾"
	character_menu.flat = false
	character_menu.tooltip_text = "Folders that already exist. Pick one to write into it."
	character_menu.get_popup().index_pressed.connect(_on_character_pick)
	character_row.add_child(character_menu)
	character_hint = Label.new()
	character_hint.add_theme_color_override("font_color", Art.MUTED)
	form.add_child(character_hint)

	prompt = TextEdit.new()
	prompt.placeholder_text = "Positive prompt"
	prompt.custom_minimum_size = Vector2(0, 160)
	prompt.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	prompt.text_changed.connect(_paint_lora_tag_hint)
	form.add_child(prompt)
	var transmute_row := HBoxContainer.new()
	transmute_row.add_theme_constant_override("separation", 8)
	form.add_child(transmute_row)
	transmute_btn = Button.new()
	transmute_btn.text = "Transmute"
	transmute_btn.tooltip_text = "Qwen rewrites the prompt above with the Forge's own image prompt rules. Undo puts it back."
	transmute_btn.pressed.connect(_transmute)
	transmute_row.add_child(transmute_btn)
	undo_btn = Button.new()
	undo_btn.text = "⟲ Undo"
	undo_btn.tooltip_text = "Put the prompt back the way it was."
	undo_btn.visible = false
	undo_btn.pressed.connect(_undo_transmute)
	transmute_row.add_child(undo_btn)
	negative = TextEdit.new()
	negative.placeholder_text = "Negative prompt"
	negative.custom_minimum_size = Vector2(0, 64)
	negative.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	form.add_child(negative)

	var lora_row := HBoxContainer.new()
	lora_row.add_theme_constant_override("separation", 8)
	form.add_child(lora_row)
	lora_filter = LineEdit.new()
	lora_filter.placeholder_text = "Filter LoRAs"
	lora_filter.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	lora_filter.text_changed.connect(func(_t): _fill_lora_list())
	lora_row.add_child(lora_filter)
	lora_family = OptionButton.new()
	lora_family.tooltip_text = "Which family of LoRAs to list. Auto follows the model. A LoRA's family is guessed from its file name, so pick a type when the list looks wrong. Remembered per model."
	for i in LORA_TYPES.size():
		lora_family.add_item(LORA_TYPES[i][0])
		lora_family.set_item_metadata(i, LORA_TYPES[i][1])
	lora_family.item_selected.connect(_on_lora_type)
	lora_row.add_child(lora_family)
	var add := Button.new()
	add.text = "Add LoRA"
	add.pressed.connect(_add_selected_lora)
	lora_row.add_child(add)

	lora_list = ItemList.new()
	lora_list.custom_minimum_size = Vector2(0, 140)
	lora_list.item_activated.connect(func(i): _add_lora_index(i))
	form.add_child(lora_list)
	lora_chips = VBoxContainer.new()
	form.add_child(lora_chips)
	lora_tag_hint = Label.new()
	lora_tag_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lora_tag_hint.add_theme_color_override("font_color", Art.WARN)
	lora_tag_hint.visible = false
	form.add_child(lora_tag_hint)

	# Wraps onto a new line when space is short (big text size, small window).
	var flags := HFlowContainer.new()
	flags.add_theme_constant_override("h_separation", 16)
	flags.add_theme_constant_override("v_separation", 6)
	form.add_child(flags)
	balance_box = CheckBox.new()
	balance_box.text = "Let any free box take it"
	flags.add_child(balance_box)
	jail_box = CheckBox.new()
	jail_box.text = "Park this one in jail"
	flags.add_child(jail_box)

	# Wraps onto a new line when space is short (big text size, small window).
	var actions := HFlowContainer.new()
	actions.add_theme_constant_override("h_separation", 8)
	actions.add_theme_constant_override("v_separation", 6)
	form.add_child(actions)
	var go := Button.new()
	go.text = "Conjure"
	go.pressed.connect(func(): _conjure(jail_box.button_pressed))
	actions.add_child(go)
	var queue_next := Button.new()
	queue_next.text = "Rush Conjuration"
	queue_next.tooltip_text = "Put this prompt at the front of the line, behind whatever is already rendering."
	queue_next.pressed.connect(func(): _conjure(false, true))
	actions.add_child(queue_next)
	var cancel := Button.new()
	cancel.text = "Cancel Quick Conjure"
	cancel.pressed.connect(_cancel_all)
	actions.add_child(cancel)
	var rebalance := Button.new()
	rebalance.text = "⚖ Rebalance"
	rebalance.tooltip_text = "Unpin every waiting job from its box and put it on the shared line, so whichever box frees up first takes the next picture. The running job is left alone."
	rebalance.pressed.connect(_rebalance)
	actions.add_child(rebalance)

	# Wraps onto a new line when space is short (big text size, small window).
	var import_row := HFlowContainer.new()
	import_row.add_theme_constant_override("h_separation", 8)
	import_row.add_theme_constant_override("v_separation", 6)
	form.add_child(import_row)
	var import_label := Label.new()
	import_label.text = "Import prompts:"
	import_label.add_theme_color_override("font_color", Art.MUTED)
	import_row.add_child(import_label)
	var import_btn := Button.new()
	import_btn.text = "Queue a file"
	import_btn.tooltip_text = "A .json, .txt or .csv file. Every prompt becomes its own job. A field a prompt leaves out uses this page's setting. You see a summary before anything is queued."
	import_btn.pressed.connect(func(): _pick_file(false))
	import_row.add_child(import_btn)
	var import_rush := Button.new()
	import_rush.text = "⚡ Rush a file"
	import_rush.tooltip_text = "Same as Queue a file, but every prompt goes to the FRONT of the line, in the file's order, right behind the job that is running now."
	import_rush.pressed.connect(func(): _pick_file(false, true))
	import_row.add_child(import_rush)
	var import_jail := Button.new()
	import_jail.text = "File straight to jail"
	import_jail.pressed.connect(func(): _pick_file(true))
	import_row.add_child(import_jail)
	var template_btn := Button.new()
	template_btn.text = "Download a template"
	template_btn.pressed.connect(func(): _save_file("quick_conjure_import_template.json", ImportFile.template_text()))
	import_row.add_child(template_btn)
	var catalog_btn := Button.new()
	catalog_btn.text = "Download my model & LoRA list"
	catalog_btn.tooltip_text = "A text list of your exact model names, LoRA names, character folders and this page's settings. Give it to Claude with your prompts so the file uses names that really exist."
	catalog_btn.pressed.connect(_download_catalog)
	import_row.add_child(catalog_btn)

	status = Label.new()
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	form.add_child(status)
	bar = ProgressBar.new()
	bar.max_value = 100
	bar.value = 0
	bar.custom_minimum_size = Vector2(0, 18)
	form.add_child(bar)

	var preview_row := HBoxContainer.new()
	preview_row.add_theme_constant_override("separation", 12)
	form.add_child(preview_row)
	_idle_art = Art.mascot(Vector2(150, 120))
	preview_row.add_child(_idle_art)
	preview = TextureRect.new()
	preview.custom_minimum_size = Vector2(220, 160)
	preview.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	preview.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	preview.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	preview_row.add_child(preview)

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.json, *.txt, *.md, *.csv ; Prompt files"])
	file_dialog.file_selected.connect(_on_import_file)
	add_child(file_dialog)
	save_dialog = FileDialog.new()
	save_dialog.file_mode = FileDialog.FILE_MODE_SAVE_FILE
	save_dialog.access = FileDialog.ACCESS_FILESYSTEM
	save_dialog.use_native_dialog = true
	save_dialog.file_selected.connect(_on_save_path)
	add_child(save_dialog)
	_restore_form()


func setup(owner: Control) -> void:
	desk = owner


func on_progress(payload: Dictionary) -> void:
	var state := str(payload.get("status", "idle"))
	var total := int(payload.get("total_images", 0))
	var done := int(payload.get("processed_images", 0))
	bar.value = (100.0 * done / total) if total > 0 else (35.0 if state == "running" else 0.0)
	if state == "running":
		var bits: PackedStringArray = []
		if str(payload.get("message", "")) != "":
			bits.append(str(payload.get("message")))
		if str(payload.get("phase", "")) != "":
			bits.append(str(payload.get("phase")))
		status.text = " · ".join(bits) if bits.size() else "Working…"
	elif state == "failed":
		status.text = str(payload.get("last_error", payload.get("message", "Failed")))
	var seq := int(payload.get("preview_seq", 0))
	if state == "running" and seq > _preview_seq:
		_preview_seq = seq
		_load_preview(seq)


func _labeled(parent: Node, caption: String, tip: String, control: Control) -> void:
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 2)
	var label := Label.new()
	label.text = caption
	label.tooltip_text = tip
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Art.MUTED)
	col.add_child(label)
	control.tooltip_text = tip
	col.add_child(control)
	parent.add_child(col)
	field_labels[caption] = label


func _spin(parent: Node, caption: String, tip: String, min_v: float, max_v: float, step: float, value: float) -> SpinBox:
	var spin := SpinBox.new()
	spin.min_value = min_v
	spin.max_value = max_v
	spin.step = step
	spin.value = value
	spin.rounded = step >= 1.0
	spin.custom_minimum_size = Vector2(100, 0)
	spin.value_changed.connect(func(_v): _on_size_edited())
	_labeled(parent, caption, tip, spin)
	return spin


func _restore_form() -> void:
	_filling = true
	prompt.text = str(ForgeApi.pref("prompt", ""))
	negative.text = str(ForgeApi.pref("negative", ""))
	character_edit.text = str(ForgeApi.pref("character", ""))
	seed_edit.text = str(ForgeApi.pref("seed", ""))
	width_spin.value = float(ForgeApi.pref("width", 832))
	height_spin.value = float(ForgeApi.pref("height", 1216))
	steps_spin.value = float(ForgeApi.pref("steps", 12))
	cfg_spin.value = float(ForgeApi.pref("cfg", 4))
	_select_name(sampler_opt, str(ForgeApi.pref("sampler_name", "")))
	_select_name(scheduler_opt, str(ForgeApi.pref("scheduler", "")))
	count_spin.value = float(ForgeApi.pref("count", 1))
	var raw = ForgeApi.pref("loras_json", "[]")
	var parsed = JSON.parse_string(str(raw))
	if typeof(parsed) == TYPE_ARRAY:
		picked = parsed
	_match_preset()
	_render_chips()
	_filling = false
	_paint_character_hint()
	_paint_lora_tag_hint()


func _save_form() -> void:
	if _filling:
		return
	ForgeApi.set_pref("prompt", prompt.text)
	ForgeApi.set_pref("negative", negative.text)
	ForgeApi.set_pref("character", character_edit.text)
	ForgeApi.set_pref("seed", seed_edit.text)
	ForgeApi.set_pref("width", int(width_spin.value))
	ForgeApi.set_pref("height", int(height_spin.value))
	ForgeApi.set_pref("steps", int(steps_spin.value))
	ForgeApi.set_pref("cfg", cfg_spin.value)
	ForgeApi.set_pref("sampler_name", _picked_name(sampler_opt))
	ForgeApi.set_pref("scheduler", _picked_name(scheduler_opt))
	ForgeApi.set_pref("count", int(count_spin.value))
	ForgeApi.set_pref("checkpoint", _checkpoint())
	ForgeApi.set_pref("instance", _instance_id())
	ForgeApi.set_pref("loras_json", JSON.stringify(picked))


func _on_size_edited() -> void:
	if _filling:
		return
	_filling = true
	_match_preset()
	_filling = false


func _match_preset() -> void:
	var w := int(width_spin.value)
	var h := int(height_spin.value)
	for i in PRESETS.size():
		if int(PRESETS[i][1]) == w and int(PRESETS[i][2]) == h:
			preset.select(i)
			return
	preset.select(PRESETS.size())


func _on_preset(index: int) -> void:
	if _filling or index >= PRESETS.size():
		return
	_filling = true
	width_spin.value = float(PRESETS[index][1])
	height_spin.value = float(PRESETS[index][2])
	_filling = false


func _reload_lists(fresh := false) -> void:
	_load_gen += 1
	var gen := _load_gen
	_set_model_busy(true)
	status.text = "Loading models…"
	if fresh:
		status.text = "Reading the model and LoRA lists again…"
	_load_character_folders()
	var inst: Dictionary = await ForgeApi.request("GET", "/api/instances", null, false, 30.0)
	if gen != _load_gen or not is_inside_tree():
		if gen == _load_gen:
			_set_model_busy(false)
		return
	_fill_boxes(inst.json if inst.ok else {})
	await _load_sampling()
	if gen != _load_gen or not is_inside_tree():
		if gen == _load_gen:
			_set_model_busy(false)
		return
	await _load_checkpoints(fresh)
	# First time on this page (nothing saved yet): the model's family pair.
	if str(ForgeApi.pref("scheduler", "")) == "" and _checkpoint() != "":
		_apply_family_sampling(Profiles.profile_of(_checkpoint(), arch_by_name))
	if gen != _load_gen or not is_inside_tree():
		if gen == _load_gen:
			_set_model_busy(false)
		return
	await _load_loras(fresh)
	if gen != _load_gen or not is_inside_tree():
		if gen == _load_gen:
			_set_model_busy(false)
		return
	if status.text == "Loading models…" or status.text == "Reading the model and LoRA lists again…":
		status.text = "Lists read again: %d models, %d LoRAs." % [checkpoints.item_count, catalog.size()] if fresh else ""
	_set_model_busy(false)


## Called when a LoRA was uploaded, changed or removed in The Vault.
func reload_loras(fresh := true) -> void:
	await _load_loras(fresh)


## Called when the Conjure tab opens. A quick re-ask (at most every 30 s):
## the server answers from its copy and checks the box behind it.
func opened() -> void:
	if catalog.is_empty() or Time.get_ticks_msec() - _loras_at < 30000:
		return
	_load_loras()


func _set_model_busy(on: bool) -> void:
	if desk and desk.has_method("set_tab_busy"):
		desk.set_tab_busy("conjure", on, "Loading models…" if on else "")


func _fill_boxes(payload: Dictionary) -> void:
	var current := _instance_id()
	if current == "":
		current = str(ForgeApi.pref("instance", ""))
	_filling = true
	boxes.clear()
	var list: Array = payload.get("instances", [])
	_instances = []
	for item in list:
		if typeof(item) == TYPE_DICTIONARY:
			_instances.append(item)
	var usable: Array = []
	for item in list:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		if item.get("enabled", true):
			usable.append(item)
	if usable.is_empty():
		boxes.add_item("Default box")
		boxes.set_item_metadata(0, "")
		_filling = false
		return
	var pick := 0
	for i in usable.size():
		var item: Dictionary = usable[i]
		var id := str(item.get("id", ""))
		var name := str(item.get("name", id))
		if str(item.get("vram_gb", "")) != "":
			name += " · %s GB" % item.get("vram_gb")
		boxes.add_item(name)
		boxes.set_item_metadata(i, id)
		if id == current:
			pick = i
	boxes.select(pick)
	_filling = false
	_paint_add_model()


## "Add model" is for the CivitAI box only: the others use files.
func _paint_add_model() -> void:
	var id := _instance_id()
	add_model_btn.visible = _instances.any(func(i): return str(i.get("id", "")) == id and bool(i.get("paid", false)))
	pay.visible = _instances.any(func(i): return bool(i.get("paid", false)))


## How CivitAI is paid for the jobs from this page. Each job carries it; the switch on the Queue page is only for
## jobs without it.
func _pay() -> String:
	return "nsfw" if pay.selected == 1 else "sfw"


func _open_civitai_models() -> void:
	if civitai_win == null:
		civitai_win = CivitaiModels.new()
		civitai_win.changed.connect(func(): _reload_lists(true))
		add_child(civitai_win)
	civitai_win.open()


func _load_checkpoints(fresh := false) -> void:
	var path := "/api/generation?filter=all" + _instance_query()
	if fresh:
		path += "&refresh=1"
	var res: Dictionary = await ForgeApi.request("GET", path, null, false, 180.0 if fresh else 40.0)
	if not is_inside_tree():
		return
	if not res.ok:
		status.text = res.error
		return
	arch_by_name = res.json.get("arch_by_name", {})
	friendly = res.json.get("friendly_names", {})
	var names: Array = res.json.get("checkpoints", [])
	var current := str(res.json.get("current", ""))
	if current == "" and typeof(res.json.get("generation", {})) == TYPE_DICTIONARY:
		current = str(res.json.get("generation", {}).get("checkpoint", ""))
	var saved := str(ForgeApi.pref("checkpoint", ""))
	checkpoints.clear()
	# Grouped by family (Krea 2, Anima, Illustrious / SDXL, Flux, Other) and
	# sorted by name inside each group, like the web page.
	var groups := {}
	for n in names:
		var fam := _family_of(str(n))
		if not groups.has(fam):
			groups[fam] = []
		groups[fam].append(str(n))
	var pick := -1
	var first := -1
	for fam_pair in FAMILIES:
		var group: Array = groups.get(fam_pair[0], [])
		if group.is_empty():
			continue
		group.sort_custom(func(a, b): return _ck_label(a).to_lower() < _ck_label(b).to_lower())
		checkpoints.add_separator(str(fam_pair[1]))
		for filename in group:
			checkpoints.add_item(_ck_label(filename))
			var idx := checkpoints.item_count - 1
			checkpoints.set_item_metadata(idx, filename)
			checkpoints.set_item_tooltip(idx, filename)
			if first < 0:
				first = idx
			if filename == saved or (saved == "" and filename == current):
				pick = idx
	if pick < 0:
		pick = first
	if pick >= 0:
		_filling = true
		checkpoints.select(pick)
		_filling = false
		if saved == "" or saved != _checkpoint():
			_on_checkpoint()


func _on_checkpoint() -> void:
	if _filling:
		return
	var profile := Profiles.profile_of(_checkpoint(), arch_by_name)
	if profile != "":
		cfg_spin.value = Profiles.cfg_for(profile)
	_apply_family_sampling(profile)
	_sync_lora_type()
	_load_loras()


func _ck_label(filename: String) -> String:
	var label := str(friendly.get(filename, filename))
	return "%s  (%s)" % [label, filename] if label != filename else label


func _family_of(filename: String) -> String:
	var fam := str(arch_by_name.get(filename, "")).to_lower()
	if fam == "":
		fam = Profiles.infer(filename)
	if fam == "fluxkrea2":
		fam = "flux"
	for pair in FAMILIES:
		if pair[0] == fam:
			return fam
	return "other"


## LoRA type is remembered PER MODEL: one global choice would keep listing Anima
## LoRAs after a switch to an Illustrious model.
func _lora_type_map() -> Dictionary:
	var parsed = JSON.parse_string(str(ForgeApi.pref("lora_type_by_ckpt", "{}")))
	return parsed if typeof(parsed) == TYPE_DICTIONARY else {}


func _sync_lora_type() -> void:
	var want := str(_lora_type_map().get(_checkpoint(), "auto"))
	for i in lora_family.item_count:
		if str(lora_family.get_item_metadata(i)) == want:
			lora_family.select(i)
			return
	lora_family.select(0)


func _on_lora_type(_index: int) -> void:
	var map := _lora_type_map()
	var value := str(lora_family.get_selected_metadata())
	if value == "auto":
		map.erase(_checkpoint())
	else:
		map[_checkpoint()] = value
	ForgeApi.set_pref("lora_type_by_ckpt", JSON.stringify(map))
	_load_loras()


func _load_loras(fresh := false) -> void:
	# The last call started wins: a slow old answer must not overwrite a newer one.
	_lora_gen += 1
	var gen := _lora_gen
	_sync_lora_type()
	var prof := str(lora_family.get_selected_metadata() if lora_family.selected >= 0 else "auto")
	var family := Profiles.lora_profile(_checkpoint(), arch_by_name, prof)
	var path := "/api/loras/local?profile=%s%s" % [family.uri_encode(), _instance_query()]
	if fresh:
		path += "&refresh=1"
	var res: Dictionary = await ForgeApi.request("GET", path, null, false, 180.0 if fresh else 40.0)
	if not is_inside_tree() or gen != _lora_gen:
		return
	if not res.ok and not catalog.is_empty():
		status.text = "LoRA list did not load: %s" % res.error
		return  # keep the list the user already has
	_loras_at = Time.get_ticks_msec()
	catalog.clear()
	if res.ok:
		var rows: Array = res.json.get("compatible", [])
		if rows.is_empty():
			rows = res.json.get("loras", [])
		for row in rows:
			if typeof(row) == TYPE_STRING:
				catalog.append({"name": row, "family": ""})
			elif typeof(row) == TYPE_DICTIONARY:
				catalog.append({
					"name": str(row.get("name", row.get("filename", ""))),
					"family": str(row.get("family", "")),
				})
	_fill_lora_list()


func _fill_lora_list() -> void:
	lora_list.clear()
	var needle := lora_filter.text.strip_edges().to_lower()
	var shown := 0
	for entry in catalog:
		var name := str(entry.get("name", ""))
		if name == "":
			continue
		if needle != "" and name.to_lower().find(needle) < 0 and str(entry.get("family", "")).to_lower().find(needle) < 0:
			continue
		var label := name if str(entry.get("family", "")) == "" else "%s   [%s]" % [name, entry.get("family")]
		lora_list.add_item(label)
		lora_list.set_item_metadata(lora_list.item_count - 1, name)
		shown += 1
		if shown >= 300:
			break


func _add_selected_lora() -> void:
	var selected := lora_list.get_selected_items()
	if selected.is_empty():
		return
	_add_lora_index(int(selected[0]))


func _add_lora_index(index: int) -> void:
	var name := str(lora_list.get_item_metadata(index))
	if name == "":
		return
	for entry in picked:
		if str(entry.get("name", "")) == name:
			return
	picked.append({"name": name, "weight": 1.0})
	_render_chips()
	_save_form()


## Gallery ▸ ✨ To Conjure: a picture's saved recipe back into this page, so
## it can be re-rolled or tweaked (same as the web "Send to Quick Conjure").
## Inline <lora:…> tags leave the text: the LoRAs come in as chips, and an
## inline tag would silently beat the chip's weight.
func load_recipe(f: Dictionary) -> void:
	var tag := RegEx.new()
	tag.compile("(?i)<lora:[^>]+>")
	var spaces := RegEx.new()
	spaces.compile("\\s{2,}")
	var pos := spaces.sub(tag.sub(str(f.get("positive", "")), "", true), " ", true).strip_edges()
	if pos != "":
		prompt.text = pos
	if f.get("negative") != null and str(f["negative"]) != "":
		negative.text = str(f["negative"])
	var ck := str(f.get("checkpoint", "")) if f.get("checkpoint") != null else ""
	if ck != "":
		for i in checkpoints.item_count:
			if not checkpoints.is_item_separator(i) and str(checkpoints.get_item_metadata(i)) == ck:
				checkpoints.select(i)
				_on_checkpoint()
				break
	if f.get("seed") != null and str(f["seed"]) != "":
		seed_edit.text = str(int(float(f["seed"])))
	for pair in [[width_spin, "width"], [height_spin, "height"], [steps_spin, "steps"], [cfg_spin, "cfg"]]:
		var v = f.get(pair[1])
		if v != null and str(v) != "":
			(pair[0] as SpinBox).value = float(v)
	if typeof(f.get("loras")) == TYPE_ARRAY:
		picked.clear()
		for l in f["loras"]:
			if typeof(l) == TYPE_DICTIONARY and str(l.get("name", "")) != "":
				picked.append({"name": str(l["name"]), "weight": float(l.get("weight", 1.0)) if l.get("weight") != null else 1.0})
		_render_chips()
	_match_preset()
	_save_form()


func _render_chips() -> void:
	for child in lora_chips.get_children():
		child.queue_free()
	for i in picked.size():
		var entry: Dictionary = picked[i]
		var row := HBoxContainer.new()
		var name := Label.new()
		name.text = str(entry.get("name", ""))
		name.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		name.clip_text = true
		row.add_child(name)
		var weight := SpinBox.new()
		weight.min_value = -2
		weight.max_value = 2
		weight.step = 0.05
		weight.rounded = false
		weight.value = float(entry.get("weight", 1.0))
		weight.value_changed.connect(_set_weight.bind(i))
		row.add_child(weight)
		var remove := Button.new()
		remove.text = "Remove"
		remove.pressed.connect(_remove_lora.bind(i))
		row.add_child(remove)
		lora_chips.add_child(row)


func _set_weight(value: float, index: int) -> void:
	if index < 0 or index >= picked.size():
		return
	picked[index]["weight"] = value
	_save_form()


func _remove_lora(index: int) -> void:
	if index < 0 or index >= picked.size():
		return
	var gone: Dictionary = picked[index]
	picked.remove_at(index)
	_strip_lora_tag(str(gone.get("name", "")))   # the chip AND its tag in the prompt
	_render_chips()
	_save_form()


## A <lora:name:weight> tag in the prompt text is a LoRA too: the server reads it
## whatever the chips say. Prompts copied from an old picture carry it along.
func _paint_lora_tag_hint() -> void:
	if lora_tag_hint == null:
		return
	var re := RegEx.new()
	re.compile("(?i)<lora:([^>]+)>")
	var tags: PackedStringArray = []
	for m in re.search_all(prompt.text):
		tags.append(m.get_string(1))
	lora_tag_hint.visible = not tags.is_empty()
	lora_tag_hint.text = "" if tags.is_empty() else "⚠ The prompt text also holds LoRA tag(s): %s. They apply even with no chip. Delete the tag from the prompt to turn it off." % ", ".join(tags)


func _strip_lora_tag(name: String) -> void:
	if name == "":
		return
	var stem := name.replace("\\", "/").get_file()
	for ext in [".safetensors", ".pt", ".ckpt"]:
		if stem.to_lower().ends_with(ext):
			stem = stem.substr(0, stem.length() - ext.length())
	var esc := ""
	for ch in stem:
		esc += ("\\" + ch) if ".*+?^${}()|[]\\/".find(ch) >= 0 else ch
	var re := RegEx.new()
	re.compile("(?i),?[ \\t]*<lora:[^>]*" + esc + "[^>]*>")
	var out := re.sub(prompt.text, "", true)
	if out != prompt.text:
		prompt.text = out.strip_edges(false, true)
		_paint_lora_tag_hint()


func _checkpoint() -> String:
	if checkpoints.selected < 0:
		return ""
	return str(checkpoints.get_item_metadata(checkpoints.selected))


func _instance_id() -> String:
	if boxes.selected < 0:
		return ""
	return str(boxes.get_selected_metadata())


func _instance_query() -> String:
	var id := _instance_id()
	return "" if id == "" else "&instance=" + id.uri_encode()


func _queued_ids(data: Dictionary) -> Array:
	var ids: Array = []
	var many = data.get("job_ids", [])
	if typeof(many) == TYPE_ARRAY and not (many as Array).is_empty():
		for id in many:
			if str(id) != "":
				ids.append(str(id))
		return ids
	if str(data.get("job_id", "")) != "":
		ids.append(str(data.get("job_id", "")))
	return ids


func _bring_to_front(ids: Array) -> String:
	var place := 1
	for id in ids:
		var moved: Dictionary = await ForgeApi.request("POST", "/api/video/queue/reorder", {"job_id": str(id), "position": place})
		if not is_inside_tree():
			return ""
		if moved.ok:
			place += 1
		elif int(moved.get("status", 0)) == 409:
			pass
		else:
			return str(moved.get("error", "Could not move it to the front."))
	return ""


func _conjure(to_jail: bool, to_front := false) -> void:
	var text := prompt.text.strip_edges()
	if text == "":
		status.text = "Enter a prompt first."
		return
	_save_form()
	var profile := Profiles.profile_of(_checkpoint(), arch_by_name)
	if not to_jail and not await _engine_ok(profile):
		return
	if desk and desk.has_method("hermes_gate"):
		await desk.hermes_gate()
	if not is_inside_tree():
		return
	# A model family with missing files (Anima): offer them instead of a ComfyUI error.
	if not to_jail and not await preload("res://scripts/requirements_offer.gd").check_before_job(desk, _checkpoint()):
		status.text = "This model needs more files first (see the window)."
		return
	status.text = "Rushing to the front…" if to_front and not to_jail else "Queueing…"
	var body := _body_from_page(text, to_jail)
	# Rush: the server puts every picture at the front, in order, in this one
	# call. An older server ignores "front"; then the jobs are moved one by one.
	body["front"] = to_front and not to_jail
	var res: Dictionary = await ForgeApi.request("POST", "/api/quickgen", body)
	if not is_inside_tree():
		return
	if not res.ok:
		status.text = res.error
		ForgeApi.notify(res.error, true)
		return
	var count := int(res.json.get("count", 1))
	var ahead := int(res.json.get("position", 0))
	if to_front and not to_jail and bool(res.json.get("front", false)):
		status.text = "Next in line · %d image(s)" % count
	elif to_front and not to_jail:
		var front_err := await _bring_to_front(_queued_ids(res.json))
		if not is_inside_tree():
			return
		if front_err != "":
			status.text = front_err
			ForgeApi.notify(front_err, true)
			if desk:
				desk.request_refresh()
			return
		status.text = "Next in line · %d image(s)" % count
	else:
		status.text = "Parked in jail · %d image(s)" % count if to_jail else ("Queued · %d ahead · %d image(s)" % [ahead, count] if ahead else "Conjuring %d image(s)…" % count)
	ForgeApi.notify(status.text, false)
	if desk:
		desk.request_refresh()


func _body_from_page(text: String, to_jail: bool) -> Dictionary:
	var page := ImportFile.page_from_form(_checkpoint(), negative.text.strip_edges(), character_edit.text.strip_edges(), int(width_spin.value), int(height_spin.value), int(steps_spin.value), cfg_spin.value, int(count_spin.value), picked, _picked_name(sampler_opt), _picked_name(scheduler_opt))
	page["positive"] = text
	var seed_text := seed_edit.text.strip_edges()
	page["seed"] = null if seed_text == "" or seed_text == "-1" or not seed_text.is_valid_int() else int(seed_text)
	return _decorate(page, to_jail)


func _decorate(job: Dictionary, to_jail: bool) -> Dictionary:
	var ckpt := str(job.get("checkpoint", ""))
	var profile := Profiles.profile_of(ckpt, arch_by_name)
	job["instance"] = _instance_id() if _instance_id() != "" else null
	job["balance"] = balance_box.button_pressed
	job["jail"] = to_jail
	job["civitai"] = _pay()
	job["face_redraw"] = false
	job["face_strength"] = null
	job["face_prompt"] = null
	job["face_checkpoint"] = null
	job["image_profile"] = profile if profile != "" else null
	return job


func _engine_ok(profile: String, box := "") -> bool:
	if profile == "":
		return true
	var where := ("&instance=" + box.uri_encode()) if box != "" else _instance_query()
	var path := "/api/engine/mode?profile=%s%s" % [profile.uri_encode(), where]
	var res: Dictionary = await ForgeApi.request("GET", path, null, false, 20.0)
	if not res.ok or desk == null:
		return true
	var data: Dictionary = res.json
	if not data.get("restart_needed", false) or not data.get("busy", false):
		return true
	var n := int(data.get("running", 0)) + int(data.get("pending", 0))
	return await desk.confirm(
		"Switch the image engine?",
		"%s needs an engine restart (%s → %s).\n\n%d job(s) are running or queued, and the restart will fail them." % [profile, data.get("live", "?"), data.get("want", "?"), n]
	)


func _cancel_all() -> void:
	if desk and not await desk.confirm_cancel("Cancel Quick Conjure?", "Queued Quick Conjure jobs leave the line. A render that has already started is interrupted."):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/quickgen/cancel-all", {})
	if not is_inside_tree():
		return
	if res.ok:
		var n := (res.json.get("cancelled", []) as Array).size()
		var irq := (res.json.get("interrupted", []) as Array).size()
		status.text = "Cancelled %d queued · interrupted %d running" % [n, irq]
		ForgeApi.notify(status.text, false)
	else:
		status.text = res.error
		ForgeApi.notify(res.error, true)


func _pick_file(to_jail: bool, rush := false) -> void:
	_import_to_jail = to_jail
	_import_rush = rush and not to_jail
	file_dialog.title = "Queue prompts into jail" if to_jail else ("Rush prompts to the front" if _import_rush else "Queue prompts")
	file_dialog.popup_centered_ratio(0.7)


## Import works like the web page: read the file, show what will happen, and
## only then queue each prompt as its own job.
func _on_import_file(path: String) -> void:
	var text := FileAccess.get_file_as_string(path)
	if text == "":
		status.text = "Could not read that file."
		ForgeApi.notify(status.text, true)
		return
	_save_form()
	var file_name := path.get_file()
	var parsed: Dictionary = ImportFile.parse_import(file_name, text)
	if not parsed.get("ok", false):
		status.text = str(parsed.get("error", "Nothing to queue."))
		ForgeApi.notify(status.text, true)
		return
	var page := _import_page()
	var items: Array = []
	for it in parsed["items"]:
		items.append(ImportFile.merge(parsed["defaults"], it))
	var checks: Array = []
	var ok_n := 0
	for it in items:
		var check: Dictionary = ImportFile.box_check(it, page, _instances, arch_by_name)
		checks.append(check)
		if str(check["blocked"]) == "":
			ok_n += 1
	var warns: Array = (parsed["warns"] as Array).duplicate()
	warns.append_array(ImportFile.name_warnings(items, _known_models(), _known_loras()))
	var summary := ImportFile.summary(file_name, items, checks, page, warns, _box_names())
	if ok_n == 0:
		status.text = "Nothing queued: all %d prompt(s) are blocked by the box check." % items.size()
		ForgeApi.notify(status.text, true)
		if desk:
			desk.show_text("Import " + file_name, summary)
		return
	var rush := _import_rush
	var verb := ("Put %d in jail" if _import_to_jail else ("⚡ Rush %d to the front" if rush else "Queue %d")) % ok_n
	if desk and not await desk.confirm("Import " + file_name, summary, verb, "Back"):
		return
	if not is_inside_tree():
		return
	await _send_import(items, checks, page, _import_to_jail, rush)


func _import_page() -> Dictionary:
	var seed_text := seed_edit.text.strip_edges()
	return {
		"checkpoint": _checkpoint(),
		"negative": negative.text.strip_edges(),
		"character": character_edit.text.strip_edges(),
		"width": int(width_spin.value),
		"height": int(height_spin.value),
		"steps": int(steps_spin.value),
		"cfg": cfg_spin.value,
		"sampler_name": _picked_name(sampler_opt),
		"scheduler": _picked_name(scheduler_opt),
		"count": int(count_spin.value),
		"seed": null if seed_text == "" or seed_text == "-1" or not seed_text.is_valid_int() else int(seed_text),
		"loras": picked.duplicate(true),
		"instance": _instance_id(),
		"balance": balance_box.button_pressed,
		"civitai": _pay(),
		# The box a prompt goes to when it names none. Shared line = no box rule.
		"box": "" if balance_box.button_pressed else _instance_id(),
	}


## rush = every prompt to the FRONT of the line, in the file's order. The
## server puts each call at the front, so the prompts are sent LAST first; the
## first prompt then ends up first. An older server ignores "front": then the
## jobs are moved to the front afterwards, in file order (one move per job).
func _send_import(items: Array, checks: Array, page: Dictionary, to_jail: bool, rush := false) -> void:
	var todo: Array = []
	for i in items.size():
		if str(checks[i]["blocked"]) == "":
			todo.append([items[i], checks[i]])
	var skipped := items.size() - todo.size()
	if not to_jail:
		# Every model family on every box may need an engine switch: ask once per
		# pair, before anything is queued. Jailed jobs do not render now.
		var seen := {}
		for pair in todo:
			var check: Dictionary = pair[1]
			var profile := str(check.get("profile", ""))
			if profile == "":
				profile = Profiles.profile_of(str(page["checkpoint"]), arch_by_name)
			var key := profile + "|" + str(check.get("box", ""))
			if profile != "" and not seen.has(key):
				seen[key] = true
				if not await _engine_ok(profile, str(check.get("box", ""))):
					return
		if desk and desk.has_method("hermes_gate"):
			await desk.hermes_gate()
	var ok_n := 0
	var images := 0
	var fail_n := 0
	var first_err := ""
	var ids_by_prompt := {}           # file index -> job ids (rush fallback)
	var server_rushed := true
	var order := import_send_order(todo.size(), rush)
	for n in todo.size():
		var i: int = order[n]
		status.text = ("Rushing %d / %d…" if rush else "Queueing %d / %d…") % [n + 1, todo.size()]
		var body: Dictionary = ImportFile.body_for(todo[i][0], page, todo[i][1], arch_by_name, to_jail)
		if rush:
			body["front"] = true
		var res: Dictionary = await ForgeApi.request("POST", "/api/quickgen", body)
		if not is_inside_tree():
			return
		if res.ok:
			ok_n += 1
			images += int(res.json.get("count", body.get("count", 1)))
			if rush:
				ids_by_prompt[i] = _queued_ids(res.json)
				if not bool(res.json.get("front", false)):
					server_rushed = false
		else:
			fail_n += 1
			if first_err == "":
				first_err = "prompt %d: %s" % [i + 1, res.error]
	var move_err := ""
	if rush and not server_rushed and not ids_by_prompt.is_empty():
		var ordered: Array = []
		for i in todo.size():
			ordered.append_array(ids_by_prompt.get(i, []))
		status.text = "Moving %d job(s) to the front…" % ordered.size()
		move_err = await _bring_to_front(ordered)
		if not is_inside_tree():
			return
	var msg := "%s %d prompt(s) = %d image(s)" % ["Put in jail:" if to_jail else ("⚡ Rushed to the front:" if rush else "Queued"), ok_n, images]
	if move_err != "":
		msg += " · could not move all to the front (%s)" % move_err
	if skipped:
		msg += " · %d blocked by the box check" % skipped
	if fail_n:
		msg += " · %d failed (%s)" % [fail_n, first_err]
	status.text = msg
	ForgeApi.notify(msg, fail_n > 0)
	if desk:
		desk.request_refresh()


## The order prompts are sent in: file order, or last-first for a rush (each
## rushed call goes to the very front, so sending last-first keeps file order).
static func import_send_order(n: int, rush: bool) -> Array:
	var out: Array = []
	for i in n:
		out.append(n - 1 - i if rush else i)
	return out


func _known_models() -> Array:
	var out: Array = []
	for i in checkpoints.item_count:
		var meta = checkpoints.get_item_metadata(i)
		if meta != null and str(meta) != "":
			out.append(str(meta))
	return out


func _known_loras() -> Array:
	var out: Array = []
	for entry in catalog:
		out.append(str(entry.get("name", "")))
	return out


func _box_names() -> Dictionary:
	var out := {}
	for b in _instances:
		out[str(b.get("id", ""))] = str(b.get("name", b.get("id", "")))
	return out


# ── Transmute: Qwen rewrites the prompt; one-level Undo ─────────────────
func _transmute() -> void:
	var text := prompt.text.strip_edges()
	if text == "":
		status.text = "Write something to transmute first."
		return
	transmute_btn.disabled = true
	transmute_btn.text = "Transmuting…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/transmute/prompt", {"prompt": text, "kind": "image"}, false, 300.0)
	if not is_inside_tree():
		return
	transmute_btn.disabled = false
	transmute_btn.text = "Transmute"
	if res.ok and str(res.json.get("prompt", "")).strip_edges() != "":
		_before_transmute = prompt.text
		prompt.text = str(res.json["prompt"])
		undo_btn.visible = true
		_save_form()
		_paint_lora_tag_hint()
		ForgeApi.notify("Transmuted by %s" % str(res.json.get("model", "Qwen")), false)
	elif res.ok:
		ForgeApi.notify("Qwen returned nothing.", true)
	elif int(res.status) == 503 or str(res.error).find("llm_offline") >= 0:
		if desk and await desk.confirm("The LLM is offline", "Qwen does not answer. Nothing is listening where the LLM should be.\n\nStart it again?", "Resurrect it", "Stay dead"):
			var up: Dictionary = await ForgeApi.request("POST", "/api/llm/resurrect", {}, false, 120.0)
			if not is_inside_tree():
				return
			if up.ok:
				ForgeApi.notify("Ollama was already running." if up.json.get("already", false) else "Ollama is back.", false)
				await get_tree().create_timer(0.8).timeout
				if is_inside_tree():
					_transmute()
			else:
				ForgeApi.notify("Could not start it: %s" % up.error, true)
	elif int(res.status) == 404:
		ForgeApi.notify("Transmute is not on this Forge.", true)
	else:
		ForgeApi.notify("Transmute failed: %s" % res.error, true)


func _undo_transmute() -> void:
	prompt.text = _before_transmute
	undo_btn.visible = false
	_save_form()
	_paint_lora_tag_hint()
	ForgeApi.notify("Prompt restored", false)


func _rebalance() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/rebalance", {})
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Rebalance failed: %s" % res.error, true)
		return
	var n := int(res.json.get("count", 0))
	var skipped = res.json.get("skipped", [])
	var sk: int = (skipped as Array).size() if typeof(skipped) == TYPE_ARRAY else 0
	var msg := ""
	if n:
		msg = "%d job(s) now on the shared line" % n
		if sk:
			msg += " · %d left pinned (video jobs cannot balance)" % sk
	elif res.json.get("already_shared", false):
		msg = "Already shared — nothing to move"
	else:
		msg = "Nothing waiting to rebalance"
	ForgeApi.notify(msg, false)
	if desk:
		desk.request_refresh()


# ── Character folder: existing folders, and where this run will land ────
func _load_character_folders() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/character/folders?t=%d" % Time.get_ticks_msec(), null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	var names = res.json.get("names", [])
	_character_names = names if typeof(names) == TYPE_ARRAY else []
	var pop := character_menu.get_popup()
	pop.clear()
	for n in _character_names:
		pop.add_item(str(n))
	character_menu.disabled = _character_names.is_empty()
	_paint_character_hint()


func _on_character_pick(index: int) -> void:
	if index < 0 or index >= _character_names.size():
		return
	character_edit.text = str(_character_names[index])
	_save_form()
	_paint_character_hint()


## Say plainly which folder this run writes to. The server matches names without
## caring about capitals, so "tom" joins an existing "Tom" folder.
func _paint_character_hint() -> void:
	if character_hint == null:
		return
	var typed := character_edit.text.strip_edges()
	var today := Time.get_date_string_from_system()
	if typed == "":
		character_hint.text = "→ outputs/%s/  (no character folder)" % today
		return
	var hit := ""
	for n in _character_names:
		if str(n).to_lower() == typed.to_lower():
			hit = str(n)
			break
	if hit != "" and hit != typed:
		character_hint.text = "→ outputs/%s/%s/  (existing folder — \"%s\" joins it)" % [today, hit, typed]
	elif hit != "":
		character_hint.text = "→ outputs/%s/%s/  (existing folder)" % [today, hit]
	else:
		character_hint.text = "→ outputs/%s/%s/  (new folder)" % [today, typed]


# ── Downloads: the import template, and the list of names on this Forge ──
func _save_file(file_name: String, text: String) -> void:
	_save_text = text
	save_dialog.current_file = file_name
	save_dialog.title = "Save " + file_name
	save_dialog.popup_centered_ratio(0.7)


func _on_save_path(path: String) -> void:
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		ForgeApi.notify("Could not save %s." % path, true)
		return
	f.store_string(_save_text)
	f.close()
	ForgeApi.notify("Saved %s" % path, false)


func _download_catalog() -> void:
	status.text = "Making the list…"
	var out: PackedStringArray = []
	out.append("FORGE QUICK CONJURE — what exists on this Forge (use these exact spellings in the import file)")
	out.append("")
	out.append("PAGE SETTINGS RIGHT NOW (a field left out of the file uses these):")
	out.append("  checkpoint: %s" % (_checkpoint() if _checkpoint() != "" else "?"))
	out.append("  size: %dx%d  steps: %d  cfg: %s  images per prompt: %d" % [int(width_spin.value), int(height_spin.value), int(steps_spin.value), str(cfg_spin.value), int(count_spin.value)])
	out.append("  character folder: %s" % (character_edit.text.strip_edges() if character_edit.text.strip_edges() != "" else "(none: today's date folder)"))
	if pay.visible:
		out.append("  civitai: %s" % _pay())
	var page_loras: PackedStringArray = []
	for l in picked:
		page_loras.append("%s:%s" % [l.get("name", ""), l.get("weight", 1)])
	out.append("  LoRAs on the page: %s" % (", ".join(page_loras) if page_loras.size() else "(none)"))
	out.append("  negative prompt: %s" % (negative.text.strip_edges() if negative.text.strip_edges() != "" else "(none)"))
	out.append("")
	var gen: Dictionary = await ForgeApi.request("GET", "/api/generation?filter=all" + _instance_query(), null, false, 60.0)
	if not is_inside_tree():
		return
	if gen.ok:
		out.append("MODELS (the \"checkpoint\" field):")
		var arch: Dictionary = gen.json.get("arch_by_name", {})
		for n in gen.json.get("checkpoints", []):
			out.append("  %s%s" % [n, ("   [%s]" % arch[n]) if arch.has(n) and str(arch[n]) != "" else ""])
	else:
		out.append("MODELS: could not load (%s)" % gen.error)
	out.append("")
	var lo: Dictionary = await ForgeApi.request("GET", "/api/loras/local?profile=all" + _instance_query(), null, false, 60.0)
	if not is_inside_tree():
		return
	if lo.ok:
		var rows: Array = lo.json.get("compatible", [])
		if rows.is_empty():
			rows = lo.json.get("loras", [])
		out.append("LORAS (the \"loras\" field; weight usually 0.5 to 1.0):")
		for l in rows:
			if typeof(l) == TYPE_DICTIONARY:
				var line := "  " + str(l.get("name", l.get("filename", "")))
				if str(l.get("family", "")) != "":
					line += "   [%s]" % l["family"]
				if l.get("default_weight", null) != null:
					line += "   default weight %s" % str(l["default_weight"])
				out.append(line)
			else:
				out.append("  " + str(l))
	else:
		out.append("LORAS: could not load (%s)" % lo.error)
	out.append("")
	out.append("CHARACTER FOLDERS (the \"character\" field; blank = today's date folder):")
	if _character_names.is_empty():
		out.append("  (none listed yet; any new name makes a new folder)")
	for c in _character_names:
		out.append("  " + str(c))
	out.append("")
	out.append("RESOLUTION PRESETS (the \"size\" field, width x height):")
	for p in PRESETS:
		out.append("  %dx%d   %s" % [p[1], p[2], p[0]])
	status.text = ""
	_save_file("forge_model_and_lora_list.txt", "\n".join(out) + "\n")


func _load_preview(seq: int) -> void:
	_preview_token += 1
	var token := _preview_token
	var res: Dictionary = await ForgeApi.request("GET", "/api/gen/preview?seq=%d" % seq, null, true, 20.0)
	if not is_inside_tree() or token != _preview_token or not res.ok:
		return
	var tex := Thumbs.decode_texture(res.bytes)
	if tex:
		preview.texture = tex
		if _idle_art:
			_idle_art.visible = false


# ── Sampler / scheduler ──────────────────────────────────────────────────
## The live lists and each family's default pair from the server. An older
## server without the route: the built-in lists stay.
func _load_sampling() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/sampling", null, false, 15.0)
	if not is_inside_tree() or not res.ok:
		return
	var fams = res.json.get("families", {})
	if typeof(fams) == TYPE_DICTIONARY:
		_family_sampling = fams
	var samplers = res.json.get("samplers", [])
	var schedulers = res.json.get("schedulers", [])
	if typeof(samplers) == TYPE_ARRAY and typeof(schedulers) == TYPE_ARRAY and not samplers.is_empty() and not schedulers.is_empty():
		_fill_sampling(samplers, schedulers)


## Fill both boxes; the names picked now stay picked.
func _fill_sampling(samplers: Array, schedulers: Array) -> void:
	var keep_sampler := _picked_name(sampler_opt)
	var keep_scheduler := _picked_name(scheduler_opt)
	var was := _filling
	_filling = true
	for pair in [[sampler_opt, samplers, keep_sampler], [scheduler_opt, schedulers, keep_scheduler]]:
		var opt: OptionButton = pair[0]
		opt.clear()
		for n in pair[1]:
			opt.add_item(str(n))
		if str(pair[2]) != "":
			_select_name(opt, str(pair[2]))
	_filling = was


## A model change: the pair its family is made for. An unknown family keeps the pick.
func _apply_family_sampling(profile: String) -> void:
	var pair := Profiles.sampling_for(profile, _family_sampling)
	if pair.size() != 2:
		return
	_select_name(sampler_opt, str(pair[0]))
	_select_name(scheduler_opt, str(pair[1]))
	_save_form()


## Select the item with this name. A name the list does not have (a saved one
## from a custom node) is added, so it is never lost.
func _select_name(opt: OptionButton, want: String) -> void:
	if opt == null or want == "":
		return
	for i in opt.item_count:
		if opt.get_item_text(i) == want:
			opt.select(i)
			return
	opt.add_item(want)
	opt.select(opt.item_count - 1)


func _picked_name(opt: OptionButton) -> String:
	if opt == null or opt.selected < 0:
		return ""
	return opt.get_item_text(opt.selected)


## Optional features: Transmute needs the AI writer (Settings ▸ Features).
func apply_features() -> void:
	var w := preload("res://scripts/feature_gate.gd").on("writer")
	if transmute_btn:
		transmute_btn.visible = w
	if undo_btn and not w:
		undo_btn.visible = false
