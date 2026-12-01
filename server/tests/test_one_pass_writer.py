"""The Mountain Transmute, one-pass writer: ONE set of instructions with the whole Master, her notes and the job."""
from __future__ import annotations

import json

import pytest

from prompt_factory.llm import client

MASTER = ("painterly illustration with visible brush strokes of, a woman age 25, soft round cheeks, even pale "
          "porcelain skin tone across face and body, long straight black hair falling past her shoulders, dark gray "
          "eyes with heavy black winged eyeliner, deep plum lipstick, a black velvet choker, a black lace-up corset "
          "top, one hand hooked in the choker ring, a slow smirk, rich saturated color, deep violet candlelight, "
          "highly detailed background of a dim gothic bedroom reduced to soft blurred bokeh, vivid color, sharp "
          "focus, detailed face, waist-up close view facing the viewer")

GOOD = ("painterly illustration with visible brush strokes of, a woman age 25, soft round cheeks, even pale porcelain "
        "skin tone across face and body, long straight black hair falling past her shoulders, dark gray eyes with "
        "heavy black winged eyeliner, deep plum lipstick, wearing a white lab coat open over a black bra in a quiet "
        "Los Angeles clinic waiting room, shy hesitant gaze, one hand twisting the coat belt, rich saturated color, "
        "cold white light from a ceiling panel falling across her face, highly detailed background of the clinic "
        "reduced to soft blurred bokeh with a magazine rack, a potted fern, a water cooler and a wall clock, vivid "
        "color, sharp focus, detailed face, waist-up close view facing the viewer")


@pytest.fixture()
def run(monkeypatch):
    seen = {"calls": []}
    replies = []

    def fake_chat(base_url, model, messages, **kw):
        seen["calls"].append(messages)
        r = replies.pop(0) if replies else {}
        base = {"positive": GOOD, "scene": "she waits shyly in a clinic waiting room", "outfit": "white lab coat",
                "setting": "waiting room", "action": "waiting", "pose": "standing", "nsfw_level": "sfw"}
        base.update(r)
        return json.dumps(base)

    monkeypatch.setattr(client, "ollama_native_chat", fake_chat)
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: "woman age 25, long black hair")
    monkeypatch.setattr(client, "style_prefix", lambda: "")

    def go(**kw):
        kw.setdefault("required_assignment", {"setting": "Waiting room", "action": "Fingering", "outfit": "Latex outfit"})
        return client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt=MASTER,
                                                     profile="krea2", one_pass=True, **kw)

    go.seen, go.replies = seen, replies
    return go


def test_one_set_of_instructions_carries_everything(run):
    run(about="her look: goth\nher vibe: shy but sexual", extra_instruction="rainy night", rating="nsfw")
    system, user = run.seen["calls"][0][0]["content"], run.seen["calls"][0][1]["content"]
    assert "described elsewhere" not in system and "described elsewhere" not in user
    assert MASTER in user                                        # the whole Master is in the request
    assert "her vibe: shy but sexual" in user                    # the vibe notes are in the request
    assert "rainy night" in user and "Waiting room" in user and "Latex outfit" in user
    assert "NSFW. Only NSFW prompts" in user and "SCENE DETAILS" in user
    assert "ABOUT HER" in system and "EXTRA DIRECTION" in system and "word for word" in system


def test_the_model_writes_the_whole_prompt_and_the_tags_go_last(run):
    out = run(required_tags="gothgirlface, <lora:g.safetensors:1>")
    assert out["positive"].startswith("painterly illustration with visible brush strokes of, a woman age 25")
    assert out["positive"].endswith("gothgirlface, <lora:g.safetensors:1>")
    assert out["outfit"] == "white lab coat" and out["scene"].startswith("she waits")


def test_keep_master_outfit_tells_the_model_to_keep_the_clothes(run):
    run(required_assignment={"setting": "Balcony"}, keep_default_outfit=True)
    user = run.seen["calls"][0][1]["content"]
    assert "keep the MASTER's own clothes exactly" in user and "Outfit: Latex" not in user


def test_a_changed_description_is_rejected_then_retried_with_the_reason(run):
    run.replies.append({"positive": "painterly illustration of a tall blonde woman in a clinic waiting room " * 5})
    out = run()
    assert len(run.seen["calls"]) == 2
    assert "YOUR PREVIOUS ANSWER WAS REJECTED" in run.seen["calls"][1][1]["content"]
    assert "word for word" in run.seen["calls"][1][1]["content"]
    assert "soft round cheeks" in out["positive"]


def test_when_the_model_fails_twice_the_older_writer_takes_over(run, monkeypatch):
    bad = {"positive": "a tall blonde woman standing somewhere nice " * 12}
    run.replies.extend([bad, bad, {}])
    monkeypatch.setattr(client, "ollama_native_chat", lambda *a, **k: json.dumps(
        {"scene": "she waits in a quiet clinic waiting room, wearing a white lab coat", "pose": "standing",
         "action": "waiting", "outfit": "white lab coat", "setting": "waiting room", "nsfw_level": "sfw"}))
    out = run()
    assert "she waits in a quiet clinic waiting room" in out["positive"]    # the two-step path produced it


def test_leaked_instruction_words_are_cut_and_the_opener_is_enforced(run, monkeypatch):
    monkeypatch.setattr(client, "style_prefix", lambda: "painterly illustration with visible brush strokes of,")
    leaky = GOOD.replace("a magazine rack", "a magazine rack plus three or four named objects")
    run.replies.append({"positive": leaky})
    out = run()
    assert "named objects" not in out["positive"]
    assert out["positive"].lower().count("painterly illustration with visible brush strokes of") == 1


def test_who_clauses_stop_at_the_first_clothing_or_gesture_clause():
    who = client._who_clauses(MASTER)
    assert "soft round cheeks" in who and "woman age 25" in who
    assert not any("choker" in c or "hand" in c for c in who)
