extends Control
## 📝 Text→Video (same as the web tab): a clip from words alone, no still.
## Same LTX model and settings as LTX Anim. Finished clips land in History.

const Art = preload("res://scripts/forge_art.gd")
const VideoHistory = preload("res://scripts/video_history.gd")
const PromptPicker = preload("res://scripts/prompt_picker.gd")
const SECTION := "t2v"
const SIZES := [["384x576", "384×576 (portrait)"], ["576x384", "576×384 (landscape)"], ["512x320", "512×320 (wide)"]]

var desk: Control
var style_picker: HBoxContainer
var _before := ""
var _filling := false
var _poll_busy := false
var _last_src := ""

var prompt: TextEdit
var transmute_btn: Button
var undo_btn: Button
var size_opt: OptionButton
var seconds: SpinBox
var seed_edit: LineEdit
var smooth: CheckBox
var nsfw: CheckButton
var go_btn: Button
var cancel_btn: Button
var status: Label
var prog_bar: ProgressBar
var result_row: HBoxContainer
var history: VBoxContainer
var _timer: Timer


func _ready() -> void:
	var scroll := ScrollContainer.new()
	scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	add_child(scroll)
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

	var intro := Label.new()
	intro.text = "Make a clip from words alone, with no start picture. It uses the same LTX model and settings as LTX Anim. Finished clips land in History below."
	intro.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	intro.add_theme_color_override("font_color", Art.MUTED)
	style_picker = PromptPicker.new("vision")
	form.add_child(style_picker)
	form.add_child(intro)
	prompt = TextEdit.new()
	prompt.placeholder_text = "e.g. a red vintage sports car speeding down a coastal highway at sunset, cinematic tracking shot…"
	prompt.custom_minimum_size = Vector2(0, 120)
	prompt.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	prompt.text_changed.connect(_save)
	form.add_child(prompt)
	var trow := HBoxContainer.new()
	trow.add_theme_constant_override("separation", 8)
	form.add_child(trow)
	transmute_btn = _button("Transmute", _transmute, "Qwen rewrites the prompt with the Forge's own video prompt rules. Undo puts it back.")
	trow.add_child(transmute_btn)
	undo_btn = _button("⟲ Undo", _undo, "Put the prompt back the way it was.")
	undo_btn.visible = false
	trow.add_child(undo_btn)

	var opts := HFlowContainer.new()
	opts.add_theme_constant_override("h_separation", 12)
	opts.add_theme_constant_override("v_separation", 6)
	form.add_child(opts)
	size_opt = OptionButton.new()
	for s in SIZES:
		size_opt.add_item(s[1])
	size_opt.item_selected.connect(func(_i): _save())
	_labeled(opts, "Size", size_opt)
	seconds = SpinBox.new()
	seconds.min_value = 1
	seconds.max_value = 10
	seconds.value = 6
	seconds.value_changed.connect(func(_v): _save())
	_labeled(opts, "Seconds", seconds)
	seed_edit = LineEdit.new()
	seed_edit.placeholder_text = "random"
	seed_edit.custom_minimum_size = Vector2(120, 0)
	_labeled(opts, "Seed", seed_edit)
	smooth = CheckBox.new()
	smooth.text = "Smooth (2× fps)"
	smooth.toggled.connect(func(_on): _save())
	_labeled(opts, " ", smooth)
	nsfw = CheckButton.new()
	nsfw.text = "NSFW model"
	nsfw.button_pressed = true
	nsfw.tooltip_text = "Off = SFW distilled base (cfg 1). On = NSFW dragonleap (cfg 3). Changing side costs about 90 s of model load on the next video."
	nsfw.toggled.connect(func(_on): _save())
	_labeled(opts, " ", nsfw)
	var act := HBoxContainer.new()
	act.add_theme_constant_override("separation", 8)
	form.add_child(act)
	go_btn = _button("📝 Generate video", _go)
	go_btn.theme_type_variation = "PrimaryButton"
	act.add_child(go_btn)
	cancel_btn = _button("🛑 Cancel", _cancel, "Stop the video that is rendering now.")
	cancel_btn.theme_type_variation = "DangerButton"
	cancel_btn.disabled = true
	act.add_child(cancel_btn)
	status = Label.new()
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	act.add_child(status)
	prog_bar = ProgressBar.new()
	prog_bar.custom_minimum_size = Vector2(0, 12)
	prog_bar.show_percentage = false
	prog_bar.visible = false
	form.add_child(prog_bar)
	result_row = HBoxContainer.new()
	result_row.add_theme_constant_override("separation", 8)
	form.add_child(result_row)
	history = VideoHistory.new()
	form.add_child(history)
	_timer = Timer.new()
	_timer.wait_time = 2.0
	_timer.timeout.connect(_poll)
	add_child(_timer)
	_timer.start()
	_restore()


func setup(owner: Control) -> void:
	desk = owner
	history.desk = owner


func opened() -> void:
	style_picker.refresh()
	history.reload()


func _button(text: String, cb: Callable, tip := "") -> Button:
	var b := Button.new()
	b.text = text
	b.tooltip_text = tip
	b.pressed.connect(cb)
	return b


func _labeled(parent: Node, caption: String, control: Control) -> void:
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 2)
	var label := Label.new()
	label.text = caption
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Art.MUTED)
	col.add_child(label)
	col.add_child(control)
	parent.add_child(col)


func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "fields", {
		"prompt": prompt.text, "size": size_opt.selected, "seconds": seconds.value,
		"smooth": smooth.button_pressed, "nsfw": nsfw.button_pressed,
	})


