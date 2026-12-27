"""Which quoted values are only printed or compared, wherever the text uses them (GitHub #842)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.evaluation_clock import (
    EvaluationDeadlineError,
    evaluation_deadline,
)
from claude_code_hooks_daemon.utils.printed_values import printed_value_spans, values_put_to_use
from tests.load_scaling import scaled_seconds

#: Every use prints the value to the terminal or compares it as a string.
CLEARED = {
    "echo": "x='a *'; echo \"$x\"",
    "echo with an option": "x='a *'; echo -n \"$x\"",
    "braces": "x='a *'; echo \"${x}\"",
    "beside other text": "x='a *'; echo \"it is $x, $1\" done",
    "printf": 'x="a *"; printf \'%s\\r\\n\' "$x"',
    "printf in double quotes": 'x="a *"; printf "%s\\n" "$x"',
    "printf without quotes": 'x="a *"; printf %s "$x"',
    "after a list": "y=(a b)\nx='a *'\necho \"$x\"",
    "to stderr": "x='a *'; echo \"$x\" >&2",
    "own lines": "x='a *'\necho \"$x\"\n",
    "indented": "if a; then\n  x='a *'\n  echo \"$x\"\nfi\n",
    "equal": 'x=\'a *\'; [[ "$1" == "$x" ]] && a',
    "not equal": "x='a *'; [ \"$x\" != b ] || a",
    "not empty": "x='a *'; if [[ -n \"$x\" ]]; then a; fi",
    "assigned twice": "x='a *'; x='b *'; echo \"$x\"",
    "after a condition": "x='a *'; a && echo \"$x\"",
    "after the usual options": "set -euo pipefail\nx='a *'\necho \"$x\"",
    "beside another file": "x='a *'; echo \"$x\"; a > f",
    "beside a longer name": "x='a *'; xy=1; echo \"$x\"",
    "with escapes": "x=$'a *'; echo \"$x\"",
    "kept, then printed": "x='a *' && echo \"$x\"",
    "kept after another command": "b && x='a *' && echo \"$x\"",
    "counted": "x='a *'; echo \"$x\" | wc -c",
    "searched and shortened": "x='a *'; echo \"$x\" | grep -c a | head -n 1",
    "commit message": "x='a *'; git commit -q -m \"$x\"",
    "commit message of a folder": 'x=\'a *\'; git -C "$d" commit -am "it: $x" -- a.py',
    "commit message, long option": "x='a *'; git commit --message=\"$x\" 2>&1 | tail -n 2",
    "commit message from a pipe": "x='a *'; printf %s \"$x\" | git commit -F -",
    "issue comment": "x='a *'; gh issue comment 5 -R a/b --body \"$x\"",
    "pull request": 'x=\'a *\'; gh pr create --title "a b" --body "$x" --base main',
    "named as the option": "body='a *'; gh issue comment 5 --body \"$body\"",
    "release notes": "x='a *'; gh release create v1 --notes \"$x\"",
    "issue comment from a pipe": "x='a *'; echo \"$x\" | gh issue comment 5 --body-file -",
}

#: A use hands the value on, is not to be seen, or is not one the reader knows.
KEPT = {
    "no use": "x='a *'",
    "with escapes and no use": "x=$'a *'",
    "with escapes, unquoted": "x=$'a *'; echo $x",
    "an escaped quote where sh reads it": "#!/bin/sh\nx=$'a \\'; b *; y='c'; echo \"$x\"",
    "unquoted": "x='a *'; echo $x",
    "one use unquoted": "x='a *'; echo \"$x\"; b $x",
    "another command": "x='a *'; b \"$x\"",
    "copied": 'x=\'a *\'; y="$x"; echo "$x"',
    "exported": "export x='a *'; echo \"$x\"",
    "exported later": "x='a *'; echo \"$x\"; export x",
    "local": "f() { local x='a *'; echo \"$x\"; }",
    "everything exported": "set -a; x='a *'; echo \"$x\"",
    "everything exported among other options": "set -e -a; x='a *'; echo \"$x\"",
    "everything exported on a branch": "if b; then set -ea; fi; x='a *'; echo \"$x\"",
    "everything exported by a quoted option": "set '-a'; x='a *'; echo \"$x\"",
    "everything exported by name": "set -o allexport; x='a *'; echo \"$x\"",
    "everything exported by the interpreter line": "#!/bin/bash -a\nx='a *'; echo \"$x\"",
    "for one command": "x='a *' b; echo \"$x\"",
    "appended": "x='a *'; x+=b; echo \"$x\"",
    "own substitution": 'x="a $(b) *"; echo "$x"',
    "piped": "x='a *'; echo \"$x\" | b",
    "piped on the next line": "x='a *'; echo \"$x\" |\nb",
    "piped with errors": "x='a *'; echo \"$x\" |& b",
    "written": "x='a *'; echo \"$x\" > f",
    "written after stderr": "x='a *'; echo \"$x\" >&2 > f",
    "written by a loop": "x='a *'; for a in b; do echo \"$x\"; done > f",
    "written by an if": "x='a *'; if a; then echo \"$x\"; fi 2>&1 >> f",
    "written by a subshell": "x='a *'; (echo \"$x\"; a) > f",
    "piped from a loop": "x='a *'; for a in b; do echo \"$x\"; done | c",
    "all output": "x='a *'; exec > f; echo \"$x\"",
    "in a group": "x='a *'; { echo \"$x\"; } | b",
    "in a function": "x='a *'; f() { echo \"$x\"; }; $(f)",
    "in a substitution": "x='a *'; $(echo \"$x\")",
    "in a quoted substitution": 'x=\'a *\'; a "$(echo "$x")"',
    "in backticks": "x='a *'; `echo \"$x\"`",
    "in a process substitution": "x='a *'; . <(echo \"$x\")",
    "printf into a variable": "x='a *'; printf -v y \"$x\"",
    "printf into a variable by a quoted option": "x='a *'; printf '-v' y \"$x\"",
    "printf with an option in a variable": 'x=\'a *\'\ny=-vz\nprintf "$y" "$x"\n$z',
    "printf with an option in pieces": "x='a *'; printf ''-vz \"$x\"",
    "argument on a continued line": "x='b *'\nf \\\nx='a *'\necho \"$x\"",
    "only an argument on a continued line": "f \\\nx='a *'\necho \"$x\"",
    "item of a list": "y=(\nx='a *'\n)\n${y[0]}\necho \"$x\"",
    "item of a list with a comment": "y=( # )\nx='a *'\n)\n${y[0]}\necho \"$x\"",
    "item of a list after a substitution": "y=( $(b)\nx='a *'\n)\n${y[0]}\necho \"$x\"",
    "item appended to a list": "y+=(\nx='a *'\n)\n${y[0]}\necho \"$x\"",
    "alias without the word": "BASH_ALIASES[echo]='printf -vz %s'\nx='a *'\necho \"$x\"\n$z",
    "aliases switched on": "shopt -s expand_aliases\nx='a *'\necho \"$x\"",
    "indirect": "x='a *'; echo \"$x\"; ${!n}",
    "a name reference": "x='a *'; echo \"$x\"; declare -n n=x; $n",
    "listed": "x='a *'; echo \"$x\"; declare -p",
    "last argument": "x='a *'; echo \"$x\"; $_",
    "a match": "x='a *'; [[ \"$x\" =~ b ]]",
    "a number": "x='a *'; [[ \"$x\" -eq 1 ]]",
    "a pattern": "x='a *'; [[ a == $x ]]",
    "sourced file": "x='a *'; echo \"$x\"; . ./f",
    "sourced file by name": "x='a *'; echo \"$x\"; source f",
    "echo is a function": "echo() { $1; }; x='a *'; echo \"$x\"",
    "echo is a named function": "function echo { $1; }; x='a *'; echo \"$x\"",
    "echo is an alias": "alias echo=b; x='a *'; echo \"$x\"",
    "in single quotes": "x='a *'; echo \"$x\"; trap '$x' EXIT",
    "in a heredoc": "x='a *'; echo \"$x\"; b <<E\n$x\nE",
    "an environment name": "PATH='a *'; echo \"$PATH\"",
    "an operator": "x='a *'; echo \"${x%b}\"",
    "read again": "x='a *'; read x; echo \"$x\"",
    "assignment in quotes": 'a \'b; x="a *"; c\'; echo "$x"',
    "counted, then piped on": "x='a *'; echo \"$x\" | wc -c | b",
    "searched, then written": "x='a *'; echo \"$x\" | grep a > f",
    "piped into names": "x='a *'; echo \"$x\" | xargs b",
    "piped into a copy": "x='a *'; echo \"$x\" | tee f",
    "commit message, unquoted": "x='a *'; git commit -m $x",
    "message file of a commit": "x='a *'; git commit -F \"$x\"",
    "path of a commit": "x='a *'; git commit -m a -- \"$x\"",
    "path after a message": "x='a *'; git commit -m a \"$x\"",
    "configuration of a commit": "x='a *'; git -c \"$x\" commit -m a",
    "path of git add": "x='a *'; git add \"$x\"",
    "message piped into a shell": "x='a *'; git commit -m \"$x\" | b",
    "message in a substitution": "x='a *'; $(git commit -m \"$x\")",
    "read under the name of an option": "x='a *'; read -r x; echo \"$x\"",
    "counted down": "x='a *'; echo \"$x\" $((y--x))",
    "body file": "x='a *'; gh issue comment 5 --body-file \"$x\"",
    "uploaded file": "x='a *'; gh release upload v1 \"$x\"",
    "field of a request": "x='a *'; gh api a -F \"$x\"",
    "git is a function": "git() { $4; }; x='a *'; git commit -m \"$x\"",
    "git may be another program": "PATH=b; x='a *'; git commit -m \"$x\"",
    "assignment in a heredoc": "a <<'E'\nx='a *'\nE\necho \"$x\"",
}


def _cleared(text: str) -> list[str]:
    return [text[start:end] for start, end in printed_value_spans(text)]


class TestAValueOnlyPrinted:
    @pytest.mark.parametrize("text", CLEARED.values(), ids=CLEARED.keys())
    def test_its_text_is_reported(self, text: str) -> None:
        assert all(value in ("a *", "b *") for value in _cleared(text))
        assert len(_cleared(text)) == text.count(" *'") + text.count(' *"')


def test_an_escaped_quote_ends_no_value() -> None:
    assert _cleared("x=$'a \\'b* c\\''; echo \"$x\"") == ["a \\'b* c\\'"]


class TestAValueUsedAnotherWay:
    @pytest.mark.parametrize("text", KEPT.values(), ids=KEPT.keys())
    def test_nothing_is_reported(self, text: str) -> None:
        assert _cleared(text) == []


class TestEachVariableOnItsOwn:
    def test_a_harmful_one_does_not_keep_the_other(self) -> None:
        assert _cleared("x='a *'; y='b *'; echo \"$x\"; $y") == ["a *"]


class TestAnEditThatPutsAValueToUse:
    BEFORE = "x='a *'\ny='b *'\necho \"$x\" \"$y\"\n"

    @pytest.mark.parametrize("added", ["cat $x\n", "export x\n", './run "${x}"\n'])
    def test_the_value_is_given_with_its_name(self, added: str) -> None:
        after = self.BEFORE + added
        assert values_put_to_use(self.BEFORE, after) == "x='a *'\n"

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("echo", "eval"),
            ("echo", "bash -c"),
            ('"$y"', '"$y" | while read z; do cat $z; done'),
            ("echo", "set -a; echo"),
            ("echo", ". ./f; echo"),
        ],
    )
    def test_an_edit_beside_the_name_gives_it_too(self, old: str, new: str) -> None:
        after = self.BEFORE.replace(old, new)
        assert values_put_to_use(self.BEFORE, after) == "x='a *'\ny='b *'\n"

    @pytest.mark.parametrize("added", ['echo "$x"\n', "cat f\n", "cat $z\n"])
    def test_an_edit_that_uses_none_gives_nothing(self, added: str) -> None:
        assert values_put_to_use(self.BEFORE, self.BEFORE + added) == ""

    def test_a_value_with_escapes_is_given_as_it_is_written(self) -> None:
        before = "x=$'a *'\necho \"$x\"\n"
        assert values_put_to_use(before, before + "cat $x\n") == "x=$'a *'\n"

    def test_a_value_the_edit_takes_away_is_not_given(self) -> None:
        after = "x=a\ny='b *'\necho \"$y\"\ncat $x\n"
        assert values_put_to_use(self.BEFORE, after) == ""

    def test_a_value_that_was_judged_before_is_not_given(self) -> None:
        before = "x='a *'\ncat $x\n"
        assert values_put_to_use(before, before + "b $x\n") == ""


class TestCost:
    def test_the_evaluation_deadline_ends_the_reading(self) -> None:
        with evaluation_deadline(time.monotonic() - 1.0), pytest.raises(EvaluationDeadlineError):
            printed_value_spans("x='a *'; echo \"$x\"")

    @pytest.mark.parametrize(
        "text",
        [
            "".join(f"x{n}='a *'; echo \"$x{n}\"\n" for n in range(5_000)),
            "x='a *'\n" + 'echo "$x"\n' * 20_000,
            "x='a *'; echo " + '"$x" ' * 20_000,
            "x='a *'; echo " + "a" * 100_000 + "$",
            "x='a *'; echo \"$x\"; " + "( " * 50_000,
            "x='" + "a * " * 40_000,
            "x='a *'; echo \"$x\"\n" + "set " * 40_000,
            "x='a *'; echo \"$x " + "$variable " * 40 + '$(b)"',
            "x='a *'; [[ \"$x " + "$variable " * 40 + '$(b)" == a ]]',
        ],
        ids=[
            "variables",
            "uses",
            "one command",
            "no end",
            "subshells",
            "open quote",
            "set",
            "a text with many variables",
            "a comparison with many variables",
        ],
    )
    def test_a_long_text_is_read_quickly(self, text: str) -> None:
        started = time.monotonic()
        printed_value_spans(text)
        assert time.monotonic() - started < scaled_seconds(2.0)
