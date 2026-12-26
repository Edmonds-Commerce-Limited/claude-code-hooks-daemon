"""The one quoted command an ``ssh`` statement runs on another host (GitHub #842)."""

import pytest

from claude_code_hooks_daemon.utils.remote_command_text import (
    split_remote_command,
    split_remote_commands,
)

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
    "a script of a shell": ("bash run.sh 'cat a'", ("bash run.sh true", "cat a")),
    "a shell with flags": ("sh -eu run.sh h 'cat a'", ("sh -eu run.sh h true", "cat a")),
    "a script by its path": ("bin/run.sh h 'cat a'", ("bin/run.sh h true", "cat a")),
    "a script behind a wrapper": (
        "timeout 9 ./run.bash 'cat a'",
        ("timeout 9 ./run.bash true", "cat a"),
    ),
    "ansible with its shell": (
        "ansible h -b -m shell -a 'cat a'",
        ("ansible h -b -m shell -a true", "cat a"),
    ),
    "ansible's default module": ("ansible h -a 'cat a'", ("ansible h -a true", "cat a")),
    "ansible with a full module name": (
        "ansible h -m ansible.builtin.shell -a 'cat a'",
        ("ansible h -m ansible.builtin.shell -a true", "cat a"),
    ),
    "ansible with the module behind a flag": (
        "ansible h -bm shell -a 'cat a'",
        ("ansible h -bm shell -a true", "cat a"),
    ),
    "ansible with a glued shell module": (
        "ansible h -mshell -a 'cat a'",
        ("ansible h -mshell -a true", "cat a"),
    ),
    "a wrapper for ansible": (
        "sub/ans h -m shell -a 'cat a'",
        ("sub/ans h -m shell -a true", "cat a"),
    ),
    "ansible with an option behind the text": (
        "ansible h -m shell -a 'cat a' -b",
        ("ansible h -m shell -a true -b", "cat a"),
    ),
    "ansible with the module behind the text": (
        "sub/ans h -a 'cat a' -m shell",
        ("sub/ans h -a true -m shell", "cat a"),
    ),
    "a descriptor behind the text": ("ssh host 'cat a' 2>&1", ("ssh host true 2>&1", "cat a")),
    "a pipe into a text filter": (
        "ssh host 'cat a' 2>&1 | grep x | sort -u",
        ("ssh host true 2>&1 | grep x | sort -u", "cat a"),
    ),
    "a second statement": ("ssh host 'cat a'; cat b", ("ssh host true; cat b", "cat a")),
    "a chained statement": ("ssh host 'cat a' && cat b", ("ssh host true && cat b", "cat a")),
    "a file written": ("ssh host 'cat a' > b.txt", ("ssh host true > b.txt", "cat a")),
    "a file written and read by a program": (
        "ansible h -m shell -a 'cat a' > b.txt 2>&1; python3 read.py b.txt",
        ("ansible h -m shell -a true > b.txt 2>&1; python3 read.py b.txt", "cat a"),
    ),
    "an earlier statement": (
        "cd sub && ls; ssh host 'cat a'",
        ("cd sub && ls; ssh host true", "cat a"),
    ),
    "two of them": (
        "ssh one 'cat a'; ssh two 'cat b'",
        ("ssh one true; ssh two 'cat b'", "cat a"),
    ),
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
    "a pipe into a filter and a shell": "ssh host 'cat a' | sort | sh",
    "a pipe that reads named files": "ssh host 'cat a' | xargs cat",
    "a pipe into a loop": "ssh host 'cat a' | while read f; do cat $f; done",
    "a group piped into a shell": "{ ssh host 'cat a'; } | sh",
    "a file written and run by a shell": "ssh host 'cat a' > b; sh b",
    "a file written and sourced": "ssh host 'cat a' > b; . b",
    "a file written and run": "ssh host 'cat a' > b && chmod +x b && ./b",
    "a file written by a filter and run": "ssh host 'cat a' | sort > b && ./b",
    "a file written and run by a variable": "ssh host 'cat a' > $b; $b",
    "output handed to a shell": "ssh host 'cat a' > >(sh)",
    "a file read behind a pipe": "ssh host 'sh -s' 2>&1 < b.sh",
    "ansible with another module behind the text": "ansible h -a 'cat a' -m copy",
    "a pipe before it": "cat b | ssh host 'cat a'",
    "a substitution in an earlier statement": "x=$(cat b); ssh host 'cat a'",
    "a file read": "ssh host 'sh -s' < b.sh",
    "a heredoc": "ssh host 'sh -s' <<'E'\ncat a\nE",
    "a substitution": "echo $(ssh host 'cat a')",
    "a comment": "ssh host 'cat a' # b",
    "a program of another language": "python3 -c 'cat a'",
    "a script of another language": "python3 run.py 'cat a'",
    "a program with a path": "/usr/bin/grep 'cat a'",
    "a script read from standard input": "bash -s run.sh 'cat a'",
    "a shell option with a value": "bash -o pipefail run.sh 'cat a'",
    "a shell with nothing before the text": "bash -x 'cat a'",
    "ansible with another module": "ansible h -m copy -a 'src=a dest=b'",
    "ansible with a module glued on": "ansible h -mcopy -a 'src=a dest=b'",
    "ansible with a long module option": "ansible h --module-name=copy -a 'src=a dest=b'",
    "ansible with two modules": "ansible h -m shell -m copy -a 'src=a dest=b'",
    "ansible's extra variables": "ansible h -a uptime -e 'cat a'",
    "ansible with another module behind a flag": "ansible h -bm copy -a 'src=a dest=b'",
    "ansible with another collection's module": "ansible h -m x.y.shell -a 'cat a'",
    "an unknown program with that option alone": "sub/ans h -a 'cat a'",
    "an unknown program with another module": "sub/ans h -m copy -a 'src=a dest=b'",
}


@pytest.mark.parametrize(("command", "parts"), _SPLIT.values(), ids=_SPLIT.keys())
def test_the_remote_text_is_split_off(command: str, parts: tuple[str, str]) -> None:
    assert split_remote_command(command) == parts


@pytest.mark.parametrize("command", _WHOLE.values(), ids=_WHOLE.keys())
def test_every_other_command_is_left_whole(command: str) -> None:
    assert split_remote_command(command) is None


def test_every_text_of_a_command_is_split_off() -> None:
    command = "ssh one 'cat a' 2>&1; ssh two 'cat b' | sort"
    split = ("ssh one true 2>&1; ssh two true | sort", "cat a", "cat b")
    assert split_remote_commands(command) == split
    assert split_remote_commands("cat a") is None


def test_many_texts_end_the_splitting() -> None:
    parts = split_remote_commands("; ".join(["ssh host 'cat a'"] * 40))
    assert parts is not None
    assert "ssh host 'cat a'" in parts[0]
