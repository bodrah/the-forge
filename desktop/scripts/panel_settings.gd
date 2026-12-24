extends Control
## The Vault. Same sections as the website Settings tab.
## Each section loads when it is opened. Users and Storage stay hidden
## until /api/auth/me says this login is the owner.

const Art = preload("res://scripts/forge_art.gd")

const PANES := [
	["display", "Text & display", false],
	["features", "Features", true],
	["keyring", "The Keyring", false],
	["outposts", "The Outposts", false],
	["grimoire", "The Grimoire", false],
	["scrying", "The Scrying Pool", false],
	["prompts", "The Word Forge", false],
	["spawning", "The Spawning Pool", false],
	["people", "Users", true],
	["storage", "Storage", true],
	["engines", "The Engine Room", false],
	["decrees", "Decrees", false],
]
const EngineRoom = preload("res://scripts/vault_engine.gd")
const DisplayPane = preload("res://scripts/vault_display.gd")
const FeaturesPane = preload("res://scripts/vault_features.gd")

var desk: Control
var _rail: Dictionary = {}
var _body: VBoxContainer
var _pane := ""
var _token := 0
var _open := false
var _user_picked := false
var _role_started := false
var _owner := false
var _storage_ok := false
var _filling := false
var _status: Label

var _timer: Timer
var _tick_n := 0
var _jobs_poll := false
var _jobs_busy := false
var _reg_poll := false
var _measure_poll := false
var _storage_poll := false
var _move_announced := -1

var _inst_rows: Array = []
var _inst_features: Dictionary = {}
var _inst_host: VBoxContainer
var _dots: Dictionary = {}
var _dial_host: VBoxContainer
var _dial_codes: VBoxContainer
var _sys_edits: Array = []
var _sys_save: Button
var _sys_locked := true

var _dl_url: LineEdit
# Summon from this PC: a model the user downloaded is moved into the right folder.
var _dl_local: LineEdit
var _dl_local_type: OptionButton
var _dl_local_out: Label
var _dl_local_dialog: FileDialog
var _dl_box: OptionButton
var _dl_all: CheckBox
var _dl_source: OptionButton
var _dl_query: LineEdit
var _dl_family: OptionButton
var _dl_type: OptionButton
var _dl_nsfw: CheckBox
var _dl_log: TextEdit
var _dl_results: VBoxContainer
var _jobs_live: VBoxContainer
var _jobs_done: VBoxContainer
var _dl_speed: Dictionary = {}
var _dl_was_active: Dictionary = {}
var _illust_filter: LineEdit
var _illust_box: VBoxContainer
var _illust_wait := 0
var _ltx_box: VBoxContainer

var _reg_host: VBoxContainer
var _reg_status: Label
var _reg_open := false

var _lu_rows: Array = []
var _lu_running := false
var _lu_family: OptionButton
var _lu_overwrite: CheckBox
var _lu_go: Button
var _lu_status: Label
var _lu_rows_box: VBoxContainer
var _lu_dialog: FileDialog
var _lu_family_id := "auto"
var _lu_replace := false
var _lu_lib: Array = []
var _lu_lib_total := 0
var _lu_lib_open := false
var _lu_lib_query := ""
var _lu_lib_gen := 0
var _lu_lib_host: VBoxContainer
var _lu_lib_box: VBoxContainer
var _lu_lib_q: LineEdit
var _lu_lib_count: Label

var _wf: Dictionary = {}
var _wf_kind := "vision"
var _wf_sel := ""
var _wf_clean_body := ""
var _wf_list: VBoxContainer
var _wf_name: LineEdit
var _wf_body: TextEdit
var _wf_active: OptionButton
var _wf_status: Label
var _wf_dirty: Label

var _pool_items: Array = []
var _pool_sel: Dictionary = {}
var _pool_host: VBoxContainer
var _pool_hint: Label
var _pool_days: SpinBox
var _pool_stats: Label
var _pool_preview: TextureRect
var _pool_preview_name: Label

var _people_feats: Array = []
var _move: Window
var _move_title: Label
var _move_sub: Label
var _move_bar: ProgressBar
var _move_stats: Label
var _move_path: Label
var _move_notes: Label
var _move_cancel: Button
var _move_close: Button
var _browsing := false
var _br_done := false
var _br_pick := ""
var _br_cur := ""
var _sys_lock: Button
var _reg_rows: VBoxContainer
var _reg_busy := false
var _reg_gen := 0
var _move_polling := false
var _wf_kind_btn: OptionButton
var _illust_pick: OptionButton
var _illust_detail: Label
var _illust_gen := 0
var _ltx_pick: OptionButton
var _ltx_detail: Label
var _pool_checks: Dictionary = {}
var _storage_gen := 0
var _move_state: Dictionary = {}
var _move_samples: Array = []
var _move_sample_id := ""
var _move_fails := 0
var _br_win: Window
var _br_crumb: Label
var _br_filter: LineEdit
var _br_count: Label
var _br_list: VBoxContainer
var _br_info: Label
var _br_ok: Button
var _br_new: Button
var _br_up_btn: Button
var _br_rows: Array = []
var _br_parent := ""
var _br_token := 0
var _cm_win: Window
var _cm_text: VBoxContainer
var _cm_del: CheckBox
var _cm_link: CheckBox
var _cm_go: Button
var _cm_done := false
var _cm_yes := false
var _re_drive: RegEx
var _re_path: RegEx


static func self_test() -> String:
	if local_line({"filename": "a.safetensors", "subdir": "loras/anima", "why": "a LoRA"}) != "• a.safetensors → loras/anima/   (a LoRA)":
		return "summon from this PC: plan line wrong"
	if local_line({"filename": "b.gguf", "skip": "it is already in the models folder"}).find("left where it is") < 0:
		return "summon from this PC: skip line wrong"
	var have := {}
	for row in PANES:
		have[str(row[0])] = true
	for need in ["keyring", "outposts", "grimoire", "scrying", "prompts", "spawning", "people", "storage", "decrees"]:
		if not have.has(need):
			return "settings missing %s" % need
	var probe = load("res://scripts/panel_settings.gd").new()
	if not probe._whole_drive("C:\\") or not probe._whole_drive("/"):
		probe.free()
		return "drive root not detected"
	if probe._whole_drive("") or probe._whole_drive("C:\\models"):
		probe.free()
		return "folder treated as a whole drive"
	if not probe._looks_path("D:\\foo") or not probe._looks_path("/models") or probe._looks_path("detailer"):
		probe.free()
		return "pasted path check"
	if probe._size(2048) != "2 KB" or probe._gb(1500000000) != "1.5 GB":
		probe.free()
		return "size format"
	if probe._file_name({"filename": "a.safetensors"}) != "a.safetensors":
		probe.free()
		return "checkpoint name"
	if not probe._lora_file_ok("amber.safetensors") or probe._lora_file_ok("amber.ckpt") or probe._lora_file_ok("amber.pt"):
		probe.free()
		return "lora file type"
	if probe._lu_fmt(8 * 1024 * 1024) != "8.00 MB":
		probe.free()
		return "lora size"
	var link := "https://civitai.red/api/download/models/3154408?fileId=3035266"
	var target: Dictionary = probe._civitai_download_target(link)
	if str(target.get("version_id", "")) != "3154408" or str(target.get("file_id", "")) != "3035266":
		probe.free()
		return "civitai download link ids"
	if str(target.get("resolve_url", "")).find("modelVersionId=3154408") < 0:
		probe.free()
		return "civitai download link version"
	var page := "https://civitai.com/models/123?modelVersionId=456"
	var page_target: Dictionary = probe._civitai_download_target(page)
	if str(page_target.get("resolve_url", "")) != page or str(page_target.get("version_id", "")) != "":
		probe.free()
		return "civitai page link rewritten"
	var civ_files: Array = [
		{"id": 3036948, "name": "SICK_OLLIE_Krea2_BF16.safetensors", "downloadUrl": "https://civitai.com/api/download/models/3154408?fileId=3036948", "sizeKB": 25039292},
		{"id": 3035266, "name": "SICK OLLIE_Krea2_FP8.safetensors", "downloadUrl": "https://civitai.com/api/download/models/3154408?fileId=3035266", "sizeKB": 12521081},
	]
	var picked: Dictionary = probe._civitai_pick_file(civ_files, "3035266")
	if str(picked.get("name", "")) != "SICK OLLIE_Krea2_FP8.safetensors":
		probe.free()
		return "civitai file pick"
	if not probe._civitai_pick_file(civ_files, "999").is_empty():
		probe.free()
		return "civitai file miss"
	var krea := {"name": "Sick Ollie", "version_name": "Krea2", "type": "Checkpoint", "base_model": "Krea 2", "family": "other", "subdir": "checkpoints", "filename": "SICK OLLIE_Krea2_FP8.safetensors"}
	probe._as_krea2_model(krea)
	if str(krea.get("family", "")) != "krea2" or str(krea.get("subdir", "")) != "diffusion_models":
		probe.free()
		return "krea2 model folder"
	var flux := {"name": "Flux.1 Krea dev", "type": "Checkpoint", "family": "fluxkrea2", "subdir": "checkpoints/flux", "filename": "flux1-krea-dev.safetensors"}
	probe._as_krea2_model(flux)
	if str(flux.get("family", "")) != "fluxkrea2" or str(flux.get("subdir", "")) != "checkpoints/flux":
		probe.free()
		return "flux krea was moved"
	var lora := {"name": "detail", "type": "LORA", "family": "krea2", "subdir": "loras", "filename": "detail_krea2.safetensors"}
	probe._as_krea2_model(lora)
	if str(lora.get("subdir", "")) != "loras":
		probe.free()
		return "krea2 lora was moved"
	probe._body = VBoxContainer.new()
	probe._paint_lora_upload()
	if probe._lu_rows_box == null or probe._lu_go == null or probe._lu_family == null:
		probe.free()
		return "lora upload ui"
	probe._lu_add_paths(PackedStringArray(["/tmp/not-a-lora.ckpt"]))
	if probe._lu_rows.size() != 0:
		probe._body.free()
		probe.free()
		return "lora rejected type was queued"
	probe._body.free()
	probe.free()
	return ""


func _ready() -> void:
	var root := HBoxContainer.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_theme_constant_override("separation", 0)
	add_child(root)
	var rail_panel := PanelContainer.new()
	rail_panel.custom_minimum_size = Vector2(210, 0)
	root.add_child(rail_panel)
	var rail_scroll := ScrollContainer.new()
	rail_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	rail_panel.add_child(rail_scroll)
	var rail := VBoxContainer.new()
	rail.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rail.add_theme_constant_override("separation", 4)
	rail_scroll.add_child(rail)
	for row in PANES:
		var button := Button.new()
		button.text = str(row[1])
		button.alignment = HORIZONTAL_ALIGNMENT_LEFT
		button.visible = not bool(row[2])
		var pane_id := str(row[0])
		button.pressed.connect(_on_rail.bind(pane_id))
		rail.add_child(button)
		_rail[pane_id] = button
	var scroll := ScrollContainer.new()
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	root.add_child(scroll)
	_body = VBoxContainer.new()
	_body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_body.add_theme_constant_override("separation", 12)
	scroll.add_child(_body)
	_timer = Timer.new()
	_timer.wait_time = 1.5
	_timer.timeout.connect(_tick)
	add_child(_timer)
	_timer.start()
	_lu_dialog_ready()
	_paint_rail()


func setup(owner: Control) -> void:
	desk = owner
	if _move:
		return
	_move = Window.new()
	_move.title = "Moving files"
	_move.size = Vector2i(560, 320)
	_move.visible = false
	_move.close_requested.connect(_move_close_pressed)
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	margin.add_theme_constant_override("margin_left", 16)
	margin.add_theme_constant_override("margin_right", 16)
	margin.add_theme_constant_override("margin_top", 14)
	margin.add_theme_constant_override("margin_bottom", 14)
	_move.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)
	_move_title = Label.new()
	_move_title.add_theme_font_size_override("font_size", 18)
	_move_title.add_theme_color_override("font_color", Art.SKULL)
	box.add_child(_move_title)
	_move_sub = Label.new()
	_move_sub.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_move_sub)
	_move_bar = ProgressBar.new()
	_move_bar.min_value = 0
	_move_bar.max_value = 100
	_move_bar.show_percentage = false
	box.add_child(_move_bar)
	_move_stats = Label.new()
	_move_stats.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_move_stats)
	_move_path = Label.new()
	_move_path.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_move_path.add_theme_color_override("font_color", Art.MUTED)
	box.add_child(_move_path)
	_move_notes = Label.new()
	_move_notes.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_move_notes)
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_END
	box.add_child(row)
	_move_cancel = Button.new()
	_move_cancel.text = "Cancel the move"
	_mark_danger(_move_cancel)
	_move_cancel.pressed.connect(_cancel_move)
	row.add_child(_move_cancel)
	_move_close = Button.new()
	_move_close.text = "Close"
	_move_close.pressed.connect(_dismiss_move)
	row.add_child(_move_close)
	desk.add_child(_move)


func pane_visible(id: String) -> bool:
	return _rail.has(id) and (_rail[id] as BaseButton).visible


func opened() -> void:
	_open = true
	if not _role_started:
		_role_started = true
		_check_role()
	_show_pane(_saved_pane())
	_peek_move()


func closed() -> void:
	if not _open:
		return
	_open = false
	_token += 1
	_jobs_poll = false
	_reg_poll = false
	_measure_poll = false
	_busy(false)
	_lu_busy()


func _on_rail(id: String) -> void:
	_user_picked = true
	_show_pane(id)


func _saved_pane() -> String:
	var saved := str(ForgeApi.section_pref("settings", "pane", "keyring"))
	if not _rail.has(saved):
		return "keyring"
	if (saved == "people" or saved == "storage" or saved == "features") and not pane_visible(saved):
		return "keyring"
	return saved


func _show_pane(id: String) -> void:
	if not _rail.has(id):
		id = "keyring"
	_pane = id
	_token += 1
	var token := _token
	_jobs_poll = false
	_reg_poll = false
	_measure_poll = false
	_illust_wait = 0
	_reset_body()
	_paint_rail()
	ForgeApi.set_section_pref("settings", "pane", id)
	match id:
		"keyring":
			_load_keyring(token)
		"outposts":
			_load_outposts(token)
		"grimoire":
			_load_grimoire(token)
		"scrying":
			_load_scrying(token)
		"prompts":
			_load_prompts(token)
		"spawning":
			_load_spawning(token)
		"people":
			_load_people(token)
		"storage":
			_load_storage(token)
		"decrees":
			_load_decrees(token)
		"engines":
			_load_engines(token)
		"display":
			_load_display(token)
		"features":
			_load_features(token)
		_:
			_load_keyring(token)
	_lu_busy()


func _check_role() -> void:
	var me: Dictionary = await ForgeApi.request("GET", "/api/auth/me", null, false, 20.0)
	if not is_inside_tree():
		return
	_owner = me.ok and str(me.json.get("role", "")) == "owner"
	if _rail.has("people"):
		(_rail["people"] as BaseButton).visible = _owner
	if _rail.has("features"):
		(_rail["features"] as BaseButton).visible = _owner
	if _owner:
		var st: Dictionary = await ForgeApi.request("GET", "/api/storage/status", null, false, 20.0)
		if not is_inside_tree():
			return
		_storage_ok = st.ok or int(st.status) != 404
		if _rail.has("storage"):
			(_rail["storage"] as BaseButton).visible = _storage_ok
	if _open and not _user_picked:
		var saved := str(ForgeApi.section_pref("settings", "pane", ""))
		if saved == "people" and _owner:
			_show_pane("people")
		elif saved == "storage" and _storage_ok:
			_show_pane("storage")


func _tick() -> void:
	_tick_n += 1
	if _illust_wait > 0 and Time.get_ticks_msec() >= _illust_wait and _pane == "grimoire" and _open:
		_illust_wait = 0
		_fill_illust(_token)
	if _jobs_poll and _open and _tick_n % 2 == 0:
		_refresh_jobs()
	if _reg_poll and _open:
		_poll_reg()
	if _storage_poll:
		_poll_storage()
	if _measure_poll and _open and _pane == "storage" and not _browsing and _tick_n % 2 == 0:
		_load_storage(_token)


func _alive(token: int) -> bool:
	return token == _token and is_inside_tree()


func _busy(on: bool, text := "") -> void:
	if desk and desk.has_method("set_tab_busy"):
		desk.set_tab_busy("settings", on, text)


func _say(text: String, err := false) -> void:
	if is_instance_valid(_status):
		_status.text = text
		_status.add_theme_color_override("font_color", Art.DANGER if err else Art.ACID)
	if desk and desk.has_method("show_notice") and text != "":
		desk.show_notice(text, err)


func _reset_body() -> void:
	_status = null
	if _body == null:
		return
	for child in _body.get_children():
		_body.remove_child(child)
		child.queue_free()


func _rail_box(fill: Color, border: Color) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = fill
	box.border_color = border
	box.set_border_width_all(1)
	box.set_corner_radius_all(6)
	box.content_margin_left = 12
	box.content_margin_right = 10
	box.content_margin_top = 8
	box.content_margin_bottom = 8
	return box


func _paint_rail() -> void:
	var panel := Color("150e26")
	var panel2 := Color("1d1435")
	var line := Color("2e2048")
	var lit := Color("4a2f7a")
	for id in _rail:
		var button: BaseButton = _rail[id]
		var on: bool = str(id) == _pane
		var idle := _rail_box(panel2 if on else panel, lit if on else line)
		var hover := _rail_box(panel2, lit)
		button.add_theme_stylebox_override("normal", idle)
		button.add_theme_stylebox_override("hover", hover)
		button.add_theme_stylebox_override("pressed", _rail_box(Color("2a1c4d"), lit))
		button.add_theme_stylebox_override("focus", hover)
		button.add_theme_stylebox_override("disabled", _rail_box(panel, line))
		var ink: Color = Art.SKULL if on else Art.BONE
		button.add_theme_color_override("font_color", ink)
		button.add_theme_color_override("font_hover_color", Art.SKULL)
		button.add_theme_color_override("font_pressed_color", Art.SKULL)
		button.add_theme_color_override("font_focus_color", Art.SKULL)
		button.add_theme_color_override("font_disabled_color", Art.MUTED)


func _card(title: String, hint: String) -> VBoxContainer:
	var panel := PanelContainer.new()
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_body.add_child(panel)
	var margin := MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 12)
	margin.add_theme_constant_override("margin_right", 12)
	margin.add_theme_constant_override("margin_top", 10)
	margin.add_theme_constant_override("margin_bottom", 10)
	panel.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 6)
	margin.add_child(box)
	var heading := Label.new()
	heading.text = title
	heading.add_theme_font_size_override("font_size", 18)
	heading.add_theme_color_override("font_color", Art.SKULL)
	box.add_child(heading)
	if hint != "":
		box.add_child(_wrap(hint, Art.MUTED))
	return box


func _row(parent: Node) -> HFlowContainer:
	var row := HFlowContainer.new()
	row.add_theme_constant_override("h_separation", 8)
	row.add_theme_constant_override("v_separation", 6)
	row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	parent.add_child(row)
	return row


func _btn(parent: Node, text: String, cb: Callable) -> Button:
	var button := Button.new()
	button.text = text
	button.pressed.connect(cb)
	parent.add_child(button)
	return button


func _mark_danger(button: Button) -> void:
	button.add_theme_color_override("font_color", Art.DANGER)
	button.add_theme_color_override("font_hover_color", Art.DANGER)


func _wrap(text: String, color: Color) -> Label:
	var label := Label.new()
	label.text = text
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.add_theme_color_override("font_color", color)
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return label


func _field(parent: Node, title: String, secret := false, wide := 220) -> LineEdit:
	var wrap := VBoxContainer.new()
	wrap.add_theme_constant_override("separation", 2)
	var caption := Label.new()
	caption.text = title
	caption.add_theme_font_size_override("font_size", 12)
	caption.add_theme_color_override("font_color", Art.MUTED)
	wrap.add_child(caption)
	var edit := LineEdit.new()
	edit.secret = secret
	edit.custom_minimum_size = Vector2(wide, 0)
	wrap.add_child(edit)
	parent.add_child(wrap)
	return edit


func _opt(parent: Node, title: String) -> OptionButton:
	var wrap := VBoxContainer.new()
	wrap.add_theme_constant_override("separation", 2)
	var caption := Label.new()
	caption.text = title
	caption.add_theme_font_size_override("font_size", 12)
	caption.add_theme_color_override("font_color", Art.MUTED)
	wrap.add_child(caption)
	var button := OptionButton.new()
	button.custom_minimum_size = Vector2(160, 0)
	wrap.add_child(button)
	parent.add_child(wrap)
	return button


func _add_opt(button: OptionButton, label: String, meta) -> void:
	button.add_item(label)
	button.set_item_metadata(button.item_count - 1, meta)


func _chosen(button: OptionButton):
	if button == null or button.selected < 0:
		return ""
	return button.get_item_metadata(button.selected)


func _status_line(parent: Node) -> void:
	_status = Label.new()
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_status.add_theme_color_override("font_color", Art.ACID)
	parent.add_child(_status)


func _wipe(node: Node) -> void:
	if node == null:
		return
	for child in node.get_children():
		node.remove_child(child)
		child.queue_free()


func _int(value, fallback := 0) -> int:
	match typeof(value):
		TYPE_INT, TYPE_FLOAT:
			return int(value)
		TYPE_STRING:
			if str(value).is_valid_int():
				return int(str(value))
			if str(value).is_valid_float():
				return int(float(str(value)))
	return fallback


func _float(value) -> float:
	match typeof(value):
		TYPE_INT, TYPE_FLOAT:
			return float(value)
		TYPE_STRING:
			if str(value).is_valid_float():
				return float(str(value))
	return 0.0


func _size(n) -> String:
	var v := _float(n)
	if v >= 1048576.0:
		return "%.1f MB" % (v / 1048576.0)
	if v >= 1024.0:
		return "%d KB" % int(v / 1024.0)
	return "%d B" % int(v)


