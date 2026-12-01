"""The recycle bin.

This exists because a delete used to be final, and one mis-aimed "Select all"
destroyed a day's work. Every rule below is here to make sure that cannot
happen twice, so treat a failure in this file as serious.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from prompt_factory import recycle as R


@pytest.fixture()
def rcfg(tmp_path: Path, outputs: Path) -> dict:
    return {"paths": {"outputs": str(outputs)}, "_root": str(tmp_path)}


@pytest.fixture()
def binned(rcfg, outputs, make_image):
    """One picture with a sidecar, already in the bin."""
    img = make_image("2026-08-23/Tom/a.webp", created_at="2026-08-23T10:00:00+00:00")
    sc = outputs / "2026-08-23" / "Tom" / "json" / "a.json"
    row = R.send_to_bin(rcfg, img, sc)
    return {"row": row, "img": img, "sidecar": sc}


class TestSendToBin:
    def test_the_file_leaves_its_original_home(self, rcfg, binned):
        assert not binned["img"].is_file()

    def test_the_bin_lives_outside_outputs(self, rcfg, outputs):
        # Or the gallery would keep listing deleted pictures.
        root = R.recycle_root(rcfg)
        with pytest.raises(ValueError):
            root.relative_to(outputs.resolve())

    def test_the_entry_remembers_where_it_came_from(self, rcfg, binned):
        assert binned["row"]["original_path"] == str(binned["img"])

    def test_the_sidecar_goes_too(self, rcfg, binned):
        assert not binned["sidecar"].is_file()
        assert binned["row"]["sidecar_name"] == "a.json"

    def test_it_shows_up_in_the_listing(self, rcfg, binned):
        items = R.list_items(rcfg)
        assert len(items) == 1
        assert items[0]["filename"] == "a.webp"
        assert items[0]["exists"] is True

    def test_two_files_with_the_same_name_do_not_collide(self, rcfg, outputs, make_image):
        a = make_image("2026-08-23/Tom/a.webp")
        b = make_image("2026-08-23/Mary/a.webp")
        R.send_to_bin(rcfg, a)
        R.send_to_bin(rcfg, b)
        assert len(R.list_items(rcfg)) == 2


class TestRestore:
    def test_it_goes_back_to_the_exact_place_it_came_from(self, rcfg, binned):
        R.restore(rcfg, [binned["row"]["id"]])
        assert binned["img"].is_file()

    def test_the_sidecar_comes_back_too(self, rcfg, binned):
        R.restore(rcfg, [binned["row"]["id"]])
        assert binned["sidecar"].is_file()

    def test_restoring_empties_that_entry_from_the_bin(self, rcfg, binned):
        R.restore(rcfg, [binned["row"]["id"]])
        assert R.list_items(rcfg) == []

    def test_it_rebuilds_a_folder_that_was_removed_meanwhile(self, rcfg, binned):
        import shutil
        shutil.rmtree(binned["img"].parent)
        R.restore(rcfg, [binned["row"]["id"]])
        assert binned["img"].is_file()

    def test_it_never_overwrites_a_file_sitting_in_the_way(self, rcfg, binned):
        """A restore that destroyed a file would be a bad joke in this feature."""
        binned["img"].parent.mkdir(parents=True, exist_ok=True)
        binned["img"].write_bytes(b"NEWER FILE")
        R.restore(rcfg, [binned["row"]["id"]])
        assert binned["img"].read_bytes() == b"NEWER FILE"      # untouched
        assert (binned["img"].parent / "a-2.webp").is_file()    # restored beside it

    def test_restoring_an_unknown_id_changes_nothing(self, rcfg, binned):
        res = R.restore(rcfg, ["no-such-id"])
        assert res["count"] == 0
        assert len(R.list_items(rcfg)) == 1


class TestPurge:
    def test_it_removes_the_entry_and_its_payload(self, rcfg, binned):
        home = R.recycle_root(rcfg) / binned["row"]["id"]
        R.purge(rcfg, [binned["row"]["id"]])
        assert not home.exists()
        assert R.list_items(rcfg) == []

    def test_it_leaves_the_original_location_alone(self, rcfg, binned, outputs):
        # Purging is about the bin, never about live files.
        other = outputs / "2026-08-23" / "Tom" / "keep.webp"
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_bytes(b"RIFF\x04\x00\x00\x00WEBP")
        R.purge(rcfg, [binned["row"]["id"]])
        assert other.is_file()

    def test_it_refuses_an_entry_pointing_outside_the_bin(self, rcfg, binned, tmp_path):
        """A tampered index must not be able to delete arbitrary folders."""
        victim = tmp_path / "precious"
        victim.mkdir()
        (victim / "file.txt").write_text("do not delete", encoding="utf-8")
        idx = R.recycle_root(rcfg) / R.INDEX_NAME
        rows = json.loads(idx.read_text(encoding="utf-8"))
        rows[0]["id"] = "../precious"
        idx.write_text(json.dumps(rows), encoding="utf-8")
        res = R.purge(rcfg, ["../precious"])
        assert (victim / "file.txt").is_file()
        assert res["errors"]

    def test_empty_clears_everything(self, rcfg, outputs, make_image):
        for n in ("a", "b", "c"):
            R.send_to_bin(rcfg, make_image(f"2026-08-23/Tom/{n}.webp"))
        R.empty(rcfg)
        assert R.list_items(rcfg) == []


class TestExpiry:
    def test_a_fresh_item_is_not_expired(self, rcfg, binned):
        assert R.list_items(rcfg)[0]["expired"] is False

    def test_days_left_counts_down_from_the_keep_window(self, rcfg, binned):
        assert R.list_items(rcfg)[0]["days_left"] == pytest.approx(7, abs=0.1)

    def test_an_old_item_is_expired_and_gets_purged(self, rcfg, binned):
        idx = R.recycle_root(rcfg) / R.INDEX_NAME
        rows = json.loads(idx.read_text(encoding="utf-8"))
        rows[0]["deleted_at"] = time.time() - 8 * 86400      # eight days back
        idx.write_text(json.dumps(rows), encoding="utf-8")
        assert R.list_items(rcfg)[0]["expired"] is True
        R.purge_expired(rcfg)
        assert R.list_items(rcfg) == []

    def test_purge_expired_spares_anything_still_in_date(self, rcfg, binned):
        R.purge_expired(rcfg)
        assert len(R.list_items(rcfg)) == 1

    def test_the_keep_window_is_configurable(self, rcfg, binned):
        rcfg["recycle"] = {"keep_days": 30}
        assert R.keep_days(rcfg) == 30
        assert R.list_items(rcfg)[0]["days_left"] == pytest.approx(30, abs=0.1)

    def test_a_silly_keep_window_falls_back_to_at_least_one_day(self, rcfg):
        rcfg["recycle"] = {"keep_days": 0}
        assert R.keep_days(rcfg) == 1
        rcfg["recycle"] = {"keep_days": "nonsense"}
        assert R.keep_days(rcfg) == R.DEFAULT_KEEP_DAYS


class TestResilience:
    def test_a_corrupt_index_does_not_raise(self, rcfg, binned):
        (R.recycle_root(rcfg) / R.INDEX_NAME).write_text("{not json", encoding="utf-8")
        assert R.list_items(rcfg) == []

    def test_stats_report_the_bin(self, rcfg, binned):
        s = R.stats(rcfg)
        assert s["count"] == 1
        assert s["keep_days"] == 7
        assert s["bytes"] > 0
