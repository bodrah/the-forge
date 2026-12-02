extends RefCounted
## Small shared builders for the pages (buttons, hints, boxed sections…).

const Art = preload("res://scripts/forge_art.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")


## A scrolling page body. Returns the column to add rows to.
static func scroll_form(page: Control) -> VBoxContainer:
	var scroll := ScrollContainer.new()
	scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO  # too wide (big text size): a side bar, never cut off
	page.add_child(scroll)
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
	return form


static func button(text: String, cb: Callable, tip := "") -> Button:
	var b := Button.new()
	b.text = text
	b.tooltip_text = tip
	b.pressed.connect(cb)
	b.size_flags_vertical = Control.SIZE_SHRINK_END
	return b


## The one main action of an area: bright green.
static func primary(b: Button) -> Button:
	b.theme_type_variation = "PrimaryButton"
	return b


## An action that throws work away: red edge, red ink.
static func danger(b: Button) -> Button:
	b.theme_type_variation = "DangerButton"
	return b


## A small quiet tool button (✕, ▶ in a row).
static func chip(b: Button) -> Button:
	b.theme_type_variation = "ChipButton"
	return b


## In a wrapping row, a button next to a labelled field (caption above, box
## below) used to stretch to the full height of that column. Bottom-align the
## plain controls instead, so every button keeps its normal height and lines
## up with the boxes. Run once over a built page.
static func tidy(root: Node) -> void:
	for n in root.find_children("*", "Control", true, false):
		var c := n as Control
		if c is Container and not (c is Button):
			continue
		var parent := c.get_parent()
		if parent is HFlowContainer or parent is HBoxContainer:
			if c is BaseButton or c is Label or c is LineEdit or c is SpinBox or c is OptionButton:
				if c.size_flags_vertical == Control.SIZE_FILL:
					c.size_flags_vertical = Control.SIZE_SHRINK_END if parent is HFlowContainer else Control.SIZE_SHRINK_CENTER


## A picked picture: the thumbnail with a small ✕ in its corner and an optional
## badge (a number, "source"). `on` draws a bright frame. Returns the tile; the
## TextureRect is the child named "Pic".
static func pick_tile(size: int, tip: String, on: bool, badge: String, on_remove: Callable, on_click := Callable()) -> Control:
	var frame := picture_frame(size, tip)
	set_frame_on(frame, on)
	if on_click.is_valid():
		frame.gui_input.connect(func(e: InputEvent):
			if e is InputEventMouseButton and e.pressed and e.button_index == MOUSE_BUTTON_LEFT:
				on_click.call_deferred()
		)
	var over := Control.new()
	over.mouse_filter = Control.MOUSE_FILTER_IGNORE
	over.set_anchors_preset(Control.PRESET_FULL_RECT)
	frame.add_child(over)
	if badge != "":
		var tag := Label.new()
		tag.text = " %s " % badge
		tag.add_theme_color_override("font_color", Color("0b0714"))
		tag.add_theme_font_size_override("font_size", 12)
		var sb := StyleBoxFlat.new()
		sb.bg_color = Art.ACID
		sb.set_corner_radius_all(4)
		tag.add_theme_stylebox_override("normal", sb)
		tag.position = Vector2(4, 4)
		tag.mouse_filter = Control.MOUSE_FILTER_IGNORE
		over.add_child(tag)
	if on_remove.is_valid():
		var x := chip(Button.new())
		x.text = "✕"
		x.tooltip_text = "Take it off the list"
		x.custom_minimum_size = Vector2(26, 26)
		x.anchor_left = 1.0
		x.anchor_right = 1.0
		x.offset_left = -30
		x.offset_right = -4
		x.offset_top = 4
		x.offset_bottom = 30
		x.mouse_filter = Control.MOUSE_FILTER_STOP
		x.pressed.connect(func(): on_remove.call_deferred())
		over.add_child(x)
	return frame


static func hint(text: String, wrap := true) -> Label:
	var l := Label.new()
	l.text = text
	if wrap:
		l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.add_theme_color_override("font_color", Art.MUTED)
	return l


static func status_label() -> Label:
	var l := Label.new()
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return l


static func row(parent: Node, sep := 8) -> HBoxContainer:
	var r := HBoxContainer.new()
	r.add_theme_constant_override("separation", sep)
	parent.add_child(r)
	return r


static func flow(parent: Node) -> HFlowContainer:
	var f := HFlowContainer.new()
	f.add_theme_constant_override("h_separation", 10)
	f.add_theme_constant_override("v_separation", 6)
	parent.add_child(f)
	return f


static func section(parent: Node, title: String) -> VBoxContainer:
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
	if title != "":
		col.add_child(Art.heading(title, 16))
	return col


static func labeled(parent: Node, caption: String, control: Control) -> Control:
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 2)
	var label := Label.new()
	label.text = caption
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Art.MUTED)
	col.add_child(label)
	col.add_child(control)
	parent.add_child(col)
	return col


