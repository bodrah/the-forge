"""A Krea 2 model is recognised by what is IN the file, not only by its name.

Krealism_V3.1_fp8 and Kreation_v1_fp8 do not say "krea2" in their names, so the Krea 2 list left them out and the
Flux list showed them instead."""
from __future__ import annotations

import json
import struct

import pytest

from prompt_factory import generation_settings as gs


def _make(path, keys):
    hdr = {"__metadata__": {"format": "pt"}}
    for k in keys:
        hdr[k] = {"dtype": "F8_E4M3", "shape": [1], "data_offsets": [0, 1]}
    raw = json.dumps(hdr).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00")


@pytest.fixture()
def models(tmp_path, monkeypatch):
    d = tmp_path / "diffusion_models"
    d.mkdir()
    monkeypatch.setattr(gs, "_ckpt_search_roots", lambda: [str(d)])
    monkeypatch.setattr(gs, "_fam_override", lambda name: "")
    gs._ARCH_CACHE.clear()
    return d


def test_a_prefixed_txtfusion_key_marks_a_file_as_krea2(models):
    _make(models / "Krealism_V3.1_fp8.safetensors",
          ["model.diffusion_model.blocks.0.attn.wq.weight", "model.diffusion_model.txtfusion.projector.weight"])
    assert gs.detect_arch({}, "Krealism_V3.1_fp8.safetensors") == "krea2"


def test_the_krea2_list_takes_it_and_the_flux_list_does_not(models):
    _make(models / "Krealism_V3.1_fp8.safetensors", ["model.diffusion_model.txtfusion.projector.weight"])
    assert gs._is_krea2("Krealism_V3.1_fp8.safetensors", {})
    assert not gs._is_flux("Krealism_V3.1_fp8.safetensors", {})


def test_a_flux_file_without_txtfusion_is_still_flux(models):
    _make(models / "fluxDevThing_fp8.safetensors", ["model.diffusion_model.double_blocks.0.img_attn.qkv.weight"])
    assert not gs._is_krea2("fluxDevThing_fp8.safetensors", {})
    assert gs._is_flux("fluxDevThing_fp8.safetensors", {})


def test_a_name_that_says_krea2_still_counts_without_reading_the_file(models):
    assert gs._is_krea2("someModel_Krea2_fp8.safetensors", {})


def test_a_registry_pin_still_wins(models, monkeypatch):
    _make(models / "Krealism_V3.1_fp8.safetensors", ["model.diffusion_model.txtfusion.projector.weight"])
    monkeypatch.setattr(gs, "_fam_override", lambda name: "flux")
    assert not gs._is_krea2("Krealism_V3.1_fp8.safetensors", {})
