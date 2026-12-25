"""A closed subshell or substitution casts no doubt on the ``cd`` before it."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.git_commit_parsing import read_commit_form


@pytest.mark.parametrize(
    ("command", "certain"),
    [
        ("cd sub && t=$(date) && git commit", True),
        ("cd sub && t=$(date)&& git commit", True),
        ("cd sub && (date) && git commit", True),
        ("cd sub && t=$(echo $(date)) && git commit", True),
        ("(cd sub && t=$(date) && git commit)", True),
        ("cd sub; t=$(date) && git commit", False),
        ("cd sub && t=$(date); git commit", False),
        ("cd sub && t=$(date) || git commit", False),
        ("false || cd sub && t=$(date) && git commit", False),
    ],
)
def test_the_move_before_a_closed_subshell(command: str, certain: bool) -> None:
    reading = read_commit_form(command)

    assert reading.moves == ("sub",)
    assert reading.moves_certain is certain


def test_a_move_inside_the_subshell_ends_with_it() -> None:
    reading = read_commit_form("(cd sub && date) && git commit")

    assert reading.moves == ()
    assert reading.moves_certain