## A ▸/▾ button that shows or hides `target`.
static func toggle(text: String, target: Control) -> Button:
	var b := Button.new()
	b.flat = true
	b.alignment = HORIZONTAL_ALIGNMENT_LEFT
	b.text = ("▾ " if target.visible else "▸ ") + text
	b.pressed.connect(func():
		target.visible = not target.visible
		b.text = ("▾ " if target.visible else "▸ ") + text
	)
	return b


static func text_box(placeholder: String, height := 80) -> TextEdit:
	var t := TextEdit.new()
	t.placeholder_text = placeholder
	t.custom_minimum_size = Vector2(0, height)
	t.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	return t


static func line(placeholder: String, width := 0) -> LineEdit:
	var e := LineEdit.new()
	e.placeholder_text = placeholder
	if width > 0:
		e.custom_minimum_size = Vector2(width, 0)
	else:
		e.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return e


static func spin(lo: float, hi: float, step: float, value: float) -> SpinBox:
	var s := SpinBox.new()
	s.min_value = lo
	s.max_value = hi
	s.step = step
	s.rounded = step >= 1.0
	s.value = value
	s.custom_minimum_size = Vector2(96, 0)
	return s


static func options(items: Array) -> OptionButton:
	var o := OptionButton.new()
	for it in items:
		if typeof(it) == TYPE_ARRAY:
			o.add_item(str(it[1]))
			o.set_item_metadata(o.item_count - 1, it[0])
		else:
			o.add_item(str(it))
			o.set_item_metadata(o.item_count - 1, it)
	return o


static func meta_of(o: OptionButton) -> String:
	if o == null or o.selected < 0:
		return ""
	var m = o.get_item_metadata(o.selected)
	return "" if m == null else str(m)


static func select_meta(o: OptionButton, want: String) -> bool:
	for i in o.item_count:
		if not o.is_item_separator(i) and str(o.get_item_metadata(i)) == want:
			o.select(i)
			return true
	return false


static func log_box(height := 100) -> TextEdit:
	var t := TextEdit.new()
	t.editable = false
	t.custom_minimum_size = Vector2(0, height)
	t.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	return t


static func clear(node: Node) -> void:
	for child in node.get_children():
		node.remove_child(child)
		child.queue_free()


## Copy a model list (OptionButton) from the Conjure page, with an optional
## first row (e.g. "— box default —", meta "").
static func copy_models(src: OptionButton, dst: OptionButton, first_label := "", want := "") -> void:
	if want == "":
		want = meta_of(dst)
	dst.clear()
	if first_label != "":
		dst.add_item(first_label)
		dst.set_item_metadata(0, "")
	if src != null:
		for i in src.item_count:
			if src.is_item_separator(i):
				dst.add_separator(src.get_item_text(i))
				continue
			dst.add_item(src.get_item_text(i))
			dst.set_item_metadata(dst.item_count - 1, src.get_item_metadata(i))
	if not select_meta(dst, want) and dst.item_count > 0:
		for i in dst.item_count:
			if not dst.is_item_separator(i):
				dst.select(i)
				break


## Copy the render-box list from the Conjure page. First row "default box" (meta "").
static func copy_boxes(instances: Array, dst: OptionButton, want := "") -> void:
	if want == "":
		want = meta_of(dst)
	dst.clear()
	dst.add_item("default box")
	dst.set_item_metadata(0, "")
	for b in instances:
		if typeof(b) == TYPE_DICTIONARY and str(b.get("id", "")) != "":
			dst.add_item(str(b.get("name", b["id"])))
			dst.set_item_metadata(dst.item_count - 1, str(b["id"]))
	if not select_meta(dst, want):
		dst.select(0)


## A clickable framed picture (thumb loaded from the Forge). `on_click(event)`.
static func picture_frame(size: int, tip: String) -> PanelContainer:
	var frame := PanelContainer.new()
	frame.mouse_filter = Control.MOUSE_FILTER_STOP
	frame.tooltip_text = tip
	var box := StyleBoxFlat.new()
	box.bg_color = Color(0, 0, 0, 0.25)
	box.set_corner_radius_all(6)
	box.set_border_width_all(1)
	box.border_color = Color(1, 1, 1, 0.12)
	box.set_content_margin_all(3)
	frame.add_theme_stylebox_override("panel", box)
	var tex := TextureRect.new()
	tex.name = "Pic"
	tex.custom_minimum_size = Vector2(size, size)
	tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(tex)
	return frame


static func set_frame_on(frame: PanelContainer, on: bool) -> void:
	var box := frame.get_theme_stylebox("panel").duplicate() as StyleBoxFlat
	if box == null:
		return
	box.set_border_width_all(3 if on else 1)
	box.border_color = Art.ACID if on else Color(1, 1, 1, 0.12)
	frame.add_theme_stylebox_override("panel", box)


## Load a small picture into a TextureRect: /api/thumb for Forge outputs.
static func load_thumb(key: String, target: TextureRect, w := 320) -> void:
	if key == "" or target == null:
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/thumb?path=%s&w=%d" % [key.uri_encode(), w], null, true, 45.0)
	if not res.ok or not is_instance_valid(target):
		return
	var t := Thumbs.decode_texture(res.bytes)
	if t != null:
		target.texture = t
