extends RefCounted
## Which optional features are installed (GET /api/features). The app hides the
## tabs, sections and buttons of a feature that is not installed; the owner
## installs it in Settings ▸ Features. Before the server has answered (or with an
## older server that does not know features) nothing is hidden.

static var installed: Dictionary = {}
static var known := false

## A tab is shown when ANY one of the features it needs is installed.
const TABS := {
	"vision": ["writer"],
	"storyboard": ["writer"],
	"ltx": ["video"],
	"t2v": ["video"],
	"grow": ["upscale", "edit"],
	"repair": ["faces", "edit", "upscale"],
}


static func on(fid: String) -> bool:
	return not known or bool(installed.get(fid, true))


static func any(ids: Array) -> bool:
	for f in ids:
		if on(str(f)):
			return true
	return false


static func tab_on(tab: String) -> bool:
	return any(TABS[tab]) if TABS.has(tab) else true


static func self_test() -> String:
	var saved_known := known
	var saved := installed
	known = false
	if not on("writer") or not tab_on("vision"):
		return "features hidden before the server answered"
	known = true
	installed = {"writer": false, "video": false, "upscale": false, "edit": true, "faces": false}
	if on("writer") or tab_on("vision") or tab_on("ltx"):
		return "a missing feature was shown"
	if not tab_on("grow") or not tab_on("repair") or not tab_on("conjure"):
		return "a tab with one installed feature was hidden"
	installed = {"writer": true}
	if not on("upscale"):
		return "a feature the server did not name was hidden"
	known = saved_known
	installed = saved
	return ""
