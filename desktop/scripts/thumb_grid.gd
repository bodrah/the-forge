extends ScrollContainer
## Recycled thumbnail grid. Only the visible rows exist as controls.

signal pressed(item: Dictionary, index: int, shift: bool, ctrl: bool, double_click: bool)

const Cache = preload("res://scripts/image_cache.gd")
const Filter = preload("res://scripts/gallery_filter.gd")
const COL_W := 188
const ROW_H := 214
const TILE := Vector2(176, 202)
const MAX_CACHE := 160
const MAX_NET := 3
const MAX_DISK := 8

var items: Array = []
var selected: Dictionary = {}

var _content: Control
var _tiles: Array = []
var _cache: Dictionary = {}
var _lru: Array = []
var _queued: Dictionary = {}
var _wait: Array = []
var _active := 0
var _net := 0
var _pumping := false
var _laying := false
var _generation := 0

var _style_normal: StyleBoxFlat
var _style_selected: StyleBoxFlat


func _ready() -> void:
	horizontal_scroll_mode = SCROLL_MODE_DISABLED
	_style_normal = _frame(Color("150e26"), Color("2e2048"))
	_style_selected = _frame(Color("2a1c4d"), Color("8b5cf6"))
	_content = Control.new()
	_content.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_content)
	resized.connect(_layout)
	visibility_changed.connect(_layout)
	get_v_scroll_bar().value_changed.connect(func(_v): _layout())


func set_items(next: Array, keep_scroll := false) -> void:
	var y := scroll_vertical if keep_scroll else 0
	items = next
	_generation += 1
	_wait.clear()
	_queued.clear()
	_layout()
	scroll_vertical = y if keep_scroll else 0


func refresh_paint() -> void:
	_layout()


func is_fetching() -> bool:
	return _net > 0 or _active > 0


func _layout() -> void:
	if _laying or _content == null:
		return
	_laying = true
	var width := size.x
	if width < 40:
		_laying = false
		return
	var cols := maxi(1, int(width / COL_W))
	var rows := int(ceil(float(items.size()) / float(cols))) if items.size() else 0
	_content.custom_minimum_size = Vector2(0, rows * ROW_H + 12)
	var first := maxi(0, int(scroll_vertical / ROW_H) - 1)
	var vis_rows := int(ceil(size.y / float(ROW_H))) + 3
	var start := mini(items.size(), first * cols)
	var finish := mini(items.size(), (first + vis_rows) * cols)
	var need := finish - start
	while _tiles.size() < need:
		_tiles.append(_make_tile())
	for i in _tiles.size():
		var tile: Panel = _tiles[i]
		if i >= need:
			tile.visible = false
			continue
		var idx := start + i
		var item: Dictionary = items[idx]
		var col := idx % cols
		var row := int(idx / float(cols))
		tile.visible = true
		tile.position = Vector2(col * COL_W + 6, row * ROW_H + 6)
		tile.size = TILE
		tile.set_meta("item", item)
		tile.set_meta("idx", idx)
		var key := _key(item)
		var picture := _picture_key(item)
		tile.add_theme_stylebox_override("panel", _style_selected if selected.has(key) else _style_normal)
		var caption: Label = tile.get_node("Caption")
		caption.text = _caption(item)
		var tex: TextureRect = tile.get_node("Thumb")
		if _is_video(item):
			tex.texture = null
			caption.text = "video  " + caption.text
		elif _cache.has(picture):
			tex.texture = _cache[picture]
		else:
			tex.texture = null
			_want(item)
	_laying = false


func _make_tile() -> Panel:
	var tile := Panel.new()
	tile.mouse_filter = Control.MOUSE_FILTER_STOP
	tile.gui_input.connect(_on_tile_input.bind(tile))
	var tex := TextureRect.new()
	tex.name = "Thumb"
	tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
	tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	tex.set_anchors_preset(Control.PRESET_FULL_RECT)
	tex.offset_left = 4
	tex.offset_top = 4
	tex.offset_right = -4
	tex.offset_bottom = -36
	tile.add_child(tex)
	var caption := Label.new()
	caption.name = "Caption"
	caption.mouse_filter = Control.MOUSE_FILTER_IGNORE
	caption.clip_text = true
	caption.set_anchors_preset(Control.PRESET_BOTTOM_WIDE)
	caption.offset_left = 6
	caption.offset_right = -6
	caption.offset_top = -32
	caption.offset_bottom = -4
	tile.add_child(caption)
	_content.add_child(tile)
	return tile


