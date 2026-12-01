"""Saving the model must not throw away the size, steps and CFG saved with it.

Real bug: every Queue press saved {checkpoint, image_profile, width, height, steps, cfg}, but the saver patched only the
checkpoint line and returned. config.yaml kept 12 steps / CFG 2.5 forever, and The Mountain reloaded those on every
refresh and after every queued job."""
from __future__ import annotations

import yaml

from prompt_factory.generation_settings import set_generation_in_yaml

CONFIG = """\
# my notes about this file
paths:
  outputs: D:/Forge/Galleries/mine   # keep this
generation:
  image_profile: anima
  checkpoint: anima/old.safetensors
  width: 832
  height: 1216
  steps: 12      # was tuned by hand
  cfg: 2.5
  sampler_name: euler
batch:
  jobs_per_round: 10
"""


def run(tmp_path, updates, text=CONFIG):
    p = tmp_path / "config.yaml"
    p.write_text(text, encoding="utf-8")
    set_generation_in_yaml(p, updates)
    return p.read_text(encoding="utf-8"), yaml.safe_load(p.read_text(encoding="utf-8"))


def test_a_save_that_includes_the_model_keeps_everything_else_too(tmp_path):
    text, data = run(tmp_path, {"checkpoint": "chimeraCenterKroma_v10Fp8.safetensors", "image_profile": "krea2",
                                "width": 1024, "height": 1024, "steps": 8, "cfg": 1.0})
    g = data["generation"]
    assert g["checkpoint"] == "chimeraCenterKroma_v10Fp8.safetensors"
    assert (g["image_profile"], g["width"], g["height"], g["steps"], g["cfg"]) == ("krea2", 1024, 1024, 8, 1.0)


def test_a_windows_style_model_path_survives(tmp_path):
    _, data = run(tmp_path, {"checkpoint": "anima\\vetehine Crimson.safetensors", "steps": 20})
    assert data["generation"]["checkpoint"] == "anima\\vetehine Crimson.safetensors"
    assert data["generation"]["steps"] == 20


def test_comments_and_other_sections_are_left_alone(tmp_path):
    text, data = run(tmp_path, {"checkpoint": "m.safetensors", "steps": 8, "cfg": 1.0})
    assert "# my notes about this file" in text and "# keep this" in text
    assert data["paths"]["outputs"] == "D:/Forge/Galleries/mine"
    assert data["batch"]["jobs_per_round"] == 10 and data["generation"]["sampler_name"] == "euler"


def test_it_changes_the_generation_block_only(tmp_path):
    """`steps:` / `cfg:` appear in other places in real configs; only the generation block may change."""
    text = CONFIG + "face_redraw:\n  steps: 99\n  cfg: 9.0\n"
    _, data = run(tmp_path, {"steps": 8, "cfg": 1.0}, text)
    assert data["generation"]["steps"] == 8 and data["generation"]["cfg"] == 1.0
    assert data["face_redraw"] == {"steps": 99, "cfg": 9.0}


def test_a_key_with_no_line_yet_is_added_by_rewriting_the_file(tmp_path):
    _, data = run(tmp_path, {"checkpoint": "m.safetensors", "guidance": 3.5})
    assert data["generation"]["guidance"] == 3.5 and data["generation"]["checkpoint"] == "m.safetensors"


def test_a_save_with_no_model_still_works(tmp_path):
    _, data = run(tmp_path, {"image_profile": "illustrious"})
    assert data["generation"]["image_profile"] == "illustrious" and data["generation"]["width"] == 832
