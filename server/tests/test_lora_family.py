"""Krea 2 checkpoints must keep their Krea LoRAs.

The regression: a Kroma checkpoint (file name has no "krea" in it) was filed
under Illustrious, so the NSFW filter dropped the user's Krea 2 LoRA and the
picture was made without it — with only a line in the notes to say so."""
from __future__ import annotations

import pytest

from prompt_factory.nsfw.ffrince import (
    checkpoint_base_family,
    lora_compatible_with_family,
    strip_incompatible_lora_tags,
)

LORA = "maka2-krea-2-base-epoch-10.safetensors"


@pytest.mark.parametrize(
    "ckpt",
    [
        "chimeraCenterKroma_v10Fp8.safetensors",
        "krea2_turbo_fp8.safetensors",
        "realDream_krea2V3_3286566.safetensors",
        "Flux\\fluxDev.safetensors",
    ],
)
def test_krea_family_checkpoints_are_krea(ckpt):
    assert checkpoint_base_family(ckpt) == "fluxkrea2"


@pytest.mark.parametrize("pid", ["krea2", "k2", "kroma", "chimera", "fluxkrea2", "flux"])
def test_krea_profile_ids_are_krea(pid):
    assert checkpoint_base_family("anything.safetensors", profile_id=pid) == "fluxkrea2"


def test_illustrious_and_anima_are_unchanged():
    assert checkpoint_base_family("waiNSFWIllustrious_v140.safetensors") == "illustrious"
    assert checkpoint_base_family("anima_base.safetensors") == "anima"
    assert checkpoint_base_family("", profile_id="illustrious") == "illustrious"


def test_a_krea_lora_survives_on_a_kroma_checkpoint():
    fam = checkpoint_base_family("chimeraCenterKroma_v10Fp8.safetensors", profile_id="krea2")
    assert lora_compatible_with_family(LORA, fam)
    kept, removed = strip_incompatible_lora_tags(f"a woman, <lora:{LORA}:1>", fam)
    assert removed == []
    assert LORA in kept


def test_a_krea_lora_is_still_refused_on_illustrious():
    assert not lora_compatible_with_family(LORA, "illustrious")
