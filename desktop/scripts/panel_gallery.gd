extends Control

const PREFETCH_BATCH := 10
const PREFETCH_PAUSE := 300.0
const Art = preload("res://scripts/forge_art.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")
const Cache = preload("res://scripts/image_cache.gd")
const Filter = preload("res://scripts/gallery_filter.gd")

var desk: Control
var loaded := false
var grid: ScrollContainer
var search: LineEdit
var _source: OptionButton
var _run: OptionButton
var _boxes_btn: MenuButton
var _face: OptionButton
var _videos: CheckBox
var _batch: OptionButton
var _model: OptionButton
var _character: OptionButton
var _type: OptionButton
var _rating: OptionButton
var _from: LineEdit
var _to: LineEdit
var _sort: OptionButton
var _search_timer: Timer
var _refresh_timer: Timer
var _filling := false
var _pool_total := 0
var _boxes: Array = []
var _saved_boxes_all := true
var _saved_boxes_on: Array = []
var _webp: Array = []
var _webp_token := 0
var count_label: Label
var status: Label
var _multi_row: HFlowContainer
var _upload_dialog: FileDialog
var play_button: Button
var viewer: ColorRect
var viewer_card: VBoxContainer
var viewer_tools: HFlowContainer
var viewer_tex: TextureRect
# The frame around viewer_tex: mouse wheel zooms (zoom_view.gd).
var viewer_zoom: Control
var viewer_caption: Label
var viewer_prompt: Label
var copy_prompt_button: Button
var copy_detail_button: Button

var _all: Array = []
var _shown: Array = []
var _selected: Dictionary = {}
var _last_index := -1
var _viewer_index := -1
var _loading := false
var _list_sig := 0
var _auto_n := 0
var _saving := false
var _cache_timer: Timer
var _caching := false
var _cache_i := 0
var _batch_left := PREFETCH_BATCH
var _cache_skip: Dictionary = {}
var _slot := false
var _fresh: Array = []
var _fresh_busy := false
var _save_dialog: FileDialog
var _pending_bytes := PackedByteArray()
var _save_dir := ""