func _gb(n) -> String:
	if n == null:
		return "?"
	var v := _float(n)
	if v >= 1e12:
		return "%.2f TB" % (v / 1e12)
	if v >= 1e9:
		return "%.1f GB" % (v / 1e9)
	if v >= 1e6:
		return "%d MB" % int(v / 1e6)
	return "%d KB" % int(max(0.0, v / 1000.0))


func _when(ts) -> String:
	var stamp := _int(ts)
	if stamp <= 0:
		return ""
	var dt: Dictionary = Time.get_datetime_dict_from_unix_time(stamp)
	return "%04d-%02d-%02d %02d:%02d" % [dt.year, dt.month, dt.day, dt.hour, dt.minute]


func _ago(ts) -> String:
	var stamp := _int(ts)
	if stamp <= 0:
		return "never"
	var delta: int = max(0, int(Time.get_unix_time_from_system()) - stamp)
	if delta < 60:
		return "just now"
	if delta < 3600:
		return "%d min ago" % int(delta / 60)
	if delta < 86400:
		return "%d h ago" % int(delta / 3600)
	return "%d d ago" % int(delta / 86400)


func _null_if_blank(value) -> Variant:
	var text := str(value)
	if text == "":
		return null
	return text


func _unique_download(filename: String) -> String:
	var folder := OS.get_system_dir(OS.SYSTEM_DIR_DOWNLOADS)
	if folder == "":
		folder = OS.get_environment("HOME").path_join("Downloads")
	var path := folder.path_join(filename)
	if not FileAccess.file_exists(path):
		return path
	var stem := filename.get_basename()
	var ext := filename.get_extension()
	var n := 2
	while n < 1000:
		var candidate := "%s (%d).%s" % [stem, n, ext] if ext != "" else "%s (%d)" % [stem, n]
		path = folder.path_join(candidate)
		if not FileAccess.file_exists(path):
			return path
		n += 1
	return folder.path_join(filename)


# ── Keyring ──────────────────────────────────────────────────────────

func _load_keyring(token: int) -> void:
	_busy(true, "Loading keys…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/downloads/keys")
	if not _alive(token):
		return
	_busy(false)
	var card := _card("Keys to the Kingdom", "Stored on The Forge machine, in data/download_keys.json.")
	var info := _wrap("", Art.MUTED)
	card.add_child(info)
	if res.ok:
		var k: Dictionary = res.json
		var bits: PackedStringArray = []
		if str(k.get("message", "")) != "":
			bits.append(str(k.get("message")))
		bits.append("CivitAI %s (%s)" % [k.get("civitai_hint", "missing"), k.get("civitai_source", "")] if k.get("civitai_set", false) else "CivitAI missing")
		bits.append("HuggingFace %s (%s)" % [k.get("hf_hint", "missing"), k.get("hf_source", "")] if k.get("hf_set", false) else "HuggingFace missing")
		info.text = " · ".join(bits)
	else:
		info.text = res.error
		info.add_theme_color_override("font_color", Art.DANGER)
	var row := _row(card)
	var civ := _field(row, "CivitAI", true, 280)
	var hf := _field(row, "HuggingFace", true, 280)
	if res.ok:
		civ.placeholder_text = "saved — type a new key to replace it" if res.json.get("civitai_set", false) else "Paste a CivitAI key"
		hf.placeholder_text = "saved — type a new token to replace it" if res.json.get("hf_set", false) else "Paste a HuggingFace token"
	var actions := _row(card)
	_btn(actions, "Show CivitAI", _reveal_key.bind(civ, "civ"))
	_btn(actions, "Show HuggingFace", _reveal_key.bind(hf, "hf"))
	_btn(actions, "Seal the keys", _save_keys.bind(civ, hf))
	_status_line(card)


func _reveal_key(edit: LineEdit, which: String) -> void:
	if not is_instance_valid(edit):
		return
	if not edit.secret and edit.text != "":
		edit.secret = true
		edit.text = ""
		return
	if edit.text == "":
		var res: Dictionary = await ForgeApi.request("GET", "/api/settings/keys/reveal")
		if not is_instance_valid(edit):
			return
		if not res.ok:
			_say(res.error, true)
			return
		edit.text = str(res.json.get("civitai", "") if which == "civ" else res.json.get("hf", ""))
	edit.secret = false


func _save_keys(civ: LineEdit, hf: LineEdit) -> void:
	if not is_instance_valid(civ) or not is_instance_valid(hf):
		return
	var body := {}
	if civ.text.strip_edges() != "":
		body["civitai_api_key"] = civ.text.strip_edges()
	if hf.text.strip_edges() != "":
		body["hf_token"] = hf.text.strip_edges()
	if body.is_empty():
		_say("Enter at least one key to save.", true)
		return
	var res: Dictionary = await ForgeApi.request("PUT", "/api/downloads/keys", body)
	if not is_inside_tree():
		return
	if not res.ok:
		_say(res.error, true)
		return
	_say("Keys sealed.")
	_show_pane("keyring")


# ── Outposts ─────────────────────────────────────────────────────────

func _load_outposts(token: int) -> void:
	_busy(true, "Loading boxes…")
	var inst: Dictionary = await ForgeApi.request("GET", "/api/instances")
	var agents: Dictionary = await ForgeApi.request("GET", "/api/agents")
	var codes: Dictionary = await ForgeApi.request("GET", "/api/agents/codes")
	var sys: Dictionary = await ForgeApi.request("GET", "/api/settings/system")
	if not _alive(token):
		return
	_busy(false)
	_inst_features = inst.json.get("features", {}) if inst.ok else {}
	_inst_rows = []
	if inst.ok:
		for row in inst.json.get("instances", []):
			if typeof(row) == TYPE_DICTIONARY and not bool(row.get("agent", false)):
				_inst_rows.append(row)
	var boxes := _card("Render boxes", "Each box is a ComfyUI server. Tick what it may be used for. VRAM is detected, and you can type over it.")
	if not inst.ok:
		boxes.add_child(_wrap(inst.error, Art.DANGER))
	_inst_host = VBoxContainer.new()
	_inst_host.add_theme_constant_override("separation", 8)
	boxes.add_child(_inst_host)
	_paint_instances()
	var actions := _row(boxes)
	_btn(actions, "+ Add box", _add_box)
	_btn(actions, "Save boxes", _save_boxes)
	_btn(actions, "Check health", _check_health)
	_status_line(boxes)
	_paint_dial(boxes, agents, codes)
	_paint_system(sys)


func _paint_instances() -> void:
	if not is_instance_valid(_inst_host):
		return
	_wipe(_inst_host)
	_dots.clear()
	for i in _inst_rows.size():
		_inst_card(_inst_host, _inst_rows[i], i)


func _inst_card(parent: Node, inst: Dictionary, index: int) -> void:
	var card := PanelContainer.new()
	parent.add_child(card)
	var margin := MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 8)
	margin.add_theme_constant_override("margin_right", 8)
	margin.add_theme_constant_override("margin_top", 8)
	margin.add_theme_constant_override("margin_bottom", 8)
	card.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 6)
	margin.add_child(box)
	var top := _row(box)
	var dot := Label.new()
	dot.text = "●"
	dot.add_theme_color_override("font_color", Art.MUTED)
	top.add_child(dot)
	_dots[str(inst.get("id", ""))] = dot
	var name := _field(top, "Name", false, 160)
	name.text = str(inst.get("name", ""))
	name.text_changed.connect(_set_inst_text.bind(index, "name"))
	var url := _field(top, "URL", false, 280)
	url.text = str(inst.get("url", ""))
	url.text_changed.connect(_set_inst_text.bind(index, "url"))
	_btn(top, "Detect", _detect_box.bind(index))
	var mid := _row(box)
	var gpu := _field(mid, "GPU", false, 200)
	gpu.text = str(inst.get("gpu", ""))
	gpu.text_changed.connect(_set_inst_text.bind(index, "gpu"))
	var vram_wrap := VBoxContainer.new()
	var vram_cap := Label.new()
	vram_cap.text = "VRAM GB"
	vram_cap.add_theme_font_size_override("font_size", 12)
	vram_cap.add_theme_color_override("font_color", Art.MUTED)
	vram_wrap.add_child(vram_cap)
	var vram := SpinBox.new()
	vram.min_value = 0
	vram.max_value = 1024
	vram.step = 0.1
	vram.value = _float(inst.get("vram_gb", 0))
	vram.value_changed.connect(_set_inst_num.bind(index, "vram_gb"))
	vram_wrap.add_child(vram)
	mid.add_child(vram_wrap)
	var arch := _opt(mid, "Arch")
	_filling = true
	for choice in [["—", ""], ["cuda", "cuda"], ["rocm", "rocm"], ["cpu", "cpu"]]:
		_add_opt(arch, str(choice[0]), str(choice[1]))
	for n in arch.item_count:
		if str(arch.get_item_metadata(n)) == str(inst.get("arch", "")):
			arch.select(n)
	_filling = false
	arch.item_selected.connect(_set_inst_arch.bind(index, arch))
	var key := _field(mid, "API key", true, 140)
	key.text = str(inst.get("api_key", ""))
	key.placeholder_text = "none"
	key.text_changed.connect(_set_inst_text.bind(index, "api_key"))
	var out := _field(mid, "Gallery path", false, 220)
	out.text = str(inst.get("output_path", ""))
	out.placeholder_text = "blank = local outputs"
	out.text_changed.connect(_set_inst_text.bind(index, "output_path"))
	var enabled := CheckBox.new()
	enabled.text = "enabled"
	enabled.button_pressed = bool(inst.get("enabled", true))
	enabled.toggled.connect(_set_inst_bool.bind(index, "enabled"))
	mid.add_child(enabled)
	var remove := _btn(mid, "Remove", _remove_box.bind(index))
	_mark_danger(remove)
	var feats := _row(box)
	var have: Array = inst.get("features", []) if typeof(inst.get("features", [])) == TYPE_ARRAY else []
	for feat_key in _inst_features.keys():
		var chk := CheckBox.new()
		chk.text = str(feat_key)
		chk.tooltip_text = str(_inst_features[feat_key])
		chk.button_pressed = have.has(feat_key)
		chk.toggled.connect(_set_feat.bind(index, str(feat_key)))
		feats.add_child(chk)


func _set_inst_text(text: String, index: int, field: String) -> void:
	if index < 0 or index >= _inst_rows.size():
		return
	_inst_rows[index][field] = text


func _set_inst_num(value: float, index: int, field: String) -> void:
	if index < 0 or index >= _inst_rows.size():
		return
	_inst_rows[index][field] = value


func _set_inst_bool(on: bool, index: int, field: String) -> void:
	if index < 0 or index >= _inst_rows.size():
		return
	_inst_rows[index][field] = on


func _set_inst_arch(index_selected: int, row_index: int, arch: OptionButton) -> void:
	if _filling or row_index < 0 or row_index >= _inst_rows.size():
		return
	_inst_rows[row_index]["arch"] = str(_chosen(arch))


func _set_feat(on: bool, index: int, feat: String) -> void:
	if index < 0 or index >= _inst_rows.size():
		return
	var have: Array = _inst_rows[index].get("features", [])
	if typeof(have) != TYPE_ARRAY:
		have = []
	have = have.duplicate()
	if on:
		if not have.has(feat):
			have.append(feat)
	else:
		have.erase(feat)
	_inst_rows[index]["features"] = have


func _add_box() -> void:
	var feats: Array = []
	for key in _inst_features.keys():
		feats.append(str(key))
	_inst_rows.append({
		"id": "box-%d" % (_inst_rows.size() + 1),
		"name": "New box",
		"url": "",
		"gpu": "",
		"vram_gb": 0,
		"arch": "",
		"api_key": "",
		"output_path": "",
		"features": feats,
		"enabled": true,
	})
	_paint_instances()


func _remove_box(index: int) -> void:
	if _inst_rows.size() <= 1:
		_say("You need at least one box.", true)
		return
	if index < 0 or index >= _inst_rows.size():
		return
	var name := str(_inst_rows[index].get("name", "this box"))
	if desk and not await desk.confirm("Remove box?", "Forget \"%s\"? Nothing on that machine is touched." % name, "Remove it", "Keep it"):
		return
	if index < 0 or index >= _inst_rows.size():
		return
	_inst_rows.remove_at(index)
	_paint_instances()


func _detect_box(index: int) -> void:
	if index < 0 or index >= _inst_rows.size():
		return
	var row: Dictionary = _inst_rows[index]
	_say("Asking the box what GPU it has…")
	var res: Dictionary = await ForgeApi.request("POST", "/api/instances/detect", {
		"url": str(row.get("url", "")),
		"api_key": str(row.get("api_key", "")),
	}, false, 45.0)
	if not is_inside_tree() or _pane != "outposts":
		return
	if not res.ok:
		_say(res.error, true)
		return
	if not bool(res.json.get("ok", false)):
		var tried := 0
		if typeof(res.json.get("tried")) == TYPE_ARRAY:
			tried = (res.json["tried"] as Array).size()
		_say("Nothing answered at %s. Tried %d address(es)." % [row.get("url", ""), tried], true)
		return
	if str(res.json.get("url", "")) != "":
		row["url"] = res.json.get("url")
	row["gpu"] = res.json.get("gpu", "")
	row["vram_gb"] = res.json.get("vram_gb", 0)
	row["arch"] = res.json.get("arch", "")
	_say("%s — %s, %s GB. Edit the number if it over-reports." % [row.get("url", ""), row.get("gpu", ""), row.get("vram_gb", "")])
	_paint_instances()


func _save_boxes() -> void:
	_say("Saving boxes…")
	var res: Dictionary = await ForgeApi.request("PUT", "/api/instances", {"instances": _inst_rows})
	if not is_inside_tree() or _pane != "outposts":
		return
	if not res.ok:
		_say(res.error, true)
		return
	if typeof(res.json.get("instances")) == TYPE_ARRAY:
		_inst_rows = []
		for row in res.json["instances"]:
			if typeof(row) == TYPE_DICTIONARY and not bool(row.get("agent", false)):
				_inst_rows.append(row)
		_paint_instances()
	_say("Boxes saved.")


func _check_health() -> void:
	_say("Pinging boxes…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/instances/status")
	if not is_inside_tree():
		return
	if not res.ok:
		_say(res.error, true)
		return
	var up: Dictionary = res.json.get("up", {}) if typeof(res.json.get("up")) == TYPE_DICTIONARY else {}
	for id in _dots.keys():
		var dot: Label = _dots[id]
		if not is_instance_valid(dot):
			continue
		var on := bool(up.get(id, false))
		dot.add_theme_color_override("font_color", Art.ACID if on else Art.DANGER)
	_say("Health updated.")


func _paint_dial(parent: Node, agents: Dictionary, codes: Dictionary) -> void:
	var card := _card("Dial-in boxes", "A box that calls The Forge. It needs no open port. Give it a pairing code once and it shows up while it is connected.")
	_dial_host = VBoxContainer.new()
	_dial_host.add_theme_constant_override("separation", 6)
	card.add_child(_dial_host)
	_dial_codes = VBoxContainer.new()
	_dial_codes.add_theme_constant_override("separation", 6)
	card.add_child(_dial_codes)
	_fill_dial(agents, codes)
	var row := _row(card)
	var note := _field(row, "What is this code for?", false, 240)
	note.placeholder_text = "e.g. a 4090"
	_btn(row, "Forge a pairing code", _forge_code.bind(note))
	_btn(row, "Download the agent", _download_agent)
	card.add_child(_wrap("Copy forge_agent.py onto the box. Install requests and websocket-client. Forge a pairing code, run the command it shows, then: python forge_agent.py run. The address in the command is this app's server. A box on the internet needs a public https address.", Art.MUTED))


func _fill_dial(agents: Dictionary, codes: Dictionary) -> void:
	if not is_instance_valid(_dial_host):
		return
	_wipe(_dial_host)
	_wipe(_dial_codes)
	var rows: Array = agents.json.get("agents", []) if agents.ok and typeof(agents.json.get("agents")) == TYPE_ARRAY else []
	if not agents.ok:
		_dial_host.add_child(_wrap(agents.error, Art.DANGER))
	elif rows.is_empty():
		_dial_host.add_child(_wrap("No box has dialled in yet. Forge a pairing code below.", Art.MUTED))
	else:
		for agent in rows:
			if typeof(agent) != TYPE_DICTIONARY:
				continue
			_dial_card(_dial_host, agent)
	var live: Array = codes.json.get("codes", []) if codes.ok and typeof(codes.json.get("codes")) == TYPE_ARRAY else []
	if not live.is_empty():
		_dial_codes.add_child(_wrap("Codes waiting to be used. Each works once.", Art.MUTED))
	for code in live:
		if typeof(code) == TYPE_DICTIONARY:
			_code_card(_dial_codes, code)


func _dial_card(parent: Node, agent: Dictionary) -> void:
	var id := str(agent.get("id", ""))
	var on := bool(agent.get("connected", false))
	var card := PanelContainer.new()
	parent.add_child(card)
	var box := VBoxContainer.new()
	card.add_child(box)
	var title := "%s   %s" % [agent.get("name", id), "connected" if on else "last seen %s" % _ago(agent.get("last_seen"))]
	box.add_child(_wrap(title, Art.BONE))
	var gpu := str(agent.get("gpu", ""))
	if _float(agent.get("vram_gb", 0)) > 0:
		gpu += " · %s GB" % str(agent.get("vram_gb"))
	if str(agent.get("os", "")) != "":
		gpu += " · " + ("Linux/macOS" if str(agent.get("os")) == "posix" else "Windows")
	if gpu != "":
		box.add_child(_wrap(gpu, Art.MUTED))
	if on and str(agent.get("models_root", "")) == "":
		box.add_child(_wrap("No models folder is set. This box can render, but the Vault cannot send it models. On the box: python forge_agent.py pair --models /path/to/ComfyUI/models", Art.DANGER))
	elif on:
		var missing: bool = not bool(agent.get("models_root_exists", true))
		var line := "models → %s" % agent.get("models_root")
		if missing:
			line += " (folder is missing)"
		if _float(agent.get("free_gb", 0)) > 0:
			line += " · %s GB free" % str(agent.get("free_gb"))
		box.add_child(_wrap(line, Art.DANGER if missing else Art.MUTED))
	var row := _row(box)
	var allow := CheckBox.new()
	allow.text = "may render"
	allow.button_pressed = bool(agent.get("enabled", true))
	allow.toggled.connect(_dial_enable.bind(id))
	row.add_child(allow)
	var forget := _btn(row, "Un-pair", _dial_forget.bind(id, str(agent.get("name", id))))
	_mark_danger(forget)


func _code_card(parent: Node, code: Dictionary) -> void:
	var text := str(code.get("code", ""))
	var mins := int(max(0.0, (_float(code.get("expires")) - Time.get_unix_time_from_system()) / 60.0))
	var life := "%d h left" % int(round(mins / 60.0)) if mins > 90 else "%d min left" % mins
	var cmd := "python forge_agent.py pair --server %s --code %s --name my-box" % [ForgeApi.base_url, text]
	var row := _row(parent)
	row.add_child(_wrap("%s   %s   %s" % [text, code.get("note", ""), life], Art.BONE))
	_btn(row, "Copy command", _copy.bind(cmd))
	var drop := _btn(row, "Drop", _drop_code.bind(text))
	_mark_danger(drop)
	parent.add_child(_wrap(cmd, Art.MUTED))


func _copy(text: String) -> void:
	DisplayServer.clipboard_set(text)
	_say("Copied.")


func _forge_code(note: LineEdit) -> void:
	var text := note.text.strip_edges() if is_instance_valid(note) else ""
	var res: Dictionary = await ForgeApi.request("POST", "/api/agents/codes", {"note": text, "hours": 24})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(res.error, true)
		return
	if is_instance_valid(note):
		note.text = ""
	_say("Pairing code forged. Good for 24 hours.")
	_reload_dial()


func _drop_code(code: String) -> void:
	var res: Dictionary = await ForgeApi.request("DELETE", "/api/agents/codes/%s" % code.uri_encode())
	if not res.ok:
		_say(res.error, true)
		return
	_reload_dial()


func _dial_enable(on: bool, id: String) -> void:
	var res: Dictionary = await ForgeApi.request("PATCH", "/api/agents/%s" % id.uri_encode(), {"enabled": on})
	if not res.ok:
		_say(res.error, true)
		return
	_reload_dial()


func _dial_forget(id: String, name: String) -> void:
	if desk and not await desk.confirm("Un-pair this box?", "Un-pair \"%s\"? It will need a new code." % name, "Un-pair", "Keep it"):
		return
	var res: Dictionary = await ForgeApi.request("DELETE", "/api/agents/%s" % id.uri_encode())
	if not res.ok:
		_say(res.error, true)
		return
	_say("Box un-paired.")
	_reload_dial()


func _reload_dial() -> void:
	var agents: Dictionary = await ForgeApi.request("GET", "/api/agents")
	var codes: Dictionary = await ForgeApi.request("GET", "/api/agents/codes")
	if not is_inside_tree() or _pane != "outposts":
		return
	_fill_dial(agents, codes)


func _download_agent() -> void:
	_say("Downloading the agent…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/agent/app", null, true, 60.0)
	if not res.ok:
		_say(str(res.error), true)
		return
	var dest := _unique_download("forge_agent.py")
	var file := FileAccess.open(dest, FileAccess.WRITE)
	if file == null:
		_say("Could not save the agent.", true)
		return
	file.store_buffer(res.bytes)
	file.close()
	_say("Saved %s" % dest)


