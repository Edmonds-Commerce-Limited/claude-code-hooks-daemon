"""The parts of a shell text bash matches against a string, never against file names (GitHub #842)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.string_pattern_spans import (
    arithmetic_spans,
    string_pattern_spans,
)
from tests.load_scaling import scaled_seconds

#: ``(text, the stars, question marks and brackets left once the spans are masked)``.
CASES = {
    "case arm": ("case $1 in *) cat ?;; esac", "?"),
    "alternatives": ("case $1 in a*|?b|[cd]) :;; esac", ""),
    "quoted subject": ('case "$1" in *) :;; esac', ""),
    "two cases": ("case a in *) :;; esac; case b in ?) :;; esac", ""),
    "glob after": ("case a in *) :;; esac; ls ?", "?"),
    "test": ("[[ $a == *b* ]] && ls ?", "?"),
    "test over two lines": ("[[ $a == *b* &&\n  $c != ? ]]\nls [ab]", "["),
    "regex": ("[[ $a =~ ^([a-z]*|b.*)-x? ]]", ""),
    "regex then a term": ("[[ $a =~ (a*) && $b == * ]]", ""),
    "matched text of a regex": ("[[ *$a =~ .* ]]", "*"),
    "command text beside a test": ("[[ 'a[$(ls *)]'$([[ a ]]) -eq 0 ]]", "[*"),
    "grouped terms": ("[[ -n $a && ( $b == * || ! $c == ? ) ]]", ""),
    "quoted term in bash": ('#!/bin/bash\n[[ $a || "$b" == *y* || $c == ? ]]', ""),
    "term beside a script's name": ("./x.sh && [[ $a || $b == *y* ]]", ""),
    "first term in sh": ("#!/bin/sh\n[[ $a == *b* ]]", ""),
    "case in sh": ("#!/bin/sh\ncase $1 in $'\\t'*) :;; esac; case $1 in *) :;; esac", ""),
    "case after a test sh may run": ("sh x; [[ a || $c == * ]]; case $1 in ?) :;; esac", "*"),
    "dollar before a quote": ("[[ \"a[$\"'(ls *)]' -eq 0 ]]", "[*"),
    "dollar before a quote in a word": ("[[ -v 'a['\"$\"'(ls *)]' ]]", "[*"),
    "dollar before an escape": ("[[ a[$\\(ls\\ *\\)] -eq 0 ]]", "[*"),
    "regex that ends its text": ("[[ $a =~ ^(a|b)*$ ]]", ""),
    "substitution in a test": ("[[ $a == $(ls ?) ]]", "?"),
    "backticks in a test": ("[[ $a == `ls ?` ]]", "?"),
    "expansion with a default": ("case $1 in ${x:-$(ls ?)}*) :;; esac", "?"),
    "arm with a function": ("case $1 in *) f() { ls ?; };; esac", "?"),
    "arm with a subshell": ("case $1 in *) (ls ?);; esac", "?"),
    "arm with an array": ("case $1 in *) x=(? [a]) ;; esac", "?["),
    "arm with arithmetic": ("case $1 in *) (( n = 2 ));; esac", ""),
    "arm with arithmetic value": ("case $1 in *) n=$(( n + 1 ));; esac", ""),
    "arithmetic with expansions": (
        'n=$((10#${m[1]} + $(ls | wc -l) + "$x")); case $1 in *) :;; esac',
        "[",
    ),
    "arithmetic command with an expansion": ("(( ${#a} >= 2 )); case $1 in *) :;; esac", ""),
    "ansi-c quote in an expansion": ("x=\"${x%$'\\r'}\"; case $1 in *) :;; esac", ""),
    "single quotes in an expansion": ("x=${x//'a b'/}; case $1 in *) :;; esac", ""),
    "arm with a heredoc": ("case $1 in *) cat <<E\nit's ?\nE\n;; esac\nls ?", "??"),
    "arm with a tabbed heredoc": ("case $1 in *) cat <<-'E'\n\tit's\n\tE\n;; esac", ""),
    "arm with a here-string": ("case $1 in *) cat <<<x;; esac", ""),
    "arm with redirections": ("case $1 in *) a >&2 2>/dev/null &>f;; esac", ""),
    "comment with an apostrophe": ("# it's\ncase $1 in *) :;; esac", ""),
    "comment in an arm": ("case $1 in *) : # it's (one\n;; esac", ""),
    "hash inside a word": ("echo a#b; case $1 in *) :;; esac", ""),
    "line continuation": ("case $1 \\\n in *) :;; esac", ""),
    "extended glob in an arm": ("case $1 in +(a|*)) :;; esac", ""),
    "for loop": ("for x in ?; do case $x in *) :;; esac; done", "?"),
    "arithmetic for loop": ("for (( i=0; i<3; i++ )); do case $i in *) :;; esac; done", ""),
    "function keyword": ("function f { case $1 in *) :;; esac; }", ""),
    "in a quoted substitution": ('x="$(case $1 in *) ls ?;; esac)"', "?"),
    "process substitution": ("cat <(case $1 in *) ls ?;; esac)", "?"),
}

#: Text that is no pattern position, or whose place cannot be told: nothing is masked.
NOTHING = {
    "argument": "(echo case x in *)",
    "argument after a keyword": "(echo do case x in *)",
    "array": "x=(case a in *)",
    "for word": "for f in case x in *; do :; done",
    "after a redirection": "(>f case x in *)",
    "after an assignment": "(a=1 case x in *)",
    "quoted": "('case' x in *)",
    "escaped": "(\\case x in *)",
    "aliased": "alias case=cat\ncase x in *) :;; esac",
    "alias spelled with quotes": "al'ia's case=cat\ncase x in *) :;; esac",
    "never closed": "case x in *) :",
    "test never closed": "[[ $x == *",
    "test as an argument": "cat [[ * ]]",
    "open quote before": "echo 'it\ncase x in *) :;; esac",
    "in single quotes": "echo 'case x in *) :;; esac'",
    "stray closing parenthesis before": ") case x in *) :;; esac",
    "quoted brace in an expansion": "x=\"${x#'}'}\"; case x in *) :;; esac",
    "subshells that look like arithmetic": "((a)|(b)); case x in *) :;; esac",
    # Bash 5.2 loses the `;` after a heredoc in a substitution: the test is echo's arguments.
    "after a heredoc in a substitution": "echo $(cat <<E\nx\nE\necho y; [[ $v == * ]])",
    "after a heredoc deeper in one": "echo $({ cat <<E\nx\nE\necho y; [[ $v == * ]]; })",
    "after a heredoc in a process substitution": "cat <(cat <<E\nx\nE\necho y; [[ $v == * ]])",
    "command in a group of a test": "[[ -n a && ( cat == * ) ]]",
    "command after a negation in a test": "[[ -n a && ! cat == * ]]",
    "pipe after a regex": "[[ $a =~ b|cat * ]]",
    "quoted term in sh": '#!/bin/sh\n[[ $a || "cat" == * ]]',
    "negated quoted term in dash": "#!/usr/bin/env dash\n[[ a == b || ! 'cat' == * ]]",
    "variable term beside a sh command": "sh x; c=cat; [[ a || $c == * ]]",
    "substituted term in busybox": "busybox ash x; [[ a || $(echo cat) == * ]]",
    "term on the next line in sh": "#!/bin/sh\n[[ a\n$c * ]]",
    "sh spelled with quotes": "'s'h x; [[ a || $c == * ]]",
    "escaped quote after a dollar in sh": "#!/bin/sh\ncase '$\\' in $'\\') cat *;; esac #'*) :;; esac",
    "background in a test": "[[ $a == b & cat * ]]",
    "backticks in arithmetic": '[[ "$(( `case 1 in $(( `echo *` )) ) :;; esac` ))" -gt 0 ]]',
    "command text seen again": "trap 'echo $BASH_COMMAND' DEBUG; [[ $a == * ]]",
    "joined separator": "case x in a) :;\\\n; *) :;; esac",
    "joined word end": "[[ a == * ]\\\n]",
    "no pattern at all": "ls * ? [a]",
    "empty": "",
}


def _globs_left(text: str) -> str:
    spans = string_pattern_spans(text)
    return "".join(
        char
        for at, char in enumerate(text)
        if char in "*?[" and not any(start <= at < end for start, end in spans)
    )


class TestPatternPositions:
    @pytest.mark.parametrize(("text", "left"), CASES.values(), ids=CASES.keys())
    def test_only_the_globs_bash_expands_are_left(self, text: str, left: str) -> None:
        kept = _globs_left(text).replace("[[", "") if text.count("[[") else _globs_left(text)
        assert kept == left

    @pytest.mark.parametrize("text", NOTHING.values(), ids=NOTHING.keys())
    def test_anything_else_has_no_span(self, text: str) -> None:
        assert string_pattern_spans(text) == []

    def test_a_case_before_a_part_that_cannot_be_read_keeps_its_span(self) -> None:
        text = "case x in *) :;; esac\necho 'open"
        assert [text[start:end] for start, end in string_pattern_spans(text)] == ["*"]


class TestCost:
    @pytest.mark.parametrize(
        "text",
        [
            "case x in *) :;; esac\n" * 20_000,
            "case x in *) " * 40_000,
            "$(" * 100_000 + "case",
            "case x in " + "a|" * 100_000 + "*) :;; esac",
            "[[ " + "( " * 100_000 + "*",
            "case " + "$((" * 60_000,
            "case " + '"${x:-' * 60_000,
            "case " + "x+(" * 60_000,
            "case " + "x=(<(" * 60_000,
            "case\n" + "{ " * 60_000,
        ],
        ids=[
            "many",
            "nested",
            "substitutions",
            "alternatives",
            "test",
            "arithmetic",
            "braces in quotes",
            "extended globs",
            "arrays",
            "groups",
        ],
    )
    def test_a_long_text_is_read_in_linear_time(self, text: str) -> None:
        started = time.monotonic()
        string_pattern_spans(text)
        assert time.monotonic() - started < scaled_seconds(10)


def _arithmetic(text: str) -> list[str]:
    return [text[start:end] for start, end in arithmetic_spans(text)]


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("echo $((2 * 3))", ["2 * 3"]),
        ("(( y = 2 * 3 ))", [" y = 2 * 3 "]),
        ("for ((i = 0; i * 2 < 9; i++)); do :; done", ["i = 0; i * 2 < 9; i++"]),
        ('echo "a $((n * 2))"', ["n * 2"]),
        # A substitution in it is a command and has no span.
        ("echo $(( 2 * $(cat *) ))", [" 2 * ", " "]),
        ("[[ $((a * b)) == x ]]", ["a * b"]),
        # `$((` is arithmetic in every shell.
        ("sh -c x; echo $((2 * 3))", ["2 * 3"]),
    ],
)
def test_arithmetic_has_a_span(text: str, parts: list[str]) -> None:
    assert _arithmetic(text) == parts


@pytest.mark.parametrize(
    "text",
    [
        "((cat *) )",
        "$((cat *) )",
        "sh -c x; ((cat *))",
        "#!/bin/sh\n((cat *))",
        "echo ((2 * 3))",
        "echo \\$((2 * 3))",
        "echo '$((2 * 3))'",
        "alias x=y; echo $((2 * 3))",
        "echo $((2 * 3",
    ],
)
def test_what_is_not_certainly_arithmetic_has_none(text: str) -> None:
    assert _arithmetic(text) == []
