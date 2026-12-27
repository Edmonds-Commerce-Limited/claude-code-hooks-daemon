"""The Code Mode facts a bug report carries (Plan 00650 Task 5.3).

Two facts, kept apart because they answer different questions: whether the
environment REQUESTED Code Mode, and when this project's daemon last SAW a
REPL tool call. The env var is a request only (a resumed session can ignore
it), so the report never turns the first into a claim about the second.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.code_mode import (
    CODE_MODE_ENV_VAR,
    REPL_SIGHTING_FILENAME,
    ReplSighting,
    code_mode_report_line,
    code_mode_requested,
    read_repl_sighting,
    write_repl_sighting,
)

_SESSION = "0123456789abcdef-session"
_NOW = 1_800_000_000.0


class TestCodeModeRequested:
    """The env var reads as a request only when it is exactly "1"."""

    def test_the_env_var_name(self) -> None:
        assert CODE_MODE_ENV_VAR == "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE"

    def test_one_is_requested(self) -> None:
        assert code_mode_requested({CODE_MODE_ENV_VAR: "1"}) is True

    @pytest.mark.parametrize("value", ["0", "", "true", "yes"])
    def test_other_values_are_not_requested(self, value: str) -> None:
        assert code_mode_requested({CODE_MODE_ENV_VAR: value}) is False

    def test_unset_is_not_requested(self) -> None:
        assert code_mode_requested({}) is False

    def test_defaults_to_the_process_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(CODE_MODE_ENV_VAR, "1")
        assert code_mode_requested() is True
        monkeypatch.setenv(CODE_MODE_ENV_VAR, "0")
        assert code_mode_requested() is False


class TestReplSightingFile:
    """One small JSON file, overwritten in place."""

    def test_round_trip(self, tmp_path: Path) -> None:
        sighting = ReplSighting(seen_at=_NOW, session_id=_SESSION)
        write_repl_sighting(tmp_path, sighting)

        assert read_repl_sighting(tmp_path) == sighting

    def test_a_second_write_overwrites(self, tmp_path: Path) -> None:
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW, session_id="a"))
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW + 5, session_id="b"))

        assert read_repl_sighting(tmp_path) == ReplSighting(seen_at=_NOW + 5, session_id="b")
        assert [p.name for p in tmp_path.iterdir()] == [REPL_SIGHTING_FILENAME]

    def test_creates_the_directory(self, tmp_path: Path) -> None:
        target = tmp_path / "untracked"
        write_repl_sighting(target, ReplSighting(seen_at=_NOW, session_id=_SESSION))

        assert (target / REPL_SIGHTING_FILENAME).is_file()

    def test_absent_is_none(self, tmp_path: Path) -> None:
        assert read_repl_sighting(tmp_path) is None

    @pytest.mark.parametrize(
        "content",
        ["not json", "[]", json.dumps({"seen_at": "x", "session_id": "s"}), json.dumps({})],
    )
    def test_malformed_raises(self, tmp_path: Path, content: str) -> None:
        (tmp_path / REPL_SIGHTING_FILENAME).write_text(content)

        with pytest.raises(ValueError):
            read_repl_sighting(tmp_path)


class TestCodeModeReportLine:
    """The labelled line: the two facts, nothing else."""

    def test_seen(self, tmp_path: Path) -> None:
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW - 185, session_id=_SESSION))

        line = code_mode_report_line(requested=True, untracked_dir=tmp_path, now=_NOW)

        assert line == "requested (env); REPL tool last seen by this project's daemon 3 min ago"

    def test_seen_just_now_is_zero_minutes(self, tmp_path: Path) -> None:
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW, session_id=_SESSION))

        line = code_mode_report_line(requested=False, untracked_dir=tmp_path, now=_NOW)

        assert line == (
            "not requested (env); REPL tool last seen by this project's daemon 0 min ago"
        )

    def test_a_clock_behind_the_record_reads_zero(self, tmp_path: Path) -> None:
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW + 90, session_id=_SESSION))

        line = code_mode_report_line(requested=True, untracked_dir=tmp_path, now=_NOW)

        assert "0 min ago" in line

    @pytest.mark.parametrize("session", [_SESSION, ""])
    def test_a_published_line_names_no_session(self, tmp_path: Path, session: str) -> None:
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW, session_id=session))

        line = code_mode_report_line(requested=True, untracked_dir=tmp_path, now=_NOW)

        assert "session" not in line
        assert _SESSION[:4] not in line

    def test_never_seen(self, tmp_path: Path) -> None:
        line = code_mode_report_line(requested=True, untracked_dir=tmp_path, now=_NOW)

        assert line == "requested (env); no REPL tool call seen by the daemon since it started"

    @pytest.mark.parametrize("content", ["not json", "[]", json.dumps({"seen_at": "x"})])
    def test_a_corrupt_record_degrades_to_no_sighting(
        self, tmp_path: Path, content: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        (tmp_path / REPL_SIGHTING_FILENAME).write_text(content)

        line = code_mode_report_line(requested=False, untracked_dir=tmp_path, now=_NOW)

        assert line == "not requested (env); no REPL tool call seen by the daemon since it started"
        assert "unreadable REPL sighting record" in caplog.text

    def test_an_unreadable_record_degrades_to_no_sighting(self, tmp_path: Path) -> None:
        (tmp_path / REPL_SIGHTING_FILENAME).mkdir()

        line = code_mode_report_line(requested=True, untracked_dir=tmp_path, now=_NOW)

        assert line == "requested (env); no REPL tool call seen by the daemon since it started"

    def test_no_path_or_variable_name_leaks(self, tmp_path: Path) -> None:
        write_repl_sighting(tmp_path, ReplSighting(seen_at=_NOW, session_id=_SESSION))

        line = code_mode_report_line(requested=True, untracked_dir=tmp_path, now=_NOW)

        assert CODE_MODE_ENV_VAR not in line
        assert str(tmp_path) not in line
        assert _SESSION not in line
