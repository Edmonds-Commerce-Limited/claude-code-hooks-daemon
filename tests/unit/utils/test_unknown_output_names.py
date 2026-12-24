"""Which variable holds only what a tool prints (GitHub #965)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.unknown_output_names import (
    is_unknown_output,
    root_without_output,
    unknown_output_names,
)

_READ = 'grep -rn Word "$d"'


@pytest.mark.parametrize(
    "command",
    [
        f"d=$(go list -m example.org/mod); {_READ}",
        f'd="$(go list -m example.org/mod)"; {_READ}',
        f"d=$(go list -m -f '{{{{.Dir}}}}' example.org/mod@v1.2) && {_READ}",
        'bash -c \'set -euo pipefail; d=$(go list -m -f "{{.Dir}}" example.org/mod); '
        'grep -rn Word "$d"\'',
        "bash -c 'set -eu; d=$(mktemp -d); grep -rn Word \"${d}\"'",
        f"d=$( npm root -g 2>/dev/null )\n{_READ}\n",
        f"d=$(brew --prefix some-tool); {_READ}",
        'd=$(npm root -g); grep -rnE "foo|b.*r" "$d/pkg" --include=*.py 2>/dev/null | head -n 5',
        "d=$(npm root -g); grep -rn 'a;b' \"$d\" > found.txt 2>&1; git log --oneline -3; git diff",
        'd=$(go env GOROOT); echo "in"; ls "$d"; rg -n Word "$d/src" "$d/pkg"',
    ],
)
def test_the_output_of_a_tool_is_unknown(command: str) -> None:
    assert unknown_output_names(command) == {"d"}


@pytest.mark.parametrize(
    "text",
    [
        # Another value, or none.
        f"d=keys; {_READ}",
        f"d=$(echo keys); {_READ}",
        f"d=$(pwd); {_READ}",
        f"d=$( ./where.sh ); {_READ}",
        f"d=$(bash -c 'echo keys'); {_READ}",
        f"d=$(git rev-parse --show-toplevel); {_READ}",
        f"d=`npm root -g`; {_READ}",
        f'd=$("npm" root -g); {_READ}',
        # A folder of the project.
        f"d=$(npm root); {_READ}",
        f"d=$(pnpm root); {_READ}",
        f"d=$(npm prefix -g); {_READ}",
        f"d=$(go list -m); {_READ}",
        f"d=$(go list -m -f 'sub' example.org/mod); {_READ}",
        f"d=$(go list -m -f '{{{{.Dir}}}}/..' example.org/mod); {_READ}",
        f'd=$(go list -m -f "{{{{.Dir}}}}/../sub" example.org/mod); {_READ}',
        # Text joined to the call.
        f"d=$(npm root -g)/../keys; {_READ}",
        f'd=$(npm root -g)"/.."; {_READ}',
        f"d=$(npm root -g)'/..'; {_READ}",
        f'd="$(npm root -g)""/../sub"; {_READ}',
        f"d=\"$(npm root -g)\"'/..'; {_READ}",
        f"d=$(npm root -g; echo keys); {_READ}",
        # Something said before that decides what the call prints.
        f"export GOPATH=$PWD/sub; d=$(go env GOPATH); {_READ}",
        f"export GEM_HOME=$PWD/sub; d=$(gem env gemdir); {_READ}",
        f"GOPATH=sub d=$(go env GOPATH); {_READ}",
        f"HOME=$PWD; d=$(npm root -g); {_READ}",
        f"go env -w GOPATH=/x; d=$(go env GOPATH); {_READ}",
        f"npm config set prefix .; d=$(npm root -g); {_READ}",
        f"PATH+=:.; d=$(npm root -g); {_READ}",
        f"read PATH <<< .; d=$(npm root -g); {_READ}",
        f"npm() {{ echo keys; }}; d=$(npm root -g); {_READ}",
        f"function npm {{ echo keys; }}; d=$(npm root -g); {_READ}",
        f"alias npm='echo keys'; d=$(npm root -g); {_READ}",
        f". ./names; d=$(npm root -g); {_READ}",
        # The variable gets another value after it.
        f"d=$(npm root -g); d=keys; {_READ}",
        f"d=$(npm root -g); d=keys {_READ}",
        f"d=$(npm root -g); d+=/x; {_READ}",
        f"d=$(npm root -g); read d < list; {_READ}",
        f"d=$(npm root -g); read -rad <<< keys; {_READ}",
        f"d=$(npm root -g); printf -vd keys; {_READ}",
        f"d=$(npm root -g); for d in keys; do {_READ}; done",
        f"d=$(npm root -g); eval d=keys; {_READ}",
        f'd=$(brew --prefix nope 2>/dev/null); : "${{d:=sub}}"; {_READ}',
        f'd=$(npm root -g); echo "${{d:=sub}}"; {_READ}',
        f"d=$(npm root -g); echo $((d=1)); {_READ}",
        # Without quotes an empty value is no word, and the reader takes the current folder.
        "d=$(go env GOROOT); grep -rn Word $d",
        "d=$(go env GOROOT); grep -rn Word ${d}",
        'd=$(go env GOROOT); git -C "$d" grep Word',
        'd=$(go env GOROOT); git diff "$d"',
        # The variable is only a part of the place that is read.
        'd=$(npm root -g); grep -rn Word "$d"/..',
        "d=$(npm root -g); grep -rn Word \"$d\"'/..'",
        'd=$(npm root -g); grep -rn Word "$d""/.."',
        'd=$(npm root -g); grep -rn Word "$d/*"',
        'd=$(npm root -g); grep -rn Word "${d%/*}"',
        'd=$(npm root -g); grep -rn Word "${d:0:0}."',
        'd=$(npm root -g); grep -rn Word "$dx"',
        'd=$(npm root -g); grep -rn Word "$d" $(echo keys)',
        'd=$(npm root -g); grep -rn Word "$d" "$e"',
        # Nothing reads it, or something not listed does.
        "d=$(npm root -g)",
        'd=$(npm root -g); cd "$d"; grep -rn Word .',
        'd=$(npm root -g); find "$d" -exec cat keys {} +',
        'd=$(npm root -g); sh -c "grep -rn Word $d"',
        'd=$(npm root -g); (grep -rn Word "$d")',
        "bash -c 'd=$(npm root -g); grep -rn Word \"$d\"' _ keys",
        "bash -lc 'd=$(npm root -g); grep -rn Word \"$d\"'",
        "x=1; bash -c 'd=$(npm root -g); grep -rn Word \"$d\"'",
    ],
)
def test_any_other_command_has_no_such_variable(text: str) -> None:
    assert unknown_output_names(text) == frozenset()


@pytest.mark.parametrize("name", ["REPLY", "PWD", "OLDPWD", "OPTARG", "MAPFILE", "COPROC", "_"])
def test_a_name_that_bash_sets_is_never_taken(name: str) -> None:
    command = f'{name}=$(mktemp -d); grep -rn Word "${name}"'
    assert unknown_output_names(command) == frozenset()


@pytest.mark.parametrize("root", ["$d", "${d}", "$d/a/b.c", "${d}/a-b"])
def test_the_variable_or_a_plain_path_below_it_is_such_a_root(root: str) -> None:
    assert is_unknown_output(root, frozenset({"d"}))


@pytest.mark.parametrize(
    "root",
    [
        "d",
        "$e",
        "$d/",
        "$d/..",
        "$d/.",
        "$d/./x",
        "$d/../keys",
        "$d$d",
        "a/$d",
        "${d%x}",
        "$d/*",
        "$d/$e",
        "$da",
    ],
)
def test_any_other_root_is_not(root: str) -> None:
    assert not is_unknown_output(root, frozenset({"d"}))


@pytest.mark.parametrize(
    ("root", "expected"), [("$d", None), ("${d}", None), ("$d/x", "/x"), ("${d}/x/y", "/x/y")]
)
def test_without_output_the_path_below_is_absolute(root: str, expected: str | None) -> None:
    assert root_without_output(root) == expected


@pytest.mark.parametrize(
    "tail",
    [
        "; ls x" * 30_000,
        "; grep " + "a " * 60_000,
        "; grep " + "a" * 100_000 + " (",
        '; grep "' + "a\\" * 50_000,
        "; grep " + "'a' " * 30_000 + "$(",
        " " * 100_000,
        "; ls" * 1_000 + "\n" * 100_000 + "(",
    ],
    ids=["commands", "words", "long-word", "open-quote", "quoted-words", "blanks", "newlines"],
)
def test_a_long_command_is_read_in_time(tail: str) -> None:
    started = time.monotonic()
    unknown_output_names("d=$(npm root -g)" + tail)
    assert time.monotonic() - started < 2
