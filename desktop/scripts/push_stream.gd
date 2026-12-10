extends Node
## Push from The Forge: one long Server-Sent Events request, so the app hears
## about a change the moment it happens instead of asking every few seconds.
##
## Newer Forge: GET /api/push/stream sends "queue" and "picture" for every box.
## Older Forge (that route answers 404): GET /api/gen/progress/stream pushes the
## default box's progress board; a finished picture or a status change there
## counts as the signal. The older stream ends after every job by design, so
## the reader simply reconnects.
##
## The app still reads its data with the normal routes: a signal only says
## "read now". Slow timers stay as a backup for anything a signal misses.

signal queue_changed
signal picture_saved
signal board(payload: Dictionary)
signal live_changed(on: bool)

const FULL := "/api/push/stream"
const BOARD := "/api/gen/progress/stream"
const PROBE_FULL_MS := 600000   # an older Forge: look for the new route every 10 min

var enabled := true
var live := false
var on_full := false
var _client: HTTPClient
var _path := ""
var _step := 0          # 0 none, 1 connecting, 2 waiting for the answer, 3 reading
var _bytes := PackedByteArray()
var _event := ""
var _data := ""
var _last_id := ""
var _retry_at := 0
var _full_missing_at := -PROBE_FULL_MS
var _last_done := -1
var _last_status := ""
var _opened_at := 0
var _heard_at := 0       # last time any byte came in (a dead link sends none)

const CONNECT_MS := 15000    # no answer to the request in this time: try again
const SILENT_MS := 120000    # reading, but nothing at all for this long: try again


func _ready() -> void:
	# The link came back: open the stream again now, not at the next retry.
	ForgeApi.link_changed.connect(func(on: bool):
		if on:
			_retry_at = 0
		elif _client:
			_close(5000))


func _process(_delta: float) -> void:
	if not enabled or not ForgeApi.has_session() or not ForgeApi.online:
		if _client:
			_close(30000 if ForgeApi.online else 5000)
		return
	if _client == null:
		if Time.get_ticks_msec() >= _retry_at:
			_open()
		return
	_client.poll()
	var st := _client.get_status()
	var now := Time.get_ticks_msec()
	if _step < 3 and now - _opened_at > CONNECT_MS:
		_close(10000)
		return
	if _step == 3 and now - _heard_at > SILENT_MS:
		_close(1000)
		return
	match st:
		HTTPClient.STATUS_RESOLVING, HTTPClient.STATUS_CONNECTING, HTTPClient.STATUS_REQUESTING:
			return
		HTTPClient.STATUS_CONNECTED:
			if _step == 1:
				_send()
			else:
				_ended()        # the server finished the answer: reconnect
		HTTPClient.STATUS_BODY:
			if _step == 2:
				var code := _client.get_response_code()
				if code != 200:
					_refused(code)
					return
				_step = 3
				_heard_at = now
				if _path == BOARD:
					_set_live(true)
			var chunk := _client.read_response_body_chunk()
			if chunk.size():
				_heard_at = now
				feed_bytes(chunk)
		_:
			_ended()


func _open() -> void:
	var url := ForgeApi.base_url.strip_edges()
	var tls := url.begins_with("https://")
	var rest := url.substr(8 if tls else 7) if url.find("://") >= 0 else url
	var slash := rest.find("/")
	var hostport := rest if slash < 0 else rest.substr(0, slash)
	var host := hostport
	var port := 443 if tls else 80
	var colon := hostport.rfind(":")
	if colon > 0 and hostport.substr(colon + 1).is_valid_int():
		host = hostport.substr(0, colon)
		port = int(hostport.substr(colon + 1))
	_path = FULL if Time.get_ticks_msec() - _full_missing_at >= PROBE_FULL_MS else BOARD
	_client = HTTPClient.new()
	_client.read_chunk_size = 4096
	var err := _client.connect_to_host(host, port, TLSOptions.client() if tls else null)
	if err != OK:
		_close(30000)
		return
	_step = 1
	_opened_at = Time.get_ticks_msec()
	_bytes = PackedByteArray()
	_event = ""
	_data = ""


func _send() -> void:
	var headers := PackedStringArray(["Accept: text/event-stream", "Cache-Control: no-cache"])
	var cookie: String = ForgeApi._cookie_header()
	if cookie != "":
		headers.append("Cookie: " + cookie)
	if _path == FULL and _last_id != "":
		headers.append("Last-Event-ID: " + _last_id)
	if _client.request(HTTPClient.METHOD_GET, _path, headers) != OK:
		_close(10000)
		return
	_step = 2


