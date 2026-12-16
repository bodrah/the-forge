extends RefCounted
## Quick Conjure import files: the same rules as the web page (app.js qgParseImport,
## qgNormalize, qgBoxCheck, qgImportRun), so a file queues the same on both.
##
##   .json  {"defaults": {...}, "jobs": [...]} or a plain list (strings or objects)
##   .csv   a header row with field names (needs a "prompt" column), or one prompt per row
##   .txt   blocks split by a line of --- (or ===), else by a blank line, else one
##          prompt per line. "name: value" lines at the top of a block set fields;
##          a block that starts with "defaults:" sets them for the whole file.
##          Lines that start with # are notes and are skipped.
##
## A field a prompt leaves out uses the file's defaults, then the page's setting.
## Every prompt is queued as its OWN job (one /api/quickgen call each).

const Profiles = preload("res://scripts/forge_profiles.gd")

const ALIASES := {
	"prompt": ["prompt", "positive", "text"],
	"negative": ["negative", "negative_prompt"],
	"count": ["count", "images", "image_count"],
	"seed": ["seed"],
	"checkpoint": ["checkpoint", "model", "ckpt"],
	"loras": ["loras", "lora"],
	"character": ["character", "character_name", "folder"],
	"width": ["width"],
	"height": ["height"],
	"size": ["size", "resolution"],
	"steps": ["steps"],
	"cfg": ["cfg"],
	"sampler_name": ["sampler", "sampler_name"],
	"scheduler": ["scheduler", "schedule"],
	"face_redraw": ["face_redraw", "repaint_faces", "face_repaint"],
	"face_strength": ["face_strength"],
	"face_prompt": ["face_prompt", "face_detail_prompt"],
	"face_model": ["face_model", "face_checkpoint"],
	"box": ["box", "machine", "render_box", "gpu_box"],
	"civitai": ["civitai", "civitai_mode", "civitai_rating", "buzz"],
}

## Model families a box must NOT be given (same table as the web page). The rule
## only applies when two or more boxes are enabled: a lone box runs anything.
## Empty by default: every box runs everything. Keyed by the box id from
## Settings > Render boxes. Example: {"box2": {"krea2": "Krea 2 cannot run on this box"}}
static var BOX_BLOCK := {}

## Only used by self_test().
const SAMPLE_BOX_BLOCK := {
	"box2": {"krea2": "Krea 2 cannot run on this box"},
	"local": {"anima": "Anima is kept off this box"},
}


static func _re(pattern: String) -> RegEx:
	var re := RegEx.new()
	re.compile(pattern)
	return re


## Any spelling of a field name -> its one canonical name, or "".
static func canon(key) -> String:
	var k := _re("[\\s-]+").sub(str(key).strip_edges().to_lower(), "_", true)
	for c in ALIASES:
		if k in ALIASES[c]:
			return c
	return ""


static func _int(v):
	if typeof(v) == TYPE_INT or typeof(v) == TYPE_FLOAT:
		return int(v)
	var m := _re("^\\s*(-?\\d+)").search(str(v))
	return int(m.get_string(1)) if m else null


static func _flt(v):
	if typeof(v) == TYPE_INT or typeof(v) == TYPE_FLOAT:
		return float(v)
	var m := _re("^\\s*(-?\\d*\\.?\\d+)").search(str(v))
	return float(m.get_string(1)) if m else null


static func _text(v) -> String:
	return str(v).replace("\r\n", "\n").replace("\r", "\n").strip_edges()


static func _squash(v) -> String:
	return _re("\\s+").sub(str(v), " ", true).strip_edges()


## "name:0.8, other::1, third", or a list of strings / {name, weight}.
## Returns [] for "no LoRAs", null when the field is absent.
static func parse_loras(v):
	if v == null:
		return null
	var toks: Array = []
	if typeof(v) == TYPE_ARRAY:
		toks = v
	else:
		for part in _re("[,;\\n]+").sub(str(v), ",", true).split(","):
			toks.append(part)
	var out: Array = []
	var pair := _re("^(.*?)\\s*(?:::|:|@)\\s*(-?\\d*\\.?\\d+)\\s*$")
	var nothing := _re("(?i)^(none|no|-)$")
	for t in toks:
		if typeof(t) == TYPE_DICTIONARY:
			var n := str(t.get("name", t.get("lora", ""))).strip_edges()
			var w = _flt(t.get("weight", 1.0))
			if n != "":
				out.append({"name": n, "weight": w if w != null else 1.0})
			continue
		var s := ("" if t == null else str(t)).strip_edges()
		if s == "" or nothing.search(s):
			continue
		var m := pair.search(s)
		if m and m.get_string(1) != "":
			out.append({"name": m.get_string(1).strip_edges(), "weight": float(m.get_string(2))})
		else:
			out.append({"name": s, "weight": 1.0})
	return out


