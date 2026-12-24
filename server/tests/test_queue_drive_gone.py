"""A drive that drops off USB must not eat the queue.

The regression (2026-12-20): D: (a disk in a USB box) went away, and every
waiting job failed in about 7 seconds with "cannot find the path 'D:\\'". Now the
line waits for the drive, and the job that was running goes back in the line."""
from __future__ import annotations

import sys
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import auth, events, shares, users   # noqa: E402
from prompt_factory.queue import drives, runner          # noqa: E402
from prompt_factory.web.app import create_app            # noqa: E402


# ── the small parts ──────────────────────────────────────────────────

def test_letters_are_read_from_the_render_paths_only():
    cfg = {"paths": {"outputs": "D:/Images/out", "galleries": "d:\\Images",
                     "models_root": "E:/Models", "comfy_models": "", "recycle": "Z:/bin",
                     "comfy_url": "http://127.0.0.1:7823"}}
    assert drives.letters(cfg) == ["D", "E"]
    assert drives.letters({"paths": {"outputs": "/home/me/out", "galleries": "\\\\pc\\share\\x"}}) == []
    assert drives.letters({}) == []


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters are a Windows thing")
def test_windows_tells_which_letters_exist():
    import ctypes

    mask = ctypes.windll.kernel32.GetLogicalDrives()
    free = next(x for x in "QWYVUTBAONMLKJIH" if not mask & (1 << (ord(x) - 65)))
    assert drives.letter_there("C") and drives.letter_there("c")
    assert not drives.letter_there(free)


def test_a_drive_is_back_only_after_it_stayed_for_a_while(monkeypatch):
    here, clock, said = {"D": True}, [100.0], []
    monkeypatch.setattr(drives, "letter_there", lambda x: here[x])
    monkeypatch.setattr(drives.time, "monotonic", lambda: clock[0])
    w = drives.DriveWatch(said.append)
    assert w.missing(["D"]) == "" and said == []
    here["D"] = False
    assert w.missing(["D"]) == "D:" == w.missing(["D"])
    assert len(said) == 1 and "gone" in said[0]
    here["D"] = True
    clock[0] += 3
    assert w.missing(["D"]) == "D:"         # back for 3 s only
    here["D"] = False
    clock[0] += 3
    assert w.missing(["D"]) == "D:"         # and away again
    here["D"] = True
    clock[0] += drives.SETTLE_SECS + 1
    assert w.missing(["D"]) == ""
    assert len(said) == 2 and "back" in said[1]


def test_drive_faults_are_told_from_other_errors():
    gone = OSError(22, "A device which does not exist was specified")
    gone.winerror = 433
    wrapped = RuntimeError("picture not saved")
    wrapped.__cause__ = gone
    assert drives.is_drive_fault(gone) and drives.is_drive_fault(wrapped)
    assert not drives.is_drive_fault(FileNotFoundError(2, "no such LoRA"))
    assert not drives.is_drive_fault(RuntimeError("bad prompt"))
    assert not drives.is_drive_fault(None)


# ── the line itself ──────────────────────────────────────────────────

@pytest.fixture()
def line(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    monkeypatch.setattr(events, "_PATH", data / "events.jsonl")
    users._FAILS.clear()
    (data / "character.yaml").write_text("display_name: Test\n", encoding="utf-8")
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(
        "paths:\n"
        f"  outputs: {(tmp_path / 'outputs').as_posix()}\n"
        f"  recycle: {(tmp_path / 'recycle').as_posix()}\n"
        f"  galleries: {(tmp_path / 'galleries').as_posix()}\n"
        f"  character_file: {(data / 'character.yaml').as_posix()}\n"
        "  comfy_url: http://127.0.0.1:7823\n",
        encoding="utf-8")
    state = {"there": True, "runs": 0, "do": lambda: None}
    monkeypatch.setattr(drives, "letters", lambda _cfg: ["D"])
    monkeypatch.setattr(drives, "letter_there", lambda _x: state["there"])
    monkeypatch.setattr(drives, "SETTLE_SECS", 0.2)

    def _run(*_a, **_k):
        state["runs"] += 1
        return state["do"]()

    monkeypatch.setattr(runner, "run_rounds", _run)
    c = TestClient(create_app(str(cfgfile)))
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    state["c"] = c
    yield state
    state["there"] = True
    c.post("/api/video/queue/pause", json={})
    for j in c.get("/api/video/queue").json()["jobs"]:
        c.post(f"/api/video/queue/{j['id']}/remove")


def _add(c, text="a woman standing in a kitchen"):
    r = c.post("/api/quickgen", json={"positive": text})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def _job(c, jid):
    return next(j for j in c.get("/api/video/queue").json()["jobs"] if j["id"] == jid)


def _until(test, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if test():
            return True
        time.sleep(0.05)
    return False


def _lost():
    raise FileNotFoundError(2, "The system cannot find the path specified", "D:\\")


def test_the_line_waits_while_the_drive_is_gone_and_goes_on_after(line):
    c = line["c"]
    line["there"] = False
    a, b = _add(c), _add(c, "a red car")
    time.sleep(3)
    assert line["runs"] == 0                                    # no job was even tried
    assert [_job(c, x)["status"] for x in (a, b)] == ["queued", "queued"]
    for url in ("/api/video/queue/state", "/api/video/queue", "/api/video/queue/page"):
        got = c.get(url).json()
        got = got.get("meta", got)
        assert got["paused"] and "drive D:" in got["pause_reason"], url
    line["there"] = True
    assert _until(lambda: line["runs"] >= 2), "the line did not go on by itself"
    assert not c.get("/api/video/queue/state").json()["paused"]


def test_a_job_that_loses_the_drive_goes_back_in_the_line(line):
    c = line["c"]

    def _pull():
        line["there"] = False
        _lost()

    line["do"] = _pull
    a, b = _add(c), _add(c, "a red car")
    assert _until(lambda: line["runs"] == 1)
    time.sleep(2.5)
    assert line["runs"] == 1                                    # the next job did not start
    for x in (a, b):
        job = _job(c, x)
        assert job["status"] == "queued" and not job.get("error"), job
    line["do"] = lambda: None
    line["there"] = True
    assert _until(lambda: line["runs"] == 3)                    # both were made after all
    assert _until(lambda: c.get("/api/video/queue/state").json()["failed"] == 0)


def test_the_same_error_with_the_drive_there_is_still_a_failed_job(line):
    c = line["c"]
    line["do"] = _lost
    a = _add(c)
    assert _until(lambda: _job(c, a)["status"] == "error")
    assert line["runs"] == 1


def test_a_disk_that_left_and_came_back_is_tried_three_times_more_then_fails(line):
    c = line["c"]

    def _blink():
        e = OSError(22, "The volume for a file has been externally altered")
        e.winerror = 1006
        raise e

    line["do"] = _blink
    a = _add(c)
    assert _until(lambda: _job(c, a)["status"] == "error")
    assert line["runs"] == 4


def test_your_own_pause_keeps_its_own_reason(line):
    c = line["c"]
    c.post("/api/video/queue/pause", json={"reason": "you paused it"})
    line["there"] = False
    assert c.get("/api/video/queue/state").json()["pause_reason"] == "you paused it"
    line["there"] = True
    time.sleep(0.5)
    assert c.get("/api/video/queue/state").json()["paused"]     # the drive never un-pauses your pause
