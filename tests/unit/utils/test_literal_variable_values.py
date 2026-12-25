"""A command spelled with the literal values it gives its own variables (GitHub #1128)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.literal_variable_values import MAX_VIEWS, literal_value_views
from tests.load_scaling import scaled_seconds

#: ``(command, every way it reads once the variables are written out)``.
SPELLED = {
    "loop": (
        'for d in a b; do ls "./$d"/*; done',
        ['for d in a b; do ls "./a"/*; done', 'for d in a b; do ls "./b"/*; done'],
    ),
    "assignment": ("d=a; ls ./$d/*", ["d=a; ls ./a/*"]),
    "one value given on": ("d=a; e=$d; ls ./$e/*", ["d=a; e=a; ls ./a/*"]),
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
    "after a redirection with a number": ("d=a; ls ./$d/* 2>f", ["d=a; ls ./a/* 2>f"]),
    "after a file opened both ways": ("d=a; ls ./$d/* <>f", ["d=a; ls ./a/* <>f"]),
    "beside a printed text": (
        "d=a; printf '%s ' $d; ls ./$d/*",
        ["d=a; printf '%s ' a; ls ./a/*"],
    ),
    "beside a test": (
        "for d in a b; do [ -d $d ] && ls $d/*; done",
        [
            "for d in a b; do [ -d a ] && ls a/*; done",
            "for d in a b; do [ -d b ] && ls b/*; done",
        ],
    ),
    "beside a comparison of texts": (
        "d=a; [[ $d == b ]] || ls $d/*",
        ["d=a; [[ a == b ]] || ls a/*"],
    ),
    "beside a command with its own variable": ("d=a; X=1 ls $d/*", ["d=a; X=1 ls a/*"]),
    "beside a timed command": ("d=a; time ls $d/*", ["d=a; time ls a/*"]),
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
    "sourced file after a variable": "d=a; X=1 . ./x; ls ./$d/*",
    "sourced file after an appended variable": "d=a; X+=1 . ./x; ls ./$d/*",
    "sourced file after a variable and a redirection": "d=a; X=1 >f . ./x; ls ./$d/*",
    "sourced file after a substitution": "d=a; X=$(y) . ./x; ls ./$d/*",
    "sourced file after a substitution with more": "d=a; X=$(y)z . ./x; ls ./$d/*",
    "sourced file after a redirection with a number": "d=a; 2>f . ./x; ls ./$d/*",
    "sourced file after a file opened both ways": "d=a; <>f . ./x; ls ./$d/*",
    "sourced file after a numbered file opened both ways": "d=a; 1<>f . ./x; ls ./$d/*",
    "sourced file after a variable and a file opened both ways": ("d=a; X=1 <>f . ./x; ls ./$d/*"),
    "redirection without a word": "d=a; > < f; ls ./$d/*",
    "sourced file after an option of time": "d=a; time -p . ./x; ls ./$d/*",
    "sourced through a builtin after a variable": "d=a; X=1 command . ./x; ls ./$d/*",
    "sourced by braces": "d=a; {.,./x}; ls ./$d/*",
    "printf with its option in a variable": "d=a; o=-vd; printf $o .; ls ./$d/*",
    "printf with its option in a variable alone": "d=a; o=-v; printf $o d .; ls ./$d/*",
    "printf with its option in braces": "d=a; printf {-vd,x}; ls ./$d/*",
    "printf with its option from a glob": "d=a; printf * x; ls ./$d/*",
    "printf after a redirection": "d=a; printf >f -vd x; ls ./$d/*",
    "printf after a redirection with a number": "d=a; printf 2>f -vd x; ls ./$d/*",
    "printf counting": "d=a; printf %n d; ls ./$d/*",
    "printf counting after text": "d=a; printf '1 %n' d; ls ./$d/*",
    "printf counting into a name it is handed": "d=a; printf '%5ln' $1; ls ./$d/*",
    "number of a file": "d=a; exec {d}>/dev/null; ls ./$d/*",
    "number of a file after a group": "d=a; { :; } {d}>/dev/null; ls ./$d/*",
    "counted in a comparison": "d=a; [[ d++ -eq 0 ]]; ls ./$d/*",
    "counted before a comparison": "d=a; [[ ++d -eq 1 ]]; ls ./$d/*",
    "counted under a minus": "d=a; [[ 0 -eq -d++ ]]; ls ./$d/*",
    "counted through another variable": "d=a; e=d++; [[ e -eq 0 ]]; ls ./$d/*",
    "counted by what another variable holds": "d=a; [[ $1 -eq 0 ]]; ls ./$d/*",
    "counted in a subscript": "d=a; z[d++]=1; ls ./$d/*",
    "counted in a subscript it does not know": "d=a; z[$1]=1; ls ./$d/*",
    "counted in a tested subscript": "d=a; [ -v $1 ]; ls ./$d/*",
    "name in quotes": 'd=a; x "d"; ls ./$d/*',
    "name in two quoted parts": "dd=a; x 'd'\"d\"; ls ./$dd/*",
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
    "directory changed in a loop after a variable": ("for d in a b; do X=1 cd ..; cat $d/*; done"),
    "directory changed in a loop after a redirection": (
        "for d in a b; do 2>f cd ..; cat $d/*; done"
    ),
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
        half = " ".join(f"a{number}" for number in range(MAX_VIEWS))
        first = literal_value_views(f"for d in {half}; do for e in x y; do ls $d/$e; done; done")
        assert len(first) <= MAX_VIEWS
        assert literal_value_views(f"for d in {items}; do ls ./$d/*; done") == []

    def test_a_long_command_costs_little(self) -> None:
        started = time.monotonic()
        literal_value_views("d=a; " + "ls ./$d/*; " * 50_000)
        literal_value_views("a0=x; " + "".join(f"a{n + 1}=$a{n}; " for n in range(5_000)))
        literal_value_views("".join(f"d{number}=a; ls $d{number}; " for number in range(20_000)))
        assert time.monotonic() - started < scaled_seconds(10)


class TestAValueBuiltFromAnother:
    def test_it_is_written_out_too(self) -> None:
        assert literal_value_views("s=/a/top; w=$s/x; mv $w/p $w/q") == [
            "s=/a/top; w=/a/top/x; mv /a/top/x/p /a/top/x/q"
        ]

    def test_a_quoted_name_in_a_value_stays_text(self) -> None:
        for view in literal_value_views("x=a; d='$x'; ls ./$d/f"):
            assert "ls ./a/f" not in view

    def test_one_built_from_an_unknown_value_is_left(self) -> None:
        assert literal_value_views("w=$s/x; ls $w/q") == []

    @pytest.mark.parametrize(
        ("command", "named", "never_named"),
        [
            ("s=a; w=$s/x; s=keys; cat $w/k", ["cat a/x/k"], []),
            ("s=a; w=$s; s=keys; w=$s; cat $w/k", ["cat keys/k"], []),
            ("s=a; w='$s/x'; cat $w", [], ["cat a/x"]),
            ("w=$s/x; s=keys; cat $w/k", [], ["cat a/x/k"]),
        ],
    )
    def test_the_value_it_had_is_the_one_written_out(
        self, command: str, named: list[str], never_named: list[str]
    ) -> None:
        views = literal_value_views(command)
        assert all(any(text in view for view in views) for text in named) or views == [], views
        assert not any(text in view for view in views for text in never_named), views

    @pytest.mark.parametrize(
        "command",
        [
            """s="a'b"; grep -r x "$s\"""",
            """s='a"b'; grep -r x "$s\"""",
            """s=ab; w="'$s'"; grep -r x "$w\"""",
            """for s in "a'b"; do grep -r x "$s"; done""",
        ],
    )
    def test_a_quote_character_the_value_holds_is_never_dropped(self, command: str) -> None:
        for view in literal_value_views(command):
            assert 'x "ab"' not in view, view

    def test_two_words_in_one_value_are_not_written_out_as_one(self) -> None:
        for view in literal_value_views('s="a b"; w=$s/x; cat $w'):
            assert "cat a" not in view, view

    def test_a_value_doubled_past_the_bounds_is_left_as_a_variable(self) -> None:
        command = "s=a; w=$s; " + "w=$w/$w; " * 6 + "cat $w/k"
        views = literal_value_views(command)
        assert len(views) <= MAX_VIEWS
        assert all("cat $w/k" in view or "cat a" in view for view in views), views
