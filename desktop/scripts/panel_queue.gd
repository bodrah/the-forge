extends Control

const Art = preload("res://scripts/forge_art.gd")
const Thumbs = preload("res://scripts/thumb_grid.gd")
const VList = preload("res://scripts/vlist.gd")
const BUZZ := {"blue": Color("4dabf7"), "green": Color("51cf66"), "yellow": Color("fcc419")}

var desk: Control
var summary: Label
# Which render boxes work: one tick per box. CivitAI also has SFW / NSFW (which
# Buzz pays), how many jobs at once, and the Buzz that is left.
var boxes_row: HFlowContainer
var _boxes: Array = []
var _boxes_sig := ""
var _buzz: Dictionary = {}
var _buzz_at := -100000
var progress_label: Label
var bar: ProgressBar
var hold_button: Button
var jail_sel: Button
var jail_all: Button
var list: VList  # vlist.gd: one long list; only the rows on screen are built
var selected: Dictionary = {}
var _sig := ""
var _meta: Dictionary = {}
var _jailing := false
var _render_value := 0.0
var _render_text := ""
# One long list (vlist.gd): the desk fetches a window of rows around what is
# on screen (page_offset). Rows outside the window show "loading…" for a moment.
var _want_offset := 0       # the window the desk fetches next
var _asked_at := -100000
var _win_offset := 0        # the window we have
var _win_rows: Array = []
var _limit := 200
var _total := 0
# Progress board (same parts as the web Queue tab).
var status_label: Label
var overall_meta: Label
var job_label: Label
var job_meta: Label
var fail_label: Label
# The pictures that are being made now: one card each, in its own shape.
const LIVE_H := 300.0
var live_row: HFlowContainer
var _live_cards: Dictionary = {}    # "job/picture number" -> its card
var _live_busy := false
var _live_wait := 0.0
var _fuzz: Array = []                # soft moving noise: a card shows it until its first half-done picture is there
var _fuzz_acc := 0.0
var _progress: Dictionary = {}       # what the page shows
var _board: Dictionary = {}          # the board of the picture jobs
var _job_now: Dictionary = {}        # the first running job of the line, of any kind
var _live_pct: Dictionary = {}       # job id -> percent
var _skew := 0.0
var _sess: Dictionary = {}
var _tick_acc := 0.0
var _job_key := ""
var _job_local_start := 0.0
var _press_at: Dictionary = {}
# Cancelled jobs window and the "Queue complete" window.
var _cancel_win: Window
var _cancel_list: VBoxContainer
var _cancel_status: Label
var _cancel_ticks: Dictionary = {}
var _done_win: Window
var _done_body: VBoxContainer


func _ready() -> void:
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
	margin.add_theme_constant_override("margin_bottom", 8)
	root.add_child(margin)
	var box := VBoxContainer.new()
	box.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)

	summary = Label.new()
	summary.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(summary)

	boxes_row = HFlowContainer.new()
	boxes_row.add_theme_constant_override("h_separation", 8)
	boxes_row.add_theme_constant_override("v_separation", 6)
	boxes_row.visible = false
	box.add_child(boxes_row)

	# Progress board: status, the whole queue, and the picture rendering now.
	var board := HBoxContainer.new()
	board.add_theme_constant_override("separation", 12)
	box.add_child(board)
	var board_text := VBoxContainer.new()
	board_text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	board_text.add_theme_constant_override("separation", 3)
	board.add_child(board_text)
	status_label = Label.new()
	status_label.text = "Idle"
	status_label.add_theme_color_override("font_color", Art.SKULL)
	board_text.add_child(status_label)
	fail_label = Label.new()
	fail_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	fail_label.add_theme_color_override("font_color", Art.DANGER)
	fail_label.visible = false
	board_text.add_child(fail_label)
	progress_label = Label.new()
	progress_label.add_theme_color_override("font_color", Art.MUTED)
	board_text.add_child(progress_label)
	bar = ProgressBar.new()
	bar.max_value = 100
	bar.custom_minimum_size = Vector2(0, 16)
	board_text.add_child(bar)
	overall_meta = Label.new()
	overall_meta.add_theme_color_override("font_color", Art.MUTED)
	overall_meta.add_theme_font_size_override("font_size", 12)
	board_text.add_child(overall_meta)
	job_label = Label.new()
	job_label.text = "Current image: —"
	board_text.add_child(job_label)
	job_meta = Label.new()
	job_meta.add_theme_color_override("font_color", Art.MUTED)
	job_meta.add_theme_font_size_override("font_size", 12)
	board_text.add_child(job_meta)
	live_row = HFlowContainer.new()
	live_row.add_theme_constant_override("h_separation", 12)
	live_row.add_theme_constant_override("v_separation", 8)
	live_row.visible = false
	box.add_child(live_row)

	# Wraps onto a new line when space is short (big text size, small window).
	var actions := HFlowContainer.new()
	actions.add_theme_constant_override("h_separation", 8)
	actions.add_theme_constant_override("v_separation", 6)
	box.add_child(actions)
	hold_button = Button.new()
	hold_button.text = "Pause"
	hold_button.pressed.connect(_toggle_hold)
	actions.add_child(hold_button)
	jail_sel = Button.new()
	jail_sel.text = "Move ticked to jail"
	jail_sel.pressed.connect(func(): _jail(false))
	actions.add_child(jail_sel)
	jail_all = Button.new()
	jail_all.text = "Move all waiting to jail"
	jail_all.pressed.connect(func(): _jail(true))
	actions.add_child(jail_all)
	var rebalance := Button.new()
	rebalance.text = "Rebalance"
	rebalance.pressed.connect(_rebalance)
	actions.add_child(rebalance)
	var retry_all := Button.new()
	retry_all.text = "Retry failed"
	retry_all.pressed.connect(_retry_all)
	actions.add_child(retry_all)
	var cancelled := Button.new()
	cancelled.text = "Cancelled jobs…"
	cancelled.tooltip_text = "Every cancelled job is saved by date. Put any of them back at the END of the line."
	cancelled.pressed.connect(_open_cancelled)
	actions.add_child(cancelled)
	var cancel_everything := Button.new()
	cancel_everything.text = "🛑 Cancel everything"
	cancel_everything.tooltip_text = "Stop everything in the queue. Running jobs are interrupted."
	cancel_everything.pressed.connect(_cancel_everything)
	actions.add_child(cancel_everything)
	var hint := Label.new()
	hint.text = "Drag a waiting row onto another to move it, or type a new place in its box and press Enter."
	hint.add_theme_color_override("font_color", Art.MUTED)
	hint.add_theme_font_size_override("font_size", 12)
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(hint)

	list = VList.new()
	list.empty_text = "Nothing waiting."
	list.row_for = _row_for
	list.view_changed.connect(_on_view)
	box.add_child(list)


