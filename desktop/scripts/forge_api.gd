extends Node
## HTTP client for The Forge server. The server itself is not modified.

const DEFAULT_URL := "http://127.0.0.1:7860"
const CFG_PATH := "user://forge_desk.cfg"
const BIG_BODY := 65536

signal notice(text: String, is_error: bool)
signal auth_lost
## The link to the Forge went down (false) or came back (true).
signal link_changed(online: bool)

## Every request runs on the main loop, never on its own thread. A threaded
## HTTPRequest reads in blocking mode: on a dead link that read never returns,
## and the request's timeout (or freeing it) then waits for that thread on the
## main thread - the whole app froze for good. Unthreaded reads never block.
##
## Offline: when a request gets no answer, one small check asks the Forge
## (PROBE_PATH). No answer = offline: requests still waiting give up at once,
## GETs answer from the last good copy saved on disk, everything else fails
## at once with OFFLINE_TEXT. The check repeats until the Forge answers again.
const SAVED_DIR := "user://cache/api"
const SAVE_MAX := 2 * 1024 * 1024      # bigger answers are saved by their page only
const PROBE_PATH := "/api/auth/status"
const PROBE_TIMEOUT := 6.0
const PROBE_OFFLINE_MS := 4000         # offline: check the link this often
const PROBE_ONLINE_MS := 10000         # online: at most one check this often
const HANG_MS := 10000                 # no answer for this long: check the link
const OFFLINE_TEXT := "No link to the Forge right now. The app keeps trying."
## Live numbers: an old copy of these would be wrong, so they are never saved.
const LIVE_ONLY := ["/api/gen/progress", "/api/health", "/api/session/stats", "/api/resources", "/api/push/"]

var base_url := DEFAULT_URL
var remember := true
var cookies: Dictionary = {}
var inflight := 0
var online := true
var _cfg := ConfigFile.new()
var _live: Dictionary = {}             # HTTPRequest -> start msec
var _jobs: Dictionary = {}             # worker jobs that still run
var _probe_http: HTTPRequest
var _probing := false
var _next_probe := 0
var _saved_sig: Dictionary = {}        # path -> hash of the copy on disk
var _saved_mem: Dictionary = {}        # path -> text (small answers only)


func _ready() -> void:
	load_settings()
	var watch := Timer.new()
	watch.wait_time = 1.0
	watch.timeout.connect(_check_link)
	add_child(watch)
	watch.start()
	_prune_saved.call_deferred()


func notify(text: String, is_error := false) -> void:
	notice.emit(text, is_error)


func has_session() -> bool:
	return not cookies.is_empty()


func load_settings() -> void:
	if _cfg.load(CFG_PATH) != OK:
		return
	base_url = str(_cfg.get_value("connection", "base_url", DEFAULT_URL)).strip_edges()
	if base_url == "":
		base_url = DEFAULT_URL
	remember = bool(_cfg.get_value("connection", "remember", true))
	var raw = _cfg.get_value("connection", "cookies", {})
	cookies = raw.duplicate() if remember and typeof(raw) == TYPE_DICTIONARY else {}


func save_settings() -> void:
	_cfg.set_value("connection", "base_url", base_url)
	_cfg.set_value("connection", "remember", remember)
	_cfg.set_value("connection", "cookies", cookies if remember else {})
	_cfg.save(CFG_PATH)


func clear_session() -> void:
	cookies.clear()
	save_settings()


func pref(key: String, default = null):
	return _cfg.get_value("conjure", key, default)


func set_pref(key: String, value) -> void:
	_cfg.set_value("conjure", key, value)
	_cfg.save(CFG_PATH)


func section_pref(section: String, key: String, default = null):
	return _cfg.get_value(section, key, default)


func set_section_pref(section: String, key: String, value) -> void:
	_cfg.set_value(section, key, value)
	_cfg.save(CFG_PATH)


## Where the next save window opens: the folder of the last download (kept
## after a restart), else the Downloads folder of this computer.
func download_dir() -> String:
	var last := str(section_pref("downloads", "folder", ""))
	if last != "" and DirAccess.dir_exists_absolute(last):
		return last
	return OS.get_system_dir(OS.SYSTEM_DIR_DOWNLOADS)