func _paint_system(sys: Dictionary) -> void:
	var card := _card("The Foundry Paths", "Where The Forge keeps its machinery. Unseal, edit, save, then restart The Forge. A backup of config.yaml is kept on every save.")
	var row := _row(card)
	_sys_lock = _btn(row, "Sealed — click to edit", _toggle_sys_lock)
	_sys_locked = true
	_sys_edits.clear()
	var fields := VBoxContainer.new()
	fields.add_theme_constant_override("separation", 6)
	card.add_child(fields)
	if not sys.ok:
		fields.add_child(_wrap(sys.error, Art.DANGER))
	else:
		for field in sys.json.get("fields", []):
			if typeof(field) != TYPE_DICTIONARY or field.has("choices"):      # those have their own list in Decrees
				continue
			var edit := _field(fields, str(field.get("label", field.get("key", ""))), false, 520)
			edit.text = str(field.get("value", ""))
			edit.tooltip_text = str(field.get("hint", ""))
			edit.editable = false
			_sys_edits.append({"key": str(field.get("key", "")), "edit": edit})
	var save_row := _row(card)
	_sys_save = _btn(save_row, "Etch into config", _save_system)
	_sys_save.disabled = true
	var info_btn := CheckButton.new()
	info_btn.text = "Where everything lives"
	card.add_child(info_btn)
	var info := VBoxContainer.new()
	info.visible = false
	card.add_child(info)
	info_btn.toggled.connect(func(on: bool): info.visible = on)
	if sys.ok:
		for pair in sys.json.get("info", []):
			if typeof(pair) == TYPE_ARRAY and pair.size() >= 2:
				info.add_child(_wrap("%s: %s" % [pair[0], pair[1]], Art.BONE))


func _toggle_sys_lock() -> void:
	if _sys_locked:
		if desk and not await desk.confirm(
			"Break the seal?",
			"Only change these paths if you know what they do. A wrong path can break generation, downloads, or The Forge. Nothing applies until The Forge is restarted.",
			"Break the seal",
			"Leave it sealed"
		):
			return
		_sys_locked = false
	else:
		_sys_locked = true
	_apply_sys_lock(_sys_lock)


func _apply_sys_lock(lock: Button) -> void:
	for row in _sys_edits:
		var edit: LineEdit = row.edit
		if is_instance_valid(edit):
			edit.editable = not _sys_locked
	if is_instance_valid(_sys_save):
		_sys_save.disabled = _sys_locked
	if is_instance_valid(lock):
		lock.text = "Sealed — click to edit" if _sys_locked else "Unsealed — click to seal"


func _save_system() -> void:
	var values := {}
	for row in _sys_edits:
		var edit: LineEdit = row.edit
		if is_instance_valid(edit):
			values[str(row.key)] = edit.text
	var res: Dictionary = await ForgeApi.request("PUT", "/api/settings/system", {"values": values})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(res.error, true)
		return
	var changed: Array = res.json.get("changed", []) if typeof(res.json.get("changed")) == TYPE_ARRAY else []
	_say("Etched %d change(s). Restart The Forge to apply." % changed.size() if changed.size() else "No changes to etch.")


func _arr(value) -> Array:
	if typeof(value) == TYPE_ARRAY:
		return value
	return []


func _dict(value) -> Dictionary:
	if typeof(value) == TYPE_DICTIONARY:
		return value
	return {}


func _file_name(item) -> String:
	if typeof(item) == TYPE_DICTIONARY:
		for key in ["filename", "name", "file", "path"]:
			var text := str(item.get(key, ""))
			if text != "":
				return text
		return ""
	return str(item)


func _ensure_re() -> void:
	if _re_path == null:
		_re_path = RegEx.new()
		_re_path.compile("^[A-Za-z]:")
	if _re_drive == null:
		_re_drive = RegEx.new()
		_re_drive.compile("^[A-Za-z]:[/\\\\]?$")


func _looks_path(value: String) -> bool:
	var text := value.strip_edges()
	if text.begins_with("\\\\") or text.begins_with("/"):
		return true
	_ensure_re()
	return _re_path.search(text) != null


func _whole_drive(path: String) -> bool:
	if path == "/":
		return true
	_ensure_re()
	return _re_drive.search(path) != null


func _open_url(url: String) -> void:
	if url != "":
		OS.shell_open(url)


func _hms(ts) -> String:
	var stamp := _int(ts)
	if stamp <= 0:
		return "--:--:--"
	var dt: Dictionary = Time.get_datetime_dict_from_unix_time(stamp)
	return "%02d:%02d:%02d" % [int(dt.hour), int(dt.minute), int(dt.second)]


func _pad(text: String, width: int) -> String:
	var out := text
	while out.length() < width:
		out += " "
	return out


func _work(bytes_n: float, files_n: float) -> float:
	return bytes_n / 1e8 + files_n * 0.015


func _eta_text(seconds) -> String:
	if seconds == null:
		return ""
	var n := _float(seconds)
	if n < 60.0:
		return "less than a minute left"
	if n < 3600.0:
		return "about %d min left" % int(round(n / 60.0))
	return "about %.1f h left" % (n / 3600.0)


func _kb_size(kb) -> String:
	if _float(kb) <= 0.0:
		return "?"
	return _size(_float(kb) * 1024.0)


func _model_ext(path: String) -> bool:
	var ext := path.get_extension().to_lower()
	return ext == "safetensors" or ext == "gguf" or ext == "ckpt" or ext == "pt" or ext == "bin" or ext == "pth"


func _video_name(filename: String) -> bool:
	var ext := filename.get_extension().to_lower()
	return ext == "mp4" or ext == "webm" or ext == "mkv" or ext == "mov"


# ── Storage move ─────────────────────────────────────────────────────

func _peek_move() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/storage/status", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	var state := _dict(res.json)
	if bool(state.get("show", false)) or bool(state.get("active", false)):
		_storage_poll = true
		_apply_move(state)


func _poll_storage() -> void:
	if _move_polling:
		return
	_move_polling = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/storage/status", null, false, 20.0)
	_move_polling = false
	if not is_inside_tree():
		return
	if not res.ok:
		_move_fails += 1
		if _move_fails > 2 and is_instance_valid(_move) and _move.visible and is_instance_valid(_move_sub):
			_move_sub.text = "Waiting for The Forge to answer…"
		if int(res.status) == 401:
			_storage_poll = false
		return
	_move_fails = 0
	_apply_move(_dict(res.json))


func _move_progress(state: Dictionary) -> Dictionary:
	var pct := _float(state.get("percent", 0))
	var eta = state.get("eta_s", null)
	if bool(state.get("active", false)) and str(state.get("phase", "")) == "copying":
		var total := maxf(1e-9, _work(_float(state.get("bytes_total")), _float(state.get("files_total"))))
		var done := _work(_float(state.get("bytes_done")), _float(state.get("files_done")))
		pct = maxf(pct, 3.0 + 87.0 * minf(1.0, done / total))
		var now := Time.get_unix_time_from_system()
		var job := str(state.get("id", ""))
		if job != _move_sample_id:
			_move_sample_id = job
			_move_samples = []
		_move_samples.append([now, done])
		while _move_samples.size() > 2 and now - float(_move_samples[0][0]) > 15.0:
			_move_samples.pop_front()
		var dt := now - float(_move_samples[0][0])
		var rate := 0.0
		if dt > 2.0:
			rate = (done - float(_move_samples[0][1])) / dt
		if rate > 0.000001:
			eta = int(round(maxf(0.0, (total - done) / rate)))
		else:
			eta = null
	return {"pct": pct, "eta": eta}


func _apply_move(state: Dictionary) -> void:
	_move_state = state
	var showing := bool(state.get("show", false))
	var was := is_instance_valid(_move) and _move.visible
	if not showing:
		if was and is_instance_valid(_move):
			_move.hide()
			if _open and _pane == "storage":
				_load_storage(_token)
		_storage_poll = bool(state.get("active", false))
		return
	_storage_poll = true
	if not is_instance_valid(_move):
		return
	var active := bool(state.get("active", false))
	var finished := not active
	var title := "Moving files…"
	if finished:
		if str(state.get("phase", "")) == "done":
			title = "All done"
		elif bool(state.get("cancelled", false)):
			title = "Move cancelled"
		else:
			title = "The move stopped"
	elif str(state.get("label", "")) != "":
		title = "Moving: " + str(state.get("label", ""))
	_move_title.text = title
	if finished:
		_move_sub.text = str(state.get("message", ""))
	else:
		_move_sub.text = str(state.get("title", state.get("message", "")))
	var prog := _move_progress(state)
	var pct := _float(prog.get("pct", 0))
	_move_bar.value = clampf(pct, 0.0, 100.0)
	var bits: PackedStringArray = []
	bits.append("%d%%" % int(round(pct)))
	if _float(state.get("bytes_total")) > 0.0:
		bits.append("%s of %s" % [_gb(state.get("bytes_done", 0)), _gb(state.get("bytes_total"))])
	if _int(state.get("files_total")) > 0:
		bits.append("%d / %d files" % [_int(state.get("files_done")), _int(state.get("files_total"))])
	if active and _float(state.get("speed_bps")) > 100000.0:
		bits.append("%d MB/s" % int(_float(state.get("speed_bps")) / 1000000.0))
	if active and prog.get("eta") != null:
		bits.append(_eta_text(prog.get("eta")))
	elif active and str(state.get("phase", "")) == "copying":
		bits.append("working out the time left…")
	_move_stats.text = "  ·  ".join(bits)
	var lines: PackedStringArray = []
	if str(state.get("src", "")) != "":
		lines.append("From  " + str(state.get("src", "")))
	if str(state.get("dst", "")) != "":
		lines.append("To  " + str(state.get("dst", "")))
	if active and str(state.get("current", "")) != "":
		lines.append(str(state.get("current", "")))
	if bool(state.get("failed", false)) and str(state.get("error", "")) != "":
		lines.append(str(state.get("error", "")))
	_move_path.text = "\n".join(lines)
	var notes := _arr(state.get("notes", []))
	if finished and not notes.is_empty():
		var note_lines: PackedStringArray = []
		for note in notes:
			note_lines.append(str(note))
		_move_notes.text = "\n".join(note_lines)
	elif active:
		_move_notes.text = "The Forge is paused while files move. You can leave this window up."
	else:
		_move_notes.text = ""
	var owner := bool(state.get("owner", _owner))
	var can_cancel := true
	if state.has("can_cancel"):
		can_cancel = bool(state.get("can_cancel"))
	_move_cancel.visible = owner and active and can_cancel
	_move_close.visible = owner and finished
	if not _move.visible:
		_move.popup_centered()
	if not _open:
		var pct_i := int(round(pct))
		if finished and _move_announced != 10000:
			_move_announced = 10000
			if desk:
				desk.show_notice(title)
		elif not finished and int(abs(pct_i - _move_announced)) >= 5:
			_move_announced = pct_i
			if desk:
				desk.show_notice("Moving files… %d%%" % pct_i)


func _cancel_move() -> void:
	if desk and not await desk.confirm(
		"Cancel the move?",
		"Nothing is changed. The old place stays as it is.",
		"Cancel the move",
		"Keep going"
	):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/storage/cancel", {})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)


func _dismiss_move() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/storage/dismiss", {})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	if is_instance_valid(_move):
		_move.hide()
	_storage_poll = false
	_move_announced = -1
	_move_state = {}
	if _open and _pane == "storage":
		_load_storage(_token)


func _move_close_pressed() -> void:
	if bool(_move_state.get("active", false)):
		return
	if bool(_move_state.get("show", false)):
		_dismiss_move()
		return
	if is_instance_valid(_move):
		_move.hide()


func _start_move(key: String, dest: String, delete_old: bool, leave_link: bool) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/storage/start", {
		"target": key,
		"dest": dest,
		"delete_old": delete_old,
		"leave_link": leave_link,
	})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_storage_poll = true
	_move_announced = -1
	_poll_storage()


func _how_move(pf: Dictionary) -> String:
	if bool(pf.get("nested", false)):
		return "Instant: moved into the new folder, nothing is copied."
	if bool(pf.get("merge", false)):
		return "Added to what is already there (nothing is overwritten), then every file is checked."
	if bool(pf.get("same_volume", false)):
		return "Same drive: instant, nothing is copied."
	return "Copy, then check every file."


func _ensure_move_ask() -> void:
	if _cm_win:
		return
	_cm_win = Window.new()
	_cm_win.title = "Move files?"
	_cm_win.size = Vector2i(560, 460)
	_cm_win.visible = false
	_cm_win.close_requested.connect(_cm_no)
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	margin.add_theme_constant_override("margin_left", 16)
	margin.add_theme_constant_override("margin_right", 16)
	margin.add_theme_constant_override("margin_top", 14)
	margin.add_theme_constant_override("margin_bottom", 14)
	_cm_win.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)
	_cm_text = VBoxContainer.new()
	_cm_text.add_theme_constant_override("separation", 4)
	box.add_child(_cm_text)
	_cm_del = CheckBox.new()
	_cm_del.text = "Delete the old copy once everything is checked"
	box.add_child(_cm_del)
	_cm_link = CheckBox.new()
	_cm_link.text = "Leave a link at the old place, so old paths keep working"
	box.add_child(_cm_link)
	box.add_child(_wrap("Nothing is deleted until the new copy has been checked. If anything goes wrong the old place stays as it is.", Art.MUTED))
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_END
	box.add_child(row)
	var back := Button.new()
	back.text = "Cancel"
	back.pressed.connect(_cm_no)
	row.add_child(back)
	_cm_go = Button.new()
	_cm_go.text = "Start moving"
	_cm_go.pressed.connect(_cm_yes_fn)
	row.add_child(_cm_go)
	var host: Node = desk if desk else self
	host.add_child(_cm_win)


func _cm_yes_fn() -> void:
	_cm_yes = true
	_cm_done = true


func _cm_no() -> void:
	_cm_yes = false
	_cm_done = true


func _ask_move(label: String, pf: Dictionary) -> void:
	_ensure_move_ask()
	_wipe(_cm_text)
	_cm_win.title = "Move %s?" % label.to_lower()
	_cm_text.add_child(_wrap("From  " + str(pf.get("src", "")), Art.BONE))
	_cm_text.add_child(_wrap("To  " + str(pf.get("dst", "")), Art.BONE))
	var size_line := "%s  ·  %d files" % [_gb(pf.get("bytes", 0)), _int(pf.get("files"))]
	_cm_text.add_child(_wrap("Size  " + size_line, Art.BONE))
	if pf.get("free", null) != null:
		_cm_text.add_child(_wrap("Room there  %s free" % _gb(pf.get("free")), Art.BONE))
	_cm_text.add_child(_wrap("How  " + _how_move(pf), Art.BONE))
	for err in _arr(pf.get("errors", [])):
		_cm_text.add_child(_wrap(str(err), Art.DANGER))
	for warning in _arr(pf.get("warnings", [])):
		_cm_text.add_child(_wrap(str(warning), Art.WARN))
	var nested := bool(pf.get("nested", false))
	_cm_del.visible = not nested
	_cm_link.visible = not nested
	_cm_del.button_pressed = true
	_cm_link.button_pressed = bool(pf.get("default_link", false))
	_cm_go.disabled = not bool(pf.get("ok", false))
	_cm_done = false
	_cm_yes = false
	_cm_win.popup_centered()
	while not _cm_done:
		await get_tree().process_frame
		if not is_inside_tree():
			_cm_yes = false
			return
	_cm_win.hide()


func _ensure_browse() -> void:
	if _br_win:
		return
	_br_win = Window.new()
	_br_win.title = "Pick a folder"
	_br_win.size = Vector2i(640, 560)
	_br_win.visible = false
	_br_win.close_requested.connect(_br_cancel)
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	margin.add_theme_constant_override("margin_left", 14)
	margin.add_theme_constant_override("margin_right", 14)
	margin.add_theme_constant_override("margin_top", 12)
	margin.add_theme_constant_override("margin_bottom", 12)
	_br_win.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)
	var crumb := HBoxContainer.new()
	box.add_child(crumb)
	var drives := Button.new()
	drives.text = "Drives"
	drives.pressed.connect(_br_drives)
	crumb.add_child(drives)
	_br_up_btn = Button.new()
	_br_up_btn.text = "Up"
	_br_up_btn.pressed.connect(_br_up)
	crumb.add_child(_br_up_btn)
	_br_crumb = Label.new()
	_br_crumb.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_br_crumb.clip_text = true
	crumb.add_child(_br_crumb)
	_br_filter = LineEdit.new()
	_br_filter.placeholder_text = "Filter this list, or paste a full path and press Enter"
	_br_filter.text_changed.connect(_br_render_typed)
	_br_filter.text_submitted.connect(_br_submit)
	box.add_child(_br_filter)
	_br_count = Label.new()
	_br_count.add_theme_color_override("font_color", Art.MUTED)
	box.add_child(_br_count)
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	box.add_child(scroll)
	_br_list = VBoxContainer.new()
	_br_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(_br_list)
	_br_info = Label.new()
	_br_info.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_br_info)
	var foot := HBoxContainer.new()
	box.add_child(foot)
	_br_new = Button.new()
	_br_new.text = "New folder"
	_br_new.pressed.connect(_br_mkdir)
	foot.add_child(_br_new)
	var spacer := Control.new()
	spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	foot.add_child(spacer)
	var cancel := Button.new()
	cancel.text = "Cancel"
	cancel.pressed.connect(_br_cancel)
	foot.add_child(cancel)
	_br_ok = Button.new()
	_br_ok.text = "Use this folder"
	_br_ok.pressed.connect(_br_use)
	foot.add_child(_br_ok)
	var host: Node = desk if desk else self
	host.add_child(_br_win)


func _pick_folder(start: String, title: String) -> String:
	_ensure_browse()
	_br_win.title = title
	_br_done = false
	_br_pick = ""
	_br_cur = ""
	_br_rows = []
	_browsing = true
	_br_win.popup_centered()
	_br_go(start)
	while not _br_done:
		await get_tree().process_frame
		if not is_inside_tree():
			return ""
	_br_win.hide()
	return _br_pick


func _br_cancel() -> void:
	_br_pick = ""
	_br_done = true


func _br_use() -> void:
	if _br_cur == "" or _whole_drive(_br_cur):
		return
	_br_pick = _br_cur
	_br_done = true


func _br_drives() -> void:
	_br_go("")


func _br_up() -> void:
	_br_go(_br_parent)


func _br_go(path: String) -> void:
	_br_token += 1
	var token := _br_token
	var res: Dictionary = await ForgeApi.request("GET", "/api/storage/browse?path=" + path.uri_encode(), null, false, 30.0)
	if token != _br_token or not is_instance_valid(_br_win):
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	var data := _dict(res.json)
	_br_cur = str(data.get("path", ""))
	_br_parent = str(data.get("parent", ""))
	_br_rows = []
	if _br_cur == "":
		for drive in _arr(data.get("drives", [])):
			if typeof(drive) != TYPE_DICTIONARY:
				continue
			var kind := str(drive.get("kind", ""))
			var meta := ""
			if kind == "network":
				meta = "network"
			elif drive.get("free", null) != null:
				meta = "%s free of %s" % [_gb(drive.get("free")), _gb(drive.get("total"))]
			if kind == "removable":
				meta = (meta + "  ·  removable").strip_edges()
			_br_rows.append({
				"name": str(drive.get("name", drive.get("path", ""))),
				"path": str(drive.get("path", "")),
				"meta": meta,
			})
		_br_info.text = "Pick a drive, then a folder on it."
		_br_ok.disabled = true
		_br_new.disabled = true
		_br_crumb.text = "This PC"
	else:
		for folder in _arr(data.get("folders", [])):
			if typeof(folder) != TYPE_DICTIONARY:
				continue
			var name := str(folder.get("name", ""))
			if bool(folder.get("link", false)):
				name = "link  " + name
			_br_rows.append({"name": name, "path": str(folder.get("path", "")), "meta": ""})
		var whole := _whole_drive(_br_cur)
		if whole:
			_br_info.text = "This is the whole drive. Open a folder, or make one, then use that."
		else:
			var room := ""
			if data.get("free", null) != null:
				room = "   ·   %s free on this drive" % _gb(data.get("free"))
			_br_info.text = "Selected: %s%s" % [_br_cur, room]
		_br_ok.disabled = whole
		_br_new.disabled = false
		_br_crumb.text = _br_cur
	_br_up_btn.disabled = _br_cur == ""
	if _br_filter.text == "":
		_br_render()
	else:
		_br_filter.text = ""
	_br_filter.grab_focus.call_deferred()


func _br_shown() -> Array:
	var query := ""
	if is_instance_valid(_br_filter):
		query = _br_filter.text.strip_edges()
	if query == "" or _looks_path(query):
		return _br_rows
	var low := query.to_lower()
	var out: Array = []
	for row in _br_rows:
		if str(row.get("name", "")).to_lower().contains(low):
			out.append(row)
	return out


func _br_render_typed(_text: String) -> void:
	_br_render()


func _br_render() -> void:
	if not is_instance_valid(_br_list):
		return
	_wipe(_br_list)
	var shown := _br_shown()
	var query := _br_filter.text.strip_edges() if is_instance_valid(_br_filter) else ""
	if _br_rows.is_empty():
		var empty := "No drives found." if _br_cur == "" else "No folders here. Use New folder, or use this one."
		_br_list.add_child(_wrap(empty, Art.MUTED))
	elif shown.is_empty():
		_br_list.add_child(_wrap("Nothing matches “%s”." % query, Art.MUTED))
	else:
		for row in shown:
			var label := str(row.get("name", ""))
			if str(row.get("meta", "")) != "":
				label += "    " + str(row.get("meta", ""))
			_btn(_br_list, label, _br_go.bind(str(row.get("path", ""))))
	if is_instance_valid(_br_count):
		if _br_rows.size() > 6:
			if query != "" and not _looks_path(query):
				_br_count.text = "%d of %d match" % [shown.size(), _br_rows.size()]
			else:
				_br_count.text = "%d folders" % _br_rows.size()
		else:
			_br_count.text = ""


func _br_submit(text: String) -> void:
	var value := text.strip_edges()
	if value == "":
		return
	if _looks_path(value):
		_br_go(value)
		return
	var shown := _br_shown()
	if not shown.is_empty():
		_br_go(str(shown[0].get("path", "")))


func _br_mkdir() -> void:
	if _br_cur == "":
		_say("Open a drive first.", true)
		return
	if desk == null:
		return
	var folder_name: String = await desk.ask("New folder", "Folder name")
	if folder_name.strip_edges() == "":
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/storage/mkdir", {"parent": _br_cur, "name": folder_name.strip_edges()})
	if not res.ok:
		_say(str(res.error), true)
		return
	_br_go(str(res.json.get("path", _br_cur)))


