"""Model Downloads tab: CivitAI + HuggingFace (outline §4).

Design guided by:
  - ComfyUI-DonutNodes (hash lookup, local API key in config.yaml, nsfw-aware cache)
  - Civicomfy (search, type→folder map, Bearer auth, resume/chunked downloads)
"""
from __future__ import annotations

from prompt_factory.downloads.keys import (
    KeysStatus,
    get_civitai_key,
    get_hf_token,
    load_download_keys,
    save_download_keys,
)
from prompt_factory.downloads.civitai import CivitaiClient, TYPE_TO_SUBDIR
from prompt_factory.downloads.family import family_for_base_model, filter_by_family
from prompt_factory.downloads import manager as download_manager
from prompt_factory.downloads import hf as hf_api

__all__ = [
    "KeysStatus",
    "get_civitai_key",
    "get_hf_token",
    "load_download_keys",
    "save_download_keys",
    "CivitaiClient",
    "TYPE_TO_SUBDIR",
    "family_for_base_model",
    "filter_by_family",
    "download_manager",
    "hf_api",
]
