extends Control
## ⛰ The Mountain (same as the web tab): a locked master prompt → Qwen
## transmutes it into N job cards per round → the run renders jobs × images.
## Differences from the web, on purpose:
## • "Queue" only ADDS the run to the line. The web pauses your whole line
##   first; with a long line that would stop everything, so the app does not.
## • No face-redraw controls (you called it outdated).

const UI = preload("res://scripts/ui_kit.gd")
const Art = preload("res://scripts/forge_art.gd")
const Profiles = preload("res://scripts/forge_profiles.gd")
const Conjure = preload("res://scripts/panel_conjure.gd")
const LoraPicker = preload("res://scripts/lora_picker.gd")
const PromptPicker = preload("res://scripts/prompt_picker.gd")
const SECTION := "snake"
const RATINGS := [["sfw", "SFW"], ["nsfw", "NSFW"], ["both", "Both"]]
const DEFAULT_NEG := "loli, child, young, childlike, teenage, young girl, young boy, underage, minor, shota, aged down, lolita, teen"

var desk: Control
var style_picker: HBoxContainer
var family_opt: OptionButton
var jobs: Array = []
var active_round := 0
var _guidance: Dictionary = {}
var _filling := false
var _tx_busy := false
var _about_timer: Timer
var _tags_timer: Timer

var ckpt: OptionButton
var ckpt_hint: Label
var box_opt: OptionButton
var loras: VBoxContainer
var run_id: LineEdit
var batch_name: LineEdit
var start_round: SpinBox
var rounds: SpinBox
var dry_run: CheckBox
var jobs_spin: SpinBox
var images_spin: SpinBox
var multi_gen: CheckBox
var preset: OptionButton
var width_spin: SpinBox
var height_spin: SpinBox
var steps_spin: SpinBox
var cfg_spin: SpinBox
var total_label: Label
var balance: CheckBox
var run_btn: Button
var tx_btn: Button
var tx_status: Label
var rating: OptionButton
var outfit_pct: SpinBox
var master: TextEdit
var extra: LineEdit
var about: TextEdit
var req_tags: LineEdit
var negative: TextEdit
var master_meta: Label
var evolve_status: Label
var log_box: TextEdit
var round_tabs: HBoxContainer
var jobs_label: Label
var jobs_box: VBoxContainer


