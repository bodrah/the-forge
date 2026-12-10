extends Node
## Update THIS app on THIS computer. The button runs in the app it updates:
## the Linux app updates the Linux file it runs from, the Windows app the
## Windows file. Nothing else is touched (not the Forge, not other PCs).
##
## 1. check():   ask for the newest build of this app for this system and
##               compare its SHA-256 with the file that is running now.
## 2. install(): download it next to the running file (name + ".new"), check
##               its SHA-256, then swap it in. Windows cannot overwrite a
##               running .exe but can rename it: the old one becomes ".old"
##               and is deleted at the next start. Linux renames over it.
## 3. restart(): start the new file and close this one.
##
## All downloads run on the main loop without threads, so a dropped link can
## never freeze the app (see forge_api.gd).

## Where the newest build comes from:
##   "forge"  - the Forge this app is logged in to: /static/desk/ (login needed)
##   "github" - the newest GitHub release of The Forge
const SOURCE := "github"
const FORGE_DIR := "/static/desk/"
const FORGE_MANIFEST := "/static/desk/desk_version.json"
const GITHUB_API := "https://api.github.com/repos/bodrah/the-forge/releases/latest"
const STALL_MS := 60000          # no new bytes for this long: the download failed

signal progress(text: String)

var _http: HTTPRequest
var _done_args: Array = []


## The file this app runs from. FORGE_SELF_EXE points the self-test at a copy.
static func exe_path() -> String:
	var env := OS.get_environment("FORGE_SELF_EXE")
	return env if env != "" else OS.get_executable_path()


static func system() -> String:
	return "windows" if OS.get_name() == "Windows" else ("linux" if OS.get_name() == "Linux" else "")


## The name of this system's file in the source.
static func asset_name() -> String:
	if SOURCE == "github":
		return "ForgeDesk-windows.exe" if system() == "windows" else "ForgeDesk-linux.x86_64"
	return "ForgeDesk.exe" if system() == "windows" else "ForgeDesk.x86_64"


## "" when this copy can update itself, else the reason it cannot.
static func blocked_reason() -> String:
	if system() == "":
		return "This app can update itself on Windows and Linux only."
	if OS.has_feature("editor") and OS.get_environment("FORGE_SELF_EXE") == "":
		return "Updates work in the built app, not when it runs inside the Godot editor."
	var dir := exe_path().get_base_dir()
	var probe := dir.path_join(".forge-desk-write-test")
	var f := FileAccess.open(probe, FileAccess.WRITE)
	if f == null:
		return "This app cannot write to its own folder (%s). Move the app to a folder you own." % dir
	f.close()
	DirAccess.remove_absolute(probe)
	return ""


## The ".old" file a Windows update leaves behind: delete it at start.
static func cleanup_old() -> void:
	if not OS.has_feature("template") and OS.get_environment("FORGE_SELF_EXE") == "":
		return          # running in the Godot editor: its file is not ours
	var exe := exe_path()
	for p in [exe + ".old", exe + ".new"]:
		if FileAccess.file_exists(p):
			DirAccess.remove_absolute(p)


## -> {ok, newer, sha256, size, url, error}
func check() -> Dictionary:
	var why := blocked_reason()
	if why != "":
		return {"ok": false, "error": why}
	progress.emit("Looking for a new version…")
	var info := await _remote_info()
	if not info.get("ok", false):
		return info
	progress.emit("Checking this copy…")
	var mine := await _sha256(exe_path())
	info["newer"] = mine != "" and str(info["sha256"]) != mine
	info["mine"] = mine
	return info


func _remote_info() -> Dictionary:
	if SOURCE == "github":
		var got := await _fetch_text(GITHUB_API, ["Accept: application/vnd.github+json", "User-Agent: TheForge-Desktop"])
		if not got.ok:
			return {"ok": false, "error": "GitHub did not answer (%s)." % got.error}
		var data = JSON.parse_string(got.text)
		if typeof(data) != TYPE_DICTIONARY:
			return {"ok": false, "error": "GitHub sent an answer this app does not understand."}
		for a in data.get("assets", []):
			if typeof(a) == TYPE_DICTIONARY and str(a.get("name", "")) == asset_name():
				var digest := str(a.get("digest", ""))
				if not digest.begins_with("sha256:"):
					return {"ok": false, "error": "The GitHub file has no SHA-256, so it cannot be checked."}
				return {"ok": true, "sha256": digest.substr(7).to_lower(), "size": int(a.get("size", 0)),
						"url": str(a.get("browser_download_url", "")), "headers": ["User-Agent: TheForge-Desktop"]}
		return {"ok": false, "error": "The newest release has no %s file." % asset_name()}
	var res: Dictionary = await ForgeApi.request("GET", FORGE_MANIFEST, null, false, 30.0, false, false)
	if res.get("offline", false) or int(res.get("status", 0)) == 0:
		return {"ok": false, "error": "No link to the Forge right now."}
	if not res.ok:
		return {"ok": false, "error": "The Forge has no app builds to offer (%s)." % res.error}
	var entry = res.json.get(system(), {})
	if typeof(entry) != TYPE_DICTIONARY or str(entry.get("sha256", "")) == "":
		return {"ok": false, "error": "The Forge has no %s build of this app." % system()}
	var cookie := ForgeApi._cookie_header()
	return {"ok": true, "sha256": str(entry["sha256"]).to_lower(), "size": int(entry.get("size", 0)),
			"built": str(res.json.get("built", "")),
			"url": ForgeApi.base_url + FORGE_DIR + str(entry.get("file", asset_name())).uri_encode(),
			"headers": ["Cookie: " + cookie] if cookie != "" else []}