func setup(owner: Control) -> void:
	desk = owner


func _process(delta: float) -> void:
	if _jailing:
		bar.value = fmod(bar.value + delta * 50.0, 100.0)
	# The run timers tick every second, between the 2 s board reads.
	_tick_acc += delta
	if _tick_acc >= 1.0 and is_visible_in_tree():
		_tick_acc = 0.0
		_paint_timers()
		_live_wait -= 1.0
		if _live_wait <= 0.0 and (live_row.visible or str(_progress.get("status", "")) == "running"):
			_load_live()
	_fuzz_acc += delta
	if _fuzz_acc >= 0.15:
		_fuzz_acc = 0.0
		for card in _live_cards.values():
			if card.wait.visible:
				card.pic.texture = _next_fuzz()
	for card in _live_cards.values():      # the bar glides to the newest percent
		card.bar.value = move_toward(card.bar.value, card.pct, delta * maxf(2.0, absf(card.pct - card.bar.value) * 2.0))


func on_progress(payload: Dictionary) -> void:
	_board = payload
	_show_progress()


## The board knows only picture jobs. While another job runs (a video, an edit)
## the page shows that job, not "Idle".
func _show_progress() -> void:
	if _job_now.is_empty() or str(_board.get("status", "")) == "running":
		_paint_progress(_board)
		return
	_paint_progress({"status": "running", "message": str(_job_now["label"]) if _job_now.get("label") else str(_job_now.get("kind", "")),
		"total_images": 1, "started_at": _job_now.get("started"), "current_started_at": _job_now.get("started"),
		"job_pct": _live_pct.get(str(_job_now.get("id", ""))), "other_job": true})


func _paint_progress(payload: Dictionary) -> void:
	_progress = payload
	if payload.has("now"):
		_skew = float(payload["now"]) - Time.get_unix_time_from_system()   # server clock minus ours
	var state := str(payload.get("status", "idle"))
	var labels := {"idle": "Idle", "running": "Running…", "done": "Complete", "failed": "FAILED", "cancelled": "Cancelled"}
	status_label.text = str(labels.get(state, state))
	if str(payload.get("message", "")) != "":
		status_label.text += "  ·  " + str(payload["message"])
	var err := str(payload.get("last_error", ""))
	fail_label.visible = state == "failed" and err != ""
	fail_label.text = "Generation failed: " + err
	var total := int(payload.get("total_images", 0))
	var done := int(payload.get("processed_images", 0))
	var part = payload.get("job_pct")      # the picture in work counts too
	_render_value = (100.0 * done / total) if total > 0 else 0.0
	if total > 0 and state == "running" and part != null:
		_render_value = minf(100.0, (100.0 * done + float(part)) / total)
	overall_meta.visible = not payload.get("other_job", false)
	overall_meta.text = "ok %d · failed %d · skipped %d" % [int(payload.get("completed_images", 0)), int(payload.get("failed_images", 0)), int(payload.get("skipped_images", 0))]
	if payload.get("run_id") != null and str(payload["run_id"]) != "":
		overall_meta.text += " · " + str(payload["run_id"])
	var parts: PackedStringArray = []
	if str(payload.get("current_job_id", "")) != "":
		parts.append("%s/%02d" % [payload["current_job_id"], int(payload.get("current_seed_index", 0))])
	if int(payload.get("current_index", 0)):
		parts.append("image #%d" % int(payload["current_index"]))
	if str(payload.get("phase", "")) != "":
		parts.append(str(payload["phase"]))
	job_meta.text = " · ".join(parts) if parts.size() else ("Waiting…" if state == "idle" else str(payload.get("message", "")))
	_paint_timers()


## Called by the desk with /api/session/stats: the queue session this person is in.
func on_session(stats: Dictionary) -> void:
	_sess = stats


