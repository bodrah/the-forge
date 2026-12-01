"""The Mountain must ask for plain sentences when the image profile is Krea 2 (or Anima), and tags for SDXL.

It used to treat everything except Anima as tag-based, so a Krea 2 style such as 'painterly' was told to write
"danbooru tags, comma-separated, underscores"."""
from __future__ import annotations

import json

import pytest

from prompt_factory.llm import client


@pytest.fixture()
def seen(monkeypatch):
    """Run one scene request and hand back what the writer was actually asked."""
    asked = {}

    def fake_chat(base_url, model, messages, **kw):
        asked["system"], asked["user"] = messages[0]["content"], messages[1]["content"]
        asked["schema"] = kw.get("schema")
        return json.dumps({
            "scene": "painterly illustration with visible brush strokes of, she leans on a mossy wall, warm lantern light",
            "pose": "leaning", "action": "resting", "outfit": "cloak", "setting": "garden", "nsfw_level": "sfw"})

    monkeypatch.setattr(client, "ollama_native_chat", fake_chat)
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: "woman age 24, long hair")
    monkeypatch.setattr(client, "style_prefix", lambda: "")  # do not read the real style store (it may have an opener)

    def run(profile):
        out = client.evolve_full_prompt_from_master(
            base_url="http://x", model="m", master_prompt="woman age 24, long hair", profile=profile)
        run.asked = asked
        return asked["user"], out
    return run


@pytest.mark.parametrize("profile", ["krea2", "k2", "kroma", "chimera", "anima"])
def test_natural_sentence_families_are_asked_for_sentences(seen, profile):
    user, out = seen(profile)
    assert "natural language, one flowing sentence chain" in user
    assert "danbooru" not in user.lower()
    assert out["positive"].startswith("woman age 24, long hair, painterly illustration")


@pytest.mark.parametrize("profile", ["illustrious", "fluxkrea2", ""])
def test_the_sdxl_style_families_still_get_tags(seen, profile):
    user, _ = seen(profile or "illustrious")
    assert "danbooru tags, comma-separated, underscores" in user


def test_a_long_style_is_not_cut_off_and_is_not_told_a_clashing_word_limit(seen):
    """The painterly line is ~120 words (~850 characters). A 900-character ceiling and a hard '25-80 words' in the
    request cut it off or fought the style's own length."""
    user, _ = seen("krea2")
    schema = seen.asked["schema"]
    assert schema["properties"]["scene"]["maxLength"] >= 2000
    assert "25-80 words. " not in user and "Use the length your instructions give" in user
