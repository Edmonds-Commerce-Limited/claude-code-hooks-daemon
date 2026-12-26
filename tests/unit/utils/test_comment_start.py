"""Which ``#`` at a word's start is text to bash, not a comment (GitHub #984, #1171)."""

import time

import pytest

from claude_code_hooks_daemon.utils.comment_start import (
    hashes_that_are_text,
    with_body_quotes_closed,
)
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
        ('[[ $x == "]]" || $a =~ (#|b) ]] # c', '[[ $x == "]]" || $a =~ (T|b) ]] # c'),
        ("[[ $x == ' ]] ' || $a =~ (#|b) ]] # c", "[[ $x == ' ]] ' || $a =~ (T|b) ]] # c"),
        ("[[ $a =~ [[:alpha:]] || $a =~ (#|b) ]]", "[[ $a =~ [[:alpha:]] || $a =~ (T|b) ]]"),
        ("[[ $x == \\ ]] || $a =~ (#|b) ]]", "[[ $x == \\ ]] || $a =~ (T|b) ]]"),
        ("cat <<E\nit's\nE\necho ${x% #*} # b", "cat <<E\nit's\nE\necho ${x% T*} # b"),
        ("echo a@(#|b) # c", "echo a@(T|b) # c"),
        ('echo "$(echo ${x% #*})" # it\'s', 'echo "$(echo ${x% T*})" # it\'s'),
        ("a\\ #b # it's", "a\\ Tb # it's"),
        ("a\\;#b\\\\ # it's", "a\\;Tb\\\\ # it's"),
        ("a\\\n#b # it's", "a\\\nTb # it's"),
        ("a $(b)#c # it's", "a $(b)Tc # it's"),
        ("a $(b $(c) (d))#e # it's", "a $(b $(c) (d))Te # it's"),
        ("a $((1 + (2)))#c # it's", "a $((1 + (2)))Tc # it's"),
        ("a <(b)#c # it's", "a <(b)Tc # it's"),
        ("a @(b|c)#d # it's", "a @(b|c)Td # it's"),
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
        "(cd a; $(b))# c",
        "a \\\n# it's",
        "a;\\\n# it's",
        "((1))# c",
        "f()# c",
        "'$(' a)# c",
        "echo '${x% ' # '}'",
        "\\${x # }",
        "cat <<E\nit's\nE\na # [[ # ]]",
    ],
)
def test_a_comment_is_no_text(text: str) -> None:
    assert hashes_that_are_text(text) == frozenset()


@pytest.mark.parametrize(
    ("text", "read"),
    [
        ("cat <<E\nit's\nE\na 'b'", "cat <<E\nit's\n'\nE\na 'b'"),
        ("cat <<E\n'a' 5\" it's\nE\n", "cat <<E\n'a' 5\" it's\n\"\nE\n"),
        ("bash <<E\nrm \"a b\" 'c'\nE\n", "bash <<E\nrm \"a b\" 'c'\nE\n"),
        ("cat <<E\n$(echo 'x') it's\nE\n", "cat <<E\n$(echo 'x') it's\n'\nE\n"),
        ("cat <<E\nit\\'s\nE\n", "cat <<E\nit\\'s\nE\n"),
        ("cat <<A; cat <<B\nit's\nA\n5\"\nB\n", "cat <<A; cat <<B\nit's\n'\nA\n5\"\n\"\nB\n"),
        ("bash <<'E'\nit's\nE\n", "bash <<'E'\nit's\nE\n"),
        ("echo it's", "echo it's"),
    ],
)
def test_a_quote_the_body_leaves_open_ends_there(text: str, read: str) -> None:
    assert with_body_quotes_closed(text) == read


@pytest.mark.parametrize(
    "piece",
    [
        "${x #",
        "[[ #",
        "(( #",
        "@( #",
        "${x% #*} ",
        "'${x #",
        '"${x #',
        "[[ ' #",
        "cat <<E\n' #\nE\n",
    ],
)
def test_a_long_text_is_read_in_one_pass(piece: str) -> None:
    started = time.monotonic()
    hashes_that_are_text(piece * 20_000)
    with_body_quotes_closed("cat <<E\n" + piece.replace("E", "") * 20_000 + "\nE\n")
    assert time.monotonic() - started < scaled_seconds(3)
