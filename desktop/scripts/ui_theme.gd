extends RefCounted

const BG := Color("0b0714")
const PANEL := Color("150e26")
const PANEL_2 := Color("1d1435")
const FIELD := Color("0d0819")
const TEXT := Color("ece6d9")
const MUTED := Color("9a8fb5")
const ACCENT := Color("8b5cf6")
const ACCENT_DIM := Color("5b3aa6")
const DANGER := Color("e5484d")
const OK := Color("9ae62b")
const LINE := Color("2e2048")


static func make() -> Theme:
	var theme := Theme.new()
	theme.default_font_size = 16
	var normal := _box(ACCENT, Color("a78bfa"))
	var hover := _box(Color("a78bfa"), Color("c4b5fd"))
	var pressed := _box(ACCENT_DIM, Color("a78bfa"))
	var disabled := _box(Color("2a1c4d"), LINE)
	var select := _box(PANEL_2, Color("4a2f7a"))
	var select_hover := _box(Color("2a1c4d"), ACCENT)
	var field := _box(FIELD, LINE)
	var field_focus := _box(FIELD, ACCENT)
	var panel := _box(PANEL, LINE, 8)
	panel.content_margin_left = 0
	panel.content_margin_right = 0
	panel.content_margin_top = 0
	panel.content_margin_bottom = 0

	_button(theme, "Button", normal, hover, pressed, disabled, Color("ffffff"))
	_button(theme, "OptionButton", select, select_hover, pressed, disabled, TEXT)
	var bare := _box(Color(0, 0, 0, 0), Color(0, 0, 0, 0), 0)
	_button(theme, "CheckBox", bare, bare, bare, bare, TEXT)
	theme.set_color("font_color", "CheckBox", TEXT)
	theme.set_color("font_hover_color", "CheckBox", TEXT)
	# The default box icons are dark grey: on this dark theme an empty box was
	# invisible. Drawn here so they are always clear: a violet outline when
	# empty, a filled green box with a dark tick when ticked.
	theme.set_icon("unchecked", "CheckBox", _tick_icon(false, Color("a78bfa")))
	theme.set_icon("checked", "CheckBox", _tick_icon(true, OK))
	theme.set_icon("unchecked_disabled", "CheckBox", _tick_icon(false, LINE))
	theme.set_icon("checked_disabled", "CheckBox", _tick_icon(true, MUTED))
	theme.set_icon("radio_unchecked", "CheckBox", _tick_icon(false, Color("a78bfa")))
	theme.set_icon("radio_checked", "CheckBox", _tick_icon(true, OK))
	theme.set_constant("h_separation", "CheckBox", 8)
	# Main action (one per area): bright green with dark ink, so it stands out.
	theme.set_type_variation("PrimaryButton", "Button")
	var p_normal := _box(OK, Color("c5f26f"))
	var p_hover := _box(Color("b5f04d"), Color("e4ffb0"))
	var p_pressed := _box(Color("6fa81f"), OK)
	p_normal.content_margin_left = 16
	p_normal.content_margin_right = 16
	p_hover.content_margin_left = 16
	p_hover.content_margin_right = 16
	p_pressed.content_margin_left = 16
	p_pressed.content_margin_right = 16
	_button(theme, "PrimaryButton", p_normal, p_hover, p_pressed, disabled, BG)
	theme.set_color("font_disabled_color", "PrimaryButton", MUTED)
	# Things that throw work away: dark with a red edge and red ink.
	theme.set_type_variation("DangerButton", "Button")
	_button(theme, "DangerButton", _box(Color("2a1220"), DANGER), _box(Color("3a1626"), Color("ff8a8e")), _box(Color("1d0c16"), DANGER), disabled, Color("ff9a9d"))
	# Small tool buttons (✕ on a picture, ▶ in a row): a quiet dark chip.
	theme.set_type_variation("ChipButton", "Button")
	var c_normal := _box(Color(0.08, 0.05, 0.14, 0.88), Color("4a2f7a"), 5)
	var c_hover := _box(Color("2a1c4d"), ACCENT, 5)
	for c in [c_normal, c_hover]:
		c.content_margin_left = 6
		c.content_margin_right = 6
		c.content_margin_top = 2
		c.content_margin_bottom = 2
	_button(theme, "ChipButton", c_normal, c_hover, c_hover, disabled, TEXT)
	theme.set_color("font_color", "Label", TEXT)
	theme.set_color("font_color", "LineEdit", TEXT)
	theme.set_color("font_placeholder_color", "LineEdit", MUTED)
	theme.set_color("caret_color", "LineEdit", ACCENT)
	theme.set_stylebox("normal", "LineEdit", field)
	theme.set_stylebox("focus", "LineEdit", field_focus)
	theme.set_stylebox("read_only", "LineEdit", field)
	theme.set_color("font_color", "TextEdit", TEXT)
	theme.set_color("font_placeholder_color", "TextEdit", MUTED)
	theme.set_color("caret_color", "TextEdit", ACCENT)
	theme.set_stylebox("normal", "TextEdit", field)
	theme.set_stylebox("focus", "TextEdit", field_focus)
	theme.set_stylebox("read_only", "TextEdit", field)
	theme.set_stylebox("panel", "Panel", panel)
	theme.set_stylebox("panel", "PanelContainer", panel)
	theme.set_color("font_color", "ItemList", TEXT)
	theme.set_color("font_hovered_color", "ItemList", TEXT)
	theme.set_color("font_selected_color", "ItemList", TEXT)
	theme.set_stylebox("panel", "ItemList", field)
	theme.set_stylebox("hovered", "ItemList", hover)
	theme.set_stylebox("selected", "ItemList", _box(ACCENT, ACCENT, 4))
	theme.set_stylebox("cursor", "ItemList", _box(ACCENT_DIM, ACCENT, 4))
	theme.set_stylebox("background", "ProgressBar", _box(FIELD, LINE, 4))
	var fill := _box(OK, OK, 4)
	theme.set_stylebox("fill", "ProgressBar", fill)
	theme.set_color("font_color", "ProgressBar", TEXT)
	return theme


