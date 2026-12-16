extends RefCounted
## Browser-side gallery filters from The Forge web UI.
## The server list is fetched once; these narrow it locally.

static var _patterns := {}


static func self_test() -> String:
	var still := {
		"rel_path": "Amber/2026-01-02/run_20260102_010203_a.png",
		"filename": "run_20260102_010203_a.png",
		"display_name": "Amber portrait",
		"run_id": "run-a",
		"instance": "gpu-a",
		"meta": {
			"batch_name": "Night",
			"checkpoint": "models/amber.safetensors",
			"character_name": "Amber",
			"category": "SFW",
			"positive": "green eyes in the hall",
			"seed": 42,
		},
	}
	var video := {
		"rel_path": "Amber/y.mp4",
		"filename": "y.mp4",
		"display_name": "clip",
		"meta": {"category": "NSFW"},
	}
	var backup := {
		"rel_path": "Amber/a.pre_face.png",
		"filename": "a.pre_face.png",
		"display_name": "backup",
		"meta": {},
	}
	var older := {
		"rel_path": "Amber/2025-12-01/run_20251201_080000_b.png",
		"filename": "b.png",
		"display_name": "zeta",
		"run_id": "run-b",
		"meta": {"batch_name": "Day", "character_name": "Amber", "category": "SFW"},
	}
	var raw_still := {
		"rel_path": "clip_00001_.webp",
		"filename": "clip_00001_.webp",
		"display_name": "raw",
	}
	var anim := {
		"rel_path": "clip_anim.webp",
		"filename": "clip_anim.webp",
		"display_name": "anim",
		"webp": true,
	}
	var mp4 := {
		"rel_path": "clip_anim.mp4",
		"filename": "clip_anim.mp4",
		"display_name": "mp4",
	}
	var items := [still, video, backup, older, raw_still, anim, mp4]
	var base := _state()
	var got: Dictionary = prepare(items, [], base)
	if got.shown.size() != 3:
		return "default pool %d" % got.shown.size()
	if got.shown[0] != still:
		return "newest was not first"
	base["q"] = "green eyes"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != still:
		return "prompt search missed"
	base["q"] = "amber -portrait"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != older:
		return "exclude search %d" % got.shown.size()
	base["q"] = "\"green eyes\""
	got = prepare(items, [], base)
	if got.shown.size() != 1:
		return "quoted search"
	base = _state()
	base["batch"] = "Night"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != still:
		return "batch filter"
	base = _state()
	base["model"] = "models/amber.safetensors"
	got = prepare(items, [], base)
	if got.shown.size() != 1:
		return "model filter"
	base = _state()
	base["character"] = "Amber"
	got = prepare(items, [], base)
	if got.shown.size() != 2:
		return "character filter %d" % got.shown.size()
	base = _state()
	base["category"] = "NSFW"
	base["mtype"] = "video"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != video:
		return "rating and type"
	base = _state()
	base["from"] = "2026-01-01"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != still:
		return "date from"
	base = _state()
	base["face"] = "pre"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != backup:
		return "pre face"
	base = _state()
	base["run"] = "run-b"
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != older:
		return "run filter"
	base = _state()
	base["boxes_all"] = false
	base["boxes_on"] = ["gpu-a"]
	got = prepare(items, [], base)
	if got.shown.size() != 1 or got.shown[0] != still:
		return "box filter %d" % got.shown.size()
	base = _state()
	base["sort"] = "name"
	got = prepare(items, [], base)
	if str(got.shown[0].get("display_name")) != "Amber portrait":
		return "name sort %s" % str(got.shown[0].get("display_name"))
	base = _state()
	base["show_videos"] = true
	got = prepare(items, [], base)
	var names: PackedStringArray = PackedStringArray()
	for row in got.shown:
		names.append(str(row.get("filename", "")))
	if names.has("clip_anim.mp4"):
		return "clip dedupe kept %s" % " ".join(names)
	if not names.has("clip_00001_.webp"):
		return "numbered webp still was dropped"
	if not names.has("clip_anim.webp"):
		return "clip dedupe dropped the webp"
	if not names.has("y.mp4"):
		return "show videos dropped a real clip"
	return ""


static func _state() -> Dictionary:
	return {
		"q": "",
		"batch": "",
		"model": "",
		"character": "",
		"category": "",
		"mtype": "",
		"from": "",
		"to": "",
		"sort": "new",
		"face": "post",
		"show_videos": false,
		"run": "",
		"boxes_all": true,
		"boxes_on": [],
	}


