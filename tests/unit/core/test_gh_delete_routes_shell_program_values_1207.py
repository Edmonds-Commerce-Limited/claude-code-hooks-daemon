"""GitHub #1207: a value the command itself gives to a ``bash -c`` program is read there.

A delete whose option and path stand in one variable, in one argument or in all arguments of
the program was allowed. A value the command does not show still says nothing about a delete.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteUnreadable,
    gh_delete_routes,
    names_a_gh_delete,
)

_REF = "repos/O/R/git/refs/heads/b"
_DELETE = f"-X DELETE {_REF}"

_DELETES = [
    f"bash -c 'p=\"{_DELETE}\"; gh api $p'",
    f"bash -c 'p=\"{_DELETE}\"; gh api ${{p}}; p=x'",
    f"bash -c 'gh api $1' _ '{_DELETE}'",
    f"bash -c 'gh api ${{1}}' _ '{_DELETE}'",
    f"bash -c 'gh api \"$@\"' _ {_DELETE}",
    f"bash -c 'gh api $*' _ {_DELETE}",
    f"bash -c 'gh api $@' _ '{_DELETE}'",
    f"bash -c 'gh api repos/O/R -f $1' _ 'body=a {_DELETE}'",
    f"bash -c 'gh api $0' '{_DELETE}'",
    f"/bin/bash -ec 'gh api $1' _ '{_DELETE}'; echo done",
    f"bash -o pipefail -c 'gh api $1' _ '{_DELETE}'",
    f"timeout 5 sh -c 'gh api $1' _ '{_DELETE}'",
    f"p='{_DELETE}' bash -c 'gh api $p'",
    f"p='{_DELETE}'; export p; bash -c 'gh api $p'",
    f"env p='{_DELETE}' bash -c 'gh api $p'",
    f"p='{_REF}' bash -c 'm=\"-X DELETE\"; gh api $m $p'",
    f"bash -c 'gh api $1 $2' _ '-X DELETE' {_REF}",
    f"bash -c 'a=\"{_DELETE}\"; b=$a; gh api $b'",
    f"a='{_DELETE}'; b=$a bash -c 'gh api $b'",
    f"bash -c 'b=$1; gh api $b' _ '{_DELETE}'",
    f"bash -c 'a={_REF}; b=\"-X DELETE $a\"; gh api $b'",
    "bash -c 'gh api $1' _ '-X DELETE repos/O/R/git/refs/heads/'\"$b\"",
    f"echo a && bash -c 'gh api $1' _ '-X PATCH {_REF} -f sha=1'",
    f"bash -c 'timeout 60 gh api \"$@\"' _ {_DELETE}",
    f"bash -c 'env X=1 gh api \"$@\"' _ {_DELETE}",
    f"bash -c 'command gh api \"$@\"' _ {_DELETE}",
    f"bash -c '/usr/bin/gh api \"$@\"' _ {_DELETE}",
    f"bash -c 'X=1 gh api \"$@\"' _ {_DELETE}",
]

_NO_DELETES = [
    "bash -c 'gh api $p'",
    "bash -c 'gh api $1' _ \"$p\"",
    "bash -c 'gh api \"$@\"' _ repos/O/R",
    "bash -c 'gh api $1' _ repos/O/R/pulls/5",
    f"bash -c 'gh api $1' _ {_REF}",
    "bash -c 'p=\"repos/O/R --jq .x\"; gh api $p'",
    f"bash -c 'gh api $2' _ '{_DELETE}' repos/O/R",
    f"bash -c 'p=\"{_DELETE}\"; p=repos/O/R; gh api $p'",
    f"bash -c 'gh issue comment 5 --body $1' _ '{_DELETE}'",
    f"bash -c 'gh issue comment 5 --body \"$1\"' _ 'use {_DELETE}'",
    f"bash -c 'gh api \"$@\"' _ repos/O/R/issues -f 'body=use {_DELETE}'",
    f"p={_REF} bash -c 'gh api $p'",
    f"env p='{_REF} --jq .object' bash -c 'gh api $p'",
    f"bash -c 'a={_REF}; b=$a; gh api $b'",
    f"bash -c 'b=$1; gh api $b' _ {_REF}",
    f"bash -c 'echo \"$1\"; gh api $2' _ '{_DELETE}' repos/O/R",
    f"p='{_DELETE}' bash -c 'p=repos/O/R; gh api $p'",
    f"a='{_DELETE}'; bash -c 'b=$c; gh api $b'",
    "bash -c 'timeout 60 gh api \"$@\"' _ repos/O/R",
    "bash -c 'env X=1 gh api \"$@\"' _ repos/O/R",
    "bash -c 'command gh api \"$@\"' _ repos/O/R",
    "bash -c '/usr/bin/gh api \"$@\"' _ repos/O/R",
]

_VALUE_IN_THE_SAME_COMMAND = [
    f"export p='{_DELETE}'; bash -c 'gh api $p'",
    f"export p='{_REF} -X DELETE'; bash -c 'gh api $p'",
    f"export p='{_DELETE}'\nbash -c 'gh api $p'",
    f"declare -x p='{_DELETE}'; bash -c 'gh api $p'",
    f"export m=DELETE; bash -c 'gh api -X $m {_REF}'",
    f"export m=DELETE; export r={_REF}; bash -c 'gh api -X $m $r'",
    f"ssh h \"p='{_DELETE}'; gh api \\$p\"",
    f"ssh h 'gh api {_DELETE}'",
]
_BRANCH_ADDRESS_WITH_AN_UNKNOWN_METHOD = [
    f"bash -c 'gh api -X $m {_REF}'",
    f"ssh h 'gh api -X $m {_REF}'",
]
_NEITHER_A_VALUE_NOR_A_BRANCH_ADDRESS = [
    "p=x; bash -c 'gh api $p'",
    "bash -c 'gh api -X $m $r'",
    "export p=\"$(cat f)\"; bash -c 'gh api $p'",
    "ssh h 'gh api $p'",
]


@pytest.mark.parametrize("command", _DELETES)
def test_a_delete_the_command_shows_is_refused(command: str) -> None:
    assert names_a_gh_delete(command) is True
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)


@pytest.mark.parametrize("command", _VALUE_IN_THE_SAME_COMMAND)
def test_a_delete_whose_value_stands_in_the_same_command_is_refused(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("command", _BRANCH_ADDRESS_WITH_AN_UNKNOWN_METHOD)
def test_a_branch_address_with_an_unknown_method_is_refused(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("command", _NEITHER_A_VALUE_NOR_A_BRANCH_ADDRESS)
def test_a_call_that_shows_neither_a_value_nor_a_branch_address_is_allowed(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _NO_DELETES)
def test_an_unknown_or_harmless_value_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


def test_a_value_that_grows_with_every_step_is_judged() -> None:
    doubling = "; ".join(['p="$p $p"'] * 60)
    assert names_a_gh_delete(f"bash -c 'p=\"{_DELETE}\"; {doubling}; gh api $p'") in (True, False)


def test_many_programs_and_values_are_judged() -> None:
    command = "echo DELETE; " + "; ".join(["bash -c 'p=a; gh api $p; gh api $1' _ b"] * 200)
    assert names_a_gh_delete(command) is False
    assert names_a_gh_delete(f"{command}; {_DELETES[0]}") is True
