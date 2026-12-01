## Turns art/svg/*.svg into the PNG / WebP files the three apps use.
## Run from the repo root:
##   python art/make_art.py
##   godot --headless --path art/render -s render_art.gd
extends SceneTree


func _init() -> void:
	var art_dir := ProjectSettings.globalize_path("res://").path_join("..").simplify_path()
	var repo := art_dir.path_join("..").simplify_path()
	var jobs = JSON.parse_string(FileAccess.get_file_as_string(art_dir.path_join("jobs.json")))
	if typeof(jobs) != TYPE_ARRAY:
		push_error("art/jobs.json is missing: run python art/make_art.py first")
		quit(1)
		return
	var width_re := RegEx.new()
	width_re.compile('width="(\\d+)"')
	var done := 0
	for j in jobs:
		var text := FileAccess.get_file_as_string(art_dir.path_join(str(j["svg"])))
		var m := width_re.search(text)
		var base_w := float(m.get_string(1))
		var w := int(j["w"])
		var h := int(j["h"])
		# draw at 2x, then shrink: smoother edges on small icons
		var img := Image.new()
		var err := img.load_svg_from_string(text, 2.0 * w / base_w)
		if err != OK:
			push_error("could not draw %s (%d)" % [j["svg"], err])
			quit(1)
			return
		img.resize(w, h, Image.INTERPOLATE_LANCZOS)
		var out := repo.path_join(str(j["out"]))
		DirAccess.make_dir_recursive_absolute(out.get_base_dir())
		if str(j["fmt"]) == "png":
			err = img.save_png(out)
		else:
			err = img.save_webp(out, true, 0.9)
		if err != OK:
			push_error("could not save %s (%d)" % [out, err])
			quit(1)
			return
		done += 1
	print("ART_OK %d files" % done)
	quit(0)
