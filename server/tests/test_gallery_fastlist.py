"""The fast gallery listing: same answers as before, far fewer disk lookups.

The old listing did about ten file lookups per picture on every refresh. The new
one walks the folders once and reuses a per-file entry until the picture, its
sidecar or the naming rule changes. These tests pin down that it stays correct:
a changed sidecar shows up, a new or deleted picture shows up, half-written
files are hidden, and the slimmed metadata never loses what the page reads.
"""
from __future__ import annotations

import io
import json
import os

import pytest

from prompt_factory.gallery import service as S

WEBP = b"RIFF\x04\x00\x00\x00WEBP" + b"\x00" * 8


@pytest.fixture(autouse=True)
def _fresh_caches():
    S.forget_cached()
    S.forget_listing()
    yield
    S.forget_cached()
    S.forget_listing()


def listing(cfg, outputs, **kw):
    return S._list_gallery_root(cfg, outputs, **kw)


class TestSameAnswers:
    def test_fields_come_from_the_sidecar(self, cfg, outputs, make_image):
        make_image("2026-10-20/a.webp", meta={"seed": 77, "job_id": "j01", "round": 2, "checkpoint": "m.safetensors"})
        (it,) = listing(cfg, outputs)
        assert it["rel_path"] == "2026-10-20/a.webp"
        assert it["run_id"] == "2026-10-20"
        assert (it["seed"], it["job_id"], it["round"]) == (77, "j01", 2)
        assert it["meta"]["checkpoint"] == "m.safetensors"
        assert it["bucket"] == "generated"
        assert os.path.isfile(it["path"])

    def test_old_sidecar_beside_the_image_is_still_found(self, cfg, outputs, make_image):
        p = make_image("2026-10-20/old.webp")
        (p.parent / "old.json").write_text(json.dumps({"seed": 5}), encoding="utf-8")
        (it,) = listing(cfg, outputs)
        assert it["seed"] == 5

    def test_a_picture_with_no_sidecar_is_still_listed(self, cfg, outputs, make_image):
        make_image("2026-10-20/plain.webp")
        assert [i["rel_path"] for i in listing(cfg, outputs)] == ["2026-10-20/plain.webp"]

    def test_character_folders_nest(self, cfg, outputs, make_image):
        make_image("Mia/2026-10-20/m.webp", meta={"character_name": "Mia"})
        (it,) = listing(cfg, outputs)
        assert it["rel_path"] == "Mia/2026-10-20/m.webp" and it["run_id"] == "Mia"

    def test_newest_first(self, cfg, outputs, make_image):
        a = make_image("d/a.webp")
        b = make_image("d/b.webp")
        os.utime(a, (1_700_000_000, 1_700_000_000))
        os.utime(b, (1_700_000_900, 1_700_000_900))
        assert [i["rel_path"] for i in listing(cfg, outputs)] == ["d/b.webp", "d/a.webp"]

    def test_sources(self, cfg, outputs, make_image):
        make_image("d/still.webp")
        make_image("d/ltx/clip_anim.webp")
        make_image("d/detailed/fixed.webp")
        got = {i["rel_path"]: i["bucket"] for i in listing(cfg, outputs, source="all")}
        assert got == {"d/still.webp": "generated", "d/ltx/clip_anim.webp": "ltx", "d/detailed/fixed.webp": "detailed"}
        assert [i["rel_path"] for i in listing(cfg, outputs, source="generated")] == ["d/still.webp"]
        assert [i["rel_path"] for i in listing(cfg, outputs, source="ltx")] == ["d/ltx/clip_anim.webp"]
        assert [i["rel_path"] for i in listing(cfg, outputs, source="detailed")] == ["d/detailed/fixed.webp"]

    def test_one_run_only(self, cfg, outputs, make_image):
        make_image("d1/a.webp")
        make_image("d2/b.webp")
        assert [i["rel_path"] for i in listing(cfg, outputs, run_id="d2")] == ["d2/b.webp"]

    def test_a_run_id_can_never_be_a_path(self, cfg, outputs, make_image):
        make_image("d1/a.webp")
        for bad in ("..", ".", "../outputs", "d1/..", "d1\\.."):
            assert listing(cfg, outputs, run_id=bad) == []

    def test_a_missing_folder_is_an_empty_gallery(self, cfg, tmp_path):
        assert S._list_gallery_root(cfg, tmp_path / "nope") == []


