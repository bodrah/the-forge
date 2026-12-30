"""Settings > Decrees > "Krea 2 memory" (2026-12-24: an fp8 file was unpacked from 12.6 to 24.4 GB, and a new prompt took minutes on the CPU)."""
from __future__ import annotations

import json
import struct

import pytest

from prompt_factory import generation_settings as gs
from prompt_factory import small_model as sm

HERE = {"paths": {"comfy_url": "http://127.0.0.1:7823"}}


def _make(path, dtype, extra=None, meta=None):
    head = {"__metadata__": {"format": "pt", **(meta or {})}, "blocks.0.attn.wq.weight": {"dtype": dtype, "shape": [90], "data_offsets": [0, 90]},
            "blocks.0.norm.weight": {"dtype": "BF16", "shape": [5], "data_offsets": [90, 100]}, **(extra or {})}
    raw = json.dumps(head).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00" * 100)


@pytest.fixture()
def models(tmp_path, monkeypatch):
    d = tmp_path / "diffusion_models"
    d.mkdir()
    monkeypatch.setattr(gs, "_ckpt_search_roots", lambda: [str(d)])
    _make(d / "a_Krea2_fp8.safetensors", "F8_E4M3")
    _make(d / "a_Krea2_bf16.safetensors", "BF16")
    return d


def test_an_fp8_file_stays_fp8(models):
    assert sm.weight_dtype("krea2", "a_Krea2_fp8.safetensors", HERE) == "fp8_e4m3fn"


def test_a_big_file_and_other_families_are_left_alone(models):
    assert sm.weight_dtype("krea2", "a_Krea2_bf16.safetensors", HERE) is None
    assert sm.weight_dtype("anima", "a_Krea2_fp8.safetensors", HERE) is None
    assert sm.weight_dtype("krea2", "gone.safetensors", HERE) is None
    assert sm.weight_dtype("krea2", "a_Krea2.gguf", HERE) is None


def test_scaled_files_are_left_alone(models):
    _make(models / "s1.safetensors", "F8_E4M3", {"blocks.0.attn.wq.scale_weight": {"dtype": "F32", "shape": [], "data_offsets": [100, 104]}})
    _make(models / "s2.safetensors", "F8_E4M3", meta={"_quantization_metadata": "{}"})
    assert sm.weight_dtype("krea2", "s1.safetensors", HERE) is None
    assert sm.weight_dtype("krea2", "s2.safetensors", HERE) is None


def test_only_this_pc(models):
    name = "a_Krea2_fp8.safetensors"
    assert sm.weight_dtype("krea2", name, HERE, paid=True) is None
    assert sm.weight_dtype("krea2", name, {"paths": {"comfy_url": "http://192.168.1.9:8188"}}) is None
    assert sm.weight_dtype("krea2", name, {"paths": {"comfy_url": "http://127.0.0.1:7860/api/agentbox/x/y"}}) is None


def test_full_is_the_way_it_was(models):
    name = "a_Krea2_fp8.safetensors"
    assert sm.weight_dtype("krea2", name, {**HERE, "krea2": {"memory": "full"}}) is None
    assert sm.weight_dtype("krea2", name, {**HERE, "krea2": {"memory": "low"}}) == "fp8_e4m3fn"
    assert sm.choice({}) == sm.choice(None) == sm.choice({"krea2": None}) == sm.choice({"krea2": {"memory": "?"}}) == "low"


def test_it_reaches_the_loader_node(models):
    from prompt_factory.comfy.graphs import build_profile_workflow

    small = sm.weight_dtype("krea2", "a_Krea2_fp8.safetensors", HERE)
    wf = build_profile_workflow("krea2", model="a_Krea2_fp8.safetensors", positive="x", negative="", seed=1, width=64, height=64, steps=1, cfg=1.0,
                                sampler_name="euler", scheduler="simple", loras=[], filename_prefix="t", profile_opts={"weight_dtype": small})
    assert [n["inputs"]["weight_dtype"] for n in wf.values() if n["class_type"] == "UNETLoader"] == ["fp8_e4m3fn"]


class Engine:
    def __init__(self, has=True, argv=("main.py", "--lowvram"), gb=8.0, kind="cuda", cards=1):
        self.has, self.d = has, {"system": {"argv": list(argv)}, "devices": [{"type": kind, "vram_total": int(gb * 2**30)}] * cards}

    def has_node(self, name):
        return self.has and name == "SelectCLIPDevice"

    def system_stats(self):
        return self.d


class Lora:
    def __init__(self, name, weight=1.0):
        self.name, self.weight = name, weight


@pytest.fixture()
def reader(models, tmp_path, monkeypatch):
    d = tmp_path / "loras" / "sub"
    d.mkdir(parents=True)
    _make(d / "look.safetensors", "BF16", {"diffusion_model.txtfusion.projector.lora_A.weight": {"dtype": "BF16", "shape": [], "data_offsets": [0, 0]}})
    _make(d / "words.safetensors", "BF16", {"text_encoders.qwen3vl.lora_A.weight": {"dtype": "BF16", "shape": [], "data_offsets": [0, 0]}})
    enc = tmp_path / "text_encoders"
    enc.mkdir()
    with (enc / "qwen3vl_4b_fp8_scaled.safetensors").open("wb") as f:
        f.seek(5 * 2**20 - 1)               # 5 MB stands for 5 GB: see Big
        f.write(b"\0")
    real = sm._model_file

    class Big:
        def __init__(self, path):
            self.path = path

        def stat(self):
            return type("S", (), {"st_size": self.path.stat().st_size * 1024})()

    monkeypatch.setattr(sm, "_model_file", lambda c, folders, name: Big(p) if (p := real(c, folders, name)) and "text_encoders" in folders else p)
    cfg = {"paths": {**HERE["paths"], "model_roots": [str(tmp_path)]}}

    def ask(*loras, engine=None, cfg=cfg, clip=None, **kw):
        sm._card.update(at=0.0, url="", room=0)
        return sm.clip_device("krea2", clip, cfg, [Lora(n) for n in loras], engine or Engine(), **kw)
    ask.cfg = cfg
    return ask