## "Overall" = the WHOLE queue, timed from the first picture of this queue
## session; "Current image" = the picture rendering now. Same rules as the web.
func _paint_timers() -> void:
	var p := _progress
	if p.is_empty():
		return
	var state := str(p.get("status", "idle"))
	var running := state == "running"
	var now_s := Time.get_unix_time_from_system() + _skew
	var open := not _sess.is_empty() and not bool(_sess.get("closed", false)) and _sess.get("start", null) != null
	var q0 = _sess.get("start") if open else (p.get("started_at") if running else null)
	_render_text = "Overall batch: %d / %d" % [int(p.get("processed_images", 0)), int(p.get("total_images", 0))]
	if q0 != null and float(q0) > 0.0 and (open or running):
		_render_text += " · " + fmt_duration(now_s - float(q0))
	if not _jailing:
		bar.value = _render_value
		progress_label.text = _render_text
	if not running:
		job_label.text = "Current image: " + str({"done": "done", "failed": "failed", "cancelled": "cancelled"}.get(state, "—"))
		return
	var t0 := float(p.get("current_started_at", 0.0) if p.get("current_started_at") != null else 0.0)
	if t0 <= 0.0:
		t0 = _start_from_log(p)
	if t0 <= 0.0:
		var key := "%s|%s|%s|%s" % [p.get("token", ""), p.get("current_index", ""), p.get("current_job_id", ""), p.get("current_seed_index", "")]
		if key != _job_key:
			_job_key = key
			_job_local_start = Time.get_unix_time_from_system()
		t0 = _job_local_start + _skew
	var pct = p.get("job_pct")
	job_label.text = ("Current job: " if p.get("other_job", false) else "Current image: ") + ("working… " if pct == null else "%d%% · " % int(pct)) + fmt_duration(now_s - t0)


## The board's log has "HH:MM:SS Image N/total · job" the moment each image starts.
func _start_from_log(p: Dictionary) -> float:
	var want := "Image %s/" % str(p.get("current_index", ""))
	var lines = p.get("log_lines", [])
	if typeof(lines) != TYPE_ARRAY:
		return 0.0
	var re := RegEx.new()
	re.compile("^(\\d\\d):(\\d\\d):(\\d\\d) (.*)$")
	for i in range((lines as Array).size() - 1, -1, -1):
		var m := re.search(str(lines[i]))
		if m and m.get_string(4).begins_with(want):
			var now := Time.get_datetime_dict_from_system()
			var today := Time.get_unix_time_from_datetime_dict({"year": now.year, "month": now.month, "day": now.day, "hour": int(m.get_string(1)), "minute": int(m.get_string(2)), "second": int(m.get_string(3))})
			# get_unix_time_from_datetime_dict reads the clock as UTC: undo the local offset.
			var bias: int = int(Time.get_time_zone_from_system().get("bias", 0))
			var ts: float = float(today) - bias * 60.0
			if ts > Time.get_unix_time_from_system() + 5.0:
				ts -= 86400.0   # started before midnight
			return ts + _skew
	return 0.0


static func fmt_duration(seconds: float) -> String:
	var s := maxi(0, int(seconds))
	if s >= 3600:
		return "%dh %02dm" % [int(s / 3600.0), int((s % 3600) / 60.0)]
	if s >= 60:
		return "%dm %02ds" % [int(s / 60.0), s % 60]
	return "%ds" % s


func _load_live() -> void:
	if _live_busy:
		return
	_live_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/gen/live", null, false, 20.0, true, false)
	if not is_inside_tree():
		return
	_live_busy = false
	if res.ok and typeof(res.json) == TYPE_DICTIONARY:
		show_live(res.json.get("items", []))
	elif int(res.get("status", 0)) in [403, 404]:
		_live_wait = 300.0      # an older Forge has no live pictures


## `items` from /api/gen/live: one card for each picture in the making.
func show_live(items: Array) -> void:
	_live_pct.clear()
	for it in items:
		_live_pct[str(it.get("id", ""))] = float(it.get("pct", 0.0))
	if not _job_now.is_empty() and str(_board.get("status", "")) != "running":
		_show_progress()
	var gone := _live_cards.duplicate()
	for it in items:
		var key := "%s/%d" % [str(it.get("id", "")), int(it.get("index", 0))]   # a new picture starts a new card
		var card: Dictionary = _live_cards.get(key, {})
		if card.is_empty():
			card = _live_card()
			_live_cards[key] = card
		gone.erase(key)
		var w := float(it.get("w", 0))
		var h := float(it.get("h", 0))
		var ratio := w / h if w > 0.0 and h > 0.0 else 0.75
		card.frame.custom_minimum_size = Vector2(clampf(LIVE_H * ratio, 120.0, 560.0), minf(LIVE_H, 560.0 / ratio))
		card.pct = float(it.get("pct", 0.0))
		card.number.text = "%d%%" % int(card.pct)
		var parts: PackedStringArray = [str(it.get("box", ""))]
		if int(it.get("total", 1)) > 1:
			parts.append("%d/%d" % [int(it.get("index", 1)), int(it.get("total", 1))])
		if str(it.get("label", "")) != "":
			parts.append(str(it["label"]))
		card.name.text = " · ".join(parts)
		var seq := int(it.get("seq", 0))
		if seq > 0 and seq != int(card.seq):
			card.seq = seq
			_load_live_picture(card, str(it.get("id", "")), seq)
	for key in gone:
		gone[key].root.queue_free()
		_live_cards.erase(key)
	live_row.visible = not _live_cards.is_empty()