func _ready() -> void:
	_save_dialog = FileDialog.new()
	_save_dialog.file_mode = FileDialog.FILE_MODE_SAVE_FILE
	_save_dialog.access = FileDialog.ACCESS_FILESYSTEM
	_save_dialog.use_native_dialog = true
	_save_dialog.title = "Save picture"
	_save_dialog.file_selected.connect(_on_save_chosen)
	_save_dialog.canceled.connect(_on_save_canceled)
	add_child(_save_dialog)
	var root := VBoxContainer.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_theme_constant_override("separation", 8)
	add_child(root)
	var margin := MarginContainer.new()
	margin.size_flags_vertical = Control.SIZE_EXPAND_FILL
	margin.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	margin.add_theme_constant_override("margin_left", 12)
	margin.add_theme_constant_override("margin_right", 12)
	margin.add_theme_constant_override("margin_top", 8)
	root.add_child(margin)
	var box := VBoxContainer.new()
	box.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)

	var tools := HFlowContainer.new()
	tools.add_theme_constant_override("h_separation", 8)
	tools.add_theme_constant_override("v_separation", 6)
	box.add_child(tools)
	search = LineEdit.new()
	search.placeholder_text = "prompt, name, batch, model, seed…  (-word excludes)"
	search.custom_minimum_size = Vector2(340, 36)
	search.text_changed.connect(func(_t): _schedule_filter())
	tools.add_child(_labeled("Search", search))
	_source = _options(tools, "Source", [
		["All", "all"],
		["Generated", "generated"],
		["Detailed library", "detailed"],
		["LTX animated", "ltx"],
	])
	_source.item_selected.connect(_on_source)
	_run = _options(tools, "Run", [["All runs", ""]])
	_run.item_selected.connect(_on_pick)
	_boxes_btn = MenuButton.new()
	_boxes_btn.text = "All"
	_boxes_btn.custom_minimum_size = Vector2(150, 36)
	var box_popup := _boxes_btn.get_popup()
	box_popup.hide_on_checkable_item_selection = false
	box_popup.index_pressed.connect(_on_box_item)
	tools.add_child(_labeled("Boxes", _boxes_btn))
	_face = _options(tools, "Face", [
		["Post face (final)", "post"],
		["Pre face (backups)", "pre"],
		["All (both)", "all"],
	])
	_face.item_selected.connect(_on_pick)
	_videos = CheckBox.new()
	_videos.text = "Show videos"
	_videos.toggled.connect(_on_videos)
	tools.add_child(_labeled(" ", _videos))
	_batch = _options(tools, "Batch", [["All batches", ""]])
	_batch.item_selected.connect(_on_pick)
	_model = _options(tools, "Model", [["All models", ""]])
	_model.custom_minimum_size = Vector2(220, 0)
	_model.item_selected.connect(_on_pick)
	_character = _options(tools, "Character", [["All characters", ""]])
	_character.item_selected.connect(_on_pick)
	_type = _options(tools, "Type", [
		["All", ""],
		["Stills", "still"],
		["Videos", "video"],
	])
	_type.item_selected.connect(_on_pick)
	_rating = _options(tools, "Rating", [
		["All", ""],
		["SFW", "SFW"],
		["NSFW", "NSFW"],
	])
	_rating.item_selected.connect(_on_pick)
	_from = _date_field(tools, "From")
	_to = _date_field(tools, "To")
	_sort = _options(tools, "Sort", [
		["Newest first", "new"],
		["Oldest first", "old"],
		["Name A–Z", "name"],
	])
	_sort.item_selected.connect(_on_pick)
	var reset := Button.new()
	reset.text = "Reset filters"
	reset.pressed.connect(func(): reset_filters(true))
	tools.add_child(_labeled(" ", reset))
	var refresh := Button.new()
	refresh.text = "Refresh"
	refresh.pressed.connect(reload)
	tools.add_child(_labeled(" ", refresh))
	var clear_btn := Button.new()
	clear_btn.text = "Clear selection"
	clear_btn.pressed.connect(_clear_selection)
	tools.add_child(_labeled(" ", clear_btn))
	var all_btn := Button.new()
	all_btn.text = "Select all"
	all_btn.tooltip_text = "Tick every picture the filters show."
	all_btn.pressed.connect(select_all_shown)
	tools.add_child(_labeled(" ", all_btn))
	var up_btn := Button.new()
	up_btn.text = "⬆ Upload…"
	up_btn.tooltip_text = "Bring pictures or clips in from this computer and file them."
	up_btn.pressed.connect(func(): _upload_dialog.popup_centered_ratio(0.7))
	tools.add_child(_labeled(" ", up_btn))
	var fix_btn := Button.new()
	fix_btn.text = "Fix file types"
	fix_btn.tooltip_text = "Read each output file and correct a missing or wrong extension."
	fix_btn.pressed.connect(_fix_types.bind(fix_btn))
	tools.add_child(_labeled(" ", fix_btn))
	_upload_dialog = FileDialog.new()
	_upload_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILES
	_upload_dialog.access = FileDialog.ACCESS_FILESYSTEM
	_upload_dialog.use_native_dialog = true
	_upload_dialog.title = "Upload into the gallery"
	_upload_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp, *.bmp, *.tif, *.tiff, *.mp4, *.webm, *.mkv, *.mov ; Pictures and clips"])
	_upload_dialog.files_selected.connect(_upload_files)
	add_child(_upload_dialog)
	_search_timer = Timer.new()
	_search_timer.one_shot = true
	_search_timer.timeout.connect(func():
		_save_filters()
		_apply_filter(false)
	)
	add_child(_search_timer)
	_refresh_timer = Timer.new()
	_refresh_timer.wait_time = 30.0
	_refresh_timer.timeout.connect(_auto_refresh)
	add_child(_refresh_timer)
	_cache_timer = Timer.new()
	_cache_timer.one_shot = true
	_cache_timer.timeout.connect(_cache_batch)
	add_child(_cache_timer)
	_load_filters()
	count_label = Label.new()
	count_label.text = "Not loaded"
	box.add_child(count_label)
	_multi_row = HFlowContainer.new()
	_multi_row.add_theme_constant_override("h_separation", 8)
	_multi_row.add_theme_constant_override("v_separation", 6)
	_multi_row.visible = false
	box.add_child(_multi_row)
	var download_sel := Button.new()
	download_sel.text = "Download selection"
	download_sel.pressed.connect(_download_selected)
	_multi_row.add_child(download_sel)
	var share_btn := Button.new()
	share_btn.text = "🤝 Share"
	share_btn.tooltip_text = "Send the ticked pictures to other people (they appear on their Shared page)."
	share_btn.pressed.connect(func():
		var paths: Array = []
		for it in selected_items():
			paths.append(str(it.get("rel_path", it.get("path", ""))))
		if desk and desk.get("shared_panel"):
			desk.shared_panel.share_dialog(paths)
	)
	_multi_row.add_child(share_btn)
	var to_i2i := Button.new()
	to_i2i.text = "🖼 To Img2Img"
	to_i2i.tooltip_text = "Use the ticked pictures as Img2Img start pictures."
	to_i2i.pressed.connect(func():
		var items := selected_items()
		if desk and desk.get("img2img_panel") and not items.is_empty():
			desk.img2img_panel.add_picks(items)
			ForgeApi.notify("Added %d picture(s) to Img2Img" % items.size(), false)
	)
	_multi_row.add_child(to_i2i)
	var to_repair := Button.new()
	to_repair.text = "🛠 To Repair Bay"
	to_repair.tooltip_text = "Use the ticked pictures in the Repair Bay (edit, face and part repair, upscale)."
	to_repair.pressed.connect(func():
		var items := selected_items()
		if desk and desk.get("repair_panel") and not items.is_empty():
			desk.repair_panel.add_picks(items)
			ForgeApi.notify("Added %d picture(s) to the Repair Bay" % items.size(), false)
	)
	_multi_row.add_child(to_repair)
	var to_ltx := Button.new()
	to_ltx.text = "🎞 To LTX Anim"
	to_ltx.tooltip_text = "Use the ticked stills as LTX Anim sources."
	to_ltx.pressed.connect(func():
		var items := selected_items()
		if desk and desk.get("ltx_panel") and not items.is_empty():
			var n: int = desk.ltx_panel.add_stills(items)
			ForgeApi.notify("Added %d still(s) to LTX Anim" % n, false)
	)
	_multi_row.add_child(to_ltx)
	var to_grow := Button.new()
	to_grow.text = "🐉 To Monster Lab"
	to_grow.tooltip_text = "Grow the ticked stills 2x or 4x (Monster Lab ▸ Grow pictures)."
	to_grow.pressed.connect(func():
		var items := selected_items()
		if desk and desk.get("grow_panel") and not items.is_empty():
			desk.grow_panel.add_pictures(items)
			ForgeApi.notify("Added %d picture(s) to Monster Lab ▸ Grow pictures" % items.size(), false)
	)
	_multi_row.add_child(to_grow)
	var to_sb := Button.new()
	to_sb.text = "🎬 To Storyboard"
	to_sb.tooltip_text = "Use the first ticked picture as the Storyboard's first frame."
	to_sb.pressed.connect(func():
		var items := selected_items()
		if desk and desk.get("storyboard_panel") and not items.is_empty():
			desk.storyboard_panel.set_image(str(items[0].get("path", "")))
			ForgeApi.notify("Storyboard first frame set", false)
	)
	_multi_row.add_child(to_sb)
	var to_qc := Button.new()
	to_qc.text = "✨ To Conjure"
	to_qc.tooltip_text = "Load the first ticked picture's recipe (prompt, seed, size, model, LoRAs) into Conjure."
	to_qc.pressed.connect(func():
		var items := selected_items()
		if items.is_empty():
			ForgeApi.notify("Tick a picture first.", true)
			return
		send_to_conjure(items[0])
	)
	_multi_row.add_child(to_qc)
	var to_vision := Button.new()
	to_vision.text = "👁 To Vision"
	to_vision.tooltip_text = "Write a prompt from the first ticked picture (Vision page)."
	to_vision.pressed.connect(_to_vision)
	_multi_row.add_child(to_vision)
	var move_btn := Button.new()
	move_btn.text = "🎭 Move to character…"
	move_btn.tooltip_text = "File the ticked pictures under a character. Each one goes to the folder for the day it was MADE."
	move_btn.pressed.connect(_move_to_character)
	_multi_row.add_child(move_btn)
	var delete_btn := Button.new()
	delete_btn.text = "Destroy selection"
	delete_btn.pressed.connect(_delete_selected)
	_multi_row.add_child(delete_btn)
	status = Label.new()
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status.add_theme_color_override("font_color", Art.DANGER)
	box.add_child(status)

	grid = Thumbs.new()
	grid.size_flags_vertical = Control.SIZE_EXPAND_FILL
	grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	grid.pressed.connect(_on_pressed)
	box.add_child(grid)

	viewer = ColorRect.new()
	viewer.color = Color(0.04, 0.03, 0.06, 0.94)
	viewer.visible = false
	viewer.mouse_filter = Control.MOUSE_FILTER_STOP
	viewer.set_anchors_preset(Control.PRESET_FULL_RECT)
	viewer.z_index = 5
	viewer.gui_input.connect(_on_viewer_gui)
	viewer.resized.connect(_fit_viewer)
	add_child(viewer)
	var stage := CenterContainer.new()
	stage.set_anchors_preset(Control.PRESET_FULL_RECT)
	stage.mouse_filter = Control.MOUSE_FILTER_IGNORE
	viewer.add_child(stage)
	viewer_card = VBoxContainer.new()
	viewer_card.mouse_filter = Control.MOUSE_FILTER_STOP
	viewer_card.add_theme_constant_override("separation", 8)
	stage.add_child(viewer_card)
	# Mouse wheel up zooms in toward the mouse, down zooms back out to 100 %.
	viewer_zoom = preload("res://scripts/zoom_view.gd").new()
	viewer_card.add_child(viewer_zoom)
	viewer_tex = viewer_zoom.pic
	viewer_caption = Label.new()
	viewer_caption.clip_text = true
	viewer_caption.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
	viewer_card.add_child(viewer_caption)
	viewer_tools = HFlowContainer.new()
	viewer_tools.add_theme_constant_override("h_separation", 8)
	viewer_tools.add_theme_constant_override("v_separation", 8)
	viewer_tools.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	viewer_card.add_child(viewer_tools)
	_viewer_button("Previous", func(): _step_viewer(-1))
	_viewer_button("Next", func(): _step_viewer(1))
	_viewer_button("Download", _download_viewer)
	_viewer_button("Copy image", _copy_image)
	_viewer_button("✨ To Conjure", func():
		if _viewer_index >= 0 and _viewer_index < _shown.size():
			send_to_conjure(_shown[_viewer_index])
	)
	play_button = _viewer_button("▶ Play", _play_viewer)
	play_button.visible = false
	copy_prompt_button = _viewer_button("Copy prompt", _copy_prompt.bind(false))
	copy_detail_button = _viewer_button("Copy detailed prompt", _copy_prompt.bind(true))
	_viewer_button("Destroy", _delete_viewer)
	_viewer_button("Close", _close_viewer)
	viewer_prompt = Label.new()
	viewer_prompt.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	viewer_prompt.visible = false
	viewer_card.add_child(viewer_prompt)