# ── Grimoire ─────────────────────────────────────────────────────────

func _load_grimoire(token: int) -> void:
	_busy(true, "Loading the grimoire…")
	var map: Dictionary = await ForgeApi.request("GET", "/api/downloads/type-map")
	var boxes: Dictionary = await ForgeApi.request("GET", "/api/instances")
	if not _alive(token):
		return
	_busy(false)
	_paint_grimoire(map, boxes)
	if not _alive(token):
		return
	_jobs_poll = true
	_refresh_jobs()
	_fill_illust(token)


func _paint_grimoire(map: Dictionary, boxes: Dictionary) -> void:
	var reg := _card("The Registry", "Friendly names for checkpoints. The files are never renamed.")
	var opener := CheckButton.new()
	opener.text = "Show the registry"
	opener.button_pressed = false
	opener.toggled.connect(_on_reg_toggle)
	reg.add_child(opener)
	_reg_host = VBoxContainer.new()
	_reg_host.visible = false
	_reg_host.add_theme_constant_override("separation", 6)
	reg.add_child(_reg_host)
	var reg_row := _row(_reg_host)
	_btn(reg_row, "Divine names", _divine_names)
	_reg_status = Label.new()
	_reg_status.add_theme_color_override("font_color", Art.MUTED)
	_reg_status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	reg_row.add_child(_reg_status)
	_reg_rows = VBoxContainer.new()
	_reg_rows.add_theme_constant_override("separation", 6)
	_reg_host.add_child(_reg_rows)
	_reg_open = false

	_paint_lora_upload()

	var summon := _card("The Summoning Circle", "Search CivitAI or HuggingFace, or paste a CivitAI page or download link. The chosen box downloads the file itself.")
	summon.add_child(_wrap(_root_hint(map), Art.MUTED))
	var link_row := _row(summon)
	_dl_url = _field(link_row, "Summon by link", false, 420)
	_dl_url.placeholder_text = "https://civitai.com/models/… or a download link"
	_dl_url.text_submitted.connect(_resolve_submit)
	_btn(link_row, "Summon", _resolve_link)
	var local_row := _row(summon)
	_dl_local = _field(local_row, "Summon from this PC — a model file you downloaded, or a folder of them", false, 420)
	_dl_local.placeholder_text = "C:\\Users\\you\\Downloads\\model.safetensors"
	_dl_local.tooltip_text = "The Forge reads what kind of model it is and MOVES it into the right models folder."
	_dl_local.text_submitted.connect(func(_t: String) -> void: _summon_local())
	_btn(local_row, "Browse…", _pick_local.bind(false))
	_btn(local_row, "Folder…", _pick_local.bind(true))
	_dl_local_type = _opt(local_row, "Type")
	_add_opt(_dl_local_type, "Auto (read the file)", "auto")
	_dl_local_type.select(0)
	_fill_local_types()
	_btn(local_row, "Summon", _summon_local)
	_dl_local_out = _wrap("", Art.MUTED)
	summon.add_child(_dl_local_out)
	var controls := _row(summon)
	_dl_box = _opt(controls, "Summon into")
	_fill_dl_boxes(boxes)
	_dl_all = CheckBox.new()
	_dl_all.text = "all boxes"
	_dl_all.tooltip_text = "Send this model to this PC and every other box that can take it."
	_dl_all.toggled.connect(_dl_all_toggled)
	controls.add_child(_dl_all)
	_dl_source = _opt(controls, "Source")
	_add_opt(_dl_source, "CivitAI", "civitai")
	_add_opt(_dl_source, "HuggingFace", "huggingface")
	_dl_source.select(0)
	_dl_query = _field(controls, "Search", false, 220)
	_dl_query.placeholder_text = "model name"
	_dl_query.text_submitted.connect(_search_submit)
	_dl_family = _opt(controls, "Family")
	_add_opt(_dl_family, "any", "")
	_add_opt(_dl_family, "Illustrious / SDXL", "illustrious")
	_add_opt(_dl_family, "Anima", "anima")
	_add_opt(_dl_family, "Flux / Krea", "fluxkrea2")
	_add_opt(_dl_family, "LTX", "ltx")
	_dl_family.select(0)
	_dl_type = _opt(controls, "Type")
	_add_opt(_dl_type, "any", "")
	_add_opt(_dl_type, "LoRA", "LORA")
	_add_opt(_dl_type, "Checkpoint", "Checkpoint")
	_add_opt(_dl_type, "Embedding", "TextualInversion")
	_add_opt(_dl_type, "VAE", "VAE")
	_dl_type.select(0)
	_dl_nsfw = CheckBox.new()
	_dl_nsfw.text = "NSFW"
	_dl_nsfw.button_pressed = true
	controls.add_child(_dl_nsfw)
	_btn(controls, "Search", _search_downloads)
	_btn(controls, "Refresh model scan", _refresh_scan)
	_dl_log = TextEdit.new()
	_dl_log.editable = false
	_dl_log.custom_minimum_size = Vector2(0, 72)
	_dl_log.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	summon.add_child(_dl_log)
	_dl_results = VBoxContainer.new()
	_dl_results.add_theme_constant_override("separation", 8)
	summon.add_child(_dl_results)
	summon.add_child(_wrap("Active rituals", Art.SKULL))
	_jobs_live = VBoxContainer.new()
	_jobs_live.add_theme_constant_override("separation", 6)
	summon.add_child(_jobs_live)
	summon.add_child(_wrap("Completed rituals", Art.SKULL))
	_jobs_done = VBoxContainer.new()
	_jobs_done.add_theme_constant_override("separation", 6)
	summon.add_child(_jobs_done)

	var extra := _card("Illustrious extras", "Catalog links from the manifests. Files land in models/loras/illustrious/.")
	var extra_row := _row(extra)
	_illust_pick = _opt(extra_row, "Browse catalog")
	_illust_pick.custom_minimum_size = Vector2(280, 0)
	_illust_pick.item_selected.connect(_illust_chosen)
	_illust_filter = _field(extra_row, "Filter", false, 180)
	_illust_filter.placeholder_text = "type to filter…"
	_illust_filter.text_changed.connect(_illust_typed)
	_btn(extra_row, "Refresh", _illust_refresh)
	_illust_detail = Label.new()
	_illust_detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_illust_detail.add_theme_color_override("font_color", Art.MUTED)
	extra.add_child(_illust_detail)
	var link_buttons := _row(extra)
	_btn(link_buttons, "Open download", _open_illust_download)
	_btn(link_buttons, "Open page", _open_illust_page)
	_illust_box = VBoxContainer.new()
	_illust_box.add_theme_constant_override("separation", 4)
	extra.add_child(_illust_box)
	_status_line(extra)


const _LU_FAMS := [
	["auto", "Auto-detect (recommended)"],
	["illustrious", "Illustrious / SDXL / Pony"],
	["anima", "Anima"],
	["krea2", "Krea 2"],
	["flux", "Flux"],
	["ltx", "LTX video"],
	["other", "Other / not sure"],
]


func _lora_file_ok(name: String) -> bool:
	var base := name.get_file()
	return base.get_extension().to_lower() == "safetensors" and base.get_basename().strip_edges() != ""


func _lu_fmt(n) -> String:
	var v := _float(n)
	if v >= 1073741824.0:
		return "%.2f GB" % (v / 1073741824.0)
	var mb := v / 1048576.0
	if v < 10485760.0:
		return "%.2f MB" % mb
	return "%.1f MB" % mb


func _lu_secs(ms: int) -> String:
	var s := maxi(0, int(round(float(ms) / 1000.0)))
	if s >= 60:
		return "%d min %d s" % [int(s / 60), s % 60]
	return "%d s" % s


func _lu_fam_label(fid: String) -> String:
	for pair in _LU_FAMS:
		if str(pair[0]) == fid:
			return str(pair[1])
	if fid == "":
		return "family unknown"
	return fid


func _lu_sure(conf: String) -> String:
	match conf:
		"high":
			return "the file says so"
		"medium":
			return "judged from its layers"
		"low":
			return "guessed from its name"
	return ""


func _lu_dialog_ready() -> void:
	if _lu_dialog != null:
		return
	_lu_dialog = FileDialog.new()
	_lu_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	_lu_dialog.access = FileDialog.ACCESS_FILESYSTEM
	_lu_dialog.use_native_dialog = true
	_lu_dialog.title = "Choose LoRA files"
	_lu_dialog.filters = PackedStringArray(["*.safetensors ; Safetensors LoRA"])
	_lu_dialog.files_selected.connect(_lu_add_paths)
	_lu_dialog.visible = false
	add_child(_lu_dialog)


func _lu_busy() -> void:
	if desk == null or not desk.has_method("set_tab_busy"):
		return
	if _lu_running and _open and _pane == "grimoire":
		desk.set_tab_busy("lora", true, _lu_banner())
	else:
		desk.set_tab_busy("lora", false, "")


func _lu_note(text: String, err := false) -> void:
	if text == "":
		return
	if desk and desk.has_method("show_notice"):
		desk.show_notice(text, err)


func _lu_ui() -> bool:
	return _lu_rows_box != null and is_instance_valid(_lu_rows_box)


func _paint_lora_upload() -> void:
	var card := _card("Upload LoRAs from this computer", "Drop .safetensors files here, or choose them. Big files go up in pieces and carry on after a dropped connection. The family (Anima, Krea 2, Illustrious…) is read from the file itself, and the file is filed in the right folder. Older .pt / .ckpt files are refused: they can run code.")
	var drop := PanelContainer.new()
	drop.mouse_filter = Control.MOUSE_FILTER_STOP
	drop.add_theme_stylebox_override("panel", _lu_drop_style())
	drop.set_drag_forwarding(_lu_no_drag, _lu_can_drop, _lu_on_drop)
	drop.gui_input.connect(_lu_drop_click)
	card.add_child(drop)
	var drop_box := VBoxContainer.new()
	drop_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	drop.add_child(drop_box)
	var drop_label := Label.new()
	drop_label.text = "Drop LoRA files here"
	drop_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	drop_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	drop_box.add_child(drop_label)
	var pick := Button.new()
	pick.text = "Choose files…"
	pick.pressed.connect(_lu_pick)
	pick.set_drag_forwarding(_lu_no_drag, _lu_can_drop, _lu_on_drop)
	drop_box.add_child(pick)
	card.add_child(_wrap("You can also drag the files onto the box above. Press Upload again to carry on after a dropped connection.", Art.MUTED))
	var controls := _row(card)
	_lu_family = _opt(controls, "Family")
	var picked := 0
	for pair in _LU_FAMS:
		_add_opt(_lu_family, str(pair[1]), str(pair[0]))
		if str(pair[0]) == _lu_family_id:
			picked = _lu_family.item_count - 1
	_lu_family.select(picked)
	_lu_family.item_selected.connect(_lu_family_picked)
	_lu_overwrite = CheckBox.new()
	_lu_overwrite.text = "Replace it if it already exists"
	_lu_overwrite.button_pressed = _lu_replace
	_lu_overwrite.toggled.connect(_lu_replace_toggled)
	controls.add_child(_lu_overwrite)
	_lu_go = _btn(controls, "Upload", _lu_run)
	_btn(controls, "Clear list", _lu_clear)
	_lu_status = Label.new()
	_lu_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_lu_status.add_theme_color_override("font_color", Art.SKULL)
	card.add_child(_lu_status)
	_lu_rows_box = VBoxContainer.new()
	_lu_rows_box.add_theme_constant_override("separation", 8)
	card.add_child(_lu_rows_box)
	var lib_toggle := CheckButton.new()
	lib_toggle.text = "Your LoRAs"
	lib_toggle.button_pressed = _lu_lib_open
	lib_toggle.toggled.connect(_lu_lib_toggled)
	card.add_child(lib_toggle)
	_lu_lib_host = VBoxContainer.new()
	_lu_lib_host.visible = _lu_lib_open
	_lu_lib_host.add_theme_constant_override("separation", 6)
	card.add_child(_lu_lib_host)
	var lib_row := _row(_lu_lib_host)
	_lu_lib_q = _field(lib_row, "Search", false, 220)
	_lu_lib_q.placeholder_text = "search"
	_lu_lib_q.text = _lu_lib_query
	_lu_lib_q.text_changed.connect(_lu_lib_typed)
	_btn(lib_row, "Refresh", _lu_lib_load)
	_lu_lib_count = Label.new()
	_lu_lib_count.add_theme_color_override("font_color", Art.MUTED)
	lib_row.add_child(_lu_lib_count)
	_lu_lib_host.add_child(_wrap("Change a family here if a LoRA shows up for the wrong models. Remove moves the file to _removed on the models drive. Nothing is erased.", Art.MUTED))
	_lu_lib_box = VBoxContainer.new()
	_lu_lib_box.add_theme_constant_override("separation", 4)
	_lu_lib_host.add_child(_lu_lib_box)
	_lu_paint(true)
	if _lu_lib_open:
		_lu_lib_load()


func _lu_drop_style() -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = Color("150e26")
	box.border_color = Color("4a2f7a")
	box.set_border_width_all(1)
	box.set_corner_radius_all(8)
	box.content_margin_left = 12
	box.content_margin_right = 12
	box.content_margin_top = 14
	box.content_margin_bottom = 14
	return box


func _lu_no_drag(_at: Vector2):
	return null


func _lu_can_drop(_at: Vector2, data: Variant) -> bool:
	return typeof(data) == TYPE_DICTIONARY and (data as Dictionary).has("files")


func _lu_on_drop(_at: Vector2, data: Variant) -> void:
	if typeof(data) != TYPE_DICTIONARY:
		return
	var files = (data as Dictionary).get("files", PackedStringArray())
	var paths := PackedStringArray()
	if typeof(files) == TYPE_PACKED_STRING_ARRAY:
		paths = files
	elif typeof(files) == TYPE_ARRAY:
		for item in files:
			paths.append(str(item))
	if paths.size():
		_lu_add_paths(paths)


