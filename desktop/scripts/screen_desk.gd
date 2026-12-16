extends Control

signal logged_out

const ConjurePanel = preload("res://scripts/panel_conjure.gd")
const QueuePanel = preload("res://scripts/panel_queue.gd")
const JailPanel = preload("res://scripts/panel_jail.gd")
const GalleryPanel = preload("res://scripts/panel_gallery.gd")
const SettingsPanel = preload("res://scripts/panel_settings.gd")
const Img2ImgPanel = preload("res://scripts/panel_img2img.gd")
const SharedPanel = preload("res://scripts/panel_shared.gd")
const RepairPanel = preload("res://scripts/panel_repair.gd")
const LtxPanel = preload("res://scripts/panel_ltx.gd")
const T2vPanel = preload("res://scripts/panel_t2v.gd")
const VisionPanel = preload("res://scripts/panel_vision.gd")
const StoryboardPanel = preload("res://scripts/panel_storyboard.gd")
const GrowPanel = preload("res://scripts/panel_grow.gd")
const SnakePanel = preload("res://scripts/panel_snake.gd")
const PushStream = preload("res://scripts/push_stream.gd")
const Art = preload("res://scripts/forge_art.gd")

const PAGE_COPY := {
	"conjure": ["QUICK CONJURE", "One prompt, one job on The Forge queue."],
	"img2img": ["IMG2IMG", "Start from a picture: your prompt reshapes it."],
	"shared": ["SHARED", "Pictures people sent you, and the ones you sent."],
	"snake": ["THE MOUNTAIN", "A locked master prompt → Qwen writes the scenes → jobs × images."],
	"storyboard": ["STORYBOARD", "A short plot in, one movie out."],
	"vision": ["VISION", "A picture in, a generation prompt out."],
	"grow": ["MONSTER LAB", "Grow videos and pictures, or mix pictures into one."],
	"ltx": ["LTX ANIM", "Still → LTX 2.3 → video. Qwen writes the motion."],
	"t2v": ["TEXT → VIDEO", "A clip from words alone, no start picture."],
	"repair": ["REPAIR BAY", "Fix a still: edit it with words, repair faces and parts, or make it bigger."],
	"queue": ["QUEUE", "What The Forge is running and what is waiting."],
	"jail": ["JAIL", "Jobs held back until you release them."],
	"gallery": ["GALLERY", "Pictures saved on this computer. Double-click opens one."],
	"settings": ["THE VAULT", "Keys, boxes, models, prompts, and decrees."],
}

var conjure: Control
var img2img_panel: Control
var shared_panel: Control
var repair_panel: Control
var ltx_panel: Control
var t2v_panel: Control
var vision_panel: Control
var storyboard_panel: Control
var grow_panel: Control
var snake_panel: Control
var queue_panel: Control
var _nav_labels: Dictionary = {}
var jail_panel: Control
var gallery_panel: Control
var settings_panel: Control

var _buttons: Dictionary = {}
var _pages: Dictionary = {}
# Big text size on a short screen: the pictures step aside (see _fit_short).
var _nav_mascot: Control
var _gear_row: Control
var _header: Control
var _header_badge: Control
var _current := "conjure"
var _notice: Label
var _notice_until := 0
var _busy_bar: ProgressBar
var _busy_reasons: Dictionary = {}
var _host_label: Label
var _queue_label: Label
var _page_title: Label
var _page_sub: Label
var _timer: Timer
var _busy := false
var _again := false
var _health_tick := 0
var _primed := false
var _queue_loaded := false
var _jail_loaded := false
var _count_busy := false
var _jailed_known := -1
var _seen_done: Dictionary = {}
# Queue / Jail lists. A new server sends one page (/api/video/queue/page). An
# old one only has the whole list (~5 MB at 18,000 jobs, many seconds), so the
# app fetches that at most once a minute and cuts pages from its copy.
const PAGE_SIZE := 200
const FULL_EVERY_MS := 60000
const PROBE_EVERY_MS := 600000
const LOADING_DELAY_MS := 300
var _paged := 0  # 1 = server has the page route, -1 = it does not, 0 = not known yet
var _paged_probe_at := -PROBE_EVERY_MS
var _full: Dictionary = {}
var _full_at := -FULL_EVERY_MS
var _list_busy := false
var _list_again := false
var _list_force := false
var _list_tick := 0
var _cut_key := {}
var _sess_tick := 0
var _sess_busy := false
var _sess_seen := -1
# Push: the Forge says when the queue or the gallery changed (push_stream.gd).
var _push: Node
var _push_queue_wait := false
var _push_pic_wait := false
var _push_pic_again := false
var _lanes: Array = []                 # the progress boards of the boxes that are on
var _lanes_at := -LANES_MS
var _found_at := -LANES_MS             # when a board last named a new picture
var _gallery_stale := false
var _job_route := 0  # 1 = server has /api/video/queue/job/<id>, -1 = it does not
var _job_full_busy := false
# Loading box: one per page, shown only over that page, never over the sidebar.
var _page_loading: Dictionary = {}
var _loading_box: Control
var _loading_text: Label
var _loading_bar: ProgressBar
var _seen_pics: Dictionary = {}
var _born := Time.get_unix_time_from_system() - 120.0     # the clocks of two PCs differ a little
var _pics_primed := false
var _confirm: ConfirmationDialog
var _confirm_ok := false
var _confirm_done := false
var _text_win: Window
var _text_body: TextEdit
var _slide: Window
var _slide_text: Label
var _slide_slider: HSlider
var _slide_ok: Button
var _slide_done := false
var _slide_yes := false
var _ask: Window
var _ask_edit: LineEdit
var _ask_done := false
var _ask_value := ""
var ask_cancelled := false  # the last ask() was closed with Cancel (not a blank OK)