def test_the_card_reads_the_prompt_when_comfyui_saves_memory(reader):
    assert reader() == "gpu:0"
    assert reader(clip="qwen_3_600m.safetensors") == "gpu:0"      # not a Krea 2 reader: the job gets the default one
    assert reader("sub/look.safetensors") == "gpu:0"
    assert reader("sub\\look.safetensors") == "gpu:0"
    assert reader(engine=Engine(argv=["main.py", "--novram"])) == "gpu:0"


def test_a_lora_that_changes_the_text_reader_stays_on_the_processor(reader):
    assert reader("sub/look.safetensors", "sub/words.safetensors") is None
    assert reader("sub/gone.safetensors") is None


def test_every_other_pc_is_left_alone(reader):
    assert reader(engine=Engine(argv=["main.py"])) is None                    # its card reads the prompt already
    assert reader(engine=Engine(argv=["main.py", "--highvram"])) is None
    assert reader(engine=Engine(gb=6.0)) is None                              # no room for the reader
    assert reader(engine=Engine(kind="cpu")) is None
    assert reader(engine=Engine(kind="privateuseone")) is None                # DirectML
    assert reader(engine=Engine(cards=2)) is None
    assert reader(engine=Engine(False)) is None                               # an older ComfyUI
    assert reader(clip="qwen3vl_4b_gone.safetensors") is None
    assert reader(paid=True) is None
    assert reader(cfg={"paths": {"comfy_url": "http://192.168.1.9:8188"}}) is None
    assert reader(cfg={**reader.cfg, "krea2": {"memory": "full"}}) is None


def test_the_card_is_asked_once_in_ten_minutes(reader):
    class Counting(Engine):
        asked = 0

        def system_stats(self):
            self.asked += 1
            return super().system_stats()

    e = Counting()
    assert reader(engine=e) == "gpu:0"
    assert sm.clip_device("krea2", None, reader.cfg, [], e) == "gpu:0" and e.asked == 1


def test_a_busy_comfyui_does_not_send_the_prompt_to_the_processor(reader, monkeypatch):
    """The next picture is made ready while ComfyUI draws, and then it may answer too late."""
    monkeypatch.setattr(sm, "_has_it", set())

    class Busy(Engine):
        base_url, busy = "http://127.0.0.1:7823", False

        def system_stats(self):
            if self.busy:
                raise TimeoutError("busy")
            return super().system_stats()

        def has_node(self, name):
            return not self.busy and super().has_node(name)

    e = Busy()
    assert reader(engine=e) == "gpu:0"
    e.busy = True
    monkeypatch.setitem(sm._card, "at", sm._card["at"] - 601)       # its answer is old: it is asked again
    assert sm.clip_device("krea2", None, reader.cfg, [], e) == "gpu:0"
    assert reader(engine=e) is None                                 # never answered: as before


@pytest.mark.parametrize("device", ["gpu:0", None, "default", "cpu"])
def test_the_job_has_the_node_only_for_the_graphics_chip(device):
    from prompt_factory.comfy.graphs import build_profile_workflow

    wf = build_profile_workflow("krea2", model="a_Krea2_fp8.safetensors", positive="x", negative="", seed=1, width=64, height=64, steps=1, cfg=1.0,
                                sampler_name="euler", scheduler="simple", loras=[Lora("look.safetensors")], filename_prefix="t",
                                profile_opts={"clip_device": device})
    kinds = [n["class_type"] for n in wf.values()]
    lora = next(n for n in wf.values() if n["class_type"] == "LoraLoader")
    clip = next(n for n in wf.values() if n["class_type"] == "CLIPLoader")
    assert ("SelectCLIPDevice" in kinds) == (device == "gpu:0")
    assert lora["inputs"]["clip"] == (["4", 0] if device == "gpu:0" else ["2", 0])
    assert clip["inputs"]["device"] == ("cpu" if device == "cpu" else "default")


def test_the_choice_in_settings_starts_low_and_is_saved(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    import yaml
    from fastapi.testclient import TestClient

    from prompt_factory import auth, shares, users
    from prompt_factory.config import load_config
    from prompt_factory.web.app import create_app

    monkeypatch.setattr(auth, "AUTH_PATH", tmp_path / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", tmp_path / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", tmp_path / "shares.json")
    f = tmp_path / "config.yaml"
    f.write_text("paths:\n  comfy_url: http://127.0.0.1:7823\n", encoding="utf-8")
    c = TestClient(create_app(str(f)))
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200

    def field():
        return next(x for x in c.get("/api/settings/system").json()["fields"] if x["key"] == sm.SETTING)

    def put(v):
        return c.put("/api/settings/system", json={"values": {sm.SETTING: v}})

    assert field()["value"] == "low" and [v for v, _ in field()["choices"]] == ["low", "full"]
    r = put("Full")
    assert r.status_code == 200 and r.json()["changed"] == [sm.SETTING] and r.json()["restart_required"] is False
    assert field()["value"] == "full" and yaml.safe_load(f.read_text(encoding="utf-8"))["krea2"] == {"memory": "full"}
    assert sm.choice(load_config(str(f))) == "full"
    assert put("huge").status_code == 400 and field()["value"] == "full"
    assert put("low").status_code == 200 and sm.choice(load_config(str(f))) == "low"