func setup(owner: Control) -> void:
	desk = owner


func start_auto_refresh() -> void:
	if _refresh_timer and _refresh_timer.is_stopped():
		_refresh_timer.start()
	# Showing saved pictures (no link, or no picture drive): look again now.
	if loaded and not _loading and (_drive_out or status.text == NOTE_OFFLINE):
		reload()


func stop_auto_refresh() -> void:
	if _refresh_timer:
		_refresh_timer.stop()


func _auto_refresh() -> void:
	if not is_inside_tree() or not loaded:
		return
	if desk and desk.has_method("current_tab") and desk.current_tab() != "gallery":
		stop_auto_refresh()
		return
	# With push on, a saved picture is announced: this is only a backup then,
	# every 4th beat (2 minutes).
	_auto_n += 1
	if desk and desk.has_method("push_live") and desk.push_live() and _auto_n % 4 != 0:
		return
	reload()


func ensure_loaded() -> void:
	if not loaded:
		reload()


## Offline and "picture drive gone" notes this page put in its status line.
const NOTE_OFFLINE := "No link to the Forge · showing saved pictures"
const NOTE_DRIVE := "The Forge cannot see its picture drive · showing saved pictures"
var _drive_out := false      # the Forge listed no pictures at all while we had some
var _relayout := false       # lay the grid out again even if the list is unchanged
var _list_source := ""       # the source the list on screen belongs to


func reload() -> void:
	if _loading:
		return
	_loading = true
	var source := _chosen(_source, "all").uri_encode()
	var url := "/api/gallery?source=%s" % source
	# First look: the saved list shows at once, the fresh one replaces it later.
	if not loaded:
		var saved := ForgeApi.saved_text(url)
		if saved != "":
			var decoded: Array = await ForgeApi._decode(saved.to_utf8_buffer())
			if not is_inside_tree():
				_loading = false
				return
			if typeof(decoded[1]) == TYPE_DICTIONARY:
				await _take_list(decoded[1], saved, source)
				if not is_inside_tree():
					_loading = false
					return
	# The 30 s auto refresh stays quiet; only the first load shows the bar.
	if not loaded:
		_show_busy("Loading the gallery…")
	await get_tree().process_frame
	if not is_inside_tree():
		_loading = false
		_show_busy("")
		return
	var res: Dictionary = await ForgeApi.request("GET", url, null, false, 180.0, false, false)
	if not is_inside_tree():
		_loading = false
		_show_busy("")
		return
	if not res.ok:
		_loading = false
		_show_busy("")
		status.add_theme_color_override("font_color", Art.DANGER)
		if loaded and _list_source == source:
			status.text = NOTE_OFFLINE      # keep the pictures on screen
		else:
			count_label.text = "Gallery did not load"
			status.text = res.error
		return
	var got = res.json.get("items", [])
	var got_n: int = (got as Array).size() if typeof(got) == TYPE_ARRAY else 0
	if got_n == 0 and not _all.is_empty() and _list_source == source:
		# The Forge answered but lists no pictures at all: its picture drive (D:)
		# is gone. Keep the saved pictures; the 30 s refresh brings the real list
		# back when the drive returns. The empty answer is never saved.
		_drive_out = true
		_loading = false
		_show_busy("")
		status.add_theme_color_override("font_color", Art.DANGER)
		status.text = NOTE_DRIVE
		return
	if res.get("offline", false):
		status.add_theme_color_override("font_color", Art.DANGER)
		status.text = NOTE_OFFLINE
	else:
		if _drive_out:
			_drive_out = false
			_relayout = true        # pictures that failed while it was gone load now
			_cache_skip.clear()
		if status.text == NOTE_OFFLINE or status.text == NOTE_DRIVE:
			status.text = ""
			status.remove_theme_color_override("font_color")
		if got_n > 0:
			ForgeApi.save_text(url, str(res.get("text", "")))
	# Same answer as last time: nothing new, so leave the grid exactly as it is.
	var sig := str(res.get("text", "")).hash()
	if loaded and sig == _list_sig and _list_source == source and not _relayout:
		_loading = false
		_show_busy("")
		return
	_relayout = false
	await _take_list(res.json, str(res.get("text", "")), source)
	_loading = false
	_show_busy("")


## The link came back: read the list again and lay the grid out again, so
## pictures that could not load while it was gone load now.
func on_link_back() -> void:
	_relayout = true
	_cache_skip.clear()
	if loaded and not _loading:
		reload()


## Put one gallery answer on screen. `_loading` stays as the caller set it.
func _take_list(data: Dictionary, text: String, source: String) -> void:
	_list_sig = text.hash()
	_list_source = source
	var items = data.get("items", [])
	var total := 0
	if typeof(items) == TYPE_ARRAY:
		total = items.size()
	_show_busy("Laying out %d pictures…" % total)
	await get_tree().process_frame
	if not is_inside_tree():
		return
	_all = items if typeof(items) == TYPE_ARRAY else []
	var boxes = data.get("boxes", [])
	_boxes = boxes if typeof(boxes) == TYPE_ARRAY else []
	_rebuild_boxes()
	loaded = true
	_apply_filter(true)
	_show_busy("")
	_kick_prefetch()
	if _videos.button_pressed:
		_fetch_webp()


func _wants_prefetch(item) -> bool:
	if typeof(item) != TYPE_DICTIONARY:
		return false
	var row: Dictionary = item
	if Filter.is_video(row):
		return false
	return Thumbs._key(row) != ""


func _grid_fetching() -> bool:
	return grid != null and grid.has_method("is_fetching") and grid.is_fetching()


func _kick_prefetch() -> void:
	if _cache_timer == null or _caching or not _cache_timer.is_stopped():
		return
	_cache_timer.start(2.0)


func _cache_batch() -> void:
	if not is_inside_tree() or _caching or not loaded:
		return
	_caching = true
	var looked := 0
	var limit := _all.size()
	while _batch_left > 0 and looked < limit and is_inside_tree():
		if ForgeApi.inflight > 0 or _grid_fetching() or _slot or _fresh_busy:
			_caching = false
			if _cache_timer:
				_cache_timer.start(15.0)
			return
		if _all.is_empty():
			break
		if _cache_i >= _all.size():
			_cache_i = 0
		var item = _all[_cache_i]
		_cache_i += 1
		looked += 1
		await get_tree().process_frame
		if not is_inside_tree():
			_caching = false
			return
		if not _wants_prefetch(item):
			continue
		var row: Dictionary = item
		var key := Thumbs._key(row) + "|" + str(row.get("v", ""))
		if _cache_skip.has(key) or _picture_cached(row):
			continue
		var saved: bool = await _prefetch_item(row)
		if not is_inside_tree():
			_caching = false
			return
		_batch_left -= 1
		if not saved:
			_cache_skip[key] = true
	_caching = false
	_batch_left = PREFETCH_BATCH
	if is_inside_tree() and _cache_timer:
		_cache_timer.start(PREFETCH_PAUSE)


