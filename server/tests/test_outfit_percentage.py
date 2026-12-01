"""The Mountain: "keep my Master outfit on N% of jobs".

A job that keeps the Master outfit gets no alternate outfit and keeps the Master's clothes in its prompt.
Every other job gets an alternate outfit and loses the Master's clothes."""
from __future__ import annotations

import json

import pytest

from prompt_factory.llm import client
from prompt_factory.scene import taxonomy

IDENTITY = ("woman age 25, long black hair, a black baseball cap, wearing an oversized black jacket with pink lining, "
            "black fingerless gloves, sharp focus")


@pytest.fixture()
def run(monkeypatch):
    seen = {}

    def fake_chat(base_url, model, messages, **kw):
        seen["user"] = messages[1]["content"]
        return json.dumps({"scene": "she reads on a mossy bench, warm lantern light", "pose": "sitting",
                           "action": "reading", "outfit": "x", "setting": "garden", "nsfw_level": "sfw"})

    monkeypatch.setattr(client, "ollama_native_chat", fake_chat)
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: IDENTITY)
    monkeypatch.setattr(client, "style_prefix", lambda: "")

    def go(**kw):
        out = client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt=IDENTITY,
                                                    profile="krea2", **kw)
        return seen["user"], out["positive"]
    return go


def test_alternate_outfit_job_drops_the_master_clothes(run):
    user, positive = run(required_assignment={"setting": "garden", "outfit": "swimsuit_modest"})
    assert "jacket" not in positive and "gloves" not in positive and "baseball cap" not in positive
    assert "woman age 25" in positive and "swimsuit_modest" in positive


def test_keep_job_keeps_the_master_clothes_and_asks_for_no_clothes(run):
    user, positive = run(required_assignment={"setting": "garden"}, keep_default_outfit=True)
    assert "oversized black jacket" in positive and "fingerless gloves" in positive
    assert "Do NOT mention any clothing" in user


def test_keep_job_with_no_palette_does_not_invent_an_outfit(run):
    user, _ = run(required_assignment=None, keep_default_outfit=True)
    assert "choose a fresh location, action, and pose" in user


def test_the_percentage_is_saved_clamped_and_defaults_to_25(tmp_path):
    p = tmp_path / "g.yaml"
    assert taxonomy.load_guidance_state(p)["default_outfit_pct"] == 25
    assert taxonomy.save_guidance_state({"default_outfit_pct": 40}, p)["default_outfit_pct"] == 40
    assert taxonomy.load_guidance_state(p)["default_outfit_pct"] == 40
    assert taxonomy.save_guidance_state({"default_outfit_pct": 250}, p)["default_outfit_pct"] == 100
    assert taxonomy.save_guidance_state({"default_outfit_pct": -5}, p)["default_outfit_pct"] == 0
    assert taxonomy.save_guidance_state({"default_outfit_pct": "junk"}, p)["default_outfit_pct"] == 25
