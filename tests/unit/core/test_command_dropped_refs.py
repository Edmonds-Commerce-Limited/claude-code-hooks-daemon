"""Which refs a command itself deletes or moves (GitHub #1121)."""

import pytest

from claude_code_hooks_daemon.core.command_dropped_refs import dropped_refs

_ALL = {"refs/heads/", "refs/remotes/", "refs/tags/"}


@pytest.mark.parametrize(
    ("command", "names"),
    [
        ("git tag -d t", {"refs/tags/t"}),
        ("git tag --delete t u/v", {"refs/tags/t", "refs/tags/u/v"}),
        ("git tag --del t", {"refs/tags/t"}),
        ("git tag -d -- t", {"refs/tags/t"}),
        ("git -C /r tag -d t; git tag -d u", {"refs/tags/t", "refs/tags/u"}),
        # A moved ref does not hold what it held before.
        ("git tag -f t other", {"refs/tags/t", "refs/tags/other"}),
        ("git tag --force t", {"refs/tags/t"}),
        ("git update-ref -d refs/tags/t", {"refs/tags/t"}),
        ("git update-ref refs/keep/x " + "1" * 40, {"refs/keep/x"}),
        ("git branch -dr origin/x", {"refs/remotes/origin/x"}),
        ("git branch -d -r origin/x", {"refs/remotes/origin/x"}),
        ("bash -c 'git tag -d t'", {"refs/tags/t"}),
    ],
)
def test_a_name_that_is_written_out_is_read(command: str, names: set[str]) -> None:
    dropped = dropped_refs(command)
    assert set(dropped.names) == names
    assert not dropped.prefixes


@pytest.mark.parametrize(
    ("command", "prefixes"),
    [
        ('git tag -d "$T"', {"refs/tags/"}),
        ("git tag -d $(git tag -l)", {"refs/tags/"}),
        ("git tag -l | xargs git tag -d", {"refs/tags/"}),
        ("git tag -d rel-{1,2}", {"refs/tags/"}),
        ('git update-ref -d "refs/tags/$T"', _ALL),
        ("git update-ref --stdin < list.txt", _ALL),
        ('git branch -dr "$B"', {"refs/remotes/"}),
        ("git remote remove origin", {"refs/remotes/origin/"}),
        ("git remote rm origin", {"refs/remotes/origin/"}),
        ('git remote remove "$R"', {"refs/remotes/"}),
    ],
)
def test_a_name_only_the_shell_knows_drops_the_whole_kind(command: str, prefixes: set[str]) -> None:
    assert set(dropped_refs(command).prefixes) == prefixes


@pytest.mark.parametrize(
    "command",
    [
        "git tag -l",
        "git tag --no-sign t",
        "git tag -m 'a message' t",
        "git branch -a",
        "git remote -v",
        "git remote add origin url",
        "git log refs/tags/t",
        "ls",
    ],
)
def test_a_command_that_drops_no_ref_names_none(command: str) -> None:
    dropped = dropped_refs(command)
    assert not dropped.names
    assert not dropped.prefixes
