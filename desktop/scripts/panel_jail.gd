extends Control

const Art = preload("res://scripts/forge_art.gd")
const QueuePanel = preload("res://scripts/panel_queue.gd")

var desk: Control
var summary: Label
var minutes: SpinBox
var rows: VBoxContainer
var selected: Dictionary = {}
var page_label: Label
var prev_button: Button
var next_button: Button
var _sig := ""
# Paging, same as the Queue page: one page of rows as nodes, never thousands.
var _offset := 0
var _limit := 100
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

	var pager := HBoxContainer.new()
	pager.add_theme_constant_override("separation", 8)
	box.add_child(pager)
	prev_button = Button.new()
	prev_button.text = "◀ Back"
	prev_button.pressed.connect(func(): _turn(-1))
	pager.add_child(prev_button)
	page_label = Label.new()
	page_label.add_theme_color_override("font_color", Art.MUTED)
	pager.add_child(page_label)
	next_button = Button.new()
	next_button.text = "Next ▶"
	next_button.pressed.connect(func(): _turn(1))
	pager.add_child(next_button)
	_paint_pager()

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_child(scroll)
	rows = VBoxContainer.new()
	rows.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rows.add_theme_constant_override("separation", 4)
	scroll.add_child(rows)


func setup(owner: Control) -> void:
	desk = owner


func page_offset() -> int:
	return _offset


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
	if paged and int(payload.get("offset", 0)) != _offset:
		_paint_pager()
		return  # an answer for a page the user already left
	if paged and _offset > 0 and _offset >= _total:
		_offset = maxi(0, int(float(_total - 1) / float(_limit)) * _limit)
		_paint_pager()
		if desk:
			desk.request_refresh(false)
		return
	_paint_pager()
	var sig := "%d|" % _offset
	for job in jobs:
		sig += str(job.get("id", "")) + "|"
	if sig == _sig:
		return
	_sig = sig
	_rebuild(jobs)


func _turn(step: int) -> void:
	var last := maxi(0, int(float(_total - 1) / float(_limit)) * _limit)
	var next := clampi(_offset + step * _limit, 0, last)
	if next == _offset:
		return
	_offset = next
	_paint_pager()
	if desk:
		desk.set_page_loading("jail", true, "Loading rows %s–%s…" % [QueuePanel._n(_offset + 1), QueuePanel._n(mini(_offset + _limit, _total))])
		desk.request_refresh(false)


func _paint_pager() -> void:
	if page_label == null:
		return
	if _total <= 0:
		page_label.text = ""
	else:
		page_label.text = "Rows %s–%s of %s" % [QueuePanel._n(_offset + 1), QueuePanel._n(mini(_offset + _limit, _total)), QueuePanel._n(_total)]
	prev_button.disabled = _offset <= 0
	next_button.disabled = _offset + _limit >= _total
	var many := _total > _limit
	prev_button.visible = many
	next_button.visible = many


func _rebuild(jobs: Array) -> void:
	for child in rows.get_children():
		rows.remove_child(child)
		child.free()
	if jobs.is_empty():
		var empty := Label.new()
		empty.text = "Nothing in jail."
		empty.add_theme_color_override("font_color", Art.MUTED)
		rows.add_child(empty)
		return
	for job in jobs:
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
		rows.add_child(row)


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
