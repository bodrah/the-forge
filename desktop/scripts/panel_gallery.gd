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
var _keys: Dictionary = {}       # every picture in _all, by its key
var _rev := 0                    # goes up when _all changes
var _facets_for := ""            # what the drop-down lists were filled for
var _filter_token := 0
var _again := false              # somebody asked for the list while it was loading
var _full_at := 0                # when the whole list was last read (msec)
var _missed := false             # a picture was saved, but nobody said which one
var _late: Array = []            # pictures that finished while a list was being read
var _dirty: Dictionary = {}      # folders with new pictures
var _merging := false
var _merge_timer: Timer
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
	Filter.warm()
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
		_filter_soon(false)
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
	_merge_timer = Timer.new()
	_merge_timer.one_shot = true
	_merge_timer.timeout.connect(refresh_new)
	add_child(_merge_timer)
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
	if big_list():
		if _age() < (MISSED_MS if _missed else FULL_MS):
			refresh_new()
			return
	else:
		# With push on, a saved picture is announced: this is only a backup then,
		# every 4th beat (2 minutes).
		_auto_n += 1
		if desk and desk.has_method("push_live") and desk.push_live() and _auto_n % 4 != 0:
			return
	reload()


## A long list (26,000 pictures = 60 MB) is read whole only now and then. New
## pictures come from the progress boards, their details from their own folder.
const BIG_LIST := 3000
const FULL_MS := 600000
const MISSED_MS := 120000
const MERGE_WAIT := 10.0
const MERGE_MAX := 8             # folders read in one go
const MERGE_ALL := 40            # more than this: the whole list is cheaper


func big_list() -> bool:
	return loaded and _all.size() >= BIG_LIST


func _age() -> int:
	return Time.get_ticks_msec() - _full_at


## A picture was saved, but no board names it (made by another page or person).
func missed_one() -> void:
	_missed = true
	if loaded and _age() >= MISSED_MS:
		reload()


## The page was opened again: show what happened meanwhile.
func catch_up() -> void:
	if not loaded or _loading:
		return
	if not big_list() or _missed or _age() >= FULL_MS or _dirty.size() > MERGE_ALL:
		reload()
	else:
		refresh_new()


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
		_again = true
		return
	_loading = true
	await _reload()
	_loading = false
	if not is_inside_tree():
		return
	_show_busy("")
	if _again:
		_again = false
		reload()


## Everything slow (unpack, sort, filter, save) happens in a worker. The window
## only swaps the finished list in, so it never stands still.
func _reload() -> void:
	var source := _chosen(_source, "all").uri_encode()
	var url := "/api/gallery?source=%s" % source
	var file := ForgeApi.saved_file(url)
	# First look: the saved list shows at once, the fresh one replaces it later.
	if not loaded:
		_show_busy("Loading the gallery…")
		var state := _state()
		var saved: Dictionary = await ForgeApi.in_worker(func():
			return _build(FileAccess.get_file_as_bytes(file), "", state, 0))
		if not is_inside_tree():
			return
		if int(saved.n) > 0:
			_take(saved, source)
			_show_busy("")
	# The 30 s auto refresh stays quiet; only the first load shows the bar.
	if not loaded:
		_show_busy("Loading the gallery…")
	_late.clear()
	var res: Dictionary = await ForgeApi.request("GET", url, null, true, 180.0, false, false, 131072)
	if not is_inside_tree():
		return
	if not res.ok:
		status.add_theme_color_override("font_color", Art.DANGER)
		if loaded and _list_source == source:
			status.text = NOTE_OFFLINE      # keep the pictures on screen
		else:
			_show_busy("")
			count_label.text = "Gallery did not load"
			status.text = res.error
		return
	var body: PackedByteArray = res.bytes
	res.clear()
	var known := _list_sig if loaded and _list_source == source and not _relayout and not _drive_out else 0
	var want := _state()
	var got: Dictionary = await ForgeApi.in_worker(func(): return _build(body, file, want, known))
	if not is_inside_tree():
		return
	if not got.same and int(got.n) == 0 and not _all.is_empty() and _list_source == source:
		# The Forge answered but lists no pictures at all: its picture drive (D:)
		# is gone. Keep the saved pictures; the 30 s refresh brings the real list
		# back when the drive returns. The empty answer is never saved.
		_drive_out = true
		_full_at = 0
		status.add_theme_color_override("font_color", Art.DANGER)
		status.text = NOTE_DRIVE
		return
	_full_at = Time.get_ticks_msec()
	_missed = false
	_dirty.clear()
	for row in _late:
		_dirty[str(row.get("run_id", ""))] = true
	if _drive_out:
		_drive_out = false
		_cache_skip.clear()             # pictures that failed while it was gone load now
	if status.text == NOTE_OFFLINE or status.text == NOTE_DRIVE:
		status.text = ""
		status.remove_theme_color_override("font_color")
	# Same answer as last time: nothing new, so leave the grid exactly as it is.
	if got.same:
		_late.clear()
		return
	_relayout = false
	_take(got, source)


