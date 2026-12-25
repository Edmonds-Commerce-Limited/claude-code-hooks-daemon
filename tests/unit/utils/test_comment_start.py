"""Which ``#`` at a word's start is text to bash, not a comment (GitHub #984, #1171)."""

import time

import pytest

from claude_code_hooks_daemon.utils.comment_start import hashes_that_are_text
from tests.load_scaling import scaled_seconds


def _marked(text: str) -> str:
    """``text`` with every ``#`` that is text written as ``T``."""
    found = hashes_that_are_text(text)
    return "".join("T" if index in found else char for index, char in enumerate(text))


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        ("echo ${x% #*} && a", "echo ${x% T*} && a"),
        ("y=${x%% #*}; a # b", "y=${x%% T*}; a # b"),
        ("echo ${x/ # /_} # b", "echo ${x/ T /_} # b"),
        ("echo ${x:-(#)}", "echo ${x:-(T)}"),
        ("echo ${x:-${y% #}#} #", "echo ${x:-${y% T}T} #"),
        ("echo ${x% #'}'#} #", "echo ${x% T'}'T} #"),
        ('echo ${x% #"}"#} #', 'echo ${x% T"}"T} #'),
        ("echo ${x% #\\}#} #", "echo ${x% T\\}T} #"),
        ("[[ $a =~ (#|b) ]] && c # d", "[[ $a =~ (T|b) ]] && c # d"),
        ("if [[ a == @( #|b) ]]; then # d", "if [[ a == @( T|b) ]]; then # d"),
        ("(( 1 #2 )); a # b", "(( 1 T2 )); a # b"),
        ("echo a@(#|b) # c", "echo a@(T|b) # c"),
        ('echo "$(echo ${x% #*})" # it\'s', 'echo "$(echo ${x% T*})" # it\'s'),
    ],
)
def test_a_hash_bash_reads_as_text_is_found(text: str, marked: str) -> None:
    assert _marked(text) == marked


@pytest.mark.parametrize(
    "text",
    [
        "",
        "a # b",
        "# it's ${x\na '# b'",
        "# a ${x% #*}",
        "a # [[ # ]]",
        "echo ${x # b",
        "[[ a == b && # it's\n c == d ]] # e",
        "echo [[a # b]]",
        "a; # (( # ))",
        "z=( # it's\n a )",
        "(cd a; b) # c",
        "echo '${x% ' # '}'",
        "\\${x # }",
    ],
)
def test_a_comment_is_no_text(text: str) -> None:
    assert hashes_that_are_text(text) == frozenset()


@pytest.mark.parametrize(
    "piece", ["${x #", "[[ #", "(( #", "@( #", "${x% #*} ", "'${x #", '"${x #']
)
def test_a_long_text_is_read_in_one_pass(piece: str) -> None:
    started = time.monotonic()
    hashes_that_are_text(piece * 20_000)
    assert time.monotonic() - started < scaled_seconds(3)