## The regular expressions are made once, before a worker thread can ask for
## them: two threads must never add to the same table.
const PATTERNS := [
	"(^|/)ltx(/|_)", "-?\"[^\"]*\"|\\S+", "^\\d{4}-\\d{2}-\\d{2}",
	"(?:^|/)(\\d{4}-\\d{2}-\\d{2})(?:/|$)", "run_(\\d{4})(\\d{2})(\\d{2})_",
	"__edit_(\\d{6})(?:\\.|$)", "(?:^|/)(\\d{4})-(\\d{2})-(\\d{2})(?:/|$)",
	"run_(\\d{8})_(\\d{6})(?:_(\\d{3}))?",
	"^(.*?)(?:_anim|_\\d{5}_)\\.(mp4|webm|mkv|mov|webp)$", "_anim\\.[a-z0-9]+$",
	"\\.pre_face\\.[a-z0-9]+$",
]
## The only facts the list needs. The rest (prompts ...) stays on the Forge, and
## in "__hay" for the search box: 26,000 full rows took gigabytes of memory.
const KEEP_META := ["batch_name", "checkpoint", "character_name", "category", "seed", "created_at", "kind", "size", "frames", "fps"]


static func warm() -> void:
	for p in PATTERNS:
		_re(p)


## Work out, once per picture, everything the filters and the sort ask for.
## Reading a list that went through here changes nothing in it, so a worker
## thread and the window can use the same rows at the same time.
static func index(items: Array) -> void:
	for item in items:
		if typeof(item) == TYPE_DICTIONARY and not item.has("__stamp"):
			index_one(item)


static func index_one(item: Dictionary) -> void:
	var meta := _meta(item)
	haystack(item)
	item["__video"] = is_video(item)
	item["__pre"] = _is_pre_face(item)
	item["__clip"] = _clip_key(item)
	item["__date"] = item_date(item)
	item["__run"] = _text(item.get("run_id", ""))
	var box := _text(item.get("instance", item.get("box", "")))
	item["__box"] = box if box != "" else "__default__"
	item["__batch"] = _text(meta.get("batch_name", ""))
	item["__model"] = _text(meta.get("checkpoint", ""))
	item["__char"] = _text(meta.get("character_name", ""))
	item["__cat"] = _text(meta.get("category", "")).to_upper()
	item["__stamp"] = item_stamp(item)
	var slim := {}
	for key in KEEP_META:
		if meta.has(key):
			slim[key] = meta[key]
	item["meta"] = slim


static func prepare(items: Array, webp: Array, state: Dictionary) -> Dictionary:
	index(items)
	index(webp)
	var run := str(state.get("run", ""))
	var every_box := bool(state.get("boxes_all", true))
	var allowed: Array = state.get("boxes_on", [])
	var face := str(state.get("face", "post"))
	var want_video := bool(state.get("show_videos", false)) or str(state.get("mtype", "")) == "video"
	var clips := false
	var pool: Array = []
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		if run != "" and item["__run"] != run:
			continue
		if not every_box and not allowed.has(item["__box"]):
			continue
		if face != "all" and item["__pre"] != (face == "pre"):
			continue
		if item["__video"] and not want_video:
			continue
		if item["__clip"] != "":
			clips = true
		pool.append(item)
	if bool(state.get("show_videos", false)):
		for extra in webp:
			if typeof(extra) == TYPE_DICTIONARY:
				pool.append(extra)
				clips = true
	if clips:
		pool = _dedupe_clips(pool)
	var total := pool.size()
	var shown := _narrow(pool, state)
	return {"shown": shown, "total": total}


static func is_video(item: Dictionary) -> bool:
	if item.has("__video"):
		return item["__video"]
	var meta := _meta(item)
	if str(meta.get("kind", "")) == "ltx_i2v_animated_webp":
		return true
	if int(meta.get("frames", 0)) > 1:
		return true
	var posix := _raw_path(item).replace("\\", "/").to_lower()
	if posix.ends_with(".mp4") or posix.ends_with(".webm") or posix.ends_with(".mkv") or posix.ends_with(".mov"):
		return true
	if posix.ends_with("_anim.webp"):
		return true
	return _re("(^|/)ltx(/|_)").search(posix) != null


## What the drop-down lists offer, in one pass over the pictures.
static func facets(items: Array, state: Dictionary) -> Dictionary:
	index(items)
	var run := str(state.get("run", ""))
	var every_box := bool(state.get("boxes_all", true))
	var allowed: Array = state.get("boxes_on", [])
	var runs := {}
	var batch := {}
	var model := {}
	var who := {}
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		runs[item["__run"]] = true
		if run != "" and item["__run"] != run:
			continue
		if not every_box and not allowed.has(item["__box"]):
			continue
		batch[item["__batch"]] = true
		model[item["__model"]] = true
		who[item["__char"]] = true
	var run_list := _names(runs)
	run_list.reverse()
	var by_name := func(a, b): return str(a).naturalnocasecmp_to(str(b)) < 0
	var out := {"run": run_list, "batch": _names(batch), "model": _names(model), "character": _names(who)}
	for key in ["batch", "model", "character"]:
		(out[key] as Array).sort_custom(by_name)
	return out