func _live_card() -> Dictionary:
	var root := VBoxContainer.new()
	root.add_theme_constant_override("separation", 4)
	live_row.add_child(root)
	var frame := Panel.new()
	frame.clip_contents = true
	root.add_child(frame)
	var pic := TextureRect.new()
	pic.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	pic.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	pic.set_anchors_preset(Control.PRESET_FULL_RECT)
	pic.texture = _next_fuzz()
	frame.add_child(pic)
	var wait := Label.new()
	wait.text = "Getting ready…"
	wait.set_anchors_preset(Control.PRESET_FULL_RECT)
	wait.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	wait.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	wait.add_theme_color_override("font_outline_color", Color.BLACK)
	wait.add_theme_constant_override("outline_size", 8)
	frame.add_child(wait)
	var number := Label.new()
	number.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE, Control.PRESET_MODE_MINSIZE, 6)
	number.grow_vertical = Control.GROW_DIRECTION_BEGIN
	number.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	number.add_theme_font_size_override("font_size", 20)
	number.add_theme_color_override("font_outline_color", Color.BLACK)
	number.add_theme_constant_override("outline_size", 8)
	frame.add_child(number)
	var line := ProgressBar.new()
	line.max_value = 100
	line.step = 0.0
	line.show_percentage = false
	line.custom_minimum_size = Vector2(0, 8)
	root.add_child(line)
	var name_label := Label.new()
	name_label.clip_text = true
	name_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	name_label.add_theme_color_override("font_color", Art.MUTED)
	name_label.add_theme_font_size_override("font_size", 12)
	root.add_child(name_label)
	return {"root": root, "frame": frame, "pic": pic, "number": number, "bar": line, "name": name_label, "wait": wait, "pct": 0.0, "seq": 0}


func _next_fuzz() -> Texture2D:
	if _fuzz.is_empty():
		var dice := RandomNumberGenerator.new()
		for i in 5:
			var img := Image.create(36, 46, false, Image.FORMAT_RGB8)
			for y in 46:
				for x in 36:
					img.set_pixel(x, y, Color(dice.randf_range(0.1, 0.55), dice.randf_range(0.08, 0.45), dice.randf_range(0.15, 0.6)))
			_fuzz.append(ImageTexture.create_from_image(img))
	_fuzz.append(_fuzz.pop_front())
	return _fuzz[0]


func _load_live_picture(card: Dictionary, id: String, seq: int) -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/gen/live/picture?id=%s&seq=%d" % [id.uri_encode(), seq], null, true, 20.0)
	if not is_inside_tree() or not res.ok or not is_instance_valid(card.pic) or int(card.seq) != seq:
		return
	var tex := Thumbs.decode_texture(res.bytes)
	if tex:
		card.wait.visible = false
		card.pic.texture = tex


func page_offset() -> int:
	return _want_offset


## `payload` is one page from the desk (has "total"), or an old-style full list.
func on_queue(payload: Dictionary) -> void:
	_meta = payload.get("meta", {})
	var paged := payload.has("total")
	var jobs: Array = []
	for job in payload.get("jobs", []):
		if typeof(job) == TYPE_DICTIONARY and str(job.get("status", "")) in ["queued", "running", "error"]:
			jobs.append(job)
	if not paged:
		var first: Array = []
		var rest: Array = []
		for job in jobs:
			if str(job.get("status")) == "running":
				first.append(job)
			else:
				rest.append(job)
		jobs = first + rest
	var counts: Dictionary = {}
	if typeof(payload.get("counts")) == TYPE_DICTIONARY:
		counts = payload["counts"]
	else:
		for job in jobs:
			var st := str(job.get("status", ""))
			counts[st] = int(counts.get(st, 0)) + 1
	var waiting := int(counts.get("queued", 0))
	var running := int(counts.get("running", 0))
	var on_now := jobs.filter(func(j): return str(j.get("status", "")) == "running")
	if running == 0 or not on_now.is_empty():      # a page further down the line does not hold the running row
		var was := str(_job_now.get("id", ""))
		_job_now = {} if on_now.is_empty() else on_now[0]
		if was != str(_job_now.get("id", "")):
			_show_progress()
	var failed := int(counts.get("error", 0))
	var jailed := int(counts.get("jailed", _meta.get("jailed", 0)))
	var paused := bool(_meta.get("paused", false))
	summary.text = "%d running · %s waiting" % [running, _n(waiting)]
	if failed:
		summary.text += " · %d failed" % failed
	if jailed:
		summary.text += " · %s in jail" % _n(jailed)
	if paused:
		summary.text += " · held"
		if str(_meta.get("pause_reason", "")) != "":
			summary.text += " (" + str(_meta.get("pause_reason")) + ")"
	hold_button.text = "Resume" if paused else "Pause"
	on_boxes(payload.get("boxes", []))
	_total = int(payload.get("total", jobs.size()))
	_limit = maxi(1, int(payload.get("limit", _limit)))
	var off := int(payload.get("offset", 0)) if paged else 0
	var sig := "%d|%d|" % [off, _total]
	for job in jobs:
		sig += "%s:%s:%s:%s|" % [job.get("id", ""), job.get("status", ""), job.get("error", ""), job.get("place", "")]
	if sig != _sig:
		_sig = sig
		_win_offset = off
		_win_rows = jobs
		list.set_total(_total)
		list.refresh()
	_check_cover()


# ── Which boxes work ─────────────────────────────────────────────────────
## `rows` comes with the queue. An old server sends none: then nothing is shown.
func on_boxes(rows) -> void:
	_boxes = rows if typeof(rows) == TYPE_ARRAY else []
	var sig := JSON.stringify(_boxes) + JSON.stringify(_buzz)
	if sig != _boxes_sig:
		_boxes_sig = sig
		_paint_boxes()
	for b in _boxes:
		if bool(b.get("paid", false)) and is_visible_in_tree() and Time.get_ticks_msec() - _buzz_at > 60000:
			_load_buzz()


