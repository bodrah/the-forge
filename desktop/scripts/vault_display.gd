extends VBoxContainer
## Settings ▸ "Text & display": text size, font, bold text. For people who see
## poorly. Each change is used at once and saved on this computer.

const UI = preload("res://scripts/ui_kit.gd")
const Display = preload("res://scripts/ui_display.gd")

var _size_now: Label
var _size_buttons: Dictionary = {}
var _font: OptionButton
var _bold: CheckBox
var _preview: Label


func _ready() -> void:
	add_theme_constant_override("separation", 12)
	# ── Text size ──
	var s := UI.section(self, "Text size")
	s.add_child(UI.hint("Makes everything bigger together: text, buttons, spacing and pictures, like zoom in a web browser. The layout keeps its shape. Keys, anywhere in the app: Ctrl and + = bigger, Ctrl and - = smaller, Ctrl and 0 = back to 100 %."))
	var r := UI.row(s)
	r.add_child(UI.button("A-  Smaller", func() -> void: _set_zoom(Display.step(Display.zoom(), -1))))
	_size_now = Label.new()
	_size_now.custom_minimum_size = Vector2(80, 0)
	_size_now.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	r.add_child(_size_now)
	r.add_child(UI.primary(UI.button("A+  Bigger", func() -> void: _set_zoom(Display.step(Display.zoom(), 1)))))
	var chips := UI.flow(s)
	for z in Display.ZOOMS:
		var b := UI.chip(UI.button(Display.zoom_text(z), _set_zoom.bind(float(z))))
		chips.add_child(b)
		_size_buttons[float(z)] = b
	# ── Font ──
	var f := UI.section(self, "Font")
	f.add_child(UI.hint("Fonts that are easy to read, from this computer. Atkinson Hyperlegible is made for low vision: install it (free) and it shows in this list."))
	_font = OptionButton.new()
	_font.custom_minimum_size = Vector2(320, 0)
	_font.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	for c in Display.choices():
		_font.add_item(str(c[0]))
		_font.set_item_metadata(_font.item_count - 1, str(c[1]))
	_font.item_selected.connect(_on_font)
	f.add_child(_font)
	_bold = CheckBox.new()
	_bold.text = "Bold text (thicker letters)"
	_bold.toggled.connect(func(on: bool) -> void:
		Display.set_and_apply(get_tree(), "bold", on)
		_paint())
	f.add_child(_bold)
	_preview = Label.new()
	_preview.text = "Preview: The quick brown fox jumps over the lazy dog. 0123456789"
	_preview.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	f.add_child(_preview)
	# ── Back to normal ──
	var n := UI.section(self, "Back to normal")
	n.add_child(UI.hint("Text size 100 %, the normal font, no bold."))
	UI.row(n).add_child(UI.button("Use the normal look", _reset))
	_paint()


func _set_zoom(z: float) -> void:
	Display.set_and_apply(get_tree(), "zoom", z)
	_paint()


func _on_font(index: int) -> void:
	Display.set_and_apply(get_tree(), "font", str(_font.get_item_metadata(index)))
	_paint()


func _reset() -> void:
	ForgeApi.set_section_pref(Display.SECTION, "font", "")
	ForgeApi.set_section_pref(Display.SECTION, "bold", false)
	Display.set_and_apply(get_tree(), "zoom", 1.0)
	_paint()


func _paint() -> void:
	var z := Display.zoom()
	_size_now.text = Display.zoom_text(z)
	for key in _size_buttons:
		(_size_buttons[key] as Button).disabled = is_equal_approx(float(key), z)
	var want := Display.font_name()
	for i in _font.item_count:
		if str(_font.get_item_metadata(i)) == want:
			_font.select(i)
			break
	_bold.set_pressed_no_signal(Display.bold())
