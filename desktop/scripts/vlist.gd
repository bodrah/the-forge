extends VBoxContainer
## One long list that builds only the rows on screen. The Queue can hold
## 24,000 jobs: the list makes ~30 row nodes at a time and makes them again
## when you scroll. The owner gives `row_for(index) -> Control` and the total.
## `view_changed(first, count)` says which rows are on screen, so the owner
## can fetch the ones it does not have yet.
## Top bar: ⏮ Start · Row [N] of M · ⏭ End. Type a row number, press Enter.

const Art = preload("res://scripts/forge_art.gd")

signal view_changed(first: int, count: int)

var row_for: Callable
var empty_text := "Nothing here."
var total := 0
var first := 0
var pitch := 44.0          # row height + gap, measured from the drawn rows
var gap := 4.0

var area: Control
var bar: VScrollBar
var nav: HBoxContainer
var row_box: LineEdit
var of_label: Label
var _rows: Array = []
var _dirty := false        # scroll / size: draw again now
var _data_dirty := false   # new data: draw again, but not while a number is typed in a row
var _drag_acc := 0.0
var _setting_bar := false


func _init() -> void:
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", 6)

	nav = HBoxContainer.new()
	nav.add_theme_constant_override("separation", 8)
	add_child(nav)
	var start := Button.new()
	start.text = "⏮ Start"
	start.pressed.connect(func(): jump_to(0))
	nav.add_child(start)
	var row_word := Label.new()
	row_word.text = "Row"
	nav.add_child(row_word)
	row_box = LineEdit.new()
	row_box.custom_minimum_size = Vector2(90, 0)
	row_box.tooltip_text = "Type a row number and press Enter to jump there."
	row_box.text_submitted.connect(_on_row_typed)
	nav.add_child(row_box)
	of_label = Label.new()
	of_label.add_theme_color_override("font_color", Art.MUTED)
	nav.add_child(of_label)
	var end := Button.new()
	end.text = "⏭ End"
	end.pressed.connect(func(): jump_to(total))
	nav.add_child(end)
	nav.visible = false

	var body := HBoxContainer.new()
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", 4)
	add_child(body)
	area = Control.new()
	area.clip_contents = true
	area.size_flags_vertical = Control.SIZE_EXPAND_FILL
	area.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	area.resized.connect(func(): _dirty = true)
	area.gui_input.connect(_area_input)
	body.add_child(area)
	bar = VScrollBar.new()
	bar.size_flags_vertical = Control.SIZE_EXPAND_FILL
	bar.step = 1
	bar.value_changed.connect(func(v: float):
		if not _setting_bar:
			_set_first(int(v))
	)
	body.add_child(bar)


## New total (the line got longer or shorter). Keeps the place you were at.
func set_total(n: int) -> void:
	total = maxi(0, n)
	_set_first(first)
	_update_bar()
	_dirty = true


## The data changed: draw the rows on screen again.
func refresh() -> void:
	_data_dirty = true


func visible_count() -> int:
	return maxi(1, int(ceil(_h() / pitch)))


## Draw now if something changed (the page may be hidden: then _process waits).
func flush() -> void:
	if _dirty or _data_dirty:
		_paint()


## The list's height. A hidden page has none yet: plan for a normal screen.
func _h() -> float:
	return area.size.y if area.size.y > 1.0 else 600.0


func jump_to(index: int) -> void:
	_set_first(index)


func _full_rows() -> int:
	return maxi(1, int(floor((_h() + gap) / pitch)))


func _set_first(index: int) -> void:
	var top := clampi(index, 0, maxi(0, total - _full_rows()))
	if top == first and not _rows.is_empty():
		return
	first = top
	_dirty = true


func _update_bar() -> void:
	_setting_bar = true
	bar.max_value = maxf(1.0, float(total))
	bar.page = float(mini(total, _full_rows()))
	bar.value = first
	bar.visible = total > _full_rows()
	_setting_bar = false
	nav.visible = total > _full_rows()
	of_label.text = "of " + _n(total)
	if get_viewport() == null or get_viewport().gui_get_focus_owner() != row_box:
		row_box.text = str(first + 1) if total > 0 else ""


func _on_row_typed(text: String) -> void:
	var t := text.strip_edges().replace(",", "")
	if t.is_valid_int():
		jump_to(int(t) - 1)
	row_box.release_focus()
	_update_bar()


func _area_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed:
		var steps := 3 * maxi(1, int(round(event.factor))) if event.factor > 0.0 else 3
		if event.button_index == MOUSE_BUTTON_WHEEL_UP:
			_set_first(first - steps)
			area.accept_event()
		elif event.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			_set_first(first + steps)
			area.accept_event()
	elif event is InputEventPanGesture:
		_set_first(first + int(round(event.delta.y * 2.0)))
		area.accept_event()


## A number being typed in a row ("move to #"): new data must not wipe it.
func _typing_in_rows() -> bool:
	var vp := get_viewport()
	if vp == null:
		return false
	var f := vp.gui_get_focus_owner()
	return f is LineEdit and area.is_ancestor_of(f)


func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return
	# Dragging a row near the top or bottom edge scrolls the list, so the row
	# can be dropped anywhere in it.
	if get_viewport().gui_is_dragging():
		var m := area.get_local_mouse_position()
		var dir := 0
		if m.x >= 0.0 and m.x <= area.size.x:
			if m.y < 36.0 and m.y > -80.0:
				dir = -1
			elif m.y > area.size.y - 36.0 and m.y < area.size.y + 80.0:
				dir = 1
		if dir != 0:
			_drag_acc += delta
			if _drag_acc >= 0.05:
				_drag_acc = 0.0
				_set_first(first + dir)
		else:
			_drag_acc = 0.0
	if _dirty or (_data_dirty and not _typing_in_rows()):
		_paint()


func _paint(again := false) -> void:
	_dirty = false
	_data_dirty = false
	# Free now (not queue_free): old and new rows together would pile up.
	for r in _rows:
		if is_instance_valid(r):
			area.remove_child(r)
			r.free()
	_rows.clear()
	_update_bar()
	if total <= 0:
		var empty := Label.new()
		empty.text = empty_text
		empty.add_theme_color_override("font_color", Art.MUTED)
		area.add_child(empty)
		_rows.append(empty)
		view_changed.emit(0, 0)
		return
	if not row_for.is_valid():
		return
	var last := mini(total, first + visible_count())
	var tallest := 0.0
	for i in range(first, last):
		var row: Control = row_for.call(i)
		area.add_child(row)
		_rows.append(row)
		tallest = maxf(tallest, row.get_combined_minimum_size().y)
		row.position = Vector2(0, (i - first) * pitch)
		row.size = Vector2(area.size.x, pitch - gap)
	# Text size changed (or the first draw): use the real row height, draw again now.
	if tallest > 0.0 and absf(tallest + gap - pitch) > 0.5:
		pitch = tallest + gap
		if not again:
			_paint(true)
			return
	view_changed.emit(first, last - first)


static func _n(value: int) -> String:
	var digits := str(absi(value))
	var out := ""
	while digits.length() > 3:
		out = "," + digits.substr(digits.length() - 3) + out
		digits = digits.substr(0, digits.length() - 3)
	return digits + out