func _ready() -> void:
	var form := UI.scroll_form(self)
	style_picker = PromptPicker.new("still")
	form.add_child(style_picker)
	form.add_child(UI.hint("Write a master prompt. Transmute lets Qwen write one scene per job card from it. Queue adds the run (jobs × images per round) to the line. Queue does not pause your line."))

	# ── Model + box + LoRAs ──
	var m := UI.section(form, "Model")
	var mr := UI.row(m)
	ckpt = OptionButton.new()
	ckpt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	ckpt.clip_text = true
	ckpt.item_selected.connect(func(_i):
		_on_model()
	)
	mr.add_child(ckpt)
	mr.add_child(UI.button("↻ Refresh", func():
		if desk and desk.conjure:
			await desk.conjure._reload_lists(true)
		opened()
	, "Read the model and LoRA lists again."))
	mr.add_child(UI.button("💾 Save as default", _save_default, "Make this the Forge's default model."))
	ckpt_hint = UI.hint("")
	m.add_child(ckpt_hint)
	var br := UI.flow(m)
	family_opt = OptionButton.new()
	family_opt.add_item("auto (from the model)")
	family_opt.set_item_metadata(0, "")
	family_opt.tooltip_text = "Image profile (model family). Auto reads it from the model; pick one when auto is wrong."
	family_opt.item_selected.connect(func(_i):
		if _filling:
			return
		_on_model()
	)
	UI.labeled(br, "Image profile", family_opt)
	box_opt = OptionButton.new()
	box_opt.item_selected.connect(func(_i):
		_save()
		_reload_loras()
	)
	UI.labeled(br, "Render box", box_opt)
	balance = CheckBox.new()
	balance.text = "⚖ Load balance"
	balance.tooltip_text = "One line row per job card on the shared lane, so whichever box frees up first takes the next card."
	balance.toggled.connect(func(_on): _save())
	UI.labeled(br, " ", balance)
	m.add_child(UI.hint("Extra LoRAs"))
	loras = LoraPicker.new()
	loras.changed.connect(_save)
	m.add_child(loras)

	# ── Batch ──
	var b := UI.section(form, "Batch")
	var f1 := UI.flow(b)
	run_id = UI.line("auto", 140)
	UI.labeled(f1, "Run id", run_id)
	batch_name = UI.line("e.g. Lucy", 140)
	batch_name.tooltip_text = "Saves as Lucy_action-01.webp …"
	batch_name.text_changed.connect(func(_t): _save())
	UI.labeled(f1, "Batch name", batch_name)
	start_round = UI.spin(0, 999, 1, 0)
	UI.labeled(f1, "Start round", start_round)
	rounds = UI.spin(1, 50, 1, 1)
	rounds.value_changed.connect(func(_v):
		_paint_rounds()
		_paint_total()
		_save()
	)
	UI.labeled(f1, "# Rounds", rounds)
	dry_run = CheckBox.new()
	dry_run.text = "Dry-run"
	UI.labeled(f1, " ", dry_run)
	var f2 := UI.flow(b)
	jobs_spin = UI.spin(1, 64, 1, 10)
	jobs_spin.value_changed.connect(func(_v):
		_paint_total()
		if _filling:
			return
		_save()
		load_jobs()
	)
	UI.labeled(f2, "Jobs", jobs_spin)
	images_spin = UI.spin(1, 32, 1, 4)
	images_spin.value_changed.connect(func(_v):
		_paint_total()
		_save()
	)
	UI.labeled(f2, "Images / job", images_spin)
	multi_gen = CheckBox.new()
	multi_gen.text = "Multi-gen (≤10 / prompt)"
	multi_gen.tooltip_text = "One Comfy pass per job makes all its images as a batch. Uses more VRAM."
	multi_gen.toggled.connect(func(_on):
		_paint_total()
		_save()
	)
	UI.labeled(f2, " ", multi_gen)
	preset = OptionButton.new()
	for p in Conjure.PRESETS:
		preset.add_item("%s — %d×%d" % [p[0], p[1], p[2]])
	preset.add_item("Custom")
	preset.item_selected.connect(_on_preset)
	UI.labeled(f2, "Resolution", preset)
	width_spin = UI.spin(256, 4096, 64, 832)
	width_spin.value_changed.connect(func(_v): _sizes_changed())
	UI.labeled(f2, "Width", width_spin)
	height_spin = UI.spin(256, 4096, 64, 1216)
	height_spin.value_changed.connect(func(_v): _sizes_changed())
	UI.labeled(f2, "Height", height_spin)
	steps_spin = UI.spin(1, 150, 1, 30)
	steps_spin.value_changed.connect(func(_v): _save())
	UI.labeled(f2, "Steps", steps_spin)
	cfg_spin = UI.spin(0, 30, 0.1, 4)
	cfg_spin.rounded = false
	cfg_spin.value_changed.connect(func(_v): _save())
	UI.labeled(f2, "CFG", cfg_spin)
	total_label = UI.hint("", false)
	b.add_child(total_label)
	var f3 := UI.flow(b)
	rating = UI.options(RATINGS)
	rating.item_selected.connect(func(_i): _save_guidance("Rating saved: %s" % UI.meta_of(rating).to_upper()))
	UI.labeled(f3, "Rating", rating)
	outfit_pct = UI.spin(0, 100, 5, 25)
	outfit_pct.tooltip_text = "That share of jobs keeps the clothes in your Master. The others get another outfit."
	outfit_pct.value_changed.connect(func(_v): _save_guidance("Saved: %d%% of jobs keep the Master outfit" % int(outfit_pct.value)))
	UI.labeled(f3, "Keep my Master outfit on (% of jobs)", outfit_pct)
	var act := UI.row(b)
	run_btn = UI.primary(UI.button("Queue", _run, "Add this run to the line. Prompts are taken now."))
	act.add_child(run_btn)
	tx_btn = UI.button("⚗ Transmute", _transmute, "Qwen writes the job cards from the master. More than 1 round: every round tab in one chained pass.")
	act.add_child(tx_btn)
	act.add_child(UI.button("⚖ Rebalance", _rebalance, "Unpin every WAITING job from its box and put it on the shared lane. The running job is left alone."))
	tx_status = UI.status_label()
	act.add_child(tx_status)

	# ── Master ──
	var ms := UI.section(form, "Master prompt (locked — Qwen never edits this)")
	ms.add_child(UI.hint("Your base prompt. Save master writes it to disk. Transmute only fills each job's Positive from it."))
	master = UI.text_box("Write or paste your full base prompt here…", 150)
	master.text_changed.connect(_paint_meta)
	ms.add_child(master)
	extra = UI.line("Extra direction (optional, Transmute only): e.g. rainy night, neon reflections…")
	extra.text_changed.connect(func(_t): _paint_meta())
	ms.add_child(extra)
	ms.add_child(UI.hint("About her (optional): personality and vibe, so place, action and clothes match. Saves by itself."))
	about = UI.text_box("e.g. shy bookworm who secretly loves danger; dry humor…", 60)
	about.text_changed.connect(func(): _about_timer.start())
	ms.add_child(about)
	ms.add_child(UI.hint("Required tags (optional): always added at the very end of every job. Saves by itself."))
	req_tags = UI.line("e.g. gothgirlface, <lora:gothgirlface.safetensors:1>")
	req_tags.text_changed.connect(func(_t): _tags_timer.start())
	ms.add_child(req_tags)
	ms.add_child(UI.hint("Negative prompt (master — applied to all jobs). Empty = the safe default."))
	negative = UI.text_box("Negative tags applied to every job…", 70)
	negative.text_changed.connect(_paint_meta)
	ms.add_child(negative)
	var sr := UI.row(ms)
	sr.add_child(UI.button("💾 Save master", _save_master))
	master_meta = UI.hint("", false)
	sr.add_child(master_meta)
	evolve_status = UI.hint("Idle. Press ⚗ Transmute to fill the job cards from this master.")
	ms.add_child(evolve_status)
	log_box = UI.log_box(100)
	form.add_child(log_box)

	# ── Jobs ──
	var js := UI.section(form, "Jobs — full AI prompts (editable)")
	var jr := UI.row(js)
	jobs_label = UI.hint("", false)
	jobs_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	jr.add_child(jobs_label)
	jr.add_child(UI.button("↻ Refresh prompts", load_jobs))
	jr.add_child(UI.button("💾 Save prompt edits", _save_jobs_clicked))
	round_tabs = UI.row(js, 4)
	js.add_child(UI.hint("Each card is the full stitched prompt for the selected round tab. What you see is what renders."))
	jobs_box = VBoxContainer.new()
	jobs_box.add_theme_constant_override("separation", 8)
	js.add_child(jobs_box)

	_about_timer = _debounce(_save_about)
	_tags_timer = _debounce(_save_tags)
	_restore()