## One loose object (any aliases, any value types) -> clean fields. A field that
## is missing stays missing.
static func normalize(raw: Dictionary) -> Dictionary:
	var o := {}
	for k in raw:
		var c := canon(k)
		var v = raw[k]
		if c == "" or v == null or (typeof(v) == TYPE_STRING and v == ""):
			continue
		o[c] = v
	var out := {}
	if o.has("prompt"):
		out["prompt"] = _squash(o["prompt"])
	if o.has("negative"):
		out["negative"] = _text(o["negative"])
	if o.has("count") and _int(o["count"]) != null:
		out["count"] = clampi(_int(o["count"]), 1, 32)
	if o.has("seed") and _int(o["seed"]) != null:
		out["seed"] = _int(o["seed"])
	for k in ["checkpoint", "character", "face_prompt", "face_model", "box"]:
		if o.has(k):
			out[k] = _text(o[k])
	for k in ["sampler_name", "scheduler"]:
		if o.has(k) and _text(o[k]) != "":
			out[k] = _text(o[k]).to_lower()
	for k in ["width", "height", "steps"]:
		if o.has(k) and _int(o[k]) != null:
			out[k] = _int(o[k])
	if o.has("size"):
		var m := _re("(?i)(\\d{3,4})\\s*[x×*]\\s*(\\d{3,4})").search(str(o["size"]))
		if m:
			out["width"] = int(m.get_string(1))
			out["height"] = int(m.get_string(2))
	for k in ["cfg", "face_strength"]:
		if o.has(k) and _flt(o[k]) != null:
			out[k] = _flt(o[k])
	if o.has("face_redraw"):
		out["face_redraw"] = _re("(?i)^(1|true|yes|y|on)$").search(str(o["face_redraw"]).strip_edges()) != null
	if o.has("loras"):
		out["loras"] = parse_loras(o["loras"])
	if o.has("civitai") and civitai_mode(o["civitai"]) != "":
		out["civitai"] = civitai_mode(o["civitai"])
	return out


## "nsfw" = yellow Buzz, "sfw" = blue and green Buzz, "" = the Queue page's switch.
static func civitai_mode(v) -> String:
	var s := str(v).strip_edges().to_lower()
	if s in ["nsfw", "yellow", "mature"]:
		return "nsfw"
	return "sfw" if s in ["sfw", "blue", "green"] else ""


## Prompt over file defaults. A missing field falls through; loras [] means none.
static func merge(defaults: Dictionary, item: Dictionary) -> Dictionary:
	var out := defaults.duplicate(true)
	for k in item:
		if item[k] != null:
			out[k] = item[k]
	return out


static func parse_csv(text: String) -> Array:
	var rows: Array = []
	var row: Array = []
	var cell := ""
	var quoted := false
	var i := 0
	while i < text.length():
		var c := text[i]
		if quoted:
			if c == "\"" and i + 1 < text.length() and text[i + 1] == "\"":
				cell += "\""
				i += 1
			elif c == "\"":
				quoted = false
			else:
				cell += c
		elif c == "\"":
			quoted = true
		elif c == ",":
			row.append(cell)
			cell = ""
		elif c == "\n":
			row.append(cell)
			rows.append(row)
			row = []
			cell = ""
		elif c != "\r":
			cell += c
		i += 1
	if cell != "" or not row.is_empty():
		row.append(cell)
		rows.append(row)
	var out: Array = []
	for r in rows:
		for x in r:
			if str(x).strip_edges() != "":
				out.append(r)
				break
	return out


## Split `text` wherever `re` matches (RegEx has no split of its own).
static func _split(text: String, re: RegEx) -> Array:
	var out: Array = []
	var at := 0
	for m in re.search_all(text):
		out.append(text.substr(at, m.get_start() - at))
		at = m.get_end()
	out.append(text.substr(at))
	return out


