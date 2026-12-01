extends VBoxContainer
## Shared LoRA picker: filter box, list of LoRAs for the chosen model's family,
## and one chip per picked LoRA with its weight. `changed` fires on every edit.

signal changed

const Profiles = preload("res://scripts/forge_profiles.gd")
const ImportFile = preload("res://scripts/qg_import.gd")

var loras: Array = []      # [{name, weight}]
var _catalog: Array = []
var _gen := 0
var filter: LineEdit
var list: ItemList
var chips: VBoxContainer


func _ready() -> void:
	add_theme_constant_override("separation", 4)
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	add_child(row)
	filter = LineEdit.new()
	filter.placeholder_text = "Filter LoRAs"
	filter.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	filter.text_changed.connect(func(_t): _fill())
	row.add_child(filter)
	var add := Button.new()
	add.text = "Add LoRA"
	add.pressed.connect(func():
		var sel := list.get_selected_items()
		if not sel.is_empty():
			add_lora(str(list.get_item_metadata(sel[0])))
	)
	row.add_child(add)
	list = ItemList.new()
	list.custom_minimum_size = Vector2(0, 110)
	list.item_activated.connect(func(i): add_lora(str(list.get_item_metadata(i))))
	add_child(list)
	chips = VBoxContainer.new()
	add_child(chips)


## Read the LoRAs that fit this model (same rule as the Conjure page).
func load_for(checkpoint: String, arch: Dictionary, instance_query := "") -> void:
	_gen += 1
	var gen := _gen
	var family := Profiles.lora_profile(checkpoint, arch, "auto")
	var res: Dictionary = await ForgeApi.request("GET", "/api/loras/local?profile=%s%s&refresh=1" % [family.uri_encode(), instance_query], null, false, 40.0)
	if not is_inside_tree() or gen != _gen or not res.ok:
		return
	var rows: Array = res.json.get("compatible", [])
	if rows.is_empty():
		rows = res.json.get("loras", [])
	set_catalog(rows)


func set_catalog(rows: Array) -> void:
	_catalog.clear()
	for r in rows:
		var n := str(r.get("name", r.get("filename", ""))) if typeof(r) == TYPE_DICTIONARY else str(r)
		if n != "":
			_catalog.append(n)
	_fill()


func _fill() -> void:
	list.clear()
	var needle := filter.text.strip_edges().to_lower()
	for n in _catalog:
		if needle != "" and n.to_lower().find(needle) < 0:
			continue
		list.add_item(n)
		list.set_item_metadata(list.item_count - 1, n)
		if list.item_count >= 300:
			break


func add_lora(lora_name: String, weight := 1.0) -> void:
	if lora_name == "":
		return
	for l in loras:
		if str(l.get("name", "")) == lora_name:
			return
	loras.append({"name": lora_name, "weight": weight})
	_render()
	changed.emit()


func set_loras(v) -> void:
	loras = v.duplicate(true) if typeof(v) == TYPE_ARRAY else []
	_render()


## "name::weight" strings, the form every Forge route takes.
func names() -> Array:
	return ImportFile._lora_names(loras)


func _render() -> void:
	for child in chips.get_children():
		chips.remove_child(child)
		child.queue_free()
	for i in loras.size():
		var row := HBoxContainer.new()
		var label := Label.new()
		label.text = "🧩 " + str(loras[i].get("name", ""))
		label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		label.clip_text = true
		row.add_child(label)
		var w := SpinBox.new()
		w.min_value = -2
		w.max_value = 2
		w.step = 0.05
		w.rounded = false
		w.value = float(loras[i].get("weight", 1.0))
		w.value_changed.connect(func(v: float):
			loras[i]["weight"] = v
			changed.emit()
		)
		row.add_child(w)
		var x := Button.new()
		x.text = "✖"
		x.pressed.connect(func():
			loras.remove_at(i)
			_render()
			changed.emit()
		)
		row.add_child(x)
		chips.add_child(row)
