"""Required tags: code adds them at the very END of the prompt, after the writer is done."""
from __future__ import annotations

import json

from prompt_factory.llm import client

IDENTITY = "woman age 25, long black hair, sharp focus"
LORA = "<lora:gothgirlface-krea-2-base-epoch-10.safetensors:1>"


def _run(monkeypatch, scene, tags, opener=""):
    monkeypatch.setattr(client, "ollama_native_chat", lambda *a, **k: json.dumps(
        {"scene": scene, "pose": "standing", "action": "waiting", "outfit": "coat", "setting": "alley",
         "nsfw_level": "sfw"}))
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: IDENTITY)
    monkeypatch.setattr(client, "style_prefix", lambda: opener)
    return client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt=IDENTITY,
                                                 profile="krea2", required_tags=tags)["positive"]


def test_tags_go_last_in_the_order_given(monkeypatch):
    pos = _run(monkeypatch, "she waits in a quiet alley under neon light", f"gothgirlface, {LORA}")
    assert pos.endswith(f"gothgirlface, {LORA}")


def test_tags_come_after_the_style_opener_and_everything_else(monkeypatch):
    pos = _run(monkeypatch, "she waits in a quiet alley", "gothgirlface", opener="painterly illustration of,")
    assert pos.startswith("painterly illustration of,") and pos.endswith(", gothgirlface")


def test_the_writers_own_copy_is_removed_so_the_tag_shows_once(monkeypatch):
    pos = _run(monkeypatch, "gothgirlface stands in a quiet alley, gothgirlface looks up", "gothgirlface")
    assert pos.lower().count("gothgirlface") == 1 and pos.endswith("gothgirlface")


def test_a_lora_tag_is_never_cut_by_a_word_tag(monkeypatch):
    pos = _run(monkeypatch, f"she waits in an alley, {LORA}", "gothgirlface")
    assert LORA in pos and pos.endswith("gothgirlface")


def test_no_tags_changes_nothing(monkeypatch):
    pos = _run(monkeypatch, "she waits in a quiet alley", "")
    assert pos.endswith("she waits in a quiet alley")
    assert _run(monkeypatch, "she waits in a quiet alley", None) == pos