func _debounce(cb: Callable) -> Timer:
	var t := Timer.new()
	t.one_shot = true
	t.wait_time = 0.8
	t.timeout.connect(cb)
	add_child(t)
	return t


func setup(owner: Control) -> void:
	desk = owner


## The Vision page sends a prompt here.
func set_master(text: String) -> void:
	master.text = text
	_paint_meta()


# ── Local memory (your last values beat the server, like the web) ───────
func _save() -> void:
	if _filling:
		return
	ForgeApi.set_section_pref(SECTION, "fields", {
		"ckpt": UI.meta_of(ckpt), "box": UI.meta_of(box_opt), "balance": balance.button_pressed,
		"family": UI.meta_of(family_opt),
		"batch_name": batch_name.text, "rounds": rounds.value, "jobs": jobs_spin.value,
		"images": images_spin.value, "multi": multi_gen.button_pressed, "width": width_spin.value,
		"height": height_spin.value, "steps": steps_spin.value, "cfg": cfg_spin.value,
	})
	ForgeApi.set_section_pref(SECTION, "loras", loras.loras)


func _field(key: String, fallback = null):
	var f = ForgeApi.section_pref(SECTION, "fields", {})
	return f.get(key, fallback) if typeof(f) == TYPE_DICTIONARY else fallback


func _restore() -> void:
	_filling = true
	balance.button_pressed = bool(_field("balance", false))
	batch_name.text = str(_field("batch_name", ""))
	rounds.value = float(_field("rounds", 1))
	jobs_spin.value = float(_field("jobs", 10))
	images_spin.value = float(_field("images", 4))
	multi_gen.button_pressed = bool(_field("multi", false))
	width_spin.value = float(_field("width", 832))
	height_spin.value = float(_field("height", 1216))
	steps_spin.value = float(_field("steps", 30))
	cfg_spin.value = float(_field("cfg", 4))
	loras.set_loras(ForgeApi.section_pref(SECTION, "loras", []))
	_match_preset()
	_filling = false
	_paint_total()
	_paint_rounds()


