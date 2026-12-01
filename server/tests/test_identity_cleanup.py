"""Identity extraction: no stray "<" and no cut-off phrases; the style opener's own words are not repeated."""
from __future__ import annotations

import json

from prompt_factory.llm import client

MASTER = ("painterly illustration with visible brush strokes of, a woman age 25, soft round cheeks, "
          "long straight black hair falling past her shoulders with a few deep plum strands near the face, "
          "dark gray eyes with heavy black winged eyeliner")


def _extract(monkeypatch, traits):
    client._IDENTITY_CACHE.clear()
    monkeypatch.setattr(client, "ollama_native_chat", lambda *a, **k: json.dumps({"identity_traits": traits}))
    return client.extract_identity_from_master(base_url="http://x", model_id="m", master=MASTER)


def test_a_lone_angle_bracket_trait_is_dropped(monkeypatch):
    out = _extract(monkeypatch, ["woman age 25", "soft round cheeks",
                                 "long straight black hair falling past her shoulders with a few deep plum strands "
                                 "near the face", "<"])
    assert "<" not in out
    assert "with a few deep plum strands near the face" in out


def test_a_cut_off_tag_is_dropped_but_a_whole_tag_is_kept(monkeypatch):
    out = _extract(monkeypatch, ["woman age 25", "soft round cheeks", "dark gray eyes", "<segment:face",
                                 "<lora:x.safetensors:1>"])
    assert "<segment:face" not in out and "<lora:x.safetensors:1>" in out


def test_the_schema_allows_long_phrases(monkeypatch):
    seen = {}

    def fake(base_url, model, messages, schema=None, **kw):
        seen["max"] = schema["properties"]["identity_traits"]["items"]["maxLength"]
        return json.dumps({"identity_traits": ["woman age 25", "soft round cheeks", "dark gray eyes"]})

    client._IDENTITY_CACHE.clear()
    monkeypatch.setattr(client, "ollama_native_chat", fake)
    client.extract_identity_from_master(base_url="http://x", model_id="m", master=MASTER)
    assert seen["max"] >= 150


def test_opener_words_are_not_repeated_in_the_identity(monkeypatch):
    opener = "painterly illustration with visible brush strokes of,"
    monkeypatch.setattr(client, "ollama_native_chat", lambda *a, **k: json.dumps(
        {"scene": "she waits in a quiet alley under neon light", "pose": "standing", "action": "waiting",
         "outfit": "coat", "setting": "alley", "nsfw_level": "sfw"}))
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: (
        "painterly illustration, visible brush strokes, woman age 25, soft round cheeks"))
    monkeypatch.setattr(client, "style_prefix", lambda: opener)
    pos = client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt=MASTER,
                                                profile="krea2")["positive"]
    assert pos.startswith(opener + " woman age 25")
    assert pos.lower().count("painterly illustration") == 1 and pos.lower().count("visible brush strokes") == 1