## Get a save window ready: the last folder, and this file name.
func aim_save(dialog: FileDialog, file_name: String) -> void:
	var folder := download_dir()
	if folder != "":
		dialog.current_dir = folder
	dialog.current_file = file_name


func downloaded_to(path: String) -> void:
	var folder := path.get_base_dir()
	if folder != "" and folder != str(section_pref("downloads", "folder", "")):
		set_section_pref("downloads", "folder", folder)


func normalize_url(raw: String) -> String:
	var url := raw.strip_edges().trim_suffix("/")
	if url == "":
		return DEFAULT_URL
	if not url.begins_with("http://") and not url.begins_with("https://"):
		url = "http://" + url
	return url


func _done(result: Dictionary) -> Dictionary:
	inflight = maxi(0, inflight - 1)
	return result


## `_threaded` is kept for old callers and ignored: see the note at the top.
## `save` = keep this GET's answer on disk for offline use (pages that check
## an answer before keeping it pass false and call save_text themselves).
## `chunk` = how much is read in one frame. A very big answer uses a small one,
## because it is unpacked on the main thread.
func request(method: String, path: String, payload = null, as_bytes := false, timeout := 60.0, _threaded := true, save := true, chunk := 1048576) -> Dictionary:
	if not online:
		return await _offline_answer(method, path, as_bytes)
	var res: Dictionary = await _send(method, path, payload, as_bytes, timeout, false, chunk)
	if res.get("_no_link", false):
		var saved: Dictionary = await _offline_answer(method, path, as_bytes)
		return saved if saved.ok else res
	if save and method == "GET" and not as_bytes and int(res.status) == 200:
		var text: String = res.get("text", "")
		if text.length() <= SAVE_MAX:
			save_text(path, text)
	return res


func _send(method: String, path: String, payload, as_bytes: bool, timeout: float, probe := false, chunk := 1048576) -> Dictionary:
	inflight += 1
	var http := HTTPRequest.new()
	http.timeout = timeout
	http.use_threads = false
	http.download_chunk_size = chunk
	http.accept_gzip = true
	add_child(http)
	if probe:
		_probe_http = http
	else:
		_live[http] = Time.get_ticks_msec()
	var headers := PackedStringArray(["Accept: application/json"])
	var cookie_header := _cookie_header()
	if cookie_header != "":
		headers.append("Cookie: " + cookie_header)
	var body := ""
	if payload != null or method == "POST" or method == "PUT" or method == "PATCH":
		headers.append("Content-Type: application/json")
		body = JSON.stringify({} if payload == null else payload)
	var err := http.request(base_url + path, headers, _method(method), body)
	if err != OK:
		_live.erase(http)
		http.queue_free()
		return _done(_fail(0, "Could not start the request (%s)." % err))
	var args: Array = await http.request_completed
	_live.erase(http)
	if probe and _probe_http == http:
		_probe_http = null
	if not is_instance_valid(http):
		return _done(_fail(0, "Request was cancelled."))
	http.queue_free()
	var result := int(args[0])
	var code := int(args[1])
	var resp_headers: PackedStringArray = args[2]
	var resp_body: PackedByteArray = args[3]
	_absorb_cookies(resp_headers)
	if result != HTTPRequest.RESULT_SUCCESS or gateway_down(code):
		if not probe:
			_link_failed()
		var why := _result_name(result) if result != HTTPRequest.RESULT_SUCCESS else "the Forge is not answering, HTTP %d" % code
		var gone := _fail(0, "Could not reach %s (%s)." % [base_url, why])
		gone["_no_link"] = true
		return _done(gone)
	_link_ok()
	if as_bytes:
		if code == 401 and not path.begins_with("/api/auth/"):
			_lose_auth()
		var byte_error := ""
		if code < 200 or code >= 300:
			var err_text := resp_body.get_string_from_utf8()
			var err_parsed = JSON.parse_string(err_text)
			var err_dict: Dictionary = err_parsed if typeof(err_parsed) == TYPE_DICTIONARY else {}
			byte_error = _error_text(err_dict, err_text, code) if not err_dict.is_empty() else "HTTP %s" % code
		return _done({"ok": code >= 200 and code < 300, "status": code, "json": {}, "text": "", "bytes": resp_body, "headers": resp_headers, "error": byte_error})
	var decoded: Array = await _decode(resp_body)
	var text: String = decoded[0]
	var parsed = decoded[1]
	var as_dict: Dictionary = parsed if typeof(parsed) == TYPE_DICTIONARY else {}
	if code == 401 and not path.begins_with("/api/auth/"):
		_lose_auth()
		return _done(_fail(code, "Signed out. Log in again."))
	if code < 200 or code >= 300:
		return _done({"ok": false, "status": code, "json": as_dict, "text": text, "bytes": resp_body, "headers": resp_headers, "error": _error_text(as_dict, text, code)})
	return _done({"ok": true, "status": code, "json": as_dict, "text": text, "bytes": resp_body, "headers": resp_headers, "error": ""})


