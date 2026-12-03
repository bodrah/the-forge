"""Accounts, roles, separate galleries and sharing.

These drive a real app (auth ON) against a throwaway folder. Nothing here may
touch the real data/ files, outputs/ or recycle/: every path is redirected into
tmp_path before the app starts. They never queue a render.
"""
from __future__ import annotations

import io
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import access, auth, shares, users   # noqa: E402
from prompt_factory.web.app import create_app           # noqa: E402

PNG = b"RIFF\x04\x00\x00\x00WEBP" + b"\x00" * 8     # enough to be a real picture
OWNER_PW = "owner-pass-123"
USER_PW = "user-pass-123"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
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
        f"  character_file: {(data / 'character.yaml').as_posix()}\n",
        encoding="utf-8",
    )
    app = create_app(str(cfgfile))
    return app, tmp_path


def new_client(app):
    return TestClient(app)


def setup_owner(app):
    c = new_client(app)
    r = c.post("/api/auth/setup", json={"username": "boss", "password": OWNER_PW, "remember": True})
    assert r.status_code == 200, r.text
    return c


def make_user(owner, name):
    r = owner.post("/api/people", json={"username": name, "password": USER_PW})
    assert r.status_code == 200, r.text
    return r.json()["user"]["id"]


def login(app, name, pw=USER_PW):
    c = new_client(app)
    r = c.post("/api/auth/login", json={"username": name, "password": pw})
    assert r.status_code == 200, r.text
    return c


def upload(c, name="pic.webp", day="2026-10-20"):
    return c.post("/api/gallery/upload",
                  files=[("files", (name, io.BytesIO(PNG), "image/webp"))],
                  data={"character": "", "day": day})


def listed(c):
    r = c.get("/api/gallery")
    assert r.status_code == 200, r.text
    d = r.json()
    items = d["items"] if isinstance(d, dict) else d
    return [i.get("rel_path") or i.get("path") for i in items]