## Download, check, swap. Returns "" when the new file is in place.
func install(info: Dictionary) -> String:
	var exe := exe_path()
	var tmp := exe + ".new"
	if FileAccess.file_exists(tmp):
		DirAccess.remove_absolute(tmp)
	var err := await _download(str(info["url"]), info.get("headers", []), tmp, int(info.get("size", 0)))
	if err != "":
		DirAccess.remove_absolute(tmp)
		return err
	progress.emit("Checking the download…")
	var got := await _sha256(tmp)
	if got != str(info["sha256"]):
		DirAccess.remove_absolute(tmp)
		return "The download is damaged (its SHA-256 does not match). Nothing was changed."
	progress.emit("Putting the new version in place…")
	return swap_in(exe, tmp)


## Put `tmp` where `exe` is. The running file stays usable until the restart.
static func swap_in(exe: String, tmp: String) -> String:
	if OS.get_name() == "Windows":
		var old := exe + ".old"
		if FileAccess.file_exists(old) and DirAccess.remove_absolute(old) != OK:
			old = exe + ".old%d" % Time.get_ticks_msec()
		if DirAccess.rename_absolute(exe, old) != OK:
			return "Could not move the running app aside. Nothing was changed."
		if DirAccess.rename_absolute(tmp, exe) != OK:
			DirAccess.rename_absolute(old, exe)
			return "Could not put the new version in place. The old one is back."
		return ""
	OS.execute("chmod", ["755", tmp])
	if DirAccess.rename_absolute(tmp, exe) != OK:
		return "Could not put the new version in place. Nothing was changed."
	return ""


## Start the new file and close this one.
func restart() -> void:
	OS.create_process(exe_path(), OS.get_cmdline_args())
	get_tree().quit()


## ── helpers ──────────────────────────────────────────────────────────────

func _sha256(path: String) -> String:
	if not FileAccess.file_exists(path):
		return ""
	var box := {}
	var task := WorkerThreadPool.add_task(func(): box["sha"] = FileAccess.get_sha256(path))
	while not WorkerThreadPool.is_task_completed(task):
		await get_tree().process_frame
	WorkerThreadPool.wait_for_task_completion(task)
	return str(box.get("sha", "")).to_lower()


func _new_http(timeout: float) -> HTTPRequest:
	var http := HTTPRequest.new()
	http.use_threads = false            # never block: see the note at the top
	http.timeout = timeout
	http.download_chunk_size = 1024 * 1024
	http.max_redirects = 8
	add_child(http)
	http.request_completed.connect(func(r, c, h, b): _done_args = [r, c, h, b])
	return http


## A small GET to any host. -> {ok, text, error}
func _fetch_text(url: String, headers: Array) -> Dictionary:
	var http := _new_http(30.0)
	_done_args = []
	if http.request(url, PackedStringArray(headers)) != OK:
		http.queue_free()
		return {"ok": false, "error": "could not start"}
	while _done_args.is_empty():
		await get_tree().process_frame
	http.queue_free()
	var code := int(_done_args[1])
	if int(_done_args[0]) != HTTPRequest.RESULT_SUCCESS:
		return {"ok": false, "error": "no answer"}
	if code < 200 or code >= 300:
		return {"ok": false, "error": "HTTP %d" % code}
	return {"ok": true, "text": (_done_args[3] as PackedByteArray).get_string_from_utf8()}


## Stream `url` into `dest`. Gives up when no bytes arrive for STALL_MS.
func _download(url: String, headers: Array, dest: String, size: int) -> String:
	var http := _new_http(3600.0)
	http.download_file = dest
	_done_args = []
	if http.request(url, PackedStringArray(headers)) != OK:
		http.queue_free()
		return "Could not start the download."
	var last := -1
	var moved_at := Time.get_ticks_msec()
	while _done_args.is_empty():
		await get_tree().create_timer(0.25).timeout
		var have := http.get_downloaded_bytes()
		if have != last:
			last = have
			moved_at = Time.get_ticks_msec()
			var total := size if size > 0 else http.get_body_size()
			if total > 0:
				progress.emit("Downloading… %d of %d MB" % [have / 1048576, total / 1048576])
			else:
				progress.emit("Downloading… %d MB" % (have / 1048576))
		elif Time.get_ticks_msec() - moved_at > STALL_MS:
			http.cancel_request()
			http.queue_free()
			return "The download stopped (no data for %d s). Nothing was changed." % (STALL_MS / 1000)
	http.queue_free()
	if int(_done_args[0]) != HTTPRequest.RESULT_SUCCESS:
		return "The download failed. Nothing was changed."
	var code := int(_done_args[1])
	if code < 200 or code >= 300:
		return "The download failed (HTTP %d). Nothing was changed." % code
	return ""


static func self_test() -> String:
	# The swap on a pretend app file: the new bytes end up at the app's path.
	var dir := OS.get_user_data_dir().path_join("update-selftest")
	DirAccess.make_dir_recursive_absolute(dir)
	var exe := dir.path_join("ForgeDesk.test")
	var tmp := exe + ".new"
	var a := FileAccess.open(exe, FileAccess.WRITE)
	a.store_string("old app")
	a.close()
	var b := FileAccess.open(tmp, FileAccess.WRITE)
	b.store_string("new app")
	b.close()
	var err := swap_in(exe, tmp)
	if err != "":
		return "update swap: " + err
	if FileAccess.get_file_as_string(exe) != "new app":
		return "update swap left the old file in place"
	if FileAccess.file_exists(tmp):
		return "update swap left the .new file"
	for p in [exe, exe + ".old"]:
		if FileAccess.file_exists(p):
			DirAccess.remove_absolute(p)
	if asset_name() == "":
		return "no update file name for this system"
	return ""
