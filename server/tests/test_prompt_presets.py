"""Named system prompts.

There used to be one prompt per kind in a text file at the project root, with
no way to see or change it from the app. One file means one style — anyone
whose art looks different got the author's prompt anyway.

The rules that matter here: the old prompts survive the move, switching is
what the model actually receives, and it is never possible to end up with no
prompt at all.
"""
from __future__ import annotations

import json
import pathlib

import pytest

from prompt_factory import prompt_presets as PP


@pytest.fixture()
def pcfg(tmp_path):
    """A project root with the two legacy prompt files already in place."""
    (tmp_path / "data").mkdir()
    (tmp_path / "muse_system_prompt.txt").write_text("OLD MOTION PROMPT", encoding="utf-8")
    (tmp_path / "evolve_system_prompt.txt").write_text("OLD STILL PROMPT", encoding="utf-8")
    return {"_root": str(tmp_path)}


class TestSeeding:
    def test_it_creates_both_kinds(self, pcfg):
        data = PP.ensure_seeded(pcfg)
        assert set(data) == {"vision", "still"}

    def test_the_old_prompts_are_kept_under_a_name(self, pcfg):
        """Nobody should lose the prompt every render used until now."""
        data = PP.ensure_seeded(pcfg)
        bodies = [p["body"] for p in data["vision"]["presets"]]
        assert "OLD MOTION PROMPT" in bodies
        bodies = [p["body"] for p in data["still"]["presets"]]
        assert "OLD STILL PROMPT" in bodies

    def test_only_the_originals_ship(self, pcfg):
        """A personal style prompt must never be seeded onto someone else's
        install. Only the two prompts that predate this feature ship."""
        data = PP.ensure_seeded(pcfg)
        for kind in ("vision", "still"):
            names = [p["name"] for p in data[kind]["presets"]]
            assert names == [n for n in names if "original" in n.lower()]
            assert len(names) == 1

    def test_the_shipped_module_carries_no_personal_prompt(self):
        """Guards against a style prompt creeping back into the source."""
        src = pathlib.Path(PP.__file__).read_text(encoding="utf-8")
        assert "flat cel shading" not in src.lower()
        assert "anime digital art" not in src.lower()

    def test_seeding_twice_does_not_duplicate(self, pcfg):
        first = PP.ensure_seeded(pcfg)
        n = len(first["vision"]["presets"])
        assert len(PP.ensure_seeded(pcfg)["vision"]["presets"]) == n

    def test_it_works_with_no_legacy_files(self, tmp_path):
        (tmp_path / "data").mkdir()
        data = PP.ensure_seeded({"_root": str(tmp_path)})
        assert data["vision"]["presets"]          # neutral fallbacks seed
        assert data["still"]["presets"]


class TestActiveBody:
    def test_it_returns_the_active_preset(self, pcfg):
        PP.ensure_seeded(pcfg)
        assert PP.active_body(pcfg, "vision") == "OLD MOTION PROMPT"

    def test_switching_changes_what_the_model_gets(self, pcfg):
        PP.ensure_seeded(pcfg)
        mine = PP.save_preset(pcfg, "vision", name="Mine", body="MY OWN PROMPT")
        PP.set_active(pcfg, "vision", mine["id"])
        assert PP.active_body(pcfg, "vision") == "MY OWN PROMPT"

    def test_an_unknown_kind_gives_the_fallback(self, pcfg):
        assert PP.active_body(pcfg, "nonsense", "FB") == "FB"

    def test_a_corrupt_store_does_not_lose_the_prompt(self, pcfg):
        PP.ensure_seeded(pcfg)
        PP.store_path(pcfg).write_text("{not json", encoding="utf-8")
        # Re-seeds rather than sending the model an empty system prompt.
        assert PP.active_body(pcfg, "vision", "FB")


class TestEditing:
    def test_a_new_preset_is_added(self, pcfg):
        PP.ensure_seeded(pcfg)
        row = PP.save_preset(pcfg, "still", name="My Look", body="do the thing")
        assert row["id"] == "my-look"
        assert row["builtin"] is False

    def test_editing_replaces_the_text(self, pcfg):
        PP.ensure_seeded(pcfg)
        row = PP.save_preset(pcfg, "still", name="My Look", body="one")
        PP.save_preset(pcfg, "still", name="My Look", body="two", preset_id=row["id"])
        got = next(p for p in PP.list_presets(pcfg, "still")["still"]["presets"]
                   if p["id"] == row["id"])
        assert got["body"] == "two"

    def test_two_presets_may_share_a_name_without_clashing(self, pcfg):
        PP.ensure_seeded(pcfg)
        a = PP.save_preset(pcfg, "still", name="Look", body="a")
        b = PP.save_preset(pcfg, "still", name="Look", body="b")
        assert a["id"] != b["id"]

    def test_a_nameless_or_empty_preset_is_refused(self, pcfg):
        PP.ensure_seeded(pcfg)
        with pytest.raises(ValueError):
            PP.save_preset(pcfg, "still", name="", body="x")
        with pytest.raises(ValueError):
            PP.save_preset(pcfg, "still", name="x", body="   ")

    def test_duplicating_gives_an_editable_copy(self, pcfg):
        data = PP.ensure_seeded(pcfg)
        src = data["vision"]["presets"][0]
        copy = PP.duplicate_preset(pcfg, "vision", src["id"])
        assert copy["builtin"] is False
        assert copy["body"] == src["body"]


class TestDeleting:
    def test_it_removes_the_preset(self, pcfg):
        PP.ensure_seeded(pcfg)
        row = PP.save_preset(pcfg, "still", name="Temp", body="x")
        PP.delete_preset(pcfg, "still", row["id"])
        ids = [p["id"] for p in PP.list_presets(pcfg, "still")["still"]["presets"]]
        assert row["id"] not in ids

    def test_deleting_the_active_one_picks_another(self, pcfg):
        """Never leave the models with nothing selected."""
        PP.ensure_seeded(pcfg)
        PP.save_preset(pcfg, "still", name="Spare", body="spare text")
        active = PP.list_presets(pcfg, "still")["still"]["active"]
        PP.delete_preset(pcfg, "still", active)
        sec = PP.list_presets(pcfg, "still")["still"]
        assert sec["active"] and sec["active"] != active
        assert PP.active_body(pcfg, "still")

    def test_the_last_one_cannot_be_deleted(self, pcfg):
        PP.ensure_seeded(pcfg)
        with pytest.raises(ValueError):
            PP.delete_preset(pcfg, "still",
                             PP.list_presets(pcfg, "still")["still"]["presets"][0]["id"])

    def test_deleting_something_absent_is_an_error(self, pcfg):
        PP.ensure_seeded(pcfg)
        PP.save_preset(pcfg, "still", name="Spare", body="so the guard is not what fires")
        with pytest.raises(KeyError):
            PP.delete_preset(pcfg, "still", "no-such-thing")


class TestStore:
    def test_it_is_one_readable_json_file(self, pcfg):
        PP.ensure_seeded(pcfg)
        data = json.loads(PP.store_path(pcfg).read_text(encoding="utf-8"))
        assert set(data) == {"vision", "still"}

    def test_the_store_sits_in_data(self, pcfg):
        assert PP.store_path(pcfg).parent.name == "data"