func _ready() -> void:
	var ground := ColorRect.new()
	ground.color = Art.BG
	ground.set_anchors_preset(Control.PRESET_FULL_RECT)
	ground.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(ground)
	var root := HBoxContainer.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_theme_constant_override("separation", 0)
	add_child(root)

	var nav := PanelContainer.new()
	nav.custom_minimum_size = Vector2(248, 0)
	root.add_child(nav)
	var pad := MarginContainer.new()
	pad.add_theme_constant_override("margin_left", 14)
	pad.add_theme_constant_override("margin_right", 14)
	pad.add_theme_constant_override("margin_top", 12)
	pad.add_theme_constant_override("margin_bottom", 12)
	pad.size_flags_vertical = Control.SIZE_EXPAND_FILL
	nav.add_child(pad)
	var nav_box := VBoxContainer.new()
	nav_box.add_theme_constant_override("separation", 8)
	pad.add_child(nav_box)

	_nav_mascot = Art.mascot(Vector2(196, 150))
	nav_box.add_child(_nav_mascot)
	var title := Art.heading("THE FORGE", 15, 2)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	nav_box.add_child(title)
	var desk_name := Label.new()
	desk_name.text = "DESKTOP"
	desk_name.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	desk_name.add_theme_color_override("font_color", Art.MUTED)
	nav_box.add_child(desk_name)
	nav_box.add_child(Art.acid_rule())
	# The tab list scrolls, so every tab stays reachable on a short window.
	var nav_scroll := ScrollContainer.new()
	nav_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	nav_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	nav_box.add_child(nav_scroll)
	var nav_list := VBoxContainer.new()
	nav_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	nav_list.add_theme_constant_override("separation", 6)
	nav_scroll.add_child(nav_list)
	# Same order as the web's tab bar (top to bottom here, left to right there).
	_add_nav(nav_list, "snake", "The Mountain")
	_add_nav(nav_list, "storyboard", "Storyboard")
	_add_nav(nav_list, "img2img", "Img2Img")
	_add_nav(nav_list, "conjure", "Conjure")
	_add_nav(nav_list, "queue", "Queue")
	_add_nav(nav_list, "gallery", "Gallery")
	_add_nav(nav_list, "shared", "Shared")
	_add_nav(nav_list, "jail", "Jail")
	_add_nav(nav_list, "grow", "Monster Lab")
	_add_nav(nav_list, "vision", "Vision")
	_add_nav(nav_list, "repair", "Repair Bay")
	_add_nav(nav_list, "ltx", "LTX Anim")
	_add_nav(nav_list, "t2v", "Text→Video")
	_add_nav(nav_list, "settings", "Settings")
	_gear_row = CenterContainer.new()
	_gear_row.add_child(Art.badge(Art.GEAR, 92))
	nav_box.add_child(_gear_row)
	_host_label = Label.new()
	_host_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_host_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_host_label.add_theme_color_override("font_color", Art.MUTED)
	_host_label.text = ForgeApi.base_url
	nav_box.add_child(_host_label)
	_queue_label = Label.new()
	_queue_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_queue_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_queue_label.text = ""
	nav_box.add_child(_queue_label)
	var logout := Button.new()
	logout.text = "Log out"
	logout.pressed.connect(_logout)
	nav_box.add_child(logout)

	var content := Control.new()
	content.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	content.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root.add_child(content)
	var column := VBoxContainer.new()
	column.set_anchors_preset(Control.PRESET_FULL_RECT)
	column.add_theme_constant_override("separation", 0)
	content.add_child(column)

	var header := Control.new()
	_header = header
	header.custom_minimum_size = Vector2(0, 176)
	header.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.clip_contents = true
	column.add_child(header)
	var hero := Art.hero_band(0.82, 0.24)
	header.add_child(hero)
	# Site header paints him on the right, at most 46rem wide, so a short
	# band still includes the face. A full-width cover only shows the chest.
	var place_hero := func() -> void:
		var width := header.size.x
		if width < 2.0:
			return
		var cap := minf(width * 0.62, 736.0)
		hero.offset_left = maxf(0.0, width - cap)
		hero.offset_right = 0.0
	header.resized.connect(place_hero)
	place_hero.call()
	resized.connect(_fit_short)
	var header_pad := MarginContainer.new()
	header_pad.set_anchors_preset(Control.PRESET_FULL_RECT)
	header_pad.add_theme_constant_override("margin_left", 20)
	header_pad.add_theme_constant_override("margin_right", 18)
	header_pad.add_theme_constant_override("margin_top", 16)
	header_pad.add_theme_constant_override("margin_bottom", 14)
	header_pad.mouse_filter = Control.MOUSE_FILTER_IGNORE
	header.add_child(header_pad)
	var header_row := HBoxContainer.new()
	header_row.add_theme_constant_override("separation", 14)
	header_row.alignment = BoxContainer.ALIGNMENT_CENTER
	header_pad.add_child(header_row)
	_header_badge = Art.badge(Art.SIGIL, 96)
	header_row.add_child(_header_badge)
	var titles := VBoxContainer.new()
	titles.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	titles.alignment = BoxContainer.ALIGNMENT_CENTER
	header_row.add_child(titles)
	_page_title = Art.heading("QUICK CONJURE", 28)
	titles.add_child(_page_title)
	_page_sub = Label.new()
	_page_sub.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_page_sub.add_theme_color_override("font_color", Art.BONE)
	titles.add_child(_page_sub)
	var rule := Art.acid_rule()
	rule.set_anchors_preset(Control.PRESET_BOTTOM_WIDE)
	rule.offset_top = -2
	header.add_child(rule)

	var body := PanelContainer.new()
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	column.add_child(body)
	var inner := MarginContainer.new()
	inner.add_theme_constant_override("margin_left", 14)
	inner.add_theme_constant_override("margin_right", 14)
	inner.add_theme_constant_override("margin_top", 10)
	inner.add_theme_constant_override("margin_bottom", 10)
	body.add_child(inner)
	var stack := VBoxContainer.new()
	stack.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	stack.size_flags_vertical = Control.SIZE_EXPAND_FILL
	stack.add_theme_constant_override("separation", 6)
	inner.add_child(stack)
	_notice = Label.new()
	_notice.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_notice.custom_minimum_size = Vector2(0, 22)
	stack.add_child(_notice)
	_busy_bar = ProgressBar.new()
	_busy_bar.min_value = 0
	_busy_bar.max_value = 100
	_busy_bar.value = 0
	_busy_bar.show_percentage = false
	_busy_bar.custom_minimum_size = Vector2(0, 10)
	_busy_bar.visible = false
	stack.add_child(_busy_bar)
	var host := Control.new()
	host.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	host.size_flags_vertical = Control.SIZE_EXPAND_FILL
	stack.add_child(host)

	conjure = ConjurePanel.new()
	img2img_panel = Img2ImgPanel.new()
	shared_panel = SharedPanel.new()
	repair_panel = RepairPanel.new()
	ltx_panel = LtxPanel.new()
	t2v_panel = T2vPanel.new()
	vision_panel = VisionPanel.new()
	storyboard_panel = StoryboardPanel.new()
	grow_panel = GrowPanel.new()
	snake_panel = SnakePanel.new()
	queue_panel = QueuePanel.new()
	jail_panel = JailPanel.new()
	gallery_panel = GalleryPanel.new()
	settings_panel = SettingsPanel.new()
	for page in [conjure, snake_panel, storyboard_panel, img2img_panel, repair_panel, vision_panel, ltx_panel, t2v_panel, grow_panel, shared_panel, queue_panel, jail_panel, gallery_panel, settings_panel]:
		page.set_anchors_preset(Control.PRESET_FULL_RECT)
		host.add_child(page)
	_loading_box = _make_loading_box()
	host.add_child(_loading_box)
	_pages = {
		"conjure": conjure,
		"img2img": img2img_panel,
		"shared": shared_panel,
		"repair": repair_panel,
		"ltx": ltx_panel,
		"t2v": t2v_panel,
		"vision": vision_panel,
		"storyboard": storyboard_panel,
		"grow": grow_panel,
		"snake": snake_panel,
		"queue": queue_panel,
		"jail": jail_panel,
		"gallery": gallery_panel,
		"settings": settings_panel,
	}
	conjure.setup(self)
	img2img_panel.setup(self)
	shared_panel.setup(self)
	repair_panel.setup(self)
	ltx_panel.setup(self)
	t2v_panel.setup(self)
	vision_panel.setup(self)
	storyboard_panel.setup(self)
	grow_panel.setup(self)
	snake_panel.setup(self)
	queue_panel.setup(self)
	jail_panel.setup(self)
	gallery_panel.setup(self)
	settings_panel.setup(self)
	# Buttons beside labelled fields keep their normal height (all pages).
	preload("res://scripts/ui_kit.gd").tidy(host)
	_show("conjure")
	# Optional features: hide what is not installed (asked again every minute).
	call_deferred("refresh_features")
	var feature_timer := Timer.new()
	feature_timer.wait_time = 60.0
	feature_timer.autostart = true
	feature_timer.timeout.connect(refresh_features)
	add_child(feature_timer)

	_confirm = ConfirmationDialog.new()
	_confirm.ok_button_text = "Continue"
	_confirm.cancel_button_text = "Back"
	add_child(_confirm)
	_text_win = Window.new()
	_text_win.title = "Prompt"
	_text_win.size = Vector2i(760, 520)
	_text_win.close_requested.connect(_text_win.hide)
	_text_body = TextEdit.new()
	_text_body.editable = false
	_text_body.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	_text_body.set_anchors_preset(Control.PRESET_FULL_RECT)
	_text_win.add_child(_text_body)
	_text_win.visible = false
	add_child(_text_win)

	ForgeApi.notice.connect(_on_notice)
	ForgeApi.link_changed.connect(_on_link)
	if not ForgeApi.online:
		_on_link.call_deferred(false)
	_timer = Timer.new()
	_timer.wait_time = 2.0
	_timer.timeout.connect(_poll)
	_timer.timeout.connect(_poll_counts)
	_timer.timeout.connect(_tick_list)
	_timer.timeout.connect(_tick_session)
	add_child(_timer)
	_push = PushStream.new()
	_push.queue_changed.connect(_on_push_queue)
	_push.picture_saved.connect(_on_push_picture)
	add_child(_push)
	_timer.start()
	_poll()
	# "Your Anima model needs these files": a look every 30 seconds.
	var req_timer := Timer.new()
	req_timer.wait_time = 30.0
	req_timer.timeout.connect(func(): preload("res://scripts/requirements_offer.gd").poll(self))
	add_child(req_timer)
	req_timer.start()
	_poll_counts()


