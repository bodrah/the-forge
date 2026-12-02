extends Control

const Art = preload("res://scripts/forge_art.gd")
const LocalForge = preload("res://scripts/local_forge.gd")

signal logged_in

var _setup := false
var _autostart_tried := false
var _user: LineEdit
var _password: LineEdit
var _url: LineEdit
var _remember: CheckBox
var _submit: Button
var _message: Label
var _load_bar: ProgressBar
var _waiting := false


func _ready() -> void:
	var bg := ColorRect.new()
	bg.color = Art.BG
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(bg)
	add_child(Art.hero_band(0.7))
	var dim := ColorRect.new()
	dim.color = Color(0.043, 0.027, 0.078, 0.28)
	dim.set_anchors_preset(Control.PRESET_FULL_RECT)
	dim.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(dim)
	# The card scrolls when the screen is too short for it (big text size),
	# so the Enter button is always reachable.
	var scroll := ScrollContainer.new()
	scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	add_child(scroll)
	var center := CenterContainer.new()
	center.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	center.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.add_child(center)
	var card := PanelContainer.new()
	card.custom_minimum_size = Vector2(480, 0)
	center.add_child(card)
	var pad := MarginContainer.new()
	pad.add_theme_constant_override("margin_left", 26)
	pad.add_theme_constant_override("margin_right", 26)
	pad.add_theme_constant_override("margin_top", 18)
	pad.add_theme_constant_override("margin_bottom", 20)
	card.add_child(pad)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 10)
	pad.add_child(box)
	# First thing on the screen: people who see poorly can make it all bigger.
	box.add_child(preload("res://scripts/ui_display.gd").size_row())
	var mascot := Art.mascot(Vector2(210, 168))
	box.add_child(mascot)
	# Short screen: the mascot steps aside, the form gets the room.
	resized.connect(func() -> void: mascot.visible = size.y <= 0.0 or size.y >= 760.0)
	var title := Art.heading("THE FORGE", 26)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	box.add_child(title)
	var sub := Label.new()
	sub.text = "Sign in to your Forge server"
	sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	sub.add_theme_color_override("font_color", Art.MUTED)
	box.add_child(sub)
	box.add_child(Art.acid_rule())
	_url = _field(box, "Server", ForgeApi.base_url)
	_user = _field(box, "Username", "")
	_password = _field(box, "Password", "")
	_password.secret = true
	_password.text_submitted.connect(func(_t): _submit_login())
	_remember = CheckBox.new()
	_remember.text = "Remember this login on this computer"
	_remember.button_pressed = ForgeApi.remember
	box.add_child(_remember)
	_submit = Button.new()
	_submit.text = "Enter"
	_submit.pressed.connect(_submit_login)
	box.add_child(_submit)
	_load_bar = ProgressBar.new()
	_load_bar.min_value = 0
	_load_bar.max_value = 100
	_load_bar.value = 0
	_load_bar.show_percentage = false
	_load_bar.custom_minimum_size = Vector2(0, 14)
	_load_bar.visible = false
	box.add_child(_load_bar)
	_message = Label.new()
	_message.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_message.add_theme_color_override("font_color", Art.DANGER)
	box.add_child(_message)
	_check_status()


func _process(delta: float) -> void:
	if _waiting:
		_load_bar.value = fmod(_load_bar.value + delta * 50.0, 100.0)


func _set_waiting(on: bool, text: String) -> void:
	_waiting = on
	_load_bar.visible = on
	if on:
		_message.text = text
		_message.add_theme_color_override("font_color", Art.SKULL)
	elif text == "":
		_message.text = ""


func _field(parent: Node, label_text: String, value: String) -> LineEdit:
	var label := Label.new()
	label.text = label_text
	parent.add_child(label)
	var edit := LineEdit.new()
	edit.text = value
	edit.custom_minimum_size = Vector2(0, 36)
	parent.add_child(edit)
	return edit