# ── Page open ────────────────────────────────────────────────────────────
func opened() -> void:
	style_picker.refresh()
	_load_profiles()
	if desk and desk.conjure:
		var c = desk.conjure
		_filling = true
		UI.copy_models(c.checkpoints, ckpt, "", str(_field("ckpt", "")) if ckpt.item_count == 0 else "")
		UI.copy_boxes(c._instances, box_opt, str(_field("box", "")) if box_opt.item_count == 0 else "")
		_filling = false
		_paint_model_hint()
		_reload_loras()
	_load_server_fields()
	load_jobs()
	_check_transmute()


func _load_server_fields() -> void:
	var mp: Dictionary = await ForgeApi.request("GET", "/api/master-prompt", null, false, 20.0)
	if not is_inside_tree():
		return
	if mp.ok:
		_filling = true
		if typeof(mp.json.get("text")) == TYPE_STRING:
			master.text = mp.json["text"]
		var neg := str(mp.json.get("negative", "")) if mp.json.get("negative") != null else ""
		negative.text = neg if neg.strip_edges() != "" else DEFAULT_NEG
		if typeof(mp.json.get("extra")) == TYPE_STRING:
			extra.text = mp.json["extra"]
		_filling = false
	var ab: Dictionary = await ForgeApi.request("GET", "/api/evolve-about", null, false, 20.0)
	if ab.ok and typeof(ab.json.get("about")) == TYPE_STRING and is_inside_tree():
		about.set_block_signals(true)
		about.text = ab.json["about"]
		about.set_block_signals(false)
	var rt: Dictionary = await ForgeApi.request("GET", "/api/required-tags", null, false, 20.0)
	if rt.ok and typeof(rt.json.get("tags")) == TYPE_STRING and is_inside_tree():
		req_tags.set_block_signals(true)
		req_tags.text = rt.json["tags"]
		req_tags.set_block_signals(false)
	var sg: Dictionary = await ForgeApi.request("GET", "/api/scene-guidance", null, false, 20.0)
	if sg.ok and is_inside_tree():
		_guidance = sg.json.get("state", {}) if typeof(sg.json.get("state")) == TYPE_DICTIONARY else {}
		rating.set_block_signals(true)
		outfit_pct.set_block_signals(true)
		UI.select_meta(rating, str(_guidance.get("rating", "sfw")).to_lower())
		if _guidance.get("default_outfit_pct") != null:
			outfit_pct.value = float(_guidance["default_outfit_pct"])
		rating.set_block_signals(false)
		outfit_pct.set_block_signals(false)
	if is_inside_tree():
		_paint_meta()


func _reload_loras() -> void:
	if desk == null or desk.conjure == null:
		return
	var box := UI.meta_of(box_opt)
	loras.load_for(UI.meta_of(ckpt), desk.conjure.arch_by_name, ("&instance=" + box.uri_encode()) if box != "" else "")


func profile() -> String:
	var forced := UI.meta_of(family_opt) if family_opt else ""
	if forced != "":
		return forced
	if desk == null or desk.conjure == null:
		return ""
	return Profiles.profile_of(UI.meta_of(ckpt), desk.conjure.arch_by_name)


## The image profiles the Forge knows (greyed out when this box lacks the VRAM).
func _load_profiles() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/profiles", null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	fill_profiles(res.json.get("image", []) if typeof(res.json.get("image")) == TYPE_ARRAY else [])


func fill_profiles(rows: Array) -> void:
	var want := UI.meta_of(family_opt)
	if want == "":
		want = str(_field("family", ""))
	_filling = true
	family_opt.clear()
	family_opt.add_item("auto (from the model)")
	family_opt.set_item_metadata(0, "")
	for r in rows:
		if typeof(r) != TYPE_DICTIONARY or str(r.get("id", "")) == "":
			continue
		var ok := bool(r.get("available", true))
		family_opt.add_item(str(r.get("label", r.get("name", r["id"]))) + ("" if ok else "  (not enough VRAM)"))
		family_opt.set_item_metadata(family_opt.item_count - 1, str(r["id"]))
		family_opt.set_item_disabled(family_opt.item_count - 1, not ok)
	if not UI.select_meta(family_opt, want):
		family_opt.select(0)
	_filling = false
	_paint_model_hint()


func _on_model() -> void:
	if _filling:
		return
	var p := profile()
	if p != "":
		cfg_spin.value = Profiles.cfg_for(p)
	_paint_model_hint()
	_save()
	_reload_loras()


