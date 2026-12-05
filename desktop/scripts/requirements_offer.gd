extends RefCounted
## "Something The Forge needs is missing" - the same server routes the web page uses.
## Anima offers: a new Anima model (downloaded or copied in) whose VAE, text
## encoder or Turbo LoRA is missing. "missing" offers: ComfyUI refused a job
## because a model file or a node pack is missing; the server found where to get
## it, and "Get them" puts each file in the right folder under the right name,
## adds node packs, then puts the refused jobs back in the queue.

## Offers already shown by the timer this session (each pops up once).
static var _shown := {}
static var _busy := false


## Before a Quick Conjure job. true = go ahead; false = files are missing (offer shown).
static func check_before_job(desk: Control, checkpoint: String) -> bool:
	if checkpoint.strip_edges() == "":
		return true
	var res: Dictionary = await ForgeApi.request("GET", "/api/requirements/check?checkpoint=" + checkpoint.uri_encode())
	if not res.ok or typeof(res.json) != TYPE_DICTIONARY:
		return true      # an older server, or not the owner: never block a job for this
	var j: Dictionary = res.json
	if bool(j.get("ok", true)) or not j.has("offer"):
		return true
	await show_offer(desk, j["offer"], bool(j.get("civitai_key", false)))
	return false


## Called now and then by the desk: show a new offer once.
static func poll(desk: Control) -> void:
	if _busy:
		return
	var res: Dictionary = await ForgeApi.request("GET", "/api/requirements/offers")
	if not res.ok or typeof(res.json) != TYPE_DICTIONARY:
		return
	for o in res.json.get("offers", []):
		var oid := str(o.get("id", ""))
		if oid != "" and not _shown.has(oid):
			_shown[oid] = true
			await show_offer(desk, o, bool(res.json.get("civitai_key", false)))
			return


static func show_offer(desk: Control, offer: Dictionary, civitai_key: bool) -> void:
	if _busy or desk == null or not desk.has_method("confirm"):
		return
	if str(offer.get("kind", "")) == "missing":
		await _show_missing(desk, offer, civitai_key)
		return
	_busy = true
	var missing: Array = offer.get("missing", [])
	var lines: Array = []
	var needs_key := false
	for m in missing:
		var size := " (%s MB)" % str(m.get("size_mb")) if m.get("size_mb") != null else ""
		lines.append("• " + str(m.get("display_name", "?")) + size)
		if bool(m.get("needs_civitai", false)):
			needs_key = true
	var model := str(offer.get("model", ""))
	var text := ("\"%s\"" % model if model != "" else "Anima models") \
		+ " cannot make pictures without these. The Forge can download them now:\n\n" + "\n".join(lines)
	if needs_key and not civitai_key:
		text += "\n\nThe speed LoRA comes from CivitAI and needs your free CivitAI key: Settings > The Keyring. The other files download without it."
	var title := "Your Anima model needs %d more file%s" % [missing.size(), "" if missing.size() == 1 else "s"]
	var go: bool = await desk.confirm(title, text, "Download them", "Not now")
	var oid := str(offer.get("id", ""))
	if go:
		var r: Dictionary = await ForgeApi.request("POST", "/api/requirements/offers/%s/download" % oid, {})
		if r.ok and typeof(r.json) == TYPE_DICTIONARY:
			var parts: Array = []
			if not (r.json.get("started", []) as Array).is_empty():
				parts.append("Downloading: " + ", ".join(r.json["started"]))
			if not (r.json.get("needs_civitai_key", []) as Array).is_empty():
				parts.append("needs your CivitAI key first: " + ", ".join(r.json["needs_civitai_key"]))
			if not (r.json.get("failed", []) as Array).is_empty():
				parts.append("could not start: " + "; ".join(r.json["failed"]))
			ForgeApi.notify(". ".join(parts) if not parts.is_empty() else "Nothing to download.", not bool(r.json.get("ok", false)))
		else:
			ForgeApi.notify("Could not start the downloads: " + str(r.get("error", "")), true)
	else:
		ForgeApi.request("POST", "/api/requirements/offers/%s/dismiss" % oid, {})
	_busy = false


static func _show_missing(desk: Control, offer: Dictionary, civitai_key: bool) -> void:
	_busy = true
	var lines: Array = []
	var needs_key := false
	for x in offer.get("items", []):
		var size := " (%s MB)" % str(x.get("size_mb")) if x.get("size_mb") != null else ""
		var line := "• " + str(x.get("display_name", "?")) + size
		if x.get("folder") != null and str(x.get("folder")) != "":
			line += "\n    goes in: models/" + str(x.get("folder"))
		if str(x.get("action", "")) == "manual":
			line += "\n    " + str(x.get("note", ""))
		elif x.get("where") != null and str(x.get("where")) != "":
			line += "\n    from " + str(x.get("where"))
		if x.get("warn") != null and str(x.get("warn")) != "" and str(x.get("action", "")) != "manual":
			line += "\n    ⚠ " + str(x.get("warn"))
		lines.append(line)
		if bool(x.get("needs_civitai", false)):
			needs_key = true
	var text := str(offer.get("intro", "")) + "\n\n" + "\n".join(lines)
	if needs_key and not civitai_key:
		text += "\n\nA file from CivitAI needs your free CivitAI key: Settings > The Keyring. The other files come without it."
	var oid := str(offer.get("id", ""))
	var go := false
	if bool(offer.get("can_get", false)):
		go = await desk.confirm(str(offer.get("title", "Something is missing")), text, "Get them", "Not now")
	else:
		await desk.confirm(str(offer.get("title", "Something is missing")), text, "OK", "Not now")
	if not go:
		ForgeApi.request("POST", "/api/requirements/offers/%s/dismiss" % oid, {})
		_busy = false
		return
	var r: Dictionary = await ForgeApi.request("POST", "/api/requirements/offers/%s/download" % oid, {})
	_busy = false
	if not r.ok or typeof(r.json) != TYPE_DICTIONARY or not bool(r.json.get("ok", false)):
		var why := str(r.json.get("error", "")) if typeof(r.json) == TYPE_DICTIONARY else str(r.get("error", ""))
		ForgeApi.notify("Could not start: " + why, true)
		return
	ForgeApi.notify("Getting them. The Forge tells you when it is done.", false)
	# follow it until it is done (downloads can take a long time)
	var tree := desk.get_tree()
	for _i in range(4000):
		await tree.create_timer(3.0).timeout
		if not is_instance_valid(desk):
			return
		var s: Dictionary = await ForgeApi.request("GET", "/api/requirements/offers/" + oid)
		if not s.ok or typeof(s.json) != TYPE_DICTIONARY:
			continue
		var st := str(s.json.get("status", ""))
		if st == "working":
			continue
		ForgeApi.notify(str(s.json.get("result", "")) if str(s.json.get("result", "")) != "" else "Done.", st == "failed")
		return