## A file's text -> {ok, error, items, defaults, warns}. items are normalized.
static func parse_import(file_name: String, raw_text: String) -> Dictionary:
	var name := file_name.to_lower()
	var text := raw_text.trim_prefix("﻿").replace("\r\n", "\n").replace("\r", "\n")
	var raw_items: Array = []
	var defaults := {}
	if name.ends_with(".json"):
		var json := JSON.new()
		if json.parse(text) != OK:
			return _fail("That file is not valid JSON (line %d: %s)." % [json.get_error_line(), json.get_error_message()])
		var data = json.data
		var list = data
		if typeof(data) == TYPE_DICTIONARY:
			if typeof(data.get("defaults")) == TYPE_DICTIONARY:
				defaults = normalize(data["defaults"])
			list = data.get("jobs", data.get("prompts", null))
		if typeof(list) != TYPE_ARRAY:
			return _fail("The JSON must be a list of prompts, or {\"defaults\": {...}, \"jobs\": [...]}.")
		for it in list:
			if typeof(it) == TYPE_STRING:
				raw_items.append({"prompt": it})
			elif typeof(it) == TYPE_DICTIONARY:
				raw_items.append(it)
	elif name.ends_with(".csv"):
		var rows := parse_csv(text)
		if rows.is_empty():
			return _fail("The CSV is empty.")
		var head: Array = []
		for h in rows[0]:
			head.append(canon(h))
		var has_head := "prompt" in head
		for r_i in range(1 if has_head else 0, rows.size()):
			var r: Array = rows[r_i]
			var o := {}
			if has_head:
				for i in head.size():
					if head[i] != "" and i < r.size():
						o[head[i]] = r[i]
			else:
				o["prompt"] = r[0]
			raw_items.append(o)
	else:
		var kept: PackedStringArray = []
		for ln in text.split("\n"):
			if not _re("^\\s*#").search(ln):
				kept.append(ln)
		var body := "\n".join(kept)
		var blocks: Array = []
		var rule := _re("(?m)^[ \\t]*(?:-{3,}|={3,})[ \\t]*$")
		if rule.search(body):
			blocks = _split(body, rule)
		elif _re("\\n\\s*\\n").search(body.strip_edges()):
			blocks = _split(body.strip_edges(), _re("\\n\\s*\\n"))
		else:
			blocks = Array(body.split("\n"))
		var field := _re("^\\s*([A-Za-z_ -]+?)\\s*[:=]\\s*(.*)$")
		for blk in blocks:
			var o := {}
			var rest: Array = []
			var is_defaults := false
			for ln in str(blk).split("\n"):
				var m := field.search(ln)
				var started := false
				for x in rest:
					if str(x).strip_edges() != "":
						started = true
						break
				var key := m.get_string(1).strip_edges().to_lower() if m else ""
				var c := canon(m.get_string(1)) if m else ""
				if m and not started and key == "defaults":
					is_defaults = true
				elif m and not started and c != "":
					# Only known field names at the top of a block are fields; a
					# prompt line that merely holds "word:" stays prompt text.
					if c == "prompt":
						rest.append(m.get_string(2))
					else:
						o[c] = m.get_string(2)
				else:
					rest.append(ln)
			var prompt_text := _squash(" ".join(PackedStringArray(rest)))
			if is_defaults:
				defaults = merge(defaults, normalize(o))
				continue
			if prompt_text != "":
				o["prompt"] = prompt_text
			if not o.is_empty():
				raw_items.append(o)
	var items: Array = []
	var warns: Array = []
	for r in raw_items:
		var n := normalize(r)
		if str(n.get("prompt", "")) == "":
			if not ("an entry with no prompt was skipped" in warns):
				warns.append("an entry with no prompt was skipped")
			continue
		items.append(n)
	if items.is_empty():
		return {"ok": false, "error": "No prompts found in %s." % file_name, "items": [], "defaults": defaults, "warns": warns}
	return {"ok": true, "error": "", "items": items, "defaults": defaults, "warns": warns}


static func _fail(message: String) -> Dictionary:
	return {"ok": false, "error": message, "items": [], "defaults": {}, "warns": []}


