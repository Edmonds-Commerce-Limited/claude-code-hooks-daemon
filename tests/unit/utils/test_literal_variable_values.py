"""A command spelled with the literal values it gives its own variables (GitHub #1128)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.literal_variable_values import MAX_VIEWS, literal_value_views

#: ``(command, every way it reads once the variables are written out)``.
SPELLED = {
    "loop": (
        'for d in a b; do ls "./$d"/*; done',
        ['for d in a b; do ls "./a"/*; done', 'for d in a b; do ls "./b"/*; done'],
    ),
    "assignment": ("d=a; ls ./$d/*", ["d=a; ls ./a/*"]),
    "one value given on": ("d=a; e=$d; ls ./$e/*", ["d=a; e=a; ls ./$e/*"]),
    "given on in the same pass only": (
        "for d in a b; do for n in $d/*; do ls $n $d; done; done",
        [
            "for d in a b; do for n in a/*; do ls $n a; done; done",
            "for d in a b; do for n in b/*; do ls $n b; done; done",
        ],
    ),
    "after a variable it does not know": ("d=a; ls $z$d/*", ["d=a; ls ${z}a/*"]),
    "after a braced one it does not know": ("d=a; ls ${z}$d/*", ["d=a; ls ${z}a/*"]),
    "after an argument": ("d=1; ls $1$d", ["d=1; ls $11"]),
    "in a loop over values it does not know": (
        "for d in a b; do for n in ./$d/*; do ls $n; done; done",
        [
            "for d in a b; do for n in ./a/*; do ls $n; done; done",
            "for d in a b; do for n in ./b/*; do ls $n; done; done",
        ],
    ),
    "after the process id": ("d=a; ls $$$d $$d", ["d=a; ls $$a $$d"]),
    "assignment then and": ("d=a && ls ./${d}/*", ["d=a && ls ./a/*"]),
    "two assignments in one": ("d=a e=b; ls ./$d/$e/*", ["d=a e=b; ls ./a/b/*"]),
    "quoted value": ("d='a' e=\"b\"\nls ./$d/$e", ["d='a' e=\"b\"\nls ./a/b"]),
    "two loops": (
        "for d in a b; do for e in c; do ls ./$d/$e/*; done; done",
        [
            "for d in a b; do for e in c; do ls ./a/c/*; done; done",
            "for d in a b; do for e in c; do ls ./b/c/*; done; done",
        ],
    ),
    "same value twice in a pass": (
        "for d in a b; do cp ./$d/* $d.x; done",
        ["for d in a b; do cp ./a/* a.x; done", "for d in a b; do cp ./b/* b.x; done"],
    ),
    "use in a substitution": (
        "for d in a; do n=$(ls ./$d/*); done",
        ["for d in a; do n=$(ls ./a/*); done"],
    ),
    "assigned again": (
        "d=a; ls ./$d/*; d=b",
        ["d=a; ls ./a/*; d=b", "d=a; ls ./b/*; d=b"],
    ),
    "assigned again in a branch": (
        "d=a; if x; then d=b; fi; ls ./$d/*",
        ["d=a; if x; then d=b; fi; ls ./a/*", "d=a; if x; then d=b; fi; ls ./b/*"],
    ),
    "assigned between two uses": (
        "d=a; ls $d; d=b; ls $d",
        [
            "d=a; ls a; d=b; ls a",
            "d=a; ls a; d=b; ls b",
            "d=a; ls b; d=b; ls a",
            "d=a; ls b; d=b; ls b",
        ],
    ),
    "one of two names known": ("d=a; ls ./$d/$e/*", ["d=a; ls ./a/$e/*"]),
    "program below the value": ("d=a; ./$d/x ./$d/*", ["d=a; ./a/x ./a/*"]),
    "same letter as an option": ("d=a; ls -d ./$d/*", ["d=a; ls -d ./a/*"]),
    "parent and dot": (
        "for d in . ..; do ls ./$d/*; done",
        ["for d in . ..; do ls ././*; done", "for d in . ..; do ls ./../*; done"],
    ),
}

#: A value bash may use is not shown, so nothing is spelled.
UNKNOWN = {
    "in a list put behind": "d=a && true & ls ./$d/*",
    "in a longer list put behind": "d=a && ( x | y ) & ls ./$d/*",
    "collected over passes": "for d in a b; do x+=/$d; done; ls ./$x/*",
    "kept for the next pass": "for d in a b; do ls ./$x$d/*; x=$d; done",
    "kept with a substitution": "for d in a b; do ls ./$x$d/*; x=$(echo $d); done",
    "kept with a loop": "for d in a b; do ls ./$n$d; for n in $d; do x; done; done",
    "collected through a loop": ("for d in a b; do for n in $d; do x+=/$n; done; done; ls ./$x/*"),
    "collected over assignments": "d=a; d=b; for e in $1; do x+=/$d; done; ls ./$x",
    "after a substituted command": "d=a; $(x) d; ls ./$d/*",
    "never assigned": "ls ./$d/*",
    "used before": "ls ./$d/*; d=a",
    "empty": "d=; ls ./$d/*",
    "empty quotes": "d=''; ls ./$d/*",
    "from a substitution": "d=$(x); ls ./$d/*",
    "from another variable": "d=$e; ls ./$d/*",
    "from a glob": "for d in *; do ls ./$d/*; done",
    "from braces": "for d in {a,b}; do ls ./$d/*; done",
    "from the arguments": "for d; do ls ./$d/*; done",
    "one item unknown": "for d in a $e; do ls ./$d/*; done",
    "home": "d=~; ls $d/*",
    "read": "d=a; read d; ls ./$d/*",
    "read with quotes": "d=a; re'ad' d; ls ./$d/*",
    "printf": "d=a; printf -vd ''; ls ./$d/*",
    "unset": "d=a; unset d; ls ./$d/*",
    "declared": "d=a; declare d=; ls ./$d/*",
    "eval": "d=a; eval 'd='; ls ./$d/*",
    "sourced file": "d=a; . ./x; ls ./$d/*",
    "sourced file after a redirection": "d=a; >f . ./x; ls ./$d/*",
    "sourced file in a branch": "d=a; if x; then '.' ./x; fi; ls ./$d/*",
    "sourced through a builtin": "d=a; command . ./x; ls ./$d/*",
    "sourced by a value": "d=a; e=.; $e ./x; ls ./$d/*",
    "in a function": "f() { d=; }; d=a; f; ls ./$d/*",
    "in a trap": "trap 'd=' DEBUG; d=a; ls ./$d/*",
    "arithmetic": "d=a; (( d = 0 )); ls ./$d/*",
    "assigning default": "d=a; ls ./${d:=}/*",
    "in a branch only": "if x; then d=a; fi; ls ./$d/*",
    "after and": "x && d=a; ls ./$d/*",
    "after and on the next line": "x &&\n\n d=a; ls ./$d/*",
    "changed by bash": "RANDOM=1; ls ./$RANDOM/*",
    "directory kept by bash": "PWD=a; cd x; ls $PWD/*",
    "after or": "x || d=a; ls ./$d/*",
    "in a pipe": "d=a | x; ls ./$d/*",
    "in the background": "d=a & ls ./$d/*",
    "in a subshell": "(d=a); ls ./$d/*",
    "in a substitution": "x=$(d=a); ls ./$d/*",
    "in a loop's body only": "while x; do d=a; done; ls ./$d/*",
    "after its loop": "x && for d in a; do :; done; ls ./$d/*",
    "for one command": "d=a ls ./$d/*",
    "for one command after a value": "d=a; d= ls ./$d/*",
    "array": "d=(a); ls ./$d/*",
    "array item": "d=a; d[0]=; ls ./$d/*",
    "appended": "d=a; d+=b; ls ./$d/*",
    "field separator": "IFS=a; d=bac; ls ./$d/*",
    "in single quotes": "d=a; bash -c 'ls ./$d/*'",
    "heredoc": "d=a; cat <<E\n$d\nE",
    "case": "d=a; case x in y) d=;; esac; ls ./$d/*",
    "directory changed in a loop": "for d in a b; do ls ./$d/*; cd ..; done",
    "escape": "d=a; ls ./\\$d/*",
    "comment": "# d=a\nls ./$d/*",
    "comment holding a quote": "d=a # it's\nls ./$d/*",
    "open quote": "d=a; ls './$d/*",
    "loop never closed": "for d in a; do ls ./$d/*",
    "no variable": "ls ./*",
}


class TestLiteralValueViews:
    @pytest.mark.parametrize(("command", "views"), SPELLED.values(), ids=SPELLED.keys())
    def test_every_value_is_written_out(self, command: str, views: list[str]) -> None:
        assert literal_value_views(command) == views

    @pytest.mark.parametrize("command", UNKNOWN.values(), ids=UNKNOWN.keys())
    def test_a_value_the_command_does_not_show_gives_none(self, command: str) -> None:
        assert literal_value_views(command) == []

    def test_too_many_values_give_none(self) -> None:
        items = " ".join(f"a{number}" for number in range(MAX_VIEWS + 1))
        assert literal_value_views(f"for d in {items}; do ls ./$d/*; done") == []

    def test_a_long_command_costs_little(self) -> None:
        started = time.monotonic()
        literal_value_views("d=a; " + "ls ./$d/*; " * 50_000)
        literal_value_views("".join(f"d{number}=a; ls $d{number}; " for number in range(20_000)))
        assert time.monotonic() - started < 10
