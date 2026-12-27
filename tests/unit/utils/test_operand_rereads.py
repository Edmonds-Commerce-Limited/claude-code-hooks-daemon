"""Whether the text of an echo, awk or grep operand can come back as a word (GitHub #1125)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.operand_rereads import (
    OperandRereads,
    names_earlier_text,
    reads_earlier_text,
)
from claude_code_hooks_daemon.utils.shell_segmentation import substitution_inner_spans
from tests.load_scaling import scaled_seconds

_MARK = "MARK"


def _stays(text: str, *, prints: bool = True) -> bool:
    """Whether the operand ``MARK`` of the command it stands in is never read again."""
    at = text.index(_MARK)
    regions = substitution_inner_spans(text)
    inside = [region for region in regions if region[0] <= at < region[1]]
    region = max(inside) if inside else (0, len(text))
    rereads = OperandRereads(text, regions)
    return rereads.never_reread(at, region, prints=prints)


#: Printed text goes to the terminal, or on to the filters of its own pipe.
PRINTED = {
    "alone": "echo MARK",
    "after a group": "{ a; }; echo MARK",
    "after a piped variable": "a ${x} | b; echo MARK",
    "after a loop": "for a in b; do c; done; echo MARK",
    "in a condition": "if echo MARK; then a; fi",
    "in a condition with an alternative": "if echo MARK; then a; fi || b",
    "in a loop that is not piped on": "while a; do echo MARK; done",
    "beside a braced function": "f() { a; }; echo MARK",
    "beside a piped substitution": "a $(b) | c; echo MARK",
    "beside an arm with a pipe": "case a in b|c) d;; esac; echo MARK",
}

#: Something may read the printed text as a word.
REREAD = {
    "in a group": "{ echo MARK; }",
    "in a function": "f() { echo MARK; }; cat $(f)",
    "in a nested group": "{ { a; }; echo MARK; }",
    "in an open group": "{ echo MARK",
    "in a function without braces": "f() ( echo MARK ); cat $(f)",
    "in a named function": "function f { a; }; echo MARK",
    "in a coprocess": "coproc echo MARK",
    "in a piped loop": "for a in b; do echo MARK; done | c",
    "in a loop piped on after a redirection": "for a in b; do echo MARK; done 2>&1 | c",
    "in a loop piped on in the next line": "for a in b; do echo MARK; done \\\n| c",
    "in a piped if": "if a; then echo MARK; fi | c",
    "in a piped case": "case a in b) echo MARK;; esac | c",
    "in a piped subshell": "( echo MARK; a ) | c",
    "in a substitution": "a $(echo MARK)",
    "in a process substitution": "a <(echo MARK)",
}


class TestPrintedText:
    @pytest.mark.parametrize("text", PRINTED.values(), ids=PRINTED.keys())
    def test_it_is_never_read_again(self, text: str) -> None:
        assert _stays(text)

    @pytest.mark.parametrize("text", REREAD.values(), ids=REREAD.keys())
    def test_it_may_be_read_again(self, text: str) -> None:
        assert not _stays(text)


class TestTextThatIsNotPrinted:
    @pytest.mark.parametrize("text", REREAD.values(), ids=REREAD.keys())
    def test_it_is_never_read_again(self, text: str) -> None:
        assert _stays(text, prints=False)

    def test_an_operand_of_an_outer_command_does_not_reach_into_a_substitution(self) -> None:
        text = "a $(grep . <(echo MARK)) b"
        outer = substitution_inner_spans(text)
        rereads = OperandRereads(text, outer)
        grep = min(outer)
        assert not rereads.never_reread(text.index(_MARK), grep, prints=False)
        assert not rereads.never_reread(text.index(_MARK), (0, len(text)), prints=False)
        assert rereads.never_reread(text.index("."), grep, prints=False)
        assert rereads.never_reread(text.rindex("b"), (0, len(text)), prints=False)


class TestNamesEarlierText:
    @pytest.mark.parametrize(
        "text", ["cat $_", "cat ${_}", 'cat "$_"/a', "cat ${_%a}", "cat ${!n}", "a $BASH_COMMAND"]
    )
    def test_a_word_that_holds_it(self, text: str) -> None:
        assert names_earlier_text(text)

    @pytest.mark.parametrize("text", ["cat $_x", "cat ${_x}", "cat a_", "cat $x"])
    def test_another_word(self, text: str) -> None:
        assert not names_earlier_text(text)


class TestCost:
    @pytest.mark.parametrize(
        "text",
        [
            "done " * 30_000,
            ") " * 60_000 + "|",
            "( " * 60_000,
            "{ " * 60_000,
            "a $(b); " * 10_000,
            "() " * 40_000,
            " " * 100_000 + "()" + " " * 100_000,
        ],
        ids=["closers", "parens", "subshells", "groups", "substitutions", "functions", "blanks"],
    )
    def test_a_long_text_is_read_quickly(self, text: str) -> None:
        regions = substitution_inner_spans(text) if "$(" in text else []
        started = time.monotonic()
        rereads = OperandRereads(text, regions)
        for at in range(0, len(text), 50):
            rereads.never_reread(at, (0, len(text)), prints=True)
        assert time.monotonic() - started < scaled_seconds(2.0)


@pytest.mark.parametrize(
    "text",
    [
        "ls a; echo $_",
        'ls a && echo "$_"',
        "ls a\nprintf '%s\\n' \"$_\"\nls b",
        "ls a; echo $x",
    ],
)
def test_an_earlier_word_that_is_only_printed_is_not_read(text: str) -> None:
    assert not reads_earlier_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "ls a; cat $_",
        "ls a; echo $_; cat $_",
        "ls a; echo $_ | xargs cat",
        "ls a; echo $_ > list",
        "{ ls a; echo $_; } | cat",
        "x=$(ls a; echo $_)",
        "ls a; echo ${_}",
    ],
)
def test_an_earlier_word_that_may_be_handed_on_is_read(text: str) -> None:
    assert reads_earlier_text(text)
