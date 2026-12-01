"""Uploading a LoRA from another computer.

Each test names the thing that goes wrong in real life: a dropped connection, a damaged file, a pickle, the
USB drive changing its letter, a full disk, the same file under two names."""
from __future__ import annotations

import json
import struct

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import access, auth, lora_upload as lu, shares, users   # noqa: E402
from prompt_factory.web.app import create_app    # noqa: E402


def st_bytes(keys=None, meta=None, *, cut: int = 0) -> bytes:
    """A real, tiny .safetensors file. `cut` removes bytes from the end (a file that did not finish arriving)."""
    keys = keys or [("lora_unet_blocks_0_cross_attn_k_proj.lora_down.weight", [2, 2]),
                    ("lora_unet_blocks_0_cross_attn_k_proj.lora_up.weight", [2, 2])]
    hdr, off = {}, 0
    for name, shape in keys:
        n = 2
        for d in shape:
            n *= d
        hdr[name] = {"dtype": "F16", "shape": shape, "data_offsets": [off, off + n]}
        off += n
    if meta:
        hdr["__metadata__"] = meta
    raw = json.dumps(hdr).encode()
    data = struct.pack("<Q", len(raw)) + raw + b"\x01" * off
    return data[: len(data) - cut] if cut else data


ANIMA = st_bytes(meta={"modelspec.architecture": "anima/lora", "ss_base_model_version": "anima",
                       "modelspec.title": "Test Anima"})
KREA = st_bytes([("diffusion_model.blocks.0.attn.gate.lora_A.weight", [2, 2]),
                 ("diffusion_model.blocks.0.attn.gate.lora_B.weight", [2, 2])], {"ss_base_model_version": "krea2"})
SDXL_BY_KEYS = st_bytes([("lora_te2_text_model_encoder_layers_0_mlp_fc1.lora_down.weight", [2, 2]),
                         ("lora_te2_text_model_encoder_layers_0_mlp_fc1.lora_up.weight", [2, 2])])
MYSTERY = st_bytes([("some.layer.lora_down.weight", [2, 2]), ("some.layer.lora_up.weight", [2, 2])])


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    users._FAILS.clear()
    (data / "character.yaml").write_text("display_name: Test\n", encoding="utf-8")
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(
        "paths:\n"
        f"  outputs: {(tmp_path / 'outputs').as_posix()}\n"
        f"  recycle: {(tmp_path / 'recycle').as_posix()}\n"
        f"  galleries: {(tmp_path / 'galleries').as_posix()}\n"
        f"  character_file: {(data / 'character.yaml').as_posix()}\n"
        f"  models_root: {models.as_posix()}\n"
        "  model_roots:\n"
        f"  - {models.as_posix()}\n",
        encoding="utf-8",
    )
    c = TestClient(create_app(str(cfgfile)))
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    # the "refresh ComfyUI" step is not what these tests are about, and must not reach a real engine
    from prompt_factory.downloads import manager
    monkeypatch.setattr(manager, "post_download_refresh", lambda cfg, **k: {"stub": True})
    return c, models


class Answer:
    """The final outcome of an upload, shaped like a response: finishing now happens in the background."""

    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body


def wait_for_outcome(c, uid, timeout=20):
    import time
    end = time.time() + timeout
    while time.time() < end:
        st = c.get(f"/api/loras/upload/{uid}").json()
        if st.get("result") is not None:
            return Answer(200, st["result"])
        if st.get("error") is not None:
            e = st["error"]
            return Answer(e.get("status", 400), {"detail": e["detail"], **{k: v for k, v in e.items() if k not in ("detail", "status")}})
        time.sleep(0.02)
    raise AssertionError("the upload never finished: " + str(st))


def upload(c, name, blob, *, piece=None, **opts):
    """Send a whole file the way the browser does: start, pieces, finish, then wait for the background check."""
    r = c.post("/api/loras/upload/start", json={"name": name, "size": len(blob), **opts})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    piece = piece or len(blob)
    off = 0
    while off < len(blob):
        p = c.put(f"/api/loras/upload/{uid}?offset={off}", content=blob[off:off + piece])
        assert p.status_code == 200, p.text
        off = p.json()["received"]
    fin = c.post(f"/api/loras/upload/{uid}/finish")
    if fin.status_code != 200:
        return fin
    assert fin.json()["started"] is True
    return wait_for_outcome(c, uid)