## A gallery answer -> everything the page shows. Runs in a worker.
static func _build(body: PackedByteArray, file: String, state: Dictionary, known: int) -> Dictionary:
	if body.is_empty():
		return {"same": false, "n": 0}
	var sig := hash(body)
	if known != 0 and sig == known:
		return {"same": true, "n": 0}
	var json := JSON.new()
	var data = json.data if json.parse(body.get_string_from_utf8()) == OK else null
	var items = data.get("items", []) if typeof(data) == TYPE_DICTIONARY else []
	if typeof(items) != TYPE_ARRAY or (items as Array).is_empty():
		return {"same": false, "n": 0, "sig": sig, "all": [], "boxes": [], "keys": {}, "facets": Filter.facets([], state), "shown": [], "total": 0, "state": _state_sig(state)}
	if file != "":
		# Written beside the old copy first: a half copy can never take its place.
		var f := FileAccess.open(file + ".part", FileAccess.WRITE)
		if f and f.store_buffer(body):
			f.close()
			DirAccess.rename_absolute(file + ".part", file)
	var out := _arrange(items, state)
	out["sig"] = sig
	var boxes = data.get("boxes", [])
	out["boxes"] = boxes if typeof(boxes) == TYPE_ARRAY else []
	return out


## Runs in a worker: the list, its keys, the drop-down lists and the filtered rows.
static func _arrange(items: Array, state: Dictionary) -> Dictionary:
	Filter.index(items)
	var keys := {}
	for item in items:
		if typeof(item) == TYPE_DICTIONARY:
			keys[Thumbs._key(item)] = true
	var got: Dictionary = Filter.prepare(items, state.get("webp", []), state)
	return {"same": false, "n": items.size(), "all": items, "keys": keys, "facets": Filter.facets(items, state),
		"shown": got.shown, "total": got.total, "state": _state_sig(state)}


## The same number = the same filters. With "All" boxes the ticks do not matter.
static func _state_sig(state: Dictionary) -> int:
	var plain := state.duplicate()
	if bool(plain.get("boxes_all", true)):
		plain.erase("boxes_on")
	return plain.hash()


## New pictures were named: read only the folders they are in, for their details.
func refresh_new() -> void:
	if not loaded or _loading or _merging or _dirty.is_empty():
		return
	var source := _chosen(_source, "all")
	if _dirty.size() > MERGE_ALL or _dirty.has("") or (source != "all" and source != "generated"):
		_dirty.clear()
		_missed = true
		if _age() >= MISSED_MS:
			reload()
		return
	_merging = true
	var folders := _dirty.keys().slice(0, MERGE_MAX)
	for folder in folders:
		_dirty.erase(folder)
	var rows: Array = []
	_late.clear()
	for folder in folders:
		var url := "/api/gallery?source=%s&run_id=%s" % [source, str(folder).uri_encode()]
		var res: Dictionary = await ForgeApi.request("GET", url, null, true, 60.0, false, false)
		if not is_inside_tree():
			return
		if res.ok:
			rows.append(res.bytes)
	if _loading or rows.is_empty() or source != _list_source:
		_merging = false
		return
	var base := _all.duplicate()
	var state := _state()
	var rev := _rev
	var got: Dictionary = await ForgeApi.in_worker(func(): return _merge(base, rows, folders, state))
	_merging = false
	if not is_inside_tree() or _loading or source != _list_source:
		return
	got["sig"] = _list_sig
	got["boxes"] = _boxes
	if rev != _rev:
		return                              # the whole list was read meanwhile
	_take(got, source)
	if not _dirty.is_empty() and _merge_timer.is_stopped():
		_merge_timer.start(MERGE_WAIT)


## Runs in a worker: put the rows of some folders into a copy of the list.
static func _merge(base: Array, bodies: Array, folders: Array, state: Dictionary) -> Dictionary:
	var fresh := {}
	for body in bodies:
		var json := JSON.new()
		if json.parse(body.get_string_from_utf8()) != OK or typeof(json.data) != TYPE_DICTIONARY:
			continue
		for item in json.data.get("items", []):
			if typeof(item) == TYPE_DICTIONARY and folders.has(str(item.get("run_id", ""))):
				fresh[Thumbs._key(item)] = item
	for i in base.size():
		if typeof(base[i]) == TYPE_DICTIONARY:
			var key := Thumbs._key(base[i])
			if fresh.has(key):
				base[i] = fresh[key]
				fresh.erase(key)
	return _arrange(fresh.values() + base, state)


