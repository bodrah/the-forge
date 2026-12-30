extends Control

const LoginScreen = preload("res://scripts/screen_login.gd")
const DeskScreen = preload("res://scripts/screen_desk.gd")
const ImportFile = preload("res://scripts/qg_import.gd")
const _keep_parsed := [
	preload("res://scripts/forge_profiles.gd"),
	preload("res://scripts/ui_theme.gd"),
	preload("res://scripts/panel_conjure.gd"),
	preload("res://scripts/panel_queue.gd"),
	preload("res://scripts/panel_jail.gd"),
	preload("res://scripts/panel_gallery.gd"),
	preload("res://scripts/panel_settings.gd"),
	preload("res://scripts/thumb_grid.gd"),
	preload("res://scripts/image_cache.gd"),
	preload("res://scripts/forge_art.gd"),
]

var _login: Control
var _desk: Control
var _splash: Control
var _splash_bar: ProgressBar
var _splash_label: Label
var _splash_skip: Button
## Loading screen: get the newest version from GitHub when the server does not
## start (the in-app Update needs a running server; this does not).
var _splash_update: Button
var _update_note := ""
var _ready_skipped := false
var _section_box: VBoxContainer
var _section_labels: Dictionary = {}
var _section_bars: Dictionary = {}
var _section_active := ""
var _closing := false

const _SECTION_ORDER := ["modules", "queue", "gallery", "jail"]
const _SECTION_TEXT := {
	"modules": "Loading modules",
	"queue": "Loading queue",
	"gallery": "Loading gallery",
	"jail": "Loading jail",
}


func _ready() -> void:
	_set_window_title()
	preload("res://scripts/app_update.gd").cleanup_old()   # the file a Windows update left
	call_deferred("_set_window_title")
	if OS.get_environment("FORGE_DESK_SELFTEST") == "1":
		# The self-test never talks to the real Forge: every request fails at
		# once on a closed local port, and no thread is left waiting at quit.
		ForgeApi.base_url = "http://127.0.0.1:9"
		ForgeApi.cookies.clear()
		var err := ImportFile.self_test()
		if err == "":
			err = preload("res://scripts/image_cache.gd").self_test()
		if err == "":
			err = preload("res://scripts/gallery_filter.gd").self_test()
		if err == "":
			err = preload("res://scripts/panel_settings.gd").self_test()
		if err == "":
			err = preload("res://scripts/push_stream.gd").self_test()
		if err == "":
			err = preload("res://scripts/zoom_view.gd").self_test()
		if err == "":
			err = preload("res://scripts/app_update.gd").self_test()
		if err == "":
			err = preload("res://scripts/local_forge.gd").self_test()
		if err == "":
			err = preload("res://scripts/ui_display.gd").self_test()
		if err == "":
			err = preload("res://scripts/feature_gate.gd").self_test()
		if err == "":
			var rt := ready_text(true, false, 40)
			if rt.find("✓ The Forge server") < 0 or rt.find("… ComfyUI") < 0 or rt.find("few minutes") < 0:
				err = "loading screen text: " + rt
		if err != "":
			push_error(err)
			print("SELFTEST_FAIL ", err)
			get_tree().quit(1)
			return
		theme = preload("res://scripts/ui_theme.gd").make()
		var login := LoginScreen.new()
		add_child(login)
		var desk = DeskScreen.new()
		add_child(desk)
		print("UI_BUILT")
		await get_tree().create_timer(1.0).timeout
		var ui_err := _exercise_ui(desk)
		if ui_err == "":
			ui_err = await _exercise_async()
		if ui_err == "":
			ui_err = await _exercise_vlist(desk)
		if ui_err != "":
			push_error(ui_err)
			print("SELFTEST_FAIL ", ui_err)
			get_tree().quit(1)
			return
		await get_tree().create_timer(1.5).timeout
		print("SELFTEST_OK")
		get_tree().quit(0)
		return
	theme = preload("res://scripts/ui_theme.gd").make()
	# Saved text size and font (Settings ▸ Text & display). Default: unchanged.
	preload("res://scripts/ui_display.gd").apply(get_window(), theme)
	get_tree().set_auto_accept_quit(false)
	get_tree().root.close_requested.connect(_begin_close)
	_show_splash("Starting…")
	# The server is on this PC? Start The Forge and ComfyUI if they are not running.
	preload("res://scripts/local_forge.gd").launch_check(ForgeApi.base_url)
	ForgeApi.auth_lost.connect(_on_auth_lost)
	_boot()


## Ctrl and + / - / 0 change the text size anywhere (also on the login and loading screens).
func _input(event: InputEvent) -> void:
	if preload("res://scripts/ui_display.gd").handle_key(get_tree(), event):
		get_viewport().set_input_as_handled()


func _set_window_title() -> void:
	DisplayServer.window_set_title("The Forge")
	var icon := preload("res://scripts/forge_art.gd").texture("res://art/favicon.png")
	if icon and icon.get_image():
		DisplayServer.set_icon(icon.get_image())


func _process(delta: float) -> void:
	if _splash == null or not _splash.visible:
		return
	if _section_active != "" and _section_bars.has(_section_active):
		var active: ProgressBar = _section_bars[_section_active]
		active.value = fmod(active.value + delta * 50.0, 100.0)
	elif _splash_bar and _splash_bar.visible:
		_splash_bar.value = fmod(_splash_bar.value + delta * 50.0, 100.0)


func _begin_close() -> void:
	if _closing:
		return
	_closing = true
	_show_splash("Closing…")
	# Windows: the app is the on/off switch. Closing it stops The Forge and
	# ComfyUI on this PC (only the ones of this install; see Stop-TheForge.ps1).
	preload("res://scripts/local_forge.gd").stop_on_close(ForgeApi.base_url)
	_hide_extra_windows(get_tree().root)
	await RenderingServer.frame_post_draw
	if is_inside_tree():
		get_tree().quit()


func _hide_extra_windows(node: Node) -> void:
	for child in node.get_children():
		if child is Window and child != get_tree().root:
			child.hide()
		_hide_extra_windows(child)


func _boot() -> void:
	await get_tree().process_frame
	if not is_inside_tree() or _closing:
		return
	await _wait_until_ready()
	if not is_inside_tree() or _closing:
		return
	_show_splash("Checking the login…")
	if ForgeApi.has_session():
		var res: Dictionary = await ForgeApi.request("GET", "/api/auth/status", null, false, 15.0)
		if not is_inside_tree():
			return
		if res.ok and bool(res.json.get("authenticated", false)):
			await _open_desk()
			return
		# Forget the saved login only when the server ANSWERED "not logged in".
		# No answer (still starting, or "Continue anyway") keeps it: the login
		# screen then logs in by itself as soon as the server answers.
		if int(res.get("status", 0)) > 0:
			ForgeApi.clear_session()
	if _closing:
		return
	_show_login()
	_hide_splash()


func _open_desk() -> void:
	if _closing:
		return
	_show_splash("Opening The Forge…")
	await get_tree().process_frame
	if not is_inside_tree() or _closing:
		return
	_show_desk()
	if _splash:
		_splash.move_to_front()
	await _load_sections()
	if not is_inside_tree() or _closing:
		return
	_hide_splash()


func _show_splash(text: String) -> void:
	if _splash == null:
		const Art = preload("res://scripts/forge_art.gd")
		var splash := Control.new()
		splash.set_anchors_preset(Control.PRESET_FULL_RECT)
		splash.z_index = 20
		splash.mouse_filter = Control.MOUSE_FILTER_STOP
		var bg := ColorRect.new()
		bg.color = Art.BG
		bg.set_anchors_preset(Control.PRESET_FULL_RECT)
		bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
		splash.add_child(bg)
		splash.add_child(Art.hero_band(0.62))
		var dim := ColorRect.new()
		dim.color = Color(0.043, 0.027, 0.078, 0.38)
		dim.set_anchors_preset(Control.PRESET_FULL_RECT)
		dim.mouse_filter = Control.MOUSE_FILTER_IGNORE
		splash.add_child(dim)
		var center := CenterContainer.new()
		center.set_anchors_preset(Control.PRESET_FULL_RECT)
		center.mouse_filter = Control.MOUSE_FILTER_IGNORE
		splash.add_child(center)
		var box := VBoxContainer.new()
		box.custom_minimum_size = Vector2(460, 0)
		box.add_theme_constant_override("separation", 12)
		center.add_child(box)
		box.add_child(Art.mascot(Vector2(200, 160)))
		var title := Art.heading("THE FORGE", 28)
		title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		box.add_child(title)
		box.add_child(Art.acid_rule())
		_splash_label = Label.new()
		_splash_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		_splash_label.add_theme_color_override("font_color", Art.VIOLET)
		box.add_child(_splash_label)
		_splash_bar = ProgressBar.new()
		_splash_bar.min_value = 0
		_splash_bar.max_value = 100
		_splash_bar.value = 0
		_splash_bar.show_percentage = false
		_splash_bar.custom_minimum_size = Vector2(0, 16)
		box.add_child(_splash_bar)
		_splash_skip = Button.new()
		_splash_skip.text = "Continue anyway"
		_splash_skip.visible = false
		_splash_skip.pressed.connect(func(): _ready_skipped = true)
		box.add_child(_splash_skip)
		_splash_update = Button.new()
		_splash_update.text = "Update The Forge and try again"
		_splash_update.tooltip_text = "Gets the newest version from GitHub (a fix may be there), then starts The Forge again."
		_splash_update.visible = false
		_splash_update.pressed.connect(_update_and_retry)
		box.add_child(_splash_update)
		_section_box = VBoxContainer.new()
		_section_box.add_theme_constant_override("separation", 8)
		_section_box.visible = false
		box.add_child(_section_box)
		for section_id in _SECTION_ORDER:
			var row := VBoxContainer.new()
			row.add_theme_constant_override("separation", 3)
			var section_label := Label.new()
			section_label.text = str(_SECTION_TEXT[section_id])
			section_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			section_label.add_theme_color_override("font_color", Art.MUTED)
			row.add_child(section_label)
			var section_bar := ProgressBar.new()
			section_bar.min_value = 0
			section_bar.max_value = 100
			section_bar.value = 0
			section_bar.show_percentage = false
			section_bar.custom_minimum_size = Vector2(0, 14)
			row.add_child(section_bar)
			_section_box.add_child(row)
			_section_labels[section_id] = section_label
			_section_bars[section_id] = section_bar
		_splash = splash
		add_child(_splash)
	if _closing and text != "Closing…":
		return
	if text != "":
		_splash_label.text = text
		_splash_label.visible = true
		_splash_bar.visible = true
		_section_active = ""
		if _section_box:
			_section_box.visible = false
	_splash.visible = true
	_splash.move_to_front()


func _show_section_loads() -> void:
	const Art = preload("res://scripts/forge_art.gd")
	_show_splash("")
	_splash_label.visible = false
	_splash_bar.visible = false
	_section_box.visible = true
	_section_active = ""
	for section_id in _SECTION_ORDER:
		var section_label: Label = _section_labels[section_id]
		section_label.text = str(_SECTION_TEXT[section_id])
		section_label.add_theme_color_override("font_color", Art.MUTED)
		var section_bar: ProgressBar = _section_bars[section_id]
		section_bar.value = 0