func _paint_boxes() -> void:
	for c in boxes_row.get_children():
		boxes_row.remove_child(c)
		c.queue_free()
	boxes_row.visible = not _boxes.is_empty()
	for b in _boxes:
		var id := str(b.get("id", ""))
		var on := bool(b.get("on", false))
		var card := PanelContainer.new()
		var pad := MarginContainer.new()
		for side in ["left", "right"]:
			pad.add_theme_constant_override("margin_" + side, 8)
		card.add_child(pad)
		var col := VBoxContainer.new()
		pad.add_child(col)
		var line := HBoxContainer.new()
		line.add_theme_constant_override("separation", 10)
		col.add_child(line)
		var tick := CheckBox.new()
		tick.text = str(b.get("name", id))
		tick.button_pressed = on
		if on:
			tick.add_theme_color_override("font_color", Art.ACID)
			tick.add_theme_color_override("font_pressed_color", Art.ACID)
		tick.toggled.connect(func(v: bool): _set_box(id, {"on": v}))
		line.add_child(tick)
		if bool(b.get("paid", false)):
			var mode := OptionButton.new()
			mode.add_item("SFW")
			mode.add_item("NSFW")
			mode.select(1 if str(b.get("mode", "sfw")) == "nsfw" else 0)
			mode.item_selected.connect(func(k: int): _set_box(id, {"mode": "nsfw" if k == 1 else "sfw"}))
			line.add_child(mode)
			var slots := OptionButton.new()
			for n in range(1, 21):
				slots.add_item("%d at once" % n)
			slots.select(clampi(int(b.get("slots", 4)), 1, 20) - 1)
			slots.item_selected.connect(func(k: int): _set_box(id, {"slots": k + 1}))
			line.add_child(slots)
			for kind in BUZZ:
				if _buzz.has(kind):
					var buzz := Label.new()
					buzz.text = "⚡ " + _n(int(_buzz[kind]))
					buzz.add_theme_color_override("font_color", BUZZ[kind])
					line.add_child(buzz)
		if str(b.get("why", "")) != "":
			var why := Label.new()
			why.text = str(b["why"])
			why.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			why.custom_minimum_size = Vector2(320, 0)
			why.add_theme_color_override("font_color", Art.DANGER)
			col.add_child(why)
		boxes_row.add_child(card)


func _set_box(id: String, change: Dictionary) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/instances/%s/set" % id.uri_encode(), change)
	if not is_inside_tree():
		return
	if res.ok and typeof(res.json.get("box")) == TYPE_DICTIONARY:
		for k in _boxes.size():
			if str(_boxes[k].get("id", "")) == id:
				_boxes[k] = res.json["box"]
	else:
		ForgeApi.notify(str(res.error), true)
	_boxes_sig = ""
	on_boxes(_boxes)


func _load_buzz() -> void:
	_buzz_at = Time.get_ticks_msec()
	var res: Dictionary = await ForgeApi.request("GET", "/api/civitai/buzz", null, false, 30.0)
	if not is_inside_tree() or not res.ok or not res.json.has("blue"):
		return
	_buzz = {"blue": res.json["blue"], "green": res.json.get("green", 0), "yellow": res.json.get("yellow", 0)}
	on_boxes(_boxes)


func _on_view(_first: int, _count: int) -> void:
	_check_cover()


## The rows on screen are not all in the window we have: ask the desk for a
## window around them (a third above, the rest below).
func _check_cover() -> void:
	if list == null or _total <= 0:
		return
	var a: int = list.first
	var b: int = mini(_total, a + list.visible_count())
	if a >= _win_offset and b <= _win_offset + _win_rows.size():
		return
	var want := clampi(a - int(_limit / 3.0), 0, maxi(0, _total - _limit))
	var now := Time.get_ticks_msec()
	if want == _want_offset and now - _asked_at < 3000:
		return  # already asked for this window
	_want_offset = want
	_asked_at = now
	if desk:
		desk.request_refresh(false)


func _row_for(i: int) -> Control:
	var k := i - _win_offset
	if k < 0 or k >= _win_rows.size():
		return _loading_row(i)
	return _build_row(_win_rows[k])


## A row whose job is still on its way from the Forge (you scrolled fast).
func _loading_row(i: int) -> Control:
	var row := PanelContainer.new()
	row.custom_minimum_size = Vector2(0, list.pitch - list.gap)
	var label := Label.new()
	label.text = "Row %s · loading…" % _n(i + 1)
	label.add_theme_color_override("font_color", Art.MUTED)
	row.add_child(label)
	return row


static func _n(value: int) -> String:
	var digits := str(absi(value))
	var out := ""
	while digits.length() > 3:
		out = "," + digits.substr(digits.length() - 3) + out
		digits = digits.substr(0, digits.length() - 3)
	return ("-" if value < 0 else "") + digits + out


