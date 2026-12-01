extends RefCounted
## Art and colors shared with the web UI (see art/CREDITS.md).

const HERO := "res://art/hero.webp"
const CHIBI := "res://art/mascot_idle.webp"
const GEAR := "res://art/gear.webp"
const SIGIL := "res://art/evolve_sigil.webp"
const ICON := "res://art/favicon.png"

const BG := Color("0b0714")
const BONE := Color("ece6d9")
const SKULL := Color("e9dfa8")
const VIOLET := Color("c4b5fd")
const ACID := Color("9ae62b")
const WARN := Color("f0b429")
const MUTED := Color("9a8fb5")
const DANGER := Color("e5484d")

const HERO_SHADER := preload("res://art/hero_fade.gdshader")
const BADGE_SHADER := preload("res://art/round_badge.gdshader")
const BOB := preload("res://scripts/art_bob.gd")
const HERO_FRAME := preload("res://scripts/hero_frame.gd")


static func texture(path: String) -> Texture2D:
	if ResourceLoader.exists(path):
		var loaded = load(path)
		if loaded is Texture2D:
			return loaded
	var image := Image.new()
	if image.load(path) != OK:
		return null
	return ImageTexture.create_from_image(image)


static func covered(path: String, alpha := 1.0) -> TextureRect:
	var rect := TextureRect.new()
	rect.texture = texture(path)
	rect.set_anchors_preset(Control.PRESET_FULL_RECT)
	rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	rect.modulate = Color(1, 1, 1, alpha)
	return rect


static func picture(path: String, size: Vector2) -> TextureRect:
	var rect := TextureRect.new()
	rect.texture = texture(path)
	rect.custom_minimum_size = size
	rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return rect


static func hero_band(alpha := 0.78, focus_y := 0.5) -> TextureRect:
	var rect := covered(HERO, alpha)
	# The shader does the cover crop so the face can sit in a short band.
	rect.stretch_mode = TextureRect.STRETCH_SCALE
	var mat := ShaderMaterial.new()
	mat.shader = HERO_SHADER
	mat.set_shader_parameter("focus_y", focus_y)
	if rect.texture:
		mat.set_shader_parameter("tex_size", rect.texture.get_size())
	rect.material = mat
	rect.set_script(HERO_FRAME)
	return rect


static func badge(path: String, size: float) -> TextureRect:
	var rect := picture(path, Vector2(size, size))
	var mat := ShaderMaterial.new()
	mat.shader = BADGE_SHADER
	rect.material = mat
	return rect


static func mascot(size: Vector2) -> Control:
	var wrap := Control.new()
	wrap.custom_minimum_size = size + Vector2(0, 16)
	wrap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	wrap.set_script(BOB)
	wrap.add_child(picture(CHIBI, size))
	return wrap


static func heading(text: String, size: int, glow := 5) -> Label:
	var label := Label.new()
	label.text = text
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", SKULL)
	label.add_theme_constant_override("outline_size", glow)
	label.add_theme_color_override("font_outline_color", Color(0.545, 0.361, 0.965, 0.55))
	return label


static func acid_rule() -> ColorRect:
	var line := ColorRect.new()
	line.color = Color(ACID.r, ACID.g, ACID.b, 0.7)
	line.custom_minimum_size = Vector2(0, 2)
	line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return line