func _lu_drop_click(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
		_lu_pick()


func _lu_pick() -> void:
	_lu_dialog_ready()
	_lu_dialog.popup_centered_ratio(0.7)


func _lu_family_picked(index: int) -> void:
	if _lu_family == null:
		return
	_lu_family_id = str(_lu_family.get_item_metadata(index))


func _lu_replace_toggled(on: bool) -> void:
	_lu_replace = on


func _lu_family_now() -> String:
	if _lu_family != null and is_instance_valid(_lu_family):
		_lu_family_id = str(_chosen(_lu_family))
	if _lu_family_id == "":
		return "auto"
	return _lu_family_id


func _lu_replace_now() -> bool:
	if _lu_overwrite != null and is_instance_valid(_lu_overwrite):
		_lu_replace = _lu_overwrite.button_pressed
	return _lu_replace


func _lu_file_size(path: String) -> int:
	var handle := FileAccess.open(path, FileAccess.READ)
	if handle == null:
		return 0
	var n := handle.get_length()
	handle.close()
	return n


func _lu_add_paths(paths: PackedStringArray) -> void:
	var added := false
	for raw in paths:
		var path := str(raw)
		if DirAccess.dir_exists_absolute(path):
			_lu_note("%s is a folder. Choose the .safetensors files inside it." % path.get_file(), true)
			continue
		var name := path.get_file()
		if not _lora_file_ok(name):
			_lu_note("%s: only .safetensors files are accepted. Older .pt / .ckpt files can run code." % name, true)
			continue
		var size := _lu_file_size(path)
		if size <= 0:
			_lu_note("%s could not be read." % name, true)
			continue
		var dup := false
		for item in _lu_rows:
			var existing: Dictionary = item
			if str(existing.get("name", "")) == name and _int(existing.get("size", 0)) == size and str(existing.get("state", "")) != "done":
				dup = true
				break
		if dup:
			continue
		_lu_rows.append({
			"path": path,
			"name": name,
			"size": size,
			"state": "ready",
			"sent": 0,
			"msg": "",
			"detail": "",
			"triggers": "",
		})
		added = true
	if added:
		_lu_paint(true)


func _lu_clear() -> void:
	var kept: Array = []
	for item in _lu_rows:
		var row: Dictionary = item
		if _lu_active(str(row.get("state", ""))):
			kept.append(row)
	_lu_rows = kept
	_lu_paint(true)


func _lu_drop_row(index: int) -> void:
	if index < 0 or index >= _lu_rows.size():
		return
	var row: Dictionary = _lu_rows[index]
	if _lu_active(str(row.get("state", ""))):
		return
	_lu_rows.remove_at(index)
	_lu_paint(true)


func _lu_trigger_changed(text: String, index: int) -> void:
	if index < 0 or index >= _lu_rows.size():
		return
	var row: Dictionary = _lu_rows[index]
	row["triggers"] = text


func _lu_active(state: String) -> bool:
	return state == "starting" or state == "sending" or state == "finishing"


func _lu_nodes_ok() -> bool:
	if not _lu_ui():
		return false
	if _lu_rows_box.get_child_count() != _lu_rows.size():
		return false
	for item in _lu_rows:
		var row: Dictionary = item
		var node = row.get("node")
		if not is_instance_valid(node) or node.get_parent() != _lu_rows_box:
			return false
	return true


func _lu_paint(rebuild: bool) -> void:
	if not _lu_ui():
		_lu_busy()
		return
	if rebuild or not _lu_nodes_ok():
		_lu_rebuild()
	else:
		_lu_refresh_live()
	_lu_sync_buttons()
	_lu_busy()


func _lu_rebuild() -> void:
	_wipe(_lu_rows_box)
	var index := 0
	for item in _lu_rows:
		var row: Dictionary = item
		var box := VBoxContainer.new()
		box.add_theme_constant_override("separation", 4)
		_lu_rows_box.add_child(box)
		row["node"] = box
		var top := _row(box)
		top.add_child(_wrap(str(row.get("name", "")), Art.BONE))
		top.add_child(_wrap(_lu_fmt(row.get("size", 0)), Art.MUTED))
		var state := str(row.get("state", ""))
		if not _lu_active(state):
			var remove := _btn(top, "✕", _lu_drop_row.bind(index))
			remove.tooltip_text = "Take it off the list"
		if state == "ready" or state == "failed":
			var triggers := LineEdit.new()
			triggers.placeholder_text = "trigger words (optional), e.g. mystyle, painterly"
			triggers.text = str(row.get("triggers", ""))
			triggers.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			triggers.text_changed.connect(_lu_trigger_changed.bind(index))
			box.add_child(triggers)
		if _lu_active(state):
			var step := Label.new()
			step.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			step.add_theme_color_override("font_color", Art.SKULL)
			step.text = _lu_step_text(row)
			box.add_child(step)
			row["step"] = step
			var bar := ProgressBar.new()
			bar.max_value = 100
			bar.show_percentage = false
			bar.custom_minimum_size = Vector2(0, 14)
			box.add_child(bar)
			row["bar"] = bar
		var msg := Label.new()
		msg.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		var failed := state == "failed"
		msg.add_theme_color_override("font_color", Art.DANGER if failed else Art.ACID if state == "done" else Art.MUTED)
		msg.text = str(row.get("msg", "")) if failed or str(row.get("msg", "")) != "" else str(row.get("detail", ""))
		box.add_child(msg)
		row["msg_label"] = msg
		index += 1
	_lu_refresh_live()


func _lu_refresh_live() -> void:
	if is_instance_valid(_lu_status):
		_lu_status.text = _lu_banner() if _lu_running else ""
		if _lu_rows.size() > 0 and not _lu_running:
			var all_done := true
			for item in _lu_rows:
				var row: Dictionary = item
				if str(row.get("state", "")) != "done":
					all_done = false
					break
			if all_done:
				_lu_status.text = "Uploaded." if _lu_rows.size() == 1 else "All %d uploaded." % _lu_rows.size()
				_lu_status.add_theme_color_override("font_color", Art.ACID)
	for item in _lu_rows:
		var row: Dictionary = item
		var step = row.get("step")
		if is_instance_valid(step):
			step.text = _lu_step_text(row)
		var bar = row.get("bar")
		if is_instance_valid(bar):
			var frac := _lu_frac(row)
			if frac < 0.0:
				bar.value = fmod(float(Time.get_ticks_msec()) / 40.0, 100.0)
			else:
				bar.value = frac * 100.0
		var msg = row.get("msg_label")
		if is_instance_valid(msg):
			var state := str(row.get("state", ""))
			var text := str(row.get("msg", ""))
			if text == "" and state == "done":
				text = str(row.get("detail", ""))
			msg.text = text


func _lu_sync_buttons() -> void:
	if not is_instance_valid(_lu_go):
		return
	var can := false
	for item in _lu_rows:
		var row: Dictionary = item
		var state := str(row.get("state", ""))
		if state == "ready" or state == "failed":
			can = true
			break
	_lu_go.disabled = _lu_running or not can
	_lu_go.text = "Uploading…" if _lu_running else "Upload"


func _lu_banner() -> String:
	var index := 0
	for item in _lu_rows:
		index += 1
		var row: Dictionary = item
		if _lu_active(str(row.get("state", ""))):
			return "Uploading %d of %d: %s — %s" % [index, _lu_rows.size(), str(row.get("name", "")), _lu_live_text(row)]
	return "Uploading a LoRA…"


func _lu_step_text(row: Dictionary) -> String:
	var since := _int(row.get("stage_t", row.get("t0", Time.get_ticks_msec())))
	var line := "Step %d of 3 · %s · %s so far" % [_lu_step_no(row), _lu_live_text(row), _lu_secs(Time.get_ticks_msec() - since)]
	var state := str(row.get("state", ""))
	if state != "sending" and Time.get_ticks_msec() - since > 12000:
		line += "\nStill waiting. The Forge answers slowly while it renders. Nothing is wrong."
	return line


func _lu_step_no(row: Dictionary) -> int:
	match str(row.get("state", "")):
		"sending":
			return 2
		"finishing":
			return 3
	return 1


func _lu_live_text(row: Dictionary) -> String:
	var state := str(row.get("state", ""))
	if state == "starting":
		return "Asking The Forge to get ready…"
	if state == "sending":
		var size := _int(row.get("size", 0))
		var sent := _int(row.get("sent", 0))
		var pct := 0
		if size > 0:
			pct = mini(100, int((100 * sent) / size))
		var speed := ""
		var left := ""
		var dt := float(Time.get_ticks_msec() - _int(row.get("send_t0", Time.get_ticks_msec()))) / 1000.0
		var sent0 := _int(row.get("sent0", 0))
		if dt > 1.0 and sent > sent0:
			var bps := float(sent - sent0) / dt
			speed = " · %s/s" % _lu_fmt(bps)
			if bps > 0.0:
				left = " · about %s left" % _lu_secs(int(((size - sent) / bps) * 1000.0))
		var piece := ""
		var pieces := _int(row.get("pieces", 0))
		if pieces > 0:
			piece = " · piece %d of %d" % [mini(_int(row.get("piece_no", 1)), pieces), pieces]
		return "Sending %d%% — %s of %s%s%s%s" % [pct, _lu_fmt(sent), _lu_fmt(size), speed, left, piece]
	if state == "finishing":
		var label := str(row.get("stage_label", "Checking the file"))
		if str(row.get("stage", "")) == "hashing" and _int(row.get("total", 0)) > 0:
			return "%s… %s of %s" % [label, _lu_fmt(row.get("done", 0)), _lu_fmt(row.get("total", 0))]
		return "%s…" % label
	return ""


func _lu_frac(row: Dictionary) -> float:
	var state := str(row.get("state", ""))
	if state == "sending":
		var size := _int(row.get("size", 0))
		if size <= 0:
			return 0.0
		return float(_int(row.get("sent", 0))) / float(size)
	if state == "finishing" and str(row.get("stage", "")) == "hashing":
		var total := _int(row.get("total", 0))
		if total <= 0:
			return -1.0
		return float(_int(row.get("done", 0))) / float(total)
	if _lu_active(state):
		return -1.0
	return 0.0


func _lu_slice(path: String, offset: int, count: int) -> PackedByteArray:
	var handle := FileAccess.open(path, FileAccess.READ)
	if handle == null:
		return PackedByteArray()
	handle.seek(offset)
	var data := handle.get_buffer(count)
	handle.close()
	return data


func _lu_fail(row: Dictionary, message: String) -> void:
	row["state"] = "failed"
	row["msg"] = message
	_lu_paint(true)
	_lu_note("%s: %s" % [str(row.get("name", "")), message], true)


func _lu_run() -> void:
	if _lu_running:
		return
	_lu_running = true
	_lu_paint(true)
	for item in _lu_rows:
		var row: Dictionary = item
		var state := str(row.get("state", ""))
		if state != "ready" and state != "failed":
			continue
		await _lu_one(row)
		if not is_inside_tree():
			_lu_running = false
			return
	_lu_running = false
	_lu_paint(true)
	var any := false
	for item in _lu_rows:
		var row: Dictionary = item
		if str(row.get("state", "")) == "done":
			any = true
			break
	if any and _lu_lib_open:
		_lu_lib_load()


func _lu_one(row: Dictionary) -> void:
	var path := str(row.get("path", ""))
	var size := _int(row.get("size", 0))
	var name := str(row.get("name", ""))
	row["t0"] = Time.get_ticks_msec()
	row["stage_t"] = Time.get_ticks_msec()
	row["sent"] = 0
	row["msg"] = ""
	row["detail"] = ""
	row["result"] = null
	row["state"] = "starting"
	_lu_paint(true)
	var start: Dictionary = await ForgeApi.request("POST", "/api/loras/upload/start", {
		"name": name,
		"size": size,
		"family": _lu_family_now(),
		"overwrite": _lu_replace_now(),
		"triggers": str(row.get("triggers", "")),
	}, false, 120.0)
	if not is_inside_tree():
		return
	if not bool(start.get("ok", false)):
		_lu_fail(row, str(start.get("error", "The upload was refused.")))
		return
	var info: Dictionary = start.get("json", {})
	var id := str(info.get("id", ""))
	if id == "":
		_lu_fail(row, "The Forge did not start the upload.")
		return
	var piece := _int(info.get("chunk", 8 * 1024 * 1024))
	if piece < 1:
		piece = 8 * 1024 * 1024
	var off := _int(info.get("received", 0))
	row["id"] = id
	row["pieces"] = maxi(1, int(ceil(float(size) / float(piece))))
	row["sent"] = off
	row["sent0"] = off
	row["send_t0"] = Time.get_ticks_msec()
	row["piece_no"] = int(off / piece) + 1
	row["state"] = "sending"
	row["stage_t"] = Time.get_ticks_msec()
	_lu_paint(true)
	var tries := 0
	while off < size:
		if not is_inside_tree():
			return
		var count := mini(piece, size - off)
		var blob := _lu_slice(path, off, count)
		if blob.size() != count:
			_lu_fail(row, "Could not read the file on this computer.")
			return
		row["piece_no"] = int(off / piece) + 1
		var advanced := false
		var base := off
		while not advanced:
			base = off
			var put: Dictionary = await ForgeApi.request_raw("PUT", "/api/loras/upload/%s?offset=%d" % [id.uri_encode(), base], blob)
			if not is_inside_tree():
				return
			var put_body: Dictionary = put.get("json", {})
			if bool(put.get("ok", false)):
				off = _int(put_body.get("received", base + blob.size()))
				tries = 0
				advanced = true
			else:
				var code := _int(put.get("status", 0))
				if code == 409 and put_body.has("received"):
					off = _int(put_body.get("received", off))
					advanced = true
				elif code == 413 or code == 507 or code == 404:
					_lu_fail(row, str(put.get("error", "The upload was refused.")))
					return
				else:
					tries += 1
					if tries >= 6:
						_lu_fail(row, str(put.get("error", "The connection keeps failing. Press Upload to carry on later.")))
						return
					row["msg"] = "Connection problem, trying again (%d of 6)…" % tries
					_lu_paint(false)
					var wait := 2.0 * float(tries)
					if wait > 15.0:
						wait = 15.0
					await get_tree().create_timer(wait).timeout
					if not is_inside_tree():
						return
					var again: Dictionary = await ForgeApi.request("GET", "/api/loras/upload/" + id.uri_encode(), null, false, 60.0)
					if bool(again.get("ok", false)):
						var again_body: Dictionary = again.get("json", {})
						off = _int(again_body.get("received", off))
						advanced = true
		row["sent"] = off
		row["msg"] = ""
		_lu_paint(false)
	row["state"] = "finishing"
	row["stage"] = "checking"
	row["stage_label"] = "Checking the file"
	row["done"] = 0
	row["total"] = size
	row["stage_t"] = Time.get_ticks_msec()
	_lu_paint(true)
	var fin: Dictionary = await ForgeApi.request("POST", "/api/loras/upload/%s/finish" % id.uri_encode(), {}, false, 180.0)
	if not is_inside_tree():
		return
	if not bool(fin.get("ok", false)):
		_lu_fail(row, str(fin.get("error", "The Forge refused the file.")))
		return
	var fin_body: Dictionary = fin.get("json", {})
	if bool(fin_body.get("ok", false)) and not fin_body.has("started"):
		row["result"] = fin_body
	var misses := 0
	var last_stage := ""
	while typeof(row.get("result")) != TYPE_DICTIONARY:
		if not is_inside_tree():
			return
		var st: Dictionary = await ForgeApi.request("GET", "/api/loras/upload/" + id.uri_encode(), null, false, 60.0)
		if not is_inside_tree():
			return
		if not bool(st.get("ok", false)):
			misses += 1
			if misses > 120:
				_lu_fail(row, "Lost contact with The Forge while it was checking the file. Press Upload to try again.")
				return
			await get_tree().create_timer(1.5).timeout
			continue
		misses = 0
		var body: Dictionary = st.get("json", {})
		var stage := str(body.get("stage", ""))
		if stage != "" and stage != last_stage:
			last_stage = stage
			row["stage_t"] = Time.get_ticks_msec()
		row["stage"] = stage
		if str(body.get("stage_label", "")) != "":
			row["stage_label"] = str(body.get("stage_label", ""))
		row["done"] = _int(body.get("done", 0))
		row["total"] = _int(body.get("total", size))
		var err = body.get("error", null)
		if typeof(err) == TYPE_DICTIONARY:
			var err_d: Dictionary = err
			if not err_d.is_empty():
				_lu_fail(row, str(err_d.get("detail", "The Forge refused the file.")))
				return
		var result = body.get("result", null)
		if typeof(result) == TYPE_DICTIONARY:
			row["result"] = result
			break
		if body.has("received") and stage == "":
			await ForgeApi.request("POST", "/api/loras/upload/%s/finish" % id.uri_encode(), {}, false, 180.0)
		_lu_paint(false)
		await get_tree().create_timer(0.9).timeout
	row["state"] = "done"
	row["sent"] = size
	row["msg"] = ""
	row["detail"] = _lu_done_text(row)
	var out: Dictionary = row.get("result", {})
	if bool(out.get("duplicate", false)):
		_lu_note("You already had that LoRA.")
	else:
		_lu_note("Uploaded %s" % name)
		_loras_changed()
	_lu_paint(true)


## A LoRA was added, changed or removed: the Conjure list reads the box again,
## so the change shows without closing the app.
func _loras_changed() -> void:
	if desk and desk.get("conjure") and desk.conjure.has_method("reload_loras"):
		desk.conjure.reload_loras(true)


func _lu_done_text(row: Dictionary) -> String:
	var result = row.get("result", {})
	if typeof(result) != TYPE_DICTIONARY:
		return ""
	var out: Dictionary = result
	if bool(out.get("duplicate", false)):
		return str(out.get("message", "You already had that LoRA."))
	var rel := str(out.get("rel", ""))
	var fam := str(out.get("family", ""))
	var fam_txt := _lu_fam_label(fam) if fam != "" else "family unknown"
	var det = out.get("detected", {})
	var det_d: Dictionary = det if typeof(det) == TYPE_DICTIONARY else {}
	var sure := _lu_sure(str(det_d.get("confidence", "")))
	var lines: PackedStringArray = []
	var head := "Saved as %s · %s" % [rel, fam_txt]
	if sure != "" and fam != "":
		head += " (%s)" % sure
	lines.append(head)
	lines.append("Took %s. The model lists are refreshing in the background." % _lu_secs(Time.get_ticks_msec() - _int(row.get("t0", 0))))
	var hints = det_d.get("trigger_hints", [])
	if typeof(hints) == TYPE_ARRAY and not hints.is_empty() and str(row.get("triggers", "")) == "":
		var tags: PackedStringArray = []
		for tag in hints:
			tags.append(str(tag))
		lines.append("Its training tags (maybe trigger words): " + ", ".join(tags))
	var warnings = out.get("warnings", [])
	if typeof(warnings) == TYPE_ARRAY:
		for warning in warnings:
			lines.append(str(warning))
	return "\n".join(lines)


func _lu_lib_toggled(on: bool) -> void:
	_lu_lib_open = on
	if is_instance_valid(_lu_lib_host):
		_lu_lib_host.visible = on
	if on:
		_lu_lib_load()


func _lu_lib_typed(text: String) -> void:
	_lu_lib_query = text
	_lu_lib_paint()


func _lu_lib_load() -> void:
	_lu_lib_gen += 1
	var gen := _lu_lib_gen
	if not _lu_lib_open:
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/loras/library", null, false, 120.0)
	if gen != _lu_lib_gen or not is_inside_tree():
		return
	if not bool(res.get("ok", false)):
		_lu_note(str(res.get("error", "Could not read the LoRA library.")), true)
		return
	var body: Dictionary = res.get("json", {})
	var items = body.get("items", [])
	_lu_lib = items if typeof(items) == TYPE_ARRAY else []
	_lu_lib_total = _int(body.get("count", _lu_lib.size()))
	_lu_lib_paint()


func _lu_lib_paint() -> void:
	if not is_instance_valid(_lu_lib_box):
		return
	_wipe(_lu_lib_box)
	if is_instance_valid(_lu_lib_count):
		_lu_lib_count.text = "· %d files" % _lu_lib_total
	var words: PackedStringArray = []
	for word in _lu_lib_query.to_lower().split(" ", false):
		if str(word) != "":
			words.append(str(word))
	var shown := 0
	var matched := 0
	for item in _lu_lib:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		var entry: Dictionary = item
		var rel := str(entry.get("rel", ""))
		var hay := rel.to_lower()
		var keep := true
		for word in words:
			if not hay.contains(word):
				keep = false
				break
		if not keep:
			continue
		matched += 1
		if shown >= 80:
			continue
		shown += 1
		var row := _row(_lu_lib_box)
		var name := Label.new()
		name.text = rel
		name.tooltip_text = rel
		name.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		name.clip_text = true
		name.add_theme_color_override("font_color", Art.BONE)
		row.add_child(name)
		row.add_child(_wrap(_lu_fmt(entry.get("size", 0)), Art.MUTED))
		var fam := OptionButton.new()
		fam.custom_minimum_size = Vector2(180, 0)
		var current := str(entry.get("family", ""))
		fam.add_item("— not set —")
		fam.set_item_metadata(0, "")
		var pick := 0
		var opt_i := 1
		for pair in _LU_FAMS:
			if str(pair[0]) == "auto":
				continue
			fam.add_item(str(pair[1]))
			fam.set_item_metadata(opt_i, str(pair[0]))
			if str(pair[0]) == current:
				pick = opt_i
			opt_i += 1
		fam.select(pick)
		fam.item_selected.connect(_lu_lib_family.bind(rel, fam))
		row.add_child(fam)
		var remove := _btn(row, "Remove", _lu_lib_remove.bind(rel))
		_mark_danger(remove)
	if _lu_lib.size() > shown:
		_lu_lib_box.add_child(_wrap("Showing %d of %d. Search to narrow it." % [shown, _lu_lib_total if words.is_empty() else matched], Art.MUTED))


func _lu_lib_family(index: int, rel: String, button: OptionButton) -> void:
	var family := str(button.get_item_metadata(index))
	if family == "":
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/loras/library/family", {"rel": rel, "family": family}, false, 60.0)
	if not bool(res.get("ok", false)):
		_lu_note(str(res.get("error", "Could not save the family.")), true)
		return
	_lu_note("Family saved")
	_loras_changed()


func _lu_lib_remove(rel: String) -> void:
	if desk == null:
		return
	var ok: bool = await desk.confirm("Remove this LoRA?", "Remove %s?\n\nIt is moved to the _removed folder on the models drive, not erased." % rel, "Remove", "Keep it")
	if not ok or not is_inside_tree():
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/loras/library/remove", {"rel": rel}, false, 120.0)
	if not bool(res.get("ok", false)):
		_lu_note(str(res.get("error", "Could not move it.")), true)
		return
	_lu_note("Moved to _removed")
	_lu_lib_load()
	_loras_changed()


func _root_hint(map: Dictionary) -> String:
	if not map.get("ok", false):
		return str(map.get("error", "Download root unknown."))
	var data := _dict(map.get("json", {}))
	var root := str(data.get("download_root", data.get("download_root_hint", "?")))
	var msg := "Download root: %s · max concurrent %d" % [root, _int(data.get("max_concurrent"), 2)]
	var plan := _dict(data.get("vram_plan"))
	if not plan.is_empty():
		msg += " · VRAM %s GB" % str(plan.get("vram_gb", "?"))
		var tier = plan.get("tier", "")
		if typeof(tier) == TYPE_DICTIONARY:
			msg += " (%s)" % str(tier.get("label", tier.get("id", "")))
		elif str(tier) != "":
			msg += " (%s)" % str(tier)
		var recommend := _dict(plan.get("recommend"))
		if str(recommend.get("fluxkrea2", "")) != "":
			msg += " · Flux: %s" % str(recommend.get("fluxkrea2", ""))
	return msg


func _fill_dl_boxes(boxes: Dictionary) -> void:
	if not is_instance_valid(_dl_box):
		return
	_filling = true
	_dl_box.clear()
	var any := false
	for inst in _arr(_dict(boxes.get("json", {})).get("instances", [])):
		if typeof(inst) != TYPE_DICTIONARY or not bool(inst.get("enabled", false)):
			continue
		var id := str(inst.get("id", ""))
		var value := "" if id == "local" else id
		_add_opt(_dl_box, str(inst.get("name", id)), value)
		any = true
	if not any:
		_add_opt(_dl_box, "this PC", "")
	_dl_box.select(0)
	_filling = false
	if is_instance_valid(_dl_all):
		_dl_box.disabled = _dl_all.button_pressed


func _dl_all_toggled(on: bool) -> void:
	if is_instance_valid(_dl_box):
		_dl_box.disabled = on


func _on_reg_toggle(on: bool) -> void:
	_reg_open = on
	if is_instance_valid(_reg_host):
		_reg_host.visible = on
	if on:
		_load_registry(_token)


func _load_registry(token: int) -> void:
	if not is_instance_valid(_reg_rows):
		return
	_reg_gen += 1
	var gen := _reg_gen
	_wipe(_reg_rows)
	_reg_rows.add_child(_wrap("Loading checkpoints…", Art.MUTED))
	# refresh=1: read the disk now, so a model added a minute ago is listed.
	var generated: Dictionary = await ForgeApi.request("GET", "/api/generation?filter=all&refresh=1", null, false, 120.0)
	var names: Dictionary = await ForgeApi.request("GET", "/api/checkpoints/names")
	if gen != _reg_gen or not _alive(token) or not is_instance_valid(_reg_rows):
		return
	_wipe(_reg_rows)
	if not generated.ok:
		_reg_rows.add_child(_wrap(str(generated.error), Art.DANGER))
		return
	if not names.ok:
		_reg_rows.add_child(_wrap(str(names.error), Art.DANGER))
		return
	var files := _arr(generated.json.get("checkpoints", []))
	var book := _dict(names.json.get("names", {}))
	if files.is_empty():
		_reg_rows.add_child(_wrap("No checkpoints found.", Art.MUTED))
		return
	var made := 0
	for item in files:
		var file := _file_name(item)
		if file == "":
			continue
		var entry := _dict(book.get(file, {}))
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 8)
		_reg_rows.add_child(row)
		var edit := _field(row, file, false, 360)
		edit.placeholder_text = file
		edit.text = str(entry.get("friendly", ""))
		var source := str(entry.get("source", ""))
		if source != "":
			edit.tooltip_text = source
		var save := Button.new()
		save.text = "Save"
		save.pressed.connect(_save_reg.bind(file, edit, save))
		row.add_child(save)
		edit.text_submitted.connect(_save_reg_enter.bind(file, edit, save))
		made += 1
		if made % 40 == 0:
			await get_tree().process_frame
			if gen != _reg_gen or not _alive(token) or not is_instance_valid(_reg_rows):
				return


func _save_reg_enter(_text: String, file: String, edit: LineEdit, button: Button) -> void:
	_save_reg(file, edit, button)


func _save_reg(file: String, edit: LineEdit, button: Button) -> void:
	if is_instance_valid(button):
		button.disabled = true
	var friendly := edit.text if is_instance_valid(edit) else ""
	var res: Dictionary = await ForgeApi.request("PUT", "/api/checkpoints/names", {"file": file, "friendly": friendly})
	if is_instance_valid(button):
		button.disabled = false
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	if is_instance_valid(button):
		button.text = "Saved"
	_say("Name saved.")


func _divine_names() -> void:
	if is_instance_valid(_reg_status):
		_reg_status.text = "Starting…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/checkpoints/names/auto", {"files": [], "force": false})
	if not is_inside_tree():
		return
	if not res.ok:
		if is_instance_valid(_reg_status):
			_reg_status.text = str(res.error)
		_say(str(res.error), true)
		return
	var auto := _dict(res.json.get("auto", {}))
	if not bool(res.json.get("started", true)) and bool(auto.get("running", false)):
		if is_instance_valid(_reg_status):
			_reg_status.text = "Already running…"
	_reg_poll = true
	_poll_reg()


func _poll_reg() -> void:
	if not _reg_poll or _reg_busy:
		return
	_reg_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/checkpoints/names/auto/status")
	_reg_busy = false
	if not _reg_poll or not is_inside_tree():
		return
	if not res.ok:
		_reg_poll = false
		return
	var state: Dictionary = res.json
	if bool(state.get("running", false)):
		if is_instance_valid(_reg_status):
			_reg_status.text = "Divining %d/%d… %s" % [_int(state.get("done")), _int(state.get("total")), str(state.get("current", ""))]
		return
	_reg_poll = false
	if is_instance_valid(_reg_status):
		var total := _int(state.get("total"))
		_reg_status.text = "Divined %d/%d" % [_int(state.get("done")), total] if total else ""
	if _reg_open and _pane == "grimoire" and _open:
		_load_registry(_token)


func _resolve_submit(_text: String) -> void:
	_resolve_link()


func _civitai_download_target(url: String) -> Dictionary:
	var out := {"version_id": "", "file_id": "", "resolve_url": url}
	var ver := RegEx.create_from_string("(?i)/api/download/models/(\\d+)")
	var hit := ver.search(url)
	if hit == null:
		return out
	var version_id := hit.get_string(1)
	out["version_id"] = version_id
	var file_re := RegEx.create_from_string("(?i)(?:\\?|&)fileId=(\\d+)")
	var file_hit := file_re.search(url)
	if file_hit != null:
		out["file_id"] = file_hit.get_string(1)
	if url.findn("modelVersionId=") < 0:
		var joiner := "&" if url.find("?") >= 0 else "?"
		out["resolve_url"] = "%s%smodelVersionId=%s" % [url, joiner, version_id]
	return out


func _civitai_pick_file(files: Array, file_id: String) -> Dictionary:
	var want := int(file_id)
	for entry in files:
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		if int(entry.get("id", 0)) != want:
			continue
		var name := str(entry.get("name", "")).strip_edges()
		var link := str(entry.get("downloadUrl", "")).strip_edges()
		if name == "" or link == "":
			return {}
		return {"name": name, "download_url": link, "size_kb": entry.get("sizeKB", 0)}
	return {}