## Body bytes -> [text, parsed JSON]. A big answer (the old full queue is
## ~5 MB) is parsed on a worker thread, so the window keeps drawing and the
## sidebar stays clickable while it parses.
func _decode(body: PackedByteArray) -> Array:
	if body.size() < BIG_BODY:
		var small := body.get_string_from_utf8()
		return [small, JSON.parse_string(small)]
	return await in_worker(func():
		var big := body.get_string_from_utf8()
		var json := JSON.new()
		return [big, json.data if json.parse(big) == OK else null]
	)


## Run `work` beside the window and give back its answer; the window keeps drawing.
## `work` must not touch nodes, or lists that the window changes meanwhile.
func in_worker(work: Callable):
	var box := []
	var task := WorkerThreadPool.add_task(func(): box.append(work.call()))
	_jobs[task] = true
	while not WorkerThreadPool.is_task_completed(task):
		await get_tree().process_frame
	_jobs.erase(task)
	WorkerThreadPool.wait_for_task_completion(task)
	return box[0] if not box.is_empty() else null


## The app closes: a job that still runs would crash it, so let it finish.
func _exit_tree() -> void:
	for task in _jobs:
		WorkerThreadPool.wait_for_task_completion(task)
	_jobs.clear()


func request_raw(method: String, path: String, raw: PackedByteArray, content_type := "application/octet-stream", timeout := 600.0) -> Dictionary:
	if not online:
		var off := _fail(0, OFFLINE_TEXT)
		off["offline"] = true
		return off
	inflight += 1
	var http := HTTPRequest.new()
	http.timeout = timeout
	http.use_threads = false
	http.download_chunk_size = 1024 * 1024
	http.accept_gzip = true
	add_child(http)
	_live[http] = Time.get_ticks_msec()
	var headers := PackedStringArray(["Accept: application/json", "Content-Type: " + content_type])
	var cookie_header := _cookie_header()
	if cookie_header != "":
		headers.append("Cookie: " + cookie_header)
	var err := http.request_raw(base_url + path, headers, _method(method), raw)
	if err != OK:
		_live.erase(http)
		http.queue_free()
		return _done(_fail(0, "Could not start the request (%s)." % err))
	var args: Array = await http.request_completed
	_live.erase(http)
	if not is_instance_valid(http):
		return _done(_fail(0, "Request was cancelled."))
	http.queue_free()
	var result := int(args[0])
	var code := int(args[1])
	var resp_headers: PackedStringArray = args[2]
	var resp_body: PackedByteArray = args[3]
	_absorb_cookies(resp_headers)
	if result != HTTPRequest.RESULT_SUCCESS:
		_link_failed()
		return _done(_fail(0, "Could not reach %s (%s)." % [base_url, _result_name(result)]))
	_link_ok()
	var text := resp_body.get_string_from_utf8()
	var parsed = JSON.parse_string(text)
	var as_dict: Dictionary = parsed if typeof(parsed) == TYPE_DICTIONARY else {}
	if code == 401 and not path.begins_with("/api/auth/"):
		_lose_auth()
		return _done(_fail(code, "Signed out. Log in again."))
	if code < 200 or code >= 300:
		return _done({"ok": false, "status": code, "json": as_dict, "text": text, "bytes": resp_body, "headers": resp_headers, "error": _error_text(as_dict, text, code)})
	return _done({"ok": true, "status": code, "json": as_dict, "text": text, "bytes": resp_body, "headers": resp_headers, "error": ""})


## ── The link ─────────────────────────────────────────────────────────────

## Once a second. Offline: ask the Forge again every few seconds. Online: a
## request with no answer for HANG_MS may be stuck on a dead link, so check.
func _check_link() -> void:
	if _probing or not has_session():
		return
	var now := Time.get_ticks_msec()
	if now < _next_probe:
		return
	if not online:
		_probe()
		return
	for http in _live:
		if now - int(_live[http]) > HANG_MS:
			_probe()
			return


