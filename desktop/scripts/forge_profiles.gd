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


## Sampler and scheduler names (ComfyUI's KSampler). The server sends the live
## lists (GET /api/sampling); these are used when it cannot.
const SAMPLERS := [
	"euler", "euler_ancestral", "heun", "dpm_2", "dpm_2_ancestral", "lms",
	"dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_sde", "dpmpp_2m",
	"dpmpp_2m_sde", "dpmpp_3m_sde", "ddpm", "lcm", "ipndm", "deis",
	"res_multistep", "er_sde", "uni_pc", "uni_pc_bh2", "ddim",
]
const SCHEDULERS := [
	"simple", "normal", "karras", "exponential", "sgm_uniform", "ddim_uniform",
	"beta", "linear_quadratic", "kl_optimal",
]
## The pair each family is made for (the server's profiles/image/*.py defaults).
const FAMILY_SAMPLING := {
	"anima": ["euler", "simple"],
	"illustrious": ["euler_ancestral", "normal"],
	"fluxkrea2": ["euler", "simple"],
	"krea2": ["euler", "simple"],
}


static func family_key(profile: String) -> String:
	var p := profile.to_lower().strip_edges()
	if p in ["k2", "kroma", "chimera", "krea2"]:
		return "krea2"
	if p in ["flux", "krea", "flux_krea", "fluxkrea2"]:
		return "fluxkrea2"
	return p


## [sampler, scheduler] a family is made for, or [] when the family is unknown.
## from_server: {"anima": {"sampler_name": .., "scheduler": ..}, ..} (GET /api/sampling).
static func sampling_for(profile: String, from_server: Dictionary = {}) -> Array:
	var key := family_key(profile)
	if key == "":
		return []
	var live = from_server.get(key, null)
	if typeof(live) == TYPE_DICTIONARY and str(live.get("scheduler", "")) != "":
		return [str(live.get("sampler_name", "euler")), str(live["scheduler"])]
	return FAMILY_SAMPLING.get(key, []).duplicate()
