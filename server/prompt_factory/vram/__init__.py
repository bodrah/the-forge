"""VRAM efficiency helpers (outline §5) + tier lookup (outline §3)."""
from __future__ import annotations

from prompt_factory.vram.efficiency import (
    EfficiencyPolicy,
    policy_for_vram,
    comfy_free_memory,
    should_force_tiled_vae,
    should_force_unload,
    tier_for_vram,
    inject_tiled_vae_decode,
)

__all__ = [
    "EfficiencyPolicy",
    "policy_for_vram",
    "comfy_free_memory",
    "should_force_tiled_vae",
    "should_force_unload",
    "tier_for_vram",
    "inject_tiled_vae_decode",
]
