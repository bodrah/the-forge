"""Read a Forge workflow and say the same thing in CivitAI's words.

The Forge sends a ComfyUI workflow (a set of connected nodes). CivitAI's
ready-made Krea 2 job wants plain fields: prompt, size, steps, model ...
Everything comes out of the workflow itself, so the picture uses exactly the
settings the Forge would have used here.

What CivitAI cannot do is refused HERE, before any Buzz is spent.
"""
from __future__ import annotations

import re
from typing import Any, Callable

SAMPLERS = {
    "euler", "euler_ancestral", "euler_cfg_pp", "euler_ancestral_cfg_pp", "heun", "heunpp2", "dpm_2",
    "dpm_2_ancestral", "lms", "dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_2s_ancestral_cfg_pp",
    "dpmpp_sde", "dpmpp_sde_gpu", "dpmpp_2m", "dpmpp_2m_cfg_pp", "dpmpp_2m_sde", "dpmpp_2m_sde_gpu",
    "dpmpp_3m_sde", "dpmpp_3m_sde_gpu", "ddpm", "lcm", "ipndm", "ipndm_v", "deis", "ddim", "uni_pc",
    "uni_pc_bh2", "res_multistep", "er_sde",
}
SCHEDULERS = {"normal", "karras", "exponential", "sgm_uniform", "simple", "ddim_uniform", "beta"}
KNOWN_NODES = {
    "UNETLoader", "CLIPLoader", "VAELoader", "LoraLoader", "LoraLoaderModelOnly", "CLIPTextEncode",
    "ConditioningZeroOut", "EmptyLatentImage", "EmptySD3LatentImage", "KSampler", "VAEDecode",
    "VAEDecodeTiled", "SaveImage", "PreviewImage",
}


class Refused(Exception):
    """CivitAI cannot make this job. The text says why."""


def _need(ok: Any, why: str) -> None:
    if not ok:
        raise Refused(why)


def loadable(air: str) -> str:
    """The name to use when I ask CivitAI to LOAD a model. Asked as "unet" the
    loading fails at once. A picture job uses the model's official name."""
    return re.sub(r"(:krea2:)unet:", r"\1checkpoint:", air, flags=re.I)


def ways(step: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Ways to ask for the same picture, best first. Some of CivitAI's computers
    stop a job without a word and give the Buzz back; then the next way is tried."""
    small = {**step, "seed": step["seed"] % 2**32}          # CivitAI's own page never sends a bigger one
    name = re.sub(r"(:krea2:)unet:", r"\1diffusionmodel:", step["diffusionModel"], flags=re.I)
    out: dict[str, dict[str, Any]] = {"official": step}
    for way, one in (("small seed", small), ("other name", {**small, "diffusionModel": name})):
        if one not in out.values():
            out[way] = one
    return out


def to_input(workflow: dict[str, Any], air_for: Callable[[str, str], str]) -> dict[str, Any]:
    """The "input" of a CivitAI imageGen step. air_for(kind, my name) -> CivitAI's name."""
    _need(isinstance(workflow, dict) and workflow, "the job is empty")
    nodes = {str(k): v for k, v in workflow.items() if isinstance(v, dict)}
    for n in nodes.values():
        _need(n.get("class_type") in KNOWN_NODES,
              f"CivitAI cannot do this kind of job here ({n.get('class_type')})")

    def node(ref: Any) -> dict[str, Any]:
        got = nodes.get(str(ref[0])) if isinstance(ref, (list, tuple)) and ref else None
        _need(got, "the job is broken (a part is not connected)")
        return got  # type: ignore[return-value]

    samplers = [n for n in nodes.values() if n["class_type"] == "KSampler"]
    _need(len(samplers) == 1, "CivitAI can only do a job with one sampler")
    k = samplers[0]["inputs"]
    _need(float(k.get("denoise", 1.0)) >= 0.999, "CivitAI cannot start from another picture here")

    latent = node(k["latent_image"])
    _need(latent["class_type"] in ("EmptyLatentImage", "EmptySD3LatentImage"),
          "CivitAI cannot start from another picture here")

    # model: sampler <- LoRA <- LoRA <- model file
    loras: dict[str, float] = {}
    cur = node(k["model"])
    while cur["class_type"] in ("LoraLoader", "LoraLoaderModelOnly"):
        ins = cur["inputs"]
        weight = float(ins.get("strength_model", 1.0))
        if weight:
            air = air_for("loras", str(ins["lora_name"]))
            _need(":krea2:" in air.lower(), f"CivitAI says '{ins['lora_name']}' is not a Krea 2 LoRA")
            loras[air] = round(loras.get(air, 0.0) + weight, 4)
        cur = node(ins["model"])
    _need(cur["class_type"] == "UNETLoader", "this model type cannot run on CivitAI")
    unet = str(cur["inputs"]["unet_name"])
    clips = [n for n in nodes.values() if n["class_type"] == "CLIPLoader"]
    _need(any(str(c["inputs"].get("type")) == "krea2" for c in clips), "only Krea 2 jobs can run on CivitAI")
    model = air_for("diffusion_models", unet)
    _need(":krea2:" in model.lower(), "CivitAI says this is not a Krea 2 model")

    def text(ref: Any) -> str | None:
        n = node(ref)
        if n["class_type"] == "ConditioningZeroOut":
            return None
        _need(n["class_type"] == "CLIPTextEncode", "this job has a prompt part CivitAI does not know")
        return str(n["inputs"].get("text") or "")

    prompt, negative = text(k["positive"]) or "", text(k["negative"])
    _need(prompt.strip(), "the prompt is empty")
    _need(len(prompt) <= 10000 and len(negative or "") <= 10000, "the prompt is too long for CivitAI")

    size = latent["inputs"]
    w, h, n = int(size["width"]), int(size["height"]), int(size.get("batch_size") or 1)
    _need(64 <= w <= 2048 and 64 <= h <= 2048, f"CivitAI cannot make {w}x{h}")
    _need(1 <= n <= 12, f"CivitAI cannot make {n} pictures in one job")
    steps, cfg = int(k["steps"]), float(k["cfg"])
    _need(1 <= steps <= 150 and 0 <= cfg <= 30, f"CivitAI cannot do {steps} steps with CFG {cfg}")
    sampler, scheduler = str(k["sampler_name"]), str(k["scheduler"])
    _need(sampler in SAMPLERS, f"CivitAI does not have the sampler '{sampler}'")
    _need(scheduler in SCHEDULERS, f"CivitAI does not have the scheduler '{scheduler}'")

    out: dict[str, Any] = {
        # "raw" = plain Krea 2, not Turbo. The model file below is mine either way.
        "engine": "comfy", "ecosystem": "krea2", "model": "raw", "operation": "createImage",
        "diffusionModel": model, "prompt": prompt, "width": w, "height": h, "steps": steps,
        "cfgScale": cfg, "seed": int(k["seed"]), "sampler": sampler, "scheduler": scheduler,
        "quantity": n, "outputFormat": "png",
    }
    if negative:
        out["negativePrompt"] = negative
    if loras:
        out["loras"] = loras
    return out
