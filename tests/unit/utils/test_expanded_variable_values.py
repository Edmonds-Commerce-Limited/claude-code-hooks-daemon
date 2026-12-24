"""The glob words a variable hands to bash's pathname expansion (GitHub #842)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.expanded_variable_values import expanded_glob_words

#: ``(shell text, the glob words its variables expand to)``.
CASES = {
    "single quotes": ("x='*'; cat $x", ["*"]),
    "double quotes": ('x="a*"; cat $x', ["a*"]),
    "escaped": ("x=a\\*; cat $x", ["a*"]),
    "ansi-c quotes": ("x=$'*'; cat $x", ["*"]),
    "joined parts": ("x=a'*'\"b\"; cat $x", ["a*b"]),
    "several words": ("x='a b* c?'; cat $x", ["b*", "c?"]),
    "unquoted value": ("x=*; cat $x", ["*"]),
    "variable in the value": ('x="$d/*"; cat $x', ["$d/*"]),
    "substitution in the value": ('x="$(pwd)/*"; cat $x', ["$_/*"]),
    "default in the value": ("x=${y:-*}; cat $x", ["$_*"]),
    "text after a cut variable": ('x="${y%.*}/*"; cat $x', ["$_/*"]),
    "metacharacters": ("x='(a|b).*'; cat $x", ["?a?b?.*"]),
    "use before the assignment": ("f() { cat $x; }; x='*'; f", ["*"]),
    "array": ("x=(a '*' \"b?\"); cat ${x[@]}", ["*", "b?"]),
    "array over lines": ("x=(\n  a\n  '*'\n)\ncat ${x[0]}", ["*"]),
    "array element": ("x[1]='*'; cat ${x[1]}", ["*"]),
    "loop words": ("for x in a '*'; do cat $x; done", ["*"]),
    "loop over a quoted variable": ("y='*'; for x in \"$y\"; do cat $x; done", ["*"]),
    "declared": ("declare -r x='*'; cat $x", ["*"]),
    "two variables away": ("x='*'; y=\"$x\"; z=$y; cat $z", ["*"]),
    "in a quoted substitution": ("x='*'; n=\"$(cat $x)\"", ["*"]),
    "in an array": ("x='*'; y=($x)", ["*"]),
    "indirect": ("x='*'; n=x; cat ${!n}", ["*"]),
    "matched text": ("[[ '*' =~ .+ ]]; cat $BASH_REMATCH", ["*"]),
    "matched group": ('[[ a == b || "a*" =~ (.+) ]]; cat ${BASH_REMATCH[1]}', ["a*"]),
    "matched variable": ("x='*'; [[ $x =~ .+ ]]; y=$BASH_REMATCH; cat $y", ["*"]),
    "name reference": ("x='*'; declare -n n=x; cat $n", ["*"]),
    "after an apostrophe in a comment": ("# it's\nx='*'; cat $x", ["*"]),
    "after a heredoc with an apostrophe": ("cat <<E\nit's\nE\nx='*'; cat $x", ["*"]),
    "in a test's substitution": ("x='*'; [[ a == $(cat $x) ]]", ["*"]),
}

#: Text that hands no glob to pathname expansion.
NOTHING = {
    "unused": "x='*'",
    "quoted use": "x='*'; cat \"$x\"",
    "quoted use with a default": "x='*'; cat \"${x:-a}\"",
    "copied only": "x='*'; y=$x",
    "no glob in the value": "x=a; cat $x",
    "length": "x='*'; echo ${#x}",
    "exit status": "x=$?; exit $x",
    "all arguments": 'x="$*"; echo $x',
    "cut variable": 'x="${y%%.*}"; echo $x',
    "cut argument": 'x="${1%%.*}"; echo $x',
    "replaced text": "x=${y//[ab]/c}; echo $x",
    "array with a set test": 'x=(${y[@]+"${y[@]}"}); echo ${x[@]}',
    "test": "x='*'; [[ a == $x ]]",
    "regex of a match": "[[ $y =~ .* ]]; echo $BASH_REMATCH",
    "matched text unused": "[[ '*' =~ .+ ]]; echo \"$BASH_REMATCH\"",
    "case pattern": "x='*'; case a in $x) :;; esac",
    "single quotes": "x='*'; awk '{ print $x }'",
    "longer name": "x='*'; cat $xy",
    "escaped dollar": "x='*'; echo \\$x",
    "comment": "x='*' # $x",
    "heredoc": "x='*'; cat <<E\n$x\nE",
    "glob only in a substitution": "n=$(grep -c 'a.*b' f); echo $n",
    "argument that looks like one": "cat a x='*'\"$x\"",
    "loop variable quoted": "for x in '*'; do echo \"$x\"; done",
    "never closed quote": "x='*; cat $x",
    "empty": "",
}


class TestExpandedGlobWords:
    @pytest.mark.parametrize(("text", "words"), CASES.values(), ids=CASES.keys())
    def test_a_value_used_unquoted_is_reported(self, text: str, words: list[str]) -> None:
        assert expanded_glob_words(text) == words

    @pytest.mark.parametrize("text", NOTHING.values(), ids=NOTHING.keys())
    def test_anything_else_is_not(self, text: str) -> None:
        assert expanded_glob_words(text) == []


class TestCost:
    @pytest.mark.parametrize(
        "text",
        [
            "x='*'; cat $x\n" * 20_000,
            "x='*'; " + 'echo "$(' * 60_000 + "$x",
            "x=(" + "'*' " * 60_000 + "); cat $x",
            "".join(f'x{n + 1}="$x{n}"\n' for n in range(20_000)) + "x0='*'; cat $x20000",
        ],
        ids=["many", "nested", "long array", "long chain"],
    )
    def test_a_long_text_is_read_in_linear_time(self, text: str) -> None:
        started = time.monotonic()
        expanded_glob_words(text)
        assert time.monotonic() - started < 10
