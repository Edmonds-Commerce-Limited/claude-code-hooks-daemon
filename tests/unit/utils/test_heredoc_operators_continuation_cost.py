"""A quoted heredoc body of many backslash-continued lines is read in linear time.

Each continuation line once walked back over every line already joined to it,
so a body of N such lines cost N squared. The closer test needs only a bounded
prefix of the joined line, which is now carried forward line to line. The cost
is pinned by a deterministic measure (characters handed to the closer view),
and a deadline bound for the evaluation is checked inside the body loop.
Synthetic text only.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import heredoc_operators
from claude_code_hooks_daemon.utils.evaluation_clock import (
    EvaluationDeadlineError,
    evaluation_deadline,
)
from claude_code_hooks_daemon.utils.heredoc_operators import (
    remove_line_continuations,
    scan_heredocs,
)
from tests.load_scaling import scaled_cpu_seconds
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _judge,
    project,
)

_ = project

_READ = "grep -" + "R foo x"


def _fed_body(lines: int, operator: str = "<<", tail: str = "") -> str:
    return f"bash {operator}'EOF'\n" + "echo a \\\n" * lines + f"{tail}{_READ}\nEOF"


class _ViewCost:
    """Counts the characters every closer-view call is handed."""

    def __init__(self) -> None:
        self.characters = 0
        self.calls = 0
        self._real = heredoc_operators._closing_view

    def __call__(self, prefix: str, piece: str, strip_tabs: bool, cap: int) -> str:
        self.calls += 1
        self.characters += len(prefix) + len(piece)
        return self._real(prefix, piece, strip_tabs, cap)


@pytest.mark.parametrize("operator", ["<<", "<<-"])
@pytest.mark.parametrize("lines", [2_000, 8_000])
def test_closer_view_work_is_linear_in_the_body(
    monkeypatch: pytest.MonkeyPatch, lines: int, operator: str
) -> None:
    cost = _ViewCost()
    monkeypatch.setattr(heredoc_operators, "_closing_view", cost)
    text = _fed_body(lines, operator)
    scan = scan_heredocs(text)
    assert [heredoc.terminated for heredoc in scan.heredocs] == [True]
    assert cost.calls <= 2 * lines + 2
    assert cost.characters <= 3 * len(text)


@pytest.mark.perf_sweep
@pytest.mark.parametrize("lines", [8_000, 20_000])
def test_long_continued_quoted_body_scans_quickly(lines: int) -> None:
    text = _fed_body(lines)
    start = time.monotonic()
    scan = scan_heredocs(text)
    kept = remove_line_continuations(text, keep_quoted=True)
    assert time.monotonic() - start < scaled_cpu_seconds(8)
    (heredoc,) = scan.heredocs
    assert heredoc.terminated
    assert heredoc.body(text).endswith("\n" + _READ)
    assert kept.endswith(_READ + "\nEOF")


def test_joined_line_that_closes_keeps_its_continuation() -> None:
    # `EO\` + `F` joins to the delimiter: removing that backslash-newline would
    # end the body early, so it is kept and the real closer still ends the body.
    text = "cat <<'EOF'\nEO\\\nF\nEOF\n"
    (heredoc,) = scan_heredocs(text).heredocs
    assert heredoc.terminated
    assert heredoc.body(text) == "EO\\\nF"
    assert "EO\\\nF\nEOF" in remove_line_continuations(text)


def test_line_joined_after_earlier_lines_is_judged_whole() -> None:
    # `x \` + `EO\` + `F` joins to `x EOF`, which closes nothing: both go.
    text = "cat <<'EOF'\nx \\\nEO\\\nF\nEOF\n"
    (heredoc,) = scan_heredocs(text).heredocs
    assert heredoc.body(text) == "x \\\nEO\\\nF"
    assert "x EOF\nEOF" in remove_line_continuations(text)


def test_tabs_carried_across_joined_lines_still_strip() -> None:
    text = "cat <<-'EOF'\n\t\\\n\tEOF\nEOF\n"
    assert heredoc_operators._closing_view("", "\t\t", True, 5) == ""
    assert heredoc_operators._closing_view("", "\tEOF", True, 5) == "EOF"
    assert heredoc_operators._closing_view("E", "\tOF", True, 5) == "E\tOF"
    assert scan_heredocs(text).heredocs[0].terminated


def test_body_loop_checks_the_evaluation_deadline() -> None:
    text = _fed_body(20_000)
    with evaluation_deadline(time.monotonic() - 1), pytest.raises(EvaluationDeadlineError):
        scan_heredocs(text)


@pytest.mark.perf_sweep
@pytest.mark.parametrize("lines", [8_000, 20_000])
def test_guard_denies_a_long_continued_fed_body_in_bounded_time(project: Path, lines: int) -> None:
    # The continued run ends on its own line, so the read is a command of its own.
    start = time.monotonic()
    decision, _reason = _judge(_fed_body(lines, tail="echo end\n"), project)
    assert decision == Decision.DENY
    assert time.monotonic() - start < scaled_cpu_seconds(8)


@pytest.mark.perf_sweep
def test_read_joined_into_a_continued_echo_is_only_echoed(project: Path) -> None:
    # Every line joins the next, so the last one is an echo argument, not a read.
    start = time.monotonic()
    assert _judge(_fed_body(8_000), project)[0] == Decision.ALLOW
    assert time.monotonic() - start < scaled_cpu_seconds(8)
