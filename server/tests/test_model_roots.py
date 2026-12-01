"""Finding models without hard-coding one person's machine.

The roots used to be a literal list of the author's folders and drive letters.
That resolved on exactly one computer, and on Linux it resolved nowhere —
which meant model lookups quietly failed and the app reported files as missing
when they were sitting right there.
"""
from __future__ import annotations

import sys
from pathlib import Path

from prompt_factory import model_roots as MR


class TestConfigWins:
    def test_an_explicit_root_is_used(self, tmp_path):
        want = tmp_path / "my_models"
        (want / "checkpoints").mkdir(parents=True)
        cfg = {"paths": {"model_roots": [str(want)]}}
        assert want in MR.model_roots(cfg)

    def test_a_root_that_does_not_exist_is_dropped(self, tmp_path):
        cfg = {"paths": {"model_roots": [str(tmp_path / "nope")]}}
        assert (tmp_path / "nope") not in MR.model_roots(cfg)

    def test_a_tilde_path_is_expanded_not_taken_literally(self, tmp_path, monkeypatch):
        # expanduser reads the environment, not Path.home, so point it there.
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "models").mkdir()
        got = MR.model_roots({"paths": {"model_roots": ["~/models"]}})
        assert tmp_path / "models" in got
        assert not any("~" in str(g) for g in got)


class TestSubdirs:
    def test_it_narrows_to_the_named_folders(self, tmp_path):
        base = tmp_path / "m"
        (base / "checkpoints").mkdir(parents=True)
        (base / "loras").mkdir()
        cfg = {"paths": {"model_roots": [str(base)]}}
        got = MR.model_roots(cfg, subdirs=("checkpoints",))
        assert base / "checkpoints" in got
        assert base / "loras" not in got

    def test_a_missing_subdir_is_skipped_not_returned(self, tmp_path):
        base = tmp_path / "m"
        base.mkdir()
        cfg = {"paths": {"model_roots": [str(base)]}}
        assert MR.model_roots(cfg, subdirs=("nothing_here",)) == []


class TestFindModelFile:
    def test_it_finds_a_file_by_basename(self, tmp_path):
        base = tmp_path / "m" / "checkpoints"
        base.mkdir(parents=True)
        f = base / "thing.safetensors"
        f.write_bytes(b"x" * 5000)
        cfg = {"paths": {"model_roots": [str(tmp_path / "m")]}}
        assert MR.find_model_file("thing.safetensors", cfg) == f

    def test_a_comfy_style_subfolder_name_still_resolves(self, tmp_path):
        """Comfy reports "anima/thing.safetensors"; only the name matters."""
        base = tmp_path / "m" / "checkpoints" / "anima"
        base.mkdir(parents=True)
        f = base / "thing.safetensors"
        f.write_bytes(b"x" * 5000)
        cfg = {"paths": {"model_roots": [str(tmp_path / "m")]}}
        assert MR.find_model_file("anima\\thing.safetensors", cfg) == f

    def test_a_stub_file_is_ignored(self, tmp_path):
        """A zero-byte placeholder is not the model."""
        base = tmp_path / "m"
        base.mkdir()
        (base / "thing.safetensors").write_bytes(b"")
        cfg = {"paths": {"model_roots": [str(base)]}}
        assert MR.find_model_file("thing.safetensors", cfg) is None

    def test_missing_returns_none_rather_than_raising(self, tmp_path):
        cfg = {"paths": {"model_roots": [str(tmp_path)]}}
        assert MR.find_model_file("absent.safetensors", cfg) is None


class TestPlatform:
    def test_no_bare_drive_roots_are_probed_off_windows(self, monkeypatch):
        """The old code hard-coded D:/F:/G:, which cannot exist on Linux.

        Checks for BARE drive roots specifically — the home directory on a
        Windows test runner legitimately starts with a drive letter, and that
        is not what this is guarding against.
        """
        monkeypatch.setattr(sys, "platform", "linux")
        home = str(Path.home())
        bases = [str(b) for b in MR._candidate_bases()]
        stray = [b for b in bases
                 if not b.startswith(home) and len(b) > 1 and b[1] == ":"]
        assert stray == []

    def test_linux_looks_where_linux_installs_live(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        bases = [str(b).replace("\\", "/") for b in MR._candidate_bases()]
        assert any("/opt" in b for b in bases)

    def test_nothing_is_hard_coded_to_a_username(self):
        src = Path(MR.__file__).read_text(encoding="utf-8")
        body = "\n".join(
            l for l in src.splitlines()
            if not l.strip().startswith(("#", "*", '"""', "'''", "``"))
        )
        assert "Users\\someone" not in body