func _activate_section(section_id: String) -> void:
	const Art = preload("res://scripts/forge_art.gd")
	for done_id in _SECTION_ORDER:
		if done_id == section_id:
			break
		var done_bar: ProgressBar = _section_bars[done_id]
		done_bar.value = 100
		var done_label: Label = _section_labels[done_id]
		done_label.add_theme_color_override("font_color", Art.ACID)
	_section_active = section_id
	var section_label: Label = _section_labels[section_id]
	section_label.add_theme_color_override("font_color", Art.VIOLET)
	var section_bar: ProgressBar = _section_bars[section_id]
	section_bar.value = 0


func _load_sections() -> void:
	_show_section_loads()
	await get_tree().process_frame
	if not is_inside_tree() or _closing or _desk == null:
		return
	_activate_section("modules")
	await get_tree().process_frame
	if _desk.has_method("preload_modules"):
		await _desk.preload_modules()
	if not is_inside_tree() or _closing:
		return
	_activate_section("queue")
	await get_tree().process_frame
	if _desk.has_method("preload_queue"):
		await _desk.preload_queue()
	if not is_inside_tree() or _closing:
		return
	_activate_section("gallery")
	await get_tree().process_frame
	var gallery_ready := true
	if _desk.has_method("preload_gallery"):
		gallery_ready = await _desk.preload_gallery()
	if not is_inside_tree() or _closing:
		return
	if not gallery_ready and _section_labels.has("gallery"):
		var gallery_label: Label = _section_labels["gallery"]
		gallery_label.text = "Gallery keeps loading"
	_activate_section("jail")
	await get_tree().process_frame
	if _desk.has_method("preload_jail"):
		await _desk.preload_jail()
	if not is_inside_tree() or _closing:
		return
	_section_active = ""
	for section_id in _SECTION_ORDER:
		var section_bar: ProgressBar = _section_bars[section_id]
		section_bar.value = 100
	await get_tree().process_frame


## Nothing shows until The Forge and its ComfyUI both answer; the loading screen
## says which one it still waits for. A server on another PC that does not answer
## at all goes straight on to the login screen, where its address can be changed.
## After 3 minutes a "Continue anyway" button appears, so nobody is ever stuck.
func _wait_until_ready() -> void:
	const LocalForge = preload("res://scripts/local_forge.gd")
	var local: bool = LocalForge.is_local(ForgeApi.base_url)
	var t0 := Time.get_ticks_msec()
	_ready_skipped = false
	if local:
		_show_splash(ready_text(false, false, 0))
	while is_inside_tree() and not _closing and not _ready_skipped:
		var res: Dictionary = await ForgeApi.request("GET", "/api/ready", null, false, 6.0)
		if not is_inside_tree() or _closing:
			return
		var forge_ok := int(res.get("status", 0)) > 0
		var comfy_ok := false
		if res.ok and typeof(res.json) == TYPE_DICTIONARY:
			comfy_ok = bool(res.json.get("comfy", false))
		elif forge_ok:
			comfy_ok = true   # an older Forge without this check: it answering is enough
		if forge_ok and comfy_ok:
			break
		if not forge_ok and not local:
			break             # another PC: the login screen shows the error and the address
		var secs := int((Time.get_ticks_msec() - t0) / 1000.0)
		# On this PC "connection refused" only means "not started yet": never give
		# up, keep waiting (the app started it once at launch). After a minute,
		# show the end of the log of the part that is missing.
		var tail := ""
		if local and secs >= 60:
			tail = LocalForge.log_tail(5, ["comfyui.err.log", "comfyui.log"] if forge_ok else ["forge.err.log", "forge.log"])
		_show_splash(ready_text(forge_ok, comfy_ok, secs, tail))
		if _update_note != "":
			_show_splash(ready_text(forge_ok, comfy_ok, secs) + "\n\n" + _update_note)
		if _splash_skip:
			_splash_skip.visible = secs >= 180
		if _splash_update:
			_splash_update.visible = local and secs >= 60 and LocalForge.update_script() != ""
		await get_tree().create_timer(2.0).timeout
	if _splash_skip:
		_splash_skip.visible = false
	if _splash_update:
		_splash_update.visible = false
	_update_note = ""


static func ready_text(forge_ok: bool, comfy_ok: bool, secs: int, tail := "") -> String:
	var lines: Array = ["Starting The Forge…", ""]
	lines.append(("✓ " if forge_ok else "… ") + "The Forge server" + ("" if forge_ok else " — starting"))
	lines.append(("✓ " if comfy_ok else "… ") + "ComfyUI, which makes the pictures" + ("" if comfy_ok else " — starting"))
	if secs >= 30:
		lines.append("")
		lines.append("The first start can take a few minutes (%d s). It keeps trying." % secs)
	if tail != "":
		lines.append("")
		lines.append("Last lines of its log:")
		lines.append(tail)
	return "\n".join(lines)


func _hide_splash() -> void:
	if _splash and not _closing:
		_splash.visible = false


func _show_login() -> void:
	if _desk and is_instance_valid(_desk):
		_desk.queue_free()
		_desk = null
	if _login and is_instance_valid(_login):
		return
	_login = LoginScreen.new()
	_login.set_anchors_preset(Control.PRESET_FULL_RECT)
	_login.logged_in.connect(_open_desk)
	add_child(_login)


func _show_desk() -> void:
	if _desk and is_instance_valid(_desk):
		return
	if _login and is_instance_valid(_login):
		_login.queue_free()
		_login = null
	_desk = DeskScreen.new()
	_desk.set_anchors_preset(Control.PRESET_FULL_RECT)
	_desk.logged_out.connect(_show_login)
	add_child(_desk)


func _on_auth_lost() -> void:
	ForgeApi.notify("Session ended. Log in again.", true)
	_show_login()


func _has_button(node: Node, label: String) -> bool:
	if node is Button and (node as Button).text == label:
		return true
	for child in node.get_children():
		if _has_button(child, label):
			return true
	return false


func _live_children(node: Node) -> int:
	var n := 0
	for child in node.get_children():
		if not child.is_queued_for_deletion():
			n += 1
	return n


func _row_text(node: Node) -> String:
	var out := ""
	for child in node.get_children():
		if child.is_queued_for_deletion():
			continue
		if child is Label:
			out += (child as Label).text
		out += _row_text(child)
	return out