## One Queue row, built when it comes on screen. The server sends the true
## place in line, so row 12,000 shows #12000.
func _build_row(job: Dictionary) -> Control:
	var id := str(job.get("id", ""))
	var state := str(job.get("status", ""))
	var place := int(job.get("place", 0))
	var row := PanelContainer.new()
	row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.gui_input.connect(_row_input.bind(id))
	if state == "queued":
		row.set_drag_forwarding(_drag_get.bind(id, place, row), _drag_can.bind(id), _drag_drop.bind(id, place, row))
	var line := HBoxContainer.new()
	line.add_theme_constant_override("separation", 8)
	line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(line)
	if state == "queued":
		var tick := CheckBox.new()
		tick.button_pressed = selected.has(id)
		tick.toggled.connect(_tick.bind(id))
		line.add_child(tick)
	var id_label := Label.new()
	id_label.text = id
	id_label.custom_minimum_size = Vector2(90, 0)
	id_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	line.add_child(id_label)
	var kind := Label.new()
	kind.text = str(job.get("kind", "job"))
	var images := maxi(1, int(job.get("images", 1)))
	if images > 1:
		kind.text += " ×%d" % images
	kind.custom_minimum_size = Vector2(90, 0)
	kind.mouse_filter = Control.MOUSE_FILTER_IGNORE
	line.add_child(kind)
	var text := Label.new()
	text.text = str(job.get("label", "")).substr(0, 80)
	text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	text.clip_text = true
	text.mouse_filter = Control.MOUSE_FILTER_IGNORE
	line.add_child(text)
	var state_label := Label.new()
	state_label.custom_minimum_size = Vector2(140, 0)
	state_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	if state == "running":
		state_label.text = "rendering"
		state_label.add_theme_color_override("font_color", Art.WARN)
	elif state == "queued":
		state_label.text = ("waiting #%d" % place) if place > 0 else "waiting"
	else:
		state_label.text = "failed"
		if str(job.get("error", "")) != "":
			state_label.tooltip_text = str(job.get("error", ""))
			state_label.mouse_filter = Control.MOUSE_FILTER_PASS
		state_label.add_theme_color_override("font_color", Art.DANGER)
	line.add_child(state_label)
	if state == "running":
		line.add_child(_action("Cancel", _cancel_running))
	elif state == "queued":
		# Move: type a place (1 = next up) and press Enter, or send it to the top.
		var move := LineEdit.new()
		move.placeholder_text = "move to #"
		move.custom_minimum_size = Vector2(92, 0)
		move.tooltip_text = "Type a new place in line and press Enter. 1 = next up (the running job is never bumped)."
		move.text_submitted.connect(func(t: String): _move_to(id, t))
		line.add_child(move)
		var top := _action("⤒ Top", func(): _move_to(id, "1"))
		top.tooltip_text = "Make this the next job"
		line.add_child(top)
		line.add_child(_action("Remove", _remove.bind(id)))
	else:
		line.add_child(_action("Retry", _retry.bind(id)))
		line.add_child(_action("Dismiss", _remove.bind(id)))
	return row


func _action(text: String, callback: Callable) -> Button:
	var button := Button.new()
	button.text = text
	button.pressed.connect(callback)
	return button


func _tick(on: bool, id: String) -> void:
	if on:
		selected[id] = true
	else:
		selected.erase(id)


## A click (press and release in one spot) opens the prompt. Opening on the
## press would fire at the start of every drag.
func _row_input(event: InputEvent, id: String) -> void:
	if not (event is InputEventMouseButton) or event.button_index != MOUSE_BUTTON_LEFT:
		return
	if event.pressed:
		_press_at[id] = event.position
	elif _press_at.has(id):
		var start: Vector2 = _press_at[id]
		_press_at.erase(id)
		if start.distance_to(event.position) < 6.0:
			_open_prompt(id)


# ── Reorder: by number, by the Top button, or by dragging a row ─────────
func _move_to(id: String, text: String) -> void:
	var want := text.strip_edges()
	if not want.is_valid_int() or int(want) < 1:
		ForgeApi.notify("Type a place number: 1 = next up.", true)
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/reorder", {"job_id": id, "position": int(want)})
	_sig = ""
	_after(res, "%s moved to place %s" % [id, want])


func _drag_get(_at: Vector2, id: String, place: int, row: Control) -> Variant:
	var tag := Label.new()
	tag.text = "  %s  (#%d)" % [id, place]
	tag.add_theme_color_override("font_color", Art.ACID)
	row.set_drag_preview(tag)
	return {"queue_job": id, "place": place}


func _drag_can(_at: Vector2, data, id: String) -> bool:
	return typeof(data) == TYPE_DICTIONARY and data.has("queue_job") and str(data["queue_job"]) != id


## Dropped on the top half of a row = goes in front of it; bottom half = behind it.
func _drag_drop(at: Vector2, data, id: String, place: int, row: Control) -> void:
	var moving := str(data["queue_job"])
	var from := int(data.get("place", 0))
	var body := {"job_id": moving}
	if at.y < row.size.y / 2.0:
		body["before_id"] = id
	else:
		# Place numbers count the line WITHOUT the moving job.
		body["position"] = place if (from > 0 and from < place) else place + 1
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/reorder", body)
	_sig = ""
	_after(res, "%s moved" % moving)


func _cancel_everything() -> void:
	if desk and not await desk.confirm_cancel("Cancel everything?", "Stop EVERYTHING in the queue. Running jobs are interrupted. Cancelled jobs are saved and can be put back."):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/gen/cancel-all", {})
	if res.ok:
		await ForgeApi.request("POST", "/api/edit/cancel-all", {})
	_after(res, "Cancelled everything")


