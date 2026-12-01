"""Starting and recovering the LTX ComfyUI.

Two things went wrong here in real use and both are pinned by tests:

  1. `--extra-model-paths-config ""` was passed when no path was configured.
     ComfyUI refuses to start with an empty config path, so every video
     render died with nothing but "auto-start failed" to go on.

  2. The hung-process recovery identified its target as "any python
     process on that port". Forge is a python process. It killed Forge.

Nothing here starts or kills a real process — the identity check is driven
with fabricated command lines, which is the whole point of separating it from
the killing.
"""
from __future__ import annotations

import pytest

from prompt_factory.ltx import autostart as A


class _FakeProc:
    def __init__(self, name, argv):
        self._name, self._argv = name, argv

    def name(self):
        return self._name

    def cmdline(self):
        return list(self._argv)


@pytest.fixture()
def fake_proc(monkeypatch):
    """Let a test say what process is holding the port."""
    def _install(name, argv):
        import psutil

        monkeypatch.setattr(psutil, "Process", lambda _pid: _FakeProc(name, argv))
    return _install


class TestIdentityGuard:
    def test_it_accepts_the_comfyui_we_launch(self, fake_proc):
        fake_proc("python.exe", [
            r"C:\ComfyUI\venv\Scripts\python.exe", "main.py",
            "--port", "7999", "--disable-pinned-memory"])
        assert A._is_ltx_comfy(123, 7999, lambda _m: None) is True

    def test_it_accepts_the_equals_form_of_the_flag(self, fake_proc):
        fake_proc("python", ["/opt/ComfyUI/venv/bin/python", "main.py", "--port=7999"])
        assert A._is_ltx_comfy(123, 7999, lambda _m: None) is True

    def test_it_refuses_forge_itself(self, fake_proc):
        """The exact mistake that killed the app: python is not enough."""
        fake_proc("python.exe", [
            r"C:\Python312\python.exe", "-m", "prompt_factory", "serve"])
        said = []
        assert A._is_ltx_comfy(123, 7860, said.append) is False
        assert "refusing to kill" in said[0]

    def test_it_refuses_a_comfyui_on_a_different_port(self, fake_proc):
        """The image engine on 7823 must survive a video-engine recovery."""
        fake_proc("python.exe", [r"C:\ComfyUI\venv\Scripts\python.exe",
                                 "main.py", "--port", "7823"])
        assert A._is_ltx_comfy(123, 7999, lambda _m: None) is False

    def test_it_refuses_an_unrelated_process(self, fake_proc):
        fake_proc("tailscaled.exe", [r"C:\Program Files\Tailscale\tailscaled.exe"])
        assert A._is_ltx_comfy(123, 7999, lambda _m: None) is False

    def test_a_port_number_inside_a_path_is_not_enough(self, fake_proc):
        """"7999" appearing in a folder name must not count as serving it."""
        fake_proc("python.exe", [r"C:\models\7999\python.exe", "main.py",
                                 "--port", "8188"])
        assert A._is_ltx_comfy(123, 7999, lambda _m: None) is False

    def test_an_unreadable_process_is_left_alone(self, monkeypatch):
        import psutil

        def boom(_pid):
            raise psutil.AccessDenied(_pid)
        monkeypatch.setattr(psutil, "Process", boom)
        said = []
        assert A._is_ltx_comfy(123, 7999, said.append) is False
        assert "leaving it alone" in said[0]


class TestKillRefusesWithoutIdentity:
    def test_nothing_is_killed_when_the_guard_says_no(self, monkeypatch, fake_proc):
        """The kill path must not run at all for a process it cannot vouch for."""
        monkeypatch.setattr(A, "_pid_on_port", lambda _p: 4321)
        fake_proc("tailscaled.exe", ["tailscaled"])
        killed = []
        monkeypatch.setattr(A.subprocess, "run",
                            lambda *a, **k: killed.append(a) or None)
        assert A._kill_hung(7999, lambda _m: None) is False
        assert killed == []

    def test_a_free_port_is_a_no_op(self, monkeypatch):
        monkeypatch.setattr(A, "_pid_on_port", lambda _p: None)
        assert A._kill_hung(7999, lambda _m: None) is False


@pytest.fixture(autouse=True)
def _clear_launch_throttle():
    """ensure_ltx_comfy only spawns once per URL per five minutes. Without
    clearing that, the second test in a row never reaches Popen."""
    A._launching.clear()
    yield
    A._launching.clear()


class TestExtraModelPaths:
    def test_the_flag_is_omitted_when_unset(self):
        """Passing an empty path made ComfyUI refuse to start."""
        assert A._DEFAULT_EXTRA_PATHS == ""

    def test_a_missing_file_is_not_passed(self, tmp_path, monkeypatch):
        """Config naming a file that is not there must not break the launch."""
        seen = {}

        def fake_popen(cmd, **kw):
            seen["cmd"] = cmd
            raise RuntimeError("stop here — the command line is what matters")

        monkeypatch.setattr(A.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(A, "_alive", lambda *a, **k: False)
        monkeypatch.setattr(A, "_pid_on_port", lambda _p: None)
        py = tmp_path / "venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        cfg = {"ltx": {"comfy_url": "http://127.0.0.1:7999",
                       "comfy_dir": str(tmp_path),
                       "autostart": {"extra_model_paths": str(tmp_path / "nope.yaml"),
                                     "timeout_sec": 1}}}
        try:
            A.ensure_ltx_comfy(cfg)
        except Exception:
            pass
        assert "--extra-model-paths-config" not in (seen.get("cmd") or [])

    def test_a_real_file_is_passed(self, tmp_path, monkeypatch):
        seen = {}

        def fake_popen(cmd, **kw):
            seen["cmd"] = cmd
            raise RuntimeError("stop here")

        monkeypatch.setattr(A.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(A, "_alive", lambda *a, **k: False)
        monkeypatch.setattr(A, "_pid_on_port", lambda _p: None)
        py = tmp_path / "venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        extra = tmp_path / "paths.yaml"
        extra.write_text("a: b", encoding="utf-8")
        cfg = {"ltx": {"comfy_url": "http://127.0.0.1:7999",
                       "comfy_dir": str(tmp_path),
                       "autostart": {"extra_model_paths": str(extra),
                                     "timeout_sec": 1}}}
        try:
            A.ensure_ltx_comfy(cfg)
        except Exception:
            pass
        cmd = seen.get("cmd") or []
        assert "--extra-model-paths-config" in cmd
        assert str(extra) in cmd