func _process(delta: float) -> void:
	if _busy_bar.visible:
		_busy_bar.value = fmod(_busy_bar.value + delta * 50.0, 100.0)
	elif _notice_until > 0 and Time.get_ticks_msec() > _notice_until:
		_notice.text = ""
		_notice_until = 0
	_paint_loading()
	if _loading_box and _loading_box.visible:
		_loading_bar.value = fmod(_loading_bar.value + delta * 60.0, 100.0)


func _make_loading_box() -> Control:
	var cover := ColorRect.new()
	cover.color = Color(Art.BG.r, Art.BG.g, Art.BG.b, 0.72)
	cover.set_anchors_preset(Control.PRESET_FULL_RECT)
	cover.mouse_filter = Control.MOUSE_FILTER_STOP
	cover.visible = false
	var center := CenterContainer.new()
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	cover.add_child(center)
	var card := PanelContainer.new()
	card.custom_minimum_size = Vector2(360, 0)
	center.add_child(card)
	var pad := MarginContainer.new()
	for side in ["left", "right", "top", "bottom"]:
		pad.add_theme_constant_override("margin_" + side, 18)
	card.add_child(pad)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", 10)
	pad.add_child(col)
	_loading_text = Label.new()
	_loading_text.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_loading_text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_loading_text.add_theme_color_override("font_color", Art.VIOLET)
	col.add_child(_loading_text)
	_loading_bar = ProgressBar.new()
	_loading_bar.show_percentage = false
	_loading_bar.custom_minimum_size = Vector2(0, 10)
	col.add_child(_loading_bar)
	return cover


## Show (or clear) the loading box for one page. It shows only while that page
## is open, after a short delay so quick answers do not flash it.
func set_page_loading(page: String, on: bool, text := "Loading…") -> void:
	if on:
		_page_loading[page] = {"text": text, "since": Time.get_ticks_msec()}
	else:
		_page_loading.erase(page)
	_paint_loading()


func is_page_loading(page: String) -> bool:
	return _page_loading.has(page)


func _paint_loading() -> void:
	if _loading_box == null:
		return
	var entry: Dictionary = _page_loading.get(_current, {})
	var show := not entry.is_empty() and Time.get_ticks_msec() - int(entry.get("since", 0)) >= LOADING_DELAY_MS
	if show and _loading_text.text != str(entry.get("text", "")):
		_loading_text.text = str(entry.get("text", ""))
	if _loading_box.visible != show:
		_loading_box.visible = show


func set_tab_busy(reason: String, on: bool, text: String) -> void:
	if reason == "gallery" and gallery_panel:
		# First load of the gallery: a loading box over the gallery page only.
		if on and not bool(gallery_panel.loaded):
			set_page_loading("gallery", true, text)
		elif not on and not bool(gallery_panel._loading):
			set_page_loading("gallery", false)
	if on:
		_busy_reasons[reason] = text
	else:
		_busy_reasons.erase(reason)
	var active := not _busy_reasons.is_empty()
	_busy_bar.visible = active
	if active:
		var message := ""
		for key in _busy_reasons:
			message = str(_busy_reasons[key])
		_notice.text = message
		_notice.add_theme_color_override("font_color", Art.VIOLET)
		_notice_until = 0
	elif _notice_until == 0:
		_notice.text = ""