def test_a_lora_goes_up_in_pieces_and_lands_in_its_family_folder(env):
    c, models = env
    r = upload(c, "my style.safetensors", ANIMA, piece=40, triggers="mystyle, painterly", friendly="My Style")
    out = r.json()
    assert r.status_code == 200 and out["ok"] and not out["duplicate"]
    assert out["family"] == "anima" and out["detected"]["confidence"] == "high"
    assert out["ref"] == "anima\\my style.safetensors"           # exactly what ComfyUI lists
    f = models / "loras" / "anima" / "my style.safetensors"
    assert f.read_bytes() == ANIMA                                # every byte arrived
    side = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
    assert side["triggers"] == "mystyle, painterly" and side["source"] == "upload" and len(side["sha256"]) == 64
    assert lu.family_override("anima\\my style.safetensors") == {"anima"}       # the picker now knows it
    assert not list((models / "loras").glob(".upload-*"))         # no leftover half-file


def test_the_family_is_read_from_the_file_not_the_name(env):
    c, models = env
    assert upload(c, "x1.safetensors", KREA).json()["family"] == "krea2"
    assert (models / "loras" / "x1.safetensors").is_file()          # Krea 2 LoRAs live in the loras root here
    assert upload(c, "x2.safetensors", SDXL_BY_KEYS).json()["family"] == "illustrious"
    assert (models / "loras" / "illustrious" / "x2.safetensors").is_file()
    assert lu.family_override("x1.safetensors") == {"krea2"}        # not offered to Illustrious or Anima models


def test_a_file_that_does_not_say_what_it_fits_is_flagged_not_guessed(env):
    c, models = env
    out = upload(c, "mystery.safetensors", MYSTERY).json()
    assert out["family"] is None and any("does not say" in w for w in out["warnings"])
    assert (models / "loras" / "mystery.safetensors").is_file()


def test_your_choice_wins_but_a_clash_is_pointed_out(env):
    c, models = env
    out = upload(c, "clash.safetensors", ANIMA, family="illustrious").json()
    assert out["family"] == "illustrious" and any("looks like Anima" in w for w in out["warnings"])


def test_a_dropped_connection_resumes_instead_of_starting_over(env):
    c, models = env
    uid = c.post("/api/loras/upload/start", json={"name": "r.safetensors", "size": len(ANIMA)}).json()["id"]
    assert c.put(f"/api/loras/upload/{uid}?offset=0", content=ANIMA[:30]).json()["received"] == 30
    wrong = c.put(f"/api/loras/upload/{uid}?offset=0", content=ANIMA[:30])            # the browser lost track
    assert wrong.status_code == 409 and wrong.json()["received"] == 30
    again = c.post("/api/loras/upload/start", json={"name": "r.safetensors", "size": len(ANIMA)}).json()
    assert again["id"] == uid and again["received"] == 30                             # same upload, carried on
    assert c.put(f"/api/loras/upload/{uid}?offset=30", content=ANIMA[30:]).status_code == 200
    assert c.post(f"/api/loras/upload/{uid}/finish").json()["started"]
    assert wait_for_outcome(c, uid).json()["ok"]


def test_finishing_early_is_refused_and_the_upload_stays_resumable(env):
    c, _ = env
    uid = c.post("/api/loras/upload/start", json={"name": "early.safetensors", "size": len(ANIMA)}).json()["id"]
    c.put(f"/api/loras/upload/{uid}?offset=0", content=ANIMA[:10])
    r = c.post(f"/api/loras/upload/{uid}/finish")
    assert r.status_code == 409 and r.json()["received"] == 10


def test_pickles_are_refused_before_a_byte_is_sent(env):
    c, _ = env
    for bad in ("old.ckpt", "old.pt", "old.bin", "old.pth", "noext"):
        r = c.post("/api/loras/upload/start", json={"name": bad, "size": 1000})
        assert r.status_code == 415 and "safetensors" in r.json()["detail"], bad


