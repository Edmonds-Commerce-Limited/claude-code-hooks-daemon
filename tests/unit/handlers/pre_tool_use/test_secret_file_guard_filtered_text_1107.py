"""A text piped through a line filter into a shell is judged as the text the shell runs.

``grep``, ``head`` and their like pick or order whole lines, so what they hand on was all in
the text they were given (GitHub #1107).
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_comment_star_1163 import (
    _NAME,
    _is_denied,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_comment_star_1163 import (
    project as project,
)

from claude_code_hooks_daemon.utils.shell_expansion import (
    TooManyToEnumerateError,
    iter_normalised_shell_words,
)

_PICKS = [
    "grep cat",
    "grep -v 'no such word'",
    "grep -E '^cat|^less'",
    "head -n 1",
    "tail -1",
    "sort",
    "sort -u",
    "uniq",
    "tac",
    "grep cat | sort | head -n 1",
    "cat | grep cat",
    "/usr/bin/grep cat",
]


@pytest.mark.parametrize("shell", ["bash", "sh -s", "sudo bash"])
@pytest.mark.parametrize("body", ["cat *", f"cat {_NAME}"])
@pytest.mark.parametrize("picks", _PICKS)
def test_a_picked_line_that_a_shell_runs_is_refused(
    project: Path, picks: str, body: str, shell: str
) -> None:
    kept = f"x='{body}'; echo \"$x\" | {picks} | {shell}"
    straight = f"echo '{body}' | {picks} | {shell}"
    assert _is_denied(project, "Bash", {"command": kept})
    assert _is_denied(project, "Bash", {"command": straight})


@pytest.mark.parametrize("picks", _PICKS)
def test_a_picked_line_that_no_shell_runs_is_allowed(project: Path, picks: str) -> None:
    assert not _is_denied(project, "Bash", {"command": f"echo 'make all' | {picks} | bash"})
    assert not _is_denied(project, "Bash", {"command": f"ls | {picks} | bash"})


@pytest.mark.parametrize("picks", ["grep cat", "head -n 1", "tail -1"])
def test_a_picked_line_that_is_only_shown_is_allowed(project: Path, picks: str) -> None:
    assert not _is_denied(project, "Bash", {"command": f"echo 'a * b' | {picks} | wc -c"})


@pytest.mark.parametrize(
    "parts",
    ["grep -o 'c.*'", "grep -Eo 'c.*'", "grep --only-matching c", "head -c 5", "tail --bytes=5"],
)
@pytest.mark.parametrize("after", ["", "| sort "])
def test_a_filter_that_takes_lines_apart_leaves_the_text_unknown(parts: str, after: str) -> None:
    with pytest.raises(TooManyToEnumerateError):
        list(iter_normalised_shell_words(f"echo 'xcat *' | {parts} {after}| bash"))


@pytest.mark.parametrize("shell", ["bash", "LC_ALL=C bash", "A=1 B='x y' sh -s"])
@pytest.mark.parametrize(
    "picks",
    [
        "LC_ALL=C sort",
        "LC_ALL=C LANG=C sort -u",
        "GREP_COLOR='1 2' grep cat",
        "A=1 cat",
        "B= tee f",
    ],
)
def test_an_assignment_in_front_of_a_stage_changes_nothing(
    project: Path, picks: str, shell: str
) -> None:
    assert _is_denied(project, "Bash", {"command": f"echo 'cat *' | {picks} | {shell}"})
    assert not _is_denied(project, "Bash", {"command": f"echo 'make all' | {picks} | {shell}"})