## The link to the Forge dropped or came back. Offline, every page keeps
## showing its saved data; back online, everything reads fresh at once.
func _on_link(on: bool) -> void:
	if not is_inside_tree():
		return
	if on:
		_host_label.remove_theme_color_override("font_color")
		_host_label.text = ForgeApi.base_url
		show_notice("Back online.")
		_health_tick = 0
		_poll()
		_poll_counts()
		request_refresh(true)
		if gallery_panel and gallery_panel.has_method("on_link_back"):
			gallery_panel.on_link_back()
	else:
		_host_label.add_theme_color_override("font_color", Art.DANGER)
		_host_label.text = "%s\nNo link · showing saved data" % ForgeApi.base_url
		show_notice("Lost the link to the Forge. Showing saved data until it is back.", true)


func show_notice(text: String, is_error := false) -> void:
	_notice.text = text
	_notice.add_theme_color_override("font_color", Art.DANGER if is_error else Art.ACID)
	_notice_until = Time.get_ticks_msec() + 7000


static func clip_dialog_text(text: String, max_lines := 12, max_chars := 900) -> String:
	var lines := text.split("\n")
	var out := text
	if lines.size() > max_lines:
		out = "\n".join(lines.slice(0, max_lines)) + "\n…"
	if out.length() > max_chars:
		out = out.substr(0, max_chars) + "…"
	return out


func confirm(title: String, text: String, ok_text := "Continue", cancel_text := "Back") -> bool:
	_confirm.title = title
	# A question window must never grow past the screen and hide its buttons:
	# at most 12 lines and 900 characters, wrapped at a readable width.
	_confirm.dialog_text = clip_dialog_text(text)
	_confirm.dialog_autowrap = true
	_confirm.size = Vector2i(640, 0)
	_confirm.ok_button_text = ok_text
	_confirm.cancel_button_text = cancel_text
	_confirm_ok = false
	_confirm_done = false
	if not _confirm.confirmed.is_connected(_confirm_yes):
		_confirm.confirmed.connect(_confirm_yes)
	if not _confirm.canceled.is_connected(_confirm_no):
		_confirm.canceled.connect(_confirm_no)
	_confirm.popup_centered()
	while not _confirm_done:
		await get_tree().process_frame
		if not is_inside_tree():
			return false
	return _confirm_ok


func confirm_destroy(title: String, text: String) -> bool:
	if not bool(ForgeApi.section_pref("decrees", "delete_warn", true)):
		return true
	return await confirm(title, text, "Destroy", "Back")


func confirm_cancel(title: String, text: String) -> bool:
	if not bool(ForgeApi.section_pref("decrees", "slide_cancel", true)):
		return true
	return await confirm_slide(title, text)


func confirm_slide(title: String, text: String) -> bool:
	_ensure_slide()
	_slide.title = title
	_slide_text.text = text
	_slide_slider.value = 0
	_slide_ok.disabled = true
	_slide_done = false
	_slide_yes = false
	_slide.popup_centered()
	while not _slide_done:
		await get_tree().process_frame
		if not is_inside_tree():
			return false
	_slide.hide()
	return _slide_yes


func ask(title: String, placeholder := "", secret := false) -> String:
	_ensure_ask()
	_ask.title = title
	_ask_edit.placeholder_text = placeholder
	_ask_edit.secret = secret
	_ask_edit.text = ""
	_ask_done = false
	_ask_value = ""
	ask_cancelled = false
	_ask.popup_centered()
	_ask_edit.grab_focus.call_deferred()
	while not _ask_done:
		await get_tree().process_frame
		if not is_inside_tree():
			return ""
	_ask.hide()
	return _ask_value


func hermes_gate() -> void:
	if not bool(ForgeApi.section_pref("decrees", "hermes_gate", true)):
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/hermes/status", null, false, 15.0)
	if not is_inside_tree() or not res.ok or not bool(res.json.get("running", false)):
		return
	var lines: PackedStringArray = []
	if bool(res.json.get("gateway_up", false)):
		lines.append("Gateway is up on port %s." % str(res.json.get("port", "")))
	if str(res.json.get("model", "")) != "":
		lines.append("%s is holding %s GiB." % [res.json.get("model", ""), res.json.get("vram_gb", "?")])
	var destroy := await confirm(
		"Hermes is on the GPU",
		"Hermes is using the same GPU as this render.\n\n%s\n\nDestroy it, or leave it and continue." % "\n".join(lines),
		"Destroy it",
		"Spare it"
	)
	if not destroy or not is_inside_tree():
		return
	var gone: Dictionary = await ForgeApi.request("POST", "/api/hermes/destroy", {})
	if not is_inside_tree():
		return
	if gone.ok:
		show_notice("Hermes destroyed.", false)
	else:
		show_notice(str(gone.error), true)


func show_text(title: String, text: String) -> void:
	_text_win.title = title
	_text_body.text = text
	_text_win.popup_centered()


func preload_modules() -> void:
	if conjure and conjure.has_method("_reload_lists"):
		await conjure._reload_lists()


func preload_queue() -> void:
	var payload: Dictionary = await _fetch_list("queue", false)
	if is_inside_tree() and payload.has("jobs"):
		_apply_list("queue", payload)


func preload_gallery() -> bool:
	if gallery_panel == null or not gallery_panel.has_method("reload"):
		return true
	if not gallery_panel._loading:
		gallery_panel.reload()
	var clock := 0.0
	while is_inside_tree() and gallery_panel._loading and clock < 3.0:
		await get_tree().process_frame
		clock += get_process_delta_time()
	return not gallery_panel._loading


func preload_jail() -> void:
	var payload: Dictionary = await _fetch_list("jail", false)
	if is_inside_tree() and payload.has("jobs"):
		_apply_list("jail", payload)


## Fetch the open Queue / Jail list now. `force` = something changed the line
## (an action), so an old server's whole list is fetched again too.
func request_refresh(force := true) -> void:
	if force:
		_list_force = true
	_poll_list()


func _tick_list() -> void:
	_list_tick += 1
	# With push on, the Forge says when the line changes: the timed read is only
	# a backup then (every 30 s instead of every 4 s).
	if _list_tick % (15 if push_live() else 2) == 0:
		_poll_list()


func push_live() -> bool:
	return _push != null and _push.live