func _paint_model_hint() -> void:
	var p := profile()
	ckpt_hint.text = "Family: %s" % (p if p != "" else "not known")


func _save_default() -> void:
	var ck := UI.meta_of(ckpt)
	if ck == "":
		ForgeApi.notify("Pick a model first.", true)
		return
	var res: Dictionary = await ForgeApi.request("PUT", "/api/generation", {"checkpoint": ck, "image_profile": profile(), "persist": true})
	if res.ok:
		ckpt_hint.text = "Saved default · %s → %s" % [profile(), ck]
	else:
		ForgeApi.notify("Save failed: %s" % res.error, true)


# ── Batch helpers ────────────────────────────────────────────────────────
func images_per_job() -> int:
	var n := int(images_spin.value)
	return mini(n, 10) if multi_gen.button_pressed else n


func _paint_total() -> void:
	var per := int(jobs_spin.value) * images_per_job()
	total_label.text = "= %d images / round%s" % [per, (" · %d in all" % (per * int(rounds.value))) if int(rounds.value) > 1 else ""]
	run_btn.text = "📥 Queue %d×%d%s" % [int(jobs_spin.value), images_per_job(), (" ×%d rounds" % int(rounds.value)) if int(rounds.value) > 1 else ""]
	tx_btn.text = "⚗ Transmute all %d rounds" % int(rounds.value) if int(rounds.value) > 1 else "⚗ Transmute scenes"


func _on_preset(index: int) -> void:
	if _filling or index >= Conjure.PRESETS.size():
		return
	_filling = true
	width_spin.value = float(Conjure.PRESETS[index][1])
	height_spin.value = float(Conjure.PRESETS[index][2])
	_filling = false
	_save()


func _sizes_changed() -> void:
	if _filling:
		return
	_match_preset()
	_save()


func _match_preset() -> void:
	for i in Conjure.PRESETS.size():
		if int(Conjure.PRESETS[i][1]) == int(width_spin.value) and int(Conjure.PRESETS[i][2]) == int(height_spin.value):
			preset.select(i)
			return
	preset.select(Conjure.PRESETS.size())


func _paint_meta() -> void:
	var n := master.text.length()
	var nn := negative_value().length()
	var ex := extra.text.strip_edges().length()
	master_meta.text = ("%d chars" % n if n else "empty") + " · neg %d chars" % nn + (" · extra %d chars" % ex if ex else "")


func negative_value() -> String:
	var v := negative.text.strip_edges()
	return v if v != "" else DEFAULT_NEG


# ── Saving the master and its helpers ───────────────────────────────────
func _save_master() -> void:
	if negative.text.strip_edges() == "":
		negative.text = DEFAULT_NEG
	var res: Dictionary = await ForgeApi.request("PUT", "/api/master-prompt", {"text": master.text, "negative": negative_value(), "extra": extra.text.strip_edges()})
	if not is_inside_tree():
		return
	if res.ok:
		log_box.text = "Master saved · pos %d chars · neg %d chars\n" % [master.text.length(), negative_value().length()]
		ForgeApi.notify("Master saved", false)
	else:
		ForgeApi.notify("Save master failed: %s" % res.error, true)


func _save_about() -> void:
	var res: Dictionary = await ForgeApi.request("PUT", "/api/evolve-about", {"about": about.text})
	if not res.ok:
		ForgeApi.notify("'About her' NOT saved: %s" % res.error, true)


func _save_tags() -> void:
	var res: Dictionary = await ForgeApi.request("PUT", "/api/required-tags", {"tags": req_tags.text})
	if not res.ok:
		ForgeApi.notify("Required tags NOT saved: %s" % res.error, true)


## The scene-guidance state with this page's rating and outfit share. The
## categories you set on the web are kept as they are.
func guidance_body() -> Dictionary:
	var out := _guidance.duplicate(true)
	out["rating"] = UI.meta_of(rating) if UI.meta_of(rating) != "" else "sfw"
	out["default_outfit_pct"] = clampi(int(outfit_pct.value), 0, 100)
	if not out.has("selected_categories"):
		out["selected_categories"] = []
	if not out.has("selected_subcategories"):
		out["selected_subcategories"] = {}
	if not out.has("force_nsfw_level"):
		out["force_nsfw_level"] = true
	return out


func _save_guidance(msg := "") -> bool:
	var body := guidance_body()
	var res: Dictionary = await ForgeApi.request("PUT", "/api/scene-guidance", body)
	if res.ok:
		_guidance = body
		if msg != "":
			ForgeApi.notify(msg, false)
		return true
	ForgeApi.notify("Could not save the scene settings: %s" % res.error, true)
	return false