func _exercise_ui(desk) -> String:
	var sample := {
		"jobs": [
			{"id": "r1", "status": "running", "kind": "quickgen", "label": "rendering one", "images": 2, "error": ""},
			{"id": "q1", "status": "queued", "kind": "quickgen", "label": "waiting one", "images": 1},
			{"id": "e1", "status": "error", "kind": "quickgen", "label": "failed one", "error": "oom"},
			{"id": "j1", "status": "jailed", "kind": "quickgen", "label": "parked one", "images": 1},
			{"id": "d1", "status": "done", "kind": "quickgen", "label": "done one"},
		],
		"meta": {
			"paused": true,
			"pause_reason": "paused from The Forge",
			"jail_minutes": 30,
			"jail_release_in": 125,
			"jailed": 1,
		},
	}
	if not _has_button(desk.conjure, "Rush Conjuration"):
		return "rush conjuration button missing"
	var front_ids: Array = desk.conjure._queued_ids({"job_id": "a", "job_ids": ["a", "b", ""]})
	if front_ids != ["a", "b"]:
		return "queue next ids %s" % str(front_ids)
	var one_id: Array = desk.conjure._queued_ids({"job_id": "only"})
	if one_id != ["only"]:
		return "queue next one id %s" % str(one_id)
	var conj = desk.conjure
	conj._fill_boxes({"instances": [{"id": "local", "name": "PC"}, {"id": "civitai", "name": "CivitAI", "paid": true}]})
	conj._filling = true   # only the button: no new lists from the server here
	conj.boxes.select(0)
	conj.boxes.item_selected.emit(0)
	if conj.add_model_btn.visible:
		return "add model shows on a normal box"
	if conj.pay.visible:
		return "civitai choice shows on a normal box"
	var shared_was: bool = conj.balance_box.button_pressed
	conj.balance_box.button_pressed = true
	var shared_shows: bool = conj.pay.visible
	conj.balance_box.button_pressed = shared_was
	if not shared_shows:
		return "civitai choice does not show when any box may take it"
	conj.boxes.select(1)
	conj.boxes.item_selected.emit(1)
	if not conj.add_model_btn.visible:
		return "add model does not show on the CivitAI box"
	var pay_was: int = conj.pay.selected
	conj.pay.select(1)
	var pay_err := ""
	if not conj.pay.visible or conj._body_from_page("x", false).get("civitai") != "nsfw":
		pay_err = "civitai nsfw is not on a conjure job"
	var pay_page: Dictionary = conj._import_page()
	if conj.ImportFile.body_for({"prompt": "x"}, pay_page, {}, {}, false).get("civitai") != "nsfw" or conj.ImportFile.body_for({"prompt": "x", "civitai": "sfw"}, pay_page, {}, {}, false).get("civitai") != "sfw":
		pay_err = "civitai choice and a file's own mark"
	conj.pay.select(pay_was)
	if pay_err != "":
		return pay_err
	conj._filling = false
	var box_err := _boxes_self_test(conj)
	if box_err != "":
		return box_err
	var civ = preload("res://scripts/civitai_models.gd").new()
	desk.add_child(civ)
	var civ_err: String = civ.self_test()
	civ.queue_free()
	if civ_err != "":
		return civ_err
	conj._fill_boxes({})
	var nav: Array = desk._buttons.keys()
	if nav != ["snake", "storyboard", "img2img", "conjure", "queue", "gallery", "shared", "jail", "grow", "vision", "repair", "ltx", "t2v", "settings"]:
		return "nav order %s" % str(nav)
	if desk._buttons["gallery"].text != "Gallery":
		return "gallery nav before load %s" % desk._buttons["gallery"].text
	desk._paint_queue(sample)
	if desk._buttons["queue"].text != "Queue (2)":
		return "queue count %s" % desk._buttons["queue"].text
	desk._apply_queue_state({"waiting": 0, "running": 0, "paused": false})
	if desk._buttons["queue"].text != "Queue":
		return "queue count stayed %s" % desk._buttons["queue"].text
	if desk._buttons["jail"].text != "Jail (1)":
		return "jail count changed %s" % desk._buttons["jail"].text
	desk._apply_queue_state({"waiting": 5, "running": 1, "paused": true})
	if desk._buttons["queue"].text != "Queue (6)":
		return "passive queue count %s" % desk._buttons["queue"].text
	if str(desk._queue_label.text).find("held") < 0:
		return "queue held label %s" % desk._queue_label.text
	desk._note_finished(sample["jobs"])
	desk.queue_panel.on_queue(sample)
	desk.jail_panel.on_queue(sample)
	desk.queue_panel.list.flush()
	desk.jail_panel.list.flush()
	if _live_children(desk.queue_panel.list.area) != 3:
		return "queue rows %d" % _live_children(desk.queue_panel.list.area)
	if _live_children(desk.jail_panel.list.area) != 1:
		return "jail rows %d" % _live_children(desk.jail_panel.list.area)
	if desk.queue_panel.hold_button.text != "Resume":
		return "pause button is %s" % desk.queue_panel.hold_button.text
	var held_row: Node = desk.queue_panel.list.area.get_child(0)
	sample["meta"]["paused"] = false
	desk.queue_panel.on_queue(sample)
	desk.queue_panel.list.flush()
	if desk.queue_panel.hold_button.text != "Pause":
		return "resume button is %s" % desk.queue_panel.hold_button.text
	if desk.queue_panel.list.area.get_child(0) != held_row:
		return "pause redrew the queue"
	if str(desk.queue_panel.summary.text).find("held") >= 0:
		return "queue stayed held"
	sample["meta"]["paused"] = true
	desk.queue_panel.on_queue(sample)
	desk.queue_panel.list.flush()
	if desk.queue_panel.list.area.get_child(0) != held_row:
		return "resume redrew the queue"
	if str(desk.jail_panel.summary.text).find("paused") < 0:
		return "jail summary %s" % desk.jail_panel.summary.text
	sample["meta"]["paused"] = false
	desk.jail_panel.on_queue(sample)
	if str(desk.jail_panel.summary.text).find("2m 5s") < 0:
		return "jail countdown %s" % desk.jail_panel.summary.text
	var released := sample.duplicate(true)
	var released_jobs: Array = released["jobs"]
	for i in released_jobs.size():
		var released_job: Dictionary = released_jobs[i]
		if str(released_job.get("id", "")) == "j1":
			released_job["status"] = "queued"
			released_jobs[i] = released_job
	desk._apply_queue_lists(released)
	desk.queue_panel.list.flush()
	desk.jail_panel.list.flush()
	if _row_text(desk.jail_panel.list.area).find("j1") >= 0:
		return "released job stayed in jail"
	if str(desk.jail_panel.summary.text).find("empty") < 0:
		return "jail summary after release %s" % desk.jail_panel.summary.text
	if _row_text(desk.queue_panel.list.area).find("j1") < 0:
		return "released job missing from queue"
	if str(desk.queue_panel.summary.text).find("2 waiting") < 0:
		return "queue summary after release %s" % desk.queue_panel.summary.text
	var live: Array = [
		{"id": "a", "box": "local", "label": "one", "w": 896, "h": 1152, "pct": 42.7, "seq": 0, "index": 1, "total": 1},
		{"id": "b", "box": "civitai", "label": "two", "w": 1216, "h": 832, "pct": 3.0, "seq": 0, "index": 2, "total": 4}]
	desk.queue_panel.show_live(live)
	var cards: Array = desk.queue_panel._live_cards.values()
	if cards.size() != 2 or not desk.queue_panel.live_row.visible or cards[0].number.text != "42%":
		return "live pictures: cards"
	if cards[0].pic.texture != null or not cards[0].wait.visible:
		return "live pictures: an empty box before the first picture"
	for i in 2:
		var shape: Vector2 = cards[i].frame.custom_minimum_size
		if absf(shape.x / shape.y - float(live[i].w) / live[i].h) > 0.01:
			return "live pictures: shape %s" % shape
	desk.queue_panel.show_live([])
	if desk.queue_panel.live_row.visible or not desk.queue_panel._live_cards.is_empty():
		return "live pictures: cards stayed"
	desk.queue_panel.on_queue({"jobs": [{"id": "sv", "status": "running", "saving": true, "label": "x"}, {"id": "dr", "status": "running", "label": "y"}], "total": 2, "offset": 0, "limit": 100, "counts": {"running": 2}, "meta": {}})
	if str(desk.queue_panel._job_now.get("id", "")) != "dr" or not desk.queue_panel.summary.text.begins_with("1 running · 1 saving · 0 waiting"):
		return "a picture that is only saved: %s / %s" % [desk.queue_panel._job_now.get("id", ""), desk.queue_panel.summary.text]
	desk.queue_panel.on_queue(sample)
	desk.queue_panel.on_progress({"status": "idle", "message": "ROUND 0 done"})
	var before: Dictionary = desk.queue_panel._job_now
	desk.queue_panel._job_now = {"id": "a", "kind": "edit", "label": "a job", "started": Time.get_unix_time_from_system() - 65.0}
	desk.queue_panel.show_live(live)
	if desk.queue_panel.status_label.text != "Running…  ·  a job" or not desk.queue_panel.job_label.text.begins_with("Current job: 42% · 1m"):
		return "a running job that is not a picture shows as %s / %s" % [desk.queue_panel.status_label.text, desk.queue_panel.job_label.text]
	desk.queue_panel.show_live([])
	desk.queue_panel._job_now = {}
	desk.queue_panel._show_progress()
	if not desk.queue_panel.status_label.text.begins_with("Idle"):
		return "an empty line must say Idle"
	desk.queue_panel._job_now = before
	desk.queue_panel.on_progress({"status": "running", "total_images": 4, "processed_images": 1})
	var render_text: String = desk.queue_panel.progress_label.text
	desk.queue_panel._set_jail_busy(true)
	if not desk._busy_bar.visible or not desk._busy_reasons.has("queue-jail"):
		return "jail move bar hidden"
	if str(desk._busy_reasons["queue-jail"]) != "Moving to jail…":
		return "jail move text"
	if desk.queue_panel.progress_label.text != "Moving to jail…":
		return "jail move label"
	if not desk.queue_panel.jail_sel.disabled or not desk.queue_panel.jail_all.disabled:
		return "jail buttons stayed clickable"
	desk.queue_panel._set_jail_busy(false)
	if desk._busy_reasons.has("queue-jail"):
		return "jail move bar stayed up"
	if desk.queue_panel.progress_label.text != render_text:
		return "render label lost"
	if not desk.conjure.find_children("*", "ProgressBar", true, false).is_empty():
		return "conjure shows a progress bar"
	desk.conjure._fill_boxes({})
	if desk.conjure._filling:
		return "empty box list left the form locked"
	if desk.conjure.boxes.item_count != 1:
		return "default box missing"
	desk.conjure._fill_boxes({
		"instances": [
			{"id": "gpu-a", "name": "main-pc", "enabled": true, "vram_gb": 24},
			{"id": "gpu-b", "name": "spare", "enabled": false, "vram_gb": 16},
		],
	})
	if desk.conjure._filling:
		return "box list left the form locked"
	if desk.conjure.boxes.item_count != 1:
		return "disabled box was shown (%d)" % desk.conjure.boxes.item_count
	if str(desk.conjure.boxes.get_item_metadata(desk.conjure.boxes.selected)) != "gpu-a":
		return "selected box metadata wrong"
	for cap in ["Size", "Width", "Height", "Steps", "CFG", "Sampler", "Scheduler", "Qty", "Seed"]:
		if not desk.conjure.field_labels.has(cap):
			return "missing %s label" % cap
		var cap_label: Label = desk.conjure.field_labels[cap]
		if cap_label.text != cap:
			return "label %s" % cap_label.text
	var size_row: Node = desk.conjure.width_spin.get_parent().get_parent()
	if size_row.get_child(1).get_child(0) != desk.conjure.field_labels["Width"]:
		return "width label order"
	if size_row.get_child(2).get_child(0) != desk.conjure.field_labels["Height"]:
		return "height label order"
	if size_row.get_child(3).get_child(0) != desk.conjure.field_labels["Steps"]:
		return "steps label order"
	if size_row.get_child(4).get_child(0) != desk.conjure.field_labels["CFG"]:
		return "cfg label order"
	if size_row.get_child(5).get_child(0) != desk.conjure.field_labels["Sampler"]:
		return "sampler label order"
	if size_row.get_child(6).get_child(0) != desk.conjure.field_labels["Scheduler"]:
		return "scheduler label order"
	if size_row.get_child(7).get_child(0) != desk.conjure.field_labels["Qty"]:
		return "qty label order"
	# A model change picks the family's sampler and scheduler.
	desk.conjure._apply_family_sampling("illustrious")
	if desk.conjure._picked_name(desk.conjure.scheduler_opt) != "normal" or desk.conjure._picked_name(desk.conjure.sampler_opt) != "euler_ancestral":
		return "illustrious did not get euler_ancestral + normal"
	desk.conjure._apply_family_sampling("anima")
	if desk.conjure._picked_name(desk.conjure.scheduler_opt) != "simple" or desk.conjure._picked_name(desk.conjure.sampler_opt) != "euler":
		return "anima did not get euler + simple"
	# Optional features: what is not installed is hidden, and comes back when it is.
	var gate = preload("res://scripts/feature_gate.gd")
	gate.known = true
	gate.installed = {"writer": false, "video": false, "upscale": false, "edit": true, "faces": false}
	desk.apply_features()
	if desk._buttons["vision"].visible or desk._buttons["ltx"].visible or not desk._buttons["conjure"].visible:
		return "features: tabs not hidden/shown right"
	if not desk._buttons["grow"].visible or desk.conjure.transmute_btn.visible:
		return "features: grow tab or Transmute wrong"
	if desk.grow_panel._sec_videos.visible or not desk.grow_panel._sec_mix.visible:
		return "features: Monster Lab sections wrong"
	gate.known = false
	desk.apply_features()
	if not desk._buttons["vision"].visible or not desk.conjure.transmute_btn.visible:
		return "features: not shown again when unknown"
	var fp = preload("res://scripts/vault_features.gd").new()
	desk.add_child(fp)
	fp.paint({"vram_gb": 8, "comfy_ours": true, "features": [
		{"id": "writer", "title": "AI writer", "about": "x", "installed": false, "missing": ["AI model file"], "download_gb": 5.3, "warn": "", "can_install": true, "why_not": "", "job": {"state": "running", "percent": 40, "step": "Downloading… 2.1 of 5.3 GB"}},
		{"id": "video", "title": "Video", "about": "y", "installed": false, "missing": [], "download_gb": 0, "warn": "", "can_install": false, "why_not": "Not installable from here yet.", "job": null}]})
	if not fp._rows["writer"]["bar"].visible or fp._rows["writer"]["install"].disabled == false or fp._rows["video"]["install"].visible:
		return "features page: rows wrong"
	fp._timer.stop()
	fp.queue_free()
	desk.gallery_panel.reset_filters(false)
	desk.gallery_panel._all = [
		{"rel_path": "Amber/x.png", "filename": "x.png", "display_name": "x", "v": "1"},
		{"rel_path": "Amber/y.mp4", "filename": "y.mp4"},
		"skip-me",
	]
	desk.gallery_panel._apply_filter(true)
	if desk.gallery_panel.count_label.text != "1 pictures":
		return "gallery count %s" % desk.gallery_panel.count_label.text
	if desk._buttons["gallery"].text != "Gallery":
		return "gallery nav counted before load %s" % desk._buttons["gallery"].text
	desk.gallery_panel.loaded = true
	desk.gallery_panel._paint_count()
	desk._current = "jail"
	desk._note_finished([{"id": "fresh-done", "status": "done"}])
	if desk.gallery_panel._loading:
		return "jail refreshed the gallery"
	desk._current = "conjure"
	if desk._buttons["gallery"].text != "Gallery (1)":
		return "gallery nav %s" % desk._buttons["gallery"].text
	if not desk.gallery_panel._wants_prefetch({"rel_path": "Amber/x.png"}):
		return "prefetch skipped a picture"
	if desk.gallery_panel._wants_prefetch({"rel_path": "Amber/y.mp4"}):
		return "prefetch would download a video"
	if desk.gallery_panel.PREFETCH_BATCH != 10:
		return "prefetch batch %s" % str(desk.gallery_panel.PREFETCH_BATCH)
	if desk.gallery_panel.PREFETCH_PAUSE != 300.0:
		return "prefetch pause %s" % str(desk.gallery_panel.PREFETCH_PAUSE)
	if desk.gallery_panel._cache_timer == null or not desk.gallery_panel._cache_timer.one_shot:
		return "prefetch timer"
	if desk.gallery_panel._prompt_text("(no prompt)") != "":
		return "no-prompt placeholder stayed"
	var card: VBoxContainer = desk.gallery_panel.viewer_card
	if card.get_child(0) != desk.gallery_panel.viewer_zoom or desk.gallery_panel.viewer_zoom.pic != desk.gallery_panel.viewer_tex:
		return "preview image is not above the controls"
	if card.get_child(2) != desk.gallery_panel.viewer_tools:
		return "controls are not under the preview"
	if desk.gallery_panel.copy_prompt_button.text != "Copy prompt":
		return "copy prompt missing"
	var copy_image := false
	for tool in desk.gallery_panel.viewer_tools.get_children():
		if tool is Button and (tool as Button).text == "Copy image":
			copy_image = true
	if not copy_image:
		return "copy image missing"
	desk.gallery_panel.loaded = true
	var shown_at: int = desk.gallery_panel._place_finished({
		"rel_path": "Amber/new.webp",
		"filename": "new.webp",
		"v": "9",
		"display_name": "new",
	}, true)
	if shown_at < 0:
		return "finished picture was not shown"
	if str(desk.gallery_panel._shown[shown_at].get("rel_path", "")) != "Amber/new.webp":
		return "finished picture path"
	var hidden_at: int = desk.gallery_panel._place_finished({
		"rel_path": "Amber/later.webp",
		"filename": "later.webp",
		"v": "3",
	}, false)
	if hidden_at != -1:
		return "off gallery showed the picture"
	if str(desk.gallery_panel._all[0].get("rel_path", "")) != "Amber/later.webp":
		return "off gallery did not store the picture"
	desk._pics_primed = false
	desk._seen_pics.clear()
	var before_pics: int = desk.gallery_panel._all.size()
	desk._note_pictures({"finished_images": [{"rel_path": "Amber/old.webp", "v": "1"}]})
	if desk.gallery_panel._all.size() != before_pics:
		return "first progress downloaded history"
	if not desk._pics_primed:
		return "progress did not prime"
	if not desk._seen_pics.has("Amber/old.webp|1"):
		return "progress did not remember the picture"
	var boards: Array = desk.lanes_of({"instances": [
		{"id": "a", "state": {"on": true, "slots": 3}}, {"id": "b", "state": {"on": false}}, {"id": "c"}]})
	if boards != ["a", "a#2", "a#3"]:
		return "boards %s" % str(boards)
	var made := "%d000000000" % int(Time.get_unix_time_from_system())
	if desk._note_pictures({"finished_images": [{"rel_path": "Bea/2020-01-01/old.webp", "v": "1600000000000000000"}, {"rel_path": "Bea/2030-01-01/now.webp", "v": made}]}, true) != 1:
		return "a board must name only the new picture"
	if str(desk.gallery_panel._shown[0].get("rel_path", "")) != "Bea/2030-01-01/now.webp" or str(desk.gallery_panel._shown[0].get("run_id", "")) != "Bea":
		return "the new picture is not first %s" % str(desk.gallery_panel._shown[0])
	var counted: int = desk.gallery_panel._all.size()
	desk.gallery_panel._place_finished(desk.gallery_panel._all[0].duplicate(), true)
	if desk.gallery_panel._all.size() != counted or desk.gallery_panel._pool_total != desk.gallery_panel._shown.size():
		return "the same picture was added twice"
	var gal_err: String = _exercise_gallery_merge(desk.gallery_panel)
	if gal_err != "":
		return gal_err
	if desk.gallery_panel.copy_detail_button.text != "Copy detailed prompt":
		return "copy detailed prompt missing"
	var area := Rect2(200, 80, 500, 600)
	if not desk.gallery_panel._outside(area, Vector2(10, 10)):
		return "outside click would stay open"
	if desk.gallery_panel._outside(area, Vector2(220, 100)):
		return "click on the preview would close it"
	for pane_id in ["keyring", "outposts", "grimoire", "scrying", "prompts", "spawning", "decrees"]:
		if not desk.settings_panel.pane_visible(pane_id):
			return "settings hidden %s" % pane_id
	if desk.settings_panel.pane_visible("people") or desk.settings_panel.pane_visible("storage"):
		return "owner settings shown before the account check"
	var memory_host := VBoxContainer.new()
	add_child(memory_host)
	var memory: OptionButton = desk.settings_panel._choice_row(memory_host, {"key": "krea2.memory", "label": "Krea 2 memory", "value": "low",
		"choices": [["low", "Low (default)"], ["full", "Full"]]})
	var memory_ok: bool = memory.item_count == 2 and memory.text == "Low (default)" and memory.get_item_metadata(1) == "full"
	memory_host.queue_free()
	if not memory_ok:
		return "krea 2 memory choice"
	desk._current = "gallery"
	desk.gallery_panel._show_busy("Loading the gallery…")
	if not desk._busy_bar.visible or not desk._busy_reasons.has("gallery"):
		return "gallery load bar stayed hidden"
	desk.gallery_panel._show_busy("")
	if desk._busy_reasons.has("gallery"):
		return "gallery load bar stayed up"
	desk._current = "conjure"
	if desk.gallery_panel._safe_filename("Amber/b c.webp") != "b_c.webp":
		return "download name %s" % desk.gallery_panel._safe_filename("Amber/b c.webp")
	if desk.gallery_panel._save_dialog == null or not desk.gallery_panel._save_dialog.use_native_dialog:
		return "save dialog is not the client dialog"
	if desk.gallery_panel._save_dialog.file_mode != FileDialog.FILE_MODE_SAVE_FILE:
		return "save dialog is not a save box"
	var kept := str(ForgeApi.section_pref("downloads", "folder", ""))
	var spot := OS.get_user_data_dir().path_join("last download")
	DirAccess.make_dir_recursive_absolute(spot)
	desk.gallery_panel._pending_bytes = "x".to_utf8_buffer()
	desk.gallery_panel._on_save_chosen(spot.path_join("a.png"))
	var on_disk := ConfigFile.new()
	on_disk.load(ForgeApi.CFG_PATH)
	ForgeApi.aim_save(desk.gallery_panel._save_dialog, "b.png")
	var aimed: bool = desk.gallery_panel._save_dialog.current_dir.simplify_path() == spot.simplify_path() and desk.gallery_panel._save_dialog.current_file == "b.png"
	DirAccess.remove_absolute(spot.path_join("a.png"))
	DirAccess.remove_absolute(spot)
	var fallback := ForgeApi.download_dir()
	ForgeApi.set_section_pref("downloads", "folder", kept)
	if str(on_disk.get_value("downloads", "folder", "")) != spot:
		return "last download folder is not kept after a restart"
	if not aimed:
		return "save window does not open in the last download folder"
	if fallback != OS.get_system_dir(OS.SYSTEM_DIR_DOWNLOADS):
		return "save window without a last folder: %s" % fallback
	var zip_headers := PackedStringArray(["Content-Disposition: attachment; filename=\"forge_selection.zip\""])
	if desk.gallery_panel._name_from_headers(zip_headers, "x.zip") != "forge_selection.zip":
		return "zip name"
	if not OS.get_user_data_dir().ends_with("Forge Desk"):
		return "user dir moved to %s" % OS.get_user_data_dir()
	if get_window().title != "The Forge":
		return "window title %s" % get_window().title
	if desk.gallery_panel._refresh_timer == null or desk.gallery_panel._refresh_timer.wait_time != 30.0:
		return "gallery refresh is not 30 seconds"
	desk.gallery_panel.start_auto_refresh()
	if desk.gallery_panel._refresh_timer.is_stopped():
		return "gallery refresh did not start"
	desk.gallery_panel.stop_auto_refresh()
	if not desk.gallery_panel._refresh_timer.is_stopped():
		return "gallery refresh stayed running"
	_show_splash("Starting…")
	if _splash == null or not _splash.visible or _splash_label.text != "Starting…":
		return "startup splash missing"
	if _section_box == null or _section_box.visible:
		return "section bars shown before the desk opens"
	for section_id in ["modules", "queue", "gallery", "jail"]:
		if not _section_bars.has(section_id):
			return "missing splash bar %s" % section_id
		var section_label: Label = _section_labels[section_id]
		if section_label.text != str(_SECTION_TEXT[section_id]):
			return "splash label %s" % section_label.text
	_show_section_loads()
	if not _section_box.visible or _splash_bar.visible:
		return "section bars stayed hidden"
	_activate_section("queue")
	if _section_active != "queue":
		return "splash stage"
	var modules_bar: ProgressBar = _section_bars["modules"]
	if modules_bar.value != 100.0:
		return "modules bar not finished"
	_hide_splash()
	if _splash.visible:
		return "startup splash stayed up"
	var paging_err := _exercise_paging(desk)
	if paging_err != "":
		return paging_err
	return _exercise_conjure(desk)