func _picture_cached(item: Dictionary) -> bool:
	var rel := Thumbs._key(item)
	var stamp := str(item.get("v", ""))
	return Cache.exists(Cache.thumb_file(rel, stamp)) and Cache.exists(Cache.full_file(rel, stamp))


func _prefetch_item(item: Dictionary) -> bool:
	while is_inside_tree() and _slot:
		await get_tree().create_timer(0.5).timeout
	if not is_inside_tree():
		return false
	_slot = true
	var saved: bool = await _prefetch_body(item)
	_slot = false
	return saved


func _prefetch_body(item: Dictionary) -> bool:
	var rel := Thumbs._key(item)
	var stamp := str(item.get("v", ""))
	var path := Thumbs._path_of(item)
	if path == "":
		return false
	var thumb_path := Cache.thumb_file(rel, stamp)
	var full_path := Cache.full_file(rel, stamp)
	if Cache.exists(thumb_path) and Cache.exists(full_path):
		return true
	if not Cache.exists(thumb_path):
		var thumb_url := "/api/thumb?path=%s&w=320" % path.uri_encode()
		if stamp != "":
			thumb_url += "&v=" + stamp.uri_encode()
		if not await _prefetch_save(thumb_url, thumb_path):
			return false
		if not is_inside_tree():
			return false
	if not is_inside_tree():
		return false
	if not Cache.exists(full_path):
		if not await _prefetch_save("/api/file?path=%s" % path.uri_encode(), full_path):
			return false
	return true


func _prefetch_save(url: String, dest: String) -> bool:
	while is_inside_tree() and (ForgeApi.inflight > 0 or _grid_fetching()):
		await get_tree().create_timer(0.4).timeout
	if not is_inside_tree():
		return false
	var res: Dictionary = await ForgeApi.request("GET", url, null, true, 45.0, false)
	if not res.ok:
		return false
	var bytes: PackedByteArray = res.bytes
	if bytes.is_empty():
		return false
	Cache.write_bytes(dest, bytes)
	return true


func _show_busy(text: String) -> void:
	var working := text != ""
	if working:
		count_label.text = text
		count_label.add_theme_color_override("font_color", Art.VIOLET)
		status.text = ""
	else:
		count_label.remove_theme_color_override("font_color")
	if desk and desk.has_method("set_tab_busy"):
		var on_gallery: bool = desk.has_method("current_tab") and desk.current_tab() == "gallery"
		if not working or on_gallery:
			desk.set_tab_busy("gallery", working, text)


func _apply_filter(keep_scroll: bool) -> void:
	_rebuild_facets()
	var open_key := ""
	if viewer.visible and _viewer_index >= 0 and _viewer_index < _shown.size():
		open_key = Thumbs._key(_shown[_viewer_index])
	var got: Dictionary = Filter.prepare(_all, _webp if _videos.button_pressed else [], _state())
	_shown = got.shown
	_pool_total = int(got.total)
	var live := {}
	for item in _shown:
		var key := Thumbs._key(item)
		if _selected.has(key):
			live[key] = true
	_selected = live
	grid.selected = _selected
	grid.set_items(_shown, keep_scroll)
	_paint_count()
	if viewer.visible:
		if open_key == "":
			_close_viewer()
		else:
			var found := -1
			for i in _shown.size():
				if Thumbs._key(_shown[i]) == open_key:
					found = i
					break
			if found < 0:
				_close_viewer()
			else:
				_viewer_index = found


func _on_pressed(item: Dictionary, index: int, shift: bool, ctrl: bool, double_click: bool) -> void:
	var key := Thumbs._key(item)
	if shift and _last_index >= 0:
		var a := mini(_last_index, index)
		var b := maxi(_last_index, index)
		if not ctrl:
			_selected.clear()
		for i in range(a, b + 1):
			_selected[Thumbs._key(_shown[i])] = true
	elif ctrl:
		if _selected.has(key):
			_selected.erase(key)
		else:
			_selected[key] = true
		_last_index = index
	else:
		_selected = {key: true}
		_last_index = index
	if double_click and not shift and not ctrl:
		_open_viewer(index)
	grid.selected = _selected
	grid.refresh_paint()
	_paint_count()


## The ticked pictures (whole gallery rows: path, rel_path, …). Other pages
## (Img2Img, Repair Bay) use them as "Gallery picks". Videos are left out.
func selected_items() -> Array:
	var out: Array = []
	for item in _all:
		if typeof(item) == TYPE_DICTIONARY and _selected.has(Thumbs._key(item)) and not Filter.is_video(item):
			out.append(item)
	return out


func _clear_selection() -> void:
	_selected.clear()
	grid.selected = _selected
	grid.refresh_paint()
	_paint_count()


func _paint_count() -> void:
	var shown := _shown.size()
	var core := "%d of %d shown" % [shown, _pool_total] if shown != _pool_total else "%d pictures" % shown
	count_label.text = "%d selected · %s" % [_selected.size(), core] if _selected.size() else core
	if loaded and desk and desk.has_method("set_gallery_count"):
		desk.set_gallery_count(shown)
	_sync_multi()


func _sync_multi() -> void:
	if _multi_row:
		_multi_row.visible = _selected.size() > 1


func _viewer_button(label: String, callback: Callable) -> Button:
	var button := Button.new()
	button.text = label
	button.pressed.connect(callback)
	viewer_tools.add_child(button)
	return button


func _fit_viewer() -> void:
	if viewer_tex == null or not is_instance_valid(viewer):
		return
	var bounds := viewer.size
	if bounds.x < 40.0 or bounds.y < 40.0:
		return
	var chrome := 96.0
	if viewer_caption.text != "":
		chrome += 22.0
	if viewer_prompt.visible:
		chrome += 36.0
	var max_w := maxf(bounds.x - 48.0, 160.0)
	var max_h := maxf(bounds.y - chrome, 120.0)
	var fitted := Vector2(max_w, max_h)
	var tex := viewer_tex.texture
	if tex != null:
		var ts := tex.get_size()
		if ts.x > 1.0 and ts.y > 1.0:
			var scale := minf(max_w / ts.x, max_h / ts.y)
			fitted = ts * scale
	viewer_zoom.custom_minimum_size = fitted
	viewer_caption.custom_minimum_size = Vector2(minf(fitted.x, max_w), 0)


func _on_viewer_gui(event: InputEvent) -> void:
	if not (event is InputEventMouseButton):
		return
	var mouse := event as InputEventMouseButton
	if not mouse.pressed or mouse.button_index != MOUSE_BUTTON_LEFT:
		return
	if not _outside(viewer_card.get_global_rect(), mouse.global_position):
		return
	_close_viewer()
	get_viewport().set_input_as_handled()


func _outside(card: Rect2, point: Vector2) -> bool:
	return not card.has_point(point)


func _set_prompt_line(text: String) -> void:
	viewer_prompt.text = text
	viewer_prompt.visible = text != ""
	_fit_viewer()


