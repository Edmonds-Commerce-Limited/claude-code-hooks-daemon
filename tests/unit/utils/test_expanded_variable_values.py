"""The glob words a variable hands to bash's pathname expansion (GitHub #842)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from claude_code_hooks_daemon.utils.expanded_variable_values import expanded_glob_words
from tests.scaling import SIZE_FACTOR, SUPERLINEAR_RATIO, scaling_ratio

#: ``(shell text, the glob words its variables expand to)``.
CASES = {
    "single quotes": ("x='*'; cat $x", ["*"]),
    "double quotes": ('x="a*"; cat $x', ["a*"]),
    "escaped": ("x=a\\*; cat $x", ["a*"]),
    "ansi-c quotes": ("x=$'*'; cat $x", ["*"]),
    "joined parts": ("x=a'*'\"b\"; cat $x", ["a*b"]),
    "several words": ("x='a b* c?'; cat $x", ["b*", "c?"]),
    "unquoted value": ("x=*; cat $x", ["*"]),
    "variable in the value": ('x="$d/*"; cat $x', ["${d}/*"]),
    "substitution in the value": ('x="$(pwd)/*"; cat $x', ["${_}/*"]),
    "default in the value": ("x=${y:-*}; cat $x", ["*"]),
    "text after a cut variable": ('x="${y%.*}/*"; cat $x', ["${y}/*"]),
    # Bash expands the whole word the variable stands in.
    "folder before": ("g='*.txt'; cat sub/$g", ["sub/*.txt"]),
    "name before": ("x='e*'; cat afil$x", ["afile*"]),
    "two parts": ("a='afi'; b='le*'; cat $a$b", ["afile*"]),
    "line break in the value": ("x='a\nb*'; cat $x", ["b*"]),
    "text after": ("d='*'; cat $d/a \"$d\"", ["*/a"]),
    "beside a quoted character that is no glob": ("g='*'; x='10%&'; y='?'; ls $g $x\"$y\"", ["*"]),
    "a quoted character in a glob": ("g='*'; ls $g\"&\"", ["*?"]),
    "appended to a branch's value": ("if a; then x=b; fi; x+='*'; cat $x", ["*", "b*"]),
    "appended to either branch's value": (
        "if a; then x=b; else x=c; fi; x+='*'; cat $x",
        ["*", "b*", "c*"],
    ),
    "appended to a sure value": ("x=a; x=b; x+='*'; cat $x", ["b*"]),
    "built from an unknown value": ('y=$z; y="$y*"; cat a$y', ["a${z}*"]),
    "built from a copy that may be empty": (
        'if a; then x=b; fi; y=$x; y="$y*"; cat a$y',
        ["ab*", "a*"],
    ),
    "assigned on a branch": ("if a; then d=a; fi; g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned in a function": ("f() { d=a; }; g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned in a subshell": ("(d=a); g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned after a condition": ("a && d=a; g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned in a pipe": ("a | d=a; g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned in the background": ("d=a & g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned for one command": ("d=a b; g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned and removed": ("d=a; unset d; g='*'; cat $d/$g", ["a/*", "/*"]),
    "assigned after a branch": ("if a; then b; fi; d=a; g='*'; cat $d/$g", ["a/*"]),
    "assigned as a condition": ("d=a && b; g='*'; cat $d/$g", ["a/*"]),
    "declared at the top": ("export d=a; g='*'; cat $d/$g", ["a/*"]),
    "old value in its own list": (
        "z=(a $z'*'); cat $z",
        ["a*?", "*?", "a*", "*"],
    ),
    "old value in its own loop": (
        "for y in a $y'*'; do cat $y; done",
        ["a*?", "*?", "a*", "*"],
    ),
    "assigned later": ("g='*'; cat $d/$g; d=a", ["a/*", "/*"]),
    "printed by a substitution": ("x='*'; cat a/$(echo \"$x\")", ["a/*"]),
    "formatted": ("printf -v x '%s/%s' d 'a*'; cat $x", ["d/a*", "a*/d", "a*/a*", "a*"]),
    "appended to a read value": ("read x <<< d; x+='/a*'; cat $x", ["/a*", "d/a*"]),
    "printed in backticks": ("x='a*'; cat `printf '%s' \"$x\"`", ["a*"]),
    "unknown before": ("g='/*'; cat $y$g", ["${y}/*"]),
    "argument before": ("g='/*'; cat ${1}$g", ["${_}/*"]),
    "substitution before": ("g='/*'; cat $(pwd)$g", ["${_}/*"]),
    "quoted folder before": ("g='*'; cat \"$d/a b\"/$g", ["${d}/a?b/*"]),
    "value of a value": ('d=a; g="$d/*"; cat $g', ["a/*"]),
    "every value": ("d=a; d=b; g='*'; cat $d/$g", ["a/*", "b/*"]),
    "words at both ends": ("x='a* b c*'; cat d/$x.e", ["d/a*", "c*.e"]),
    "appended": ("x=a; x+='*'; cat $x", ["a*"]),
    "built from itself": ('x=a; x="$x/*"; cat $x', ["a/*"]),
    "built from each other": ('x=a; y="$x/*"; x=$y; cat $x', ["a/*"]),
    "quoted glob beside it": ("x='*'; y='?'; cat \"$x\"'*'$y", ["???"]),
    "in a heredoc's substitution": ("x='*'; cat <<E\nit's $x $(cat $x)\nE", ["*"]),
    "in a heredoc's backticks": ("x='*'; cat <<E\n\\$(cat) `cat $x`\nE", ["*"]),
    "assigned as a quoted word": ('export "x=*"; cat $x', ["*"]),
    "declared as a quoted word": ("declare -r 'x=*'; cat $x", ["*"]),
    "assigned by a default": (": ${x:='*'}; cat $x", ["*"]),
    "alternative": ("cat a${x:+*}", ["a*"]),
    "replacement": ("cat ${x//QQ/*}", ["*"]),
    "cut value": ("x='*.a'; cat ${x%.a}", ["*"]),
    "array beside text": ("x=('*' b); cat a/${x[@]}", ["a/*"]),
    "inside a subshell": ("x='*'; (cat $x)", ["*"]),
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
    "printed by a quoted substitution": 'x=\'*\'; cat "$(echo "$x")"',
    "searched for in a substitution": "x='a.*'; cat $(grep -l \"$x\" f)",
    "case subject": "x='*'; case $x in a) :;; esac",
    "case subject in a branch": "x='*'; if a; then case $x in a) :;; esac; fi",
    "here-string": "x='*'; cat <<< $x",
    "own glob beside a plain value": "x=a; cat $x/*",
    "substitution in a quoted heredoc": "x='*'; cat <<'E'\n$(cat $x)\nE",
    "shell body nobody runs": "echo 'x=\"*\"; cat $x'",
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
    # Only a name that holds a line break itself matches such a word.
    "quoted line break beside it": "x='*'; cat 'a\nb'$x",
    "line break in a quoted variable": "x='*'; y='a\nb'; cat \"$y\"$x",
    "empty": "",
}


class TestExpandedGlobWords:
    @pytest.mark.parametrize(("text", "words"), CASES.values(), ids=CASES.keys())
    def test_a_value_used_unquoted_is_reported(self, text: str, words: list[str]) -> None:
        assert expanded_glob_words(text) == words

    @pytest.mark.parametrize("text", NOTHING.values(), ids=NOTHING.keys())
    def test_anything_else_is_not(self, text: str) -> None:
        assert expanded_glob_words(text) == []


#: ``(shell text, the words)`` where a second shell reads quoted text again.
SECOND_SHELL = {
    "single-quoted body": ("bash -c 'x=\"*\"; cat a/$x'", ["a/*"]),
    "double-quoted body": ("bash -c \"x='*'; cat \\$x\"", ["*"]),
    "body in a body": ("bash -c 'eval \"x=*; cat \\$x\"'", ["*"]),
    "quoted heredoc": ("bash <<'E'\nx='*'; cat $x\nE", ["*"]),
    "unquoted heredoc": ("bash <<E\nx='*'; cat \\$x\nE", ["*"]),
}


class TestASecondShell:
    @pytest.mark.parametrize(("text", "words"), SECOND_SHELL.values(), ids=SECOND_SHELL.keys())
    def test_its_text_is_read_as_well(self, text: str, words: list[str]) -> None:
        assert expanded_glob_words(text, second_shell=True) == words


class TestTooManyValues:
    def test_every_glob_word_is_reported_as_it_stands(self) -> None:
        text = "".join(f"x='a{number}*'\n" for number in range(30_000)) + "cat d/$x"
        assert "a29999*" in expanded_glob_words(text)

    def test_a_value_built_from_too_many_is_also_built_from_an_unknown_one(self) -> None:
        branches = "".join(f"if a; then x=b{number}; fi; " for number in range(20))
        words = expanded_glob_words(f"{branches}x+='/*'; cat $x")
        assert {"b19/*", "${_}/*", "/*"} <= set(words)
        assert "b0/*" not in words

    def test_a_word_of_many_variables_varies_one_at_a_time(self) -> None:
        text = (
            "".join(f"{name}='1*'; {name}='2*'\n" for name in "abcdefgh") + "cat $a$b$c$d$e$f$g$h"
        )
        assert "1*" + "${_}" * 7 in expanded_glob_words(text)


def _chain(count: int) -> str:
    """Each variable is the next one, down to the pattern."""
    links = "".join(f'x{n + 1}="$x{n}"\n' for n in range(count))
    return f"{links}x0='*'; cat $x{count}"


def _cycle(count: int) -> str:
    """Variables that name each other in circles."""
    links = (f'x{n}="$x{(n + 1) % count}$x{(n + 7) % count}*"\n' for n in range(count))
    return "".join(links) + "cat $x0"


class TestCost:
    @pytest.mark.parametrize(
        ("build", "small"),
        [
            (lambda n: "x='*'; cat $x\n" * n, 500),
            (lambda n: "x='*'; " + 'echo "$(' * n + "$x", 1500),
            (lambda n: "x=(" + "'*' " * n + "); cat $x", 1500),
            (_chain, 500),
            (lambda n: "x+='*'\n" * n + "cat $x", 500),
            (lambda n: "x='*'; cat " + "${x:-" * n, 1500),
            (lambda n: "x='*'; cat " + "$x" * n, 1500),
            (lambda n: "x='*'\n" + "cat <<E\n$(cat $x)\nE\n" * n, 150),
            (_cycle, 10),
        ],
        ids=[
            "many",
            "nested",
            "long array",
            "long chain",
            "appends",
            "nested defaults",
            "wide word",
            "heredocs",
            "cycles",
        ],
    )
    def test_the_cost_grows_with_the_length(self, build: Callable[[int], str], small: int) -> None:
        ratio = scaling_ratio(
            lambda n: expanded_glob_words(build(n)), small, build(SIZE_FACTOR * small)
        )
        assert ratio <= SUPERLINEAR_RATIO