class TestStaysCorrectWhenThingsChange:
    def test_second_listing_reuses_built_entries(self, cfg, outputs, make_image, monkeypatch):
        make_image("d/a.webp", meta={"seed": 1})
        listing(cfg, outputs)
        monkeypatch.setattr(S, "_read_sidecar_file", lambda *_a: pytest.fail("sidecar re-read for an unchanged picture"))
        assert len(listing(cfg, outputs)) == 1

    def test_an_edited_sidecar_is_picked_up(self, cfg, outputs, make_image):
        p = make_image("d/a.webp", meta={"seed": 1})
        assert listing(cfg, outputs)[0]["seed"] == 1
        sc = p.parent / "json" / "a.json"
        sc.write_text(json.dumps({"seed": 2, "padding": "x" * 10}), encoding="utf-8")
        os.utime(sc, None)
        assert listing(cfg, outputs)[0]["seed"] == 2

    def test_a_new_picture_appears_and_a_deleted_one_goes(self, cfg, outputs, make_image):
        a = make_image("d/a.webp")
        assert len(listing(cfg, outputs)) == 1
        make_image("d/b.webp")
        assert len(listing(cfg, outputs)) == 2
        a.unlink()
        assert [i["rel_path"] for i in listing(cfg, outputs)] == ["d/b.webp"]

    def test_a_sidecar_that_arrives_later_is_picked_up(self, cfg, outputs, make_image):
        p = make_image("d/a.webp")
        assert listing(cfg, outputs)[0]["seed"] is None
        jd = p.parent / "json"
        jd.mkdir()
        (jd / "a.json").write_text(json.dumps({"seed": 9}), encoding="utf-8")
        assert listing(cfg, outputs)[0]["seed"] == 9

    def test_a_moved_picture_is_listed_at_its_new_place_only(self, cfg, outputs, make_image):
        p = make_image("d/a.webp")
        listing(cfg, outputs)
        (outputs / "e").mkdir()
        p.rename(outputs / "e" / "a.webp")
        assert [i["rel_path"] for i in listing(cfg, outputs)] == ["e/a.webp"]

    def test_a_half_written_picture_is_hidden_until_it_is_whole(self, cfg, outputs):
        p = outputs / "d" / "w.webp"
        p.parent.mkdir()
        p.write_bytes(b"RIFF\x00\x10\x00\x00WEBP" + b"\x00" * 8)        # header says ~4 KB, only 20 bytes written
        assert listing(cfg, outputs) == []
        p.write_bytes(b"RIFF\x00\x10\x00\x00WEBP" + b"\x00" * 4096)     # now the whole thing
        assert len(listing(cfg, outputs)) == 1

    def test_a_new_naming_rule_renames_without_a_restart(self, cfg, outputs, make_image):
        make_image("d/a.webp", meta={"mutable": {"nsfw_level": "sfw", "setting": "kitchen"}})
        first = listing(cfg, outputs, character_pack={"display_name": "Mia"})[0]["filename"]
        second = listing(cfg, outputs, character_pack={"display_name": "Zed"})[0]["filename"]
        assert "Mia" in first and "Zed" in second and first != second
        assert listing(cfg, outputs, character_pack={"display_name": "Mia"})[0]["filename"] == first

    def test_returned_items_are_copies(self, cfg, outputs, make_image):
        make_image("d/a.webp")
        listing(cfg, outputs)[0]["instance"] = "x"
        assert "instance" not in listing(cfg, outputs)[0]