def test_a_name_cannot_climb_out_of_the_folder(env):
    c, models = env
    out = upload(c, "..\\..\\evil.safetensors", ANIMA).json()
    assert out["name"] == "evil.safetensors"
    assert (models / "loras" / "anima" / "evil.safetensors").is_file()
    assert not (models.parent / "evil.safetensors").exists()
    assert lu.safe_name("con.safetensors") == "_con.safetensors"
    assert lu.safe_name('a<b>:"c|d?.safetensors') == "a_b___c_d_.safetensors"


def test_a_file_cut_short_never_reaches_comfyui(env):
    c, models = env
    cut = st_bytes(meta={"ss_base_model_version": "anima"}, cut=4)
    r = upload(c, "cut.safetensors", cut)
    assert r.status_code == 400 and "incomplete" in r.json()["detail"]
    assert not list((models / "loras").rglob("cut.safetensors"))


def test_something_that_is_not_safetensors_at_all_is_refused(env):
    c, models = env
    r = upload(c, "fake.safetensors", b"this is not a model file at all, just text")
    assert r.status_code == 400 and "not a valid" in r.json()["detail"]
    assert not list((models / "loras").rglob("fake.safetensors"))


def test_the_same_file_under_another_name_is_noticed_not_stored_twice(env):
    c, models = env
    assert upload(c, "first.safetensors", ANIMA).json()["ok"]
    again = upload(c, "renamed.safetensors", ANIMA).json()
    assert again["duplicate"] and again["duplicate_of"].endswith("first.safetensors")
    assert not list((models / "loras").rglob("renamed.safetensors"))


def test_a_name_clash_asks_first_and_overwrites_only_when_told(env):
    c, models = env
    upload(c, "same.safetensors", ANIMA)
    r = c.post("/api/loras/upload/start", json={"name": "same.safetensors", "size": len(KREA)})
    assert r.status_code == 409 and r.json()["exists"] is True
    out = upload(c, "same.safetensors", KREA, overwrite=True).json()
    assert out["ok"] and (models / "loras" / "same.safetensors").read_bytes() == KREA


def test_the_drive_being_gone_is_explained_not_a_crash(env, tmp_path):
    c, models = env
    import shutil
    shutil.rmtree(models)                           # the Samsung drive came back as another letter
    r = c.post("/api/loras/upload/start", json={"name": "a.safetensors", "size": 1000})
    assert r.status_code == 503 and "not available" in r.json()["detail"] and "letter" in r.json()["detail"]
    assert c.get("/api/loras/library").status_code == 503


def test_a_full_drive_is_refused_up_front(env, monkeypatch):
    c, _ = env
    import collections
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(lu.shutil, "disk_usage", lambda p: usage(100, 99, 1024))
    r = c.post("/api/loras/upload/start", json={"name": "big.safetensors", "size": 5 * 1024 ** 2})
    assert r.status_code == 507 and "free space" in r.json()["detail"]


def test_too_much_data_for_the_declared_size_is_refused(env):
    c, _ = env
    uid = c.post("/api/loras/upload/start", json={"name": "liar.safetensors", "size": 20}).json()["id"]
    r = c.put(f"/api/loras/upload/{uid}?offset=0", content=b"x" * 50)
    assert r.status_code == 413


def test_the_library_lists_refiles_and_removes_without_erasing(env):
    c, models = env
    upload(c, "keep.safetensors", MYSTERY)
    lib = c.get("/api/loras/library").json()
    row = next(i for i in lib["items"] if i["name"] == "keep.safetensors")
    assert row["family"] is None
    assert c.post("/api/loras/library/family", json={"rel": row["rel"], "family": "krea2"}).json()["ok"]
    assert lu.family_override("keep.safetensors") == {"krea2"}
    done = c.post("/api/loras/library/remove", json={"rel": row["rel"]}).json()
    assert done["ok"] and not (models / "loras" / "keep.safetensors").exists()
    assert (models / "_removed" / "loras" / "keep.safetensors").is_file()       # recoverable by hand
    assert c.post("/api/loras/library/remove", json={"rel": "../../etc/passwd"}).status_code == 404