func _on_tile_input(event: InputEvent, tile: Panel) -> void:
	if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
		tile.accept_event()
		var item: Dictionary = tile.get_meta("item")
		pressed.emit(item, int(tile.get_meta("idx")), event.shift_pressed, event.ctrl_pressed or event.meta_pressed, event.double_click)


func _want(item: Dictionary) -> void:
	var picture := _picture_key(item)
	if _key(item) == "" or _cache.has(picture) or _queued.has(picture) or _is_video(item):
		return
	_queued[picture] = true
	_wait.append(item)
	_pump()


func _pump() -> void:
	if _pumping:
		return
	_pumping = true
	var budget := MAX_DISK
	var index := 0
	while index < _wait.size() and budget > 0 and _active < MAX_DISK:
		var item: Dictionary = _wait[index]
		var on_disk := Cache.exists(Cache.thumb_file(_key(item), str(item.get("v", ""))))
		if not on_disk and _net >= MAX_NET:
			index += 1
			continue
		_wait.remove_at(index)
		budget -= 1
		_active += 1
		if on_disk:
			_read_cached(item)
		else:
			_net += 1
			_fetch(item)
	var pending_disk := false
	var pending_net := false
	for item in _wait:
		if Cache.exists(Cache.thumb_file(_key(item), str(item.get("v", "")))):
			pending_disk = true
		else:
			pending_net = true
	_pumping = false
	if pending_disk or (pending_net and _net < MAX_NET):
		call_deferred("_pump")


func _read_cached(item: Dictionary) -> void:
	var picture := _picture_key(item)
	var gen := _generation
	var rel := _key(item)
	var stamp := str(item.get("v", ""))
	var bytes := Cache.read_bytes(Cache.thumb_file(rel, stamp))
	var tex := decode_texture(bytes)
	if tex == null:
		_net += 1
		_fetch(item)
		return
	_active = maxi(0, _active - 1)
	_queued.erase(picture)
	if gen == _generation:
		_remember(picture, tex)
		if is_inside_tree():
			_layout()


func _fetch(item: Dictionary) -> void:
	var picture := _picture_key(item)
	var gen := _generation
	var rel := _key(item)
	var stamp := str(item.get("v", ""))
	var url := "/api/thumb?path=%s&w=320" % _path_of(item).uri_encode()
	if stamp != "":
		url += "&v=" + stamp.uri_encode()
	var res: Dictionary = await ForgeApi.request("GET", url, null, true, 45.0)
	_net = maxi(0, _net - 1)
	_active = maxi(0, _active - 1)
	_queued.erase(picture)
	if gen == _generation and res.get("ok", false):
		var bytes: PackedByteArray = res.get("bytes", PackedByteArray())
		var tex := decode_texture(bytes)
		if tex != null:
			Cache.write_bytes(Cache.thumb_file(rel, stamp), bytes)
			_remember(picture, tex)
			if is_inside_tree():
				_layout()
	if is_inside_tree():
		_pump()


func _remember(key: String, tex: Texture2D) -> void:
	_cache[key] = tex
	_lru.append(key)
	while _lru.size() > MAX_CACHE:
		var old: String = _lru.pop_front()
		if old != key:
			_cache.erase(old)


static func decode_texture(bytes: PackedByteArray) -> Texture2D:
	if bytes.is_empty():
		return null
	var image := Image.new()
	if image.load_webp_from_buffer(bytes) != OK and image.load_png_from_buffer(bytes) != OK and image.load_jpg_from_buffer(bytes) != OK:
		return null
	return ImageTexture.create_from_image(image)


static func _picture_key(item: Dictionary) -> String:
	return _key(item) + "|" + str(item.get("v", ""))


static func _key(item: Dictionary) -> String:
	return str(item.get("rel_path", item.get("path", "")))


static func _path_of(item: Dictionary) -> String:
	var rel := str(item.get("rel_path", ""))
	return rel if rel != "" else str(item.get("path", ""))


static func _is_video(item: Dictionary) -> bool:
	return Filter.is_video(item)


static func _caption(item: Dictionary) -> String:
	var base := _key(item).replace("\\", "/").split("/")[-1]
	var dot := base.rfind(".")
	if dot > 0:
		base = base.substr(0, dot)
	return base


static func _frame(fill: Color, border: Color) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = fill
	box.border_color = border
	box.set_border_width_all(2)
	box.set_corner_radius_all(6)
	return box