## One job's row (status, result, place…), for pages that follow their own job.
## A new server answers from one small route. An old one only has the whole
## list (~5 MB): that copy is shared and read again only when older than max_age_ms.
## Returns {} when it is not known yet, {"status": "gone"} when it aged out.
func job_row(id: String, max_age_ms := 20000) -> Dictionary:
	if id == "":
		return {}
	if _job_route >= 0:
		var res: Dictionary = await ForgeApi.request("GET", "/api/video/queue/job/" + id.uri_encode(), null, false, 20.0)
		if res.ok and typeof(res.json) == TYPE_DICTIONARY and res.json.has("id"):
			_job_route = 1
			return res.json
		if res.status == 404 and str(res.json.get("detail", "")) == "job not found":
			_job_route = 1
			return {"id": id, "status": "gone"}
		if res.status == 404 or res.status == 403 or res.status == 405:
			_job_route = -1          # old server: no one-job route yet
		else:
			return {}
	var now := Time.get_ticks_msec()
	if (_full.is_empty() or now - _full_at >= max_age_ms) and not _job_full_busy:
		_job_full_busy = true
		var full: Dictionary = await ForgeApi.request("GET", "/api/video/queue", null, false, 120.0)
		_job_full_busy = false
		if full.ok and full.json.has("jobs"):
			_full = full.json
			_full_at = Time.get_ticks_msec()
	for j in _full.get("jobs", []):
		if typeof(j) == TYPE_DICTIONARY and str(j.get("id", "")) == id:
			return j
	return {"id": id, "status": "gone"} if not _full.is_empty() else {}


## True when the server has the one-job route (following a job is cheap then).
func job_route_live() -> bool:
	return _job_route == 1


## Godot cannot play MP4. Download the clip once, then open it in the
## computer's own video player (Windows: the default app; Linux: xdg-open).
func play_video(url: String, file_name: String) -> void:
	if url == "":
		show_notice("This video file is missing.", true)
		return
	var dir := "user://video_cache"
	DirAccess.make_dir_recursive_absolute(dir)
	var safe := file_name.get_file().validate_filename()
	if safe == "":
		safe = "video.mp4"
	var path := dir + "/" + safe
	if not FileAccess.file_exists(path):
		show_notice("Downloading %s…" % safe)
		var res: Dictionary = await ForgeApi.request("GET", url, null, true, 900.0)
		if not res.ok:
			show_notice("Video download failed: %s" % res.error, true)
			return
		var f := FileAccess.open(path, FileAccess.WRITE)
		if f == null:
			show_notice("Could not save the video to play it.", true)
			return
		f.store_buffer(res.bytes)
		f.close()
		_trim_video_cache(dir, 24)
	OS.shell_open(ProjectSettings.globalize_path(path))
	show_notice("Opened %s in your video player." % safe)


## Keep only the newest `keep` clips in the app's own play cache.
static func _trim_video_cache(dir: String, keep: int) -> void:
	var files: Array = []
	for n in DirAccess.get_files_at(dir):
		files.append([FileAccess.get_modified_time(dir + "/" + n), n])
	if files.size() <= keep:
		return
	files.sort_custom(func(a, b): return a[0] > b[0])
	for i in range(keep, files.size()):
		DirAccess.remove_absolute(dir + "/" + str(files[i][1]))


## The queue changed somewhere: counts now, and the open list now.
func _on_push_queue() -> void:
	if _push_queue_wait:
		return
	_push_queue_wait = true            # a burst of signals becomes one read
	await get_tree().create_timer(0.3).timeout
	_push_queue_wait = false
	if not is_inside_tree():
		return
	_poll_counts()
	if _current == "queue" or _current == "jail":
		request_refresh(true)
	else:
		_list_force = true             # the next look at Queue / Jail reads it fresh


## A picture was saved. A short gallery list is read again now if it is open,
## else when opened. A long one is never read for one picture: the progress
## boards of the boxes say which picture it is.
func _on_push_picture() -> void:
	var told := Time.get_ticks_msec()
	if _push_pic_wait:
		_push_pic_again = true
		return
	_push_pic_wait = true
	_push_pic_again = true
	while _push_pic_again:
		_push_pic_again = false
		await get_tree().create_timer(0.8).timeout
		if not is_inside_tree() or gallery_panel == null:
			return
		if not gallery_panel.big_list():
			if _current == "gallery" and bool(gallery_panel.loaded):
				gallery_panel.reload()
			else:
				_gallery_stale = true
		elif await _read_boards() == 0 and _found_at < told - 2500:
			gallery_panel.missed_one()      # the usual poll did not name it either
		told = Time.get_ticks_msec()
	_push_pic_wait = false


const LANES_MS := 60000

## Read the board of every box that is on. Returns how many new pictures they
## named.
func _read_boards() -> int:
	if Time.get_ticks_msec() - _lanes_at >= LANES_MS:
		_lanes_at = Time.get_ticks_msec()
		var res: Dictionary = await ForgeApi.request("GET", "/api/instances", null, false, 15.0)
		if not is_inside_tree():
			return 0
		if res.ok:
			_lanes = lanes_of(res.json)
	var found := 0
	for lane in [""] + _lanes:
		var url := "/api/gen/progress" + ("?instance=" + str(lane).uri_encode() if lane != "" else "")
		var board: Dictionary = await ForgeApi.request("GET", url, null, false, 15.0)
		if not is_inside_tree():
			return found
		if board.ok:
			found += _note_pictures(board.json, true)
	return found


## The boards of the boxes that are on. A box that makes several pictures at
## once has one board for each: "civitai", "civitai#2", "civitai#3" ...
static func lanes_of(payload: Dictionary) -> Array:
	var out: Array = []
	for row in payload.get("instances", []):
		if typeof(row) != TYPE_DICTIONARY or typeof(row.get("state")) != TYPE_DICTIONARY:
			continue
		var id := str(row.get("id", ""))
		if id == "" or not bool(row["state"].get("on", false)):
			continue
		out.append(id)
		for n in range(2, int(row["state"].get("slots", 1)) + 1):
			out.append("%s#%d" % [id, n])
	return out


## The queue session: its start time drives the Queue tab's overall timer, and
## a session that just closed (the queue emptied) gets one "Queue complete" window.
func _tick_session() -> void:
	_sess_tick += 1
	if _sess_tick % 5 == 1:
		_poll_session()
	if _sess_tick % 30 == 3:
		_poll_shared_badge()


## New pictures shared with you since you last opened Shared: once a minute.
func _poll_shared_badge() -> void:
	if shared_panel == null or _current == "shared" or not ForgeApi.has_session():
		return
	var n: int = await shared_panel.new_count()
	if is_inside_tree() and _current != "shared":
		set_nav_badge("shared", n)