func _refused(code: int) -> void:
	if _path == FULL and (code == 404 or code == 405):
		_full_missing_at = Time.get_ticks_msec()   # older Forge: use the board stream
		_close(0)
	else:
		_close(60000 if code == 401 or code == 403 else 15000)


func _ended() -> void:
	# The board stream ends after each job: come straight back. When the Forge
	# is idle it ends at once, every time: then wait 10 s, not 1 s, between tries.
	if _path == BOARD:
		_close(1000 if Time.get_ticks_msec() - _opened_at > 5000 else 10000)
	else:
		_close(5000)


func _close(retry_ms: int) -> void:
	if _client:
		_client.close()
	_client = null
	_step = 0
	_retry_at = Time.get_ticks_msec() + retry_ms
	_set_live(false)


func _set_live(on: bool) -> void:
	on_full = on and _path == FULL
	if live != on:
		live = on
		live_changed.emit(on)


## SSE parsing. Bytes are kept until a whole line has arrived, so a character
## split across two network chunks is never cut in half.
func feed_bytes(chunk: PackedByteArray) -> void:
	_bytes.append_array(chunk)
	var nl := _bytes.find(10)
	while nl >= 0:
		var line := _bytes.slice(0, nl).get_string_from_utf8().trim_suffix("\r")
		_bytes = _bytes.slice(nl + 1)
		_line(line)
		nl = _bytes.find(10)


func feed_text(text: String) -> void:
	feed_bytes(text.to_utf8_buffer())


func _line(line: String) -> void:
	if line == "":
		if _data != "" or _event != "":
			_dispatch(_event if _event != "" else "message", _data.trim_suffix("\n"))
		_event = ""
		_data = ""
		return
	if line.begins_with(":"):
		return                      # a keep-alive comment
	var colon := line.find(":")
	var field := line if colon < 0 else line.substr(0, colon)
	var value := "" if colon < 0 else line.substr(colon + 1).trim_prefix(" ")
	match field:
		"event":
			_event = value
		"data":
			_data += value + "\n"
		"id":
			_last_id = value


func _dispatch(kind: String, data: String) -> void:
	match kind:
		"hello":
			_set_live(true)
		"queue":
			queue_changed.emit()
		"picture":
			picture_saved.emit()
			queue_changed.emit()
		"message":
			var p = JSON.parse_string(data)
			if typeof(p) != TYPE_DICTIONARY:
				return
			board.emit(p)
			var done := int(p.get("completed_images", 0)) + int(p.get("failed_images", 0))
			var status := str(p.get("status", ""))
			if _last_done >= 0 and done != _last_done:
				picture_saved.emit()
				queue_changed.emit()
			elif _last_status != "" and status != _last_status:
				queue_changed.emit()
			_last_done = done
			_last_status = status


static func self_test() -> String:
	var s = load("res://scripts/push_stream.gd").new()
	var got := {"queue": 0, "picture": 0, "live": false}
	s.queue_changed.connect(func(): got["queue"] += 1)
	s.picture_saved.connect(func(): got["picture"] += 1)
	s.live_changed.connect(func(on): got["live"] = on)
	s._path = FULL
	s.feed_text("retry: 3000\n\nid: 7\nevent: hello\ndata: {\"seq\": 7}\n\n: ping\n\n")
	if not got["live"] or s._last_id != "7":
		s.free()
		return "push hello not understood"
	# A line split across two chunks, and a multi-byte character split in half.
	var bytes := "id: 9\r\nevent: queue\r\ndata: {\"k\":\"é\"}\r\n\r\n".to_utf8_buffer()
	var cut := bytes.find(0xC3) + 1
	s.feed_bytes(bytes.slice(0, cut))
	s.feed_bytes(bytes.slice(cut))
	if got["queue"] != 1 or s._last_id != "9":
		s.free()
		return "push queue event not understood (%d)" % got["queue"]
	s.feed_text("event: picture\ndata: {}\n\n")
	if got["picture"] != 1 or got["queue"] != 2:
		s.free()
		return "push picture event not understood"
	# Older Forge: the board stream. A finished picture = both signals.
	s._path = BOARD
	s.feed_text("data: {\"status\": \"running\", \"completed_images\": 2, \"failed_images\": 0}\n\n")
	s.feed_text("data: {\"status\": \"running\", \"completed_images\": 3, \"failed_images\": 0}\n\n")
	if got["picture"] != 2 or got["queue"] != 3:
		s.free()
		return "board stream did not signal a finished picture (%d / %d)" % [got["picture"], got["queue"]]
	s.feed_text("data: {\"status\": \"done\", \"completed_images\": 3, \"failed_images\": 0}\n\n")
	if got["queue"] != 4:
		s.free()
		return "board status change did not signal the queue"
	s.free()
	return ""