static func _names(seen: Dictionary) -> Array:
	seen.erase("")
	var out: Array = seen.keys()
	out.sort()
	return out


static func _narrow(pool: Array, state: Dictionary) -> Array:
	var query := parse_query(str(state.get("q", "")).to_lower())
	var want: Array = query.want
	var blocked: Array = query.not
	var kind := str(state.get("mtype", ""))
	var batch := str(state.get("batch", ""))
	var model := str(state.get("model", ""))
	var who := str(state.get("character", ""))
	var category := str(state.get("category", "")).to_upper()
	var start := str(state.get("from", ""))
	var finish := str(state.get("to", ""))
	var words := want.size() + blocked.size() > 0
	var out: Array = pool
	if words or (kind + batch + model + who + category + start + finish) != "":
		out = []
		for item in pool:
			if kind != "" and (kind == "video" or kind == "still") and item["__video"] != (kind == "video"):
				continue
			if batch != "" and item["__batch"] != batch:
				continue
			if model != "" and item["__model"] != model:
				continue
			if who != "" and item["__char"] != who:
				continue
			if category != "" and item["__cat"] != category:
				continue
			if start != "" or finish != "":
				var day: String = item["__date"]
				if day == "" or (start != "" and day < start) or (finish != "" and day > finish):
					continue
			if words and not _has_words(item["__hay"], want, blocked):
				continue
			out.append(item)
	return _sorted(out, str(state.get("sort", "new")))


static func _has_words(hay: String, want: Array, blocked: Array) -> bool:
	for term in want:
		if hay.find(str(term)) < 0:
			return false
	for term in blocked:
		if hay.find(str(term)) >= 0:
			return false
	return true


## Sorted with one ready-made word per picture ("stamp + place") and the built-in
## sort. A sort that calls back for every pair took 8 seconds for 26,000 pictures.
static func _sorted(rows: Array, sort_by: String) -> Array:
	if sort_by == "name":
		var named: Array = []
		for item in rows:
			named.append([str(item.get("display_name", item.get("filename", ""))), item])
		named.sort_custom(func(a, b): return a[0].naturalnocasecmp_to(b[0]) < 0)
		return named.map(func(pair): return pair[1])
	var newest := sort_by != "old"
	var n := rows.size()
	var words := PackedStringArray()
	words.resize(n)
	for i in n:
		# Equal times keep the order they came in, in both directions.
		words[i] = "%s|%08d" % [rows[i]["__stamp"], (n - i) if newest else i]
	words.sort()
	if newest:
		words.reverse()
	var out: Array = []
	out.resize(n)
	for i in n:
		var word := words[i]
		var at := int(word.substr(word.length() - 8))
		out[i] = rows[(n - at) if newest else at]
	return out


## Where a new picture belongs in a list that is already sorted by time.
static func place_for(rows: Array, item: Dictionary, sort_by: String) -> int:
	var stamp: String = item["__stamp"]
	var low := 0
	var high := rows.size()
	while low < high:
		var mid := (low + high) >> 1
		var other: String = rows[mid]["__stamp"]
		if (other < stamp) if sort_by == "old" else (other > stamp):
			low = mid + 1
		else:
			high = mid
	return low


static func parse_query(q: String) -> Dictionary:
	var want: Array = []
	var blocked: Array = []
	var re := _re("-?\"[^\"]*\"|\\S+")
	for match in re.search_all(q):
		var term := match.get_string()
		var neg := false
		if term.begins_with("-"):
			neg = true
			term = term.substr(1)
		if term.begins_with("\"") and term.ends_with("\"") and term.length() >= 2:
			term = term.substr(1, term.length() - 2)
		term = term.strip_edges()
		if term == "":
			continue
		if neg:
			blocked.append(term)
		else:
			want.append(term)
	return {"want": want, "not": blocked}


static func haystack(item: Dictionary) -> String:
	if item.has("__hay"):
		return item["__hay"]
	var meta := _meta(item)
	var parts: PackedStringArray = PackedStringArray()
	for value in [
		item.get("display_name", ""),
		item.get("filename", ""),
		item.get("rel_path", ""),
		item.get("bucket", ""),
		item.get("run_id", ""),
		meta.get("batch_name", ""),
		meta.get("checkpoint", ""),
		meta.get("character_name", ""),
		meta.get("category", ""),
		meta.get("worker", ""),
		meta.get("setting", ""),
		meta.get("action", ""),
		meta.get("positive", ""),
		meta.get("negative", ""),
		meta.get("seed", ""),
	]:
		var bit := _text(value)
		if bit != "":
			parts.append(bit)
	var hay := " ".join(parts).to_lower()
	item["__hay"] = hay
	return hay


