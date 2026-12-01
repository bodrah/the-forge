"""Krea 2 downloads must end up in models/diffusion_models/.

Small synthetic files only: no network, no real models folder, no real download queue.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from prompt_factory.downloads import krea2
from prompt_factory.downloads.civitai import CivitaiClient
from prompt_factory.downloads.family import family_for_base_model


def make_safetensors(path: Path, names: list[str]) -> Path:
    """A real .safetensors header listing `names` (tiny dummy data)."""
    header = {n: {"dtype": "U8", "shape": [1], "data_offsets": [i, i + 1]} for i, n in enumerate(names)}
    blob = json.dumps(header).encode()
    blob += b" " * ((8 - len(blob) % 8) % 8)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(blob)) + blob + bytes(len(names)))
    return path


KREA2 = ["blocks.0.attn.gate.weight", "blocks.0.attn.wq.weight", "txtfusion.projector.weight", "tproj.0.weight"]
SDXL = ["model.diffusion_model.input_blocks.0.0.weight", "first_stage_model.decoder.conv_in.weight"]


class TestFamilyAndFolder:
    @pytest.mark.parametrize("base,fam", [("Krea 2", "krea2"), ("krea2", "krea2"), ("Flux.1 D", "fluxkrea2"),
                                          ("Flux.1 Krea", "fluxkrea2"), ("Illustrious", "illustrious"),
                                          ("Anima", "anima"), ("", "other")])
    def test_base_model_to_family(self, base, fam):
        assert family_for_base_model(base) == fam

    def test_a_krea2_checkpoint_goes_to_diffusion_models_not_checkpoints(self):
        assert CivitaiClient.subdir_for("Checkpoint", "krea2") == "diffusion_models"
        assert CivitaiClient.subdir_for("UNET", "krea2") == "diffusion_models"
        assert CivitaiClient.subdir_for("LORA", "krea2") == "loras"
        assert CivitaiClient.subdir_for("Checkpoint", "fluxkrea2") == "checkpoints/flux"      # Flux is unchanged

    @pytest.mark.parametrize("text", ["krea2MatureX_fp8_e4m3.safetensors", "Krea 2 NSFW", "krea-2-base", "Krea_2",
                                      "chimeraCenterKroma_v10Fp8", "KREA2"])
    def test_krea2_names(self, text):
        assert krea2.looks_krea2_name(text)

    @pytest.mark.parametrize("text", ["flux1-krea-dev.safetensors", "Flux.1 Krea", "creamy", "krea", "krea20", None, ""])
    def test_other_names_are_left_alone(self, text):
        assert not krea2.looks_krea2_name(text)


class TestRouteSubdir:
    def test_wrong_folders_are_corrected(self):
        for wrong in ("checkpoints", "checkpoints/flux", "checkpoints/illustrious", "diffusion_models/flux",
                      "diffusion_models/anima", "other", "unet", ""):
            assert krea2.route_subdir(wrong, filename="krea2Mature.safetensors") == "diffusion_models", wrong

    def test_already_right_or_a_deliberate_subfolder_is_kept(self):
        assert krea2.route_subdir("diffusion_models", filename="krea2x.safetensors") == "diffusion_models"
        assert krea2.route_subdir("diffusion_models/mine", filename="krea2x.safetensors") == "diffusion_models/mine"

    def test_loras_vaes_and_embeddings_stay_put(self):
        for mt in ("LORA", "LoCon", "VAE", "TextualInversion"):
            assert krea2.route_subdir("loras/flux", filename="Krea 2 NSFW V4.safetensors", model_type=mt) == "loras/flux"

    def test_family_alone_is_enough_and_non_krea_is_untouched(self):
        assert krea2.route_subdir("checkpoints", filename="mystery.safetensors", family="krea2") == "diffusion_models"
        assert krea2.route_subdir("checkpoints", filename="illustriousXL.safetensors") == "checkpoints"
        assert krea2.route_subdir("checkpoints/flux", filename="flux1-krea-dev.safetensors") == "checkpoints/flux"

    def test_hugging_face_repo_name_counts(self):
        assert krea2.route_subdir("checkpoints", filename="model.safetensors", repo_id="someone/Krea2-Base") == "diffusion_models"


class TestHeaderSniff:
    def test_krea2_layouts_are_recognised_with_or_without_the_prefix(self, tmp_path):
        assert krea2.is_krea2_checkpoint(make_safetensors(tmp_path / "a.safetensors", KREA2))
        pref = ["model.diffusion_model." + n for n in KREA2]
        assert krea2.is_krea2_checkpoint(make_safetensors(tmp_path / "b.safetensors", pref))

    def test_other_models_and_broken_files_are_not(self, tmp_path):
        assert not krea2.is_krea2_checkpoint(make_safetensors(tmp_path / "sdxl.safetensors", SDXL))
        assert not krea2.is_krea2_checkpoint(make_safetensors(tmp_path / "half.safetensors", ["blocks.0.attn.gate.weight"]))
        (tmp_path / "junk.safetensors").write_bytes(b"not a model")
        assert not krea2.is_krea2_checkpoint(tmp_path / "junk.safetensors")
        assert not krea2.is_krea2_checkpoint(tmp_path / "missing.safetensors")


class TestRerouteAfterDownload:
    def test_a_krea2_file_in_checkpoints_is_moved_to_diffusion_models(self, tmp_path):
        models = tmp_path / "models"
        f = make_safetensors(models / "checkpoints" / "flux" / "k.safetensors", KREA2)
        new = krea2.reroute_after_download(f)
        assert new == models / "diffusion_models" / "k.safetensors"
        assert new.is_file() and not f.exists()

    def test_a_name_clash_never_overwrites(self, tmp_path):
        models = tmp_path / "models"
        make_safetensors(models / "diffusion_models" / "k.safetensors", SDXL)             # something already there
        f = make_safetensors(models / "checkpoints" / "k.safetensors", KREA2)
        new = krea2.reroute_after_download(f)
        assert new.name == "k-2.safetensors" and new.is_file()
        assert krea2.is_krea2_checkpoint(new) and not krea2.is_krea2_checkpoint(models / "diffusion_models" / "k.safetensors")

    def test_everything_else_stays_where_it_is(self, tmp_path):
        models = tmp_path / "models"
        sdxl = make_safetensors(models / "checkpoints" / "x.safetensors", SDXL)
        assert krea2.reroute_after_download(sdxl) is None and sdxl.is_file()
        right = make_safetensors(models / "diffusion_models" / "k.safetensors", KREA2)
        assert krea2.reroute_after_download(right) is None and right.is_file()
        lora = make_safetensors(models / "loras" / "l.safetensors", KREA2)
        assert krea2.reroute_after_download(lora) is None
        gguf = models / "checkpoints" / "k.gguf"
        gguf.write_bytes(b"x")
        assert krea2.reroute_after_download(gguf) is None


class TestEnqueueRoute:
    def test_the_enqueue_route_corrects_the_folder_before_queueing(self, tmp_path, monkeypatch):
        pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient

        from prompt_factory.downloads import download_manager
        from prompt_factory.web.app import create_app

        (tmp_path / "data").mkdir()
        cfgfile = tmp_path / "config.yaml"
        cfgfile.write_text("paths:\n  outputs: %s\n  models_root: %s\nauth:\n  enabled: false\n"
                           % ((tmp_path / "outputs").as_posix(), (tmp_path / "models").as_posix()), encoding="utf-8")
        seen: dict = {}

        def fake_enqueue(**kw):                         # never starts a real download thread
            seen.update(kw)
            from prompt_factory.downloads.manager import DownloadJob
            return DownloadJob(id="t1", source=kw["source"], url=kw["url"], dest="x", filename=kw["filename"],
                               subdir=kw["subdir"], status="done")

        monkeypatch.setattr(download_manager, "enqueue", fake_enqueue)
        monkeypatch.setattr(download_manager, "post_download_refresh", lambda c: {})
        with TestClient(create_app(str(cfgfile))) as c:
            r = c.post("/api/downloads/enqueue", json={
                "url": "https://example.invalid/m.safetensors", "filename": "krea2MatureX_fp8_e4m3.safetensors",
                "subdir": "checkpoints", "source": "url", "model_type": "Checkpoint", "refresh_after": False})
            assert r.status_code == 200, r.text
            assert seen["subdir"] == "diffusion_models"
            c.post("/api/downloads/enqueue", json={
                "url": "https://example.invalid/l.safetensors", "filename": "Krea 2 NSFW V4.safetensors",
                "subdir": "loras", "source": "url", "model_type": "LORA", "refresh_after": False})
            assert seen["subdir"] == "loras"
            c.post("/api/downloads/enqueue", json={
                "url": "https://example.invalid/i.safetensors", "filename": "illustriousXL.safetensors",
                "subdir": "checkpoints/illustrious", "source": "url", "refresh_after": False})
            assert seen["subdir"] == "checkpoints/illustrious"