# ── Cancelled jobs: saved by date; put any back at the END of the line ──
func _open_cancelled() -> void:
	if _cancel_win == null:
		_cancel_win = Window.new()
		_cancel_win.title = "Cancelled jobs"
		_cancel_win.size = Vector2i(900, 620)
		_cancel_win.close_requested.connect(_cancel_win.hide)
		var margin := MarginContainer.new()
		margin.set_anchors_preset(Control.PRESET_FULL_RECT)
		for side in ["left", "right", "top", "bottom"]:
			margin.add_theme_constant_override("margin_" + side, 12)
		_cancel_win.add_child(margin)
		var col := VBoxContainer.new()
		col.add_theme_constant_override("separation", 8)
		margin.add_child(col)
		var note := Label.new()
		note.text = "A cancelled job is never thrown away. Putting one back adds it to the END of the line. It does not start the line."
		note.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		note.add_theme_color_override("font_color", Art.MUTED)
		col.add_child(note)
		var top := HBoxContainer.new()
		top.add_theme_constant_override("separation", 8)
		col.add_child(top)
		top.add_child(_action("Refresh", _load_cancelled))
		top.add_child(_action("Put ticked back in the line", func():
			if _cancel_ticks.is_empty():
				_cancel_status.text = "Tick the jobs you want back first."
				return
			_requeue({"ids": _cancel_ticks.keys()})
		))
		_cancel_status = Label.new()
		_cancel_status.add_theme_color_override("font_color", Art.MUTED)
		top.add_child(_cancel_status)
		var scroll := ScrollContainer.new()
		scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
		col.add_child(scroll)
		_cancel_list = VBoxContainer.new()
		_cancel_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		scroll.add_child(_cancel_list)
		add_child(_cancel_win)
	_cancel_win.popup_centered()
	_load_cancelled()


func _load_cancelled() -> void:
	_cancel_status.text = "Loading…"
	var res: Dictionary = await ForgeApi.request("GET", "/api/video/queue/cancelled", null, false, 60.0)
	if not is_inside_tree() or _cancel_list == null:
		return
	for child in _cancel_list.get_children():
		_cancel_list.remove_child(child)
		child.free()
	_cancel_ticks.clear()
	if not res.ok:
		_cancel_status.text = "Could not load: %s" % res.error
		return
	var dates = res.json.get("dates", [])
	if typeof(dates) != TYPE_ARRAY or (dates as Array).is_empty():
		_cancel_status.text = "Nothing cancelled yet."
		return
	var total := 0
	for day in dates:
		total += int(day.get("count", 0))
		var items: Array = day.get("items", [])
		var waiting := 0
		for it in items:
			if it.get("restorable", false) and not it.get("requeued_as"):
				waiting += 1
		var head := HBoxContainer.new()
		head.add_theme_constant_override("separation", 10)
		var date_label := Label.new()
		date_label.text = "%s · %d cancelled" % [day.get("date", ""), int(day.get("count", 0))]
		date_label.add_theme_color_override("font_color", Art.SKULL)
		head.add_child(date_label)
		var whole := _action("Put the whole day back (%d)" % waiting, _requeue.bind({"date": str(day.get("date", ""))}))
		whole.disabled = waiting == 0
		head.add_child(whole)
		_cancel_list.add_child(head)
		# Draw at most 200 rows a day: "Put the whole day back" covers the rest.
		for i in mini(items.size(), 200):
			var it: Dictionary = items[i]
			var line := HBoxContainer.new()
			var tick := CheckBox.new()
			var can_back: bool = it.get("restorable", false) and not it.get("requeued_as")
			tick.disabled = not can_back
			tick.toggled.connect(func(on: bool):
				if on:
					_cancel_ticks[str(it.get("id", ""))] = true
				else:
					_cancel_ticks.erase(str(it.get("id", "")))
			)
			line.add_child(tick)
			var text := Label.new()
			var when := str(it.get("cancelled_at", "")).substr(11, 5)
			text.text = "%s · %s · %s" % [when, it.get("id", ""), str(it.get("prompt", it.get("label", ""))).substr(0, 110)]
			text.clip_text = true
			text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			line.add_child(text)
			var note := Label.new()
			note.add_theme_color_override("font_color", Art.MUTED)
			if it.get("requeued_as"):
				note.text = "put back as %s" % it["requeued_as"]
			elif not it.get("restorable", false):
				note.text = "cannot be put back from here"
			line.add_child(note)
			_cancel_list.add_child(line)
		if items.size() > 200:
			var more := Label.new()
			more.text = "…and %d more on this day" % (items.size() - 200)
			more.add_theme_color_override("font_color", Art.MUTED)
			_cancel_list.add_child(more)
	_cancel_status.text = "%d saved" % total


func _requeue(payload: Dictionary) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/cancelled/requeue", payload, false, 120.0)
	if not is_inside_tree():
		return
	if not res.ok:
		_cancel_status.text = "Failed: %s" % res.error
		ForgeApi.notify("Could not put them back: %s" % res.error, true)
		return
	var back: Array = res.json.get("requeued", [])
	var skipped: Array = res.json.get("skipped", [])
	var msg := "Put %d back in the line" % back.size()
	if skipped.size():
		msg += " · skipped %d (%s)" % [skipped.size(), str(skipped[0].get("why", "")) if typeof(skipped[0]) == TYPE_DICTIONARY else ""]
	_cancel_status.text = msg
	ForgeApi.notify(msg, back.is_empty())
	_load_cancelled()
	if desk:
		desk.request_refresh()


