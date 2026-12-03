extends Control
## A picture you can zoom, like the web page's picture viewer:
## mouse wheel up = closer, toward the mouse; wheel down = back out, never
## smaller than 100 % (the whole picture fits). While zoomed, drag with the left
## button to move around. Double-click = closer, or back to 100 % when zoomed.
## The picture itself is `pic` (a TextureRect): set pic.texture as before.

const MAX_ZOOM := 8.0
const STEP := 1.15

var pic: TextureRect
var zoom := 1.0
var _drag := false


func _init() -> void:
	clip_contents = true
	mouse_filter = Control.MOUSE_FILTER_STOP
	pic = TextureRect.new()
	pic.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	pic.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	pic.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(pic)
	resized.connect(_layout)


## Back to 100 % (call it when another picture is shown).
func reset() -> void:
	zoom = 1.0
	pic.position = Vector2.ZERO
	_layout()


func _layout() -> void:
	pic.size = size * zoom
	_clamp()
	mouse_default_cursor_shape = Control.CURSOR_DRAG if zoom > 1.0 else Control.CURSOR_ARROW


## The picture always covers the frame: no empty edge can be dragged in.
func _clamp() -> void:
	var low := size - pic.size
	pic.position = Vector2(clampf(pic.position.x, minf(low.x, 0.0), 0.0),
		clampf(pic.position.y, minf(low.y, 0.0), 0.0))


## Zoom to z, keeping the point `at` (in this frame) under the mouse.
func zoom_at(z: float, at: Vector2) -> void:
	z = clampf(z, 1.0, MAX_ZOOM)
	if z <= 1.0001:
		reset()
		return
	var rel := (at - pic.position) / pic.size if pic.size.x > 0.0 and pic.size.y > 0.0 else Vector2(0.5, 0.5)
	zoom = z
	pic.size = size * zoom
	pic.position = at - rel * pic.size
	_layout()


func _gui_input(event: InputEvent) -> void:
	var mb := event as InputEventMouseButton
	if mb:
		if mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_UP:
			zoom_at(zoom * STEP, mb.position)
			accept_event()
		elif mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			zoom_at(zoom / STEP, mb.position)
			accept_event()
		elif mb.button_index == MOUSE_BUTTON_LEFT:
			if mb.double_click and mb.pressed:
				if zoom > 1.0:
					reset()
				else:
					zoom_at(STEP * STEP, mb.position)
				_drag = false
				accept_event()
				return
			_drag = mb.pressed and zoom > 1.0
			if _drag:
				accept_event()
		return
	var mm := event as InputEventMouseMotion
	if mm and _drag:
		pic.position += mm.relative
		_clamp()
		accept_event()


static func self_test() -> String:
	var z = load("res://scripts/zoom_view.gd").new()
	z.size = Vector2(400, 300)
	z._layout()
	z.zoom_at(2.0, Vector2(400, 300))          # zoom at the bottom-right corner
	if not is_equal_approx(z.zoom, 2.0) or not z.pic.size.is_equal_approx(Vector2(800, 600)):
		return "zoom: size wrong after zoom in"
	if not z.pic.position.is_equal_approx(Vector2(-400, -300)):
		return "zoom: the point under the mouse moved (%s)" % str(z.pic.position)
	z.zoom_at(0.5, Vector2(10, 10))            # out past 100 % stops at 100 %
	if not is_equal_approx(z.zoom, 1.0) or not z.pic.position.is_equal_approx(Vector2.ZERO):
		return "zoom: zoom out did not stop at 100 %"
	z.zoom_at(99.0, Vector2(200, 150))
	if z.zoom > MAX_ZOOM:
		return "zoom: went past the largest zoom"
	z.pic.position = Vector2(500, 500)          # dragged too far: kept inside
	z._clamp()
	if z.pic.position.x > 0.0 or z.pic.position.y > 0.0:
		return "zoom: an empty edge could be dragged in"
	z.free()
	return ""