## The link came back: read the list again and lay the grid out again, so
## pictures that could not load while it was gone load now.
func on_link_back() -> void:
	_relayout = true
	_cache_skip.clear()
	if loaded and not _loading:
		reload()


## Put a finished list on screen (made by _build or _merge).
func _take(got: Dictionary, source: String) -> void:
	var old_all := _all
	var old_shown := _shown
	_list_sig = int(got.sig)
	_list_source = source
	_boxes = got.boxes
	_rebuild_boxes()
	_all = got.all
	_keys = got.keys
	_rev += 1
	loaded = true
	if int(got.state) == _state_sig(_state()):
		_paint_facets(got.facets)
		_show_rows(got.shown, int(got.total), true)
	else:
		_apply_filter(true)             # a filter changed while the list was read
	for row in _late:
		_add_row(row)
	if not _late.is_empty():
		_late.clear()
		grid.refresh_paint()
		_paint_count()
	_kick_prefetch()
	if _videos.button_pressed:
		_fetch_webp()
	# Letting go of 26,000 rows takes half a second: not here.
	ForgeApi.in_worker(func():
		old_shown.clear()
		old_all.clear())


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
	_filter_token += 1
	_rebuild_facets()
	var got: Dictionary = Filter.prepare(_all, _webp if _videos.button_pressed else [], _state())
	_show_rows(got.shown, int(got.total), keep_scroll)


## A filter was changed by hand. A long list is filtered in a worker, so typing
## in the search box stays smooth; only the newest answer is used.
func _filter_soon(keep_scroll: bool) -> void:
	if not big_list():
		_apply_filter(keep_scroll)
		return
	_filter_token += 1
	var token := _filter_token
	var rows := _all.duplicate()
	var state := _state()
	var rev := _rev
	var got: Dictionary = await ForgeApi.in_worker(func():
		var out: Dictionary = Filter.prepare(rows, state.webp, state)
		out["facets"] = Filter.facets(rows, state)
		return out)
	if not is_inside_tree() or token != _filter_token:
		return
	if rev != _rev or _all.size() != rows.size():
		_filter_soon(keep_scroll)           # pictures came in meanwhile
		return
	_paint_facets(got.facets)
	_show_rows(got.shown, int(got.total), keep_scroll)


func _show_rows(rows: Array, total: int, keep_scroll: bool) -> void:
	var open_key := ""
	if viewer.visible and _viewer_index >= 0 and _viewer_index < _shown.size():
		open_key = Thumbs._key(_shown[_viewer_index])
	_shown = rows
	_pool_total = total
	if not _selected.is_empty():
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
			var found := _find(_shown, open_key)
			if found < 0:
				_close_viewer()
			else:
				_viewer_index = found


static func _find(rows: Array, key: String) -> int:
	for i in rows.size():
		if typeof(rows[i]) == TYPE_DICTIONARY and Thumbs._key(rows[i]) == key:
			return i
	return -1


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
	var stamp := str(entry.get("v", ""))
	var item := {
		"rel_path": rel,
		"path": str(entry.get("path", rel)).replace("\\", "/"),
		"filename": rel.get_file(),
		# The same form as in the gallery list, so both use the same saved picture.
		"v": str(stamp.to_float()) if stamp.is_valid_int() else stamp,
		"display_name": str(entry.get("label", rel.get_file())),
		"run_id": rel.get_slice("/", 0) if rel.contains("/") else "",
	}
	if Filter.is_video(item):
		return
	# A new picture goes to the top of the grid. It never opens the big viewer
	# by itself (the user does not want that): double-click opens one.
	if loaded:
		_place_finished(item, show_now)
		if big_list():
			_dirty[item["run_id"]] = true
			if show_now and _merge_timer.is_stopped():
				_merge_timer.start(MERGE_WAIT)
	_enqueue_download(item)


func _place_finished(item: Dictionary, show_now: bool) -> int:
	if not loaded or Thumbs._key(item) == "":
		return -1
	Filter.index_one(item)
	if _loading or _merging:
		_late.append(item)              # the list on its way may not have it yet
	var at := _add_row(item)
	grid.refresh_paint()
	_paint_count()
	return at if show_now else -1


