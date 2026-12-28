"""Which added blocks repeat one further down in the same function."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.repeated_checks import repeated_calls

_CHECK = ('if [[ -z "$n" ]]; then', "stop now", "return 1", "fi")
_LOOP = ("for f in *; do", "cat it", "done")


def _lines(*texts: str) -> list[tuple[str, str]]:
    return [(text, text) for text in texts]


def _function(*body: str) -> tuple[str, ...]:
    return ("pick() {", "local n", "local f", *body, "}", "pick")


def _found(between: tuple[str, ...], block: tuple[str, ...] = _CHECK) -> dict[str, int]:
    before = _lines(*_function(*between, *block, "echo a"))
    edited = _lines(*_function(*block, *between, *block, "echo a"))
    return {text: times for (text, _), times in repeated_calls(before, edited).items()}


def test_the_call_of_a_repeated_block_is_named() -> None:
    assert _found(_LOOP) == {"stop now": 1}


@pytest.mark.parametrize(
    "between",
    [("f=a",), ("n2=a", "echo $n2"), ("read -r f",), ("grep -c a b > n.txt",), ("# cd b",)],
)
def test_what_nobody_else_sees_may_stand_between(between: tuple[str, ...]) -> None:
    assert _found(between) == {"stop now": 1}


@pytest.mark.parametrize(
    "between",
    [
        *(("cd b",), ("other",), (". a.sh",), ("eval a",), ("n=b",), ("IFS=,",), ("PATH=a",)),
        *(("for n in a b; do", "cat it", "done"), ("read n",), ("read -a f",), ("read",)),
        *(("(( f++ ))",), ("printf -v f a",), ("echo ${f:=a}",), ("f=$(b)",), ("unset f",)),
        *(("f[1]=a",), ("./b",), ("export f",), ("other=a", "other")),
    ],
    ids=" ".join,
)
def test_what_changes_more_may_not(between: tuple[str, ...]) -> None:
    assert _found(between) == {}


@pytest.mark.parametrize(
    "block",
    [
        ("if [[ -z $n ]]; then", "stop now", "fi"),
        ("if [[ -z $n ]]; then", "stop now", "return 1", "echo a", "fi"),
        ("if [[ -z $n ]]; then", "return 1", "else", "stop now", "fi"),
        ("if [[ -z $n ]]; then", "stop *", "return 1", "fi"),
        ("if [[ -z $n ]]; then", "stop $n", "return 1", "fi"),
        ("if [[ -z $n ]]; then", "stop > a", "return 1", "fi"),
        ("if [[ -z $n ]]; then", "cd now", "return 1", "fi"),
        ("if [[ -z $n ]]; then", "return 1", "fi"),
    ],
    ids=" ".join,
)
def test_a_block_that_may_stay_or_does_more_names_no_call(block: tuple[str, ...]) -> None:
    assert _found(_LOOP, block) == {}


def test_the_copy_has_to_stand_behind_in_the_same_function() -> None:
    other = ("other() {", *_CHECK, "}")
    before = _lines(*other, *_function(*_LOOP))
    assert not repeated_calls(before, _lines(*other, *_function(*_CHECK, *_LOOP)))

    before = _lines(*_function(*_CHECK, *_LOOP))
    assert not repeated_calls(before, _lines(*_function(*_CHECK, *_LOOP, *_CHECK, "cat it")))


def test_from_the_copy_on_the_function_has_to_stand_as_it_did() -> None:
    before = _lines(*_function(*_LOOP, *_CHECK, "echo a"))
    assert repeated_calls(before, _lines(*_function(*_CHECK, *_LOOP, *_CHECK, "echo a")))
    assert not repeated_calls(before, _lines(*_function(*_CHECK, *_LOOP, *_CHECK, "echo b")))


def test_a_value_that_is_named_outside_has_to_be_local() -> None:
    before = _function("g=a", *_CHECK)
    edited = _function(*_CHECK, "g=a", *_CHECK)
    assert repeated_calls(_lines(*before), _lines(*edited))
    assert not repeated_calls(_lines(*before, "echo $g"), _lines(*edited, "echo $g"))
    local = [_function("local g", *body) for body in (("g=a", *_CHECK), (*_CHECK, "g=a", *_CHECK))]
    assert repeated_calls(*(_lines(*script, "echo $g") for script in local))


@pytest.mark.parametrize(
    ("outside", "is_named"),
    [
        (("echo a",), True),
        (("if [[ $a =~ b ]]; then", 'echo "${BASH_REMATCH[0]}"', "fi"), True),
        (('echo "${BASH_REMATCH[0]}"',), False),
        (("if [[ $a =~ b ]]; then", "echo a", "else", 'echo "${BASH_REMATCH[0]}"', "fi"), False),
        (("if [[ $a =~ b ]]; then", "echo a", "fi", 'echo "${BASH_REMATCH[0]}"'), False),
        (("other() {", 'echo "${BASH_REMATCH[0]}"', "}"), False),
        (("[[ $a =~ b ]] && echo ${BASH_REMATCH[0]}",), True),
        (("[[ -n $a && $a =~ b ]]", "echo ${BASH_REMATCH[0]}"), False),
        (("[[ -z $a || $a =~ b ]] && echo ${BASH_REMATCH[0]}",), False),
        (("if [[ -n $a && $a =~ b ]]; then", "echo ${BASH_REMATCH[0]}", "fi"), True),
        (("if ! [[ -n $a && $a =~ b ]]; then", "echo ${BASH_REMATCH[0]}", "fi"), False),
        (("if [[ -z $a || $a =~ b ]]; then", "echo ${BASH_REMATCH[0]}", "fi"), False),
    ],
)
def test_a_match_between_is_not_read_outside(outside: tuple[str, ...], is_named: bool) -> None:
    between = ("if [[ $f =~ a ]]; then", "echo b", "fi")
    before = _function(*between, *_CHECK)
    edited = _function(*_CHECK, *between, *_CHECK)
    found = repeated_calls(_lines(*before, *outside), _lines(*edited, *outside))
    assert bool(found) is is_named


def test_a_script_that_may_reach_any_name_has_none() -> None:
    before, edited = _function(*_LOOP, *_CHECK), _function(*_CHECK, *_LOOP, *_CHECK)
    assert repeated_calls(_lines(*before), _lines(*edited))
    assert not repeated_calls(_lines(*before, "eval a"), _lines(*edited, "eval a"))
