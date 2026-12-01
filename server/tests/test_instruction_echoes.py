"""Words copied straight out of OUR instructions are cut automatically; the picture's own words are never touched."""
from __future__ import annotations

from pathlib import Path

import pytest

from prompt_factory.llm import client

CORPUS = (client.TRANSMUTE_SYSTEM + "\n" + "\n".join(client._RATING_RULES.values()) + "\n" + client._USER_FIXED_TEXT)
S = client.strip_instruction_echoes
LONG = ("painterly illustration with visible brush strokes of, a woman age 25, soft round cheeks, long straight black "
        "hair, wearing a white lab coat open over a black bra, a shy hesitant gaze, one hand twisting the coat belt, "
        "rich saturated color, cold white light from a ceiling panel falling across her face, highly detailed "
        "background of a clinic reduced to soft blurred bokeh with a magazine rack and a water cooler")


def test_a_copied_rule_sentence_is_cut():
    out = S(LONG + ", logic is king one place one action one pose, vivid color, sharp focus", CORPUS)
    assert "logic is king" not in out.lower() and "vivid color, sharp focus" in out


def test_a_copied_example_is_cut():
    out = S(LONG + ", example no beds in elevators, vivid color, sharp focus", CORPUS)
    assert "no beds in elevators" not in out and "vivid color, sharp focus" in out


def test_a_normal_prompt_is_untouched():
    text = ("painterly illustration with visible brush strokes of, a woman age 25, soft round cheeks, wearing a white "
            "lab coat in a quiet clinic waiting room, rich saturated color, cold white light from a ceiling panel, "
            "highly detailed background of the clinic reduced to soft blurred bokeh, vivid color, sharp focus")
    assert S(text, CORPUS) == text


def test_short_overlaps_are_not_cut():
    text = "she keeps her place and her clothes fit the place, one hand on the rail"
    assert S(text, CORPUS) == text


def test_never_cuts_most_of_the_text():
    only = "write the final prompt for ONE picture of ONE recurring character"
    assert S(only, CORPUS) == only


def test_the_real_master_is_untouched():
    p = Path(__file__).resolve().parents[1] / "data" / "master_prompt.txt"
    if not p.is_file():
        pytest.skip("no master on this machine")
    m = " ".join(p.read_text(encoding="utf-8").split())
    assert S(m, CORPUS) == m