## Put one picture in the list, and in the filtered rows where it belongs.
## Nothing else is sorted or filtered again. Returns its place, or -1.
func _add_row(item: Dictionary) -> int:
	var key := Thumbs._key(item)
	if _keys.has(key) or _keys.size() != _all.size():
		var at := _find(_all, key)
		if at >= 0:
			if str(_all[at].get("v", "")) == str(item.get("v", "")):
				return _find(_shown, key)       # it is here already
			_all.remove_at(at)
			var gone := _find(_shown, key)
			if gone >= 0:
				_shown.remove_at(gone)
				_pool_total -= 1
				if _viewer_index > gone:
					_viewer_index -= 1
	_all.insert(0, item)
	_keys[key] = true
	var state := _state()
	var one: Dictionary = Filter.prepare([item], [], state)
	_pool_total += int(one.total)
	if (one.shown as Array).is_empty():
		return -1
	if str(state.sort) == "name":
		_apply_filter(true)
		return _find(_shown, key)
	var place: int = Filter.place_for(_shown, item, str(state.sort))
	_shown.insert(place, item)
	if viewer.visible and _viewer_index >= place:
		_viewer_index += 1
	if _last_index >= place:
		_last_index += 1
	return place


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
	button.get_popup().about_to_popup.connect(_fill_on_open.bind(button))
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
	button.add_item(_short(value))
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
		"webp": _webp if _videos.button_pressed else [],
	}


func _schedule_filter() -> void:
	if _filling:
		return
	_search_timer.start(0.18)


func _on_pick(_index: int) -> void:
	if _filling:
		return
	_save_filters()
	_filter_soon(false)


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
		_filter_soon(false)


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
	_filter_soon(false)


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
	state.erase("webp")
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
		_filter_soon(false)


func _rebuild_facets() -> void:
	var state := _state()
	var want := str([_rev, _all.size(), state.run, state.boxes_all, state.boxes_on])
	if want == _facets_for:
		return
	_paint_facets(Filter.facets(_all, state))
	_facets_for = want


func _paint_facets(lists: Dictionary) -> void:
	_facets_for = ""
	_fill(_run, lists.run, _chosen(_run, ""), "All runs")
	_fill(_batch, lists.batch, _chosen(_batch, ""), "All batches")
	_fill(_model, lists.model, _chosen(_model, ""), "All models")
	_fill(_character, lists.character, _chosen(_character, ""), "All characters")


const LONG_LIST := 200

func _fill(button: OptionButton, values: Array, current: String, all_label: String) -> void:
	var vals: Array = values.duplicate()
	if current != "" and not vals.has(current):
		vals.append(current)
	var sig := all_label + "|" + "|".join(PackedStringArray(vals))
	if str(button.get_meta("sig", "")) == sig and _chosen(button, "") == current:
		return
	if button.get_popup().visible:
		return                              # open right now: next time
	button.set_meta("sig", sig)
	# A drop-down list with 2,000 rows takes a second to build, and the runs
	# change with every picture. A long one is built when it is opened.
	var long := vals.size() > LONG_LIST
	button.set_meta("later", vals if long else [])
	if long:
		_fit_width(button, vals)
	_fill_rows(button, ([current] if current != "" else []) if long else vals, current, all_label)


func _fill_rows(button: OptionButton, vals: Array, current: String, all_label: String) -> void:
	var was := _filling
	_filling = true
	button.clear()
	button.add_item(all_label)
	button.set_item_metadata(0, "")
	var pick := 0
	for value in vals:
		var text := str(value)
		button.add_item(_short(text))
		button.set_item_metadata(button.item_count - 1, text)
		if text == current:
			pick = button.item_count - 1
	button.select(pick)
	_filling = was


## A long list is opened: build its rows now.
func _fill_on_open(button: OptionButton) -> void:
	var vals: Array = button.get_meta("later", [])
	if vals.is_empty():
		return
	button.set_meta("later", [])
	_fill_rows(button, vals, _chosen(button, ""), button.get_item_text(0))


## As wide as the longest name, without asking the button to measure them all.
func _fit_width(button: OptionButton, vals: Array) -> void:
	button.fit_to_longest_item = false
	var longest := ""
	for value in vals:
		var text := _short(str(value))
		if text.length() > longest.length():
			longest = text
	var font := button.get_theme_font("font")
	var wide := font.get_string_size(longest, HORIZONTAL_ALIGNMENT_LEFT, -1, button.get_theme_font_size("font_size")).x + 44.0
	button.custom_minimum_size.x = maxf(button.custom_minimum_size.x, wide)


static func _short(text: String) -> String:
	return text if text.length() <= 44 else "…" + text.substr(text.length() - 42)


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
	Filter.index(_webp)                 # before a worker can ask for them
	_filter_soon(true)