func _probe() -> void:
	if _probing:
		return
	_probing = true
	var res: Dictionary = await _send("GET", PROBE_PATH, null, false, PROBE_TIMEOUT, true)
	_probing = false
	var answered: bool = int(res.get("status", 0)) > 0 and not bool(res.get("_no_link", false))
	_next_probe = Time.get_ticks_msec() + (PROBE_ONLINE_MS if answered else PROBE_OFFLINE_MS)
	_set_online(answered)


## A request got no answer at all: check the link now (once).
func _link_failed() -> void:
	if online and not _probing:
		_next_probe = 0
		_probe()


func _link_ok() -> void:
	if not online:
		_next_probe = Time.get_ticks_msec() + PROBE_ONLINE_MS
		_set_online(true)


func _set_online(on: bool) -> void:
	if online == on:
		return
	online = on
	if not on:
		# Requests still waiting on the dead link give up now (their pages then
		# show the saved copy) instead of waiting out their full timeout.
		for http in _live.keys():
			if is_instance_valid(http):
				http.cancel_request()
				http.request_completed.emit(HTTPRequest.RESULT_CONNECTION_ERROR, 0, PackedStringArray(), PackedByteArray())
		_live.clear()
	link_changed.emit(on)


## ── Saved answers (offline copies) ───────────────────────────────────────

## The answer used while offline: a GET's last good copy, else a fast failure.
func _offline_answer(method: String, path: String, as_bytes: bool) -> Dictionary:
	var text := ""
	if method == "GET" and not as_bytes and not is_live_only(path):
		text = saved_text(path)
	if text == "":
		var off := _fail(0, OFFLINE_TEXT)
		off["offline"] = true
		return off
	var decoded: Array = await _decode(text.to_utf8_buffer())
	var parsed = decoded[1]
	var as_dict: Dictionary = parsed if typeof(parsed) == TYPE_DICTIONARY else {}
	return {"ok": true, "status": 200, "json": as_dict, "text": text, "bytes": PackedByteArray(), "headers": PackedStringArray(), "error": "", "offline": true}


## A proxy in front of the Forge answered for it: the Forge itself is down.
static func gateway_down(code: int) -> bool:
	return code == 502 or code == 503 or code == 504 or (code >= 520 and code <= 530)


static func is_live_only(path: String) -> bool:
	for p in LIVE_ONLY:
		if path.begins_with(p):
			return true
	return false


## Keep `text` as the offline copy of GET `path`. Written only when it changed.
func save_text(path: String, text: String) -> void:
	if text == "" or is_live_only(path):
		return
	var sig := text.hash()
	if int(_saved_sig.get(path, 0)) == sig:
		return
	_saved_sig[path] = sig
	if text.length() < 256 * 1024:
		_saved_mem[path] = text
	else:
		_saved_mem.erase(path)
	DirAccess.make_dir_recursive_absolute(SAVED_DIR)
	var f := FileAccess.open(_saved_file(path), FileAccess.WRITE)
	if f:
		f.store_string(text)


## The offline copy of GET `path`, or "" when there is none.
func saved_text(path: String) -> String:
	if _saved_mem.has(path):
		return _saved_mem[path]
	var file := _saved_file(path)
	if not FileAccess.file_exists(file):
		return ""
	var text := FileAccess.get_file_as_string(file)
	if text != "" and text.length() < 256 * 1024:
		_saved_mem[path] = text
	return text


## Where the copy of GET `path` is kept, for a page that reads and writes it itself.
func saved_file(path: String) -> String:
	DirAccess.make_dir_recursive_absolute(SAVED_DIR)
	return _saved_file(path)


func _saved_file(path: String) -> String:
	return SAVED_DIR + "/" + (base_url + path).sha256_text() + ".json"


## Keep the saved copies to the newest 1500 files.
func _prune_saved() -> void:
	if not DirAccess.dir_exists_absolute(SAVED_DIR):
		return
	var names := DirAccess.get_files_at(SAVED_DIR)
	if names.size() <= 2000:
		return
	var rows: Array = []
	for n in names:
		rows.append([FileAccess.get_modified_time(SAVED_DIR + "/" + n), n])
	rows.sort_custom(func(a, b): return a[0] > b[0])
	for i in range(1500, rows.size()):
		DirAccess.remove_absolute(SAVED_DIR + "/" + str(rows[i][1]))