func _check_status() -> void:
	_set_waiting(true, "Checking the server…")
	var res: Dictionary = await ForgeApi.request("GET", "/api/auth/status")
	if not is_inside_tree():
		return
	if res.ok and bool(res.json.get("authenticated", false)):
		logged_in.emit()
		return
	_set_waiting(false, "")
	if res.ok and not bool(res.json.get("has_credentials", true)):
		_setup = true
		_submit.text = "Create the first login"
		_message.add_theme_color_override("font_color", Art.SKULL)
		_message.text = "The Forge has no login yet. The first one you enter becomes the owner."
	elif not res.ok:
		if await _autostart(str(res.error)):
			return
		_message.add_theme_color_override("font_color", Art.DANGER)
		_message.text = _explain(str(res.error))


## The app is only a remote control: say what to do when no server answers.
static func _explain(err: String) -> String:
	if err.begins_with("Could not reach"):
		return err + "\nThe Forge server is not running. Start it with the \"The Forge\" icon on the desktop, wait a minute, then click Enter again."
	return err


## No server answers, and the address is this PC: start the installed Forge
## (ComfyUI + server) and wait for it - as long as it takes.
## Returns true when it took over (the screen then shows the result).
func _autostart(err: String) -> bool:
	if _autostart_tried or not err.begins_with("Could not reach"):
		return false
	if OS.get_environment("FORGE_DESK_SELFTEST") != "":
		return false
	if not LocalForge.is_local(ForgeApi.base_url):
		return false
	# Started already at app launch (main.gd)? Then only wait for it.
	if not LocalForge.started():
		var script := LocalForge.start_script()
		if script == "":
			return false
		if LocalForge.start(script) < 0:
			return false
		LocalForge.started_msec = Time.get_ticks_msec()
	_autostart_tried = true
	_submit.disabled = true
	# On this PC "connection refused" only means "not started yet": never give up,
	# keep waiting. After a minute, show the end of its error log.
	var t0 := Time.get_ticks_msec()
	while is_inside_tree():
		var secs := int((Time.get_ticks_msec() - t0) / 1000.0)
		var text := "The Forge is starting (ComfyUI and the server). The first start can take a few minutes… (%d s)" % secs
		if secs >= 60:
			var tail := LocalForge.log_tail()
			if tail != "":
				text += "\n\nLast lines of server\\data\\forge.err.log:\n" + tail
		_set_waiting(true, text)
		await get_tree().create_timer(2.0).timeout
		if not is_inside_tree():
			return true
		# The address was changed to another PC: stop waiting for this one.
		if not LocalForge.is_local(ForgeApi.normalize_url(_url.text)):
			break
		var res: Dictionary = await ForgeApi.request("GET", "/api/auth/status", null, false, 6.0)
		if not is_inside_tree():
			return true
		if res.ok:
			_submit.disabled = false
			_check_status()
			return true
	_submit.disabled = false
	_set_waiting(false, "")
	return true


func _submit_login() -> void:
	var username := _user.text.strip_edges()
	var password := _password.text
	if username == "" or password == "":
		_message.text = "Username and password are both required."
		return
	_submit.disabled = true
	_set_waiting(true, "Checking…")
	ForgeApi.base_url = ForgeApi.normalize_url(_url.text)
	ForgeApi.remember = _remember.button_pressed
	ForgeApi.save_settings()
	var path := "/api/auth/setup" if _setup else "/api/auth/login"
	var res: Dictionary = await ForgeApi.request("POST", path, {
		"username": username,
		"password": password,
		"remember": _remember.button_pressed,
	})
	if not is_inside_tree():
		return
	_submit.disabled = false
	if res.ok and ForgeApi.has_session():
		logged_in.emit()
		return
	if not res.ok and await _autostart(str(res.error)):
		return
	_set_waiting(false, "")
	_message.add_theme_color_override("font_color", Art.DANGER)
	if res.ok:
		_message.text = "The server accepted that, but it did not set a session cookie."
		return
	_message.text = _explain(str(res.error))
