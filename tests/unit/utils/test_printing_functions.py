"""Which functions of a shell script are written out as one plain body (GitHub #1203)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.printing_functions import function_bodies
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted


def _bodies(script: str) -> dict[str, list[str]]:
    code = mask_quoted(script, keep_double=False)
    lines = []
    start = 0
    for text in script.split("\n"):
        # By position: a line break in a quoted text is blanked in the code as well.
        lines.append((text.strip(), code[start : start + len(text)].strip()))
        start += len(text) + 1
    return {name: [text for text, _ in body] for name, body in function_bodies(lines).items()}


@pytest.mark.parametrize(
    "script",
    [
        'fail() { echo "$1" >&2; }',
        'fail () { echo "$1" >&2; }',
        'function fail { echo "$1" >&2; }',
        'function fail() { echo "$1" >&2; }',
        '  fail() { echo "$1" >&2;   }  ',
    ],
)
def test_a_body_on_one_line(script: str) -> None:
    assert _bodies(script) == {"fail": ['echo "$1" >&2;']}


def test_a_body_on_lines_of_its_own() -> None:
    script = 'fail() {\n  echo "}" >&2\n\n  # why\n  return 1\n}\necho after\n'
    assert _bodies(script) == {"fail": ['echo "}" >&2', "", "# why", "return 1"]}


def test_another_name_taken_away() -> None:
    assert _bodies("fail() { echo a; }\nunset n; unset -f other") == {"fail": ["echo a;"]}


def test_two_functions() -> None:
    assert _bodies("a() { echo a; }\nb() {\necho b\n}") == {"a": ["echo a;"], "b": ["echo b"]}


@pytest.mark.parametrize(
    "script",
    [
        "fail() { echo a; }\nfail() { echo b; }",
        "fail() { echo a; }\nfunction fail { echo b; }",
        "fail() { echo a; }\ntrue; fail() { echo b; }",
        "fail() { echo a; }\nunset -f fail",
        "fail() { echo a; }\nunset $n",
        "true; fail() { echo a; }",
        "fail()\n{\necho a\n}",
        "fail() ( echo a )",
        "fail() {\necho a\n",
        "fail() { echo a; } > b",
        "fail() { echo a; }; cat b",
        "fail() {\necho a\n} | cat",
        "fail() {\necho a",
        "fail() { echo a",
        "# fail() { echo a; }",
        "note='\nfail() { echo a; }\n'",
        "echo a",
    ],
)
def test_no_body_that_is_not_plain_and_the_only_one(script: str) -> None:
    assert _bodies(script) == {}


def test_a_comment_that_names_it_is_no_second_one() -> None:
    assert _bodies("# fail() prints\nfail() { echo a; }") == {"fail": ["echo a;"]}


def test_one_inside_another_is_part_of_the_body() -> None:
    """The caller judges the body, and a line that defines a function is no plain line."""
    assert _bodies("a() {\nb() { echo b; }\n}") == {"a": ["b() { echo b; }"]}
