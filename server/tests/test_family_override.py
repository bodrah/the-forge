"""A model's family can be pinned by hand in the Registry."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompt_factory import generation_settings as gs  # noqa: E402
from prompt_factory import model_names as mn  # noqa: E402


def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(mn, "NAMES_PATH", tmp_path / "names.json")
    monkeypatch.setattr(mn, "_ov_cache", (-1.0, {}))


def test_pinned_family_wins_over_the_sniffer(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    assert gs.detect_arch({}, "anima/animosity.safetensors") is None  # no file on disk
    mn.set_family("anima/animosity.safetensors", "krea2")
    assert gs.detect_arch({}, "anima/animosity.safetensors") == "krea2"
    assert gs.detect_arch({}, "anima" + chr(92) + "ANIMOSITY.safetensors") == "krea2"


def test_pin_survives_a_rename_and_auto_clears_it(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    mn.set_family("m.safetensors", "flux")
    mn.set_name("m.safetensors", "My Model", source="manual")
    assert mn.load_names()["m.safetensors"]["family"] == "flux"
    mn.set_name("m.safetensors", "", source="manual")        # clear the name only
    assert mn.family_override("m.safetensors") == "flux"
    mn.set_family("m.safetensors", "")                        # back to automatic
    assert mn.family_override("m.safetensors") == ""
    assert "m.safetensors" not in mn.load_names()


def test_unknown_family_is_ignored(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    mn.set_family("m.safetensors", "banana")
    assert mn.family_override("m.safetensors") == ""


def test_pin_moves_a_model_between_the_krea2_and_flux_lists(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    assert gs._is_krea2("mystery_k2.safetensors") is False
    mn.set_family("mystery_k2.safetensors", "krea2")
    assert gs._is_krea2("mystery_k2.safetensors") is True
    mn.set_family("krea2_turbo.safetensors", "illustrious")   # name says Krea 2, user says no
    assert gs._is_krea2("krea2_turbo.safetensors") is False


def _tree(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    base = tmp_path / "Models"
    for d in ("checkpoints/anima", "checkpoints/illustrious", "diffusion_models"):
        (base / d).mkdir(parents=True)
    monkeypatch.setattr(mn, "_ckpt_roots", lambda: [base / "checkpoints", base / "diffusion_models"])
    return base


def test_krea2_pin_moves_the_file_and_its_name(monkeypatch, tmp_path):
    base = _tree(monkeypatch, tmp_path)
    f = base / "checkpoints" / "anima" / "mystery.safetensors"
    f.write_bytes(b"x" * 10)
    (base / "checkpoints" / "anima" / "mystery.preview.png").write_bytes(b"p")
    old = "anima" + chr(92) + "mystery.safetensors"
    mn.set_name(old, "Mystery", source="manual")

    plan = mn.plan_move(old, "krea2")
    new = mn.do_move(plan, old)

    assert new == "mystery.safetensors"
    assert (base / "diffusion_models" / "mystery.safetensors").read_bytes() == b"x" * 10
    assert (base / "diffusion_models" / "mystery.preview.png").exists()
    assert not f.exists()
    assert mn.load_names()[new]["friendly"] == "Mystery"
    assert old not in mn.load_names()


def test_already_in_place_is_not_moved(monkeypatch, tmp_path):
    base = _tree(monkeypatch, tmp_path)
    (base / "diffusion_models" / "k.safetensors").write_bytes(b"x")
    assert mn.plan_move("k.safetensors", "krea2") is None


def test_illustrious_pin_goes_to_checkpoints(monkeypatch, tmp_path):
    base = _tree(monkeypatch, tmp_path)
    (base / "diffusion_models" / "sdxl.safetensors").write_bytes(b"x")
    plan = mn.plan_move("sdxl.safetensors", "illustrious")
    new = mn.do_move(plan, "sdxl.safetensors")
    assert new == "illustrious" + chr(92) + "sdxl.safetensors" or new == "illustrious/sdxl.safetensors"
    assert (base / "checkpoints" / "illustrious" / "sdxl.safetensors").is_file()


def test_a_file_in_the_way_stops_the_move(monkeypatch, tmp_path):
    import pytest as _pt
    base = _tree(monkeypatch, tmp_path)
    (base / "checkpoints" / "anima" / "m.safetensors").write_bytes(b"a")
    (base / "diffusion_models" / "m.safetensors").write_bytes(b"b")
    with _pt.raises(ValueError):
        mn.plan_move("anima" + chr(92) + "m.safetensors", "krea2")
    assert (base / "checkpoints" / "anima" / "m.safetensors").read_bytes() == b"a"
