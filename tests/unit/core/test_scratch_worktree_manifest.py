"""Unit tests for the manifest reader and the report's verdict (#1091)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_worktree_manifest import (
    ManifestError,
    ManifestReport,
    ManifestRow,
    read_manifest,
    run_manifest,
)


def _row(removed: bool) -> ManifestRow:
    return ManifestRow(1, "/w", "a", removed, "text")


class TestReadManifest:
    def test_lines_keep_their_numbers_and_drop_carriage_returns(self, tmp_path: Path) -> None:
        path = tmp_path / "m.tsv"
        path.write_bytes(b"/w\ta\r\n# c\n")
        assert read_manifest(path) == ["/w\ta", "# c", ""]

    def test_a_missing_file_is_a_manifest_error(self, tmp_path: Path) -> None:
        with pytest.raises(ManifestError, match="cannot be read"):
            read_manifest(tmp_path / "none.tsv")

    def test_bytes_that_are_not_utf8_are_a_manifest_error(self, tmp_path: Path) -> None:
        path = tmp_path / "m.tsv"
        path.write_bytes(b"\xff\xfe")
        with pytest.raises(ManifestError):
            read_manifest(path)


class TestReport:
    def test_ok_only_when_everything_was_removed_and_nothing_is_unjudged(self) -> None:
        assert ManifestReport((_row(True),)).ok
        assert not ManifestReport((_row(True), _row(False))).ok
        assert not ManifestReport((_row(True),), unjudged=((2, "x"),)).ok

    def test_counts(self) -> None:
        report = ManifestReport((_row(True), _row(False), _row(False)))
        assert (report.removed, report.kept) == (1, 2)


class TestRunManifestLines:
    def test_comments_and_blank_lines_give_no_rows(self, tmp_path: Path) -> None:
        report = run_manifest(tmp_path, ["# note", "", "   "])
        assert report.rows == ()

    def test_an_empty_field_is_a_refused_row(self, tmp_path: Path) -> None:
        report = run_manifest(tmp_path, ["/w\t\ta"])
        assert [row.removed for row in report.rows] == [False]
        assert "tab" in report.rows[0].text
