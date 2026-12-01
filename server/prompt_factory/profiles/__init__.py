"""Swappable generation profiles: image bases + animation backends."""
from __future__ import annotations

from prompt_factory.profiles.registry import (
    ANIM_BACKENDS,
    IMAGE_PROFILES,
    get_anim_backend,
    get_image_profile,
    list_anim_for_vram,
    list_image_for_vram,
)

__all__ = [
    "IMAGE_PROFILES",
    "ANIM_BACKENDS",
    "get_image_profile",
    "get_anim_backend",
    "list_image_for_vram",
    "list_anim_for_vram",
]