func _poll_session() -> void:
	if _sess_busy:
		return
	_sess_busy = true
	var res: Dictionary = await ForgeApi.request("GET", "/api/session/stats", null, false, 15.0)
	_sess_busy = false
	if not is_inside_tree() or not res.ok or typeof(res.json) != TYPE_DICTIONARY:
		return
	var s: Dictionary = res.json
	if queue_panel and queue_panel.has_method("on_session"):
		queue_panel.on_session(s)
	if not bool(s.get("closed", false)) or int(s.get("seq", -1)) == _sess_seen:
		return
	_sess_seen = int(s.get("seq", -1))
	if int(s.get("count", 0)) + int(s.get("failed", 0)) > 0 and queue_panel.has_method("show_session_done"):
		queue_panel.show_session_done(s)
	await ForgeApi.request("POST", "/api/session/stats/ack", {})


func _poll_list() -> void:
	var which := _current
	if which != "queue" and which != "jail":
		return
	if _list_busy:
		_list_again = true
		return
	_list_busy = true
	var force := _list_force
	_list_force = false
	var payload: Dictionary = await _fetch_list(which, force)
	if not is_inside_tree():
		return
	_list_busy = false
	if payload.has("jobs"):
		var key := str(payload.get("_cut", ""))
		if key == "" or str(_cut_key.get(which, "")) != key:
			_cut_key[which] = key
			_apply_list(which, payload)
	elif int(payload.get("status", 0)) != 401:
		_queue_label.text = str(payload.get("error", ""))
	var panel: Control = queue_panel if which == "queue" else jail_panel
	if not payload.has("jobs") or int(payload.get("offset", 0)) == panel.page_offset():
		set_page_loading(which, false)
	if _list_again:
		_list_again = false
		_poll_list()


## One page of rows for the Queue ("queue") or Jail ("jail") list.
func _fetch_list(which: String, force: bool) -> Dictionary:
	var panel: Control = queue_panel if which == "queue" else jail_panel
	var statuses := "running,queued,error" if which == "queue" else "jailed"
	var offset := 0
	if panel and panel.has_method("page_offset"):
		offset = panel.page_offset()
	var now := Time.get_ticks_msec()
	if _paged >= 0 or now - _paged_probe_at >= PROBE_EVERY_MS:
		var path := "/api/video/queue/page?status=%s&offset=%d&limit=%d" % [statuses, offset, PAGE_SIZE]
		var res: Dictionary = await ForgeApi.request("GET", path, null, false, 30.0)
		if res.ok and res.json.has("total"):
			_paged = 1
			return res.json
		if res.status == 404 or res.status == 403 or res.status == 405:
			_paged = -1  # old server: no page route yet
			_paged_probe_at = now
		else:
			return {"error": res.error, "status": res.status}
	if force or _full.is_empty() or now - _full_at >= FULL_EVERY_MS:
		var full: Dictionary = await ForgeApi.request("GET", "/api/video/queue", null, false, 120.0)
		if not full.ok or not full.json.has("jobs"):
			return {"error": full.error if full.error != "" else "The queue did not load.", "status": full.status}
		_full = full.json
		_full_at = Time.get_ticks_msec()
	var cut := cut_page(_full, statuses.split(","), offset, PAGE_SIZE)
	cut["_cut"] = "%d|%d" % [_full_at, offset]
	return cut


## Cut one page out of an old-style full list. Same shape as the server's page.
static func cut_page(full: Dictionary, statuses: PackedStringArray, offset: int, limit: int) -> Dictionary:
	var counts := {}
	var running: Array = []
	var rest: Array = []
	for job in full.get("jobs", []):
		if typeof(job) != TYPE_DICTIONARY:
			continue
		var st := str(job.get("status", ""))
		counts[st] = int(counts.get(st, 0)) + 1
		if st in statuses:
			if st == "running":
				running.append(job)
			else:
				rest.append(job)
	var ordered := running + rest
	var rows: Array = []
	var place := 0
	var stop := mini(ordered.size(), offset + limit)
	for i in stop:
		var job: Dictionary = ordered[i]
		var waiting := str(job.get("status", "")) == "queued"
		if waiting:
			place += 1
		if i < offset:
			continue
		var row := job.duplicate()
		if waiting:
			row["place"] = place
		rows.append(row)
	return {
		"jobs": rows,
		"total": ordered.size(),
		"offset": offset,
		"limit": limit,
		"counts": counts,
		"meta": full.get("meta", {}),
		"lanes": full.get("lanes", {}),
		"multi": full.get("multi", false),
		"boxes": full.get("boxes", []),
	}


func _apply_list(which: String, payload: Dictionary) -> void:
	_note_finished(payload.get("jobs", []))
	_paint_queue(payload)
	if which == "queue":
		queue_panel.on_queue(payload)
		_queue_loaded = true
	else:
		jail_panel.on_queue(payload)
		_jail_loaded = true


func _confirm_yes() -> void:
	_confirm_ok = true
	_confirm_done = true


func _confirm_no() -> void:
	_confirm_ok = false
	_confirm_done = true


func _ensure_slide() -> void:
	if _slide:
		return
	_slide = Window.new()
	_slide.title = "Confirm"
	_slide.size = Vector2i(520, 240)
	_slide.visible = false
	_slide.close_requested.connect(_slide_no)
	var box := VBoxContainer.new()
	box.set_anchors_preset(Control.PRESET_FULL_RECT)
	box.add_theme_constant_override("separation", 10)
	_slide.add_child(box)
	var margin := MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 14)
	margin.add_theme_constant_override("margin_right", 14)
	margin.add_theme_constant_override("margin_top", 12)
	margin.add_theme_constant_override("margin_bottom", 12)
	margin.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(margin)
	var inner := VBoxContainer.new()
	inner.add_theme_constant_override("separation", 10)
	margin.add_child(inner)
	_slide_text = Label.new()
	_slide_text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	inner.add_child(_slide_text)
	var hint := Label.new()
	hint.text = "Slide to the end to confirm."
	hint.add_theme_color_override("font_color", Art.MUTED)
	inner.add_child(hint)
	_slide_slider = HSlider.new()
	_slide_slider.min_value = 0
	_slide_slider.max_value = 100
	_slide_slider.step = 1
	_slide_slider.custom_minimum_size = Vector2(0, 28)
	inner.add_child(_slide_slider)
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_END
	inner.add_child(row)
	var back := Button.new()
	back.text = "Back"
	back.pressed.connect(_slide_no)
	row.add_child(back)
	_slide_ok = Button.new()
	_slide_ok.text = "Confirm"
	_slide_ok.disabled = true
	_slide_ok.pressed.connect(_slide_yes_fn)
	row.add_child(_slide_ok)
	_slide_slider.value_changed.connect(func(v: float): _slide_ok.disabled = v < 98.0)
	add_child(_slide)


