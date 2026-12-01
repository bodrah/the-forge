"""Bringing outside pictures into the gallery.

Uploading writes into the library, so the rules that matter are: it lands
where you chose, it cannot overwrite anything, and it cannot be talked into
writing outside outputs/ or inventing a folder for a date that has not
happened.

The endpoint is a FastAPI handler with multipart parsing, so these drive it
through TestClient rather than calling it directly.
"""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory.web.app import create_app   # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)     # enough to be a real file


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """An app pointed at a throwaway outputs tree, with auth disabled."""
    cfgfile = tmp_path / "config.yaml"
    (tmp_path / "outputs").mkdir()
    (tmp_path / "data").mkdir()
    cfgfile.write_text(
        "paths:\n"
        f"  outputs: {(tmp_path / 'outputs').as_posix()}\n"
        "auth:\n"
        "  enabled: false\n",
        encoding="utf-8",
    )
    app = create_app(str(cfgfile))
    with TestClient(app) as c:
        c.outputs = tmp_path / "outputs"          # type: ignore[attr-defined]
        yield c


def up(client, name="pic.png", data=PNG, character="", day=""):
    return client.post(
        "/api/gallery/upload",
        files=[("files", (name, io.BytesIO(data), "image/png"))],
        data={"character": character, "day": day},
    )


class TestDestination:
    def test_blank_character_goes_to_the_date_folder(self, client):
        r = up(client, day="2026-08-23")
        assert r.status_code == 200
        assert (client.outputs / "2026-08-23" / "pic.png").is_file()

    def test_a_name_files_it_under_that_character(self, client):
        up(client, character="Michelle", day="2026-08-23")
        assert (client.outputs / "Michelle" / "2026-08-23" / "pic.png").is_file()

    def test_it_joins_an_existing_folder_ignoring_case(self, client):
        (client.outputs / "toM").mkdir()
        r = up(client, character="Tom", day="2026-08-23")
        assert r.json()["character"] == "toM"
        assert (client.outputs / "toM" / "2026-08-23" / "pic.png").is_file()

    def test_the_reply_names_the_folder_it_used(self, client):
        r = up(client, character="Michelle", day="2026-08-23")
        assert r.json()["folder"] == "Michelle/2026-08-23"


class TestDates:
    def test_a_given_day_is_honoured(self, client):
        up(client, day="2026-08-19")
        assert (client.outputs / "2026-08-19" / "pic.png").is_file()

    def test_no_day_means_today(self, client):
        up(client)
        today = datetime.now().strftime("%Y-%m-%d")
        assert (client.outputs / today / "pic.png").is_file()

    def test_a_future_day_is_refused_and_becomes_today(self, client):
        """An upload must not be able to invent a folder for next year."""
        soon = (datetime.now() + timedelta(days=400)).strftime("%Y-%m-%d")
        r = up(client, day=soon)
        assert r.json()["day"] == datetime.now().strftime("%Y-%m-%d")

    def test_nonsense_day_falls_back_to_today(self, client):
        r = up(client, day="not-a-date")
        assert r.json()["day"] == datetime.now().strftime("%Y-%m-%d")


class TestSafety:
    def test_it_never_overwrites_an_existing_file(self, client):
        up(client, data=b"FIRST" + PNG, day="2026-08-23")
        up(client, data=b"SECOND" + PNG, day="2026-08-23")
        d = client.outputs / "2026-08-23"
        assert (d / "pic.png").read_bytes().startswith(b"FIRST")
        assert (d / "pic-2.png").is_file()

    def test_a_path_in_the_filename_cannot_escape(self, client):
        r = up(client, name="../../evil.png", day="2026-08-23")
        assert r.status_code == 200
        assert not (client.outputs.parent / "evil.png").exists()
        assert list((client.outputs / "2026-08-23").glob("*.png"))

    def test_a_character_name_cannot_escape_either(self, client):
        up(client, character="../../oops", day="2026-08-23")
        assert not (client.outputs.parent.parent / "oops").exists()

    def test_the_wrong_kind_of_file_is_skipped(self, client):
        r = client.post(
            "/api/gallery/upload",
            files=[("files", ("notes.txt", io.BytesIO(b"hello"), "text/plain"))],
            data={"character": "", "day": "2026-08-23"},
        )
        body = r.json()
        assert body["count"] == 0
        assert body["skipped"]

    def test_an_empty_file_is_skipped(self, client):
        r = client.post(
            "/api/gallery/upload",
            files=[("files", ("empty.png", io.BytesIO(b""), "image/png"))],
            data={"character": "", "day": "2026-08-23"},
        )
        assert r.json()["count"] == 0

    def test_no_files_is_a_clear_error(self, client):
        r = client.post("/api/gallery/upload", data={"character": ""})
        assert r.status_code in (400, 422)


class TestSidecar:
    def test_a_sidecar_is_written(self, client):
        up(client, character="Michelle", day="2026-08-23")
        sc = client.outputs / "Michelle" / "2026-08-23" / "json" / "pic.json"
        assert sc.is_file()

    def test_the_sidecar_carries_the_date_and_character(self, client):
        """Or the gallery's filters treat an upload as an orphan."""
        up(client, character="Michelle", day="2026-08-23")
        d = json.loads(
            (client.outputs / "Michelle" / "2026-08-23" / "json" / "pic.json")
            .read_text(encoding="utf-8"))
        assert d["character_name"] == "Michelle"
        assert d["created_at"].startswith("2026-08-23")
        assert d["uploaded"] is True

    def test_it_remembers_the_original_filename(self, client):
        up(client, name="my holiday pic.png", day="2026-08-23")
        js = list((client.outputs / "2026-08-23" / "json").glob("*.json"))
        d = json.loads(js[0].read_text(encoding="utf-8"))
        assert d["original_filename"] == "my holiday pic.png"


class TestVideo:
    def test_a_clip_is_accepted(self, client):
        r = client.post(
            "/api/gallery/upload",
            files=[("files", ("clip.mp4", io.BytesIO(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 40), "video/mp4"))],
            data={"character": "", "day": "2026-08-23"},
        )
        assert r.json()["count"] == 1
        assert (client.outputs / "2026-08-23" / "clip.mp4").is_file()
