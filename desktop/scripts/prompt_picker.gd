extends HBoxContainer
## "✍ Prompt style" (same as the web pickers on The Mountain, Storyboard,
## LTX Anim and Text→Video): which Word Forge system prompt the prompt writer
## gets. Picking one switches it for everyone, at once (one active per kind).
## Editing stays in Settings ▸ The Word Forge.

const Art = preload("res://scripts/forge_art.gd")

var kind := "still"           # "still" (scene writer) or "vision" (motion writer)
var picker: OptionButton
var _filling := false
var _sig := ""


func _init(prompt_kind := "still") -> void:
	kind = prompt_kind


func _ready() -> void:
	add_theme_constant_override("separation", 8)
	var l := Label.new()
	l.text = "✍ Prompt style"
	add_child(l)
	picker = OptionButton.new()
	picker.custom_minimum_size = Vector2(220, 0)
	picker.item_selected.connect(_on_pick)
	add_child(picker)
	var h := Label.new()
	h.text = ("what the motion writer is told" if kind == "vision" else "what the scene writer is told") + " · edit in Settings ▸ The Word Forge"
	h.add_theme_color_override("font_color", Art.MUTED)
	h.clip_text = true
	h.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_child(h)


func refresh() -> void:
	var res: Dictionary = await ForgeApi.request("GET", "/api/prompts", null, false, 20.0)
	if not is_inside_tree() or not res.ok:
		return
	fill(res.json.get(kind, {}) if typeof(res.json.get(kind)) == TYPE_DICTIONARY else {})


## sec = {"active": id, "presets": [{"id", "name"}, …]}
func fill(sec: Dictionary) -> void:
	var rows: Array = sec.get("presets", []) if typeof(sec.get("presets")) == TYPE_ARRAY else []
	var active := str(sec.get("active", ""))
	var sig := active
	for p in rows:
		sig += "|%s:%s" % [str(p.get("id", "")), str(p.get("name", ""))]
	if sig == _sig:
		return
	_sig = sig
	_filling = true
	picker.clear()
	for p in rows:
		if typeof(p) != TYPE_DICTIONARY:
			continue
		picker.add_item(str(p.get("name", p.get("id", ""))))
		picker.set_item_metadata(picker.item_count - 1, str(p.get("id", "")))
		if str(p.get("id", "")) == active:
			picker.select(picker.item_count - 1)
	picker.disabled = picker.item_count == 0
	_filling = false


func _on_pick(index: int) -> void:
	if _filling:
		return
	var id := str(picker.get_item_metadata(index))
	var res: Dictionary = await ForgeApi.request("POST", "/api/prompts/active", {"kind": kind, "id": id})
	if res.ok:
		ForgeApi.notify("Prompt style: %s — used from the next prompt it writes" % picker.get_item_text(index), false)
		_sig = ""
	else:
		ForgeApi.notify("Could not switch the prompt style: %s" % res.error, true)
	refresh()