## Several files as one multipart/form-data body (an HTML form upload).
## files: [{"name": "a.png", "bytes": PackedByteArray, "mime": "image/png"}]
## Returns {"body": PackedByteArray, "content_type": String} for request_raw.
static func multipart(files: Array, field := "files", fields := {}) -> Dictionary:
	var boundary := "----ForgeDesk%d%d" % [Time.get_ticks_usec(), randi()]
	var body := PackedByteArray()
	for key in fields:
		var part := "--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % [boundary, str(key), str(fields[key])]
		body.append_array(part.to_utf8_buffer())
	for f in files:
		var head := "--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n" % [
			boundary, field, str(f.get("name", "file")).replace("\"", "_"), str(f.get("mime", "application/octet-stream"))]
		body.append_array(head.to_utf8_buffer())
		body.append_array(f.get("bytes", PackedByteArray()))
		body.append_array("\r\n".to_utf8_buffer())
	body.append_array(("--%s--\r\n" % boundary).to_utf8_buffer())
	return {"body": body, "content_type": "multipart/form-data; boundary=" + boundary}


static func mime_for(file_name: String) -> String:
	match file_name.get_extension().to_lower():
		"png":
			return "image/png"
		"jpg", "jpeg":
			return "image/jpeg"
		"webp":
			return "image/webp"
		"bmp":
			return "image/bmp"
		"tif", "tiff":
			return "image/tiff"
		"mp4":
			return "video/mp4"
		"webm":
			return "video/webm"
		_:
			return "application/octet-stream"


func _lose_auth() -> void:
	if cookies.is_empty():
		return
	clear_session()
	auth_lost.emit()


func _fail(code: int, message: String) -> Dictionary:
	return {"ok": false, "status": code, "json": {}, "text": "", "bytes": PackedByteArray(), "headers": PackedStringArray(), "error": message}


func _cookie_header() -> String:
	var parts: PackedStringArray = []
	for key in cookies.keys():
		parts.append(str(cookies[key]))
	return "; ".join(parts)


func _absorb_cookies(headers: PackedStringArray) -> void:
	var changed := false
	for header in headers:
		if not header.to_lower().begins_with("set-cookie:"):
			continue
		var pair := header.split(":", true, 1)[1].strip_edges().split(";")[0].strip_edges()
		var eq := pair.find("=")
		if eq <= 0:
			continue
		cookies[pair.substr(0, eq)] = pair
		changed = true
	if changed:
		save_settings()


func _error_text(data: Dictionary, text: String, code: int) -> String:
	var detail = data.get("detail", data.get("message", data.get("error", "")))
	if typeof(detail) == TYPE_STRING and detail != "":
		return detail
	if typeof(detail) == TYPE_ARRAY:
		var bits: PackedStringArray = []
		for entry in detail:
			if typeof(entry) == TYPE_STRING:
				bits.append(entry)
			elif typeof(entry) == TYPE_DICTIONARY:
				bits.append(str(entry.get("msg", entry)))
		if bits.size():
			return "; ".join(bits)
	if typeof(detail) == TYPE_DICTIONARY and not detail.is_empty():
		return JSON.stringify(detail)
	var trimmed := text.strip_edges()
	if trimmed != "" and trimmed.length() < 300:
		return trimmed
	return "HTTP %s" % code


func _method(name: String) -> int:
	match name:
		"POST":
			return HTTPClient.METHOD_POST
		"PUT":
			return HTTPClient.METHOD_PUT
		"PATCH":
			return HTTPClient.METHOD_PATCH
		"DELETE":
			return HTTPClient.METHOD_DELETE
		_:
			return HTTPClient.METHOD_GET


func _result_name(result: int) -> String:
	match result:
		HTTPRequest.RESULT_CANT_CONNECT:
			return "connection refused"
		HTTPRequest.RESULT_CANT_RESOLVE:
			return "name not found"
		HTTPRequest.RESULT_TIMEOUT:
			return "timed out"
		HTTPRequest.RESULT_TLS_HANDSHAKE_ERROR:
			return "tls error"
		_:
			return "code %s" % result
