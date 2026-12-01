"""Filing pictures under a character from the gallery.

The rule that matters: a picture moves to the folder for the day it was MADE,
never the day it was moved. Getting that wrong silently relabels history, and
you would only notice weeks later when the date filter disagreed with the
folder tree.
"""
from __future__ import annotations

import json
from pathlib import Path

from prompt_factory.gallery.service import move_gallery_items


def rels(outputs: Path) -> set[str]:
    """Every file under outputs/, as posix paths relative to it."""
    return {
        p.relative_to(outputs).as_posix()
        for p in outputs.rglob("*")
        if p.is_file()
    }


class TestDateComesFromTheFile:
    def test_sidecar_created_at_wins(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp", created_at="2026-08-19T04:00:00+00:00")
        move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        assert "Tom/2026-08-19/a.webp" in rels(outputs)

    def test_run_stamp_in_the_filename_is_next(self, cfg, outputs, make_image):
        make_image("2026-08-23/Balanced_run_20260821_170138_1_1_1.webp")
        move_gallery_items(cfg, ["2026-08-23/Balanced_run_20260821_170138_1_1_1.webp"], "Tom")
        assert "Tom/2026-08-21/Balanced_run_20260821_170138_1_1_1.webp" in rels(outputs)

    def test_day_folder_in_the_path_is_the_fallback(self, cfg, outputs, make_image):
        make_image("2026-08-23/plain.webp")
        move_gallery_items(cfg, ["2026-08-23/plain.webp"], "Tom")
        assert "Tom/2026-08-23/plain.webp" in rels(outputs)

    def test_one_batch_can_split_across_several_days(self, cfg, outputs, make_image):
        """Three files in one folder, three different real dates."""
        make_image("2026-08-23/a.webp", created_at="2026-08-19T04:00:00+00:00")
        make_image("2026-08-23/Balanced_run_20260821_170138_1_1_1.webp")
        make_image("2026-08-23/c.webp")
        move_gallery_items(cfg, [
            "2026-08-23/a.webp",
            "2026-08-23/Balanced_run_20260821_170138_1_1_1.webp",
            "2026-08-23/c.webp",
        ], "Tom")
        # every file under Tom/, one folder per day it was actually made
        days = {p.split("/")[1] for p in rels(outputs) if p.startswith("Tom/")}
        assert days == {"2026-08-19", "2026-08-21", "2026-08-23"}


class TestCharacterFolder:
    def test_creates_the_folder(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp")
        move_gallery_items(cfg, ["2026-08-23/a.webp"], "Michelle")
        assert (outputs / "Michelle" / "2026-08-23").is_dir()

    def test_joins_an_existing_folder_ignoring_case(self, cfg, outputs, make_image):
        (outputs / "toM").mkdir(parents=True)
        make_image("2026-08-23/a.webp")
        res = move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        assert res["character"] == "toM"
        assert "toM/2026-08-23/a.webp" in rels(outputs)

    def test_blank_moves_them_back_out(self, cfg, outputs, make_image):
        make_image("Tom/2026-08-23/a.webp")
        move_gallery_items(cfg, ["Tom/2026-08-23/a.webp"], "")
        assert "2026-08-23/a.webp" in rels(outputs)


class TestSidecar:
    def test_sidecar_follows_into_the_json_folder(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp", created_at="2026-08-23T10:00:00+00:00")
        move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        assert "Tom/2026-08-23/json/a.json" in rels(outputs)

    def test_sidecar_character_name_is_rewritten(self, cfg, outputs, make_image):
        """Or the gallery's Character filter disagrees with the folder tree."""
        make_image("2026-08-23/a.webp", meta={"character_name": "Old"},
                   created_at="2026-08-23T10:00:00+00:00")
        move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        got = json.loads((outputs / "Tom/2026-08-23/json/a.json").read_text(encoding="utf-8"))
        assert got["character_name"] == "Tom"

    def test_collision_renames_and_the_sidecar_keeps_up(self, cfg, outputs, make_image):
        (outputs / "Tom" / "2026-08-23").mkdir(parents=True)
        (outputs / "Tom" / "2026-08-23" / "a.webp").write_bytes(b"RIFF\x04\x00\x00\x00WEBP")
        make_image("2026-08-23/sub/a.webp", created_at="2026-08-23T10:00:00+00:00")
        move_gallery_items(cfg, ["2026-08-23/sub/a.webp"], "Tom")
        here = rels(outputs)
        assert "Tom/2026-08-23/a-2.webp" in here          # original survived
        assert "Tom/2026-08-23/json/a-2.json" in here     # sidecar tracks the new stem


class TestSafety:
    def test_running_it_twice_moves_nothing_the_second_time(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp")
        move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        again = move_gallery_items(cfg, ["Tom/2026-08-23/a.webp"], "Tom")
        assert again["count"] == 0
        assert again["skipped"] == ["Tom/2026-08-23/a.webp"]

    def test_refuses_to_escape_the_outputs_folder(self, cfg, outputs, tmp_path):
        secret = tmp_path / "secret.webp"
        secret.write_bytes(b"RIFF\x04\x00\x00\x00WEBP")
        res = move_gallery_items(cfg, ["../secret.webp"], "Tom")
        assert res["count"] == 0
        assert res["errors"] and "outside outputs" in res["errors"][0]
        assert secret.is_file()                            # untouched

    def test_missing_file_is_reported_not_raised(self, cfg, outputs):
        res = move_gallery_items(cfg, ["2026-08-23/ghost.webp"], "Tom")
        assert res["count"] == 0
        assert "missing" in res["errors"][0]

    def test_refuses_files_that_are_not_media(self, cfg, outputs):
        (outputs / "2026-08-23").mkdir(parents=True)
        (outputs / "2026-08-23" / "notes.txt").write_text("hello", encoding="utf-8")
        res = move_gallery_items(cfg, ["2026-08-23/notes.txt"], "Tom")
        assert res["count"] == 0
        assert (outputs / "2026-08-23" / "notes.txt").is_file()

    def test_one_bad_path_does_not_stop_the_good_ones(self, cfg, outputs, make_image):
        make_image("2026-08-23/good.webp")
        res = move_gallery_items(cfg, ["2026-08-23/ghost.webp", "2026-08-23/good.webp"], "Tom")
        assert res["count"] == 1
        assert res["errors"]

    def test_a_manifest_records_the_move(self, cfg, outputs, make_image):
        """The gallery reads these to resolve links made before a move."""
        make_image("2026-08-23/a.webp")
        res = move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        rows = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
        assert rows[0]["src"].endswith("a.webp")
        assert "Tom" in rows[0]["dst"]
