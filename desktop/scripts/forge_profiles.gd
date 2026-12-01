extends RefCounted
## Checkpoint family rules copied from The Forge web client.


static func infer(name: String) -> String:
	var n := name.to_lower().replace("\\", "/")
	if n == "":
		return ""
	if n.find("anima") >= 0 and n.find("illustrious") < 0 and n.find("illust") < 0:
		return "anima"
	if n.find("krea2") >= 0 or n.find("krea_2") >= 0 or n.find("krea-2") >= 0 or n.find("kroma") >= 0 or n.find("chimera") >= 0:
		return "krea2"
	if n.find("flux") >= 0 or n.find("krea") >= 0:
		return "fluxkrea2"
	if n.find("illust") >= 0 or n.find("noob") >= 0 or n.find("pony") >= 0 or n.find("nova") >= 0 or n.find("wai") >= 0:
		return "illustrious"
	return ""


static func profile_of(checkpoint: String, arch_by_name: Dictionary) -> String:
	var arch := str(arch_by_name.get(checkpoint, "")).to_lower().strip_edges()
	if arch != "":
		return arch
	return infer(checkpoint)


static func cfg_for(profile: String) -> float:
	match profile.to_lower().strip_edges():
		"krea2", "k2", "kroma", "chimera":
			return 1.0
		_:
			return 4.0


static func lora_profile(checkpoint: String, arch_by_name: Dictionary, override_profile: String) -> String:
	var picked := override_profile.strip_edges()
	if picked != "" and picked != "auto":
		return picked
	var arch := profile_of(checkpoint, arch_by_name)
	if arch == "":
		return "all"
	# The LoRA list is filed by family. Krea 2 files are the ones this desk is for.
	if arch.find("krea") >= 0:
		return "all"
	return arch
