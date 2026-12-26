"""A stage of a pipeline is as certain of the ``cd`` before it as the pipeline itself."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.git_commit_parsing import read_commit_form


@pytest.mark.parametrize(
    ("command", "certain"),
    [
        ("cd sub && echo x | git commit -F -", True),
        ("cd sub && echo x |& git commit -F -", True),
        ("cd sub && echo x | cat | git commit -F -", True),
        ("cd sub && make | cat && git commit", True),
        ("(cd sub && echo x | git commit -F -)", True),
        ("cd sub; echo x | git commit -F -", False),
        ("cd sub & echo x | git commit -F -", False),
        ("cd sub && make | cat; git commit", False),
        ("cd sub && make | cat || git commit", False),
        ("false || cd sub && echo x | git commit -F -", False),
    ],
)
def test_the_move_before_a_pipeline(command: str, certain: bool) -> None:
    reading = read_commit_form(command)

    assert reading.moves == ("sub",)
    assert reading.moves_certain is certain


@pytest.mark.parametrize("command", ["cd sub | git commit", "make | cd sub && git commit"])
def test_a_move_inside_a_stage_ends_with_it(command: str) -> None:
    assert read_commit_form(command).moves == ()
