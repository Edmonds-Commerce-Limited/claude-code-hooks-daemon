"""Which plain values of a shell script may stand anywhere in it (GitHub #1227)."""

import pytest

from claude_code_hooks_daemon.utils.printing_functions import Line
from claude_code_hooks_daemon.utils.value_order import free_lines, reaches_any_name


def _lines(text: str) -> list[Line]:
    return [(line.strip(), line.strip()) for line in text.split("\n") if line.strip()]


def _free(before: str, edited: str) -> set[str]:
    old, new = ({("", 0): _lines(text)} for text in (before, edited))
    return set(free_lines(old, new, lambda line: not line[1].startswith("echo ")))


@pytest.mark.parametrize(
    ("before", "edited", "free"),
    [
        ("n=1\na\n", "a\n", {"n=1"}),
        ("local n m\na\n", "a\n", {"local n m"}),
        ("local n=1\na\n", "a\n", {"local n=1"}),
        ("export N=1\na\n", "a\n", {"export N=1"}),
        ("n=1\na\nb $n\n", "a\nn=1\nb $n\n", {"n=1"}),
        ("n=1\necho $n\na\n", "echo $n\na\nn=1\n", {"n=1"}),
        ("n=1\nm=$n\na\n", "a\n", {"n=1", "m=$n"}),
        ("n=1\nm=$n\na\nb $m\n", "a\nn=1\nm=$n\nb $m\n", {"n=1", "m=$n"}),
        ("n=1\ncase k in\nx) a ;;\nesac\nb $n\n", "case k in\nx) a ;;\nesac\nn=1\nb $n\n", {"n=1"}),
        ("n=1\na\nb $n\n", "a\nn=1\nb $n\nc $n\n", {"n=1"}),
    ],
)
def test_a_value_that_each_line_still_has_is_free(before: str, edited: str, free: set[str]) -> None:
    assert _free(before, edited) == free


@pytest.mark.parametrize(
    ("before", "edited"),
    [
        ("n=1\na $n\n", "a $n\nn=1\n"),
        ("n=1\na $n\n", "a $n\n"),
        ("n=1\na 'n'\n", "a 'n'\n"),
        ("n=1\nn=2\na $n\n", "n=2\nn=1\na $n\n"),
        ("n=1\nm=$n\nl=$m\na $l\n", "l=$m\nm=$n\nn=1\na $l\n"),
        ("n=1\nm=$n\na $m\n", "m=$n\nn=1\na $m\n"),
        ("IFS=1\na\n", "a\n"),
        ("GIT_DIR=1\na\n", "a\n"),
        ("n=$_\na\n", "a\n"),
        ("n=$(b)\na\n", "a\n"),
        ("declare n=1\na\n", "a\n"),
        ("export N=1\n./b\n", "./b\n"),
        ("export N=1\nbash b\n", "bash b\n"),
        ("export N=1\nk=1 ./b\n", "k=1 ./b\n"),
        ("export N=1\nsudo ./b\n", "sudo ./b\n"),
        ('export N=1\n"$k"\n', '"$k"\n'),
        ("N=1\n./b\n", "./b\n"),
        ("export N\nN=1\na\n", "export N\na\n"),
        ("echo b \\\nn=1\na\n", "echo b \\\na\n"),
        ("n=1\nif t; then\na\nfi\nb $n\n", "if t; then\nn=1\na\nfi\nb $n\n"),
        ("n=1\nif t; then\na\nelse\nc\nfi\nb $n\n", "if t; then\na\nelse\nn=1\nc\nfi\nb $n\n"),
        (
            "case k in\nx) n=1\na ;;\ny) c ;;\nesac\nb $n\n",
            "case k in\nx) a ;;\ny) n=1\nc ;;\nesac\nb $n\n",
        ),
        ("n=1\n[[ k ]] || return 1\nb $n\n", "[[ k ]] || return 1\nn=1\nb $n\n"),
        ("(\na\n)\nn=1\nb $n\n", "(\nn=1\na\n)\nb $n\n"),
        (
            "while t; do\nn=1\n[[ k ]] && continue\na\ndone\nb $n\n",
            "while t; do\n[[ k ]] && continue\nn=1\na\ndone\nb $n\n",
        ),
        (
            "if t; then\nn=1\nfi\na\nif t; then\nc\nfi\nb $n\n",
            "if t; then\nfi\na\nif t; then\nn=1\nc\nfi\nb $n\n",
        ),
    ],
)
def test_any_other_value_is_not(before: str, edited: str) -> None:
    assert _free(before, edited) == set()


def test_a_name_that_two_functions_know_is_not_free() -> None:
    before = {("", 0): _lines("n=1\nf\n"), ("f", 0): _lines("a $n\n")}
    edited = {("", 0): _lines("f\nn=1\n"), ("f", 0): _lines("a $n\n")}
    assert free_lines(before, edited, lambda _: True) == frozenset()


@pytest.mark.parametrize(
    "line",
    [
        *('eval "$k"', "source b", ". ./b", "a; . b", "trap a EXIT", "set -a", "set -o allexport"),
        *("n=${!k}", "declare -n n=k", "local -i n", "typeset -g -u n"),
        *('declare "$1"', 'read -r "$1"', 'printf -v "$1" b', "set -e; set -u -a", "set b -a"),
    ],
)
def test_a_script_that_may_reach_a_name_without_writing_it_is_known(line: str) -> None:
    assert reaches_any_name(_lines(f"a\n{line}\n"))


@pytest.mark.parametrize(
    "line",
    [
        "set -euo pipefail",
        "local n",
        "a ./b",
        "# eval",
        "n=${k}",
        'read -rp "$k" n',
        "set -e; b -a",
    ],
)
def test_an_ordinary_line_reaches_no_other_name(line: str) -> None:
    assert not reaches_any_name(_lines(line))