## "main-pc" / "box2" / a box id or name -> a box id, or "" if there is no such box.
static func box_id(text: String, instances: Array) -> String:
	var t := text.strip_edges().to_lower()
	if t == "":
		return ""
	for b in instances:
		if str(b.get("id", "")).to_lower() == t:
			return str(b["id"])
	for b in instances:
		if str(b.get("name", "")).to_lower().find(t) >= 0:
			return str(b["id"])
	return "" if not instances.is_empty() else t   # box list not loaded yet: trust the text


## Why this box refuses this model family, or "".
static func block_reason(box: String, profile: String, instances: Array) -> String:
	if box == "" or profile == "":
		return ""
	var enabled := 0
	for b in instances:
		if b.get("enabled", true):
			enabled += 1
	if enabled < 2:
		return ""
	return str((BOX_BLOCK.get(box, {}) as Dictionary).get(profile, ""))


## Which box runs one prompt, and whether that box may run it.
## page_box = the box this prompt goes to when it names none ("" = shared line).
static func box_check(item: Dictionary, page: Dictionary, instances: Array, arch_by_name: Dictionary) -> Dictionary:
	var ck := str(item.get("checkpoint", page.get("checkpoint", "")))
	var profile := Profiles.profile_of(ck, arch_by_name) if ck != "" else ""
	var explicit := str(item.get("box", "")) != ""
	var box := box_id(str(item["box"]), instances) if explicit else str(page.get("box", ""))
	var blocked := ""
	if explicit and box == "":
		blocked = "no box called \"%s\"" % item["box"]
	else:
		blocked = block_reason(box, profile, instances)
	return {"box": box, "profile": profile, "explicit": explicit, "blocked": blocked}


## The /api/quickgen body for one prompt: the prompt's own fields, then the
## page's. A prompt on a DIFFERENT model gets that family's usual CFG unless the
## file sets one (Krea 2 wants 1, the rest 4).
## page keys: checkpoint negative character width height steps cfg count seed
##            loras instance balance
static func body_for(item: Dictionary, page: Dictionary, check: Dictionary, arch_by_name: Dictionary, jail: bool) -> Dictionary:
	var page_ck := str(page.get("checkpoint", ""))
	var ck := str(item.get("checkpoint", page_ck))
	var profile := Profiles.profile_of(ck, arch_by_name) if ck != "" else ""
	var other_model := item.has("checkpoint") and str(item["checkpoint"]) != "" and str(item["checkpoint"]) != page_ck
	var cfg = item.get("cfg", null)
	if cfg == null:
		cfg = Profiles.cfg_for(profile) if (other_model and profile != "") else page.get("cfg", null)
	# Sampler / scheduler: the prompt's own, else (another model) that family's
	# default, else the page's.
	var pair: Array = Profiles.sampling_for(profile) if (other_model and profile != "") else []
	var sampler = item.get("sampler_name", null)
	if sampler == null:
		sampler = pair[0] if pair.size() == 2 else page.get("sampler_name", null)
	var scheduler = item.get("scheduler", null)
	if scheduler == null:
		scheduler = pair[1] if pair.size() == 2 else page.get("scheduler", null)
	var instance := str(check.get("box", ""))
	if instance == "":
		instance = str(page.get("instance", ""))
	var loras = item.get("loras", null)
	if loras == null:
		loras = page.get("loras", [])
	var seed = item.get("seed", null)
	if seed == null:
		seed = page.get("seed", null)
	return {
		"instance": instance if instance != "" else null,
		# Face repaint is retired here (the user's call, 2026-12-01): a file that
		# asks for it is still queued, just without the repaint.
		"face_redraw": false,
		"face_strength": null,
		"face_prompt": null,
		"face_checkpoint": null,
		# A prompt with its own box is PINNED there: load balance must not move it.
		"balance": false if check.get("explicit", false) else bool(page.get("balance", false)),
		"jail": jail,
		"positive": str(item.get("prompt", "")),
		"negative": str(item.get("negative", page.get("negative", ""))),
		"checkpoint": ck if ck != "" else null,
		"image_profile": profile if profile != "" else null,
		"cfg": cfg,
		"sampler_name": sampler,
		"scheduler": scheduler,
		"steps": item.get("steps", page.get("steps", null)),
		"width": item.get("width", page.get("width", null)),
		"height": item.get("height", page.get("height", null)),
		"character_name": str(item.get("character", page.get("character", ""))),
		"count": int(item.get("count", page.get("count", 1))),
		"lora_names": _lora_names(loras),
		"seed": seed,
		"civitai": item.get("civitai", page.get("civitai", null)),
	}