## Conjure parity: size list, model groups, LoRA types, LoRA tags, folders, buttons.
func _exercise_conjure(desk) -> String:
	var c = desk.conjure
	var huge := ""
	for i in 300:
		huge += "line %d of a very long text\n" % i
	var clipped: String = desk.clip_dialog_text(huge)
	if clipped.split("\n").size() > 13 or clipped.length() > 901:
		return "question window text is not capped (%d lines)" % clipped.split("\n").size()
	if c.preset.item_count != 12:
		return "size list has %d entries (want 11 + Custom)" % c.preset.item_count
	if c.lora_family.item_count != 5:
		return "LoRA type list has %d entries" % c.lora_family.item_count
	for label in ["Transmute", "⚖ Rebalance", "Download a template", "Download my model & LoRA list", "Queue a file", "File straight to jail"]:
		if not _has_button(c, label):
			return "conjure button missing: %s" % label
	c.width_spin.value = 768
	c.height_spin.value = 1344
	c._match_preset()
	if c.preset.get_item_text(c.preset.selected).find("9:16") < 0:
		return "size 768×1344 did not match its preset (%s)" % c.preset.get_item_text(c.preset.selected)
	# Model list: grouped by family with a heading per group.
	c.arch_by_name = {}
	c.friendly = {}
	var groups := {}
	for n in ["nova_xl.safetensors", "krea2_turbo.safetensors", "anima_v1.safetensors", "mystery.safetensors"]:
		groups[c._family_of(n)] = true
	if not (groups.has("illustrious") and groups.has("krea2") and groups.has("anima") and groups.has("other")):
		return "model families %s" % str(groups.keys())
	# A <lora:...> tag in the prompt is reported, and removing its chip removes it.
	c.prompt.text = "a knight, <lora:shiny_armor:0.8>, sunset"
	c._paint_lora_tag_hint()
	if not c.lora_tag_hint.visible or c.lora_tag_hint.text.find("shiny_armor") < 0:
		return "LoRA tag in the prompt was not reported"
	c.picked = [{"name": "shiny_armor", "weight": 0.8}]
	c._remove_lora(0)
	if c.prompt.text.find("<lora:") >= 0 or c.lora_tag_hint.visible:
		return "removing the chip left its tag: %s" % c.prompt.text
	# Character folder hint: case-insensitive match onto an existing folder.
	c._character_names = ["Tom", "Amber"]
	c.character_edit.text = "tom"
	c._paint_character_hint()
	if c.character_hint.text.find("/Tom/") < 0 or c.character_hint.text.find("joins it") < 0:
		return "character hint %s" % c.character_hint.text
	c.character_edit.text = ""
	c._paint_character_hint()
	if c.character_hint.text.find("no character folder") < 0:
		return "blank character hint %s" % c.character_hint.text
	# LoRA type is remembered per model.
	c.checkpoints.clear()
	c.checkpoints.add_item("m1")
	c.checkpoints.set_item_metadata(0, "m1.safetensors")
	c.checkpoints.select(0)
	ForgeApi.set_pref("lora_type_by_ckpt", JSON.stringify({"m1.safetensors": "anima"}))
	c._sync_lora_type()
	if str(c.lora_family.get_selected_metadata()) != "anima":
		return "saved LoRA type was not restored"
	ForgeApi.set_pref("lora_type_by_ckpt", "{}")
	c._sync_lora_type()
	if str(c.lora_family.get_selected_metadata()) != "auto":
		return "LoRA type did not fall back to Auto"
	c.prompt.text = ""
	return _exercise_queue(desk)


