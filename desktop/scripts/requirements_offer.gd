extends RefCounted
## "Your Anima model needs N more files" - the same server routes the web page uses.
## The server notices a new Anima model (downloaded or copied in) whose VAE,
## text encoder or Turbo LoRA is missing, and this offers to download them.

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
