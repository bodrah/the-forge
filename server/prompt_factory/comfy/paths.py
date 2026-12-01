"""ComfyUI model path naming on this host."""
from __future__ import annotations


def comfy_model_path(name: str) -> str:
    """
    Nested model names on Windows Comfy use backslashes
    (e.g. illustrious_checkpoints\\foo.safetensors).
    Forward slashes fail value_not_in_list validation.
    """
    return (name or "").replace("/", "\\")