## Queue parity: progress board with timers, move box, cancelled list, done window.
func _exercise_queue(desk) -> String:
	var q = desk.queue_panel
	for label in ["Cancelled jobs…", "🛑 Cancel everything"]:
		if not _has_button(q, label):
			return "queue button missing: %s" % label
	if q.fmt_duration(59) != "59s" or q.fmt_duration(125) != "2m 05s" or q.fmt_duration(3725) != "1h 02m":
		return "duration format %s / %s / %s" % [q.fmt_duration(59), q.fmt_duration(125), q.fmt_duration(3725)]
	var now := Time.get_unix_time_from_system()
	q.on_session({"closed": false, "start": now - 125.0})
	q.on_progress({"status": "running", "now": now, "total_images": 10, "processed_images": 3, "completed_images": 3, "current_job_id": "j01", "current_index": 4, "current_started_at": now - 61.0, "phase": "sampling"})
	if q.progress_label.text.find("3 / 10") < 0 or q.progress_label.text.find("2m") < 0:
		return "overall timer %s" % q.progress_label.text
	if q.job_label.text.find("1m 01s") < 0 and q.job_label.text.find("1m 02s") < 0:
		return "current image timer %s" % q.job_label.text
	if q.job_meta.text.find("image #4") < 0 or q.status_label.text.find("Running") < 0:
		return "board text %s / %s" % [q.job_meta.text, q.status_label.text]
	q.on_progress({"status": "failed", "last_error": "out of memory"})
	if not q.fail_label.visible or q.fail_label.text.find("out of memory") < 0:
		return "failure banner hidden"
	q.on_session({})
	q._want_offset = 0
	q._sig = ""
	q.on_queue({"jobs": [{"id": "w1", "status": "queued", "label": "a", "place": 1}, {"id": "w2", "status": "queued", "label": "b", "place": 2}], "total": 2, "offset": 0, "limit": 100, "counts": {"queued": 2}, "meta": {}})
	q.list.jump_to(0)
	q.list.flush()
	var row: Node = q.list.area.get_child(0)
	if not _has_button(row, "⤒ Top"):
		return "waiting row has no Top button"
	var found_move := false
	for n in row.find_children("*", "LineEdit", true, false):
		if (n as LineEdit).placeholder_text == "move to #":
			found_move = true
	if not found_move:
		return "waiting row has no move box"
	q.show_session_done({"closed": true, "count": 4, "failed": 1, "elapsed": 600.0, "workers": [{"name": "main-pc", "count": 4}]})
	if q._done_win == null or not q._done_win.visible:
		return "queue complete window did not open"
	q._done_win.hide()
	return _exercise_img2img(desk)


## Img2Img: picks, "keep each picture's shape" sizes, and the start-picture body.
func _exercise_img2img(desk) -> String:
	var p = desk.img2img_panel
	for label in ["📤 Upload picture(s)", "🖼 Use Gallery picks", "🖼 Conjure", "🛑 Cancel these"]:
		if not _has_button(p, label):
			return "img2img button missing: %s" % label
	p.picks.clear()
	p.add_picks([{"path": "C:/out/a.png", "rel_path": "a.png", "display_name": "a"}, {"path": "C:/out/a.png"}, {"rel_path": "no-path.png"}])
	if p.picks.size() != 1:
		return "img2img picks %d (duplicates or rows without a path got in)" % p.picks.size()
	p.width_spin.value = 832
	p.height_spin.value = 1216
	p.keep_shape.button_pressed = true
	var wide: Array = p.size_for({"w": 1000, "h": 500})
	if wide != [1408, 704]:
		return "keep-shape size %s (want [1408, 704])" % str(wide)
	if p.size_for({}) != [832, 1216]:
		return "unknown shape should use Width x Height"
	p.keep_shape.button_pressed = false
	if p.size_for({"w": 1000, "h": 500}) != [832, 1216]:
		return "keep-shape off should use Width x Height"
	p.keep_shape.button_pressed = true
	p.picks.clear()
	p._render_picks()
	return _exercise_shared(desk)


## Shared: cards for both lists, Stop sharing on mine, the sidebar count.
func _exercise_shared(desk) -> String:
	var s = desk.shared_panel
	s._paint(s.inbox_grid, [{"id": "a", "name": "x.png", "url": "", "exists": true, "mine": false, "from": "tom", "created": 1764600000, "note": "hi", "can_copy": true}], "none")
	s._paint(s.sent_grid, [{"id": "b", "name": "y.mp4", "url": "", "exists": true, "mine": true, "to_names": ["tom", "ann"], "created": 1764600000}], "none")
	if not _has_button(s.inbox_grid, "Open") or _has_button(s.inbox_grid, "Stop sharing"):
		return "shared-with-me card buttons"
	if not _has_button(s.sent_grid, "Stop sharing"):
		return "my shared card has no Stop sharing"
	if _row_text(s.sent_grid).find("to tom, ann") < 0 or _row_text(s.inbox_grid).find("from tom") < 0:
		return "shared card text %s / %s" % [_row_text(s.inbox_grid), _row_text(s.sent_grid)]
	desk.set_nav_badge("shared", 3)
	if desk._buttons["shared"].text != "Shared (3)":
		return "shared badge %s" % desk._buttons["shared"].text
	desk.set_nav_badge("shared", 0)
	if desk._buttons["shared"].text != "Shared":
		return "shared badge did not clear"
	if not _has_button(desk.gallery_panel, "🤝 Share") or not _has_button(desk.gallery_panel, "🖼 To Img2Img"):
		return "gallery share / to-img2img buttons missing"
	return _exercise_repair(desk)


## Repair Bay: picks + source, detailers, the request bodies, temp results.
func _exercise_repair(desk) -> String:
	var r = desk.repair_panel
	for label in ["📤 Upload picture(s)", "🖼 Use Gallery picks", "✏️ Edit picks", "⚡ Rush edit", "🛑 Cancel edits", "Detect only", "Run detail → temp", "Dry-run detail", "Upscale", "Accept → detailed/", "Reject (delete temp)", "Re-run"]:
		if not _has_button(r, label):
			return "repair button missing: %s" % label
	if not _has_button(desk.gallery_panel, "🛠 To Repair Bay"):
		return "gallery to-repair button missing"
	r.picks.clear()
	r.run_edit.text = ""
	r.add_picks([{"path": "C:/out/2026-11-30/a.png", "rel_path": "2026-11-30/a.png", "display_name": "a", "run_id": "2026-11-30"}, {"path": "C:/out/2026-11-30/a.png"}, {"rel_path": "x.png"}])
	if r.picks.size() != 1 or r.source != 0 or r.run_edit.text != "2026-11-30":
		return "repair picks %d source %d run %s" % [r.picks.size(), r.source, r.run_edit.text]
	r.add_picks([{"path": "C:/up/b.png", "rel_path": "_imports/edit/b.png", "display_name": "b"}])
	if r.picks.size() != 2 or r.source != 1 or r.source_path() != "C:/up/b.png" or r.run_edit.text != "2026-11-30":
		return "repair second pick: source %d path %s run %s" % [r.source, r.source_path(), r.run_edit.text]
	r.set_source(0)
	if r.source_path() != "C:/out/2026-11-30/a.png":
		return "repair set_source"
	r.detectors = {"bbox": [{"name": "face_yolov8m.pt"}, {"name": "hand_yolov8s.pt"}], "segm": [{"name": "person_yolov8m-seg.pt"}]}
	r.kind1.select(0)
	r._fill_det(r.kind1, r.model1, "hand_yolov8s.pt")
	if r.current_detailers() != [{"kind": "bbox", "name": "hand_yolov8s.pt"}]:
		return "repair detailer 1 %s" % str(r.current_detailers())
	r.kind2.select(1)
	r._fill_det(r.kind2, r.model2, "person_yolov8m-seg.pt")
	r.det2_on.button_pressed = false
	if r.current_detailers().size() != 1:
		return "detailer 2 counted while off"
	r.det2_on.button_pressed = true
	if r.current_detailers().size() != 2 or r.current_detailers()[1] != {"kind": "segm", "name": "person_yolov8m-seg.pt"}:
		return "repair detailer 2 %s" % str(r.current_detailers())
	r.model1.select(0)
	if r.current_detailers() != [{"kind": "segm", "name": "person_yolov8m-seg.pt"}]:
		return "detailer 1 none should leave only detailer 2"
	r.det2_on.button_pressed = false
	if not r.current_detailers().is_empty():
		return "both off should be empty"
	r._fill_det(r.kind1, r.model1, "face_yolov8m.pt")
	r.rb_denoise.text = "0.4"
	r.rb_steps.text = "20"
	r.rb_cfg.text = ""
	r.rb_maxdet.text = "abc"
	r.rb_extra.text = "  green eyes "
	var body: Dictionary = r.detail_body("C:/x.png", "2026-11-30", true)
	if body["denoise"] != 0.4 or typeof(body["steps"]) != TYPE_INT or body["steps"] != 20 or body["cfg"] != null or body["max_detections"] != null:
		return "repair body numbers %s" % str(body)
	if body["extra_prompt"] != "green eyes" or body["negative"] != null or body["checkpoint"] != null or body["dry_run"] != true:
		return "repair body text %s" % str(body)
	if body["detailers"] != [{"kind": "bbox", "name": "face_yolov8m.pt"}] or body["run_id"] != "2026-11-30":
		return "repair body detailers %s" % str(body)
	r.instruction.text = "make it night"
	r.edit_seed.text = ""
	r.edit_steps.text = "8"
	r.edit_qty.value = 3
	var eb: Dictionary = r.edit_body(["C:/x.png"])
	if eb["seed"] != 0 or eb["steps"] != 8 or eb["qty"] != 3 or eb["cfg"] != null or eb["instruction"] != "make it night":
		return "edit body %s" % str(eb)
	r.apply_edit_defaults({"steps": 4, "cfg": 1.0, "denoise": 1.0, "unet_name": "q.gguf", "clip_name": "c", "ready": false, "missing": ["q.gguf"]})
	if not r.edit_btn.disabled or not r.edit_rush_btn.disabled or not r.edit_ready.visible:
		return "edit buttons stay on when the model is missing"
	r.apply_edit_defaults({"steps": 4, "ready": true})
	if r.edit_btn.disabled:
		return "edit buttons stay off when ready"
	r.paint_temps([{"temp_id": "t1", "path": "", "pretty": "one"}, {"temp_id": "t2", "path": "", "pretty": "two"}])
	if _live_children(r.temp_grid) != 2 or r.temp_id != "":
		return "temp grid %d / %s" % [_live_children(r.temp_grid), r.temp_id]
	r.pick_temp("t2")
	if r.temp_id != "t2":
		return "pick temp"
	r.paint_temps([{"temp_id": "t1", "path": "", "pretty": "one"}])
	if r.temp_id != "":
		return "a temp that is gone stayed picked"
	r._edit_job = "e1"
	r.show_edit_job({"id": "e1", "status": "done", "finished": 1, "result": {"results": [{"out": ""}, {"out": "C:/o/x.webp", "instruction": "make it night"}], "failed": 1}})
	if r._edit_job != "" or str(r.edit_status.text).find("Done: 1 picture(s) (1 failed)") < 0 or _live_children(r.edit_results) != 1:
		return "edit done %s / %d" % [r.edit_status.text, _live_children(r.edit_results)]
	r.picks.clear()
	r._render_picks()
	r.paint_temps([])
	r._paint_edit_results([])
	return _exercise_video(desk)