## The short preview shown before anything is queued: counts only, at most 4
## short lines, whatever the size of the file (the user does not want the
## prompts listed, and a long list pushed the buttons off the screen).
static func summary(file_name: String, items: Array, checks: Array, page: Dictionary, warns: Array, box_names: Dictionary) -> String:
	var per := int(page.get("count", 1))
	var images := 0
	var blocked := 0
	var per_box := {}
	for i in items.size():
		var c: Dictionary = checks[i]
		if str(c.get("blocked", "")) != "":
			blocked += 1
			continue
		images += int(items[i].get("count", per))
		var box := str(c.get("box", ""))
		var label := str(box_names.get(box, box)) if box != "" else "the page box"
		per_box[label] = int(per_box.get(label, 0)) + 1
	var lines: PackedStringArray = []
	lines.append("%s: %d prompt(s) = %d image(s)." % [_clip(file_name, 60), items.size() - blocked, images])
	if per_box.size() > 1:
		var bits: PackedStringArray = []
		for k in per_box:
			bits.append("%d → %s" % [per_box[k], k])
		lines.append("Boxes: " + " · ".join(bits))
	if blocked:
		lines.append("%d prompt(s) are blocked by the box rules and will be skipped." % blocked)
	if not warns.is_empty():
		lines.append("⚠ %d note(s): some model or LoRA names are not in this page's lists." % warns.size())
	return "\n".join(lines)


static func _unique(items: Array, key: String) -> Array:
	var out: Array = []
	for it in items:
		var v := str(it.get(key, ""))
		if v != "" and not (v in out):
			out.append(v)
	return out


static func _clip(s: String, most := 90) -> String:
	return s if s.length() <= most else s.substr(0, most) + "…"


## Names in the file that this page has never heard of (never blocks: the
## Forge may know names the page has not listed).
static func name_warnings(items: Array, known_models: Array, known_loras: Array) -> Array:
	var warns: Array = []
	var ck_seen := {}
	var lo_seen := {}
	var models := {}
	for m in known_models:
		models[str(m).to_lower()] = true
	var loras := {}
	for l in known_loras:
		loras[_bare(str(l))] = true
	for it in items:
		var ck := str(it.get("checkpoint", ""))
		if ck != "" and not models.is_empty() and not models.has(ck.to_lower()):
			ck_seen[ck] = int(ck_seen.get(ck, 0)) + 1
		for l in (it.get("loras", []) if it.get("loras", []) != null else []):
			if not loras.is_empty() and not loras.has(_bare(str(l["name"]))):
				lo_seen[l["name"]] = int(lo_seen.get(l["name"], 0)) + 1
	for k in ck_seen:
		warns.append("model \"%s\" is not in this page's model list (%d prompt(s))" % [k, ck_seen[k]])
	for k in lo_seen:
		warns.append("LoRA \"%s\" is not in the current LoRA list (%d prompt(s))" % [k, lo_seen[k]])
	return warns


static func _bare(name: String) -> String:
	return _re("(?i)\\.(safetensors|pt|ckpt)$").sub(name.replace("\\", "/").get_file(), "").to_lower()


## The template file the "Download a template" button saves (same as the web).
static func template_text() -> String:
	return JSON.stringify({
		"defaults": {
			"checkpoint": "krea_2_anime_v1.4_fp8.safetensors",
			"loras": [{"name": "gothgirlface-krea-2-base-epoch-10", "weight": 1}],
			"character": "MyCharacter",
			"negative": "lowres, blurry, watermark",
			"width": 896, "height": 1152, "steps": 8, "cfg": 1,
			"sampler": "euler", "scheduler": "simple",
			"count": 1, "face_redraw": false,
		},
		"jobs": [
			{"prompt": "FIRST PROMPT: write the whole prompt here"},
			{"prompt": "SECOND PROMPT, with its own settings", "count": 3, "seed": 12345, "loras": [{"name": "another-lora", "weight": 0.7}]},
			{"prompt": "THIRD PROMPT, no LoRA, other folder", "loras": [], "character": "OtherFolder", "size": "832x1216"},
		],
	}, "  ", false)


static func _lora_names(v) -> Array:
	var out: Array = []
	for entry in _lora_entries(v):
		out.append("%s::%s" % [entry["name"], _weight_text(float(entry["weight"]))])
	return out