func _slide_yes_fn() -> void:
	if _slide_slider.value < 98.0:
		return
	_slide_yes = true
	_slide_done = true


func _slide_no() -> void:
	_slide_yes = false
	_slide_done = true


func _ensure_ask() -> void:
	if _ask:
		return
	_ask = Window.new()
	_ask.title = "Ask"
	_ask.size = Vector2i(480, 160)
	_ask.visible = false
	_ask.close_requested.connect(_ask_no)
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	margin.add_theme_constant_override("margin_left", 14)
	margin.add_theme_constant_override("margin_right", 14)
	margin.add_theme_constant_override("margin_top", 12)
	margin.add_theme_constant_override("margin_bottom", 12)
	_ask.add_child(margin)
	var inner := VBoxContainer.new()
	inner.add_theme_constant_override("separation", 10)
	margin.add_child(inner)
	_ask_edit = LineEdit.new()
	_ask_edit.text_submitted.connect(func(_t): _ask_ok())
	inner.add_child(_ask_edit)
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_END
	inner.add_child(row)
	var back := Button.new()
	back.text = "Back"
	back.pressed.connect(_ask_no)
	row.add_child(back)
	var ok := Button.new()
	ok.text = "OK"
	ok.pressed.connect(_ask_ok)
	row.add_child(ok)
	add_child(_ask)


func _ask_ok() -> void:
	_ask_value = _ask_edit.text.strip_edges()
	_ask_done = true


func _ask_no() -> void:
	_ask_value = ""
	ask_cancelled = true
	_ask_done = true


func _add_nav(parent: Node, id: String, label: String) -> void:
	var button := Button.new()
	button.text = label
	button.alignment = HORIZONTAL_ALIGNMENT_LEFT
	button.pressed.connect(func(): _show(id))
	parent.add_child(button)
	_buttons[id] = button
	_nav_labels[id] = label


## "Shared (2)": a count after a sidebar label; 0 clears it.
func set_nav_badge(id: String, n: int) -> void:
	if _buttons.has(id):
		_buttons[id].text = str(_nav_labels.get(id, id)) + (" (%d)" % n if n > 0 else "")


func _nav_box(active: bool, hover: bool) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.set_corner_radius_all(6)
	box.content_margin_left = 12
	box.content_margin_right = 10
	box.content_margin_top = 8
	box.content_margin_bottom = 8
	box.border_width_left = 3
	if active:
		box.bg_color = Color(0.545, 0.361, 0.965, 0.18)
		box.border_color = Art.ACID
	elif hover:
		box.bg_color = Color(0.545, 0.361, 0.965, 0.08)
		box.border_color = Color(0.545, 0.361, 0.965, 0.0)
	else:
		box.bg_color = Color(0, 0, 0, 0)
		box.border_color = Color(0, 0, 0, 0)
	return box


func _paint_nav(button: Button, active: bool) -> void:
	button.add_theme_stylebox_override("normal", _nav_box(active, false))
	button.add_theme_stylebox_override("hover", _nav_box(active, true))
	button.add_theme_stylebox_override("pressed", _nav_box(true, false))
	button.add_theme_stylebox_override("focus", _nav_box(active, true))
	button.add_theme_stylebox_override("disabled", _nav_box(false, false))
	var ink := Art.SKULL if active else Art.MUTED
	button.add_theme_color_override("font_color", ink)
	button.add_theme_color_override("font_hover_color", Art.SKULL)
	button.add_theme_color_override("font_pressed_color", Art.SKULL)
	button.add_theme_color_override("font_focus_color", Art.SKULL)


## A sidebar click only swaps the visible page. Loading starts on the next
## frame, so the click always lands at once, however slow the page's data is.
func _show(id: String) -> void:
	_current = id
	for key in _pages:
		_pages[key].visible = key == id
	for key in _buttons:
		_paint_nav(_buttons[key], key == id)
	var copy: Array = PAGE_COPY.get(id, ["FORGE", ""])
	if _page_title:
		_page_title.text = str(copy[0])
		_page_sub.text = str(copy[1])
	_paint_loading()
	_open_page.call_deferred(id)


func _open_page(id: String) -> void:
	if id != _current or not is_inside_tree():
		return  # the user already clicked on to another tab
	if id != "gallery":
		set_tab_busy("gallery", false, "")
		if gallery_panel and gallery_panel.has_method("stop_auto_refresh"):
			gallery_panel.stop_auto_refresh()
	if id != "settings" and settings_panel:
		settings_panel.closed()
	if id == "gallery":
		if not bool(gallery_panel.loaded) and bool(gallery_panel._loading):
			set_page_loading("gallery", true, "Loading the gallery…")
		gallery_panel.ensure_loaded()
		if _gallery_stale and bool(gallery_panel.loaded):
			_gallery_stale = false         # a picture was saved while you were away
			gallery_panel.reload()
		else:
			gallery_panel.catch_up()
		gallery_panel.start_auto_refresh()
	elif id == "queue" or id == "jail":
		var ready_now := _queue_loaded if id == "queue" else _jail_loaded
		if not ready_now:
			set_page_loading(id, true, "Loading the queue…" if id == "queue" else "Loading the jail…")
		request_refresh(false)
	elif id == "settings":
		settings_panel.opened()
	elif id == "conjure" and conjure.has_method("opened"):
		conjure.opened()
	elif _pages.has(id) and _pages[id].has_method("opened"):
		_pages[id].opened()


func _on_notice(text: String, is_error: bool) -> void:
	show_notice(text, is_error)


func _logout() -> void:
	ForgeApi.clear_session()
	logged_out.emit()


func _poll() -> void:
	if _busy:
		return
	_busy = true
	var progress: Dictionary = await ForgeApi.request("GET", "/api/gen/progress", null, false, 20.0)
	if not is_inside_tree():
		return
	if progress.ok and typeof(progress.json) == TYPE_DICTIONARY:
		_note_pictures(progress.json)
		if _current == "conjure":
			conjure.on_progress(progress.json)
		elif _current == "queue":
			queue_panel.on_progress(progress.json)
	# The Queue / Jail lists have their own loop (_poll_list), so a slow list
	# never holds up the progress bar or the health line.
	_health_tick += 1
	if _health_tick % 4 == 1:
		var health: Dictionary = await ForgeApi.request("GET", "/api/health", null, false, 20.0)
		if is_inside_tree() and health.ok:
			var comfy := "Comfy online" if health.json.get("comfy", false) else "Comfy offline"
			var loaded = health.json.get("llm_loaded", [])
			var writer_on := typeof(loaded) == TYPE_ARRAY and (loaded as Array).size() > 0
			var writer := "writer loaded" if writer_on else ("writer idle" if health.json.get("llm", false) else "writer offline")
			_host_label.text = "%s\n%s · %s" % [ForgeApi.base_url, comfy, writer]
			if push_live():
				_host_label.text += "\nlive updates on"
	if is_inside_tree():
		_busy = false
		if _again:
			_again = false
			_poll()