static func item_date(item: Dictionary) -> String:
	if item.has("__date"):
		return item["__date"]
	var iso := _text(_meta(item).get("created_at", ""))
	if _re("^\\d{4}-\\d{2}-\\d{2}").search(iso):
		return iso.substr(0, 10)
	var rel := _raw_path(item).replace("\\", "/")
	var folder := _re("(?:^|/)(\\d{4}-\\d{2}-\\d{2})(?:/|$)").search(rel)
	if folder:
		return folder.get_string(1)
	var stamp := _re("run_(\\d{4})(\\d{2})(\\d{2})_").search(rel)
	if stamp:
		return "%s-%s-%s" % [stamp.get_string(1), stamp.get_string(2), stamp.get_string(3)]
	return ""


static func item_stamp(item: Dictionary) -> String:
	if item.has("__stamp"):
		return item["__stamp"]
	var rel := _raw_path(item).replace("\\", "/")
	var edited := _re("__edit_(\\d{6})(?:\\.|$)").search(rel)
	var day := _re("(?:^|/)(\\d{4})-(\\d{2})-(\\d{2})(?:/|$)").search(rel)
	if edited and day:
		return day.get_string(1) + day.get_string(2) + day.get_string(3) + edited.get_string(1)
	# The number is when the job started: the order of the line, also when a fast box is done first.
	var run := _re("run_(\\d{8})_(\\d{6})(?:_(\\d{3}))?").search(rel)
	if run:
		return run.get_string(1) + run.get_string(2) + run.get_string(3)
	var iso := _text(_meta(item).get("created_at", ""))
	if iso != "":
		var digits := ""
		for i in iso.length():
			var ch := iso.substr(i, 1)
			if ch >= "0" and ch <= "9":
				digits += ch
		return digits.substr(0, 14).rpad(14, "0") if digits != "" else "0"
	var date := item_date(item)
	return date.replace("-", "") + "000000" if date != "" else "0"


static func _dedupe_clips(list: Array) -> Array:
	var best := {}
	for item in list:
		var key := _clip_key(item)
		if key == "":
			continue
		if not best.has(key) or _clip_rank(item) < int(best[key].rank):
			best[key] = {"item": item, "rank": _clip_rank(item)}
	var out: Array = []
	for item in list:
		var key := _clip_key(item)
		if key == "" or best[key].item == item:
			out.append(item)
	return out


static func _clip_key(item: Dictionary) -> String:
	if item.has("__clip"):
		return item["__clip"]
	var name := _file_name(item).to_lower()
	var match := _re("^(.*?)(?:_anim|_\\d{5}_)\\.(mp4|webm|mkv|mov|webp)$").search(name)
	if match == null:
		return ""
	if match.get_string(2) == "webp" and not name.ends_with("_anim.webp"):
		return ""
	return match.get_string(1)


static func _clip_rank(item: Dictionary) -> int:
	var name := _file_name(item).to_lower()
	var base := 4
	if name.ends_with(".webp"):
		base = 0
	elif _re("_anim\\.[a-z0-9]+$").search(name):
		base = 2
	return base + (1 if bool(item.get("webp", false)) else 0)


static func _is_pre_face(item: Dictionary) -> bool:
	var key := _raw_path(item).replace("\\", "/")
	return _re("\\.pre_face\\.[a-z0-9]+$").search(key) != null


static func _file_name(item: Dictionary) -> String:
	var name := _text(item.get("filename", item.get("display_name", item.get("rel_path", item.get("path", "")))))
	return name.replace("\\", "/").split("/")[-1]


static func _raw_path(item: Dictionary) -> String:
	var rel := _text(item.get("rel_path", ""))
	if rel == "":
		rel = _text(item.get("path", item.get("filename", "")))
	return rel


static func _meta(item: Dictionary) -> Dictionary:
	var raw = item.get("meta", {})
	return raw if typeof(raw) == TYPE_DICTIONARY else {}


static func _text(value) -> String:
	if value == null:
		return ""
	if typeof(value) == TYPE_BOOL:
		return ""
	if typeof(value) == TYPE_FLOAT and is_equal_approx(float(value), float(int(value))):
		return str(int(value))
	if typeof(value) == TYPE_INT:
		return str(value)
	return str(value).strip_edges()


static func _re(pattern: String) -> RegEx:
	if not _patterns.has(pattern):
		var compiled := RegEx.new()
		compiled.compile(pattern)
		_patterns[pattern] = compiled
	return _patterns[pattern]