static func _button(theme: Theme, kind: String, normal: StyleBox, hover: StyleBox, pressed: StyleBox, disabled: StyleBox, ink: Color) -> void:
	theme.set_stylebox("normal", kind, normal)
	theme.set_stylebox("hover", kind, hover)
	theme.set_stylebox("pressed", kind, pressed)
	theme.set_stylebox("disabled", kind, disabled)
	theme.set_stylebox("focus", kind, hover)
	theme.set_color("font_color", kind, ink)
	theme.set_color("font_hover_color", kind, ink)
	theme.set_color("font_pressed_color", kind, ink)
	theme.set_color("font_disabled_color", kind, MUTED)
	theme.set_color("font_focus_color", kind, ink)


## An 18 px tick box drawn in code: outline when empty, filled + tick when on.
static func _tick_icon(on: bool, color: Color) -> ImageTexture:
	var n := 18
	var img := Image.create(n, n, false, Image.FORMAT_RGBA8)
	img.fill(Color(0, 0, 0, 0))
	for y in n:
		for x in n:
			var edge := x < 2 or y < 2 or x >= n - 2 or y >= n - 2
			var corner := (x < 2 or x >= n - 2) and (y < 2 or y >= n - 2)
			if corner:
				continue
			if on:
				img.set_pixel(x, y, color)
			elif edge:
				img.set_pixel(x, y, color)
	if on:
		var ink := Color("0b0714")
		var pts: Array = []
		for i in 5:
			pts.append(Vector2i(4 + i, 8 + i))
		for i in 8:
			pts.append(Vector2i(8 + i, 12 - i))
		for p in pts:
			for d in [Vector2i(0, 0), Vector2i(0, 1), Vector2i(1, 0)]:
				var q: Vector2i = p + d
				if q.x >= 0 and q.y >= 0 and q.x < n and q.y < n:
					img.set_pixelv(q, ink)
	return ImageTexture.create_from_image(img)


static func _box(fill: Color, border: Color, radius := 6) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = fill
	box.border_color = border
	box.set_border_width_all(1)
	box.set_corner_radius_all(radius)
	box.content_margin_left = 10
	box.content_margin_right = 10
	box.content_margin_top = 6
	box.content_margin_bottom = 6
	return box