func _prompt_text(value) -> String:
	if value == null:
		return ""
	var text := str(value).strip_edges()
	if text == "(no prompt)" or text == "(no prompt saved)":
		return ""
	return text


func _open_viewer(index: int) -> void:
	if index < 0 or index >= _shown.size():
		return
	_viewer_index = index
	viewer.visible = true
	var item: Dictionary = _shown[index]
	viewer_caption.text = Thumbs._caption(item)
	viewer_tex.texture = null
	viewer_zoom.reset()
	_fit_viewer()
	play_button.visible = Filter.is_video(item)
	if Filter.is_video(item):
		_set_prompt_line("Video: ▶ Play opens it in your own video player.")
		return
	_set_prompt_line("")
	_load_viewer(item)


func _load_viewer(item: Dictionary) -> void:
	var path := Thumbs._path_of(item)
	var stamp := str(item.get("v", ""))
	var disk := Cache.full_file(path, stamp)
	var bytes := Cache.read_bytes(disk)
	var tex := Thumbs.decode_texture(bytes)
	if tex == null:
		var file_res: Dictionary = await ForgeApi.request("GET", "/api/file?path=%s" % path.uri_encode(), null, true, 120.0)
		if not is_inside_tree() or not viewer.visible or not file_res.ok:
			bytes = PackedByteArray()
		else:
			bytes = file_res.bytes
			tex = Thumbs.decode_texture(bytes)
			if tex != null:
				Cache.write_bytes(disk, bytes)
	if is_inside_tree() and viewer.visible and tex != null:
		viewer_tex.texture = tex
		_fit_viewer()
	var prompt_res: Dictionary = await ForgeApi.request("GET", "/api/gallery/prompt-fields?path=%s" % path.uri_encode())
	if is_inside_tree() and viewer.visible and _viewer_index >= 0 and _viewer_index < _shown.size() and Thumbs._key(_shown[_viewer_index]) == Thumbs._key(item):
		if prompt_res.ok:
			_set_prompt_line(_prompt_text(prompt_res.json.get("positive", "")))
		else:
			_set_prompt_line("")


func _step_viewer(delta: int) -> void:
	if _shown.is_empty():
		return
	var next := clampi(_viewer_index + delta, 0, _shown.size() - 1)
	_open_viewer(next)


func _close_viewer() -> void:
	viewer.visible = false
	_viewer_index = -1


func _copy_image() -> void:
	if viewer_tex == null or viewer_tex.texture == null:
		ForgeApi.notify("The picture is not on screen yet.", true)
		return
	var image := viewer_tex.texture.get_image()
	if image == null or image.is_empty():
		ForgeApi.notify("The picture is not on screen yet.", true)
		return
	var tmp := "user://clipboard_preview.png"
	if image.save_png(tmp) != OK:
		ForgeApi.notify("Could not copy the picture.", true)
		return
	var path := ProjectSettings.globalize_path(tmp)
	var code := -1
	if OS.get_name() == "Windows":
		# Windows: the .NET clipboard (it needs an STA PowerShell).
		var ps := "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $i=[System.Drawing.Image]::FromFile('%s'); [System.Windows.Forms.Clipboard]::SetImage($i); $i.Dispose()" % path.replace("'", "''")
		code = OS.execute("powershell.exe", ["-NoProfile", "-STA", "-Command", ps])
	else:
		var quoted := "'" + path.replace("'", "'\\''") + "'"
		var shell := "wl-copy -t image/png < %s || xclip -selection clipboard -t image/png -i %s" % [quoted, quoted]
		code = OS.execute("bash", ["-c", shell])
	if code == 0:
		ForgeApi.notify("Picture copied.", false)
	else:
		ForgeApi.notify("Could not copy the picture.", true)


## Tick every picture the filters show (videos too, like the web).
func select_all_shown() -> void:
	for item in _shown:
		if typeof(item) == TYPE_DICTIONARY:
			_selected[Thumbs._key(item)] = true
	grid.selected = _selected
	grid.refresh_paint()
	_paint_count()


func _play_viewer() -> void:
	if _viewer_index < 0 or _viewer_index >= _shown.size() or desk == null:
		return
	var item: Dictionary = _shown[_viewer_index]
	var path := Thumbs._path_of(item)
	desk.play_video("/api/file?path=%s" % path.uri_encode(), path.get_file())


## A picture's saved recipe back into the Conjure page (web: Send to Quick Conjure).
func send_to_conjure(item: Dictionary) -> void:
	var rel := str(item.get("rel_path", item.get("path", "")))
	if rel == "" or desk == null:
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/gallery/prompt-fields?path=%s" % rel.uri_encode(), null, false, 20.0)
	if not is_inside_tree():
		return
	if not res.ok or typeof(res.json) != TYPE_DICTIONARY or res.json.is_empty():
		ForgeApi.notify("No recipe saved for that picture.", true)
		return
	_close_viewer()
	desk.conjure.load_recipe(res.json)
	desk._show("conjure")
	ForgeApi.notify("Loaded into Conjure", false)


func _to_vision() -> void:
	var items := selected_items()
	if items.is_empty() or desk == null or desk.get("vision_panel") == null:
		ForgeApi.notify("Tick a picture first.", true)
		return
	desk._show("vision")
	desk.vision_panel.set_from_item(items[0])


func _fix_types(button: Button) -> void:
	button.disabled = true
	button.text = "Fixing…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/gallery/repair-extensions", {"apply": true}, false, 600.0)
	if not is_inside_tree():
		return
	button.disabled = false
	button.text = "Fix file types"
	if not res.ok:
		ForgeApi.notify("Could not fix: %s" % res.error, true)
		return
	var n: int = (res.json.get("renamed", []) as Array).size() if typeof(res.json.get("renamed")) == TYPE_ARRAY else 0
	if n:
		ForgeApi.notify("Fixed %d file name(s)" % n, false)
		reload()
	else:
		ForgeApi.notify("Checked %s files — all names already correct" % str(res.json.get("checked", "?")).trim_suffix(".0"), false)


func _move_to_character() -> void:
	if _selected.is_empty() or desk == null:
		ForgeApi.notify("Tick pictures first.", true)
		return
	var n := _selected.size()
	var who: String = await desk.ask("Move %d picture(s) to which character? (blank = just the date folder)" % n, "character name — blank = just the date folder")
	if desk.ask_cancelled or not is_inside_tree():
		return
	var paths: Array = _selected.keys()
	var res: Dictionary = await ForgeApi.request("POST", "/api/gallery/move", {"paths": paths, "character": who.strip_edges()}, false, 300.0)
	if not is_inside_tree():
		return
	if not res.ok:
		ForgeApi.notify("Move failed: %s" % res.error, true)
		return
	var where := "“%s”" % str(res.json["character"]) if str(res.json.get("character", "")) != "" else "the date folders"
	var bits: PackedStringArray = ["Moved %s into %s" % [str(res.json.get("count", 0)).trim_suffix(".0"), where]]
	var skipped: Array = res.json.get("skipped", []) if typeof(res.json.get("skipped")) == TYPE_ARRAY else []
	var errors: Array = res.json.get("errors", []) if typeof(res.json.get("errors")) == TYPE_ARRAY else []
	if not skipped.is_empty():
		bits.append("%d already there" % skipped.size())
	if not errors.is_empty():
		bits.append("%d failed" % errors.size())
	ForgeApi.notify(" · ".join(bits), not errors.is_empty())
	_selected.clear()
	reload()


