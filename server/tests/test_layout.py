"""Where a render lands on disk.

These rules decide folder names, so a regression here scatters a character's
pictures across near-duplicate folders — the kind of mess that is tedious to
undo by hand.
"""
from __future__ import annotations

from pathlib import Path

from prompt_factory import layout as L


class TestSafeName:
    def test_strips_characters_windows_rejects(self):
        assert L.safe_name('Tom<>:"/\\|?*') == "Tom_"

    def test_collapses_whitespace_and_trims(self):
        assert L.safe_name("  Mary   Jane  ") == "Mary Jane"

    def test_blank_and_none_give_empty(self):
        assert L.safe_name("") == ""
        assert L.safe_name(None) == ""
        assert L.safe_name("   ") == ""


class TestCharacterDir:
    def test_character_comes_before_the_date(self, outputs: Path):
        # outputs/<Character>/<date>/ — one folder holds a character's whole
        # history, instead of one character folder per day.
        got = L.character_dir(outputs, "2026-08-23", "Tom")
        assert got == outputs / "Tom" / "2026-08-23"

    def test_blank_lands_in_the_day_folder(self, outputs: Path):
        # The whole point of leaving the name empty on Quick Conjure.
        got = L.character_dir(outputs, "2026-08-23", "")
        assert got == outputs / "2026-08-23"


class TestExistingCharacterNames:
    def test_finds_top_level_character_folders(self, outputs: Path):
        (outputs / "Tom" / "2026-08-19").mkdir(parents=True)
        (outputs / "Mary" / "2026-08-23").mkdir(parents=True)
        assert L.existing_character_names(outputs) == ["Mary", "Tom"]

    def test_a_date_folder_is_not_a_character(self, outputs: Path):
        """Unnamed work lives at outputs/<date>/ and must not be offered as
        a character to file things under."""
        (outputs / "2026-08-23").mkdir(parents=True)
        (outputs / "Tom" / "2026-08-23").mkdir(parents=True)
        assert L.existing_character_names(outputs) == ["Tom"]

    def test_still_reads_the_old_date_first_layout(self, outputs: Path):
        """A library that has not been migrated yet must still list names."""
        (outputs / "2026-08-19" / "Tom").mkdir(parents=True)
        assert L.existing_character_names(outputs) == ["Tom"]

    def test_ignores_working_folders(self, outputs: Path):
        for junk in ("json", "detailed_tmp", "_scratch", ".hidden"):
            (outputs / junk).mkdir(parents=True)
        (outputs / "Tom").mkdir(parents=True)
        assert L.existing_character_names(outputs) == ["Tom"]

    def test_ignores_legacy_per_run_folders(self, outputs: Path):
        # Pre-day-layout runs sit at the top level as run_YYYYMMDD_HHMMSS.
        # Their innards are not characters.
        (outputs / "run_20260821_170138" / "ltx").mkdir(parents=True)
        assert L.existing_character_names(outputs) == []

    def test_one_spelling_per_name(self, outputs: Path):
        (outputs / "toM").mkdir(parents=True)
        (outputs / "TOM_other").mkdir(parents=True)
        (outputs / "TOM_other").rmdir()
        assert len(L.existing_character_names(outputs)) == 1

    def test_missing_root_is_not_fatal(self, tmp_path: Path):
        assert L.existing_character_names(tmp_path / "nope") == []


class TestResolveCharacterName:
    def test_snaps_onto_an_existing_folder_whatever_the_case(self, outputs: Path):
        (outputs / "toM").mkdir(parents=True)
        # Typing "Tom" must NOT start a second folder beside "toM".
        assert L.resolve_character_name(outputs, "Tom") == "toM"
        assert L.resolve_character_name(outputs, "TOM") == "toM"

    def test_new_name_is_kept_as_typed(self, outputs: Path):
        assert L.resolve_character_name(outputs, "Michelle") == "Michelle"

    def test_blank_means_no_character_folder(self, outputs: Path):
        assert L.resolve_character_name(outputs, "") == ""
        assert L.resolve_character_name(outputs, None) == ""

    def test_surrounding_space_does_not_make_a_new_folder(self, outputs: Path):
        (outputs / "Tom").mkdir(parents=True)
        assert L.resolve_character_name(outputs, "  Tom  ") == "Tom"


class TestDayDetection:
    def test_day_regex_matches_day_folders_only(self):
        assert L._DAY_RE.match("2026-08-23")
        assert not L._DAY_RE.match("run_20260823_120000")
        assert not L._DAY_RE.match("MyCharacter")

    def test_date_from_name_reads_a_run_stamp(self):
        assert L.date_from_name("run_20260818_150138") == "2026-08-18"
        assert L.date_from_name("MyCharacter") is None

    def test_date_from_name_rejects_an_impossible_date(self):
        assert L.date_from_name("run_20261345_000000") is None
