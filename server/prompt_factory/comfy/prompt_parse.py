"""Parse <lora:...> and embedding: tokens from stitched prompts."""
from __future__ import annotations

import re
from dataclasses import dataclass


LORA_RE = re.compile(
    # The weight takes an optional minus: sliders are USED at negative weight
    # (age down, detail down). Without it, <lora:x:-1> failed to match and the
    # whole tag — LoRA included — silently vanished from every render.
    r"<lora:([^:>]+)(?::(-?[0-9]*\.?[0-9]+))?>",
    re.IGNORECASE,
)
# embedding:Name or embedding:Folder\Name (no spaces)
EMB_RE = re.compile(
    r"(?:^|[\s,])embedding:([^\s,]+)",
    re.IGNORECASE,
)


@dataclass
class ParsedLora:
    name: str
    weight: float = 1.0


def parse_loras(text: str) -> list[ParsedLora]:
    """
    Extract LoRAs for Comfy LoraLoader.
    Names must match folder_paths listing exactly on Windows (backslash + .safetensors).
    """
    out: list[ParsedLora] = []
    seen: set[str] = set()
    for m in LORA_RE.finditer(text or ""):
        name = m.group(1).strip().replace("/", "\\")
        low = name.lower()
        # Comfy LoraLoader list includes the extension — do not strip it.
        if not low.endswith((".safetensors", ".pt", ".ckpt", ".bin")):
            name = name + ".safetensors"
        w = float(m.group(2)) if m.group(2) else 1.0
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(ParsedLora(name=name, weight=w))
    return out


def strip_lora_tags(text: str) -> str:
    t = LORA_RE.sub(" ", text or "")
    t = re.sub(r"\s+,", ",", t)
    t = re.sub(r",\s*,", ", ", t)
    return " ".join(t.split()).strip(" ,")


def parse_embeddings(text: str) -> list[str]:
    return [m.group(1).strip() for m in EMB_RE.finditer(" " + (text or ""))]
