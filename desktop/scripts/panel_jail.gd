extends Control

const Art = preload("res://scripts/forge_art.gd")
const QueuePanel = preload("res://scripts/panel_queue.gd")
const VList = preload("res://scripts/vlist.gd")

var desk: Control
var summary: Label
var minutes: SpinBox
var list: VList  # vlist.gd: one long list; only the rows on screen are built
var selected: Dictionary = {}
var _sig := ""
# One long list (vlist.gd): the desk fetches a window of rows around what is
# on screen (page_offset). Rows outside the window show "loading…" for a moment.
var _want_offset := 0       # the window the desk fetches next
var _asked_at := -100000
var _win_offset := 0        # the window we have
var _win_rows: Array = []
var _limit := 200
var _total := 0


func _ready() -> void:
	var root := VBoxContainer.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_theme_constant_override("separation", 8)
	add_child(root)
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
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

	summary = Label.new()
	summary.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(summary)

	var actions := HBoxContainer.new()
	actions.add_theme_constant_override("separation", 8)
	box.add_child(actions)
	var release_sel := Button.new()
	release_sel.text = "Release ticked"
	release_sel.pressed.connect(func(): _release(false))
	actions.add_child(release_sel)
	var release_all := Button.new()
	release_all.text = "Release all"
	release_all.pressed.connect(func(): _release(true))
	actions.add_child(release_all)
	var cancel_sel := Button.new()
	cancel_sel.text = "Cancel ticked"
	cancel_sel.pressed.connect(_cancel_selected)
	actions.add_child(cancel_sel)
	var minute_label := Label.new()
	minute_label.text = "Opens after"
	actions.add_child(minute_label)
	minutes = SpinBox.new()
	minutes.min_value = 1
	minutes.max_value = 24 * 60
	minutes.value = 30
	actions.add_child(minutes)
	var minute_suffix := Label.new()
	minute_suffix.text = "min of an empty queue"
	actions.add_child(minute_suffix)
	var save := Button.new()
	save.text = "Save"
	save.pressed.connect(_save_minutes)
	actions.add_child(save)

	list = VList.new()
	list.empty_text = "Nothing in jail."
	list.row_for = _row_for
	list.view_changed.connect(_on_view)
	box.add_child(list)


func setup(owner: Control) -> void:
	desk = owner


func page_offset() -> int:
	return _want_offset


## `payload` is one page from the desk (has "total"), or an old-style full list.
func on_queue(payload: Dictionary) -> void:
	var meta: Dictionary = payload.get("meta", {})
	var paged := payload.has("total")
	var jobs: Array = []
	for job in payload.get("jobs", []):
		if typeof(job) == TYPE_DICTIONARY and str(job.get("status", "")) == "jailed":
			jobs.append(job)
	_total = int(payload.get("total", jobs.size()))
	_limit = maxi(1, int(payload.get("limit", _limit)))
	if _total <= 0:
		summary.text = "Jail is empty."
	else:
		summary.text = "%s in jail" % QueuePanel._n(_total)
		if meta.get("paused", false):
			summary.text += " — the queue is paused, so the jail stays shut"
		elif meta.get("jail_release_in", null) != null:
			summary.text += " — opens in %s" % _fmt(int(meta.get("jail_release_in", 0)))
		else:
			summary.text += " — opens %s min after the queue goes empty" % int(meta.get("jail_minutes", 30))
	if minutes and get_viewport() and get_viewport().gui_get_focus_owner() != minutes.get_line_edit():
		if int(meta.get("jail_minutes", 0)) > 0:
			minutes.value = int(meta.get("jail_minutes"))
	var off := int(payload.get("offset", 0)) if paged else 0
	var sig := "%d|%d|" % [off, _total]
	for job in jobs:
		sig += str(job.get("id", "")) + "|"
	if sig != _sig:
		_sig = sig
		_win_offset = off
		_win_rows = jobs
		list.set_total(_total)
		list.refresh()
	_check_cover()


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
	label.text = "Row %s · loading…" % QueuePanel._n(i + 1)
	label.add_theme_color_override("font_color", Art.MUTED)
	row.add_child(label)
	return row


## One Jail row, built when it comes on screen.
func _build_row(job: Dictionary) -> Control:
	var id := str(job.get("id", ""))
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	var tick := CheckBox.new()
	tick.button_pressed = selected.has(id)
	tick.toggled.connect(_tick.bind(id))
	row.add_child(tick)
	var label := Label.new()
	label.text = "%s   %s   %s" % [id, job.get("kind", "job"), str(job.get("label", "")).substr(0, 80)]
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	label.clip_text = true
	row.add_child(label)
	var release := Button.new()
	release.text = "Release"
	release.pressed.connect(_release_one.bind(id))
	row.add_child(release)
	var cancel := Button.new()
	cancel.text = "Cancel"
	cancel.pressed.connect(_cancel_one.bind(id))
	row.add_child(cancel)
	return row


func _tick(on: bool, id: String) -> void:
	if on:
		selected[id] = true
	else:
		selected.erase(id)


func _release(all_jobs: bool) -> void:
	if not all_jobs and selected.is_empty():
		ForgeApi.notify("Tick the jobs to release.", true)
		return
	var body := {"all": true} if all_jobs else {"ids": selected.keys()}
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/jail/release", body)
	if res.ok:
		selected.clear()
		_sig = ""
		ForgeApi.notify("Released %s" % res.json.get("count", ""), false)
		if desk:
			desk.request_refresh()
	else:
		ForgeApi.notify(str(res.error), true)


func _release_one(id: String) -> void:
	selected = {id: true}
	_release(false)


func _cancel_selected() -> void:
	if selected.is_empty():
		ForgeApi.notify("Tick the jobs to cancel.", true)
		return
	if desk and not await desk.confirm_cancel("Cancel jailed jobs?", "Cancel %d jailed job(s)? They can be put back from the queue's cancelled list in the web UI." % selected.size()):
		return
	for id in selected.keys():
		await ForgeApi.request("POST", "/api/video/queue/%s/remove" % str(id).uri_encode(), {})
	selected.clear()
	_sig = ""
	ForgeApi.notify("Cancelled.", false)
	if desk:
		desk.request_refresh()


func _cancel_one(id: String) -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/%s/remove" % id.uri_encode(), {})
	selected.erase(id)
	_sig = ""
	if res.ok:
		ForgeApi.notify("%s cancelled" % id, false)
		if desk:
			desk.request_refresh()
	else:
		ForgeApi.notify(str(res.error), true)


func _save_minutes() -> void:
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/jail/settings", {"minutes": int(minutes.value)})
	if res.ok:
		ForgeApi.notify("Jail opens after %s min of an empty queue" % res.json.get("minutes", int(minutes.value)), false)
	else:
		ForgeApi.notify(str(res.error), true)


func _fmt(seconds: int) -> String:
	var sec := maxi(0, seconds)
	var m := int(sec / 60.0)
	var s := sec % 60
	if m:
		return "%dm %ds" % [m, s]
	return "%ds" % s
