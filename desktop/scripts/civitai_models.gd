extends Window
## Models on CivitAI, added with a link: no download. Only for the CivitAI box.

signal changed

const Art = preload("res://scripts/forge_art.gd")
const Ui = preload("res://scripts/ui_kit.gd")

var _link: LineEdit
var _add: Button
var _error: Label
var _cards: HFlowContainer
var _rows: Array = []
var _busy := false


func _init() -> void:
	title = "CivitAI models"
	size = Vector2i(720, 520)
	min_size = Vector2i(360, 300)
	visible = false
	close_requested.connect(hide)
	window_input.connect(func(event: InputEvent):
		if event.is_action_pressed("ui_cancel"):
			hide())
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	for side in ["left", "right", "top", "bottom"]:
		margin.add_theme_constant_override("margin_" + side, 14)
	add_child(margin)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 10)
	margin.add_child(col)
	var top := Ui.row(col)
	_link = Ui.line("https://civitai.com/models/…")
	_link.text_submitted.connect(func(_t): _send_link())
	top.add_child(_link)
	_add = Ui.primary(Ui.button("Add", _send_link))
	top.add_child(_add)
	_error = Ui.status_label()
	_error.add_theme_color_override("font_color", Art.DANGER)
	_error.visible = false
	col.add_child(_error)
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	col.add_child(scroll)
	_cards = Ui.flow(scroll)
	_cards.size_flags_horizontal = Control.SIZE_EXPAND_FILL


func open() -> void:
	_say("")
	popup_centered()
	_link.grab_focus()
	var res: Dictionary = await ForgeApi.request("GET", "/api/civitai/models", null, false, 30.0)
	if not is_inside_tree():
		return
	if res.ok:
		paint(res.json.get("models", []))
	else:
		_say(str(res.error))


func _say(text: String) -> void:
	_error.text = text
	_error.visible = text != ""


func _send_link() -> void:
	var link := _link.text.strip_edges()
	if link != "" and await _send("/api/civitai/models", {"link": link}):
		_link.clear()


func _send(path: String, body: Dictionary) -> bool:
	if _busy:
		return false
	_busy = true
	_add.disabled = true
	_say("")
	var res: Dictionary = await ForgeApi.request("POST", path, body, false, 120.0)
	_busy = false
	if not is_inside_tree():
		return false
	_add.disabled = false
	if not res.ok:
		_say(str(res.error))
		return false
	if res.json.has("model"):
		ForgeApi.notify(("Already in the list: " if bool(res.json.get("old", false)) else "Added: ") + str(res.json.model.get("title", "")))
	paint(res.json.get("models", []))
	changed.emit()
	return true


func paint(rows: Array) -> void:
	_rows = rows
	Ui.clear(_cards)
	for item in rows:
		if typeof(item) == TYPE_DICTIONARY:
			_cards.add_child(_card(item))


func _card(m: Dictionary) -> Control:
	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(320, 0)
	var box := StyleBoxFlat.new()
	box.bg_color = Color(1, 1, 1, 0.03)
	box.border_color = Color(1, 1, 1, 0.10)
	box.set_border_width_all(1)
	box.set_corner_radius_all(8)
	box.set_content_margin_all(10)
	panel.add_theme_stylebox_override("panel", box)
	var row := Ui.row(panel)
	var col := VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(col)
	var page := str(m.get("page", ""))
	var name_button := Button.new()
	name_button.flat = true
	name_button.text = str(m.get("title", ""))
	name_button.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	name_button.alignment = HORIZONTAL_ALIGNMENT_LEFT
	for state in ["normal", "hover", "pressed", "focus"]:
		name_button.add_theme_stylebox_override(state, StyleBoxEmpty.new())
	name_button.pressed.connect(func():
		if page.begins_with("https://civitai.com/"):
			OS.shell_open(page))
	col.add_child(name_button)
	var words := PackedStringArray()
	for w in m.get("words", []):
		words.append(str(w))
	var kind := "LoRA" if str(m.get("kind", "")) == "loras" else "Model"
	col.add_child(Ui.hint(kind if words.is_empty() else "%s · %s" % [kind, ", ".join(words)]))
	var remove := Ui.danger(Ui.button("✕", func():
		_send("/api/civitai/models/remove", {"kind": m.get("kind", ""), "name": m.get("name", "")})))
	remove.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	row.add_child(remove)
	return panel


func self_test() -> String:
	paint([
		{"kind": "loras", "name": "hat.safetensors", "title": "Big Hat v1", "words": ["big hat", "brim"], "page": "https://civitai.com/models/600"},
		{"kind": "diffusion_models", "name": "x.safetensors", "title": "A long model name that must go to a second line v2", "page": ""},
	])
	if _cards.get_child_count() != 2:
		return "civitai models: cards"
	paint([])
	return "" if _cards.get_child_count() == 0 else "civitai models: empty list"