static func _lora_entries(v) -> Array:
	var parsed = parse_loras(v)
	return parsed if parsed != null else []


static func _weight_text(w: float) -> String:
	var s := "%0.3f" % w
	while s.find(".") >= 0 and (s.ends_with("0") or s.ends_with(".")):
		s = s.substr(0, s.length() - 1)
	return s


static func page_from_form(checkpoint: String, negative: String, character_name: String, width: int, height: int, steps: int, cfg: float, count: int, loras: Array, sampler := "", scheduler := "") -> Dictionary:
	return {
		"sampler_name": sampler if sampler != "" else null,
		"scheduler": scheduler if scheduler != "" else null,
		"checkpoint": checkpoint,
		"negative": negative,
		"character_name": character_name,
		"width": width,
		"height": height,
		"steps": steps,
		"cfg": cfg,
		"count": count,
		"seed": null,
		"lora_names": _lora_names(loras),
	}


static func self_test() -> String:
	# The shipped table is empty, so the box tests use a sample table.
	var saved := BOX_BLOCK
	BOX_BLOCK = SAMPLE_BOX_BLOCK
	var result := _self_test_body()
	BOX_BLOCK = saved
	return result


static func _self_test_body() -> String:
	var json_text := JSON.stringify({
		"defaults": {"checkpoint": "a.safetensors", "loras": [{"name": "amber", "weight": 0.8}], "character": "Amber", "cfg": 1, "count": 1},
		"jobs": [
			{"prompt": "one"},
			{"Positive": "two", "images": 3, "Resolution": "1280×800", "loras": []},
			{"prompt": ""},
			"four as a plain string",
		],
	})
	var parsed := parse_import("file.json", json_text)
	if not parsed.ok:
		return "json import failed: %s" % parsed.error
	var items: Array = parsed["items"]
	if items.size() != 3 or parsed["warns"].size() != 1:
		return "json: expected 3 items and 1 warning, got %d / %d" % [items.size(), parsed["warns"].size()]
	var first := merge(parsed["defaults"], items[0])
	if first["checkpoint"] != "a.safetensors" or str(_lora_names(first["loras"])) != str(["amber::0.8"]):
		return "json defaults not applied: %s" % str(first)
	var second := merge(parsed["defaults"], items[1])
	if second["prompt"] != "two" or int(second["count"]) != 3 or int(second["width"]) != 1280 or int(second["height"]) != 800:
		return "json aliases / size × not applied: %s" % str(second)
	if (second["loras"] as Array).size() != 0:
		return "empty loras should clear the defaults"
	var csv := parse_import("p.csv", "prompt,count,size,loras\n\"a, with comma\",2,832x1216,\"x:0.5; y\"\nsecond,,,\n")
	if not csv.ok or csv["items"].size() != 2:
		return "csv import: %s" % str(csv)
	var c0: Dictionary = csv["items"][0]
	if c0["prompt"] != "a, with comma" or int(c0["count"]) != 2 or str(_lora_names(c0["loras"])) != str(["x::0.5", "y::1"]):
		return "csv row wrong: %s" % str(c0)
	var txt := parse_import("p.txt", "# a note\ndefaults:\ncheckpoint: k.safetensors\n---\ncount: 2\nfirst prompt\nstill first, with a word: colon\n---\nbox: box2\nsecond prompt\n")
	if not txt.ok or txt["items"].size() != 2:
		return "txt import: %s" % str(txt)
	if txt["defaults"].get("checkpoint", "") != "k.safetensors" or int(txt["items"][0]["count"]) != 2:
		return "txt fields: %s" % str(txt)
	if txt["items"][0]["prompt"] != "first prompt still first, with a word: colon":
		return "txt prompt: %s" % txt["items"][0]["prompt"]
	var lines := parse_import("p.txt", "one\ntwo\nthree")
	if lines["items"].size() != 3:
		return "one prompt per line"
	var boxes := [{"id": "local", "name": "main-pc", "enabled": true}, {"id": "box2", "name": "box2", "enabled": true}]
	var page := {"checkpoint": "nova.safetensors", "cfg": 4.0, "count": 1, "steps": 12, "width": 832, "height": 1216, "negative": "", "character": "", "loras": [], "box": "local", "instance": "local", "balance": false}
	var krea := {"prompt": "k", "checkpoint": "krea2_x.safetensors", "box": "box2"}
	var chk := box_check(krea, page, boxes, {})
	if chk["blocked"] == "" or not chk["explicit"]:
		return "krea 2 on box2 was not blocked: %s" % str(chk)
	if box_check({"prompt": "a", "checkpoint": "anima_x.safetensors"}, page, boxes, {})["blocked"] == "":
		return "anima on the page box (main-pc) was not blocked"
	if box_check({"prompt": "a", "checkpoint": "anima_x.safetensors"}, page, [boxes[0]], {})["blocked"] != "":
		return "a lone box must run anything"
	if box_check({"prompt": "a", "box": "nowhere"}, page, boxes, {})["blocked"] == "":
		return "unknown box was not refused"
	var body := body_for({"prompt": "k", "checkpoint": "krea2_x.safetensors"}, page, {"box": "", "explicit": false}, {}, false)
	if float(body["cfg"]) != 1.0:
		return "another model did not get its family CFG: %s" % str(body["cfg"])
	if str(body["sampler_name"]) != "euler" or str(body["scheduler"]) != "simple":
		return "another model did not get its family sampler/scheduler: %s %s" % [body["sampler_name"], body["scheduler"]]
	var own := body_for({"prompt": "k", "checkpoint": "krea2_x.safetensors", "scheduler": "karras"}, page, {"box": "", "explicit": false}, {}, false)
	if str(own["scheduler"]) != "karras":
		return "a prompt's own scheduler was not kept: %s" % str(own["scheduler"])
	if str(normalize({"prompt": "p", "Schedule": "Beta", "sampler": "DPMPP_2M"}).get("scheduler", "")) != "beta":
		return "the scheduler field of an import was not read"
	var same := body_for({"prompt": "n"}, page.merged({"sampler_name": "heun", "scheduler": "karras"}), {"box": "", "explicit": false}, {}, true)
	if str(same["scheduler"]) != "karras" or str(same["sampler_name"]) != "heun":
		return "the page's sampler/scheduler was not used: %s %s" % [same["sampler_name"], same["scheduler"]]
	if float(same["cfg"]) != 4.0 or same["jail"] != true or same["instance"] != "local":
		return "page values not used: %s" % str(same)
	var pinned := body_for({"prompt": "n", "box": "box2"}, page.merged({"balance": true}), {"box": "box2", "explicit": true}, {}, false)
	if pinned["balance"] != false or pinned["instance"] != "box2":
		return "a prompt with its own box must be pinned: %s" % str(pinned)
	if name_warnings([{"prompt": "p", "checkpoint": "nope.safetensors", "loras": [{"name": "ghost", "weight": 1}]}], ["a.safetensors"], ["real"]).size() != 2:
		return "unknown names were not reported"
	if JSON.parse_string(template_text()) == null:
		return "template is not JSON"
	# A huge file still gets a short preview: counts only, never the prompts.
	var many: Array = []
	var many_checks: Array = []
	var many_warns: Array = []
	for i in 500:
		many.append({"prompt": "a long prompt number %d with lots of words in it" % i, "checkpoint": "m%d.safetensors" % i, "loras": [{"name": "l%d" % i, "weight": 1}]})
		many_checks.append({"box": "box2" if i % 2 else "local", "blocked": "Krea 2 cannot run on this box" if i < 7 else ""})
		many_warns.append("LoRA \"l%d\" is not in the current LoRA list (1 prompt(s))" % i)
	var short := summary("big.json", many, many_checks, {"count": 2}, many_warns, {"local": "main-pc", "box2": "box2"})
	if short.split("\n").size() > 4 or short.length() > 400 or short.find("long prompt") >= 0:
		return "import preview is not short (%d lines, %d chars)" % [short.split("\n").size(), short.length()]
	if short.find("493 prompt(s) = 986 image(s)") < 0 or short.find("7 prompt(s) are blocked") < 0:
		return "import preview counts: %s" % short
	var Profiles2 = load("res://scripts/forge_profiles.gd")
	if Profiles2.infer("krea2MatureX_fp8.safetensors") != "krea2" or Profiles2.cfg_for("krea2") != 1.0 or Profiles2.cfg_for("illustrious") != 4.0:
		return "profile rules"
	if JSON.stringify({"seed": null, "n": 1}).find("null") < 0:
		return "JSON dropped null"
	return ""
