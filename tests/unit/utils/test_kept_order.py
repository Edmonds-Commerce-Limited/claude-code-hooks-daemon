"""Whether each line that may read keeps what ran in front of it (GitHub #1227)."""

import pytest

from claude_code_hooks_daemon.utils.kept_order import checks_moved_in_front
from claude_code_hooks_daemon.utils.printing_functions import Line


def _lines(text: str) -> list[Line]:
    return [(line.strip(), line.strip()) for line in text.split("\n") if line.strip()]


def _moved(before: str, edited: str) -> list[str] | None:
    old, new = _lines(before), _lines(edited)
    found = checks_moved_in_front(old, new)
    return None if found is None else sorted(text for text, _ in found.elements())


_CHECK = "[[ -n $n ]] || return 1\n"


@pytest.mark.parametrize(
    ("before", "edited", "moved"),
    [
        ("a\nb\n", "b\na\n", []),
        ("a\ncd x\n", "a\n", []),
        ("a\nn=1\nm=2\n", "a\nm=2\nn=1\n", []),
        (f"a\n{_CHECK}", f"{_CHECK}a\n", [_CHECK.strip()]),
        ("a\n", f"{_CHECK}a\n", [_CHECK.strip()]),
        ("f() {\na\n}\ncd x\nf\n", "cd x\nf() {\na\n}\nf\n", []),
        ("f() {\na\n}\nf() {\nb\n}\n", "f() {\na\n}\nf() {\nb\n}\n\n", []),
        ("cd x\na\n", "cd x\nif t; then\nreturn 1\nfi\na\n", ["fi", "if t; then", "return 1"]),
        ("while t; do\na\nb\ndone\n", "while t; do\nb\na\ndone\n", []),
        ("# cd x\na\n", "a\n# cd x\n", []),
        ("cat a |\ngrep b\nc\n", "c\ncat a |\ngrep b\n", []),
        ("case $n in\nx) a ;;\nesac\nb\nc\n", "case $n in\nx) a ;;\nesac\nc\nb\n", []),
    ],
)
def test_what_stands_in_front_of_a_read_now_is_named(
    before: str, edited: str, moved: list[str]
) -> None:
    assert _moved(before, edited) == moved


@pytest.mark.parametrize(
    ("before", "edited"),
    [
        ("cd x\na\n", "a\ncd x\n"),
        ("cd x\na\n", "a\n"),
        ("n=1\na\n", "a\nn=1\n"),
        ("read -r n\na\n", "a\nread -r n\n"),
        ("n=1\nm=2\na\n", "m=2\na\n"),
        (f"{_CHECK}a\n", f"a\n{_CHECK}"),
        ("if t; then\na\nfi\nb\n", "if t; then\nfi\na\nb\n"),
        ("if t; then\na\nelse\nb\nfi\n", "if t; then\nb\nelse\na\nfi\n"),
        ("f() {\ncd x\n}\nf\na\n", "f() {\ncd x\n}\na\nf\n"),
        ("f() {\ncd x\ncd y\n}\nf\na\n", "f() {\ncd y\ncd x\n}\nf\na\n"),
        ("f() {\ncd x\n}\ng() {\nf\n}\ng\na\n", "f() {\ncd x\n}\ng() {\nf\n}\na\ng\n"),
        ("f() {\na\n}\nf\n", "f\nf() {\na\n}\n"),
        ("f() {\na\n}\nf() {\nb\n}\n", "f() {\nb\n}\nf() {\na\n}\n"),
        ("trap a EXIT\ncd x\ncd y\n", "trap a EXIT\ncd y\ncd x\n"),
        (f"f() {{\na\ncd x\n{_CHECK}}}\nf\nb\n", f"f() {{\n{_CHECK}a\ncd x\n}}\nf\nb\n"),
        ("case $n in\nx) a ;;\ny) b ;;\nesac\n", "case $n in\ny) b ;;\nx) a ;;\nesac\n"),
        ("cd x |\na\nb\n", "b\ncd x |\na\n"),
        ("if t; then\na\nelse\nn=1\nfi\n", "if t; then\nelse\nn=1\na\nfi\n"),
    ],
)
def test_a_read_that_lost_its_place_is_not_vouched_for(before: str, edited: str) -> None:
    assert _moved(before, edited) is None


def test_a_line_put_in_front_of_a_read_in_a_loop_is_named() -> None:
    before, edited = "while t; do\na\ncd x\ndone\n", "while t; do\ncd x\na\ndone\n"
    assert _moved(before, edited) == ["cd x"]