def test_only_the_owner_may_upload():
    user = {"role": "user", "features": ["snake", "grow", "edit", "detail"]}
    for method, path in (("POST", "/api/loras/upload/start"), ("PUT", "/api/loras/upload/abc"),
                         ("POST", "/api/loras/library/remove"), ("GET", "/api/loras/library")):
        assert not access.allowed(user, method, path), path
    assert access.allowed({"role": "owner"}, "POST", "/api/loras/upload/start")


def test_signed_out_gets_nothing(env):
    c, _ = env
    anon = TestClient(c.app)
    assert anon.post("/api/loras/upload/start", json={"name": "a.safetensors", "size": 100}).status_code == 401


def test_finishing_answers_at_once_and_the_page_can_watch_it(env):
    c, models = env
    uid = c.post("/api/loras/upload/start", json={"name": "w.safetensors", "size": len(ANIMA)}).json()["id"]
    c.put(f"/api/loras/upload/{uid}?offset=0", content=ANIMA)
    fin = c.post(f"/api/loras/upload/{uid}/finish")
    assert fin.status_code == 200 and fin.json()["started"] is True        # no waiting for the check
    out = wait_for_outcome(c, uid)
    assert out.json()["ok"] and out.json()["refresh"] == "background"       # the slow list refresh is not in the way
    st = c.get(f"/api/loras/upload/{uid}").json()
    assert st["stage"] == "done" and st["stage_label"] == "Done" and st["running"] is False


def test_an_upload_shows_in_active_rituals_with_real_progress(env):
    c, models = env
    uid = c.post("/api/loras/upload/start", json={"name": "p.safetensors", "size": len(ANIMA)}).json()["id"]
    c.put(f"/api/loras/upload/{uid}?offset=0", content=ANIMA[:60])
    rows = [j for j in c.get("/api/downloads/jobs").json()["jobs"] if j["id"] == "up-" + uid]
    assert len(rows) == 1
    row = rows[0]
    assert row["source"] == "upload" and row["status"] == "running" and row["filename"] == "p.safetensors"
    assert row["bytes_done"] == 60 and row["bytes_total"] == len(ANIMA) and "sending" in row["subdir"]
    c.put(f"/api/loras/upload/{uid}?offset=60", content=ANIMA[60:])
    wait_for_outcome(c, c.post(f"/api/loras/upload/{uid}/finish") and uid)
    jobs = c.get("/api/downloads/jobs").json()["jobs"]
    assert not [j for j in jobs if j["id"] == "up-" + uid]                  # no longer "active"
    done = [j for j in jobs if j["source"] == "upload" and j["filename"] == "p.safetensors"]
    assert done and done[0]["status"] == "done"                             # and it is in the history


def test_a_failed_upload_is_remembered_in_the_history_with_the_reason(env):
    c, _ = env
    out = upload(c, "broken.safetensors", st_bytes(meta={"ss_base_model_version": "anima"}, cut=4))
    assert out.status_code == 400
    bad = [j for j in c.get("/api/downloads/jobs").json()["jobs"] if j["filename"] == "broken.safetensors"]
    assert bad and bad[0]["status"] == "error" and "incomplete" in bad[0]["error"]


def test_cancelling_from_active_rituals_deletes_the_half_sent_file(env):
    c, models = env
    uid = c.post("/api/loras/upload/start", json={"name": "c.safetensors", "size": len(ANIMA)}).json()["id"]
    c.put(f"/api/loras/upload/{uid}?offset=0", content=ANIMA[:30])
    assert list((models / "loras").glob(".upload-*"))
    assert c.post(f"/api/downloads/jobs/up-{uid}/cancel", json={}).json()["ok"]
    assert not list((models / "loras").glob(".upload-*"))
    assert not [j for j in c.get("/api/downloads/jobs").json()["jobs"] if j["id"] == "up-" + uid]
