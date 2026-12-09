"""The Code Mode facts a bug report carries (Plan 00650 Task 5.3).

Two facts, kept apart because they answer different questions: whether the
environment REQUESTED Code Mode, and whether the session was OBSERVED using the
REPL tool. The env var is a request only (a resumed session can ignore it), so
the report never turns the first into a claim about the second.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.code_mode import (
    CODE_MODE_ENV_VAR,
    code_mode_report_line,
    code_mode_requested,
)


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


class TestCodeModeReportLine:
    """The labelled line: both facts, nothing else."""

    def test_requested_and_observed(self) -> None:
        line = code_mode_report_line(requested=True, repl_observed=True)
        assert line == "requested (env), REPL tool observed in this session"

    def test_not_requested_and_not_observed(self) -> None:
        line = code_mode_report_line(requested=False, repl_observed=False)
        assert line == "not requested (env), REPL tool not observed in this session"

    def test_unknown_observation_is_said_not_guessed(self) -> None:
        line = code_mode_report_line(requested=True, repl_observed=None)
        assert line == "requested (env), observed: unknown"

    def test_not_requested_and_unknown(self) -> None:
        line = code_mode_report_line(requested=False, repl_observed=None)
        assert line == "not requested (env), observed: unknown"

    def test_no_value_or_variable_name_leaks(self) -> None:
        line = code_mode_report_line(requested=True, repl_observed=None)
        assert CODE_MODE_ENV_VAR not in line
        assert "=" not in line
