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


static func prepare(items: Array, webp: Array, state: Dictionary) -> Dictionary:
	var pool: Array = []
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		if not _passes_scope(item, state):
			continue
		pool.append(item)
	if bool(state.get("show_videos", false)):
		for extra in webp:
			if typeof(extra) == TYPE_DICTIONARY:
				pool.append(extra)
	pool = _dedupe_clips(pool)
	var total := pool.size()
	var shown := _narrow(pool, state)
	return {"shown": shown, "total": total}


static func is_video(item: Dictionary) -> bool:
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


static func facet_values(items: Array, state: Dictionary, pick: String) -> Array:
	var seen := {}
	for item in items:
		if typeof(item) != TYPE_DICTIONARY or not _passes_run_box(item, state):
			continue
		var value := _text(_meta(item).get(pick, ""))
		if value != "":
			seen[value] = true
	var vals: Array = seen.keys()
	vals.sort_custom(func(a, b): return str(a).naturalnocasecmp_to(str(b)) < 0)
	return vals


static func run_ids(items: Array) -> Array:
	var seen := {}
	for item in items:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		var run := _text(item.get("run_id", ""))
		if run != "":
			seen[run] = true
	var vals: Array = seen.keys()
	vals.sort_custom(func(a, b): return str(a) > str(b))
	return vals


static func _passes_scope(item: Dictionary, state: Dictionary) -> bool:
	if not _passes_run_box(item, state):
		return false
	var pre := _is_pre_face(item)
	var face := str(state.get("face", "post"))
	if face == "pre" and not pre:
		return false
	if face != "pre" and face != "all" and pre:
		return false
	var want_video := bool(state.get("show_videos", false)) or str(state.get("mtype", "")) == "video"
	if is_video(item) and not want_video:
		return false
	return true


static func _passes_run_box(item: Dictionary, state: Dictionary) -> bool:
	var run := str(state.get("run", ""))
	if run != "" and _text(item.get("run_id", "")) != run:
		return false
	if bool(state.get("boxes_all", true)):
		return true
	var allowed: Array = state.get("boxes_on", [])
	var iid := _text(item.get("instance", item.get("box", "")))
	if iid == "":
		iid = "__default__"
	return allowed.has(iid)


static func _narrow(pool: Array, state: Dictionary) -> Array:
	var query := parse_query(str(state.get("q", "")).to_lower())
	var want: Array = query.want
	var blocked: Array = query.not
	var out: Array = []
	for item in pool:
		var meta := _meta(item)
		var kind := str(state.get("mtype", ""))
		if kind == "video" and not is_video(item):
			continue
		if kind == "still" and is_video(item):
			continue
		if str(state.get("batch", "")) != "" and _text(meta.get("batch_name", "")) != str(state.get("batch", "")):
			continue
		if str(state.get("model", "")) != "" and _text(meta.get("checkpoint", "")) != str(state.get("model", "")):
			continue
		if str(state.get("character", "")) != "" and _text(meta.get("character_name", "")) != str(state.get("character", "")):
			continue
		var category := str(state.get("category", "")).to_upper()
		if category != "" and _text(meta.get("category", "")).to_upper() != category:
			continue
		var start := str(state.get("from", ""))
		var finish := str(state.get("to", ""))
		if start != "" or finish != "":
			var day := item_date(item)
			if day == "" or (start != "" and day < start) or (finish != "" and day > finish):
				continue
		if want.size() or blocked.size():
			var hay := haystack(item)
			var ok := true
			for term in want:
				if hay.find(str(term)) < 0:
					ok = false
					break
			if ok:
				for term in blocked:
					if hay.find(str(term)) >= 0:
						ok = false
						break
			if not ok:
				continue
		out.append(item)
	var sort_by := str(state.get("sort", "new"))
	if sort_by == "name":
		out.sort_custom(func(a, b):
			var left := str(a.get("display_name", a.get("filename", "")))
			var right := str(b.get("display_name", b.get("filename", "")))
			return left.naturalnocasecmp_to(right) < 0
		)
	else:
		var newest := sort_by != "old"
		out.sort_custom(func(a, b):
			var left := item_stamp(a)
			var right := item_stamp(b)
			return left > right if newest else left < right
		)
	return out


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
	var cached := _text(item.get("__hay", ""))
	if cached != "":
		return cached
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
	var rel := _raw_path(item).replace("\\", "/")
	var edited := _re("__edit_(\\d{6})(?:\\.|$)").search(rel)
	var day := _re("(?:^|/)(\\d{4})-(\\d{2})-(\\d{2})(?:/|$)").search(rel)
	if edited and day:
		return day.get_string(1) + day.get_string(2) + day.get_string(3) + edited.get_string(1)
	var run := _re("run_(\\d{8})_(\\d{6})").search(rel)
	if run:
		return run.get_string(1) + run.get_string(2)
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
