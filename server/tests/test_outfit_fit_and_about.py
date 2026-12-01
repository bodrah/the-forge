"""The Mountain Transmute: the outfit must fit the place, and the 'About her' notes reach the writer."""
from __future__ import annotations

import json

import pytest

from prompt_factory.llm import client

IDENTITY = "woman age 25, long black hair, wearing an oversized black jacket, sharp focus"


@pytest.fixture()
def run(monkeypatch):
    seen = {}
    reply = {"scene": "she waits in a quiet clinic, wearing a white lab coat, cold white light", "pose": "sitting",
             "action": "waiting", "outfit": "white lab coat", "setting": "doctor's office", "nsfw_level": "sfw"}

    def fake_chat(base_url, model, messages, **kw):
        seen["user"] = messages[1]["content"]
        return json.dumps(reply)

    monkeypatch.setattr(client, "ollama_native_chat", fake_chat)
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: IDENTITY)
    monkeypatch.setattr(client, "style_prefix", lambda: "")

    def go(**kw):
        out = client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt=IDENTITY,
                                                    profile="krea2", **kw)
        return seen["user"], out

    go.reply = reply
    return go


def test_writer_is_told_it_may_swap_a_clashing_outfit(run):
    user, _ = run(required_assignment={"setting": "doctor's office", "outfit": "black latex"})
    assert "OUTFIT CHECK" in user and "replace it with a different outfit" in user
    assert "the outfit may be replaced" in user


def test_swapped_outfit_is_not_forced_back_in(run):
    _, out = run(required_assignment={"setting": "doctor's office", "outfit": "black latex"})
    assert "white lab coat" in out["positive"]
    assert "black latex" not in out["positive"]


def test_old_outfit_still_forced_when_writer_gives_no_outfit(run):
    run.reply["outfit"] = ""
    run.reply["scene"] = "she waits in a quiet clinic, cold white light"
    _, out = run(required_assignment={"setting": "clinic", "outfit": "black latex"})
    assert "black latex" in out["positive"]


def test_no_outfit_check_when_keeping_master_outfit_or_no_outfit_picked(run):
    user, _ = run(required_assignment={"setting": "garden"}, keep_default_outfit=True)
    assert "OUTFIT CHECK" not in user
    user, _ = run(required_assignment={"setting": "garden"})
    assert "OUTFIT CHECK" not in user


def test_about_notes_reach_the_writer(run):
    user, _ = run(required_assignment={"setting": "garden"}, about="shy bookworm, dry humor, loves cozy moody places")
    assert "ABOUT HER" in user and "shy bookworm, dry humor" in user


def test_no_about_means_no_about_block(run):
    user, _ = run(required_assignment={"setting": "garden"})
    assert "ABOUT HER" not in user
    user, _ = run(required_assignment={"setting": "garden"}, about="   ")
    assert "ABOUT HER" not in user