# ── Jobs (round tabs) ───────────────────────────────────────────────────
func _paint_rounds() -> void:
	UI.clear(round_tabs)
	var n := int(rounds.value)
	if active_round >= n:
		active_round = 0
	if n <= 1:
		return
	round_tabs.add_child(UI.hint("Round:", false))
	for i in n:
		var b := UI.button(str(i + 1), func():
			active_round = i
			_paint_rounds()
			load_jobs()
		, "Round %d prompt set" % (i + 1))
		b.disabled = i == active_round
		round_tabs.add_child(b)


func load_jobs() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/jobs?count=%d&round=%d" % [int(jobs_spin.value), active_round], null, false, 30.0)
	if not is_inside_tree() or not res.ok:
		return
	var rows = res.json.get("jobs", [])
	paint_jobs(rows if typeof(rows) == TYPE_ARRAY else [], res.json.get("tab_exists", true) != false)


func paint_jobs(rows: Array, tab_exists := true) -> void:
	jobs = rows
	UI.clear(jobs_box)
	var rd := " · round %d" % (active_round + 1) if int(rounds.value) > 1 else ""
	var frozen := ""
	if active_round > 0:
		frozen = " · transmuted ✓" if tab_exists else " · not transmuted yet (shows round 1)"
	jobs_label.text = "(%d cards%s%s)" % [rows.size(), rd, frozen]
	for idx in rows.size():
		var j: Dictionary = rows[idx]
		var mut: Dictionary = j.get("mutable", {}) if typeof(j.get("mutable")) == TYPE_DICTIONARY else {}
		var card := UI.section(jobs_box, "")
		var head := Label.new()
		var jid := str(j.get("id", "j%02d" % (idx + 1)))
		head.text = "%s · seed %s%s · %s · %s @ %s · %s" % [jid, str(j.get("seed_base", "?")).trim_suffix(".0"), " · edited" if j.get("positive_override") else "", str(mut.get("action", mut.get("pose", "—"))), str(mut.get("outfit", "")), str(mut.get("setting", "")), str(mut.get("nsfw_level", "sfw")).to_upper()]
		head.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		head.add_theme_color_override("font_color", Art.MUTED)
		card.add_child(head)
		if j.get("stitch_error"):
			var err := Label.new()
			err.text = "stitch: %s" % str(j["stitch_error"])
			err.add_theme_color_override("font_color", Art.DANGER)
			card.add_child(err)
		var pos := UI.text_box("Positive (full prompt — edit freely)", 120)
		pos.name = "Positive"
		pos.text = str(j.get("positive", j.get("positive_stitched", "")))
		card.add_child(pos)
		var neg := UI.text_box("Negative", 44)
		neg.name = "Negative"
		neg.text = str(j.get("negative", j.get("negative_stitched", "")))
		card.add_child(neg)


## The cards as the server wants them back (edits in, display-only fields out).
func collect_jobs() -> Array:
	var out: Array = []
	var cards: Array = []
	for c in jobs_box.get_children():
		if not c.is_queued_for_deletion():
			cards.append(c)
	for idx in jobs.size():
		var row: Dictionary = (jobs[idx] as Dictionary).duplicate(true)
		if idx < cards.size():
			var pos := cards[idx].find_child("Positive", true, false) as TextEdit
			var neg := cards[idx].find_child("Negative", true, false) as TextEdit
			if pos:
				row["positive"] = pos.text
			if neg:
				row["negative"] = neg.text
		row.erase("positive_stitched")
		row.erase("negative_stitched")
		row.erase("stitch_error")
		out.append(row)
	return out


func save_jobs() -> bool:
	if jobs.is_empty():
		return true
	var res: Dictionary = await ForgeApi.request("PUT", "/api/jobs", {"jobs": collect_jobs(), "round": active_round})
	if not res.ok:
		log_box.text += "prompt save warn: %s\n" % res.error
		return false
	return true


## Vision ▸ Send to job j01: the first card's Positive, saved at once.
func set_first_job(text: String) -> bool:
	await load_jobs()
	if not is_inside_tree():
		return false
	for c in jobs_box.get_children():
		if c.is_queued_for_deletion():
			continue
		var pos := c.find_child("Positive", true, false) as TextEdit
		if pos:
			pos.text = text
			if await save_jobs():
				return true
			ForgeApi.notify("The card shows it, but saving failed.", true)
			return false
	ForgeApi.notify("No job card found. Set Jobs to 1 or more on The Mountain.", true)
	return false