## Upload: one request per file date, so each lands in the day it was made.
func _upload_files(paths: PackedStringArray) -> void:
	if desk == null or paths.is_empty():
		return
	var who: String = await desk.ask("Upload %d file(s) into which character? (blank = just the date folder)" % paths.size(), "character name — blank = unsorted")
	if desk.ask_cancelled or not is_inside_tree():
		return
	var groups := upload_groups(paths)
	var saved := 0
	var problems: Array = []
	for day in groups:
		var files: Array = []
		for p in groups[day]:
			var bytes := FileAccess.get_file_as_bytes(p)
			if bytes.is_empty():
				problems.append("%s: could not read it" % p.get_file())
				continue
			files.append({"name": p.get_file(), "bytes": bytes, "mime": ForgeApi.mime_for(p.get_file())})
		if files.is_empty():
			continue
		status.text = "Uploading %d file(s)…" % files.size()
		var form: Dictionary = ForgeApi.multipart(files, "files", {"character": who.strip_edges(), "day": day})
		var res: Dictionary = await ForgeApi.request_raw("POST", "/api/gallery/upload", form["body"], form["content_type"], 1800.0)
		if not is_inside_tree():
			return
		if not res.ok:
			status.text = ""
			ForgeApi.notify("Upload failed: %s" % res.error, true)
			return
		saved += int(res.json.get("count", 0))
		for x in res.json.get("skipped", []):
			problems.append(str(x))
		for x in res.json.get("errors", []):
			problems.append(str(x))
	status.text = "\n".join(PackedStringArray(problems)) if not problems.is_empty() else ""
	ForgeApi.notify("Uploaded %d file(s)%s%s" % [saved, (" into “%s”" % who.strip_edges()) if who.strip_edges() != "" else " into the date folder", (" · %d skipped" % problems.size()) if not problems.is_empty() else ""], not problems.is_empty())
	reload()


## Files grouped by the day they were last changed (YYYY-MM-DD, local time).
static func upload_groups(paths: PackedStringArray) -> Dictionary:
	var out := {}
	var bias := int(Time.get_time_zone_from_system().get("bias", 0)) * 60
	for p in paths:
		var t := FileAccess.get_modified_time(p)
		var day := Time.get_date_string_from_unix_time(t + bias) if t > 0 else ""
		if not out.has(day):
			out[day] = []
		out[day].append(p)
	return out


func note_finished_picture(entry: Dictionary, show_now: bool) -> void:
	var rel := str(entry.get("rel_path", entry.get("path", ""))).replace("\\", "/").strip_edges()
	if rel == "":
		return
	var item := {
		"rel_path": rel,
		"path": str(entry.get("path", rel)).replace("\\", "/"),
		"filename": rel.get_file(),
		"v": str(entry.get("v", "")),
		"display_name": str(entry.get("label", rel.get_file())),
	}
	if Filter.is_video(item):
		return
	# A new picture goes to the top of the grid. It never opens the big viewer
	# by itself (the user does not want that): double-click opens one.
	if loaded:
		_place_finished(item, show_now)
	_enqueue_download(item)


func _place_finished(item: Dictionary, show_now: bool) -> int:
	if not loaded:
		return -1
	var key := Thumbs._key(item)
	if key == "":
		return -1
	var found := -1
	for i in _all.size():
		if typeof(_all[i]) == TYPE_DICTIONARY and Thumbs._key(_all[i]) == key:
			found = i
			break
	if found >= 0:
		_all.remove_at(found)
	_all.insert(0, item)
	_apply_filter(true)
	if not show_now:
		return -1
	for i in _shown.size():
		if typeof(_shown[i]) == TYPE_DICTIONARY and Thumbs._key(_shown[i]) == key:
			return i
	return -1


func _enqueue_download(item: Dictionary) -> void:
	_fresh.append(item)
	if _fresh_busy:
		return
	_fresh_busy = true
	_drain_fresh()


func _drain_fresh() -> void:
	while is_inside_tree() and not _fresh.is_empty():
		var item: Dictionary = _fresh.pop_front()
		await _prefetch_item(item)
	_fresh_busy = false


func _copy_prompt(detailed: bool) -> void:
	if _viewer_index < 0 or _viewer_index >= _shown.size():
		return
	var path := Thumbs._path_of(_shown[_viewer_index])
	if path == "":
		ForgeApi.notify("That picture has no file.", true)
		return
	var text := ""
	if detailed:
		var card: Dictionary = await ForgeApi.request("GET", "/api/gallery/prompt?path=%s" % path.uri_encode())
		if not is_inside_tree():
			return
		text = _prompt_text(card.json.get("text", "")) if card.ok else ""
		if text == "":
			ForgeApi.notify("No detailed prompt saved for that picture.", true)
			return
		DisplayServer.clipboard_set(text)
		ForgeApi.notify("Detailed prompt copied.", false)
		return
	var fields: Dictionary = await ForgeApi.request("GET", "/api/gallery/prompt-fields?path=%s" % path.uri_encode())
	if not is_inside_tree():
		return
	text = _prompt_text(fields.json.get("positive", "")) if fields.ok else ""
	if text == "":
		ForgeApi.notify("No prompt saved for that picture.", true)
		return
	DisplayServer.clipboard_set(text)
	ForgeApi.notify("Prompt copied.", false)


func _download_viewer() -> void:
	if _saving or _viewer_index < 0 or _viewer_index >= _shown.size():
		return
	var item: Dictionary = _shown[_viewer_index]
	var path := Thumbs._path_of(item)
	if path == "":
		ForgeApi.notify("This picture has no file path.", true)
		return
	_saving = true
	_set_download_busy(true, "Saving picture…")
	var stamp := str(item.get("v", ""))
	var bytes := Cache.read_bytes(Cache.full_file(path, stamp))
	if bytes.is_empty():
		var url := "/api/file?path=%s&download=1" % path.uri_encode()
		if stamp != "":
			url += "&v=" + stamp.uri_encode()
		var res: Dictionary = await ForgeApi.request("GET", url, null, true, 180.0)
		if not is_inside_tree():
			return
		if not res.ok or res.bytes.is_empty():
			_set_download_busy(false, "")
			_saving = false
			ForgeApi.notify(str(res.error) if str(res.error) != "" else "Could not download the picture.", true)
			return
		bytes = res.bytes
		Cache.write_bytes(Cache.full_file(path, stamp), bytes)
	_set_download_busy(false, "")
	_ask_save(_safe_filename(path), bytes, "Save picture")


func _download_selected() -> void:
	if _saving:
		return
	if _selected.is_empty():
		ForgeApi.notify("Select pictures first.", true)
		return
	var paths: Array = []
	for key in _selected.keys():
		var rel := str(key)
		if rel != "":
			paths.append(rel)
	if paths.is_empty():
		ForgeApi.notify("Select pictures first.", true)
		return
	_saving = true
	_set_download_busy(true, "Zipping %d pictures…" % paths.size())
	var res: Dictionary = await ForgeApi.request("POST", "/api/gallery/zip", {"paths": paths}, true, 300.0)
	if not is_inside_tree():
		return
	_set_download_busy(false, "")
	if not res.ok or res.bytes.is_empty():
		_saving = false
		ForgeApi.notify(str(res.error) if str(res.error) != "" else "Could not zip the selection.", true)
		return
	var headers: PackedStringArray = res.get("headers", PackedStringArray())
	_ask_save(_safe_filename(_name_from_headers(headers, "forge_selection.zip")), res.bytes, "Save pictures")