## LTX Anim + Text→Video + the shared video history.
func _exercise_video(desk) -> String:
	var l = desk.ltx_panel
	for label in ["📤 Upload stills", "🖼 Use Gallery picks", "📂 From path…", "➕ Add folder…", "Refresh prompt", "Generate from still meta", "🎞 Run animation", "🛑 Cancel"]:
		if not _has_button(l, label):
			return "ltx button missing: %s" % label
	if not _has_button(desk.gallery_panel, "🎞 To LTX Anim"):
		return "gallery to-ltx button missing"
	l.stills.clear()
	l.selected.clear()
	l.prompts.clear()
	var n: int = l.add_stills([{"path": "C:\\out\\a.png", "rel_path": "a.png", "display_name": "a"}, {"path": "C:\\out\\b.png"}, {"path": "C:\\out\\a.png"}, {"rel_path": "x"}])
	if n != 2 or l.stills.size() != 2 or l.selected.size() != 2:
		return "ltx add_stills %d / %d / %d" % [n, l.stills.size(), l.selected.size()]
	l.toggle_still("C:\\out\\a.png")
	if l.selected != ["C:\\out\\b.png"]:
		return "ltx toggle %s" % str(l.selected)
	l.toggle_still("C:\\out\\a.png")
	var got: int = l.apply_prompts([{"source": "C:/out/b.png", "vision_prompt": "she walks"}, {"source": "C:/out/zzz.png", "vision_prompt": "x"}, {"source": "C:/out/a.png", "error": "boom"}])
	if got != 1 or str(l.prompts.get("C:\\out\\b.png", "")) != "she walks" or l.motion.text != "she walks":
		return "ltx apply_prompts %d %s / %s" % [got, str(l.prompts), l.motion.text]
	l.length_opt.select(1)
	l.size_opt.select(2)
	l.fps_opt.select(1)
	l.nsfw.button_pressed = false
	l.run_id.text = ""
	var rb: Dictionary = l.run_body()
	if rb["seconds"] != 8 or rb["size"] != "576x384" or rb["smooth"] != true or rb["nsfw"] != false or rb["run_id"] != null:
		return "ltx run body %s" % str(rb)
	if rb["vision_prompts"] != {"C:\\out\\b.png": "she walks"} or rb["paths"].size() != 2:
		return "ltx run prompts %s" % str(rb["vision_prompts"])
	l.motion.text = "edited by hand"
	var vb: Dictionary = l.vision_body(true)
	if str(vb["previous_prompts"].get("C:\\out\\b.png", "")) != "edited by hand" or vb["refresh"] != true:
		return "ltx vision body %s" % str(vb)
	if l.stack_text({"model": {"name": "m.gguf"}, "vae": {"name": "v"}}).find("UNET GGUF: m.gguf") < 0:
		return "ltx stack text"
	l.show_progress({"active": true, "kind": "i2v", "label": "clip", "overall_pct": 42.0, "elapsed": 65, "segments": [{"label": "Sampling", "state": "active"}]})
	if not l.prog_bar.visible or l.prog_label.text.find("Sampling") < 0 or l.prog_label.text.find("1:05") < 0 or l.cancel_btn.disabled:
		return "ltx progress %s" % l.prog_label.text
	l.show_progress({"active": false})
	if l.prog_bar.visible or not l.cancel_btn.disabled:
		return "ltx progress did not clear"
	l.show_result({"status": "done", "result": {"run_id": "r1", "ok": 1, "fail": 1, "results": [{"pretty": "a", "out": "C:/o/a.mp4"}, {"source": "b", "error": "oom"}]}})
	if _live_children(l.outputs) != 1 or l.log_box.text.find("FAIL b: oom") < 0:
		return "ltx result %d / %s" % [_live_children(l.outputs), l.log_box.text]
	l.stills.clear()
	l.selected.clear()
	l._render_stills()
	l._after_selection()
	var t = desk.t2v_panel
	if not _has_button(t, "📝 Generate video") or not _has_button(t, "Transmute"):
		return "t2v buttons missing"
	t.prompt.text = "a car"
	t.seed_edit.text = ""
	t.size_opt.select(1)
	t.seconds.value = 7
	var tb: Dictionary = t.body()
	if tb["seed"] != null or tb["size"] != "576x384" or tb["seconds"] != 7 or tb["prompt"] != "a car":
		return "t2v body %s" % str(tb)
	t.seed_edit.text = "42"
	if t.body()["seed"] != 42:
		return "t2v seed"
	t.show_state({"running": true, "phase": "generating", "elapsed": 12}, {"active": true, "kind": "t2v", "overall_pct": 30.0, "elapsed": 12})
	if t.go_btn.text != "📝 Queue another video" or not t.prog_bar.visible or t.cancel_btn.disabled:
		return "t2v running state %s" % t.go_btn.text
	t.show_state({"running": false, "result": {"src": "/api/ltx/history/file?pid=1", "render_s": 90}}, {})
	if not _has_button(t.result_row, "▶ Play") or t.go_btn.text != "📝 Generate video":
		return "t2v result row"
	var h = l.history
	h.paint([{"prompt_id": "p1", "file": "a.mp4", "src": "/x", "size": "384x576", "fps": 30.0, "frames": 145.0, "render_s": 65.0, "prompt": "she walks"}, {"prompt_id": "p2", "file": "b.mp4", "src": null}])
	if _live_children(h.rows_box) != 2 or h.count_label.text != "2 videos":
		return "history rows %d %s" % [_live_children(h.rows_box), h.count_label.text]
	if h.meta_text({"size": "384x576", "fps": 30.0, "frames": 145.0, "render_s": 65.0}) != "384x576 · 30fps · 145f · ⏱1:05":
		return "history meta %s" % h.meta_text({"size": "384x576", "fps": 30.0, "frames": 145.0, "render_s": 65.0})
	h.paint([])
	return _exercise_more(desk)


## Vision, Storyboard, Monster Lab, Character, The Mountain.
func _exercise_more(desk) -> String:
	var v = desk.vision_panel
	if not _has_button(v, "👁 Generate prompt from image") or not _has_button(v, "📋 Paste"):
		return "vision buttons missing"
	var big := Image.create(2000, 1000, false, Image.FORMAT_RGB8)
	big.fill(Color(0.5, 0.2, 0.1))
	if not v.set_image(big, "big") or v.preview.texture.get_width() != 1536 or v.image_bytes.is_empty():
		return "vision shrink %s" % str(v.preview.texture.get_size() if v.preview.texture else "none")
	var vb: Dictionary = v.body()
	if vb["mime"] != "image/jpeg" or str(vb["image_base64"]).length() < 100 or vb["style"] == "":
		return "vision body"
	v.clear_image()
	var sb = desk.storyboard_panel
	sb._build_prompts(3, ["a", "b"])
	if sb.scene_prompts() != ["a", "b", ""]:
		return "storyboard prompts %s" % str(sb.scene_prompts())
	sb.apply_written({"plot": "the plot", "prompts": ["x", "y"]})
	if int(sb.scenes_spin.value) != 2 or sb.scene_prompts() != ["x", "y"] or not sb.rewrite_btn.visible:
		return "storyboard written %s" % str(sb.scene_prompts())
	if sb.write_body(true)["previous_plot"] != "the plot":
		return "storyboard rewrite body"
	sb.image_path = ""
	var stb: Dictionary = sb.start_body()
	if stb["hold"] != false or stb["face_redraw"] != false or stb["image_path"] != null or stb["prompts"] != ["x", "y"]:
		return "storyboard start body %s" % str(stb)
	sb.show_live({"id": "s1", "status": "running", "scene": 2.0, "step": "rendering", "done_count": 1.0, "still": null, "movie": null, "scenes": [{"n": 1.0, "done": true, "clip": "st/c1.mp4"}, {"n": 2.0, "done": false, "clip": null}]})
	if not sb.live_card.get_parent().visible or _live_children(sb.live_rows) != 2 or not _has_button(sb.live_rows, "▶ Play"):
		return "storyboard live %d" % _live_children(sb.live_rows)
	if _row_text(sb.live_rows).find("rendering…") < 0:
		return "storyboard live step %s" % _row_text(sb.live_rows)
	sb.paint_stories([{"id": "s1", "status": "done", "movie": "m.mp4"}, {"id": "s2", "status": "running", "prompts": [1, 2], "scene": 1.0, "step": "x"}])
	if not _has_button(sb.stories_box, "🛑 Cancel") or not _has_button(sb.stories_box, "🗑 Delete") or not _has_button(sb.stories_box, "▶ Movie"):
		return "storyboard stories buttons"
	sb.live_id = ""
	var g = desk.grow_panel
	g.videos.clear()
	g.picked.clear()
	g.add_video({"prompt_id": "p1", "file": "a.mp4", "src": "/x"})
	g.add_video({"prompt_id": "p1", "file": "a.mp4", "src": "/x"})
	if g.videos.size() != 1 or g.grow_items() != [{"prompt_id": "p1", "label": "a.mp4"}]:
		return "grow items %s" % str(g.grow_items())
	g.add_pictures([{"path": "C:/o/a.png", "run_id": "r1"}, {"path": "C:/o/a.png"}])
	if g.pictures.size() != 1 or str(g.pictures[0]["run_id"]) != "r1":
		return "grow pictures %s" % str(g.pictures)
	g.mix_picks.clear()
	var six: Array = []
	for i in 6:
		six.append({"path": "C:/o/m%d.png" % i})
	g.add_mix(six)
	if g.mix_picks.size() != 5:
		return "mix picks %d" % g.mix_picks.size()
	g.paint_queue({"jobs": [{"id": "a", "status": "done", "label": "A", "kind": "grow", "out": "x.mp4"}, {"id": "b", "status": "queued", "label": "B"}, {"id": "c", "status": "running", "label": "C"}], "queued": 1, "busy": true})
	if _row_text(g.queue_box.get_child(0)).find("C") < 0 or _row_text(g.queue_box.get_child(2)).find("A") < 0:
		return "lab queue order %s" % _row_text(g.queue_box)
	var cancels := 0
	for row in g.queue_box.get_children():
		if _has_button(row, "✖ Cancel"):
			cancels += 1
	if cancels != 2:
		return "lab queue cancels %d" % cancels
	g.videos.clear()
	g.picked.clear()
	g.pictures.clear()
	g.mix_picks.clear()
	desk._show("conjure")
	var sn = desk.snake_panel
	sn.paint_jobs([{"id": "j01", "positive": "p1", "negative": "n1", "mutable": {"action": "run"}, "positive_stitched": "S"}, {"id": "j02", "positive_stitched": "p2", "stitch_error": "x"}])
	var cj: Array = sn.collect_jobs()
	if cj.size() != 2 or cj[0]["positive"] != "p1" or cj[1]["positive"] != "p2" or cj[0].has("positive_stitched") or cj[1].has("stitch_error"):
		return "snake collect %s" % str(cj)
	sn.multi_gen.button_pressed = true
	sn.images_spin.value = 16
	sn.jobs_spin.value = 3
	var rb: Dictionary = sn.run_body()
	if rb["hold"] != false or rb["face_redraw"] != false or rb["images_per_job"] != 10 or rb["jobs_per_round"] != 3:
		return "snake run body %s" % str(rb)
	sn.multi_gen.button_pressed = false
	sn.images_spin.value = 4
	sn.jobs_spin.value = 10
	sn._guidance = {"rating": "sfw", "selected_categories": ["places"], "selected_subcategories": {"places": ["beach"]}}
	sn.rating.select(1)
	var gb: Dictionary = sn.guidance_body()
	if gb["rating"] != "nsfw" or gb["selected_categories"] != ["places"] or not gb.has("default_outfit_pct"):
		return "snake guidance %s" % str(gb)
	sn.rounds.value = 3
	if _live_children(sn.round_tabs) != 4 or sn.tx_btn.text != "⚗ Transmute all 3 rounds":
		return "snake rounds %d %s" % [_live_children(sn.round_tabs), sn.tx_btn.text]
	sn.rounds.value = 1
	sn.paint_jobs([])
	return _exercise_parity(desk)