## An old-style full list: cut the page each list shows and hand them over.
func _apply_queue_lists(payload: Dictionary) -> void:
	if payload.has("total"):
		_apply_list("jail" if _current == "jail" else "queue", payload)
		return
	var q := cut_page(payload, PackedStringArray(["running", "queued", "error"]), queue_panel.page_offset(), PAGE_SIZE)
	var j := cut_page(payload, PackedStringArray(["jailed"]), jail_panel.page_offset(), PAGE_SIZE)
	_apply_list("queue", q)
	_apply_list("jail", j)


static func counts_of(payload: Dictionary) -> Dictionary:
	if typeof(payload.get("counts")) == TYPE_DICTIONARY:
		return payload["counts"]
	var out := {}
	for job in payload.get("jobs", []):
		if typeof(job) == TYPE_DICTIONARY:
			var st := str(job.get("status", ""))
			out[st] = int(out.get(st, 0)) + 1
	return out


func _paint_queue(payload: Dictionary) -> void:
	var counts := counts_of(payload)
	var waiting := int(counts.get("queued", 0))
	var running := int(counts.get("running", 0))
	var jailed := int(counts.get("jailed", 0))
	var meta: Dictionary = payload.get("meta", {})
	var held := " · held" if meta.get("paused", false) else ""
	_jailed_known = jailed
	_queue_label.text = "%d running · %d waiting · %d jailed%s" % [running, waiting, jailed, held]
	var queue_button: Button = _buttons["queue"]
	var jail_button: Button = _buttons["jail"]
	queue_button.text = "Queue (%d)" % (waiting + running) if waiting + running else "Queue"
	jail_button.text = "Jail (%d)" % jailed if jailed else "Jail"


func _poll_counts() -> void:
	if _count_busy:
		return
	_count_busy = true
	var state_res: Dictionary = await ForgeApi.request("GET", "/api/video/queue/state", null, false, 15.0)
	_count_busy = false
	if is_inside_tree() and state_res.ok and typeof(state_res.json) == TYPE_DICTIONARY:
		_apply_queue_state(state_res.json)


func _apply_queue_state(state: Dictionary) -> void:
	var waiting: int = int(state.get("waiting", 0))
	var running: int = int(state.get("running", 0))
	var open_count := waiting + running
	var queue_button: Button = _buttons["queue"]
	queue_button.text = "Queue (%d)" % open_count if open_count > 0 else "Queue"
	if state.has("jailed"):  # newer servers send it; older ones do not
		_jailed_known = int(state.get("jailed", 0))
		var jail_button: Button = _buttons["jail"]
		jail_button.text = "Jail (%d)" % _jailed_known if _jailed_known else "Jail"
	if _jailed_known < 0 or _queue_label == null:
		return
	var paused: bool = bool(state.get("paused", false))
	var held := " · held" if paused else ""
	_queue_label.text = "%d running · %d waiting · %d jailed%s" % [running, waiting, _jailed_known, held]


func current_tab() -> String:
	return _current


func set_gallery_count(count: int) -> void:
	var button: Button = _buttons["gallery"]
	button.text = "Gallery (%d)" % count if count > 0 else "Gallery"


func _note_finished(jobs: Array) -> void:
	if not _primed:
		for job in jobs:
			if str(job.get("status", "")) == "done":
				_seen_done[str(job.get("id", ""))] = true
		_primed = true
		return
	for job in jobs:
		var id := str(job.get("id", ""))
		if str(job.get("status", "")) == "done" and id != "" and not _seen_done.has(id):
			_seen_done[id] = true


## `named` = this board was read because a picture was saved. A board also lists
## old pictures: only those made since the app started can be new.
## Returns how many new pictures there were.
func _note_pictures(payload: Dictionary, named := false) -> int:
	var images = payload.get("finished_images", [])
	if typeof(images) != TYPE_ARRAY:
		return 0
	var fresh: Array = []
	for entry in images:
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		var row: Dictionary = entry
		var rel := str(row.get("rel_path", row.get("path", ""))).replace("\\", "/")
		if rel == "":
			continue
		var key := rel + "|" + str(row.get("v", ""))
		if _seen_pics.has(key):
			continue
		_seen_pics[key] = true
		var stamp := str(row.get("v", ""))
		if (_pics_primed or named) and (stamp.length() < 16 or stamp.to_float() / 1.0e9 > _born):
			fresh.append(row)
	if not _pics_primed and not named:
		_pics_primed = true
		return 0
	var show_now: bool = _current == "gallery"
	for row in fresh:
		if gallery_panel and gallery_panel.has_method("note_finished_picture"):
			gallery_panel.note_finished_picture(row, show_now)
	if not fresh.is_empty():
		_found_at = Time.get_ticks_msec()
	return fresh.size()


## A short screen (big text size, or a small window): hide the big pictures of
## the side menu and the page header, so the menu and the page get the room.
## Nothing else changes; a normal screen keeps the normal look.
func _fit_short() -> void:
	var short := size.y > 0.0 and size.y < 760.0
	if _nav_mascot:
		_nav_mascot.visible = not short
	if _gear_row:
		_gear_row.visible = not short
	if _header_badge:
		_header_badge.visible = not short
	if _header:
		_header.custom_minimum_size.y = 100.0 if short else 176.0


# ── Optional features (Settings ▸ Features) ──────────────────────────────
const FeatureGate = preload("res://scripts/feature_gate.gd")


## Ask the server which optional features are installed, then hide the rest.
## An older server without the route: nothing is hidden.
func refresh_features() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/features", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	var inst = res.json.get("installed", null)
	if typeof(inst) != TYPE_DICTIONARY:
		return
	FeatureGate.installed = inst
	FeatureGate.known = true
	apply_features()


func apply_features() -> void:
	for id in _buttons:
		(_buttons[id] as Control).visible = FeatureGate.tab_on(str(id))
	for id in _pages:
		var page = _pages[id]
		if page and page.has_method("apply_features"):
			page.apply_features()
	if not FeatureGate.tab_on(_current):
		_show("conjure")