func _set_download_busy(on: bool, text: String) -> void:
	if desk and desk.has_method("set_tab_busy"):
		desk.set_tab_busy("download", on, text)


func _ask_save(filename: String, bytes: PackedByteArray, title: String) -> void:
	_pending_bytes = bytes
	_save_dialog.title = title
	_save_dialog.current_file = filename
	var ext := filename.get_extension().to_lower()
	if ext == "zip":
		_save_dialog.filters = PackedStringArray(["*.zip ; Zip"])
	elif ext != "":
		_save_dialog.filters = PackedStringArray(["*.%s ; Picture" % ext])
	else:
		_save_dialog.filters = PackedStringArray([])
	var folder := _save_start_dir()
	if folder != "":
		_save_dialog.current_dir = folder
	_save_dialog.popup_centered_ratio(0.7)


func _save_start_dir() -> String:
	if _save_dir != "" and DirAccess.dir_exists_absolute(_save_dir):
		return _save_dir
	var home := OS.get_environment("HOME")
	var downloads := home.path_join("Downloads")
	if downloads != "" and DirAccess.dir_exists_absolute(downloads):
		return downloads
	return home


func _on_save_chosen(path: String) -> void:
	var bytes := _pending_bytes
	_pending_bytes = PackedByteArray()
	_save_dir = path.get_base_dir()
	var wrote := _write_download(path, bytes)
	_set_download_busy(false, "")
	_saving = false
	if wrote:
		ForgeApi.notify("Saved to %s" % path, false)
	else:
		ForgeApi.notify("Could not save the file.", true)


func _on_save_canceled() -> void:
	_pending_bytes = PackedByteArray()
	_set_download_busy(false, "")
	_saving = false


func _write_download(path: String, bytes: PackedByteArray) -> bool:
	if path == "" or bytes.is_empty():
		return false
	DirAccess.make_dir_recursive_absolute(path.get_base_dir())
	var handle := FileAccess.open(path, FileAccess.WRITE)
	if handle == null:
		return false
	handle.store_buffer(bytes)
	return true


func _safe_filename(name: String) -> String:
	var base := name.replace("\\", "/").split("/")[-1]
	var out := ""
	for i in base.length():
		var ch := base.substr(i, 1)
		var ok := (ch >= "a" and ch <= "z") or (ch >= "A" and ch <= "Z") or (ch >= "0" and ch <= "9") or "._-()+".contains(ch)
		out += ch if ok else "_"
	if out == "" or out == "." or out == "..":
		return "image.webp"
	return out


func _name_from_headers(headers: PackedStringArray, fallback: String) -> String:
	for header in headers:
		var lower := header.to_lower()
		var idx := lower.find("filename=")
		if idx < 0:
			continue
		var rest := header.substr(idx + 9).strip_edges()
		if rest.begins_with("\""):
			var end := rest.find("\"", 1)
			rest = rest.substr(1, end - 1) if end > 1 else rest.substr(1)
		else:
			var semi := rest.find(";")
			if semi >= 0:
				rest = rest.substr(0, semi)
		rest = rest.strip_edges()
		if rest != "":
			return rest
	return fallback


func _unhandled_input(event: InputEvent) -> void:
	if not viewer.visible:
		return
	if event is InputEventKey and event.pressed and not event.echo:
		if event.keycode == KEY_ESCAPE:
			_close_viewer()
			get_viewport().set_input_as_handled()
		elif event.keycode == KEY_LEFT:
			_step_viewer(-1)
			get_viewport().set_input_as_handled()
		elif event.keycode == KEY_RIGHT:
			_step_viewer(1)
			get_viewport().set_input_as_handled()


func _delete_selected() -> void:
	if _selected.is_empty():
		ForgeApi.notify("Select pictures first.", true)
		return
	var n := _selected.size()
	if desk and not await desk.confirm_destroy("Destroy pictures?", "Send %d file(s) to The Forge recycle bin?" % n):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/gallery/delete", {"paths": _selected.keys()})
	if not res.ok:
		ForgeApi.notify(str(res.error), true)
		return
	if (res.json.get("errors", []) as Array).size():
		ForgeApi.notify("Some files were not removed.", true)
	_selected.clear()
	_close_viewer()
	ForgeApi.notify("Destroyed %d" % n, false)
	reload()


func _delete_viewer() -> void:
	if _viewer_index < 0 or _viewer_index >= _shown.size():
		return
	var key := Thumbs._key(_shown[_viewer_index])
	_selected = {key: true}
	_delete_selected()


func _labeled(title: String, control: Control) -> Control:
	var wrap := VBoxContainer.new()
	wrap.add_theme_constant_override("separation", 2)
	var label := Label.new()
	label.text = title
	label.add_theme_font_size_override("font_size", 12)
	label.add_theme_color_override("font_color", Art.MUTED)
	wrap.add_child(label)
	wrap.add_child(control)
	return wrap


func _options(parent: Node, title: String, choices: Array) -> OptionButton:
	var button := OptionButton.new()
	button.custom_minimum_size = Vector2(156, 0)
	for choice in choices:
		button.add_item(str(choice[0]))
		button.set_item_metadata(button.item_count - 1, str(choice[1]))
	button.select(0)
	parent.add_child(_labeled(title, button))
	return button


func _date_field(parent: Node, title: String) -> LineEdit:
	var edit := LineEdit.new()
	edit.placeholder_text = "YYYY-MM-DD"
	edit.custom_minimum_size = Vector2(140, 36)
	edit.text_changed.connect(func(_t): _schedule_filter())
	parent.add_child(_labeled(title, edit))
	return edit


func _chosen(button: OptionButton, fallback: String) -> String:
	if button.selected < 0:
		return fallback
	var meta = button.get_item_metadata(button.selected)
	return fallback if meta == null else str(meta)


func _select(button: OptionButton, value: String) -> void:
	for i in button.item_count:
		if str(button.get_item_metadata(i)) == value:
			button.select(i)
			return
	if value == "":
		return
	var label := value if value.length() <= 44 else "…" + value.substr(value.length() - 42)
	button.add_item(label)
	button.set_item_metadata(button.item_count - 1, value)
	button.select(button.item_count - 1)


func _date_text(edit: LineEdit) -> String:
	var text := edit.text.strip_edges()
	if text.length() == 10 and text.substr(4, 1) == "-" and text.substr(7, 1) == "-":
		return text
	return ""


func _boxes_all() -> bool:
	var popup := _boxes_btn.get_popup()
	if popup.item_count == 0:
		return _saved_boxes_all
	return popup.is_item_checked(0)


func _boxes_on() -> Array:
	var ids: Array = []
	var popup := _boxes_btn.get_popup()
	for i in range(1, popup.item_count):
		if popup.is_item_checked(i):
			ids.append(str(popup.get_item_metadata(i)))
	return ids


func _state() -> Dictionary:
	return {
		"q": search.text.strip_edges(),
		"batch": _chosen(_batch, ""),
		"model": _chosen(_model, ""),
		"character": _chosen(_character, ""),
		"category": _chosen(_rating, ""),
		"mtype": _chosen(_type, ""),
		"from": _date_text(_from),
		"to": _date_text(_to),
		"sort": _chosen(_sort, "new"),
		"face": _chosen(_face, "post"),
		"show_videos": _videos.button_pressed,
		"run": _chosen(_run, ""),
		"boxes_all": _boxes_all(),
		"boxes_on": _boxes_on(),
	}


