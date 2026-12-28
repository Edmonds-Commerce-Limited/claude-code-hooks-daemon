"""Which lines an Edit adds to a script, and whether they leave the lines that stay as they were."""

import pytest

from claude_code_hooks_daemon.utils.added_checks import lines_added_beside
from claude_code_hooks_daemon.utils.printing_functions import Line


def _lines(text: str) -> list[Line]:
    return [(line.strip(), line.strip()) for line in text.split("\n") if line.strip()]


_BEFORE = "a\ncd b\nc\n"


@pytest.mark.parametrize(
    ("before", "edited", "added"),
    [
        (_BEFORE, _BEFORE, []),
        (_BEFORE, "echo x\n" + _BEFORE, ["echo x"]),
        (_BEFORE, "c\ncd b\na\n", []),
        (_BEFORE, "if x; then\necho x\nfi\n" + _BEFORE, ["echo x", "fi", "if x; then"]),
        (_BEFORE, "if x; then echo x; fi\n" + _BEFORE, ["if x; then echo x; fi"]),
        (
            "if x; then\nc\nfi\n",
            "if x; then\necho x\nfi\nif x; then\nc\nfi\n",
            ["echo x", "fi", "if x; then"],
        ),
        (
            _BEFORE,
            "if x; then\nif y; then\necho x\nfi\nfi\n" + _BEFORE,
            ["echo x", "fi", "fi", "if x; then", "if y; then"],
        ),
        (_BEFORE, "x ||\nreturn 1\na\n", ["x || return 1"]),
        (_BEFORE, "a\nx &&\ncd b\nc\n", ["x && cd b"]),
        (_BEFORE, "a\nx ||\n# why\ncd b\nc\n", ["x || cd b"]),
        ("a\ny ||\ncd b\nc\n", "a\ny ||\necho x\ncd b\nc\n", ["cd b", "y || echo x"]),
        ("f() {\na\n}\ncd b\n", "f() {\nx || return 1\na\n}\ncd b\n", ["x || return 1"]),
        ("cd b\na\n", "cd b\nx || return 1\na\n", ["x || return 1"]),
        ("a\ncd b\n", "x || exit 1\na\ncd b\n", ["x || exit 1"]),
        (
            "for i in 1; do\ncd b\ndone\nfor i in 1 2; do\na\ndone\n",
            "for i in 1; do\ncd b\ndone\nfor i in 1 2; do\nx || break\na\ndone\n",
            ["x || break"],
        ),
        (
            "f() {\nx || return 1\ncd b\n}\ng() {\na\n}\n",
            "f() {\nx || return 1\ncd b\n}\ng() {\nx || return 1\na\n}\n",
            ["x || return 1"],
        ),
    ],
)
def test_the_added_lines_are_named(before: str, edited: str, added: list[str]) -> None:
    found = lines_added_beside(_lines(before), _lines(edited))
    assert found is not None
    assert sorted(text for text, _ in found.elements()) == added


@pytest.mark.parametrize(
    ("before", "edited"),
    [
        (_BEFORE, "a\nif x; then\ncd b\nfi\nc\n"),
        (_BEFORE, "a\nif x; then\ncd b\nelse\necho x\nfi\nc\n"),
        (_BEFORE, "a\nif x; then\necho x\nelse\ncd b\nfi\nc\n"),
        (_BEFORE, "a\nif x; then\necho x\nif y; then\ncd b\nfi\nfi\nc\n"),
        ("if x; then\ncd b\nfi\nc\n", "if x; then\necho x\nelse\ncd b\nfi\nc\n"),
        ("if x; then\ncd b\nfi\nc\n", "if x; then\necho x\nelif y; then\ncd b\nfi\nc\n"),
        ("if x; then\na\nfi\ncd b\nc\n", "if x; then\na\nfi\nif x; then\ncd b\nfi\nc\n"),
        (
            "if x; then\necho a\nfi\ncd b\nc\n",
            "if x; then\necho a\nfi\nif x; then\ncd b\necho a\nfi\nc\n",
        ),
        ("f() {\na\ncd b\n}\nf\nc\n", "f() {\nx || return 0\na\ncd b\n}\nf\nc\n"),
        ("f() {\na\ncd b\n}\nf\nc\n", "f() {\nif x; then\nreturn 0\nfi\na\ncd b\n}\nf\nc\n"),
        ("f() {\na\npushd b\n}\nf\nc\n", "f() {\nx || return 0\na\npushd b\n}\nf\nc\n"),
        (
            "g() {\ncd b\n}\nf() {\na\ng\n}\nf\nc\n",
            "g() {\ncd b\n}\nf() {\nx || return 0\na\ng\n}\nf\nc\n",
        ),
        (
            "g() { cd b; }\nh() { g; }\nf() {\nh\n}\nc\n",
            "g() { cd b; }\nh() { g; }\nf() {\nx || return 0\nh\n}\nc\n",
        ),
        ("f() {\n{\na\n}\ncd b\n}\nf\nc\n", "f() {\n{\nx || return 0\na\n}\ncd b\n}\nf\nc\n"),
        (
            "for i in 1 2; do\na\ncd b\ndone\nc\n",
            "for i in 1 2; do\nx || continue\na\ncd b\ndone\nc\n",
        ),
        (
            "for i in 1 2; do\na\ncd b\ndone\nc\n",
            "for i in 1 2; do\nx && break\na\ncd b\ndone\nc\n",
        ),
        (
            "for i in 1 2; do\ncd b\na\ndone\nc\n",
            "for i in 1 2; do\ncd b\nx || break\na\ndone\nc\n",
        ),
        (
            "f() {\nwhile a\ndo\ncd b\nfor i in 1; do\na\ndone\ndone\n}\nc\n",
            "f() {\nwhile a\ndo\ncd b\nfor i in 1; do\nx || return 0\na\ndone\ndone\n}\nc\n",
        ),
        ("if x; then\na\nfi\n", "if x; then\na\nelse\necho x\nfi\n"),
        ("a\nset -f\nc\n", "x || return 0\na\nset -f\nc\n"),
        ("a\n. ./b.sh\nc\n", "x || return 0\na\n. ./b.sh\nc\n"),
        ("f() {\na\n}\n}\ncd b\n", "f() {\nx || return 0\na\n}\n}\ncd b\n"),
    ],
)
def test_lines_that_change_what_the_others_do_are_not_named(before: str, edited: str) -> None:
    assert lines_added_beside(_lines(before), _lines(edited)) is None


def test_a_word_in_a_text_opens_no_block() -> None:
    line = ('echo "a; if b"', "echo")
    assert lines_added_beside([("a", "a")], [line, ("a", "a")]) == {line: 1}
