"""Run ids must be unique.

A split batch starts its jobs at the same instant. When two of them shared an
id they wrote the same slot filename, and the second silently overwrote the
first — both reporting success while one picture quietly vanished. That is the
worst kind of bug: no error, no warning, just missing work.
"""
from __future__ import annotations

from prompt_factory import layout as L
from prompt_factory.queue.runner import _new_run_id


def test_ids_made_back_to_back_are_different():
    ids = [_new_run_id() for _ in range(200)]
    assert len(set(ids)) == len(ids)


def test_id_still_carries_a_readable_date():
    # The gallery, the day folders and the move feature all read the date back
    # out of names like this one.
    assert L.date_from_name(_new_run_id()) is not None


def test_id_keeps_the_run_prefix():
    assert _new_run_id().startswith("run_")


def test_date_survives_inside_a_full_slot_filename():
    name = f"Balanced_{_new_run_id()}_1_1_1.webp"
    assert L.date_from_name(name) is not None


def test_ids_sort_in_time_order():
    """Sorting by name must still mean sorting by when it ran."""
    ids = [_new_run_id() for _ in range(50)]
    assert ids == sorted(ids)
