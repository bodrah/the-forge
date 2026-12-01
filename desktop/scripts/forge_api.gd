extends Node
## HTTP client for The Forge server. The server itself is not modified.

const DEFAULT_URL := "http://127.0.0.1:7860"
const CFG_PATH := "user://forge_desk.cfg"
const BIG_BODY := 65536

signal notice(text: String, is_error: bool)
signal auth_lost

var base_url := DEFAULT_URL
var remember := true
var cookies: Dictionary = {}
var inflight := 0
var _cfg := ConfigFile.new()


func _ready() -> void:
	load_settings()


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


func request(method: String, path: String, payload = null, as_bytes := false, timeout := 60.0, threaded := true) -> Dictionary:
	inflight += 1
	var http := HTTPRequest.new()
	http.timeout = timeout
	http.use_threads = threaded
	http.accept_gzip = true
	add_child(http)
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
		http.queue_free()
		return _done(_fail(0, "Could not start the request (%s)." % err))
	var args: Array = await http.request_completed
	if not is_instance_valid(http):
		return _done(_fail(0, "Request was cancelled."))
	http.queue_free()
	var result := int(args[0])
	var code := int(args[1])
	var resp_headers: PackedStringArray = args[2]
	var resp_body: PackedByteArray = args[3]
	_absorb_cookies(resp_headers)
	if result != HTTPRequest.RESULT_SUCCESS:
		return _done(_fail(0, "Could not reach %s (%s)." % [base_url, _result_name(result)]))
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
	var box := {}
	var task := WorkerThreadPool.add_task(func():
		var big := body.get_string_from_utf8()
		var json := JSON.new()
		box["data"] = json.data if json.parse(big) == OK else null
		box["text"] = big
	)
	while not WorkerThreadPool.is_task_completed(task):
		await get_tree().process_frame
	WorkerThreadPool.wait_for_task_completion(task)
	return [str(box.get("text", "")), box.get("data")]


func request_raw(method: String, path: String, raw: PackedByteArray, content_type := "application/octet-stream", timeout := 600.0) -> Dictionary:
	inflight += 1
	var http := HTTPRequest.new()
	http.timeout = timeout
	http.use_threads = true
	http.accept_gzip = true
	add_child(http)
	var headers := PackedStringArray(["Accept: application/json", "Content-Type: " + content_type])
	var cookie_header := _cookie_header()
	if cookie_header != "":
		headers.append("Cookie: " + cookie_header)
	var err := http.request_raw(base_url + path, headers, _method(method), raw)
	if err != OK:
		http.queue_free()
		return _done(_fail(0, "Could not start the request (%s)." % err))
	var args: Array = await http.request_completed
	if not is_instance_valid(http):
		return _done(_fail(0, "Request was cancelled."))
	http.queue_free()
	var result := int(args[0])
	var code := int(args[1])
	var resp_headers: PackedStringArray = args[2]
	var resp_body: PackedByteArray = args[3]
	_absorb_cookies(resp_headers)
	if result != HTTPRequest.RESULT_SUCCESS:
		return _done(_fail(0, "Could not reach %s (%s)." % [base_url, _result_name(result)]))
	var text := resp_body.get_string_from_utf8()
	var parsed = JSON.parse_string(text)
	var as_dict: Dictionary = parsed if typeof(parsed) == TYPE_DICTIONARY else {}
	if code == 401 and not path.begins_with("/api/auth/"):
		_lose_auth()
		return _done(_fail(code, "Signed out. Log in again."))
	if code < 200 or code >= 300:
		return _done({"ok": false, "status": code, "json": as_dict, "text": text, "bytes": resp_body, "headers": resp_headers, "error": _error_text(as_dict, text, code)})
	return _done({"ok": true, "status": code, "json": as_dict, "text": text, "bytes": resp_body, "headers": resp_headers, "error": ""})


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