## A list answer and a folder answer, as the workers build them.
func _exercise_gallery_merge(gp) -> String:
	var state: Dictionary = gp._state()
	var row := func(rel: String, who: String): return {"rel_path": rel, "v": 5, "run_id": rel.get_slice("/", 0), "meta": {"character_name": who}}
	var body := JSON.stringify({"boxes": [{"id": "x"}], "items": [row.call("A/2026-01-02/a.webp", "Ann"), row.call("B/2026-01-01/b.webp", "Bob")]}).to_utf8_buffer()
	var got: Dictionary = gp._build(body, "", state, 0)
	if int(got.n) != 2 or got.same or got.shown.size() != 2 or got.boxes.size() != 1 or got.facets.character != ["Ann", "Bob"]:
		return "gallery list build %s" % str(got.get("facets"))
	if not gp._build(body, "", state, int(got.sig)).same:
		return "the same gallery list was built again"
	if int(gp._build("{}".to_utf8_buffer(), "", state, 0).n) != 0 or int(gp._build(PackedByteArray(), "", state, 0).n) != 0:
		return "an empty gallery answer"
	var light := {"rel_path": "B/2026-01-03/c.webp", "v": "5.0", "run_id": "B"}
	gp.Filter.index_one(light)
	var folder := JSON.stringify({"items": [row.call("B/2026-01-03/c.webp", "Cid"), row.call("B/2026-01-01/b.webp", "Bob"), row.call("Z/other.webp", "Zed")]}).to_utf8_buffer()
	var both: Dictionary = gp._merge([light] + got.all, [folder], ["B"], state)
	if both.shown.size() != 3 or str(both.shown[0].rel_path) != "B/2026-01-03/c.webp" or both.facets.character != ["Ann", "Bob", "Cid"]:
		return "gallery folder merge %d %s" % [both.shown.size(), str(both.facets.character)]
	# A long drop-down list is built when it is opened, and keeps what was picked.
	var many: Array = []
	for i in 500:
		many.append("run %03d" % i)
	var was_sig = gp._run.get_meta("sig", "")
	gp._fill(gp._run, many, "run 007", "All runs")
	if gp._run.item_count != 2 or gp._chosen(gp._run, "") != "run 007":
		return "long list closed: %d rows, %s" % [gp._run.item_count, gp._chosen(gp._run, "")]
	gp._fill_on_open(gp._run)
	if gp._run.item_count != 501 or gp._chosen(gp._run, "") != "run 007":
		return "long list open: %d rows, %s" % [gp._run.item_count, gp._chosen(gp._run, "")]
	gp._fill(gp._run, ["A", "B"], "", "All runs")
	if gp._run.item_count != 3 or gp._chosen(gp._run, "x") != "":
		return "short list: %d rows" % gp._run.item_count
	gp._run.set_meta("sig", was_sig)
	return ""


## Gallery extras + Settings ▸ The Engine Room.
func _exercise_parity(desk) -> String:
	var gp = desk.gallery_panel
	for label in ["Select all", "⬆ Upload…", "Fix file types", "🎭 Move to character…", "👁 To Vision", "🐉 To Monster Lab", "🎬 To Storyboard"]:
		if not _has_button(gp, label):
			return "gallery button missing: %s" % label
	if gp.play_button == null:
		return "gallery viewer has no Play button"
	var dir := "user://selftest_up"
	DirAccess.make_dir_recursive_absolute(dir)
	for n in ["a.png", "b.png"]:
		var f := FileAccess.open(dir + "/" + n, FileAccess.WRITE)
		f.store_string("x")
		f.close()
	var groups: Dictionary = gp.upload_groups(PackedStringArray([ProjectSettings.globalize_path(dir + "/a.png"), ProjectSettings.globalize_path(dir + "/b.png")]))
	var today := Time.get_date_string_from_system()
	if groups.size() != 1 or not groups.has(today) or (groups[today] as Array).size() != 2:
		return "upload groups %s (today %s)" % [str(groups.keys()), today]
	for n in ["a.png", "b.png"]:
		DirAccess.remove_absolute(dir + "/" + n)
	DirAccess.remove_absolute(dir)
	var room = preload("res://scripts/vault_engine.gd").new()
	add_child(room)
	room.paint_keys([{"id": "k1", "name": "phone", "hint": "fk_ab…", "revoked": false}, {"id": "k2", "name": "old", "hint": "fk_cd…", "revoked": true}])
	var revokes := 0
	for row in room.keys_box.get_children():
		if not row.is_queued_for_deletion() and _has_button(row, "Revoke"):
			revokes += 1
	if revokes != 1:
		room.queue_free()
		return "engine room revoke buttons %d" % revokes
	var pft: String = room.preflight_text({"ready": false, "profile": "anima", "messages": ["missing vae"], "ok_assets": [{"display_name": "CLIP", "comfy_name": "c.safetensors"}]})
	if pft.find("⚠ Not ready") < 0 or pft.find("· missing vae") < 0 or pft.find("✓ CLIP: c.safetensors") < 0:
		room.queue_free()
		return "preflight text %s" % pft
	var ut: String = room.update_status_text({"ok": true, "local": "1234567abc", "remote": "89abcdef00", "up_to_date": false, "behind_by": 3})
	if ut.find("3 changes") < 0 or ut.find("1234567") < 0 or room.update_status_text({"ok": true, "up_to_date": true, "local": "abcdef1"}).find("newest") < 0:
		room.queue_free()
		return "update status text %s" % ut
	var rt: String = room.resources_text({"vram_total_gb": 32.0, "cpu_pct": 12.5, "name": "main-pc", "nested": {}})
	if rt.find("vram total gb: 32") < 0 or rt.find("cpu pct: 12.5") < 0 or rt.find("nested") >= 0:
		room.queue_free()
		return "resources text %s" % rt
	room.queue_free()
	if not desk.settings_panel._rail.has("engines"):
		return "settings has no Engine Room pane"
	return _exercise_last(desk)


## The last parity bits: prompt pickers, recipe → Conjure, job j01, go big, webp.
func _exercise_last(desk) -> String:
	for page in [desk.ltx_panel, desk.t2v_panel, desk.storyboard_panel, desk.snake_panel]:
		if page.style_picker == null or page.style_picker.get_parent() == null:
			return "prompt picker missing on %s" % page.name
	var pk = desk.snake_panel.style_picker
	pk.fill({"active": "b", "presets": [{"id": "a", "name": "Plain"}, {"id": "b", "name": "Spicy"}]})
	if pk.picker.item_count != 2 or pk.picker.get_item_text(pk.picker.selected) != "Spicy":
		return "prompt picker fill %d" % pk.picker.item_count
	if desk.ltx_panel.style_picker.kind != "vision" or desk.snake_panel.style_picker.kind != "still":
		return "prompt picker kinds"
	var sn = desk.snake_panel
	sn.fill_profiles([{"id": "illustrious", "label": "Illustrious", "available": true}, {"id": "krea2", "label": "Krea 2", "available": false}])
	if sn.family_opt.item_count != 3 or not sn.family_opt.is_item_disabled(2):
		return "snake profiles %d" % sn.family_opt.item_count
	sn.family_opt.select(1)
	if sn.profile() != "illustrious" or sn.run_body()["image_profile"] != "illustrious":
		return "snake forced profile %s" % sn.profile()
	sn.family_opt.select(0)
	var c = desk.conjure
	var keep_prompt: String = c.prompt.text
	var keep_neg: String = c.negative.text
	var keep_seed: String = c.seed_edit.text
	var keep_picked: Array = c.picked.duplicate(true)
	var keep_w: float = c.width_spin.value
	var keep_h: float = c.height_spin.value
	c.load_recipe({"positive": "a cat <lora:fur:0.6>  on a roof", "negative": "blurry", "seed": 42.0, "width": 1024.0, "height": 1024.0, "loras": [{"name": "fur.safetensors", "weight": 0.6}]})
	var recipe_ok: bool = c.prompt.text == "a cat on a roof" and c.negative.text == "blurry" and c.seed_edit.text == "42" and int(c.width_spin.value) == 1024 and c.picked.size() == 1 and str(c.picked[0]["name"]) == "fur.safetensors"
	var got := "%s | %s | %s | %d" % [c.prompt.text, c.negative.text, c.seed_edit.text, c.picked.size()]
	c.prompt.text = keep_prompt
	c.negative.text = keep_neg
	c.seed_edit.text = keep_seed
	c.picked = keep_picked
	c._render_chips()
	c.width_spin.value = keep_w
	c.height_spin.value = keep_h
	c._save_form()
	if not recipe_ok:
		return "load_recipe %s" % got
	if not _has_button(desk.gallery_panel, "✨ To Conjure") or not _has_button(desk.vision_panel, "🐍 Send to job j01"):
		return "to-conjure / job j01 buttons missing"
	var l = desk.ltx_panel
	l.show_result({"id": "v9", "status": "done", "result": {"results": [{"pretty": "a", "out": "C:/o/a.mp4"}]}})
	if not l.gobig_row.visible or l._gobig_id != "v9":
		return "go big row"
	l.show_result({"id": "v10", "status": "done", "result": {"results": [{"source": "b", "error": "oom"}]}})
	if l.gobig_row.visible:
		return "go big offered for a failed clip"
	l.paint_outputs([])
	var merged: Array = l.history.merge_webp([{"prompt_id": "p", "finished_ts": 10.0}], [{"path": "w.webp", "webp": true, "finished_ts": 20.0}])
	if merged.size() != 2 or str(merged[0].get("path", "")) != "w.webp":
		return "merge webp %s" % str(merged)
	l.history.paint([{"path": "w.webp", "file": "w.webp", "webp": true, "src": "/x"}])
	if _has_button(l.history.rows_box, "Remove"):
		return "webp row offers Remove (history-only action)"
	l.history.paint([])
	if desk.grow_panel.show_webp == null:
		return "monster lab show webp"
	if not _has_button(desk.conjure, "⚡ Rush a file"):
		return "rush a file button missing"
	if desk.conjure.import_send_order(4, true) != [3, 2, 1, 0] or desk.conjure.import_send_order(3, false) != [0, 1, 2]:
		return "import send order"
	return ""


