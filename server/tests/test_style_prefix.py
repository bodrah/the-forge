"""A style can have an opener that ALWAYS leads the prompt.

The 'painterly' style must start every prompt with "painterly illustration with visible brush strokes of,".
Asking the model to write it was not enough: in a real Transmute it came out at character 609 of 1,700, after the
whole description of the person, and not at the front."""
from __future__ import annotations

import json

import pytest

from prompt_factory import prompt_presets as PP
from prompt_factory.llm import client

OPENER = "painterly illustration with visible brush strokes of,"


@pytest.fixture()
def pcfg(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "muse_system_prompt.txt").write_text("MOTION", encoding="utf-8")
    (tmp_path / "evolve_system_prompt.txt").write_text("STILL", encoding="utf-8")
    return {"_root": str(tmp_path)}


class TestTheStoredOpener:
    def test_it_is_saved_read_back_and_removable(self, pcfg):
        row = PP.save_preset(pcfg, "still", name="painterly", body="write a scene", prefix=OPENER)
        assert row["prefix"] == OPENER
        PP.set_active(pcfg, "still", row["id"])
        assert PP.active_prefix(pcfg, "still") == OPENER
        PP.save_preset(pcfg, "still", name="painterly", body="write a scene", preset_id=row["id"], prefix="")
        assert PP.active_prefix(pcfg, "still") == ""

    def test_saving_without_a_prefix_does_not_wipe_it(self, pcfg):
        """The old editor never sent one; editing the text must not silently drop the opener."""
        row = PP.save_preset(pcfg, "still", name="p", body="one", prefix=OPENER)
        PP.save_preset(pcfg, "still", name="p", body="two", preset_id=row["id"])        # prefix=None
        again = next(p for p in PP.list_presets(pcfg, "still")["still"]["presets"] if p["id"] == row["id"])
        assert again["prefix"] == OPENER and again["body"] == "two"

    def test_a_copy_keeps_it(self, pcfg):
        row = PP.save_preset(pcfg, "still", name="p", body="one", prefix=OPENER)
        assert PP.duplicate_preset(pcfg, "still", row["id"])["prefix"] == OPENER


class TestTheHelpers:
    def test_it_goes_first_and_is_never_doubled(self):
        out = client.apply_prefix("a woman leans on a wall, painterly illustration with visible brush strokes of, warm light", OPENER)
        assert out.startswith(OPENER + " a woman leans")
        assert out.lower().count("painterly illustration with visible brush strokes") == 1

    def test_no_opener_means_the_text_is_untouched(self):
        assert client.apply_prefix("a woman leans on a wall", "") == "a woman leans on a wall"

    def test_it_is_found_whatever_the_capital_letters(self):
        assert "painterly illustration" not in client.strip_prefix("Painterly Illustration With Visible Brush Strokes Of a cat", OPENER)


class TestMountain:
    @pytest.fixture()
    def run(self, monkeypatch):
        def fake_chat(base_url, model, messages, **kw):
            # exactly what a real run produced: the model wrote the opener in the middle, as part of a sentence
            return json.dumps({
                "scene": "painterly illustration with visible brush strokes of a skater woman kneeling on the kitchen floor, "
                         "reading a book, warm lamp light", "pose": "kneeling", "action": "reading", "outfit": "apron",
                "setting": "kitchen", "nsfw_level": "sfw"})
        monkeypatch.setattr(client, "ollama_native_chat", fake_chat)

        def go(identity, opener):
            monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: identity)
            monkeypatch.setattr(client, "style_prefix", lambda: opener)
            return client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt="m", profile="krea2")
        return go

    def test_every_prompt_starts_with_the_opener_once(self, run):
        out = run("woman, age 25, long black hair", OPENER)
        assert out["positive"].startswith(OPENER + " woman, age 25, long black hair")
        assert out["positive"].lower().count("painterly illustration with visible brush strokes") == 1
        assert "a skater woman kneeling" in out["positive"]                  # the rest of the scene survives
        assert out["scene"].lower().find("painterly illustration") == -1     # and the stored scene is clean

    def test_an_opener_already_in_the_master_is_not_doubled(self, run):
        out = run("painterly illustration with visible brush strokes of, woman, age 25", OPENER)
        assert out["positive"].lower().count("painterly illustration with visible brush strokes") == 1
        assert out["positive"].startswith(OPENER + " woman, age 25")

    def test_a_style_with_no_opener_behaves_exactly_as_before(self, run):
        out = run("woman, age 25", "")
        assert out["positive"].startswith("woman, age 25, painterly illustration with visible brush strokes of a skater")
