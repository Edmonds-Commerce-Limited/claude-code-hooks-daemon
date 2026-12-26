"""A message value joined from single-quoted parts and apostrophes is one text."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete
from claude_code_hooks_daemon.utils.shell_segmentation import (
    MESSAGE_BODY_PLACEHOLDER,
    strip_message_bodies,
)

_CREATE = "gh issue create --title 'x' --body "

#: How an apostrophe is written between two single-quoted parts.
_APOSTROPHES = ["\\'", "\"'\"", "\\'\\'"]


@pytest.mark.parametrize("apostrophe", _APOSTROPHES)
@pytest.mark.parametrize("rest", ["", " && echo done"])
def test_the_whole_value_is_text(apostrophe: str, rest: str) -> None:
    command = f"{_CREATE}'it'{apostrophe}'s `foo` and '{apostrophe}'$(bar)'{rest}"
    assert strip_message_bodies(command) == (
        f"gh issue create --title {MESSAGE_BODY_PLACEHOLDER} "
        f"--body {MESSAGE_BODY_PLACEHOLDER}{rest}"
    )
    assert not names_a_gh_delete(command, Path("/tmp"))


def test_a_commit_message_is_read_alike() -> None:
    command = "git commit -m 'it'\\''s `foo` | tail'"
    assert strip_message_bodies(command) == f"git commit -m {MESSAGE_BODY_PLACEHOLDER}"


@pytest.mark.parametrize(
    "live",
    [
        "'it'`foo`'s'",
        "'it'\"`foo`\"'s'",
        "'it'\\''s'$(foo)",
        "'it'\\''s'\"$(foo)\"",
        "'it'\\''s' `foo`",
        "'it'\\'`foo`",
        "\"it's $(foo)\"",
    ],
)
def test_a_part_the_shell_runs_stays_visible(live: str) -> None:
    assert "foo" in strip_message_bodies(_CREATE + live)


def test_a_long_value_is_read_in_time() -> None:
    command = "git commit -m " + "'a'\\''b'" * 20000 + "\""
    assert strip_message_bodies(command).startswith("git commit -m ")