func _restore() -> void:
	_filling = true
	var f = ForgeApi.section_pref(SECTION, "fields", {})
	if typeof(f) == TYPE_DICTIONARY:
		prompt.text = str(f.get("prompt", ""))
		size_opt.select(clampi(int(f.get("size", 0)), 0, SIZES.size() - 1))
		seconds.value = float(f.get("seconds", 6))
		smooth.button_pressed = bool(f.get("smooth", false))
		nsfw.button_pressed = bool(f.get("nsfw", true))
	_filling = false


func _transmute() -> void:
	var text := prompt.text.strip_edges()
	if text == "":
		ForgeApi.notify("Write something to transmute first.", true)
		return
	transmute_btn.disabled = true
	transmute_btn.text = "Transmuting…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/transmute/prompt", {"prompt": text, "kind": "video"}, false, 300.0)
	if not is_inside_tree():
		return
	transmute_btn.disabled = false
	transmute_btn.text = "Transmute"
	if not res.ok:
		ForgeApi.notify("Transmute failed: %s" % res.error, true)
		return
	var out := str(res.json.get("prompt", "")).strip_edges()
	if out == "":
		ForgeApi.notify("Qwen returned nothing.", true)
		return
	_before = prompt.text
	prompt.text = out
	undo_btn.visible = true
	_save()
	ForgeApi.notify("Transmuted by %s" % str(res.json.get("model", "Qwen")), false)


func _undo() -> void:
	prompt.text = _before
	undo_btn.visible = false
	_save()


func body() -> Dictionary:
	var s := seed_edit.text.strip_edges()
	return {
		"prompt": prompt.text.strip_edges(),
		"size": SIZES[clampi(size_opt.selected, 0, SIZES.size() - 1)][0],
		"seconds": int(seconds.value),
		"seed": null if s == "" or s == "-1" or not s.is_valid_int() else int(s),
		"smooth": smooth.button_pressed,
		"nsfw": nsfw.button_pressed,
	}


func _go() -> void:
	if prompt.text.strip_edges() == "":
		ForgeApi.notify("Enter a prompt.", true)
		return
	if desk and desk.has_method("hermes_gate"):
		await desk.hermes_gate()
	go_btn.disabled = true
	go_btn.text = "Queuing…"
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/t2v", body())
	if not is_inside_tree():
		return
	go_btn.disabled = false
	go_btn.text = "📝 Generate video"
	if not res.ok:
		ForgeApi.notify("Text-to-video failed to queue: %s" % res.error, true)
		return
	var ahead := int(res.json.get("position", 0))
	status.text = "seed %s · %s · %ss%s" % [str(res.json.get("seed", "")), str(res.json.get("size", "")), str(res.json.get("seconds", "")), (" · queued (%d ahead)" % ahead) if ahead > 0 else ""]
	ForgeApi.notify("Video queued", false)
	if desk:
		desk.request_refresh()


func _cancel() -> void:
	if desk and not await desk.confirm_cancel("🛑 Cancel the video?", "Stop the video that is rendering now. Your waiting line stays."):
		return
	cancel_btn.disabled = true
	var res: Dictionary = await ForgeApi.request("POST", "/api/ltx/cancel", {})
	ForgeApi.notify("Cancelling…" if res.ok else "Cancel failed: %s" % res.error, not res.ok)


func _poll() -> void:
	if _poll_busy or not is_visible_in_tree() or not ForgeApi.has_session():
		return
	_poll_busy = true
	var st: Dictionary = await ForgeApi.request("GET", "/api/ltx/t2v/status", null, false, 10.0)
	var pr: Dictionary = await ForgeApi.request("GET", "/api/ltx/progress", null, false, 10.0)
	_poll_busy = false
	if not is_inside_tree():
		return
	show_state(st.json if st.ok else {}, pr.json if pr.ok else {})


func show_state(st: Dictionary, p: Dictionary) -> void:
	var running := bool(st.get("running", false))
	var active := bool(p.get("active", false)) and str(p.get("kind", "")) == "t2v"
	cancel_btn.disabled = not running
	prog_bar.visible = active
	if active:
		prog_bar.value = float(p.get("overall_pct", 0.0))
	if running:
		var el := int(p.get("elapsed", st.get("elapsed", 0))) if active else int(st.get("elapsed", 0))
		var phase := str(st.get("phase", "Working"))
		status.text = "%s · %d%% · %d:%02d" % [(phase.left(1).to_upper() + phase.substr(1)) if phase != "" else "Working", int(p.get("overall_pct", 0.0)) if active else 0, el / 60, el % 60]
		go_btn.text = "📝 Queue another video"
		return
	go_btn.text = "📝 Generate video"
	var r = st.get("result")
	if typeof(r) == TYPE_DICTIONARY and str(r.get("src", "")) != "" and str(r["src"]) != _last_src:
		_last_src = str(r["src"])
		_show_result(r)
		history.reload(true)
	elif st.get("error"):
		status.text = "Failed: %s" % str(st["error"])


func _show_result(r: Dictionary) -> void:
	for child in result_row.get_children():
		result_row.remove_child(child)
		child.queue_free()
	var l := Label.new()
	l.text = "Done — %ss" % str(r.get("render_s", "?"))
	result_row.add_child(l)
	var src := str(r.get("src", ""))
	result_row.add_child(_button("▶ Play", func(): desk.play_video(src, "t2v_%s.mp4" % str(src.hash()))))


## Optional features: Transmute needs the AI writer.
func apply_features() -> void:
	var w := preload("res://scripts/feature_gate.gd").on("writer")
	if transmute_btn:
		transmute_btn.visible = w
	if undo_btn and not w:
		undo_btn.visible = false