func _save_jobs_clicked() -> void:
	var n := jobs.size()
	if await save_jobs():
		log_box.text = "Saved prompt edits for %d job(s).\n" % n
		load_jobs()


# ── Transmute ────────────────────────────────────────────────────────────
func _transmute() -> void:
	if _tx_busy:
		return
	var n := int(rounds.value)
	if n < 2:
		await _transmute_one()
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/rounds/evolve-all", {
		"rounds": n, "jobs_count": int(jobs_spin.value), "master_prompt": master.text if master.text != "" else null,
		"master_negative": negative_value(), "extra": extra.text.strip_edges(),
	})
	if not is_inside_tree():
		return
	if not res.ok:
		tx_status.text = "✗ %s" % res.error.left(80)
		return
	tx_status.text = "⏳ transmuting…"
	_watch_transmute(n)


func _transmute_one() -> void:
	_tx_busy = true
	tx_btn.disabled = true
	log_box.text = "Transmuting job cards via the LLM (the master stays locked)…\n"
	if await _save_guidance():
		log_box.text += "scene rating=%s\n" % UI.meta_of(rating)
	var nj := int(jobs_spin.value)
	evolve_status.text = "Working… Qwen is writing %d job Positive(s)%s. The cards update when it finishes." % [nj, " from the locked master" if master.text.strip_edges() != "" else ""]
	var t0 := Time.get_ticks_msec()
	var res: Dictionary = await ForgeApi.request("POST", "/api/evolve", {
		"master_prompt": master.text if master.text != "" else null, "master_negative": negative_value(),
		"jobs_count": nj, "extra": extra.text.strip_edges(), "round": active_round,
	}, false, 1800.0)
	_tx_busy = false
	if not is_inside_tree():
		return
	tx_btn.disabled = false
	if not res.ok:
		log_box.text += "ERROR: %s\n" % res.error
		evolve_status.text = "Failed: %s — is Qwen up?" % res.error
		return
	var sec := (Time.get_ticks_msec() - t0) / 1000.0
	log_box.text += "Done. from_master=%s · jobs=%s\n" % [str(res.json.get("from_master", false)), str(res.json.get("jobs_count", nj)).trim_suffix(".0")]
	await load_jobs()
	var filled := 0
	for j in jobs:
		if str(j.get("positive", "")).strip_edges().length() > 20:
			filled += 1
	evolve_status.text = "Done in %.1fs — %d/%d job card(s) filled%s. The master is unchanged." % [sec, filled, nj, (" (round tab %d)" % (active_round + 1)) if active_round > 0 else ""]


## A many-round transmute runs on the server: follow it (also after a reopen).
func _watch_transmute(total: int) -> void:
	if _tx_busy:
		return
	_tx_busy = true
	tx_btn.disabled = true
	while is_inside_tree():
		await get_tree().create_timer(2.5).timeout
		var s: Dictionary = await ForgeApi.request("GET", "/api/rounds/evolve-all/status", null, false, 15.0)
		if not is_inside_tree():
			return
		if not s.ok:
			continue
		var t := total if total > 0 else int(s.json.get("total", 1))
		if bool(s.json.get("running", false)):
			tx_status.text = "⏳ round %d/%d… %ss" % [mini(int(s.json.get("current", 0)) + 1, t), t, str(s.json.get("elapsed", "")).trim_suffix(".0")]
			continue
		var err = s.json.get("error")
		tx_status.text = ("✗ %s" % str(err).left(60)) if err else "✓ %d round tab(s) ready" % t
		break
	_tx_busy = false
	tx_btn.disabled = false
	load_jobs()


func _check_transmute() -> void:
	var s: Dictionary = await ForgeApi.request("GET", "/api/rounds/evolve-all/status", null, false, 15.0)
	if is_inside_tree() and s.ok and bool(s.json.get("running", false)):
		tx_status.text = "⏳ reconnecting…"
		_watch_transmute(int(s.json.get("total", 0)))


