"""Tests for the leaf reader of a ``find`` expression (ledger 00474 N124)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils import find_expression as fe


class TestFindRegexOperandIndexes:
    @pytest.mark.parametrize(
        ("words", "expected"),
        [
            (["find", ".", "-regex", ".*x"], [3]),
            (["find", ".", "-iregex", ".*x"], [3]),
            (["/usr/bin/find", ".", "-regex", "a", "-o", "-iregex", "b"], [3, 6]),
            (["find", ".", "-name", "*.py"], []),
            (["find", ".", "-path", "*/x/*", "-wholename", "*y"], []),
            (["find", ".", "-regex"], []),
            (["find", ".", "-regex", ".*x", "-fprint", "names"], [3]),
            (["grep", "-regex", "x"], []),
            ([], []),
        ],
    )
    def test_the_word_after_each_regex_test(self, words: list[str], expected: list[int]) -> None:
        assert fe.find_regex_operand_indexes(words) == expected

    @pytest.mark.parametrize("action", [*sorted(fe.FIND_EXEC_ACTIONS), fe.FIND_DELETE_ACTION])
    def test_a_find_that_acts_on_its_matches_has_none(self, action: str) -> None:
        words = ["find", ".", "-regex", ".*x", action, "cat", "{}", ";"]

        assert fe.find_regex_operand_indexes(words) == []


class TestFindExecEnd:
    def test_the_first_terminator_from_start(self) -> None:
        words = ["cat", "{}", ";", "-print", "+"]

        assert fe.find_exec_end(words, 0) == 2

    def test_none_when_the_command_runs_to_the_end(self) -> None:
        assert fe.find_exec_end(["cat", "{}"], 0) is None

    def test_a_custom_terminator_set(self) -> None:
        assert fe.find_exec_end(["cat", "\\;"], 0, frozenset({"\\;"})) == 1


@pytest.mark.parametrize(
    ("expression", "names"),
    [
        ("-name *.py", ("*.py",)),
        ("-type f -name *.py", ("*.py",)),
        ("-iname *.PY -print0", ("*.py",)),
        ("-name *.py -newer ref -print", ("*.py",)),
        ("-name *.py -o -name *.md", ("*.py", "*.md")),
        ("( -name *.py -o -name *.md ) -type f", ("*.py", "*.md")),
        ("-type f ( -name *.py -o -name *.md )", ("*.py", "*.md")),
        ("( -name *.py -o -name *.md ) -print0", ("*.py", "*.md")),
        ("-type f ( -name *.py -o -name *.md ) -exec cat {} +", ("*.py", "*.md")),
        ("-name a* -name *.py", ("a*",)),
        ("-not -path ./x/* -name *.py", ("*.py",)),
        ("! -name x.py -a -name *.py", ("*.py",)),
        ("-path ./x -prune -o -name *.py -print", ("*.py",)),
        ("-name x -prune -o -name *.py", ("x", "*.py")),
        ("-name *.py -exec wc -l {} +", ("*.py",)),
        ("-name *.py -exec wc -l {} ; -print", ("*.py",)),
        ("-maxdepth 2 -name *.py -mtime -1", ("*.py",)),
    ],
)
def test_the_names_one_of_which_every_listed_file_has(
    expression: str, names: tuple[str, ...]
) -> None:
    assert fe.find_listed_names(expression.split()) == names


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "-type f",
        "-not -name *.py",
        "! ( -name *.py )",
        "-name *.py -o -type f",
        "-name *.py -o -print",
        "-print -name *.py",
        "-type f -exec cat {} ; -name *.py",
        "( -print ) -name *.py",
        "( -type d -o -name *.py -exec echo {} + ) -name b*",
        "( -name *.py -print ) -name b*",
        "( -name *.py -o -type f ) -print",
        "( -name *.py -o -type f -print )",
        "! -print -name *.py",
        "-name *.py , -print",
        "-name *.py -unknown",
        "-name [^x]*",
        "-name $KIND",
        "-name",
        "( -name *.py",
        "-name *.py )",
        "-name *.py -exec wc {}",
        "-path *.py",
    ],
)
def test_no_names_are_told_where_another_file_may_be_listed(expression: str) -> None:
    assert fe.find_listed_names(expression.split()) is None