func _civitai_version_files(version_id: String) -> Dictionary:
	var http := HTTPRequest.new()
	http.timeout = 45.0
	add_child(http)
	var err := http.request(
		"https://civitai.com/api/v1/model-versions/%s" % version_id.uri_encode(),
		PackedStringArray(["Accept: application/json", "User-Agent: TheForge"])
	)
	if err != OK:
		http.queue_free()
		return {"ok": false, "error": "Could not ask CivitAI about that file."}
	var args: Array = await http.request_completed
	if is_instance_valid(http):
		http.queue_free()
	if args.size() < 4 or int(args[0]) != HTTPRequest.RESULT_SUCCESS or int(args[1]) < 200 or int(args[1]) >= 300:
		return {"ok": false, "error": "CivitAI did not return that version."}
	var parsed = JSON.parse_string((args[3] as PackedByteArray).get_string_from_utf8())
	if typeof(parsed) != TYPE_DICTIONARY:
		return {"ok": false, "error": "CivitAI returned something unexpected."}
	return {"ok": true, "files": parsed.get("files", [])}


func _resolve_link() -> void:
	var url := _dl_url.text.strip_edges() if is_instance_valid(_dl_url) else ""
	if url == "":
		_say("Paste a CivitAI model page or download link first.", true)
		return
	var target := _civitai_download_target(url)
	if is_instance_valid(_dl_log):
		_dl_log.text = "Consulting the spirits…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/civitai/resolve", {"url": str(target.get("resolve_url", url))}, false, 90.0)
	if not is_inside_tree() or _pane != "grimoire":
		return
	if not res.ok:
		if is_instance_valid(_dl_log):
			_dl_log.text = str(res.error)
		_say(str(res.error), true)
		return
	var card: Dictionary = res.json
	var file_id := str(target.get("file_id", ""))
	if file_id != "":
		var listed: Dictionary = await _civitai_version_files(str(target.get("version_id", "")))
		if not is_inside_tree() or _pane != "grimoire":
			return
		if not bool(listed.get("ok", false)):
			if is_instance_valid(_dl_log):
				_dl_log.text = str(listed.get("error", ""))
			_say(str(listed.get("error", "")), true)
			return
		var picked := _civitai_pick_file(_arr(listed.get("files", [])), file_id)
		if picked.is_empty():
			if is_instance_valid(_dl_log):
				_dl_log.text = "That file is not on this version."
			_say("That file is not on this version.", true)
			return
		card["filename"] = picked.get("name", "")
		card["size_kb"] = picked.get("size_kb", 0)
		card["download_url"] = picked.get("download_url", "")
	_as_krea2_model(card)
	if is_instance_valid(_dl_log):
		var kind := "Krea 2" if str(card.get("family", "")) == "krea2" else str(card.get("type", "?"))
		_dl_log.text = "Resolved: %s · %s (%s)" % [str(card.get("name", "?")), kind, str(card.get("filename", ""))]
	_paint_civ_cards([card])


func _looks_krea2(text: String) -> bool:
	if text.to_lower().find("kroma") >= 0:
		return true
	var rx := RegEx.create_from_string("(?i)krea[\\s_\\-]?2")
	var hit := rx.search(text)
	if hit == null:
		return false
	var end := hit.get_end()
	if end < text.length() and text.substr(end, 1).is_valid_int():
		return false
	return true


func _as_krea2_model(card: Dictionary) -> void:
	var kind := str(card.get("type", "")).to_lower()
	if kind in ["lora", "locon", "lycoris", "vae", "textualinversion", "embedding", "controlnet", "upscaler", "hypernetwork"]:
		return
	var blob := "%s %s %s %s" % [card.get("name", ""), card.get("version_name", ""), card.get("base_model", ""), card.get("filename", "")]
	if str(card.get("family", "")).to_lower() != "krea2" and not _looks_krea2(blob):
		return
	card["family"] = "krea2"
	if str(card.get("base_model", "")).strip_edges() == "":
		card["base_model"] = "Krea 2"
	var sub := str(card.get("subdir", "")).replace("\\", "/").trim_prefix("/").trim_suffix("/")
	if sub == "diffusion_models" or (sub.begins_with("diffusion_models/") and not sub.begins_with("diffusion_models/flux") and not sub.begins_with("diffusion_models/anima") and not sub.begins_with("diffusion_models/illustrious")):
		return
	card["subdir"] = "diffusion_models"


func _search_submit(_text: String) -> void:
	_search_downloads()


func _search_downloads() -> void:
	if is_instance_valid(_dl_log):
		_dl_log.text = "Searching…"
	_wipe(_dl_results)
	var source := str(_chosen(_dl_source)) if is_instance_valid(_dl_source) else "civitai"
	if source == "huggingface":
		await _search_hf()
	else:
		await _search_civitai()


func _search_civitai() -> void:
	var kind := str(_chosen(_dl_type)) if is_instance_valid(_dl_type) else ""
	var types: Array = []
	if kind != "":
		types.append(kind)
	var family = _null_if_blank(_chosen(_dl_family) if is_instance_valid(_dl_family) else "")
	var body := {
		"query": _dl_query.text if is_instance_valid(_dl_query) else "",
		"types": types,
		"family": family,
		"nsfw": _dl_nsfw.button_pressed if is_instance_valid(_dl_nsfw) else true,
		"limit": 24,
		"page": 1,
	}
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/civitai/search", body, false, 90.0)
	if not is_inside_tree() or _pane != "grimoire":
		return
	if not res.ok:
		if is_instance_valid(_dl_log):
			_dl_log.text = str(res.error)
		_say(str(res.error), true)
		return
	var items := _arr(res.json.get("items", []))
	var count := _int(res.json.get("count", items.size()))
	if is_instance_valid(_dl_log):
		_dl_log.text = "CivitAI: %d results" % count
	_paint_civ_cards(items)


func _paint_civ_cards(items: Array) -> void:
	if not is_instance_valid(_dl_results):
		return
	_wipe(_dl_results)
	if items.is_empty():
		_dl_results.add_child(_wrap("No results.", Art.MUTED))
		return
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		var card := VBoxContainer.new()
		card.add_theme_constant_override("separation", 2)
		_dl_results.add_child(card)
		var friendly := str(item.get("name", "?"))
		if str(item.get("version_name", "")) != "":
			friendly = "%s · %s" % [item.get("name", "?"), item.get("version_name", "")]
		card.add_child(_wrap(friendly, Art.SKULL))
		card.add_child(_wrap("%s · %s · family %s" % [str(item.get("type", "")), str(item.get("base_model", "")), str(item.get("family", ""))], Art.BONE))
		card.add_child(_wrap("%s · %s" % [str(item.get("subdir", "")), _kb_size(item.get("size_kb", 0))], Art.MUTED))
		card.add_child(_wrap(str(item.get("filename", "")), Art.MUTED))
		var actions := _row(card)
		if str(item.get("page", "")) != "":
			_btn(actions, "CivitAI page", _open_url.bind(str(item.get("page", ""))))
		if str(item.get("download_url", "")) == "":
			actions.add_child(_wrap("no downloadable file", Art.MUTED))
			continue
		var payload := {
			"source": "civitai",
			"url": str(item.get("download_url", "")),
			"filename": str(item.get("filename", "model.safetensors")),
			"subdir": str(item.get("subdir", "loras")),
			"family": _null_if_blank(item.get("family", "")),
			"model_type": _null_if_blank(item.get("type", "")),
			"friendly_name": _null_if_blank(friendly),
		}
		_summon_btn(actions, payload)


func _search_hf() -> void:
	var body := {
		"query": _dl_query.text if is_instance_valid(_dl_query) else "",
		"limit": 20,
	}
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/hf/search", body, false, 90.0)
	if not is_inside_tree() or _pane != "grimoire":
		return
	if not res.ok:
		if is_instance_valid(_dl_log):
			_dl_log.text = str(res.error)
		_say(str(res.error), true)
		return
	var items := _arr(res.json.get("items", []))
	if is_instance_valid(_dl_log):
		_dl_log.text = "HF: %d repos" % _int(res.json.get("count", items.size()))
	if not is_instance_valid(_dl_results):
		return
	_wipe(_dl_results)
	if items.is_empty():
		_dl_results.add_child(_wrap("No results.", Art.MUTED))
		return
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		var card := VBoxContainer.new()
		card.add_theme_constant_override("separation", 2)
		_dl_results.add_child(card)
		card.add_child(_wrap(str(item.get("repo_id", "?")), Art.SKULL))
		card.add_child(_wrap("%s · family %s · %s" % [str(item.get("pipeline_tag", "")), str(item.get("family", "")), str(item.get("subdir", ""))], Art.BONE))
		card.add_child(_wrap("downloads %s" % str(item.get("downloads", "?")), Art.MUTED))
		var actions := _row(card)
		if str(item.get("page", "")) != "":
			_btn(actions, "HF page", _open_url.bind(str(item.get("page", ""))))
		_btn(actions, "List files", _hf_files.bind(str(item.get("repo_id", "")), str(item.get("subdir", "other")), str(item.get("family", ""))))


func _hf_files(repo: String, subdir: String, family: String) -> void:
	if is_instance_valid(_dl_log):
		_dl_log.text = "Listing %s…" % repo
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/hf/files", {"repo_id": repo}, false, 90.0)
	if not is_inside_tree() or _pane != "grimoire" or not is_instance_valid(_dl_results):
		return
	if not res.ok:
		if is_instance_valid(_dl_log):
			_dl_log.text = str(res.error)
		_say(str(res.error), true)
		return
	var listed: Array = []
	for entry in _arr(res.json.get("files", [])):
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		if not _model_ext(str(entry.get("path", ""))):
			continue
		listed.append(entry)
		if listed.size() >= 40:
			break
	if is_instance_valid(_dl_log):
		_dl_log.text = "%d model files in %s" % [listed.size(), repo]
	_wipe(_dl_results)
	var back_row := _row(_dl_results)
	_btn(back_row, "Back", _search_downloads)
	back_row.add_child(_wrap(repo, Art.SKULL))
	for entry in listed:
		var card := VBoxContainer.new()
		card.add_theme_constant_override("separation", 2)
		_dl_results.add_child(card)
		var path := str(entry.get("path", ""))
		card.add_child(_wrap(path, Art.BONE))
		var dest := str(entry.get("subdir", subdir))
		card.add_child(_wrap("%s MB → %s" % [str(entry.get("size_mb", "?")), dest], Art.MUTED))
		var payload := {
			"source": "huggingface",
			"repo_id": repo,
			"repo_file": path,
			"filename": path.get_file(),
			"subdir": dest,
			"family": _null_if_blank(family),
		}
		_summon_btn(card, payload)


func _summon_btn(parent: Node, payload: Dictionary) -> void:
	var button := Button.new()
	button.text = "Summon"
	button.pressed.connect(_enqueue.bind(button, payload))
	parent.add_child(button)


func _enqueue(button: Button, payload: Dictionary) -> void:
	if is_instance_valid(button):
		button.disabled = true
	payload["box"] = str(_chosen(_dl_box)) if is_instance_valid(_dl_box) else ""
	payload["all_boxes"] = is_instance_valid(_dl_all) and _dl_all.button_pressed
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/enqueue", payload, false, 60.0)
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		if is_instance_valid(button):
			button.disabled = false
		return
	var data: Dictionary = res.json
	var jobs := _arr(data.get("jobs", []))
	if data.has("jobs"):
		var already := 0
		for job in jobs:
			if typeof(job) == TYPE_DICTIONARY and bool(_dict(job.get("meta", {})).get("skipped_existing", false)):
				already += 1
		var msg := "Queued on %d box%s" % [jobs.size(), "" if jobs.size() == 1 else "es"]
		if already:
			msg += " (%d already had it)" % already
		for skipped in _arr(data.get("skipped", [])):
			if typeof(skipped) == TYPE_DICTIONARY:
				msg += "\n%s skipped — %s" % [str(skipped.get("name", "")), str(skipped.get("why", ""))]
		_say(msg)
		if not jobs.is_empty() and typeof(jobs[0]) == TYPE_DICTIONARY and is_instance_valid(_dl_log):
			_dl_log.text = "Summoning %s: %s → %s" % [str(jobs[0].get("id", "")), str(jobs[0].get("status", "")), str(jobs[0].get("dest", ""))]
	else:
		var line := "Summoning %s: %s → %s" % [str(data.get("id", "")), str(data.get("status", "")), str(data.get("dest", ""))]
		_say(line)
		if is_instance_valid(_dl_log):
			_dl_log.text = line
	if is_instance_valid(button):
		button.text = "Summoned"
	_refresh_jobs()


func _refresh_scan() -> void:
	if is_instance_valid(_dl_log):
		_dl_log.text = "Refreshing the model scan…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/refresh", {}, false, 120.0)
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		if is_instance_valid(_dl_log):
			_dl_log.text = str(res.error)
		return
	var shown: String = res.text if res.json.is_empty() else JSON.stringify(res.json, "  ")
	if is_instance_valid(_dl_log):
		_dl_log.text = shown
	_say("Model scan refreshed.")


func _refresh_jobs() -> void:
	if _jobs_busy or not _jobs_poll:
		return
	if not is_instance_valid(_jobs_live):
		return
	_jobs_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/downloads/jobs")
	_jobs_busy = false
	if not _jobs_poll or not is_inside_tree() or _pane != "grimoire":
		return
	if not is_instance_valid(_jobs_live) or not is_instance_valid(_jobs_done):
		return
	if not res.ok:
		_wipe(_jobs_live)
		_jobs_live.add_child(_wrap(str(res.error), Art.DANGER))
		return
	var active: Array = []
	var finished: Array = []
	for job in _arr(res.json.get("jobs", [])):
		if typeof(job) != TYPE_DICTIONARY:
			continue
		var status := str(job.get("status", ""))
		if status == "queued" or status == "running" or status == "paused":
			active.append(job)
		else:
			finished.append(job)
	# A download that just finished: the Conjure lists read the box again, so
	# the new model or LoRA shows without closing the app.
	var newly_done := false
	for job in finished:
		if _dl_was_active.has(str(job.get("id", ""))) and str(job.get("status", "")) == "done":
			newly_done = true
	_dl_was_active.clear()
	for job in active:
		_dl_was_active[str(job.get("id", ""))] = true
	if newly_done and desk and desk.get("conjure") and desk.conjure.has_method("_reload_lists"):
		desk.conjure._reload_lists(true)
	_paint_jobs(_jobs_live, active, true, "No rituals in progress.")
	if finished.size() > 15:
		finished = finished.slice(0, 15)
	_paint_jobs(_jobs_done, finished, false, "Nothing summoned yet.")


func _paint_jobs(host: VBoxContainer, jobs: Array, live: bool, empty: String) -> void:
	_wipe(host)
	if jobs.is_empty():
		host.add_child(_wrap(empty, Art.MUTED))
		return
	var now := Time.get_ticks_msec()
	for job in jobs:
		var id := str(job.get("id", ""))
		var status := str(job.get("status", ""))
		var total_b := _float(job.get("bytes_total"))
		var done_b := _float(job.get("bytes_done"))
		var pct := 0
		if total_b > 0.0:
			pct = mini(100, int(round(100.0 * done_b / total_b)))
		elif status == "done":
			pct = 100
		var speed := ""
		if status == "running":
			var prev = _dl_speed.get(id, [])
			if typeof(prev) == TYPE_ARRAY and prev.size() == 2:
				var dt := now - int(prev[0])
				var db := done_b - _float(prev[1])
				if dt > 0 and db >= 0.0:
					var bps := db / float(dt) * 1000.0
					if bps > 0.0:
						speed = " · %.1f MB/s" % (bps / 1048576.0)
			_dl_speed[id] = [now, done_b]
		else:
			_dl_speed.erase(id)
		var card := VBoxContainer.new()
		card.add_theme_constant_override("separation", 2)
		host.add_child(card)
		var head := _row(card)
		var ink := Art.ACID if status == "done" else Art.DANGER if (status == "error" or status == "cancelled") else Art.WARN if status == "paused" else Art.SKULL
		head.add_child(_wrap(status, ink))
		head.add_child(_wrap(str(job.get("filename", "")), Art.BONE))
		var upload_job := id.begins_with("up-")
		if live:
			if not upload_job and (status == "running" or status == "queued"):
				_btn(head, "Pause", _job_act.bind(id, "pause"))
			if not upload_job and status == "paused":
				_btn(head, "Resume", _job_act.bind(id, "resume"))
			var cancel := _btn(head, "Cancel", _job_act.bind(id, "cancel"))
			_mark_danger(cancel)
		elif not upload_job and (status == "cancelled" or status == "error"):
			_btn(head, "Retry", _job_act.bind(id, "resume"))
		card.add_child(_wrap("%s → %s" % [str(job.get("subdir", "")), str(job.get("dest", ""))], Art.MUTED))
		var err := ""
		if status == "error" and str(job.get("error", "")) != "":
			err = " · " + str(job.get("error", ""))
		var total_txt := "%.1f" % (total_b / 1048576.0) if total_b > 0.0 else "?"
		card.add_child(_wrap("%d%% · %.1f / %s MB%s%s" % [pct, done_b / 1048576.0, total_txt, speed, err], Art.MUTED))
		if live:
			var bar := ProgressBar.new()
			bar.max_value = 100
			bar.value = pct
			bar.show_percentage = false
			card.add_child(bar)


func _job_act(id: String, act: String) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/jobs/%s/%s" % [id.uri_encode(), act], {})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
	_refresh_jobs()


func _illust_typed(_text: String) -> void:
	_illust_wait = Time.get_ticks_msec() + 200


func _illust_refresh() -> void:
	_fill_illust(_token)


func _fill_illust(token: int) -> void:
	_illust_gen += 1
	var gen := _illust_gen
	var query := _illust_filter.text.strip_edges() if is_instance_valid(_illust_filter) else ""
	var path := "/api/loras/illustrious"
	if query != "":
		path += "?q=" + query.uri_encode()
	var res: Dictionary = await ForgeApi.request("GET", path)
	if gen != _illust_gen or not _alive(token) or not is_instance_valid(_illust_box):
		return
	if not res.ok:
		_wipe(_illust_box)
		_illust_box.add_child(_wrap(str(res.error), Art.DANGER))
		return
	var catalog: Array = []
	for entry in _arr(res.json.get("catalog", [])):
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		if str(entry.get("url", "")) != "" or bool(entry.get("essential", false)) or bool(entry.get("is_base_stack", false)):
			catalog.append(entry)
	var locked: Array = []
	var selectable: Array = []
	for entry in catalog:
		if bool(entry.get("essential", false)) or bool(entry.get("is_base_stack", false)):
			locked.append(entry)
		elif bool(entry.get("selectable", true)) and str(entry.get("url", "")) != "":
			selectable.append(entry)
	_fill_lora_pick(_illust_pick, selectable, "— pick an extra —")
	_illust_show()
	_wipe(_illust_box)
	var fetched := str(res.json.get("manifest_fetched_at", ""))
	var head := "%d extras with links" % selectable.size()
	if fetched != "":
		head += " · " + fetched
	_illust_box.add_child(_wrap("models/loras/illustrious/ · " + head, Art.MUTED))
	_paint_link_block(_illust_box, "Essential (locked)", _arr(res.json.get("essential", [])))
	var sample: Array = selectable.slice(0, mini(40, selectable.size()))
	_paint_link_block(_illust_box, "Extras", sample)
	var msg := "%d Illustrious extras" % selectable.size()
	if query != "":
		msg += " matching “%s”" % query
	msg += " · locked %d · max %s" % [locked.size(), str(res.json.get("max_loras", 2))]
	_illust_box.add_child(_wrap(msg, Art.MUTED))


func _fill_lora_pick(button: OptionButton, items: Array, blank: String) -> void:
	if not is_instance_valid(button):
		return
	var prev := ""
	if button.selected >= 0:
		var current = button.get_item_metadata(button.selected)
		if typeof(current) == TYPE_DICTIONARY:
			prev = str(current.get("name", ""))
	_filling = true
	button.clear()
	_add_opt(button, blank, {})
	var pick := 0
	var index := 1
	for entry in items:
		var name := str(entry.get("filename", entry.get("name", "?")))
		var label := name
		if bool(entry.get("installed", false)):
			label += "  ✓"
		_add_opt(button, label, {
			"name": name,
			"url": str(entry.get("url", "")),
			"page": str(entry.get("page", "")),
		})
		if name == prev:
			pick = index
		index += 1
	button.select(pick)
	_filling = false


func _illust_chosen(_index: int) -> void:
	if _filling:
		return
	_illust_show()


func _illust_meta() -> Dictionary:
	if not is_instance_valid(_illust_pick):
		return {}
	return _dict(_chosen(_illust_pick))


func _illust_show() -> void:
	if not is_instance_valid(_illust_detail):
		return
	var meta := _illust_meta()
	if str(meta.get("name", "")) == "":
		_illust_detail.text = "Select a LoRA to see its download link."
		return
	var lines := str(meta.get("name", ""))
	if str(meta.get("url", "")) != "":
		lines += "\n" + str(meta.get("url", ""))
	if str(meta.get("page", "")) != "":
		lines += "\n" + str(meta.get("page", ""))
	_illust_detail.text = lines


func _open_illust_download() -> void:
	_open_url(str(_illust_meta().get("url", "")))


func _open_illust_page() -> void:
	_open_url(str(_illust_meta().get("page", "")))


func _paint_link_block(host: Node, title: String, items: Array) -> void:
	if items.is_empty():
		return
	host.add_child(_wrap(title, Art.SKULL))
	for entry in items:
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		var name := str(entry.get("filename", entry.get("name", entry.get("id", "?"))))
		if bool(entry.get("installed", false)):
			name += "  ✓"
		var url := str(entry.get("url", ""))
		if url == "":
			host.add_child(_wrap(name, Art.MUTED))
		else:
			_btn(host, name, _open_url.bind(url))


# ── Scrying Pool ─────────────────────────────────────────────────────