# ── Queue the run ────────────────────────────────────────────────────────
func run_body() -> Dictionary:
	var box := UI.meta_of(box_opt)
	var ck := UI.meta_of(ckpt)
	var rid := run_id.text.strip_edges()
	var bn := batch_name.text.strip_edges()
	return {
		"instance": box if box != "" else null,
		"balance": balance.button_pressed,
		"hold": false,
		"round": int(start_round.value),
		"rounds": int(rounds.value),
		"run_id": rid if rid != "" else null,
		"dry_run": dry_run.button_pressed,
		"evolve_between": true,
		"image_profile": profile() if profile() != "" else null,
		"checkpoint": ck if ck != "" else null,
		"batch_name": bn if bn != "" else null,
		"extra_lora_names": loras.names(),
		"jobs_per_round": int(jobs_spin.value),
		"images_per_job": images_per_job(),
		"multi_gen": multi_gen.button_pressed,
		"width": int(width_spin.value),
		"height": int(height_spin.value),
		"steps": int(steps_spin.value),
		"cfg": cfg_spin.value,
		"persist_settings": true,
		"face_redraw": false,
	}


func _run() -> void:
	if desk and desk.has_method("hermes_gate"):
		await desk.hermes_gate()
	if not is_inside_tree():
		return
	run_btn.disabled = true
	log_box.text = "Queueing the run…\n"
	if await save_jobs():
		log_box.text += "prompt edits saved\n"
	var body := run_body()
	if not body["dry_run"]:
		var pf: Dictionary = await ForgeApi.request("POST", "/api/preflight", {"profile": body["image_profile"] if body["image_profile"] != null else "illustrious", "checkpoint": body["checkpoint"], "self_heal": true}, false, 300.0)
		if not is_inside_tree():
			return
		if pf.ok:
			for line in pf.json.get("heal_log", []):
				log_box.text += "  ⚕ %s\n" % str(line)
			if str(pf.json.get("profile", "")) != "" and pf.json.get("profile") != body["image_profile"]:
				body["image_profile"] = pf.json["profile"]
				log_box.text += "Self-heal profile → %s\n" % str(pf.json["profile"])
			if not bool(pf.json.get("ready", true)):
				var msgs: PackedStringArray = []
				for msg in pf.json.get("messages", []):
					msgs.append("· " + str(msg))
				if desk and not await desk.confirm("Missing files for this run", "%s\n\nGet them in Settings ▸ Summoning Circle, or run anyway." % "\n".join(msgs), "Run anyway"):
					log_box.text += "Run stopped (missing files).\n"
					run_btn.disabled = false
					return
				log_box.text += "Running anyway.\n"
			else:
				log_box.text += "Preflight OK.\n"
		else:
			log_box.text += "Preflight error (continuing): %s\n" % pf.error
	await _save_guidance()
	var res: Dictionary = await ForgeApi.request("POST", "/api/run-round?background=true", body, false, 300.0)
	if not is_inside_tree():
		return
	run_btn.disabled = false
	if not res.ok:
		log_box.text += "ERROR: %s\n" % res.error
		ForgeApi.notify("Queue failed: %s" % res.error.left(200), true)
		return
	var ahead := int(res.json.get("position", 0))
	log_box.text += "QUEUED as %s · %s images.%s\n" % [str(res.json.get("job_id", "?")), str(res.json.get("total_images", "?")).trim_suffix(".0"), (" %d job(s) ahead in the line." % ahead) if ahead > 0 else ""]
	if res.json.get("checkpoint"):
		log_box.text += "model: %s\n" % str(res.json["checkpoint"])
	ForgeApi.notify("The Mountain run queued", false)
	if desk:
		desk.request_refresh()


func _rebalance() -> void:
	if desk and not await desk.confirm("⚖ Rebalance the line?", "Every WAITING job is unpinned from its box and put on the shared lane, so whichever box frees up first takes it. The running job is left alone. Video jobs stay pinned.", "Rebalance"):
		return
	var res: Dictionary = await ForgeApi.request("POST", "/api/video/queue/rebalance", {}, false, 120.0)
	if not res.ok:
		ForgeApi.notify("Rebalance failed: %s" % res.error, true)
		return
	var sk: int = (res.json.get("skipped", []) as Array).size() if typeof(res.json.get("skipped")) == TYPE_ARRAY else 0
	ForgeApi.notify("%d job(s) now on the shared line%s" % [int(res.json.get("count", 0)), (" · %d left pinned" % sk) if sk else ""], false)
	if desk:
		desk.request_refresh()


## Optional features: Transmute (and its extra direction line) needs the AI writer.
func apply_features() -> void:
	var w := preload("res://scripts/feature_gate.gd").on("writer")
	if tx_btn:
		tx_btn.visible = w
	if extra:
		extra.visible = w