class TestSlimMeta:
    def test_long_prompts_are_shortened_but_searchable(self):
        m = S._slim_meta({"positive": "word " * 500, "negative": "bad " * 500, "seed": 3})
        assert len(m["positive"]) == 701 and m["positive"].endswith("…")
        assert len(m["negative"]) == 261
        assert m["seed"] == 3

    def test_big_unused_fields_are_left_out_and_small_ones_kept(self):
        m = S._slim_meta({"stack_note": "n" * 5000, "webp_path": "p" * 300, "loras": [{"n": "a", "w": 1}] * 40,
                          "mutable": {"nsfw_level": "sfw"}, "weird": {"k": "v" * 900}, "checkpoint": "m.safetensors"})
        assert "stack_note" not in m and "webp_path" not in m and "weird" not in m
        assert len(m["loras"]) == 40 and m["mutable"] == {"nsfw_level": "sfw"}
        assert m["checkpoint"] == "m.safetensors"

    def test_the_sidecar_on_disk_is_never_changed(self, cfg, outputs, make_image):
        big = "p" * 5000
        p = make_image("d/a.webp", meta={"positive": big})
        listing(cfg, outputs)
        assert json.loads((p.parent / "json" / "a.json").read_text(encoding="utf-8"))["positive"] == big

    def test_the_page_still_gets_every_field_it_filters_on(self, cfg, outputs, make_image):
        meta = {"batch_name": "B", "checkpoint": "m", "character_name": "C", "category": "NSFW",
                "created_at": "2026-10-20T10:00:00", "kind": "x", "frames": 3, "worker": "w", "setting": "s", "action": "a"}
        make_image("d/a.webp", meta=meta)
        got = listing(cfg, outputs)[0]["meta"]
        for k, v in meta.items():
            assert got[k] == v


# ── the compressed reply ───────────────────────────────────────────────
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory.web.app import create_app   # noqa: E402


@pytest.fixture()
def client(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
    (data / "character.yaml").write_text("display_name: Test\n", encoding="utf-8")
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(
        "paths:\n"
        f"  outputs: {(tmp_path / 'outputs').as_posix()}\n"
        f"  recycle: {(tmp_path / 'recycle').as_posix()}\n"
        f"  galleries: {(tmp_path / 'galleries').as_posix()}\n"
        f"  character_file: {(data / 'character.yaml').as_posix()}\n"
        "auth:\n  enabled: false\n",
        encoding="utf-8",
    )
    with TestClient(create_app(str(cfgfile))) as c:
        c.outputs = tmp_path / "outputs"            # type: ignore[attr-defined]
        yield c


class TestCompressedReply:
    def _put(self, client, name="a.webp"):
        r = client.post("/api/gallery/upload", files=[("files", (name, io.BytesIO(WEBP), "image/webp"))],
                        data={"character": "", "day": "2026-10-20"})
        assert r.status_code == 200

    def test_gzip_when_the_browser_asks_and_plain_when_it_does_not(self, client):
        self._put(client)
        gz = client.get("/api/gallery", headers={"Accept-Encoding": "gzip"})
        assert gz.status_code == 200 and gz.headers.get("content-encoding") == "gzip"
        plain = client.get("/api/gallery", headers={"Accept-Encoding": "identity"})
        assert plain.status_code == 200 and "content-encoding" not in plain.headers
        assert gz.json() == plain.json()
        assert [i["rel_path"] for i in plain.json()["items"]] == ["2026-10-20/a.webp"]
        assert plain.json()["boxes"]

    def test_a_new_upload_shows_at_once_despite_the_shared_reply(self, client):
        self._put(client, "a.webp")
        assert len(client.get("/api/gallery").json()["items"]) == 1
        self._put(client, "b.webp")                       # upload calls forget_listing()
        assert len(client.get("/api/gallery").json()["items"]) == 2

    def test_delete_shows_at_once(self, client):
        self._put(client)
        assert len(client.get("/api/gallery").json()["items"]) == 1
        client.post("/api/gallery/delete", json={"paths": ["2026-10-20/a.webp"]})
        assert client.get("/api/gallery").json()["items"] == []


def test_every_item_carries_a_change_stamp(cfg, outputs, make_image):
    """The page puts `v` in the picture's URL, so a browser can keep each version for good."""
    from prompt_factory.gallery.service import list_gallery

    p = make_image("2026-08-23/Tom/a.webp")
    first = list_gallery(cfg)
    items = first["items"] if isinstance(first, dict) else first
    assert items and items[0]["v"] == p.stat().st_mtime_ns
