"""The one quoted command an ``ssh`` statement runs on another host (GitHub #842)."""

import pytest

from claude_code_hooks_daemon.utils.remote_command_text import split_remote_command

_SPLIT = {
    "single quotes": ("ssh host 'cat a.txt'", ("ssh host true", "cat a.txt")),
    "double quotes inside": (
        "ssh host 'jq \"a*(b)\" x'",
        ("ssh host true", 'jq "a*(b)" x'),
    ),
    "literal double quotes": ('ssh host "cat a.txt"', ("ssh host true", "cat a.txt")),
    "options": (
        "ssh -p 22 -oBatchMode=yes -T me@host 'cat a.txt'",
        ("ssh -p 22 -oBatchMode=yes -T me@host true", "cat a.txt"),
    ),
    "options after the host": ("ssh host -p 22 'cat a'", ("ssh host -p 22 true", "cat a")),
    "a wrapper": ("timeout 20 ssh host 'cat a'", ("timeout 20 ssh host true", "cat a")),
    "a double dash": ("ssh -- host 'cat a'", ("ssh -- host true", "cat a")),
}

_WHOLE = {
    "another program": "bash -c 'cat a.txt'",
    "no command": "ssh host",
    "a bare command": "ssh host cat a.txt",
    "two words": "ssh host 'cat a' b",
    "a word glued on": "ssh host 'cat a'.txt",
    "the local shell computes it": 'ssh host "cat $x"',
    "a backtick": 'ssh host "cat `x`"',
    "an escape": 'ssh host "cat \\"a\\""',
    "an option that takes the text": "ssh host -o 'ProxyCommand cat a'",
    "an unknown option": "ssh --what host 'cat a'",
    "a pipe": "ssh host 'cat a' | sh",
    "a second statement": "ssh host 'cat a'; cat b",
    "a file written": "ssh host 'cat a' > b.sh",
    "a file read": "ssh host 'sh -s' < b.sh",
    "a heredoc": "ssh host 'sh -s' <<'E'\ncat a\nE",
    "a substitution": "echo $(ssh host 'cat a')",
    "a comment": "ssh host 'cat a' # b",
}


@pytest.mark.parametrize(("command", "parts"), _SPLIT.values(), ids=_SPLIT.keys())
def test_the_remote_text_is_split_off(command: str, parts: tuple[str, str]) -> None:
    assert split_remote_command(command) == parts


@pytest.mark.parametrize("command", _WHOLE.values(), ids=_WHOLE.keys())
def test_every_other_command_is_left_whole(command: str) -> None:
    assert split_remote_command(command) is None