func _schedule_filter() -> void:
	if _filling:
		return
	_search_timer.start(0.18)


func _on_pick(_index: int) -> void:
	if _filling:
		return
	_save_filters()
	_apply_filter(false)


func _on_source(_index: int) -> void:
	if _filling:
		return
	_save_filters()
	reload()


func _on_videos(on: bool) -> void:
	if _filling:
		return
	_save_filters()
	if on:
		_fetch_webp()
	else:
		_apply_filter(false)


func _on_box_item(index: int) -> void:
	if _filling:
		return
	var popup := _boxes_btn.get_popup()
	if str(popup.get_item_metadata(index)) == "__all__":
		var on := popup.is_item_checked(0)
		for i in range(1, popup.item_count):
			popup.set_item_checked(i, on)
			popup.set_item_disabled(i, on)
	else:
		var every := popup.item_count > 1
		for i in range(1, popup.item_count):
			if not popup.is_item_checked(i):
				every = false
		popup.set_item_checked(0, every)
		for i in range(1, popup.item_count):
			popup.set_item_disabled(i, every)
	_saved_boxes_all = _boxes_all()
	_saved_boxes_on = _boxes_on()
	_boxes_btn.text = "All" if _saved_boxes_all else "%d boxes" % _saved_boxes_on.size()
	_save_filters()
	_apply_filter(false)


func _load_filters() -> void:
	var raw = ForgeApi.section_pref("gallery", "filters", {})
	if typeof(raw) != TYPE_DICTIONARY:
		_rebuild_boxes()
		return
	_filling = true
	search.text = str(raw.get("q", ""))
	_select(_source, str(raw.get("source", "all")))
	_select(_run, str(raw.get("run", "")))
	_select(_face, str(raw.get("face", "post")))
	_select(_batch, str(raw.get("batch", "")))
	_select(_model, str(raw.get("model", "")))
	_select(_character, str(raw.get("character", "")))
	_select(_type, str(raw.get("mtype", "")))
	_select(_rating, str(raw.get("category", "")))
	_select(_sort, str(raw.get("sort", "new")))
	_from.text = str(raw.get("from", ""))
	_to.text = str(raw.get("to", ""))
	_videos.button_pressed = bool(raw.get("show_videos", false))
	_saved_boxes_all = bool(raw.get("boxes_all", true))
	var picked = raw.get("boxes_on", [])
	_saved_boxes_on = picked if typeof(picked) == TYPE_ARRAY else []
	_filling = false
	_rebuild_boxes()


func _save_filters() -> void:
	var state := _state()
	state["source"] = _chosen(_source, "all")
	_saved_boxes_all = bool(state.boxes_all)
	_saved_boxes_on = state.boxes_on
	ForgeApi.set_section_pref("gallery", "filters", state)


func reset_filters(save := true) -> void:
	var source_was := _chosen(_source, "all")
	_filling = true
	search.text = ""
	_select(_source, "all")
	_select(_run, "")
	_select(_face, "post")
	_videos.button_pressed = false
	_select(_batch, "")
	_select(_model, "")
	_select(_character, "")
	_select(_type, "")
	_select(_rating, "")
	_from.text = ""
	_to.text = ""
	_select(_sort, "new")
	_saved_boxes_all = true
	_saved_boxes_on = []
	_boxes_btn.set_meta("sig", "")
	_rebuild_boxes()
	_filling = false
	if _search_timer:
		_search_timer.stop()
	if not save:
		_apply_filter(false)
		return
	_save_filters()
	if source_was != "all":
		reload()
	else:
		_apply_filter(false)


func _rebuild_facets() -> void:
	var state := _state()
	_fill(_run, Filter.run_ids(_all), _chosen(_run, ""), "All runs")
	_fill(_batch, Filter.facet_values(_all, state, "batch_name"), _chosen(_batch, ""), "All batches")
	_fill(_model, Filter.facet_values(_all, state, "checkpoint"), _chosen(_model, ""), "All models")
	_fill(_character, Filter.facet_values(_all, state, "character_name"), _chosen(_character, ""), "All characters")


func _fill(button: OptionButton, values: Array, current: String, all_label: String) -> void:
	var vals: Array = values.duplicate()
	if current != "" and not vals.has(current):
		vals.append(current)
	var sig := all_label
	for value in vals:
		sig += "|" + str(value)
	if str(button.get_meta("sig", "")) == sig and _chosen(button, "") == current:
		return
	var was := _filling
	_filling = true
	button.clear()
	button.add_item(all_label)
	button.set_item_metadata(0, "")
	var pick := 0
	for value in vals:
		var text := str(value)
		var label := text if text.length() <= 44 else "…" + text.substr(text.length() - 42)
		button.add_item(label)
		button.set_item_metadata(button.item_count - 1, text)
		if text == current:
			pick = button.item_count - 1
	button.select(pick)
	button.set_meta("sig", sig)
	_filling = was


func _rebuild_boxes() -> void:
	var popup := _boxes_btn.get_popup()
	var sig := ""
	for box in _boxes:
		if typeof(box) == TYPE_DICTIONARY:
			sig += str(box.get("id", "")) + "|"
	if str(_boxes_btn.get_meta("sig", "")) == sig and popup.item_count > 0:
		return
	var was := _filling
	_filling = true
	popup.clear()
	popup.add_check_item("All")
	popup.set_item_metadata(0, "__all__")
	popup.set_item_checked(0, _saved_boxes_all)
	var shown := 0
	for box in _boxes:
		if typeof(box) != TYPE_DICTIONARY:
			continue
		var id := str(box.get("id", ""))
		var box_name := str(box.get("name", id))
		popup.add_check_item(box_name)
		var idx := popup.item_count - 1
		popup.set_item_metadata(idx, id)
		var on := _saved_boxes_all or _saved_boxes_on.has(id)
		popup.set_item_checked(idx, on)
		popup.set_item_disabled(idx, _saved_boxes_all)
		if on:
			shown += 1
	_boxes_btn.set_meta("sig", sig)
	_boxes_btn.text = "All" if _saved_boxes_all else "%d boxes" % shown
	_filling = was


func _fetch_webp() -> void:
	_webp_token += 1
	var token := _webp_token
	var res: Dictionary = await ForgeApi.request("GET", "/api/video/webp?limit=200&webp=1&video=1", null, false, 60.0)
	if not is_inside_tree() or token != _webp_token or not _videos.button_pressed:
		return
	_webp = []
	if res.ok:
		var rows = res.json.get("items", [])
		if typeof(rows) == TYPE_ARRAY:
			for row in rows:
				if typeof(row) != TYPE_DICTIONARY:
					continue
				var path := str(row.get("path", ""))
				var file_name := str(row.get("file", ""))
				var is_webp := bool(row.get("webp", false))
				_webp.append({
					"rel_path": path,
					"path": path,
					"filename": file_name,
					"display_name": file_name,
					"bucket": "animated webp" if is_webp else "video on disk",
					"run_id": "",
					"meta": {"size": row.get("size", ""), "frames": row.get("frames", 0), "fps": row.get("fps", 0)},
					"webp": is_webp,
					"src_url": str(row.get("src", "")),
				})
	_apply_filter(true)