# ── "Queue complete": one window per emptied queue (the desk asks when) ──
func show_session_done(s: Dictionary) -> void:
	if _done_win == null:
		_done_win = Window.new()
		_done_win.title = "Queue complete"
		_done_win.size = Vector2i(460, 560)
		_done_win.close_requested.connect(_done_win.hide)
		var margin := MarginContainer.new()
		margin.set_anchors_preset(Control.PRESET_FULL_RECT)
		for side in ["left", "right", "top", "bottom"]:
			margin.add_theme_constant_override("margin_" + side, 14)
		_done_win.add_child(margin)
		_done_body = VBoxContainer.new()
		_done_body.add_theme_constant_override("separation", 8)
		margin.add_child(_done_body)
		add_child(_done_win)
	for child in _done_body.get_children():
		_done_body.remove_child(child)
		child.free()
	var elapsed = s.get("elapsed", null)
	var big := Label.new()
	big.text = "Queue complete · " + (fmt_duration(float(elapsed)) if elapsed != null else "—")
	big.add_theme_font_size_override("font_size", 22)
	big.add_theme_color_override("font_color", Art.ACID)
	_done_body.add_child(big)
	var count := int(s.get("count", 0))
	var stats := "%d image(s)" % count
	if int(s.get("failed", 0)):
		stats += " · %d failed" % int(s["failed"])
	if count and elapsed != null:
		stats += " · %s / image" % fmt_duration(float(elapsed) / count)
	var stats_label := Label.new()
	stats_label.text = stats
	_done_body.add_child(stats_label)
	var workers: PackedStringArray = []
	for w in s.get("workers", []):
		if typeof(w) == TYPE_DICTIONARY and int(w.get("count", 0)) > 0:
			workers.append("%s · %d" % [w.get("name", ""), int(w["count"])])
	if workers.size():
		var who := Label.new()
		who.text = "  ·  ".join(workers)
		who.add_theme_color_override("font_color", Art.MUTED)
		_done_body.add_child(who)
	var pic := TextureRect.new()
	pic.custom_minimum_size = Vector2(0, 340)
	pic.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	pic.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_done_body.add_child(pic)
	var close := _action("Close", _done_win.hide)
	_done_body.add_child(close)
	_done_win.popup_centered()
	var mvp := str(s.get("mvp", ""))
	if mvp != "":
		var res: Dictionary = await ForgeApi.request("GET", "/api/file?path=" + mvp.uri_encode(), null, true, 60.0)
		if is_instance_valid(pic) and res.ok:
			pic.texture = Thumbs.decode_texture(res.bytes)


func _prompt_text(value) -> String:
	if value == null:
		return ""
	var text := str(value).strip_edges()
	if text == "(no prompt)" or text == "(no prompt saved)":
		return ""
	return text


func _open_prompt(id: String) -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/video/queue/%s/prompt" % id.uri_encode())
	if not is_inside_tree() or desk == null:
		return
	if res.ok:
		desk.show_text(id, _prompt_text(res.json.get("prompt", "")))
	else:
		ForgeApi.notify(res.error, true)


func _toggle_hold() -> void:
	if bool(_meta.get("paused", false)):
		var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/resume", {})
		_after(res, "Queue running")
	else:
		var res2: Dictionary = await ForgeApi.request("POST", "/api/video/queue/pause", {"reason": "paused from The Forge"})
		_after(res2, "Queue paused")


func _set_jail_busy(on: bool) -> void:
	_jailing = on
	if jail_sel:
		jail_sel.disabled = on
	if jail_all:
		jail_all.disabled = on
	if on:
		progress_label.text = "Moving to jail…"
		bar.value = 0
	else:
		bar.value = _render_value
		progress_label.text = _render_text
	if desk and desk.has_method("set_tab_busy"):
		desk.set_tab_busy("queue-jail", on, "Moving to jail…" if on else "")


func _jail(all_waiting: bool) -> void:
	var body := {"all": true} if all_waiting else {"ids": selected.keys()}
	if not all_waiting and selected.is_empty():
		ForgeApi.notify("Tick the jobs to move.", true)
		return
	if _jailing:
		return
	_set_jail_busy(true)
	if is_inside_tree():
		await get_tree().process_frame
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/jail", body)
	if not is_inside_tree():
		return
	_set_jail_busy(false)
	if res.ok:
		selected.clear()
		_sig = ""
		_after(res, "Moved %s to jail" % res.json.get("count", ""))
	else:
		_after(res, "")


func _rebalance() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/rebalance", {})
	_after(res, "Rebalanced %s job(s)" % res.json.get("count", 0) if res.ok else "")


func _retry_all() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/retry-all", {})
	_after(res, "Failed jobs put back in line" if res.ok else "")


func _cancel_running() -> void:
	if desk and not await desk.confirm_cancel("Cancel the running job?", "Work already done on the current render is lost."):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/gen/cancel", {})
	_after(res, "Cancelling the running job")


func _remove(id: String) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/%s/remove" % id.uri_encode(), {})
	selected.erase(id)
	_sig = ""
	_after(res, "%s removed" % id)


func _retry(id: String) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/%s/retry" % id.uri_encode(), {})
	_sig = ""
	_after(res, "Re-queued %s" % res.json.get("retried_as", id) if res.ok else "")


func _after(res: Dictionary, ok_text: String) -> void:
	if not is_inside_tree():
		return
	if res.ok:
		if ok_text != "":
			ForgeApi.notify(ok_text, false)
		if desk:
			desk.request_refresh()
	else:
		ForgeApi.notify(str(res.error), true)