## Queue paging, the per-page loading box, and instant sidebar clicks.
func _exercise_paging(desk) -> String:
	var big := {"jobs": [], "meta": {"paused": false}}
	big["jobs"].append({"id": "run", "status": "running", "kind": "img", "label": "now"})
	for i in 250:
		big["jobs"].append({"id": "w%d" % i, "status": "queued", "kind": "img", "label": "wait %d" % i})
	for i in 3:
		big["jobs"].append({"id": "jl%d" % i, "status": "jailed", "kind": "img", "label": "jail %d" % i})
	var cut: Dictionary = desk.cut_page(big, PackedStringArray(["running", "queued", "error"]), 100, 100)
	if int(cut.get("total", 0)) != 251:
		return "cut total %s" % str(cut.get("total"))
	var cut_rows: Array = cut.get("jobs", [])
	if cut_rows.size() != 100:
		return "cut rows %d" % cut_rows.size()
	if str(cut_rows[0].get("id")) != "w99" or int(cut_rows[0].get("place", 0)) != 100:
		return "cut first row %s" % str(cut_rows[0])
	if int(cut["counts"].get("jailed", 0)) != 3:
		return "cut jail count"
	var qp = desk.queue_panel
	qp._want_offset = 0
	qp._sig = ""
	desk._apply_queue_lists(big)
	qp.list.jump_to(0)
	qp.list.flush()
	desk.jail_panel.list.flush()
	var shown := _live_children(qp.list.area)
	if shown < 5 or shown > 80:
		return "queue list built %d rows (only the rows on screen)" % shown
	if qp.list.of_label.text != "of 251":
		return "list total %s" % qp.list.of_label.text
	if str(qp.summary.text).find("250 waiting") < 0 or str(qp.summary.text).find("3 in jail") < 0:
		return "big summary %s" % qp.summary.text
	if _live_children(desk.jail_panel.list.area) != 3:
		return "jail rows %d" % _live_children(desk.jail_panel.list.area)
	# A window that starts at row 100: row 100 is w99, place #100.
	qp.on_queue(cut)
	qp.list.jump_to(100)
	qp.list.flush()
	if _row_text(qp.list.area.get_child(0)).find("w99") < 0 or _row_text(qp.list.area.get_child(0)).find("#100") < 0:
		return "row 100 is %s" % _row_text(qp.list.area.get_child(0))
	# The line got shorter than where you were: the list goes to its new end
	# and asks for the rows there.
	var shrunk := {"jobs": [], "total": 50, "offset": 200, "limit": 100, "counts": {"queued": 50}, "meta": {}}
	qp.on_queue(shrunk)
	qp.list.flush()
	if qp.list.first > maxi(0, 50 - qp.list._full_rows()):
		return "list did not follow the shorter line (first row %d)" % qp.list.first
	if qp.page_offset() != 0:
		return "list did not ask for the rows of the shorter line (%d)" % qp.page_offset()
	# Loading box: only over the page that is loading, never over the sidebar.
	if desk._loading_box.get_parent() != desk.conjure.get_parent():
		return "loading box is not in the page area"
	desk._current = "queue"
	desk.set_page_loading("queue", true, "Loading the queue…")
	desk._page_loading["queue"]["since"] = Time.get_ticks_msec() - 1000
	desk._paint_loading()
	if not desk._loading_box.visible or desk._loading_text.text != "Loading the queue…":
		return "loading box hidden"
	desk._current = "conjure"
	desk._paint_loading()
	if desk._loading_box.visible:
		return "loading box covers another page"
	desk._current = "queue"
	desk._paint_loading()
	if not desk._loading_box.visible:
		return "loading box gone when the page came back"
	desk.set_page_loading("queue", false)
	if desk._loading_box.visible:
		return "loading box stayed up"
	# A sidebar click swaps the page at once; loading waits for the next frame.
	for tab in ["jail", "gallery", "settings", "queue", "conjure"]:
		var t0 := Time.get_ticks_usec()
		desk._show(tab)
		var spent := Time.get_ticks_usec() - t0
		if not desk._pages[tab].visible or desk.current_tab() != tab:
			return "tab %s did not open at once" % tab
		if spent > 50000:
			return "tab %s click took %d ms" % [tab, spent / 1000]
	return ""


## Things that need frames to pass: the big-answer parse on a worker thread.
func _exercise_async() -> String:
	var rows: Array = []
	for i in 3000:
		rows.append({"id": "w%d" % i, "status": "queued", "label": "a long label to make the answer big %d" % i})
	var body := JSON.stringify({"jobs": rows}).to_utf8_buffer()
	if body.size() < ForgeApi.BIG_BODY:
		return "test body too small (%d)" % body.size()
	var decoded: Array = await ForgeApi._decode(body)
	if typeof(decoded[1]) != TYPE_DICTIONARY or (decoded[1]["jobs"] as Array).size() != 3000:
		return "big answer did not parse on the worker thread"
	var small: Array = await ForgeApi._decode("{\"a\": 1}".to_utf8_buffer())
	if typeof(small[1]) != TYPE_DICTIONARY or int(small[1]["a"]) != 1:
		return "small answer did not parse"
	return ""


## "Update The Forge and try again": run the update script hidden, wait for it,
## show how it went, then run the start script again. The loading screen keeps
## waiting as before.
func _update_and_retry() -> void:
	const LocalForge = preload("res://scripts/local_forge.gd")
	_splash_update.disabled = true
	_update_note = "Updating The Forge from GitHub…"
	var pid := LocalForge.run_update()
	if pid < 0:
		_update_note = "The update could not start. Run the install command once."
		_splash_update.disabled = false
		return
	while is_inside_tree() and OS.is_process_running(pid):
		await get_tree().create_timer(1.0).timeout
	if not is_inside_tree():
		return
	var tail := LocalForge.log_tail(3, ["update.log"])
	_update_note = "Update finished. Starting The Forge again…" + ("\n" + tail if tail != "" else "")
	var script := LocalForge.start_script()
	if script != "":
		LocalForge.start(script)
	_splash_update.disabled = false


## Queue + Jail as ONE long list (vlist.gd): 24,000 rows, only the ones on
## screen are built; jumping outside the fetched window asks for a new one.
func _exercise_vlist(desk) -> String:
	desk._open_page("queue")
	for _i in 3:
		await get_tree().process_frame
	var q = desk.queue_panel
	var jobs: Array = []
	for i in 200:
		jobs.append({"id": "vj%d" % (12000 + i), "status": "queued", "kind": "quickgen", "label": "row %d" % (12000 + i), "images": 1, "place": 12001 + i})
	q.on_queue({"jobs": jobs, "total": 24000, "offset": 12000, "limit": 200, "counts": {"queued": 24000}, "meta": {}})
	q.list.jump_to(12010)
	q.list.flush()
	var built: int = q.list._rows.size()
	if built < 1 or built > 80 or built > q.list.visible_count():
		return "vlist built %d rows for %d on screen" % [built, q.list.visible_count()]
	if q.list.first != 12010:
		return "vlist first row %d" % q.list.first
	var top: Control = q.list._rows[0]
	var found := false
	for n in top.find_children("*", "Label", true, false):
		if (n as Label).text == "vj12010":
			found = true
	if not found:
		return "vlist top row is not vj12010: %s | win %d+%d" % [_row_text(top), q._win_offset, q._win_rows.size()]
	if q.list.of_label.text != "of 24,000" or q.list.row_box.text != "12011":
		return "vlist nav says %s / %s" % [q.list.row_box.text, q.list.of_label.text]
	var wheel := InputEventMouseButton.new()
	wheel.button_index = MOUSE_BUTTON_WHEEL_DOWN
	wheel.pressed = true
	wheel.factor = 1.0
	q.list._area_input(wheel)
	q.list.flush()
	if q.list.first != 12013:
		return "vlist wheel moved to %d" % q.list.first
	q.list.jump_to(99999)
	q.list.flush()
	if q.list.first + q.list._full_rows() != 24000:
		return "vlist end shows from %d" % q.list.first
	if q.page_offset() < 23000:
		return "vlist did not ask for the end rows (%d)" % q.page_offset()
	var loading := false
	for n in (q.list._rows[0] as Control).find_children("*", "Label", true, false):
		if (n as Label).text.contains("loading"):
			loading = true
	if not loading:
		return "vlist rows outside the window are not marked loading"
	# the answer for the end window arrives: real rows
	var end_jobs: Array = []
	for i in 200:
		end_jobs.append({"id": "vj%d" % (23800 + i), "status": "queued", "kind": "quickgen", "label": "end %d" % i, "images": 1, "place": 23801 + i})
	q.on_queue({"jobs": end_jobs, "total": 24000, "offset": 23800, "limit": 200, "counts": {"queued": 24000}, "meta": {}})
	q.list.flush()
	var last_row: Control = q.list._rows[q.list._rows.size() - 1]
	var last_ok := false
	for n in last_row.find_children("*", "Label", true, false):
		if (n as Label).text == "vj23999":
			last_ok = true
	if not last_ok:
		return "vlist last row is not vj23999"
	# Jail: empty list shows its empty line
	desk._open_page("jail")
	desk.jail_panel.on_queue({"jobs": [], "total": 0, "offset": 0, "limit": 200, "counts": {}, "meta": {}})
	desk.jail_panel.list.flush()
	var empty_ok := false
	for n in desk.jail_panel.list.area.get_children():
		if n is Label and (n as Label).text == "Nothing in jail.":
			empty_ok = true
	if not empty_ok:
		return "jail empty line missing"
	print("VLIST_OK rows built: %d (list %d px high) for 24,000 jobs" % [built, int(q.list.area.size.y)])
	return ""


## The box from last time is not used while it is off; a box picked by hand stays.
func _boxes_self_test(conj) -> String:
	var was = ForgeApi.pref("instance", "")
	var list := func(paid_on: bool) -> Dictionary:
		return {"instances": [{"id": "box2", "name": "box2", "state": {"on": false}}, {"id": "local", "name": "PC", "state": {"on": true}},
			{"id": "civitai", "name": "CivitAI", "paid": true, "state": {"on": paid_on}}]}
	var err := ""
	conj._fill_boxes({})
	ForgeApi.set_pref("instance", "civitai")
	conj._fill_boxes(list.call(false))
	if conj._body_from_page("x", false).get("instance") != "local":
		err = "a switched-off box is picked again"
	elif conj.boxes.get_item_text(2) != "CivitAI · off" or conj.boxes.get_item_text(1) != "PC":
		err = "box names %s / %s" % [conj.boxes.get_item_text(1), conj.boxes.get_item_text(2)]
	conj._filling = true
	conj.boxes.select(2)
	conj._fill_boxes(list.call(false))
	if err == "" and conj._instance_id() != "civitai":
		err = "a box picked by hand did not stay"
	conj._fill_boxes({})
	conj._fill_boxes(list.call(true))
	if err == "" and conj._instance_id() != "civitai":
		err = "the box from last time is lost"
	conj._fill_boxes({})
	ForgeApi.set_pref("instance", was)
	return err
