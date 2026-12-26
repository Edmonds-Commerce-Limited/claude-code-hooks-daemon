"""What is said about a config that is ahead of the release it pins (Plan 00645)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.config.pin_check import PinFinding, PinVerdict
from claude_code_hooks_daemon.config.pin_report import (
    MOST_NAMED,
    PinState,
    ahead_lines,
    listed,
    report_on,
)

_HOME = "branches:\n  home: main\n"


def _text(pin: str, rest: str = "") -> str:
    return f'daemon:\n  expected_version: "{pin}"\n{rest}'


@pytest.mark.parametrize(
    ("text", "state"),
    [
        ("a: [", PinState.UNREADABLE),
        ("just words\n", PinState.UNREADABLE),
        ("a: " + "[" * 5000, PinState.UNREADABLE),
        ("", PinState.UNREADABLE),
        ("daemon: {}\n", PinState.NO_PIN),
        ("daemon: words\n", PinState.NO_PIN),
        (_HOME, PinState.NO_PIN),
        (_text("99.0.0", _HOME), PinState.UNJUDGED),
        (_text("newest", _HOME), PinState.UNJUDGED),
        (_text("3.73.1", _HOME), PinState.JUDGED),
        (_text("3.74.0", _HOME), PinState.JUDGED),
    ],
)
def test_the_state_says_whether_there_is_a_judgement(text: str, state: PinState) -> None:
    assert report_on(text).state is state


def test_a_judged_config_names_its_pin_and_findings() -> None:
    report = report_on(_text("3.73.1", _HOME))
    assert report.pin == "3.73.1"
    assert [finding.path for finding in report.fatal] == ["branches.home"]
    assert report_on(_text("3.74.0", _HOME)).fatal == ()


def test_a_state_without_a_judgement_has_no_findings() -> None:
    report = report_on(_text("99.0.0", _HOME))
    assert (report.fatal, report.degraded, report.ignored) == ((), (), ())
    assert report.pin == "99.0.0"


class TestTheLinesForAConfigAhead:
    def test_they_name_the_key_the_pin_and_both_ways_on(self) -> None:
        text = "\n".join(ahead_lines(report_on(_text("3.73.1", _HOME))))
        assert "branches.home" in text
        assert "3.73.1" in text
        assert "upgrade" in text

    @pytest.mark.parametrize(
        "text",
        [_text("3.74.0", _HOME), _text("99.0.0", _HOME), "daemon: {}\n", "a: [", _text("3.73.1")],
    )
    def test_there_are_none_otherwise(self, text: str) -> None:
        assert ahead_lines(report_on(text)) == []

    def test_a_key_that_only_has_no_effect_is_not_ahead(self) -> None:
        assert ahead_lines(report_on(_text("3.73.1", "scratch: {}\n"))) == []


def test_a_long_list_is_cut_and_counted() -> None:
    findings = [PinFinding(f"a.k{at}", PinVerdict.FATAL, "d") for at in range(MOST_NAMED + 3)]
    lines = listed(findings).splitlines()
    assert len(lines) == MOST_NAMED + 1
    assert "3 more" in lines[-1]
