"""Gallery caching.

Listing the gallery re-read and re-parsed every sidecar on disk on every call.
At a few thousand pictures that took the better part of a minute, and the UI
polls it — which made deletes feel broken, froze the tab, and had several full
disk walks running at once while the GPUs were writing.

These tests hold the two rules that make caching safe: it must be fast on the
second call, and it must never serve something that has changed.
"""
from __future__ import annotations

import json

import pytest

from prompt_factory.gallery import service as S


@pytest.fixture(autouse=True)
def clean_caches():
    S.forget_cached()
    S.forget_listing()
    yield
    S.forget_cached()
    S.forget_listing()


class TestSidecarCache:
    def test_second_read_does_not_touch_the_disk(self, outputs, make_image, monkeypatch):
        img = make_image("2026-08-23/a.webp", meta={"character_name": "Tom"})
        assert S._meta_for(img)["character_name"] == "Tom"

        # Any further read would have to go through read_text.
        from pathlib import Path
        boom = lambda *a, **k: pytest.fail("re-read an unchanged sidecar")
        monkeypatch.setattr(Path, "read_text", boom)
        assert S._meta_for(img)["character_name"] == "Tom"

    def test_an_edited_sidecar_is_picked_up(self, outputs, make_image):
        img = make_image("2026-08-23/a.webp", meta={"character_name": "Tom"})
        assert S._meta_for(img)["character_name"] == "Tom"
        sc = outputs / "2026-08-23" / "json" / "a.json"
        # Bump mtime as well as content — a same-second rewrite must not slip
        # past a cache keyed on (mtime, size).
        sc.write_text(json.dumps({"character_name": "Mary", "pad": "xxxxxxxx"}), encoding="utf-8")
        import os, time
        os.utime(sc, (time.time() + 2, time.time() + 2))
        assert S._meta_for(img)["character_name"] == "Mary"

    def test_a_deleted_sidecar_stops_being_reported(self, outputs, make_image):
        img = make_image("2026-08-23/a.webp", meta={"character_name": "Tom"})
        assert S._meta_for(img)
        (outputs / "2026-08-23" / "json" / "a.json").unlink()
        assert S._meta_for(img) == {}

    def test_forget_cached_drops_one_entry(self, outputs, make_image):
        img = make_image("2026-08-23/a.webp", meta={"character_name": "Tom"})
        S._meta_for(img)
        sc = outputs / "2026-08-23" / "json" / "a.json"
        S.forget_cached([str(sc)])
        assert str(sc) not in S._META_CACHE

    def test_a_missing_sidecar_is_not_an_error(self, outputs, make_image):
        img = make_image("2026-08-23/nometa.webp")
        assert S._meta_for(img) == {}


class TestListingCache:
    def test_the_listing_is_reused_inside_the_window(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp")
        first = S.list_gallery(cfg)
        assert len(first) == 1
        # A new file appearing inside the window is not visible yet — that is
        # the trade, and why the window is measured in seconds.
        make_image("2026-08-23/b.webp")
        assert len(S.list_gallery(cfg)) == 1

    def test_forget_listing_makes_it_look_again(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp")
        assert len(S.list_gallery(cfg)) == 1
        make_image("2026-08-23/b.webp")
        S.forget_listing()
        assert len(S.list_gallery(cfg)) == 2

    def test_deleting_refreshes_the_listing_at_once(self, cfg, outputs, make_image):
        """A delete must never leave the picture in the next listing."""
        make_image("2026-08-23/a.webp")
        make_image("2026-08-23/b.webp")
        assert len(S.list_gallery(cfg)) == 2
        S.delete_gallery_items(cfg, ["2026-08-23/a.webp"])
        assert len(S.list_gallery(cfg)) == 1

    def test_moving_refreshes_the_listing_at_once(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp")
        assert len(S.list_gallery(cfg)) == 1
        S.move_gallery_items(cfg, ["2026-08-23/a.webp"], "Tom")
        rows = S.list_gallery(cfg)
        assert len(rows) == 1
        assert "Tom" in rows[0]["rel_path"]

    def test_a_different_source_is_cached_separately(self, cfg, outputs, make_image):
        make_image("2026-08-23/a.webp")
        S.list_gallery(cfg, source="all")
        S.list_gallery(cfg, source="generated")
        assert len(S._LIST_CACHE) == 2
