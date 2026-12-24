"""Which variables hold only what a command prints (GitHub #965)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.unknown_output_names import (
    is_unknown_output,
    unknown_output_names,
)


@pytest.mark.parametrize(
    "command",
    [
        'd=$(go list -m example.org/mod); grep -rn Word "$d"',
        'd="$(go list -m example.org/mod)"; grep -rn Word "$d"',
        "bash -c 'set -eu; d=$(mktemp -d); grep -rn Word \"${d}\"'",
        "d=$(npm root); d=$(npm root -g); grep -rn Word $d/pkg",
        "d=$( npm root 2>/dev/null ); grep -rn Word $d",
        "d=$(go list -m -f '{{.Dir}}' example.org/mod@v1.2); grep -rn Word $d",
        "d=$(go env GOROOT) && grep -rn Word $d",
        "d=$(brew --prefix some-tool); grep -rn Word $d",
        "export d=$(npm root); grep -rn Word $d",
    ],
)
def test_the_output_of_a_command_that_says_nothing_is_unknown(command: str) -> None:
    assert unknown_output_names(command) == {"d"}


@pytest.mark.parametrize(
    "command",
    [
        "grep -rn Word $d",
        "d=keys; grep -rn Word $d",
        "d=$(echo keys); grep -rn Word $d",
        "d=$(pwd); grep -rn Word $d",
        "d=$(cd keys && npm root); grep -rn Word $d",
        "d=$(git rev-parse --show-toplevel); grep -rn Word $d",
        "d=$(/usr/bin/find . -name keys); grep -rn Word $d",
        "d=$(npm root)/../keys; d=keys; grep -rn Word $d",
        "d=$(npm root); d=keys; grep -rn Word $d",
        "d=$(npm root); read d < list; grep -rn Word $d",
        "d=$(npm root); for d in keys; do grep -rn Word $d; done",
        "d=$(npm root); printf -v d keys; grep -rn Word $d",
        "d=$(npm root); printf -vd keys; grep -rn Word $d",
        "d=$(npm root); read -rad <<< keys; grep -rn Word $d",
        "d=$(npm root); d+=/x; grep -rn Word $d",
        "d=$( ./where.sh ); grep -rn Word $d",
        "d=$(awk 'BEGIN { print \"keys\" }'); grep -rn Word $d",
        "d=$(bash -c 'echo keys'); grep -rn Word $d",
        "d=$(npm prefix); grep -rn Word $d",
        "d=$(npm exec echo keys); grep -rn Word $d",
        "d=$(go list -m); grep -rn Word $d",
        "d=$(go list -m -f '{{.Dir}}'); grep -rn Word $d",
        "d=$(npm root; echo keys); grep -rn Word $d",
        "d=$(npm root)/../keys; grep -rn Word $d",
        "d=$(npm root)$(echo /../keys); grep -rn Word $d",
        "npm() { echo keys; }; d=$(npm root); grep -rn Word $d",
        "function npm { echo keys; }; d=$(npm root); grep -rn Word $d",
        "alias npm='echo keys'; d=$(npm root); grep -rn Word $d",
        "PATH=.; d=$(npm root); grep -rn Word $d",
        "d=`npm root`; grep -rn Word $d",
        "d=$($tool); grep -rn Word $d",
        'd=$("echo" keys); grep -rn Word $d',
    ],
)
def test_a_name_with_any_other_value_is_not(command: str) -> None:
    assert unknown_output_names(command) == frozenset()


@pytest.mark.parametrize("root", ["$d", "${d}", "$d/a/b.c", "${d}/a-b"])
def test_the_variable_or_a_plain_path_below_it_is_such_a_root(root: str) -> None:
    assert is_unknown_output(root, frozenset({"d"}))


@pytest.mark.parametrize(
    "root", ["d", "$e", "$d/..", "$d/../keys", "$d$d", "a/$d", "${d%x}", "$d/*", "$d/$e", "$da"]
)
def test_any_other_root_is_not(root: str) -> None:
    assert not is_unknown_output(root, frozenset({"d"}))


def test_a_long_command_is_read_in_time() -> None:
    command = "".join(f"d{n}=$(npm root); ls $d{n}\n" for n in range(10_000)) + "a" * 100_000
    started = time.monotonic()
    assert len(unknown_output_names(command)) == 10_000
    assert time.monotonic() - started < 2
