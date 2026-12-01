"""The writer must never leave a copied instruction like "gothgirlface is required in EVERY prompt" in a prompt."""
from __future__ import annotations

import json

from prompt_factory.llm import client

IDENTITY = "woman age 25, long black hair, sharp focus"


def _run(monkeypatch, scene):
    monkeypatch.setattr(client, "ollama_native_chat", lambda *a, **k: json.dumps(
        {"scene": scene, "pose": "standing", "action": "waiting", "outfit": "coat", "setting": "alley",
         "nsfw_level": "sfw"}))
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: IDENTITY)
    monkeypatch.setattr(client, "style_prefix", lambda: "")
    return client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt=IDENTITY,
                                                 profile="krea2")["positive"]


def test_copied_instruction_is_cut_down_to_the_word(monkeypatch):
    pos = _run(monkeypatch, "she turns in a narrow alley, mood gothgirlface is required in EVERY prompt exactly as is "
                            "bare skin just visible, neon blue light behind her")
    assert "required" not in pos.lower()
    assert "mood gothgirlface bare skin" in pos


def test_a_plain_use_of_the_word_is_left_alone(monkeypatch):
    pos = _run(monkeypatch, "gothgirlface stands in a narrow alley under neon blue light")
    assert "gothgirlface stands in a narrow alley" in pos