# ── sign-in ────────────────────────────────────────────────────────────
class TestSignIn:
    def test_nothing_works_signed_out(self, env):
        app, _ = env
        c = new_client(app)
        assert c.get("/api/gallery").status_code == 401
        assert c.get("/api/shared/inbox").status_code == 401

    def test_owner_then_user_can_sign_in(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        alice = login(app, "alice")
        me = alice.get("/api/auth/me").json()
        assert me["role"] == "user" and me["username"] == "alice"

    def test_wrong_password_and_rate_limit(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        c = new_client(app)
        for _ in range(5):
            assert c.post("/api/auth/login", json={"username": "alice", "password": "nope-nope"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "alice", "password": USER_PW}).status_code == 429

    def test_disabled_account_is_locked_out_at_once(self, env):
        app, _ = env
        owner = setup_owner(app)
        uid = make_user(owner, "alice")
        alice = login(app, "alice")
        assert alice.get("/api/gallery").status_code == 200
        assert owner.put(f"/api/people/{uid}", json={"disabled": True}).status_code == 200
        assert alice.get("/api/gallery").status_code == 401
        assert new_client(app).post("/api/auth/login", json={"username": "alice", "password": USER_PW}).status_code == 401

    def test_password_reset_signs_old_sessions_out(self, env):
        app, _ = env
        owner = setup_owner(app)
        uid = make_user(owner, "alice")
        alice = login(app, "alice")
        owner.put(f"/api/people/{uid}", json={"password": "brand-new-pass"})
        assert alice.get("/api/gallery").status_code == 401

    def test_old_single_user_cookie_still_works_for_the_owner(self, env):
        app, _ = env
        setup_owner(app)
        tok, _exp = auth.make_token("boss", True)           # the pre-upgrade cookie format
        c = new_client(app)
        c.cookies.set(auth.COOKIE_NAME, tok)
        assert c.get("/api/auth/me").json()["role"] == "owner"

    def test_legacy_login_is_migrated_to_the_owner(self, env):
        app, tmp = env
        auth.set_credentials("legacy", OWNER_PW)             # what auth.json held before
        assert users.has_owner()
        c = new_client(app)
        assert c.post("/api/auth/login", json={"username": "legacy", "password": OWNER_PW}).status_code == 200


# ── who may call what ──────────────────────────────────────────────────
class TestRoles:
    OWNER_ONLY = [
        ("GET", "/api/settings/system"), ("GET", "/api/settings/keys/reveal"),
        ("GET", "/api/downloads/keys"), ("POST", "/api/restart"), ("GET", "/api/people"),
        ("POST", "/api/people"), ("POST", "/api/auth/view-as"), ("POST", "/api/vram/free"),
        ("POST", "/api/video/queue/pause"), ("POST", "/api/gen/cancel-all"),
        ("PUT", "/api/instances"), ("GET", "/api/engine/mode"), ("POST", "/api/reveal-path"),
        ("GET", "/api/jobs"), ("POST", "/api/run-round"), ("GET", "/api/character"),
        ("GET", "/api/ltx/folder-tree"), ("POST", "/api/ltx/import-local"),
    ]

    def test_a_user_is_refused_every_owner_route(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        alice = login(app, "alice")
        for method, path in self.OWNER_ONLY:
            r = alice.request(method, path, json={} if method != "GET" else None)
            assert r.status_code == 403, (method, path, r.status_code)

    def test_there_is_no_guest_way_in(self, env):
        app, _ = env
        owner = setup_owner(app)
        g = new_client(app)
        assert g.post("/api/auth/guest").status_code in (401, 404, 405)      # guests were removed
        for path in ("/api/gallery", "/api/shared/inbox", "/api/auth/me"):
            assert g.get(path).status_code == 401, path                      # you sign in or you see nothing
        r = owner.post("/api/people", json={"username": "guest", "password": USER_PW})
        assert r.status_code == 400                                          # and nobody can take the name

    def test_ticked_service_opens_only_its_own_routes(self, env):
        app, _ = env
        owner = setup_owner(app)
        uid = make_user(owner, "alice")
        alice = login(app, "alice")
        assert alice.get("/api/character").status_code == 403
        owner.put(f"/api/people/{uid}", json={"features": ["character"]})
        assert alice.get("/api/character").status_code != 403
        assert alice.get("/api/settings/system").status_code == 403      # still not

    def test_access_table_defaults_to_deny_for_unknown_routes(self):
        user = {"id": "u1", "role": "user", "features": list(users.OPTIONAL_FEATURES)}
        assert not access.allowed(user, "GET", "/api/some/new/route")
        assert not access.allowed(user, "POST", "/api/ltx/import-local")     # disk-browsing stays owner-only
        assert not access.allowed(user, "POST", "/api/video/queue/pause")
        assert access.allowed(None, "GET", "/api/anything")                  # auth switched off = owner


# ── separate galleries ─────────────────────────────────────────────────
class TestSeparateGalleries:
    def test_each_person_has_their_own_folder_and_list(self, env):
        app, tmp = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        make_user(owner, "bob")
        alice, bob = login(app, "alice"), login(app, "bob")
        assert upload(owner, "boss.webp").status_code == 200
        assert upload(alice, "a.webp").status_code == 200
        assert upload(bob, "b.webp").status_code == 200
        # the owner's pictures stay in the ORIGINAL outputs/ folder (and show up
        # through the link in galleries/); people get real folders in galleries/
        assert (tmp / "outputs" / "2026-10-20" / "boss.webp").is_file()
        assert (tmp / "galleries" / "boss" / "2026-10-20" / "boss.webp").is_file()
        assert (tmp / "galleries" / "alice" / "2026-10-20" / "a.webp").is_file()
        assert (tmp / "galleries" / "bob" / "2026-10-20" / "b.webp").is_file()
        assert not (tmp / "outputs" / "alice").exists()
        assert [p for p in listed(alice) if "a.webp" in p] and not [p for p in listed(alice) if "b.webp" in p or "boss.webp" in p]
        assert [p for p in listed(bob) if "b.webp" in p] and not [p for p in listed(bob) if "a.webp" in p or "boss.webp" in p]

    def test_nobody_can_fetch_somebody_elses_file(self, env):
        app, tmp = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        make_user(owner, "bob")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "secret.webp")
        upload(owner, "boss.webp")
        assert alice.get("/api/file", params={"path": "2026-10-20/secret.webp"}).status_code == 200
        # bob guesses alice's path every way he can
        for guess in ["2026-10-20/secret.webp", "galleries/alice/2026-10-20/secret.webp",
                      "alice/2026-10-20/secret.webp", "../alice/2026-10-20/secret.webp",
                      str(tmp / "galleries" / "alice" / "2026-10-20" / "secret.webp"),
                      "../galleries/alice/2026-10-20/secret.webp"]:
            assert bob.get("/api/file", params={"path": guess}).status_code in (400, 403, 404), guess
        # nor the owner's
        for guess in ["2026-10-20/boss.webp", str(tmp / "outputs" / "2026-10-20" / "boss.webp"),
                      str(tmp / "galleries" / "boss" / "2026-10-20" / "boss.webp"),
                      "../outputs/2026-10-20/boss.webp", "../boss/2026-10-20/boss.webp"]:
            assert alice.get("/api/file", params={"path": guess}).status_code in (400, 403, 404), guess

    def test_delete_and_move_stay_inside_your_own_folder(self, env):
        app, tmp = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        make_user(owner, "bob")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        # bob tries to destroy alice's picture and the owner's
        upload(owner, "boss.webp")
        bob.post("/api/gallery/delete", json={"paths": ["2026-10-20/a.webp", "2026-10-20/boss.webp"]})
        assert any("a.webp" in p for p in listed(alice))
        assert (tmp / "outputs" / "2026-10-20" / "boss.webp").is_file()
        # a zip request for a file that is not his yields nothing of alice's
        r = bob.post("/api/gallery/zip", json={"paths": ["2026-10-20/a.webp"]})
        assert r.status_code in (400, 404)

    def test_recycle_bins_are_separate(self, env):
        app, tmp = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        make_user(owner, "bob")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        alice.post("/api/gallery/delete", json={"paths": ["2026-10-20/a.webp"]})
        assert len(alice.get("/api/recycle").json().get("items", [])) == 1
        assert len(bob.get("/api/recycle").json().get("items", [])) == 0
        assert len(owner.get("/api/recycle").json().get("items", [])) == 0

    def test_owner_can_view_as_a_user_read_only(self, env):
        app, tmp = env
        owner = setup_owner(app)
        uid = make_user(owner, "alice")
        alice = login(app, "alice")
        upload(alice, "a.webp")
        upload(owner, "boss.webp")
        assert not any("a.webp" in p for p in listed(owner))
        assert owner.post("/api/auth/view-as", json={"uid": uid}).status_code == 200
        assert any("a.webp" in p for p in listed(owner)) and not any("boss.webp" in p for p in listed(owner))
        r = owner.post("/api/gallery/delete", json={"paths": ["2026-10-20/a.webp"]})
        assert r.status_code == 403                           # read only until edit mode is on
        assert any("a.webp" in p for p in listed(alice))
        owner.post("/api/auth/view-as", json={"uid": None})
        assert any("boss.webp" in p for p in listed(owner))

    def test_queue_rows_belong_to_their_owner(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        alice = login(app, "alice")
        assert alice.get("/api/video/queue").json()["jobs"] == []
        # a user can neither remove nor retry a job that is not theirs
        assert alice.post("/api/video/queue/vj999/remove").status_code == 404
        assert alice.post("/api/video/queue/vj999/retry").status_code == 404


# ── sharing ────────────────────────────────────────────────────────────
class TestSharing:
    def _share(self, c, paths, to, **kw):
        body = {"paths": paths, "to": to}
        body.update(kw)
        return c.post("/api/shared/create", json=body)

    def test_share_to_one_person_only(self, env):
        app, _ = env
        owner = setup_owner(app)
        b_id = make_user(owner, "bob")
        make_user(owner, "alice")
        make_user(owner, "carol")
        alice, bob, carol = login(app, "alice"), login(app, "bob"), login(app, "carol")
        upload(alice, "a.webp")
        r = self._share(alice, ["2026-10-20/a.webp"], [b_id], note="look")
        assert r.status_code == 200 and r.json()["shared"] == 1
        item = bob.get("/api/shared/inbox").json()["items"][0]
        assert item["from"] == "alice" and item["note"] == "look"
        assert bob.get(item["url"]).status_code == 200
        assert carol.get("/api/shared/inbox").json()["items"] == []
        assert carol.get(item["url"]).status_code == 404       # not even "forbidden"

    def test_cannot_share_a_picture_that_is_not_yours(self, env):
        app, _ = env
        owner = setup_owner(app)
        b_id = make_user(owner, "bob")
        make_user(owner, "alice")
        alice = login(app, "alice")
        upload(owner, "boss.webp")
        assert self._share(alice, ["2026-10-20/boss.webp"], [b_id]).status_code == 400

    def test_unshare_removes_access_at_once(self, env):
        app, _ = env
        owner = setup_owner(app)
        b_id = make_user(owner, "bob")
        make_user(owner, "alice")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        self._share(alice, ["2026-10-20/a.webp"], [b_id])
        item = bob.get("/api/shared/inbox").json()["items"][0]
        sid = alice.get("/api/shared/mine").json()["items"][0]["id"]
        assert bob.post("/api/shared/revoke", json={"id": sid}).status_code == 404   # not his to revoke
        assert alice.post("/api/shared/revoke", json={"id": sid}).status_code == 200
        assert bob.get(item["url"]).status_code == 404
        assert bob.get("/api/shared/inbox").json()["items"] == []

    def test_everyone_and_all_users_both_reach_every_signed_in_person(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        make_user(owner, "bob")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        upload(alice, "b.webp")
        self._share(alice, ["2026-10-20/a.webp"], "everyone")
        self._share(alice, ["2026-10-20/b.webp"], "users")
        names = sorted(i["name"] for i in bob.get("/api/shared/inbox").json()["items"])
        assert names == ["a.webp", "b.webp"]
        assert new_client(app).get("/api/shared/inbox").status_code == 401   # signed out sees nothing

    def test_hidden_prompt_and_no_copy_are_respected(self, env):
        app, tmp = env
        owner = setup_owner(app)
        b_id = make_user(owner, "bob")
        make_user(owner, "alice")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        self._share(alice, ["2026-10-20/a.webp"], [b_id], show_prompt=False, can_copy=False)
        item = bob.get("/api/shared/inbox").json()["items"][0]
        assert bob.get("/api/shared/meta/" + item["id"]).json() == {"hidden": True}
        assert bob.post("/api/shared/copy", json={"id": item["id"]}).status_code == 403

    def test_save_a_copy_lands_in_my_folder_and_deleting_the_original_ends_the_share(self, env):
        app, tmp = env
        owner = setup_owner(app)
        b_id = make_user(owner, "bob")
        make_user(owner, "alice")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        self._share(alice, ["2026-10-20/a.webp"], [b_id])
        item = bob.get("/api/shared/inbox").json()["items"][0]
        assert bob.post("/api/shared/copy", json={"id": item["id"]}).status_code == 200
        assert any("shared-with-me" in p for p in listed(bob))
        alice.post("/api/gallery/delete", json={"paths": ["2026-10-20/a.webp"]})
        assert bob.get("/api/shared/inbox").json()["items"] == []        # file gone → card gone

    def test_deleting_an_account_removes_its_shares(self, env):
        app, _ = env
        owner = setup_owner(app)
        b_id = make_user(owner, "bob")
        a_id = make_user(owner, "alice")
        alice, bob = login(app, "alice"), login(app, "bob")
        upload(alice, "a.webp")
        self._share(alice, ["2026-10-20/a.webp"], [b_id])
        assert owner.delete(f"/api/people/{a_id}").status_code == 200
        assert bob.get("/api/shared/inbox").json()["items"] == []


# ── the folder layout ──────────────────────────────────────────────────
class TestFolderLayout:
    def test_owner_folder_is_a_link_to_the_original_outputs(self, env):
        app, tmp = env
        setup_owner(app)
        link = tmp / "galleries" / "boss"
        assert link.exists()
        assert link.is_symlink() or getattr(link, "is_junction", lambda: False)()
        assert link.resolve() == (tmp / "outputs").resolve()

    def test_nothing_is_moved_when_the_link_is_made(self, env):
        app, tmp = env
        (tmp / "outputs" / "2026-01-01").mkdir()
        (tmp / "outputs" / "2026-01-01" / "old.webp").write_bytes(PNG)
        setup_owner(app)
        assert (tmp / "outputs" / "2026-01-01" / "old.webp").is_file()
        assert (tmp / "galleries" / "boss" / "2026-01-01" / "old.webp").is_file()

    def test_unsafe_usernames_are_refused(self, env):
        app, _ = env
        owner = setup_owner(app)
        for bad in ["..", ".hidden", "a/b", "a\\b", "x.", "con", "NUL", "guest", "owner", "galleries",
                    "outputs", " ", "a", "bob smith", "../up"]:
            r = owner.post("/api/people", json={"username": bad, "password": USER_PW})
            assert r.status_code == 400, (bad, r.status_code)

    def test_deleted_users_pictures_are_kept_and_the_name_can_be_reused_cleanly(self, env):
        app, tmp = env
        owner = setup_owner(app)
        uid = make_user(owner, "alice")
        alice = login(app, "alice")
        upload(alice, "a.webp")
        r = owner.delete(f"/api/people/{uid}")
        assert r.status_code == 200 and r.json()["kept_as"].startswith("_deleted-alice-")
        assert (tmp / "galleries" / r.json()["kept_as"] / "2026-10-20" / "a.webp").is_file()
        make_user(owner, "alice")
        alice2 = login(app, "alice")
        assert listed(alice2) == []

    def test_the_owner_cannot_be_deleted_or_disabled(self, env):
        app, _ = env
        owner = setup_owner(app)
        assert owner.delete("/api/people/owner").status_code == 400
        assert owner.put("/api/people/owner", json={"disabled": True}).status_code == 400


# ── queue order (drag and drop / type a number) ────────────────────────
class TestQueueOrder:
    def _queue(self, owner, n):
        owner.post("/api/video/queue/pause", json={})          # nothing may start rendering
        ids = []
        for i in range(n):
            r = owner.post("/api/quickgen", json={"positive": f"prompt {i}"})
            assert r.status_code == 200, r.text
            ids.append(r.json()["job_id"])
        return ids

    def _order(self, c):
        return [j["id"] for j in c.get("/api/video/queue").json()["jobs"] if j["status"] == "queued"]

    def test_typing_1_puts_it_first_in_line(self, env):
        app, _ = env
        owner = setup_owner(app)
        a, b, c, d = self._queue(owner, 4)
        assert self._order(owner) == [a, b, c, d]
        assert owner.post("/api/video/queue/reorder", json={"job_id": d, "position": 1}).status_code == 200
        assert self._order(owner) == [d, a, b, c]

    def test_a_middle_number_and_a_too_big_number(self, env):
        app, _ = env
        owner = setup_owner(app)
        a, b, c, d = self._queue(owner, 4)
        owner.post("/api/video/queue/reorder", json={"job_id": a, "position": 3})
        assert self._order(owner) == [b, c, a, d]
        owner.post("/api/video/queue/reorder", json={"job_id": b, "position": 99})
        assert self._order(owner) == [c, a, d, b]
        owner.post("/api/video/queue/reorder", json={"job_id": b, "position": 0})        # 0 / negative = first
        assert self._order(owner) == [b, c, a, d]

    def test_drag_and_drop_still_works_by_before_id(self, env):
        app, _ = env
        owner = setup_owner(app)
        a, b, c = self._queue(owner, 3)
        owner.post("/api/video/queue/reorder", json={"job_id": c, "before_id": b})
        assert self._order(owner) == [a, c, b]
        owner.post("/api/video/queue/reorder", json={"job_id": a, "before_id": None})
        assert self._order(owner) == [c, b, a]

    def test_bad_input_is_refused_not_crashed(self, env):
        app, _ = env
        owner = setup_owner(app)
        a, = self._queue(owner, 1)
        assert owner.post("/api/video/queue/reorder", json={"job_id": a, "position": "abc"}).status_code == 400
        assert owner.post("/api/video/queue/reorder", json={"job_id": "nope", "position": 1}).status_code == 404

    def test_normal_users_cannot_touch_other_peoples_jobs_and_do_not_see_them(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        a, b = self._queue(owner, 2)
        alice = login(app, "alice")
        assert alice.post("/api/video/queue/reorder", json={"job_id": a, "position": 1}).status_code == 404
        assert self._order(owner) == [a, b]
        assert alice.get("/api/video/queue").json()["jobs"] == []
        assert alice.get("/api/video/queue").json()["meta"]["others_waiting"] == 2

    def test_owner_jobs_go_to_the_top_but_stay_in_order_among_themselves(self, env, monkeypatch):
        app, _ = env
        from prompt_factory.vram import engine_mode
        monkeypatch.setattr(engine_mode, "service_mode", lambda: "resident")
        owner = setup_owner(app)
        make_user(owner, "alice")
        o1, = self._queue(owner, 1)
        alice = login(app, "alice")
        u1 = alice.post("/api/quickgen", json={"positive": "alice one"}).json()["job_id"]
        u2 = alice.post("/api/quickgen", json={"positive": "alice two"}).json()["job_id"]
        o2 = owner.post("/api/quickgen", json={"positive": "owner two"}).json()["job_id"]
        assert self._order(owner) == [o1, o2, u1, u2]          # owner two jumps the users, not owner one
        assert self._order(alice) == [u1, u2]

    def test_a_users_number_stays_inside_their_own_block_below_the_owner(self, env, monkeypatch):
        app, _ = env
        from prompt_factory.vram import engine_mode
        monkeypatch.setattr(engine_mode, "service_mode", lambda: "resident")
        owner = setup_owner(app)
        make_user(owner, "alice")
        o1, = self._queue(owner, 1)
        alice = login(app, "alice")
        u1 = alice.post("/api/quickgen", json={"positive": "alice one"}).json()["job_id"]
        u2 = alice.post("/api/quickgen", json={"positive": "alice two"}).json()["job_id"]
        u3 = alice.post("/api/quickgen", json={"positive": "alice three"}).json()["job_id"]
        assert alice.post("/api/video/queue/reorder", json={"job_id": u3, "position": 1}).status_code == 200
        assert self._order(alice) == [u3, u1, u2]
        assert self._order(owner) == [o1, u3, u1, u2]          # never above the owner's job
        alice.post("/api/video/queue/reorder", json={"job_id": u3, "position": 99})
        assert self._order(owner) == [o1, u1, u2, u3]
        alice.post("/api/video/queue/reorder", json={"job_id": u2, "before_id": o1})   # tries to jump the owner
        assert self._order(owner)[0] == o1

    def test_the_owner_can_still_move_a_users_job(self, env, monkeypatch):
        app, _ = env
        from prompt_factory.vram import engine_mode
        monkeypatch.setattr(engine_mode, "service_mode", lambda: "resident")
        owner = setup_owner(app)
        make_user(owner, "alice")
        alice = login(app, "alice")
        owner.post("/api/video/queue/pause", json={})          # nothing may start rendering
        u1 = alice.post("/api/quickgen", json={"positive": "alice one"}).json()["job_id"]
        o1 = owner.post("/api/quickgen", json={"positive": "owner one"}).json()["job_id"]
        assert self._order(owner) == [o1, u1]
        assert owner.post("/api/video/queue/reorder", json={"job_id": u1, "position": 1}).status_code == 200
        assert self._order(owner) == [u1, o1]


# ── the "Queue complete" timer is per person ──────────────────────────
class TestOwnTimer:
    def test_a_user_can_read_and_clear_their_own_timer(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        alice = login(app, "alice")
        r = alice.get("/api/session/stats")
        assert r.status_code == 200
        assert r.json()["count"] == 0 and r.json()["elapsed"] is None
        assert alice.post("/api/session/stats/ack").status_code == 200

    def test_clearing_the_owners_timer_does_not_touch_a_users(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        alice = login(app, "alice")
        before = alice.get("/api/session/stats").json()["seq"]
        assert owner.post("/api/session/stats/ack").status_code == 200
        assert alice.get("/api/session/stats").json()["seq"] == before


# ── Quick Conjure for people ───────────────────────────────────────────
class TestQuickConjureForUsers:
    def test_character_name_suggestions_are_each_persons_own(self, env):
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        make_user(owner, "bob")
        alice, bob = login(app, "alice"), login(app, "bob")
        r = alice.post("/api/gallery/upload", files=[("files", ("m.webp", io.BytesIO(PNG), "image/webp"))],
                       data={"character": "Mia", "day": "2026-10-20"})
        assert r.status_code == 200
        assert alice.get("/api/character/folders").json()["names"] == ["Mia"]
        assert bob.get("/api/character/folders").json()["names"] == []
        assert "Mia" not in owner.get("/api/character/folders").json()["names"]

    def test_a_blank_character_name_never_becomes_the_owners_character(self, env, monkeypatch):
        import json as _json
        import os
        from pathlib import Path
        from prompt_factory.vram import engine_mode
        monkeypatch.setattr(engine_mode, "service_mode", lambda: "resident")
        app, _ = env
        owner = setup_owner(app)
        uid = make_user(owner, "alice")
        owner.post("/api/video/queue/pause", json={})
        alice = login(app, "alice")
        r = alice.post("/api/quickgen", json={"positive": "a cat"})            # no character_name at all
        assert r.status_code == 200, r.text
        from prompt_factory.queue.store import read_rows
        rows = read_rows(os.environ["FORGE_QUEUE_FILE"])   # the queue is a database now
        mine = [j for j in rows if j.get("owner") == uid]
        assert len(mine) == 1
        assert mine[0]["params"]["body"]["character_name"] == ""               # "no folder", not the owner's name

    def test_a_user_cannot_hold_the_queue_pick_a_box_or_exceed_the_cap(self, env, monkeypatch):
        from prompt_factory.vram import engine_mode
        monkeypatch.setattr(engine_mode, "service_mode", lambda: "resident")
        app, _ = env
        owner = setup_owner(app)
        make_user(owner, "alice")
        owner.put("/api/people/settings", json={"max_queued_per_user": 2})
        owner.post("/api/video/queue/pause", json={})
        alice = login(app, "alice")
        assert alice.post("/api/quickgen", json={"positive": "one", "hold": True, "instance": "somewhere"}).status_code == 200
        assert alice.post("/api/quickgen", json={"positive": "two"}).status_code == 200
        r = alice.post("/api/quickgen", json={"positive": "three"})
        assert r.status_code == 429
        state = owner.get("/api/video/queue/state").json()
        assert state["paused"] is True                                          # owner's pause untouched