func _load_scrying(token: int) -> void:
	_busy(true, "Loading LTX extras…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/ltx/loras-catalog")
	if not res.ok:
		res = await ForgeApi.request("GET", "/api/ltx/stack")
	if not _alive(token):
		return
	_busy(false)
	_reset_body()
	var card := _card("LTX 2.3 extras", "Catalog links from the manifests. Files land in models/loras/LTX-2.3/.")
	var row := _row(card)
	_ltx_pick = _opt(row, "Browse catalog")
	_ltx_pick.custom_minimum_size = Vector2(280, 0)
	_ltx_pick.item_selected.connect(_ltx_chosen)
	_btn(row, "Refresh", _scrying_refresh)
	_ltx_detail = Label.new()
	_ltx_detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_ltx_detail.add_theme_color_override("font_color", Art.MUTED)
	card.add_child(_ltx_detail)
	var links := _row(card)
	_btn(links, "Open download", _open_ltx_download)
	_btn(links, "Open page", _open_ltx_page)
	_ltx_box = VBoxContainer.new()
	_ltx_box.add_theme_constant_override("separation", 4)
	card.add_child(_ltx_box)
	_status_line(card)
	_paint_scrying(res)


func _scrying_refresh() -> void:
	_load_scrying(_token)


func _paint_scrying(res: Dictionary) -> void:
	if not is_instance_valid(_ltx_box):
		return
	_wipe(_ltx_box)
	if not res.ok:
		_ltx_box.add_child(_wrap(str(res.error), Art.DANGER))
		return
	var data: Dictionary = res.json
	var essential := _arr(data.get("essential_items", data.get("essential", [])))
	var items: Array = []
	for entry in _arr(data.get("items", data.get("catalog", []))):
		if typeof(entry) == TYPE_DICTIONARY and str(entry.get("url", "")) != "":
			items.append(entry)
	_fill_lora_pick(_ltx_pick, items, "— pick an LTX extra —")
	_ltx_show()
	_ltx_box.add_child(_wrap("models/loras/LTX-2.3/ · %d catalog links" % items.size(), Art.MUTED))
	_paint_link_block(_ltx_box, "Essential LTX LoRAs", essential)
	_paint_link_block(_ltx_box, "Catalog", items.slice(0, mini(25, items.size())))
	_ltx_box.add_child(_wrap("%d LTX extras with download links · %d essentials" % [items.size(), essential.size()], Art.MUTED))


func _ltx_chosen(_index: int) -> void:
	if _filling:
		return
	_ltx_show()


func _ltx_meta() -> Dictionary:
	if not is_instance_valid(_ltx_pick):
		return {}
	return _dict(_chosen(_ltx_pick))


func _ltx_show() -> void:
	if not is_instance_valid(_ltx_detail):
		return
	var meta := _ltx_meta()
	if str(meta.get("name", "")) == "":
		_ltx_detail.text = "Select a LoRA to see its download link."
		return
	var lines := str(meta.get("name", ""))
	if str(meta.get("url", "")) != "":
		lines += "\n" + str(meta.get("url", ""))
	if str(meta.get("page", "")) != "":
		lines += "\n" + str(meta.get("page", ""))
	_ltx_detail.text = lines


func _open_ltx_download() -> void:
	_open_url(str(_ltx_meta().get("url", "")))


func _open_ltx_page() -> void:
	_open_url(str(_ltx_meta().get("page", "")))


# ── Word Forge ───────────────────────────────────────────────────────

func _load_prompts(token: int) -> void:
	_busy(true, "Loading prompts…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/prompts")
	if not _alive(token):
		return
	_busy(false)
	_reset_body()
	if not res.ok:
		var card := _card("The Word Forge", "")
		card.add_child(_wrap(str(res.error), Art.DANGER))
		_status_line(card)
		return
	_wf = res.json
	_paint_prompts()


func _wf_section() -> Dictionary:
	return _dict(_wf.get(_wf_kind, {}))


func _wf_current() -> Dictionary:
	for preset in _arr(_wf_section().get("presets", [])):
		if typeof(preset) == TYPE_DICTIONARY and str(preset.get("id", "")) == _wf_sel:
			return preset
	return {}


func _wf_ensure_sel() -> void:
	var presets := _arr(_wf_section().get("presets", []))
	for preset in presets:
		if typeof(preset) == TYPE_DICTIONARY and str(preset.get("id", "")) == _wf_sel:
			return
	_wf_sel = str(_wf_section().get("active", ""))
	if _wf_sel == "" and not presets.is_empty() and typeof(presets[0]) == TYPE_DICTIONARY:
		_wf_sel = str(presets[0].get("id", ""))


func _paint_prompts() -> void:
	var card := _card("The Word Forge", "Instructions given to the models that write prompts. Video turns a still into an LTX motion prompt. Still writes scenes for The Mountain, Transmute, and Storyboard. Quick Conjure is written by you.")
	var kind_row := _row(card)
	_wf_kind_btn = _opt(kind_row, "Prompt set")
	_add_opt(_wf_kind_btn, "Video — motion prompts (LTX)", "vision")
	_add_opt(_wf_kind_btn, "Still — scene prompts", "still")
	_wf_kind_btn.item_selected.connect(_on_wf_kind)
	_wf_active = _opt(kind_row, "In use")
	_wf_active.item_selected.connect(_on_wf_active)
	_wf_status = Label.new()
	_wf_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_wf_status.add_theme_color_override("font_color", Art.MUTED)
	_wf_status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	kind_row.add_child(_wf_status)
	var columns := HBoxContainer.new()
	columns.add_theme_constant_override("separation", 12)
	columns.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	card.add_child(columns)
	var list_col := VBoxContainer.new()
	list_col.custom_minimum_size = Vector2(240, 0)
	list_col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	columns.add_child(list_col)
	var list_scroll := ScrollContainer.new()
	list_scroll.custom_minimum_size = Vector2(240, 280)
	list_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	list_col.add_child(list_scroll)
	_wf_list = VBoxContainer.new()
	_wf_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_wf_list.add_theme_constant_override("separation", 4)
	list_scroll.add_child(_wf_list)
	var list_actions := _row(list_col)
	_btn(list_actions, "New", _wf_new)
	_btn(list_actions, "Duplicate", _wf_duplicate)
	var delete_btn := _btn(list_actions, "Delete", _wf_delete)
	_mark_danger(delete_btn)
	var edit_col := VBoxContainer.new()
	edit_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	edit_col.add_theme_constant_override("separation", 6)
	columns.add_child(edit_col)
	_wf_name = _field(edit_col, "Name", false, 360)
	_wf_name.text_changed.connect(_wf_touch_line)
	_wf_name.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var body_label := Label.new()
	body_label.text = "Prompt text"
	body_label.add_theme_color_override("font_color", Art.MUTED)
	edit_col.add_child(body_label)
	_wf_body = TextEdit.new()
	_wf_body.custom_minimum_size = Vector2(0, 280)
	_wf_body.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	_wf_body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_wf_body.text_changed.connect(_wf_touch_body)
	edit_col.add_child(_wf_body)
	var actions := _row(edit_col)
	_btn(actions, "Save", _wf_save)
	_btn(actions, "Use this one", _wf_use)
	_btn(actions, "Revert", _wf_revert)
	_wf_dirty = Label.new()
	_wf_dirty.add_theme_color_override("font_color", Art.WARN)
	actions.add_child(_wf_dirty)
	_status_line(card)
	_select_wf_kind(_wf_kind)
	_fill_wf()


func _select_wf_kind(kind: String) -> void:
	if not is_instance_valid(_wf_kind_btn):
		return
	_filling = true
	for i in _wf_kind_btn.item_count:
		if str(_wf_kind_btn.get_item_metadata(i)) == kind:
			_wf_kind_btn.select(i)
			break
	_filling = false


func _on_wf_kind(_index: int) -> void:
	if _filling or not is_instance_valid(_wf_kind_btn):
		return
	var kind := str(_chosen(_wf_kind_btn))
	if kind == "" or kind == _wf_kind:
		return
	if not await _wf_discard_ok():
		_select_wf_kind(_wf_kind)
		return
	_wf_kind = kind
	_wf_sel = ""
	_fill_wf()


func _on_wf_active(index: int) -> void:
	if _filling or not is_instance_valid(_wf_active):
		return
	var id := str(_wf_active.get_item_metadata(index))
	if id == "" or id == str(_wf_section().get("active", "")):
		return
	if not await _wf_discard_ok():
		_fill_wf()
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/active", {"kind": _wf_kind, "id": id})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		_fill_wf()
		return
	_say("Prompt switched. It applies to the next generation.")
	_load_prompts(_token)


func _fill_wf() -> void:
	_wf_ensure_sel()
	var section := _wf_section()
	var presets := _arr(section.get("presets", []))
	var active_id := str(section.get("active", ""))
	if is_instance_valid(_wf_active):
		_filling = true
		_wf_active.clear()
		var pick := 0
		var index := 0
		for preset in presets:
			if typeof(preset) != TYPE_DICTIONARY:
				continue
			_add_opt(_wf_active, str(preset.get("name", "Untitled")), str(preset.get("id", "")))
			if str(preset.get("id", "")) == active_id:
				pick = index
			index += 1
		if _wf_active.item_count > 0:
			_wf_active.select(pick)
		_filling = false
	if is_instance_valid(_wf_list):
		_wipe(_wf_list)
		if presets.is_empty():
			_wf_list.add_child(_wrap("No prompts yet. Press New.", Art.MUTED))
		for preset in presets:
			if typeof(preset) != TYPE_DICTIONARY:
				continue
			var id := str(preset.get("id", ""))
			var label := str(preset.get("name", "Untitled"))
			if id == active_id:
				label += "  · in use"
			if bool(preset.get("builtin", false)):
				label += "  · built-in"
			var button := _btn(_wf_list, label, _wf_pick.bind(id))
			button.alignment = HORIZONTAL_ALIGNMENT_LEFT
			var ink := Art.SKULL if id == _wf_sel else Art.BONE
			button.add_theme_color_override("font_color", ink)
	var current := _wf_current()
	_filling = true
	if is_instance_valid(_wf_name):
		_wf_name.text = str(current.get("name", ""))
	if is_instance_valid(_wf_body):
		_wf_body.text = str(current.get("body", ""))
	_wf_clean_body = str(current.get("body", ""))
	_filling = false
	_wf_mark()
	if is_instance_valid(_wf_status):
		var active: Dictionary = {}
		for preset in presets:
			if typeof(preset) == TYPE_DICTIONARY and str(preset.get("id", "")) == active_id:
				active = _dict(preset)
				break
		if active.is_empty():
			_wf_status.text = "nothing selected"
		else:
			_wf_status.text = "models are being sent “%s”" % str(active.get("name", ""))


func _wf_is_dirty() -> bool:
	var current := _wf_current()
	if current.is_empty():
		return false
	var name := _wf_name.text if is_instance_valid(_wf_name) else ""
	var body := _wf_body.text if is_instance_valid(_wf_body) else ""
	return name != str(current.get("name", "")) or body != _wf_clean_body


func _wf_mark() -> void:
	if _filling or not is_instance_valid(_wf_dirty):
		return
	_wf_dirty.text = "unsaved changes" if _wf_is_dirty() else ""


func _wf_touch_line(_text: String) -> void:
	_wf_mark()


func _wf_touch_body() -> void:
	_wf_mark()


func _wf_discard_ok() -> bool:
	if not _wf_is_dirty():
		return true
	if desk == null:
		return true
	return await desk.confirm("Discard changes?", "Discard your unsaved changes to this prompt?", "Discard", "Keep editing")


func _wf_pick(id: String) -> void:
	if id == _wf_sel:
		return
	if not await _wf_discard_ok():
		return
	_wf_sel = id
	_fill_wf()


func _wf_save() -> void:
	var current := _wf_current()
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/save", {
		"kind": _wf_kind,
		"id": str(current.get("id", "")),
		"name": _wf_name.text if is_instance_valid(_wf_name) else "",
		"body": _wf_body.text if is_instance_valid(_wf_body) else "",
	})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	if str(res.json.get("id", "")) != "":
		_wf_sel = str(res.json.get("id", ""))
	_say("Saved.")
	_load_prompts(_token)


func _wf_new() -> void:
	if not await _wf_discard_ok():
		return
	if desk == null:
		return
	var prompt_name: String = await desk.ask("New prompt", "e.g. Photoreal Motion")
	if prompt_name.strip_edges() == "":
		return
	var body := _wf_body.text if is_instance_valid(_wf_body) else ""
	if body.strip_edges() == "":
		body = "Describe what the model should write."
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/save", {
		"kind": _wf_kind,
		"name": prompt_name.strip_edges(),
		"body": body,
	})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_wf_sel = str(res.json.get("id", ""))
	_say("Created. Edit it and press Save.")
	_load_prompts(_token)


func _wf_duplicate() -> void:
	var current := _wf_current()
	if current.is_empty():
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/duplicate", {"kind": _wf_kind, "id": str(current.get("id", ""))})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_wf_sel = str(res.json.get("id", _wf_sel))
	_say("Duplicated.")
	_load_prompts(_token)


func _wf_delete() -> void:
	var current := _wf_current()
	if current.is_empty():
		return
	if desk and not await desk.confirm(
		"Delete prompt?",
		"Delete “%s”?\n\nThe prompt text is gone for good. Prompts are not recycled. Duplicate it first if you might want it back." % str(current.get("name", "")),
		"Delete it",
		"Keep it"
	):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/delete", {"kind": _wf_kind, "id": str(current.get("id", ""))})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_wf_sel = ""
	_say("Deleted.")
	_load_prompts(_token)


func _wf_use() -> void:
	var current := _wf_current()
	if current.is_empty():
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/active", {"kind": _wf_kind, "id": str(current.get("id", ""))})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("“%s” is now in use." % str(current.get("name", "")))
	_load_prompts(_token)


func _wf_revert() -> void:
	_fill_wf()


# ── Spawning Pool ────────────────────────────────────────────────────

func _load_spawning(token: int) -> void:
	_busy(true, "Loading the pool…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/recycle")
	if not _alive(token):
		return
	_busy(false)
	_reset_body()
	if not res.ok:
		var card := _card("The Spawning Pool", "")
		card.add_child(_wrap(str(res.error), Art.DANGER))
		_status_line(card)
		return
	_pool_items = _arr(res.json.get("items", []))
	var live := {}
	for item in _pool_items:
		if typeof(item) == TYPE_DICTIONARY:
			live[str(item.get("id", ""))] = true
	for key in _pool_sel.keys():
		if not live.has(key):
			_pool_sel.erase(key)
	_paint_pool(_dict(res.json.get("stats", {})))
	var made := 0
	for item in _pool_items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		_pool_row(item)
		made += 1
		if made % 40 == 0:
			await get_tree().process_frame
			if not _alive(token) or not is_instance_valid(_pool_host):
				return
	if _pool_items.is_empty() and is_instance_valid(_pool_host):
		_pool_host.add_child(_wrap("Nothing here. Destroyed pictures wait in this pool before they go for good.", Art.MUTED))
	_pool_paint()


func _paint_pool(stats: Dictionary) -> void:
	var card := _card("The Spawning Pool", "Everything you destroy sinks here first. Bring it back to where it came from, or send it under for good. Anything left past the keep window dissolves on its own.")
	var keep := _row(card)
	var days_box := VBoxContainer.new()
	var days_label := Label.new()
	days_label.text = "Keep for"
	days_label.add_theme_font_size_override("font_size", 12)
	days_label.add_theme_color_override("font_color", Art.MUTED)
	days_box.add_child(days_label)
	_pool_days = SpinBox.new()
	_pool_days.min_value = 1
	_pool_days.max_value = 365
	_pool_days.step = 1
	var days := _int(stats.get("keep_days"), 7)
	if days < 1:
		days = 7
	_pool_days.value = days
	days_box.add_child(_pool_days)
	keep.add_child(days_box)
	keep.add_child(_wrap("days", Art.MUTED))
	_btn(keep, "Save", _pool_save_days)
	_pool_stats = Label.new()
	_pool_stats.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_pool_stats.add_theme_color_override("font_color", Art.MUTED)
	keep.add_child(_pool_stats)
	if _pool_items.is_empty():
		_pool_stats.text = "the pool is empty"
	else:
		var line := "%d waiting · %s" % [_int(stats.get("count", _pool_items.size())), _size(stats.get("bytes", 0))]
		if _int(stats.get("expiring_soon")) > 0:
			line += " · %d dissolve within a day" % _int(stats.get("expiring_soon"))
		_pool_stats.text = line
	var actions := _row(card)
	_btn(actions, "Refresh", _pool_refresh)
	_btn(actions, "Select all", _pool_all)
	_btn(actions, "Clear selection", _pool_clear)
	_btn(actions, "Restore selected", _pool_restore)
	var purge := _btn(actions, "Delete forever", _pool_purge)
	_mark_danger(purge)
	var drain := _btn(actions, "Drain the pool", _pool_drain)
	_mark_danger(drain)
	_pool_hint = Label.new()
	_pool_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_pool_hint.add_theme_color_override("font_color", Art.MUTED)
	card.add_child(_pool_hint)
	_pool_preview_name = Label.new()
	_pool_preview_name.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_pool_preview_name.add_theme_color_override("font_color", Art.SKULL)
	card.add_child(_pool_preview_name)
	_pool_preview = TextureRect.new()
	_pool_preview.custom_minimum_size = Vector2(280, 200)
	_pool_preview.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_pool_preview.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	card.add_child(_pool_preview)
	_pool_host = VBoxContainer.new()
	_pool_host.add_theme_constant_override("separation", 4)
	card.add_child(_pool_host)
	_pool_checks = {}
	_status_line(card)


func _pool_refresh() -> void:
	_load_spawning(_token)


func _pool_save_days() -> void:
	if not is_instance_valid(_pool_days):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/recycle/keep-days", {"days": int(_pool_days.value)})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Deleted pictures now wait %s days." % str(res.json.get("keep_days", int(_pool_days.value))))
	_load_spawning(_token)


func _pool_row(item: Dictionary) -> void:
	if not is_instance_valid(_pool_host):
		return
	var id := str(item.get("id", ""))
	var filename := str(item.get("filename", ""))
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	_pool_host.add_child(row)
	var box := CheckBox.new()
	box.button_pressed = _pool_sel.has(id)
	box.toggled.connect(_pool_check.bind(id))
	row.add_child(box)
	_pool_checks[id] = box
	var name := Button.new()
	name.text = filename
	name.alignment = HORIZONTAL_ALIGNMENT_LEFT
	name.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	name.pressed.connect(_pool_pick.bind(id))
	row.add_child(name)
	var home := str(item.get("original_path", "")).replace("\\", "/")
	var short := home
	var parts := home.split("/outputs/")
	if parts.size() > 1:
		short = str(parts[parts.size() - 1])
	var where := Label.new()
	where.text = short
	where.tooltip_text = home
	where.custom_minimum_size = Vector2(180, 0)
	where.clip_text = true
	where.add_theme_color_override("font_color", Art.MUTED)
	row.add_child(where)
	var when := Label.new()
	when.text = _when(item.get("deleted_at"))
	when.add_theme_color_override("font_color", Art.MUTED)
	row.add_child(when)
	var left := _int(item.get("days_left"))
	var remain := Label.new()
	remain.text = "%d day%s left" % [left, "" if left == 1 else "s"]
	remain.add_theme_color_override("font_color", Art.WARN if left <= 1 else Art.MUTED)
	row.add_child(remain)
	var size := Label.new()
	size.text = _size(item.get("size", 0))
	size.add_theme_color_override("font_color", Art.MUTED)
	row.add_child(size)
	_btn(row, "Preview", _pool_preview_item.bind(id, filename))


func _pool_check(on: bool, id: String) -> void:
	if on:
		_pool_sel[id] = true
	else:
		_pool_sel.erase(id)
	_pool_paint()


func _pool_pick(id: String) -> void:
	var ctrl := Input.is_key_pressed(KEY_CTRL) or Input.is_key_pressed(KEY_META)
	if not ctrl:
		var only := not _pool_sel.has(id) or _pool_sel.size() > 1
		_pool_sel.clear()
		if only:
			_pool_sel[id] = true
	elif _pool_sel.has(id):
		_pool_sel.erase(id)
	else:
		_pool_sel[id] = true
	_pool_paint()


func _pool_paint() -> void:
	for id in _pool_checks.keys():
		var box: CheckBox = _pool_checks[id]
		if is_instance_valid(box):
			box.set_pressed_no_signal(_pool_sel.has(id))
	if is_instance_valid(_pool_hint):
		if _pool_sel.is_empty():
			_pool_hint.text = "Click a name to select it. Ctrl-click adds to the selection."
		else:
			_pool_hint.text = "%d selected" % _pool_sel.size()


func _pool_all() -> void:
	for item in _pool_items:
		if typeof(item) == TYPE_DICTIONARY:
			_pool_sel[str(item.get("id", ""))] = true
	_pool_paint()


func _pool_clear() -> void:
	_pool_sel.clear()
	_pool_paint()


func _pool_ids() -> Array:
	var ids: Array = []
	for key in _pool_sel.keys():
		ids.append(str(key))
	return ids


func _pool_restore() -> void:
	var ids := _pool_ids()
	if ids.is_empty():
		_say("Pick something to restore.", true)
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/recycle/restore", {"ids": ids})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	var errors := _arr(res.json.get("errors", []))
	_say("Restored %s." % str(res.json.get("count", 0)), not errors.is_empty())
	if not errors.is_empty():
		var lines: PackedStringArray = []
		for err in errors:
			lines.append(str(err))
		_say("\n".join(lines), true)
	_pool_sel.clear()
	_load_spawning(_token)


func _pool_purge() -> void:
	var ids := _pool_ids()
	if ids.is_empty():
		_say("Pick something to delete.", true)
		return
	var n := ids.size()
	if desk and not await desk.confirm(
		"Destroy for good?",
		"Destroy %d picture%s for good?\n\nThey leave the pool permanently. There is no step after this one." % [n, "" if n == 1 else "s"],
		"Destroy them",
		"Keep them"
	):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/recycle/purge", {"ids": ids})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Destroyed %s." % str(res.json.get("count", 0)))
	_pool_sel.clear()
	_load_spawning(_token)


