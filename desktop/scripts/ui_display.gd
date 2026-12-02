extends RefCounted
## Text size and font, for people who see poorly. Settings ▸ "Text & display",
## the login screen, and keys anywhere in the app.
##
## Text size zooms the WHOLE app together (text, buttons, spacing, pictures),
## like zoom in a web browser. So the layout keeps its shape: nothing gets
## squeezed, nothing overlaps. The default (100 %, the normal font) stays as it was.
## Keys: Ctrl and + = bigger, Ctrl and - = smaller, Ctrl and 0 = back to 100 %.

const SECTION := "display"
const ZOOMS := [1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]
## Fonts that are easy to read. Only the ones on this computer are offered
## (Atkinson Hyperlegible is made for low vision: install it and it shows here).
const EASY_FONTS := [
	"Atkinson Hyperlegible Next", "Atkinson Hyperlegible", "Verdana", "Tahoma",
	"Segoe UI", "Arial", "Calibri", "Trebuchet MS", "Century Gothic", "Georgia",
	"Comic Sans MS", "Lexend", "OpenDyslexic", "Noto Sans", "DejaVu Sans",
	"Ubuntu", "Liberation Sans", "Cantarell",
]
const DEFAULT_LABEL := "The Forge's font (normal)"

static var _default_font: Font = null


static func zoom() -> float:
	return clampf(float(ForgeApi.section_pref(SECTION, "zoom", 1.0)), ZOOMS[0], ZOOMS[-1])


static func font_name() -> String:
	return str(ForgeApi.section_pref(SECTION, "font", ""))


static func bold() -> bool:
	return bool(ForgeApi.section_pref(SECTION, "bold", false))


static func zoom_text(z: float) -> String:
	return "%d %%" % int(round(z * 100.0))


## The next size up (+1) or down (-1) from z.
static func step(z: float, direction: int) -> float:
	var best := 0
	for i in ZOOMS.size():
		if absf(float(ZOOMS[i]) - z) < absf(float(ZOOMS[best]) - z):
			best = i
	return float(ZOOMS[clampi(best + direction, 0, ZOOMS.size() - 1)])


## [label, font name] for the font list. "" = the normal font.
static func choices() -> Array:
	var installed := {}
	for f in OS.get_system_fonts():
		installed[str(f).to_lower()] = str(f)
	var out: Array = [[DEFAULT_LABEL, ""]]
	for f in EASY_FONTS:
		var key := str(f).to_lower()
		if installed.has(key):
			out.append([installed[key], installed[key]])
	var saved := font_name()
	if saved != "" and not out.any(func(c): return str(c[1]) == saved):
		out.append([saved, saved])
	return out


## The font to use: null = the normal font, unchanged.
static func make_font(name: String, heavy: bool) -> Font:
	if _default_font == null:
		_default_font = ThemeDB.fallback_font
	if name != "":
		var sf := SystemFont.new()
		sf.font_names = PackedStringArray([name])
		sf.allow_system_fallback = true      # signs and emoji the font lacks
		if heavy:
			sf.font_weight = 700
		return sf
	if heavy:
		var fv := FontVariation.new()
		fv.base_font = _default_font
		fv.variation_embolden = 0.7
		return fv
	return null


## Use the saved size and font now, on this window and its theme.
static func apply(win: Window, theme: Theme) -> void:
	if win == null:
		return
	win.content_scale_factor = zoom()
	var font := make_font(font_name(), bold())
	if theme:
		theme.default_font = font
	ThemeDB.fallback_font = font if font else _default_font


## Save one setting and use it at once (the main window and its theme).
static func set_and_apply(tree: SceneTree, key: String, value) -> void:
	ForgeApi.set_section_pref(SECTION, key, value)
	apply_tree(tree)


static func apply_tree(tree: SceneTree) -> void:
	if tree == null:
		return
	var theme: Theme = null
	var scene := tree.current_scene
	if scene is Control:
		theme = (scene as Control).theme
	apply(tree.root, theme)
	tree.root.propagate_notification(Control.NOTIFICATION_THEME_CHANGED)


## Ctrl and + / - / 0. Returns true when the key was one of them (then it is used up).
static func handle_key(tree: SceneTree, event: InputEvent) -> bool:
	var k := event as InputEventKey
	if k == null or not k.pressed or k.echo or not (k.ctrl_pressed or k.meta_pressed):
		return false
	var z := zoom()
	match k.keycode:
		KEY_EQUAL, KEY_PLUS, KEY_KP_ADD:
			z = step(z, 1)
		KEY_MINUS, KEY_KP_SUBTRACT:
			z = step(z, -1)
		KEY_0, KEY_KP_0:
			z = 1.0
		_:
			return false
	set_and_apply(tree, "zoom", z)
	ForgeApi.notify("Text size " + zoom_text(z))
	return true


## A small "Text size  [A−] 150 % [A+]" row (login screen). Bigger buttons, easy to hit.
static func size_row() -> HBoxContainer:
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", 8)
	var cap := Label.new()
	cap.text = "Text size"
	row.add_child(cap)
	var minus := Button.new()
	minus.text = "A-"
	minus.tooltip_text = "Smaller (Ctrl and -)"
	minus.custom_minimum_size = Vector2(52, 36)
	row.add_child(minus)
	var now := Label.new()
	now.custom_minimum_size = Vector2(64, 0)
	now.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	now.text = zoom_text(zoom())
	row.add_child(now)
	var plus := Button.new()
	plus.text = "A+"
	plus.tooltip_text = "Bigger (Ctrl and +)"
	plus.custom_minimum_size = Vector2(52, 36)
	row.add_child(plus)
	var change := func(direction: int) -> void:
		var z := step(zoom(), direction)
		set_and_apply(row.get_tree(), "zoom", z)
	minus.pressed.connect(change.bind(-1))
	plus.pressed.connect(change.bind(1))
	# Keep the number right when Ctrl and +/- change it too.
	var t := Timer.new()
	t.wait_time = 0.3
	t.autostart = true
	t.timeout.connect(func() -> void: now.text = zoom_text(zoom()))
	row.add_child(t)
	return row


static func self_test() -> String:
	if step(1.0, 1) != 1.25 or step(1.0, -1) != 1.0 or step(3.0, 1) != 3.0 or step(1.6, -1) != 1.25:
		return "text size steps are wrong"
	if zoom_text(1.5) != "150 %":
		return "text size label is wrong: " + zoom_text(1.5)
	var c := choices()
	if c.is_empty() or str(c[0][1]) != "":
		return "the font list does not start with the normal font"
	if make_font("", false) != null:
		return "the normal font is not left unchanged"
	if not (make_font("", true) is FontVariation):
		return "bold text does not make a bold font"
	if not (make_font("Verdana", false) is SystemFont):
		return "a chosen font is not used"
	return ""
