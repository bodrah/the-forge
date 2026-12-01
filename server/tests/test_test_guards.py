"""The test suite must never be able to touch the owner's real files."""
from __future__ import annotations

from pathlib import Path

import pytest

from prompt_factory import recycle as R
from prompt_factory.config import load_config


def test_using_the_real_recycle_bin_in_a_test_is_an_error():
    cfg = load_config(None)                          # the real config: its bin is the owner's real Spawning Pool
    with pytest.raises(AssertionError, match="REAL recycle bin"):
        R.recycle_root(cfg)


def test_a_config_with_its_own_recycle_folder_is_fine(tmp_path):
    cfg = {"paths": {"recycle": str(tmp_path / "bin")}, "_root": str(tmp_path)}
    assert R.recycle_root(cfg) == (tmp_path / "bin").resolve()


def test_a_config_that_forgot_the_recycle_key_falls_back_to_the_real_project_bin_and_is_caught():
    """This is exactly how 16 fake entries got into the real Spawning Pool: no paths.recycle, _root = the project."""
    real_root = Path(R.__file__).resolve().parents[1]
    cfg = {"paths": {}, "_root": str(real_root)}
    with pytest.raises(AssertionError):
        R.recycle_root(cfg)
