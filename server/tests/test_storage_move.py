"""Moving where Forge keeps pictures, models and so on.

Everything runs in temp folders with fake ComfyUI / queue hooks: no test may
touch the real folders, the real queue or the real ComfyUI service.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest
import yaml

from prompt_factory import storage as S


# ── helpers ────────────────────────────────────────────────────────────
class FakeHooks(S.Hooks):
    def __init__(self, busy=None):
        self.calls: list[str] = []
        self._busy = busy
        self.on_begin = None

    def busy(self, key):
        return self._busy

    def begin(self):
        self.calls.append("begin")
        if self.on_begin:
            self.on_begin()

    def end(self):
        self.calls.append("end")

    def engine_stop(self):
        self.calls.append("engine_stop")

    def engine_start(self):
        self.calls.append("engine_start")

    def after_switch(self, cfg, key):
        self.calls.append("after_switch:" + key)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "STATE_PATH", tmp_path / "data" / "storage_job.json")
    monkeypatch.setattr(S, "same_volume", lambda a, b: False)       # force the copy path
    S.MAINTENANCE.clear()
    outputs = tmp_path / "outputs"
    (outputs / "2026-10-20" / "json").mkdir(parents=True)
    for i in range(4):
        (outputs / "2026-10-20" / f"p{i}.webp").write_bytes(os.urandom(2000 + i))
        (outputs / "2026-10-20" / "json" / f"p{i}.json").write_text(json.dumps({"seed": i}), encoding="utf-8")
    (outputs / "empty_dir").mkdir()
    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    (models / "checkpoints" / "m.safetensors").write_bytes(os.urandom(5000))
    extra = tmp_path / "extra_model_paths.yaml"
    extra.write_text("# generated\npromptfactory:\n    base_path: %s/\n    checkpoints: checkpoints/\n" % models.as_posix(),
                     encoding="utf-8")
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(yaml.safe_dump({"paths": {
        "outputs": outputs.as_posix(), "models_root": models.as_posix(), "comfy_models": models.as_posix(),
        "model_roots": [models.as_posix()], "llm_dir": (models / "llm").as_posix(),
        "recycle": (tmp_path / "recycle").as_posix(), "galleries": (tmp_path / "galleries").as_posix(),
        "extra_model_paths": extra.as_posix()}}), encoding="utf-8")
    return tmp_path, cfgfile


def cfg_of(cfgfile):
    from prompt_factory.config import load_config
    return load_config(cfgfile)


def wait(m, seconds=30):
    end = time.time() + seconds
    while m.active and time.time() < end:
        time.sleep(0.05)
    assert not m.active, "the move did not finish: %s" % m.state
    if m.thread is not None:
        m.thread.join(10)                                    # the worker's last save must be done
        assert not m.thread.is_alive()


def tree(p: Path):
    return {str(f.relative_to(p)): f.stat().st_size for f in p.rglob("*") if f.is_file()}


# ── a normal move ──────────────────────────────────────────────────────
class TestMovePictures:
    def test_copy_verify_switch_and_delete_old(self, env):
        tmp, cfgfile = env
        before = tree(tmp / "outputs")
        recycle = tmp / "recycle"
        recycle.mkdir()
        old_pic = str(tmp / "outputs" / "2026-10-20" / "p0.webp")
        (recycle / "index.json").write_text(json.dumps([{"id": "x", "original_path": old_pic.replace("/", "\\"),
                                                         "sidecar_original": old_pic}]), encoding="utf-8")
        dest = tmp / "elsewhere" / "pics"
        h = FakeHooks()
        m = S.Mover(h)
        m.start(cfg_of(cfgfile), "outputs", str(dest), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        assert tree(dest) == before                                          # every file arrived, same sizes
        assert (dest / "empty_dir").is_dir()
        newcfg = yaml.safe_load(cfgfile.read_text(encoding="utf-8"))
        assert newcfg["paths"]["outputs"] == dest.as_posix()
        assert (tmp / "outputs").exists() and S._is_link(tmp / "outputs")   # a link at the old place
        assert (tmp / "outputs").resolve() == dest.resolve()
        assert not list(tmp.glob("outputs.moved-*"))                         # old copy deleted
        assert h.calls == ["begin", "after_switch:outputs", "end"]
        idx = json.loads((recycle / "index.json").read_text(encoding="utf-8"))
        assert idx[0]["original_path"].lower().replace("\\", "/").startswith(dest.as_posix().lower())
        assert not S.MAINTENANCE.is_set()
        assert list(tmp.glob("config.yaml.bak-storage-*"))                  # config backup kept

    def test_keep_old_copy_and_no_link(self, env):
        tmp, cfgfile = env
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=False, leave_link=False)
        wait(m)
        assert m.state["phase"] == "done"
        aside = list(tmp.glob("outputs.moved-*"))
        assert len(aside) == 1 and (aside[0] / "2026-10-20" / "p0.webp").is_file()
        assert not (tmp / "outputs").exists()

    def test_progress_numbers_make_sense(self, env):
        tmp, cfgfile = env
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        wait(m)
        st = m.status(owner=True)
        assert st["percent"] == 100.0 and st["bytes_done"] == st["bytes_total"] > 0
        assert st["files_done"] == st["files_total"] == 8

    def test_links_inside_are_never_followed(self, env):
        tmp, _ = env
        gal = tmp / "galleries"
        (gal / "alice").mkdir(parents=True)
        (gal / "alice" / "a.webp").write_bytes(b"x" * 100)
        kind = S.make_link(gal / "boss", tmp / "outputs")                   # the owner's link to ALL pictures
        assert kind in ("symlink", "junction")
        dirs, files, links = S.walk_tree(gal)
        assert [f[0] for f in files] == [os.path.join("alice", "a.webp")]
        assert links == ["boss"]


# ── things that go wrong must change nothing ───────────────────────────
class TestSafety:
    def test_cancel_leaves_the_old_place_and_config_alone(self, env):
        tmp, cfgfile = env
        before_cfg = cfgfile.read_text(encoding="utf-8")
        h = FakeHooks()
        m = S.Mover(h)
        h.on_begin = m.cancel_flag.set
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "cancelled"
        assert cfgfile.read_text(encoding="utf-8") == before_cfg
        assert (tmp / "outputs" / "2026-10-20" / "p0.webp").is_file() and not S._is_link(tmp / "outputs")
        assert h.calls[-1] == "end" and not S.MAINTENANCE.is_set()

    def test_a_failed_check_changes_nothing(self, env, monkeypatch):
        tmp, cfgfile = env
        before_cfg = cfgfile.read_text(encoding="utf-8")
        monkeypatch.setattr(S.Mover, "_verify", lambda self, a, b: (_ for _ in ()).throw(S.MoveError("mismatch")))
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "error" and "mismatch" in m.state["error"]
        assert cfgfile.read_text(encoding="utf-8") == before_cfg
        assert (tmp / "outputs" / "2026-10-20" / "p3.webp").is_file()
        assert "nothing was deleted" in m.state["message"].lower()

    def test_a_copy_that_does_not_match_is_caught_by_the_real_check(self, env, monkeypatch):
        tmp, cfgfile = env
        real = S.Mover._copy

        def damaged(self, src, dst, resume):
            real(self, src, dst, resume)
            victim = next(dst.rglob("p1.webp"))
            victim.write_bytes(b"short")                                     # corrupt one file after copying

        monkeypatch.setattr(S.Mover, "_copy", damaged)
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "error" and "does not match" in m.state["error"]
        assert (tmp / "outputs" / "2026-10-20" / "p1.webp").stat().st_size == 2001   # original untouched

    def test_instant_same_drive_move_is_put_back_if_the_switch_fails(self, env, monkeypatch):
        tmp, cfgfile = env
        monkeypatch.setattr(S, "same_volume", lambda a, b: True)
        monkeypatch.setattr(S, "apply_path", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("config is read-only")))
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=False, leave_link=False)
        wait(m)
        assert m.state["phase"] == "error"
        assert (tmp / "outputs" / "2026-10-20" / "p0.webp").is_file()        # back where it was
        assert not (tmp / "new" / "2026-10-20").exists()

    def test_instant_same_drive_move(self, env, monkeypatch):
        tmp, cfgfile = env
        monkeypatch.setattr(S, "same_volume", lambda a, b: True)
        before = tree(tmp / "outputs")
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done" and tree(tmp / "new") == before
        assert S._is_link(tmp / "outputs") and (tmp / "outputs").resolve() == (tmp / "new").resolve()

    def test_a_second_move_is_refused_while_one_runs(self, env):
        tmp, cfgfile = env
        gate = threading.Event()
        h = FakeHooks()
        h.on_begin = lambda: gate.wait(10)
        m = S.Mover(h)
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=False, leave_link=False)
        with pytest.raises(S.MoveError, match="already running"):
            m.start(cfg_of(cfgfile), "recycle", str(tmp / "new2"), delete_old=False, leave_link=False)
        assert S.MAINTENANCE.is_set()
        gate.set()
        wait(m)
        assert not S.MAINTENANCE.is_set()

    def test_interrupted_state_is_reported_after_a_crash(self, env):
        tmp, _ = env
        S.STATE_PATH.parent.mkdir(exist_ok=True)
        S.STATE_PATH.write_text(json.dumps({"active": True, "phase": "copying", "src": "a", "dst": "b"}), encoding="utf-8")
        m = S.Mover(FakeHooks())
        assert m.state["phase"] == "interrupted" and not m.active
        assert m.status(owner=True)["show"] and m.status(owner=True)["failed"]

    def test_a_different_file_that_appears_at_copy_time_is_never_overwritten(self, env):
        """Even if one shows up after the checks, the copy refuses to overwrite it."""
        tmp, cfgfile = env
        dst = tmp / "new"
        (dst / "2026-10-20").mkdir(parents=True)
        (dst / "2026-10-20" / "p1.webp").write_bytes(b"someone else's file")
        m = S.Mover(FakeHooks())
        with pytest.raises(S.MoveError, match="NOT overwritten"):
            m._copy(tmp / "outputs", dst, False)
        assert (dst / "2026-10-20" / "p1.webp").read_bytes() == b"someone else's file"

    def test_resume_accepts_a_half_filled_destination_only_for_the_same_move(self, env):
        tmp, cfgfile = env
        cfg = cfg_of(cfgfile)
        dest = tmp / "new"
        dest.mkdir()
        (dest / "left-over.txt").write_text("x")
        m = S.Mover(FakeHooks())
        m.start(cfg, "outputs", str(dest), delete_old=False, leave_link=False)   # extra files there are fine
        wait(m)
        assert m.state["phase"] == "done"
        assert (dest / "left-over.txt").read_text() == "x"                        # what was there is kept
        assert (dest / "2026-10-20" / "p0.webp").is_file()                        # and yours was added

    def test_resume_skips_files_already_copied(self, env):
        tmp, cfgfile = env
        dest = tmp / "new"
        (dest / "2026-10-20" / "json").mkdir(parents=True)
        src_pic = tmp / "outputs" / "2026-10-20" / "p0.webp"
        import shutil
        shutil.copy2(src_pic, dest / "2026-10-20" / "p0.webp")
        m = S.Mover(FakeHooks())
        m.state.update(phase="interrupted", src=str(tmp / "outputs"), dst=str(dest))
        opened: list[str] = []
        real_open = open

        def spy(path, *a, **k):
            if str(path).endswith("p0.webp") and "rb" in (a[0] if a else k.get("mode", "")):
                opened.append(str(path))
            return real_open(path, *a, **k)

        import builtins
        builtins.open = spy
        try:
            m.start(cfg_of(cfgfile), "outputs", str(dest), delete_old=False, leave_link=False)
            wait(m)
        finally:
            builtins.open = real_open
        assert m.state["phase"] == "done" and not opened                      # p0 was not read again


    def test_a_late_save_can_never_land_in_another_data_folder(self, env, monkeypatch):
        """A worker thread that finishes after the test (or Forge) changed STATE_PATH must still
        write to the file its Mover was made with. This once put a fake 'error' into the real data folder."""
        tmp, cfgfile = env
        m = S.Mover(FakeHooks())
        decoy = tmp / "decoy" / "storage_job.json"
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        monkeypatch.setattr(S, "STATE_PATH", decoy)                 # changed while the worker runs
        wait(m)
        assert not decoy.exists() and not decoy.parent.exists()
        assert m.state_path == tmp / "data" / "storage_job.json" and m.state_path.is_file()


    def test_thousands_of_tiny_files_still_move_the_bar_and_give_a_sane_time_left(self, env):
        """Bytes barely change while 15,000 small files go across; the bar and the clock must not stall
        (the first version showed '139 hours left' for a pictures move)."""
        tmp, _ = env
        m = S.Mover(FakeHooks())
        m.state.update(phase="copying", bytes_total=8_000_000_000, files_total=30000,
                       bytes_done=1_000_000_000, files_done=15000)
        m._recompute()
        assert 35 < m.state["percent"] < 60, m.state["percent"]
        window = [(time.time() - 10, 0, 0)]
        m._progress(1_000_000_000, 15000, window, force=True)
        eta = m.state["eta_s"]
        assert eta is not None and 0 < eta < 3600, eta
        assert S._work(0, 0) == 0 and S._work(1e8, 0) == 1.0 and S._work(0, 100) == pytest.approx(1.5)


    def test_if_windows_refuses_to_rename_the_old_folder_its_verified_files_are_deleted_instead(self, env, monkeypatch):
        """Seen on the real machine: rename of the old outputs folder gave 'Access is denied' because
        something had it open. The old copy was left behind. It is now removed file by file."""
        tmp, cfgfile = env
        old = tmp / "outputs"
        real_rename = os.rename

        def refuse(a, b, *args, **kw):
            if os.path.normcase(str(a)) == os.path.normcase(str(old)):
                raise PermissionError(5, "Access is denied")
            return real_rename(a, b, *args, **kw)

        monkeypatch.setattr(S.os, "rename", refuse)
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        assert (tmp / "new" / "2026-10-20" / "p0.webp").is_file()                   # the new copy is whole
        assert S._is_link(old) and old.resolve() == (tmp / "new").resolve()          # old path now a link, old files gone
        assert any("deleted one by one" in n for n in m.state["notes"]), m.state["notes"]

    def test_if_the_old_folder_is_in_use_and_you_chose_to_keep_it_it_is_left_alone(self, env, monkeypatch):
        tmp, cfgfile = env
        old = tmp / "outputs"
        real_rename = os.rename
        monkeypatch.setattr(S.os, "rename", lambda a, b, *x, **k: (_ for _ in ()).throw(PermissionError(5, "denied"))
                            if os.path.normcase(str(a)) == os.path.normcase(str(old)) else real_rename(a, b, *x, **k))
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "new"), delete_old=False, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done"
        assert (old / "2026-10-20" / "p0.webp").is_file() and not S._is_link(old)     # nothing deleted
        assert any("safe to delete by hand" in n for n in m.state["notes"])


class TestOwnerLinkAfterAMove:
    def _cfg(self, tmp, outputs):
        return {"paths": {"outputs": str(outputs)}, "_root": str(tmp)}

    def test_a_real_folder_on_another_drive_is_linked_but_a_temp_folder_is_refused(self, tmp_path, monkeypatch):
        from prompt_factory import scope, users
        monkeypatch.setattr(users, "_load", lambda: {"users": [{"role": "owner", "username": "boss", "folder": "boss"}]})
        new_out = tmp_path / "moved" / "pics"
        new_out.mkdir(parents=True)
        cfg = self._cfg(tmp_path, new_out)
        assert scope.ensure_owner_link(cfg) == "outside-project"                    # under the (real) temp folder: refused
        monkeypatch.setattr(scope, "_temp_root", lambda: tmp_path / "somewhere-else")  # now it looks like a real place
        assert scope.ensure_owner_link(cfg) in ("symlink", "junction")
        link = tmp_path / "galleries" / "boss"
        assert S._is_link(link) and link.resolve() == new_out.resolve()

    def test_a_stale_link_is_repointed_at_the_new_pictures_folder(self, tmp_path, monkeypatch):
        from prompt_factory import scope, users
        monkeypatch.setattr(users, "_load", lambda: {"users": [{"role": "owner", "username": "boss", "folder": "boss"}]})
        monkeypatch.setattr(scope, "_temp_root", lambda: tmp_path / "somewhere-else")
        old_out, new_out = tmp_path / "old", tmp_path / "new"
        old_out.mkdir()
        new_out.mkdir()
        assert scope.ensure_owner_link(self._cfg(tmp_path, old_out)) in ("symlink", "junction")
        assert scope.ensure_owner_link(self._cfg(tmp_path, new_out)) == "fixed"
        assert (tmp_path / "galleries" / "boss").resolve() == new_out.resolve()
        assert old_out.is_dir()                                                      # only the LINK was replaced


class TestPreflight:
    def pf(self, env, dest, **kw):
        tmp, cfgfile = env
        return S.preflight(cfg_of(cfgfile), kw.pop("key", "outputs"), str(dest), **kw)

    def test_a_good_empty_folder_passes(self, env):
        tmp, _ = env
        r = self.pf(env, tmp / "fresh")
        assert r["ok"] and r["files"] == 8 and r["bytes"] > 0 and r["errors"] == []

    @pytest.mark.parametrize("make,expect", [
        (lambda t: t / "outputs", "already"),
        (lambda t: t / "outputs" / "inside", "only works on one drive"),      # allowed on one drive (see TestMoveIntoAFolderInsideItself)
        (lambda t: t, "inside the new one"),
    ])
    def test_same_nested_and_enclosing_folders_are_refused(self, env, make, expect):
        tmp, _ = env
        r = self.pf(env, make(tmp))
        assert not r["ok"] and any(expect in e for e in r["errors"]), r["errors"]

    def test_a_folder_that_already_has_other_files_is_fine(self, env):
        tmp, _ = env
        (tmp / "full").mkdir()
        (tmp / "full" / "x.txt").write_text("x")
        r = self.pf(env, tmp / "full")
        assert r["ok"] and r["merge"] and any("never overwrites" in w for w in r["warnings"]), r

    def test_but_a_file_that_would_be_overwritten_with_different_contents_blocks_it(self, env):
        tmp, _ = env
        (tmp / "full" / "2026-10-20").mkdir(parents=True)
        (tmp / "full" / "2026-10-20" / "p0.webp").write_bytes(b"different and longer than the original")
        r = self.pf(env, tmp / "full")
        assert not r["ok"] and any("DIFFERENT contents" in e and "p0.webp" in e for e in r["errors"]), r["errors"]

    def test_identical_files_already_there_are_skipped_not_conflicts(self, env):
        import shutil
        tmp, _ = env
        (tmp / "full" / "2026-10-20").mkdir(parents=True)
        shutil.copy2(tmp / "outputs" / "2026-10-20" / "p0.webp", tmp / "full" / "2026-10-20" / "p0.webp")
        r = self.pf(env, tmp / "full")
        assert r["ok"] and r["already_there"] == 1 and any("1 are already there" in w for w in r["warnings"]), r

    def test_merging_into_a_full_drive_checks_the_space_even_on_one_drive(self, env, monkeypatch):
        tmp, _ = env
        (tmp / "full").mkdir()
        (tmp / "full" / "x.txt").write_text("x")
        monkeypatch.setattr(S, "same_volume", lambda a, b: True)
        monkeypatch.setattr(S, "drive_info", lambda p: {"drive": "X:", "kind": "fixed", "free": 10, "total": 100})
        r = self.pf(env, tmp / "full")
        assert not r["ok"] and any("Not enough room" in e for e in r["errors"]), r["errors"]

    def test_a_file_a_drive_root_and_system_folders_are_refused(self, env):
        tmp, _ = env
        (tmp / "afile").write_text("x")
        assert not self.pf(env, tmp / "afile")["ok"]
        assert any("whole drive" in e for e in self.pf(env, Path(tmp.anchor))["errors"])
        if os.name == "nt":
            assert any("Windows needs" in e for e in self.pf(env, Path("C:/Windows/forge-test"))["errors"])

    def test_not_enough_room_is_refused(self, env, monkeypatch):
        tmp, _ = env
        monkeypatch.setattr(S, "drive_info", lambda p: {"drive": "X:", "kind": "fixed", "free": 10, "total": 100})
        assert any("Not enough room" in e for e in self.pf(env, tmp / "fresh")["errors"])

    def test_a_busy_engine_or_render_is_refused(self, env):
        tmp, cfgfile = env
        r = S.preflight(cfg_of(cfgfile), "outputs", str(tmp / "fresh"), hooks=FakeHooks(busy="A render is running."))
        assert not r["ok"] and "render is running" in r["errors"][0]

    def test_models_warns_about_comfyui_and_unknown_targets_are_refused(self, env):
        tmp, _ = env
        r = self.pf(env, tmp / "mnew", key="models")
        assert r["ok"] and r["needs_engine"] and any("ComfyUI" in w for w in r["warnings"])
        with pytest.raises(S.MoveError):
            self.pf(env, tmp / "x", key="windows")


class TestNoNestingAndClearErrors:
    def test_a_bare_drive_gives_one_clear_error_not_three(self, env):
        tmp, cfgfile = env
        r = S.preflight(cfg_of(cfgfile), "galleries", str(Path(tmp.anchor)))
        assert not r["ok"] and len(r["errors"]) == 1 and "whole drive" in r["errors"][0], r["errors"]

    def test_a_new_place_inside_another_managed_folder_is_refused(self, env):
        tmp, cfgfile = env
        r = S.preflight(cfg_of(cfgfile), "galleries", str(tmp / "outputs" / "People"))
        assert not r["ok"] and any("inside your pictures folder" in e for e in r["errors"]), r["errors"]

    def test_a_new_place_that_would_swallow_another_managed_folder_is_refused(self, env):
        tmp, cfgfile = env
        r = S.preflight(cfg_of(cfgfile), "recycle", str(tmp))          # tmp contains outputs, models, galleries ...
        assert not r["ok"] and any("would contain your" in e for e in r["errors"]), r["errors"]

    def test_the_real_layout_galleries_and_models_inside_the_pictures_folder(self, env):
        """The layout that happened on the real machine: pictures root D:/Forge, with Galleries and Models inside it."""
        tmp, cfgfile = env
        data = yaml.safe_load(cfgfile.read_text(encoding="utf-8"))
        pics = tmp / "Forge"
        (pics / "Galleries").mkdir(parents=True)
        (pics / "Models").mkdir()
        (pics / "2026-10-20").mkdir()
        (pics / "2026-10-20" / "a.webp").write_bytes(b"x")
        data["paths"].update(outputs=pics.as_posix(), galleries=(pics / "Galleries").as_posix(),
                             models_root=(pics / "Models").as_posix(), comfy_models=(pics / "Models").as_posix(),
                             model_roots=[(pics / "Models").as_posix()])
        cfgfile.write_text(yaml.safe_dump(data), encoding="utf-8")
        cfg = cfg_of(cfgfile)
        # moving the pictures would drag Galleries and Models along: refused, with the reason
        r = S.preflight(cfg, "outputs", str(tmp / "elsewhere"))
        assert not r["ok"] and sum("is inside the folder you are moving" in e for e in r["errors"]) == 2, r["errors"]
        # but moving Galleries OUT of the pictures folder (what the owner tried) is allowed
        assert S.preflight(cfg, "galleries", str(tmp / "galleires"))["ok"]
        assert S.preflight(cfg, "models", str(tmp / "Models2"))["ok"]


class TestMoveIntoAFolderInsideItself:
    """The owner's real wish: everything under one root, e.g. D:/Forge -> D:/Forge/Galleries/boss, with
    Models and Galleries staying where they are. Same drive only, by renaming, and fully reversible."""

    @pytest.fixture()
    def lay(self, env, monkeypatch):
        from prompt_factory import users
        tmp, cfgfile = env
        monkeypatch.setattr(S, "same_volume", lambda a, b: True)
        monkeypatch.setattr(users, "_load", lambda: {"users": [{"role": "owner", "username": "boss", "folder": "boss"}]})
        forge = tmp / "Forge"
        for d in ("2026-10-20", "2026-10-21"):
            (forge / d / "json").mkdir(parents=True)
            (forge / d / "x.webp").write_bytes(b"w" * 40)
        (forge / "Galleries" / "alice").mkdir(parents=True)
        (forge / "Galleries" / "alice" / "a.webp").write_bytes(b"a" * 30)
        (forge / "Models").mkdir()
        (forge / "Models" / "m.safetensors").write_bytes(b"m" * 50)
        S.make_link(forge / "Galleries" / "boss", forge)                      # the owner's old link
        data = yaml.safe_load(cfgfile.read_text(encoding="utf-8"))
        data["paths"].update(outputs=forge.as_posix(), galleries=(forge / "Galleries").as_posix(),
                             models_root=(forge / "Models").as_posix(), comfy_models=(forge / "Models").as_posix(),
                             model_roots=[(forge / "Models").as_posix()])
        cfgfile.write_text(yaml.safe_dump(data), encoding="utf-8")
        return tmp, cfgfile, forge

    def test_the_plan_moves_the_pictures_and_leaves_models_and_galleries(self, lay):
        tmp, cfgfile, forge = lay
        r = S.preflight(cfg_of(cfgfile), "outputs", str(forge / "Galleries" / "boss"))
        assert r["ok"], r["errors"]
        assert r["nested"] and sorted(r["move"]) == ["2026-10-20", "2026-10-21"]
        assert r["stays"] == ["Galleries", "Models"] and any("stay where they are" in w for w in r["warnings"])
        assert r["default_link"] is False

    def test_the_move_puts_pictures_in_the_owners_real_folder_and_touches_nothing_else(self, lay):
        tmp, cfgfile, forge = lay
        h = FakeHooks()
        m = S.Mover(h)
        dst = forge / "Galleries" / "boss"
        m.start(cfg_of(cfgfile), "outputs", str(dst), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        assert dst.is_dir() and not S._is_link(dst)                              # a real folder now, not the old link
        assert (dst / "2026-10-20" / "x.webp").is_file() and (dst / "2026-10-21" / "json").is_dir()
        assert not (forge / "2026-10-20").exists()
        assert (forge / "Models" / "m.safetensors").stat().st_size == 50         # untouched
        assert (forge / "Galleries" / "alice" / "a.webp").stat().st_size == 30   # other people untouched
        assert yaml.safe_load(cfgfile.read_text(encoding="utf-8"))["paths"]["outputs"] == dst.as_posix()
        assert not S._is_link(forge)                                             # no link left at the old path
        assert h.calls == ["begin", "after_switch:outputs", "end"]
        assert any("stay where they are" in n for n in m.state["notes"])

    def test_choosing_the_galleries_folder_itself_puts_the_pictures_in_the_owners_own_folder(self, lay):
        """The owner picks D:/Forge/Galleries; the pictures go to D:/Forge/Galleries/<owner>, not mixed with people."""
        tmp, cfgfile, forge = lay
        r = S.preflight(cfg_of(cfgfile), "outputs", str(forge / "Galleries"))
        assert r["ok"], r["errors"]
        assert r["redirected"] and Path(r["dst"]) == forge / "Galleries" / "boss"
        assert any("your own folder inside Galleries" in w for w in r["warnings"])
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", r["dst"], delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        assert (forge / "Galleries" / "boss" / "2026-10-20" / "x.webp").is_file()
        assert not (forge / "Galleries" / "2026-10-20").exists()                 # never mixed in with alice's level

    def test_into_a_plain_subfolder_leaves_the_other_managed_folders_alone(self, lay):
        tmp, cfgfile, forge = lay
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(forge / "Pictures"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        assert (forge / "Pictures" / "2026-10-20" / "x.webp").is_file()
        assert (forge / "Models" / "m.safetensors").is_file() and (forge / "Galleries" / "alice" / "a.webp").is_file()

    def test_a_failure_after_the_move_puts_everything_back_including_the_old_link(self, lay, monkeypatch):
        tmp, cfgfile, forge = lay
        before_cfg = cfgfile.read_text(encoding="utf-8")
        monkeypatch.setattr(S, "apply_path", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("config is read-only")))
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(forge / "Galleries" / "boss"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "error"
        assert (forge / "2026-10-20" / "x.webp").is_file() and (forge / "2026-10-21" / "x.webp").is_file()
        assert S._is_link(forge / "Galleries" / "boss") and (forge / "Galleries" / "boss").resolve() == forge.resolve()
        assert cfgfile.read_text(encoding="utf-8") == before_cfg

    def test_a_failure_half_way_through_moves_the_first_entries_back(self, lay, monkeypatch):
        tmp, cfgfile, forge = lay
        real = os.replace
        seen = {"n": 0}

        def flaky(a, b, *x, **k):
            if os.path.normcase(str(a)).startswith(os.path.normcase(str(forge))) and "boss" in str(b) and "20" in os.path.basename(str(a)):
                seen["n"] += 1
                if seen["n"] == 2:
                    raise PermissionError(5, "Access is denied")
            return real(a, b, *x, **k)

        monkeypatch.setattr(S.os, "replace", flaky)
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(forge / "Galleries" / "boss"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "error" and seen["n"] == 2
        assert (forge / "2026-10-20" / "x.webp").is_file() and (forge / "2026-10-21" / "x.webp").is_file()
        assert S._is_link(forge / "Galleries" / "boss")

    def test_cancel_before_anything_moves_restores_the_link(self, lay):
        tmp, cfgfile, forge = lay
        h = FakeHooks()
        m = S.Mover(h)
        h.on_begin = m.cancel_flag.set
        m.start(cfg_of(cfgfile), "outputs", str(forge / "Galleries" / "boss"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "cancelled"
        assert (forge / "2026-10-20" / "x.webp").is_file() and S._is_link(forge / "Galleries" / "boss")

    def test_it_is_refused_across_drives_into_other_managed_folders_and_over_existing_files(self, lay, monkeypatch):
        tmp, cfgfile, forge = lay
        cfg = cfg_of(cfgfile)
        monkeypatch.setattr(S, "same_volume", lambda a, b: False)
        r = S.preflight(cfg, "outputs", str(forge / "Galleries" / "boss"))
        assert not r["ok"] and any("only works on one drive" in e for e in r["errors"]), r["errors"]
        monkeypatch.setattr(S, "same_volume", lambda a, b: True)
        r = S.preflight(cfg, "outputs", str(forge / "Models" / "pics"))
        assert not r["ok"] and any("inside your models folder" in e for e in r["errors"]), r["errors"]
        (forge / "Pictures").mkdir()
        (forge / "Pictures" / "old.txt").write_text("x")
        r = S.preflight(cfg, "outputs", str(forge / "Pictures" / "new"))
        assert not r["ok"] and any("already has files" in e for e in r["errors"]), r["errors"]

    def test_recycle_entries_of_other_people_are_not_rewritten(self, lay):
        tmp, cfgfile, forge = lay
        rec = tmp / "recycle"
        (rec / "users" / "ua1").mkdir(parents=True)
        mine = str(forge / "2026-10-20" / "x.webp")
        theirs = str(forge / "Galleries" / "alice" / "a.webp")
        (rec / "index.json").write_text(json.dumps([{"id": "1", "original_path": mine}]), encoding="utf-8")
        (rec / "users" / "ua1" / "index.json").write_text(json.dumps([{"id": "2", "original_path": theirs}]), encoding="utf-8")
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(forge / "Galleries" / "boss"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        mine_after = json.loads((rec / "index.json").read_text(encoding="utf-8"))[0]["original_path"]
        theirs_after = json.loads((rec / "users" / "ua1" / "index.json").read_text(encoding="utf-8"))[0]["original_path"]
        assert mine_after.replace("\\", "/").lower().startswith((forge / "Galleries" / "boss").as_posix().lower())
        assert theirs_after == theirs


class TestModels:
    def test_engine_is_stopped_then_started_and_all_model_paths_follow(self, env):
        tmp, cfgfile = env
        h = FakeHooks()
        m = S.Mover(h)
        dest = tmp / "usb" / "models"
        m.start(cfg_of(cfgfile), "models", str(dest), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "done", m.state
        assert h.calls == ["begin", "engine_stop", "after_switch:models", "engine_start", "end"]
        c = yaml.safe_load(cfgfile.read_text(encoding="utf-8"))["paths"]
        for k in ("models_root", "comfy_models"):
            assert c[k] == dest.as_posix()
        assert c["model_roots"] == [dest.as_posix()]
        assert c["llm_dir"] == (dest / "llm").as_posix()
        extra = (tmp / "extra_model_paths.yaml").read_text(encoding="utf-8")
        assert dest.as_posix() in extra and "checkpoints: checkpoints/" in extra and "# generated" in extra
        assert list(tmp.glob("extra_model_paths.yaml.bak-storage-*"))
        assert (dest / "checkpoints" / "m.safetensors").stat().st_size == 5000

    def test_the_engine_is_started_again_even_if_the_move_fails(self, env, monkeypatch):
        tmp, cfgfile = env
        monkeypatch.setattr(S.Mover, "_verify", lambda self, a, b: (_ for _ in ()).throw(S.MoveError("nope")))
        h = FakeHooks()
        m = S.Mover(h)
        m.start(cfg_of(cfgfile), "models", str(tmp / "mnew"), delete_old=True, leave_link=True)
        wait(m)
        assert m.state["phase"] == "error"
        assert h.calls[:2] == ["begin", "engine_stop"] and "engine_start" in h.calls and h.calls[-1] == "end"


class TestOtherTargets:
    def test_recycle_and_galleries_update_their_config_keys(self, env):
        tmp, cfgfile = env
        (tmp / "recycle").mkdir(exist_ok=True)
        (tmp / "recycle" / "x.txt").write_text("x")
        (tmp / "galleries").mkdir(exist_ok=True)
        (tmp / "galleries" / "alice").mkdir()
        (tmp / "galleries" / "alice" / "a.webp").write_bytes(b"w" * 50)
        for key, dest in (("recycle", tmp / "rnew"), ("galleries", tmp / "gnew")):
            m = S.Mover(FakeHooks())
            m.start(cfg_of(cfgfile), key, str(dest), delete_old=True, leave_link=False)
            wait(m)
            assert m.state["phase"] == "done", m.state
            assert yaml.safe_load(cfgfile.read_text(encoding="utf-8"))["paths"][key] == dest.as_posix()
        assert (tmp / "gnew" / "alice" / "a.webp").is_file() and (tmp / "rnew" / "x.txt").is_file()


# ── what each person is allowed to see of a move ───────────────────────
class TestStatusVisibility:
    def test_non_owners_never_see_paths_or_file_names(self, env):
        tmp, cfgfile = env
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "secret-place"), delete_old=True, leave_link=True)
        wait(m)
        others_view = json.dumps(m.status(owner=False))
        assert "secret-place" not in others_view and "p0.webp" not in others_view
        assert "src" not in m.status(owner=False) and m.status(owner=True)["dst"]

    def test_done_window_fades_for_everyone_else_and_waits_for_the_owner(self, env):
        tmp, cfgfile = env
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "n"), delete_old=True, leave_link=True)
        wait(m)
        assert m.status(owner=False)["show"] and m.status(owner=True)["show"]
        m.state["finished"] = time.time() - (S.DONE_SHOW_SECONDS + 5)
        assert not m.status(owner=False)["show"] and m.status(owner=True)["show"]
        m.dismiss()
        assert not m.status(owner=True)["show"]

    def test_an_error_is_shown_to_the_owner_only(self, env, monkeypatch):
        tmp, cfgfile = env
        monkeypatch.setattr(S.Mover, "_verify", lambda self, a, b: (_ for _ in ()).throw(S.MoveError("bad")))
        m = S.Mover(FakeHooks())
        m.start(cfg_of(cfgfile), "outputs", str(tmp / "n"), delete_old=True, leave_link=True)
        wait(m)
        assert m.status(owner=True)["show"] and not m.status(owner=False)["show"]


# ── the browser dialog ─────────────────────────────────────────────────
class TestBrowse:
    def test_lists_folders_only_and_a_parent(self, tmp_path):
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        (tmp_path / "file.txt").write_text("x")
        r = S.browse(str(tmp_path))
        assert [f["name"] for f in r["folders"]] == ["a", "b"] and r["parent"] == str(tmp_path.parent)

    def test_blank_path_lists_drives(self):
        r = S.browse("")
        assert r["path"] == "" and r["drives"] and all("path" in d for d in r["drives"])

    def test_make_folder_rules(self, tmp_path):
        assert Path(S.make_folder(str(tmp_path), "New Pics")).is_dir()
        for bad in ("", "..", "a/b", "a\\b", "x.", "CON:", "a*b"):
            with pytest.raises(S.MoveError):
                S.make_folder(str(tmp_path), bad)
        with pytest.raises(S.MoveError):
            S.make_folder(str(tmp_path / "missing"), "x")
