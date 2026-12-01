"""The copy-prompt card says how big the picture is."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompt_factory.gallery import service as gs  # noqa: E402


def test_size_names_the_shape_the_picker_uses():
    assert gs._size_text(1152, 896) == "1152x896 (4:3)"
    assert gs._size_text(832, 1216) == "832x1216 (2:3)"
    assert gs._size_text(1024, 1024) == "1024x1024 (1:1)"
    assert gs._size_text(1344, 768) == "1344x768 (16:9)"


def test_odd_size_gets_its_own_ratio():
    assert gs._size_text(1000, 300) == "1000x300 (10:3)"


def test_unknown_size_is_blank():
    assert gs._size_text(None, None) == ""
    assert gs._size_text(0, 5) == ""


def test_card_has_a_size_line():
    card = gs.prompt_card({}, {"positive": "a", "negative": "b", "width": 1152, "height": 896,
                               "steps": 28, "cfg": 5})
    assert "size: 1152x896 (4:3)" in card.splitlines()
    assert "size: unknown" in gs.prompt_card({}, {"positive": "a"})
