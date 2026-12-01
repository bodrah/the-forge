"""When a job has its own outfit, the Master's default clothes must be dropped (else two outfits in one prompt)."""
from __future__ import annotations

from prompt_factory.llm.client import drop_clothing, outfit_is_replaced

MASTER = ("painterly illustration with visible brush strokes of, a woman age 25, lightly tanned skin, very long straight "
          "black hair falling to the waist, eyes open with natural lids, a black baseball cap with a hot pink underside "
          "of the brim, wearing an oversized black jacket with hot pink lining, a hot pink collar, and long baggy "
          "sleeves, a black triangle halter top with hot pink trim, bare midriff, black fingerless gloves, a white wrap "
          "on the left wrist, low riding baggy black pants with a black belt, hot pink string panties with thin side "
          "straps, rich saturated color, sharp focus, detailed face, lifelike glossy eyes")


def test_the_default_outfit_goes_and_the_person_stays():
    out = drop_clothing(MASTER)
    for gone in ("cap", "jacket", "collar", "sleeves", "halter", "midriff", "gloves", "wrist", "pants", "belt", "panties"):
        assert gone not in out, gone
    for kept in ("woman age 25", "lightly tanned skin", "black hair falling to the waist", "natural lids",
                 "rich saturated color", "sharp focus", "glossy eyes", "visible brush strokes"):
        assert kept in out, kept


def test_words_that_only_contain_a_clothing_word_are_not_dropped():
    assert "topaz eyes" in drop_clothing("a woman, topaz eyes, capital letters, long hair")


def test_a_master_that_is_not_a_comma_list_is_left_alone():
    one = "woman wearing a black jacket"
    assert drop_clothing(one) == one


def test_when_the_default_outfit_is_replaced():
    assert outfit_is_replaced({"outfit": "swimsuit_modest", "setting": "beach"})
    assert outfit_is_replaced(None) and outfit_is_replaced({})
    assert not outfit_is_replaced({"setting": "beach", "outfit": ""})
