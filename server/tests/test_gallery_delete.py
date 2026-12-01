"""Deleting from the gallery must never destroy anything.

The regression this guards against: a mis-aimed "Select all" followed by
Destroy wiped a day of renders permanently, with no way back. Delete is now a
move into the recycle bin, and that is what these tests hold in place.
"""
from __future__ import annotations

import pathlib

from prompt_factory import recycle as R
from prompt_factory.gallery.service import delete_gallery_items


class TestDeleteIsNotDestruction:
    def test_the_file_is_recoverable_afterwards(self, cfg, outputs, make_image):
        img = make_image("2026-08-23/Tom/a.webp")
        delete_gallery_items(cfg, ["2026-08-23/Tom/a.webp"])
        assert not img.is_file()                    # gone from the gallery
        items = R.list_items(cfg)
        assert len(items) == 1                       # but sitting in the bin
        assert items[0]["filename"] == "a.webp"

    def test_it_goes_back_exactly_where_it_was(self, cfg, outputs, make_image):
        img = make_image("2026-08-23/Tom/a.webp")
        delete_gallery_items(cfg, ["2026-08-23/Tom/a.webp"])
        R.restore(cfg, [R.list_items(cfg)[0]["id"]])
        assert img.is_file()

    def test_the_sidecar_survives_the_round_trip(self, cfg, outputs, make_image):
        make_image("2026-08-23/Tom/a.webp", created_at="2026-08-23T10:00:00+00:00")
        sc = outputs / "2026-08-23" / "Tom" / "json" / "a.json"
        assert sc.is_file()
        delete_gallery_items(cfg, ["2026-08-23/Tom/a.webp"])
        assert not sc.is_file()
        R.restore(cfg, [R.list_items(cfg)[0]["id"]])
        assert sc.is_file()

    def test_a_whole_selection_is_recoverable(self, cfg, outputs, make_image):
        """The exact shape of the accident: many files at once."""
        names = [f"2026-08-23/Tom/pic{n}.webp" for n in range(12)]
        for n in names:
            make_image(n)
        res = delete_gallery_items(cfg, names)
        assert len(res["deleted"]) == 12
        assert len(R.list_items(cfg)) == 12
        R.restore(cfg, [r["id"] for r in R.list_items(cfg)])
        assert all((outputs / n).is_file() for n in names)
        assert R.list_items(cfg) == []

    def test_the_bin_is_not_inside_outputs(self, cfg, outputs, make_image):
        """Or the gallery would list deleted pictures as if nothing happened."""
        make_image("2026-08-23/Tom/a.webp")
        delete_gallery_items(cfg, ["2026-08-23/Tom/a.webp"])
        assert not list(outputs.rglob("a.webp"))

    def test_a_missing_file_is_still_reported_not_raised(self, cfg, outputs):
        res = delete_gallery_items(cfg, ["2026-08-23/ghost.webp"])
        assert res["deleted"] == []
        assert "missing" in res["errors"][0]

    def test_one_bad_path_does_not_stop_the_rest(self, cfg, outputs, make_image):
        make_image("2026-08-23/Tom/good.webp")
        res = delete_gallery_items(cfg, ["2026-08-23/ghost.webp", "2026-08-23/Tom/good.webp"])
        assert res["deleted"] == ["2026-08-23/Tom/good.webp"]
        assert res["errors"]


class TestVideosRecycleToo:
    """Clips used to be erased outright while pictures were recycled — the
    same click, two different levels of forgiveness."""

    def test_a_clip_goes_to_the_pool(self, cfg, outputs):
        d = outputs / "2026-08-23"
        d.mkdir(parents=True, exist_ok=True)
        clip = d / "scene.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
        res = delete_gallery_items(cfg, ["2026-08-23/scene.mp4"])
        assert res["deleted"] == ["2026-08-23/scene.mp4"]
        assert not clip.is_file()
        assert R.list_items(cfg)[0]["filename"] == "scene.mp4"

    def test_a_clip_restores(self, cfg, outputs):
        d = outputs / "2026-08-23"
        d.mkdir(parents=True, exist_ok=True)
        clip = d / "scene.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
        delete_gallery_items(cfg, ["2026-08-23/scene.mp4"])
        R.restore(cfg, [R.list_items(cfg)[0]["id"]])
        assert clip.is_file()

    def test_a_text_file_is_still_refused(self, cfg, outputs):
        d = outputs / "2026-08-23"
        d.mkdir(parents=True, exist_ok=True)
        (d / "notes.txt").write_text("keep me", encoding="utf-8")
        res = delete_gallery_items(cfg, ["2026-08-23/notes.txt"])
        assert res["deleted"] == []
        assert (d / "notes.txt").is_file()


class TestRestoreAfterRename:
    """A restore must follow a character folder that has been re-spelled.

    Tested against the remap directly rather than through the filesystem:
    Windows treats "Tom" and "toM" as the same directory, so the interesting
    case cannot be staged there — but it is real on the Linux render box.
    """

    def test_it_retargets_onto_the_spelling_on_disk(self, cfg, outputs):
        from prompt_factory.recycle import _restore_target
        (outputs / "toM").mkdir(parents=True)
        was = str(outputs / "Tom" / "2026-08-23" / "a.webp")
        got = _restore_target(cfg, was)
        assert got.parent.parent.name == "toM"
        assert got.name == "a.webp"
        assert got.parent.name == "2026-08-23"

    def test_unnamed_work_is_left_alone(self, cfg, outputs):
        from prompt_factory.recycle import _restore_target
        was = str(outputs / "2026-08-23" / "a.webp")
        assert _restore_target(cfg, was) == pathlib.Path(was)

    def test_a_path_outside_outputs_is_left_alone(self, cfg, tmp_path):
        from prompt_factory.recycle import _restore_target
        was = str(tmp_path / "elsewhere" / "a.webp")
        assert _restore_target(cfg, was) == pathlib.Path(was)