func _pool_drain() -> void:
	if _pool_items.is_empty():
		_say("The pool is already empty.")
		return
	var n := _pool_items.size()
	if desk == null or not await desk.confirm_slide(
		"Drain the Spawning Pool?",
		"Drain the pool? All %d picture%s go for good.\n\nThis empties the only safety net you have. There is nothing after it." % [n, "" if n == 1 else "s"]
	):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/recycle/empty", {})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Emptied — %s destroyed." % str(res.json.get("count", 0)))
	_pool_sel.clear()
	_load_spawning(_token)


func _pool_preview_item(id: String, filename: String) -> void:
	if _video_name(filename):
		if is_instance_valid(_pool_preview):
			_pool_preview.texture = null
		if is_instance_valid(_pool_preview_name):
			_pool_preview_name.text = "%s — video playback stays in the browser." % filename
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/recycle/file?id=" + id.uri_encode(), null, true, 60.0)
	if not is_inside_tree() or _pane != "spawning":
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	var image := Image.new()
	var ext := filename.get_extension().to_lower()
	var err := ERR_FILE_UNRECOGNIZED
	var bytes: PackedByteArray = res.bytes
	if ext == "png":
		err = image.load_png_from_buffer(bytes)
	elif ext == "jpg" or ext == "jpeg":
		err = image.load_jpg_from_buffer(bytes)
	elif ext == "webp":
		err = image.load_webp_from_buffer(bytes)
	if err != OK:
		_say("Could not preview %s." % filename, true)
		return
	if is_instance_valid(_pool_preview):
		_pool_preview.texture = ImageTexture.create_from_image(image)
	if is_instance_valid(_pool_preview_name):
		_pool_preview_name.text = filename


# ── Users ────────────────────────────────────────────────────────────

func _load_people(token: int) -> void:
	_busy(true, "Loading users…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/people")
	if not _alive(token):
		return
	_busy(false)
	_reset_body()
	if not res.ok:
		var card := _card("Users", "")
		card.add_child(_wrap(str(res.error), Art.DANGER))
		_status_line(card)
		return
	_paint_people(res.json)


func _paint_people(data: Dictionary) -> void:
	var feats := _dict(data.get("features", {}))
	_people_feats = feats.keys()
	var card := _card("Users", "Each user gets their own folder and gallery. Ticked services share the owner's data.")
	for user in _arr(data.get("users", [])):
		if typeof(user) != TYPE_DICTIONARY:
			continue
		var own := str(user.get("role", "")) == "owner"
		var uid := str(user.get("id", ""))
		var name := str(user.get("username", ""))
		var head := "%s  ·  %s" % [name, str(user.get("role", ""))]
		if bool(user.get("disabled", false)):
			head += "  ·  disabled"
		card.add_child(_wrap(head, Art.SKULL))
		if own:
			card.add_child(_wrap("everything", Art.MUTED))
			continue
		card.add_child(_wrap("Always on: Quick Conjure, Gallery, Shared, own Queue. Also allow:", Art.MUTED))
		var boxes: Array = []
		var row := _row(card)
		var enabled: Array = _arr(user.get("features", []))
		for key in feats.keys():
			var spec := _dict(feats[key])
			var box := CheckBox.new()
			var label := str(spec.get("label", key))
			if str(spec.get("warning", "")) != "":
				label += "  !"
				box.tooltip_text = str(spec.get("warning", ""))
			box.text = label
			box.set_meta("feat", str(key))
			box.button_pressed = enabled.has(key)
			boxes.append(box)
			box.toggled.connect(_save_feats.bind(uid, boxes))
			row.add_child(box)
		var actions := _row(card)
		var disabled_now := bool(user.get("disabled", false))
		_btn(actions, "Enable" if disabled_now else "Disable", _person_toggle.bind(uid, disabled_now))
		_btn(actions, "Set password", _person_password.bind(uid))
		var delete_btn := _btn(actions, "Delete", _person_delete.bind(uid, name))
		_mark_danger(delete_btn)
	var add := _card("Add a user", "The password is temporary. They can change it after they sign in.")
	var add_row := _row(add)
	var name_edit := _field(add_row, "Username", false, 180)
	var pw_edit := _field(add_row, "Temporary password", true, 220)
	pw_edit.placeholder_text = "8 or more characters"
	var add_msg := Label.new()
	add_msg.add_theme_color_override("font_color", Art.DANGER)
	_btn(add_row, "Create", _add_person.bind(name_edit, pw_edit, add_msg))
	add.add_child(add_msg)
	var rules := _card("Rules", "How many pictures one user may have waiting at once.")
	var rules_row := _row(rules)
	var cap_box := VBoxContainer.new()
	var cap_label := Label.new()
	cap_label.text = "Waiting at once"
	cap_label.add_theme_font_size_override("font_size", 12)
	cap_label.add_theme_color_override("font_color", Art.MUTED)
	cap_box.add_child(cap_label)
	var cap := SpinBox.new()
	cap.min_value = 1
	cap.max_value = 500
	cap.step = 1
	cap.value = _int(_dict(data.get("settings", {})).get("max_queued_per_user"), 1)
	cap_box.add_child(cap)
	rules_row.add_child(cap_box)
	_btn(rules_row, "Save rules", _save_rules.bind(cap))
	_status_line(rules)


func _save_feats(_on: bool, uid: String, boxes: Array) -> void:
	var picked: Array = []
	for box in boxes:
		if is_instance_valid(box) and box.button_pressed:
			picked.append(str(box.get_meta("feat")))
	var res: Dictionary = await ForgeApi.request("PUT", "/api/people/%s" % uid.uri_encode(), {"features": picked})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Saved.")


func _person_toggle(uid: String, disabled_now: bool) -> void:
	var res: Dictionary = await ForgeApi.request("PUT", "/api/people/%s" % uid.uri_encode(), {"disabled": not disabled_now})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_load_people(_token)


func _person_password(uid: String) -> void:
	if desk == null:
		return
	var password: String = await desk.ask("New password", "8 or more characters", true)
	if password == "":
		return
	var res: Dictionary = await ForgeApi.request("PUT", "/api/people/%s" % uid.uri_encode(), {"password": password})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Password set. They are signed out.")


func _person_delete(uid: String, username: String) -> void:
	if desk and not await desk.confirm(
		"Delete this account?",
		"Delete the account “%s”?\n\nTheir pictures are kept on disk. The folder is renamed to _deleted-…" % username,
		"Delete",
		"Keep"
	):
		return
	var res: Dictionary = await ForgeApi.request("DELETE", "/api/people/%s" % uid.uri_encode())
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Account deleted.")
	_load_people(_token)


func _add_person(name_edit: LineEdit, pw_edit: LineEdit, msg: Label) -> void:
	var username := name_edit.text.strip_edges() if is_instance_valid(name_edit) else ""
	var password := pw_edit.text if is_instance_valid(pw_edit) else ""
	var res: Dictionary = await ForgeApi.request("POST", "/api/people", {"username": username, "password": password})
	if not is_inside_tree():
		return
	if not res.ok:
		if is_instance_valid(msg):
			msg.text = str(res.error)
		_say(str(res.error), true)
		return
	_say("User created.")
	_load_people(_token)


func _save_rules(spin: SpinBox) -> void:
	var res: Dictionary = await ForgeApi.request("PUT", "/api/people/settings", {"max_queued_per_user": int(spin.value)})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_say("Saved.")


# ── Storage pane ─────────────────────────────────────────────────────

func _load_storage(token: int) -> void:
	_storage_gen += 1
	var gen := _storage_gen
	var quiet := _measure_poll
	if not quiet:
		_busy(true, "Loading storage…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/storage/targets")
	if gen != _storage_gen or not _alive(token):
		return
	if not quiet:
		_busy(false)
	_reset_body()
	if not res.ok:
		var card := _card("Storage", "")
		card.add_child(_wrap(str(res.error), Art.DANGER))
		_status_line(card)
		_measure_poll = false
		return
	_paint_storage(res.json)


func _paint_storage(data: Dictionary) -> void:
	var card := _card("Storage", "Move where The Forge keeps its files. It copies everything, checks it, then switches over. The queue is held while a move runs.")
	_status_line(card)
	var state := _dict(data.get("state", {}))
	if not bool(state.get("active", false)) and bool(state.get("show", false)) and (bool(state.get("failed", false)) or bool(state.get("cancelled", false))):
		var warn := _card("The last move", str(state.get("message", "")))
		var title := "The last move was cancelled." if bool(state.get("cancelled", false)) else "The last move did not finish."
		warn.add_child(_wrap(title, Art.WARN))
		warn.add_child(_wrap("%s  →  %s" % [str(state.get("src", "")), str(state.get("dst", ""))], Art.MUTED))
		_btn(warn, "Run it again", _rerun_move.bind(state))
	var measuring := false
	for target in _arr(data.get("targets", [])):
		if typeof(target) != TYPE_DICTIONARY:
			continue
		if bool(target.get("measuring", false)):
			measuring = true
		var block := _card(str(target.get("label", "Folder")), str(target.get("blurb", "")))
		block.add_child(_wrap(str(target.get("path", "")), Art.BONE))
		var meta: PackedStringArray = []
		if bool(target.get("measuring", false)):
			meta.append("measuring…")
		elif target.get("bytes", null) != null:
			meta.append("%s  ·  %d files" % [_gb(target.get("bytes")), _int(target.get("files"))])
		else:
			meta.append("size unknown")
		if target.get("free", null) != null:
			meta.append("%s %s free of %s" % [str(target.get("drive", "")), _gb(target.get("free")), _gb(target.get("total"))])
		if str(target.get("kind", "")) == "removable":
			meta.append("removable drive")
		if bool(target.get("is_link", false)):
			meta.append("this path is a link")
		if not bool(target.get("exists", true)):
			meta.append("folder missing")
		block.add_child(_wrap("  ·  ".join(meta), Art.MUTED))
		_btn(block, "Move…", _change_location.bind(target))
	_measure_poll = measuring and _open and _pane == "storage"


func _rerun_move(state: Dictionary) -> void:
	_start_move(
		str(state.get("target", "")),
		str(state.get("dst", "")),
		bool(state.get("delete_old", false)),
		bool(state.get("leave_link", false))
	)


func _change_location(target: Dictionary) -> void:
	_browsing = true
	var dest := await _pick_folder(str(target.get("path", "")), "Where should the %s live?" % str(target.get("label", "files")).to_lower())
	if dest == "":
		_browsing = false
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/storage/preflight", {"target": str(target.get("key", "")), "dest": dest}, false, 120.0)
	if not is_inside_tree():
		_browsing = false
		return
	if not res.ok:
		_browsing = false
		_say(str(res.error), true)
		return
	await _ask_move(str(target.get("label", "files")), res.json)
	_browsing = false
	if not _cm_yes:
		return
	var nested := bool(res.json.get("nested", false))
	var delete_old := false if nested else _cm_del.button_pressed
	var leave_link := false if nested else _cm_link.button_pressed
	_start_move(str(target.get("key", "")), str(res.json.get("dst", dest)), delete_old, leave_link)


# ── Decrees ──────────────────────────────────────────────────────────

## Forge API keys, Qwen start/stop/unload, preflight, resources (vault_engine.gd).
func _load_features(_token: int) -> void:
	var pane := FeaturesPane.new()
	pane.desk = desk
	_body.add_child(pane)


func _load_display(_token: int) -> void:
	_body.add_child(DisplayPane.new())


func _load_engines(_token: int) -> void:
	var room := EngineRoom.new()
	room.desk = desk
	_body.add_child(room)
	room.opened()


func _load_decrees(token: int) -> void:
	_busy(true, "Loading the record…")
	var events: Dictionary = await ForgeApi.request("GET", "/api/events?limit=250")
	var system: Dictionary = await ForgeApi.request("GET", "/api/settings/system")
	if not _alive(token):
		return
	_busy(false)
	_reset_body()
	_paint_record(events)
	_paint_decrees(system)


func _paint_record(events: Dictionary) -> void:
	var card := _card("The Record", "What the machine did to itself — VRAM freed, GPU bounced, engines recycled. Newest first.")
	var row := _row(card)
	_btn(row, "Refresh", _decrees_refresh)
	_btn(row, "Clear the record", _clear_record)
	var hint := Label.new()
	hint.add_theme_color_override("font_color", Art.MUTED)
	row.add_child(hint)
	var log := TextEdit.new()
	log.editable = false
	log.custom_minimum_size = Vector2(0, 220)
	log.wrap_mode = TextEdit.LINE_WRAPPING_NONE
	card.add_child(log)
	if not events.ok:
		hint.text = ""
		log.text = str(events.error)
		return
	var items := _arr(events.json.get("items", []))
	hint.text = "%d entries" % items.size() if not items.is_empty() else "nothing recorded yet"
	if items.is_empty():
		log.text = "Nothing recorded yet. Free VRAM or finish a video and it will fill up."
		return
	var lines: PackedStringArray = []
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		var job := str(item.get("job", ""))
		var job_txt := " [%s]" % job if job != "" else ""
		lines.append("%s  %s%s  %s" % [
			_hms(item.get("ts")),
			_pad(str(item.get("kind", "?")).to_upper(), 5),
			job_txt,
			str(item.get("message", "")),
		])
	log.text = "\n".join(lines)


func _decrees_refresh() -> void:
	_load_decrees(_token)


func _clear_record() -> void:
	if desk and not await desk.confirm(
		"Clear the record?",
		"Clear the record? The history of VRAM frees and GPU bounces is lost.",
		"Clear it",
		"Keep it"
	):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/events/clear", {})
	if not is_inside_tree():
		return
	if not res.ok:
		_say(str(res.error), true)
		return
	_load_decrees(_token)


func _paint_decrees(system: Dictionary) -> void:
	var card := _card("Decrees", "Ask, slide, and the Hermes warning are saved on this computer. The GPU bounce is saved on The Forge and applies everywhere.")
	_decree_box(card, "Ask before destroying files", "delete_warn", true, "Destroy asks first.", "Files are destroyed without asking.")
	_decree_box(card, "Slide-to-cancel", "slide_cancel", true, "Cancel needs a slide to the end.", "Cancel buttons act instantly.")
	_decree_box(card, "Warn when Hermes holds the GPU", "hermes_gate", true, "Hermes is checked before a render.", "Renders start without checking Hermes.")
	var gpu := CheckBox.new()
	gpu.text = "Bounce GPU driver after video"
	gpu.tooltip_text = "After every video, reset the display driver, then recycle ComfyUI."
	var enabled := false
	if system.ok:
		for field in _arr(system.json.get("fields", [])):
			if typeof(field) == TYPE_DICTIONARY and str(field.get("key", "")) == "vram.gpu_reset.enabled":
				enabled = str(field.get("value", "")).to_lower() == "true"
	gpu.button_pressed = enabled
	gpu.toggled.connect(_save_gpu.bind(gpu))
	card.add_child(gpu)
	if system.ok:
		for field in _arr(system.json.get("fields", [])):
			if typeof(field) == TYPE_DICTIONARY and field.has("choices"):
				_choice_row(card, field)
	else:
		card.add_child(_wrap(str(system.error), Art.DANGER))
	_status_line(card)


## A setting with a list to pick from ("Krea 2 memory"). It is saved on The Forge at once.
func _choice_row(parent: Node, field: Dictionary) -> OptionButton:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	parent.add_child(row)
	var name_label := Label.new()
	name_label.text = str(field.get("label", ""))
	row.add_child(name_label)
	var pick := OptionButton.new()
	pick.tooltip_text = str(field.get("hint", ""))
	for pair in _arr(field.get("choices")):
		if typeof(pair) != TYPE_ARRAY or pair.size() < 2:
			continue
		pick.add_item(str(pair[1]))
		pick.set_item_metadata(pick.item_count - 1, str(pair[0]))
		if str(pair[0]) == str(field.get("value", "")):
			pick.select(pick.item_count - 1)
	pick.set_meta("saved", pick.selected)
	pick.item_selected.connect(_save_choice.bind(str(field.get("key", "")), name_label.text, pick))
	row.add_child(pick)
	return pick


func _save_choice(at: int, key: String, label: String, pick: OptionButton) -> void:
	pick.disabled = true
	var res: Dictionary = await ForgeApi.request("PUT", "/api/settings/system", {"values": {key: str(pick.get_item_metadata(at))}})
	if not is_instance_valid(pick):
		return
	pick.disabled = false
	if res.ok:
		pick.set_meta("saved", at)
	else:
		pick.select(int(pick.get_meta("saved")))      # put it back: The Forge is the truth
	if is_inside_tree():
		_say("%s: %s" % [label, pick.get_item_text(at)] if res.ok else str(res.error), not res.ok)


func _decree_box(parent: Node, label: String, key: String, default: bool, on_msg: String, off_msg: String) -> void:
	var box := CheckBox.new()
	box.text = label
	box.button_pressed = bool(ForgeApi.section_pref("decrees", key, default))
	box.toggled.connect(_set_decree.bind(key, on_msg, off_msg))
	parent.add_child(box)


func _set_decree(on: bool, key: String, on_msg: String, off_msg: String) -> void:
	ForgeApi.set_section_pref("decrees", key, on)
	_say(on_msg if on else off_msg)


func _save_gpu(on: bool, box: CheckBox) -> void:
	if is_instance_valid(box):
		box.disabled = true
	var res: Dictionary = await ForgeApi.request("PUT", "/api/settings/system", {"values": {"vram.gpu_reset.enabled": "true" if on else "false"}})
	if is_instance_valid(box):
		box.disabled = false
	if not is_inside_tree():
		return
	if not res.ok:
		if is_instance_valid(box):
			box.set_pressed_no_signal(not on)
		_say(str(res.error), true)
		return
	_say("GPU bounce on. It fires after each video." if on else "GPU bounce off.")


# ── Summon from this PC ──────────────────────────────────────────────────
## The model types the server knows (Auto first).
func _fill_local_types() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/downloads/local/types", null, false, 15.0)
	if not is_instance_valid(_dl_local_type) or not res.ok:
		return
	var types = res.json.get("types", [])
	if typeof(types) != TYPE_ARRAY or types.is_empty():
		return
	_dl_local_type.clear()
	for t in types:
		_add_opt(_dl_local_type, str(t.get("label", t.get("id", ""))), str(t.get("id", "auto")))
	_dl_local_type.select(0)


## Browse: on this PC the app's own file window; with a server on another PC,
## the server opens its chooser there (someone must sit at that PC).
func _pick_local(folder: bool) -> void:
	const LocalForge = preload("res://scripts/local_forge.gd")
	if LocalForge.is_local(ForgeApi.base_url):
		if _dl_local_dialog == null:
			_dl_local_dialog = FileDialog.new()
			_dl_local_dialog.access = FileDialog.ACCESS_FILESYSTEM
			_dl_local_dialog.use_native_dialog = true
			_dl_local_dialog.file_selected.connect(func(p: String) -> void: _dl_local.text = p)
			_dl_local_dialog.dir_selected.connect(func(p: String) -> void: _dl_local.text = p)
			add_child(_dl_local_dialog)
		_dl_local_dialog.file_mode = FileDialog.FILE_MODE_OPEN_DIR if folder else FileDialog.FILE_MODE_OPEN_FILE
		_dl_local_dialog.filters = PackedStringArray([] if folder else ["*.safetensors, *.gguf, *.ckpt, *.pt, *.pth, *.bin, *.onnx, *.sft ; Model files"])
		var downloads := OS.get_system_dir(OS.SYSTEM_DIR_DOWNLOADS)
		if downloads != "":
			_dl_local_dialog.current_dir = downloads
		_dl_local_dialog.popup_centered_ratio(0.6)
		return
	_dl_local_out.text = "The file window opens on the Forge PC…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/local/pick", {"folder": folder}, false, 620.0)
	if not is_instance_valid(_dl_local):
		return
	if res.ok and str(res.json.get("path", "")) != "":
		_dl_local.text = str(res.json["path"])
		_dl_local_out.text = ""
	else:
		_dl_local_out.text = "Nothing chosen. Type the path of the file on the Forge PC instead."


static func local_line(it: Dictionary) -> String:
	if str(it.get("skip", "")) != "":
		return "• %s: left where it is (%s)" % [it.get("filename", ""), it["skip"]]
	return "• %s → %s/   (%s)" % [it.get("filename", ""), it.get("subdir", ""), it.get("why", "")]


func _summon_local() -> void:
	var path := _dl_local.text.strip_edges()
	if path == "":
		_dl_local_out.text = "Type or choose a file or folder first."
		return
	var mtype := str(_chosen(_dl_local_type)) if _dl_local_type else "auto"
	_dl_local_out.text = "Reading the file…"
	var plan: Dictionary = await ForgeApi.request("POST", "/api/downloads/local", {"path": path, "type": mtype, "dry_run": true}, false, 60.0)
	if not is_instance_valid(_dl_local_out):
		return
	if not plan.ok:
		_dl_local_out.text = "Could not summon: " + str(plan.error)
		return
	var lines: Array = []
	var todo := 0
	for it in plan.json.get("items", []):
		lines.append(local_line(it))
		if str(it.get("skip", "")) == "":
			todo += 1
	if todo == 0:
		_dl_local_out.text = "Nothing to move.\n" + "\n".join(PackedStringArray(lines))
		return
	var text := "Move %d file(s) into %s?\n\n%s\n\nThe file is MOVED, not copied." % [todo, str(plan.json.get("models_root", "")), "\n".join(PackedStringArray(lines))]
	if desk and not await desk.confirm("Summon from this PC?", text, "Move", "Not now"):
		_dl_local_out.text = "Not moved."
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/downloads/local", {"path": path, "type": mtype}, false, 60.0)
	if not is_instance_valid(_dl_local_out):
		return
	if not res.ok:
		_dl_local_out.text = "Could not summon: " + str(res.error)
		return
	_dl_local_out.text = "Moving %d file(s). Progress is in the download list below." % int(res.json.get("queued", 0))
	_dl_local.text = ""
	_jobs_poll = true
	_refresh_jobs()
