"""Views of a Bash command with its own literal variable assignments substituted (GitHub #484)."""

import time

import pytest

from claude_code_hooks_daemon.utils.assigned_variables import (
    MAX_SPELLINGS,
    MAX_WORD_SPELLINGS,
    assigned_variable_views,
)
from tests.load_scaling import scaled_seconds


class TestSubstitution:
    @pytest.mark.parametrize(
        ("command", "view"),
        [
            ("x=ab; y=cd; cat $x$y", "x=ab; y=cd; cat abcd"),
            ('x=ab; y=cd; cat "$x$y"', 'x=ab; y=cd; cat "abcd"'),
            ("x=ab; y=cd; cat ${x}${y}", "x=ab; y=cd; cat abcd"),
            ("x=ab y=cd; cat $x$y", "x=ab y=cd; cat abcd"),
            ("x=ab; cat ${x}cd", "x=ab; cat abcd"),
            ("x='a b'; cat $x", None),
            ("x='ab'; cat $x", "x='ab'; cat ab"),
            ('x="ab"; cat $x', 'x="ab"; cat ab'),
            ("x=$'a\\x62'; cat $x", "x=$'a\\x62'; cat ab"),
            ("export x=ab; cat $x", "export x=ab; cat ab"),
            ("x=ab; echo $(cat $x)", "x=ab; echo $(cat ab)"),
            ("x=ab; cat $xy", None),
            ("x=ab; cat '$x'", None),
            ("x=ab; cat \\$x", None),
            ("x=$(pwd); cat $x", None),
            ("x=a*; cat $x", None),
            ("cat $x", None),
            ("x=ab; cat ${x}q", "x=ab; cat abq"),
            ("cat ${x:-ab}", "cat ab"),
            ("cat ${x:=ab}", "cat ab"),
            ("printf -v x ab; cat $x", "printf -v x ab; cat ab"),
            ("printf -v x 'a%s'; cat $x", None),
            ("x=ab; echo x$x.txt", "x=ab; echo xab.txt"),
        ],
    )
    def test_view(self, command: str, view: str | None) -> None:
        assert assigned_variable_views(command) == ([] if view is None else [view])

    def test_a_name_assigned_twice_yields_a_view_per_value(self) -> None:
        views = assigned_variable_views("x=ab; x=cd; cat $x")
        assert sorted(views) == ["x=ab; x=cd; cat ab", "x=ab; x=cd; cat cd"]

    def test_an_append_extends_the_latest_value(self) -> None:
        views = assigned_variable_views("x=a; x+=b; x+=c; cat $x")
        assert sorted(views) == [
            "x=a; x+=b; x+=c; cat a",
            "x=a; x+=b; x+=c; cat ab",
            "x=a; x+=b; x+=c; cat abc",
        ]

    def test_a_default_word_joins_the_assigned_values(self) -> None:
        views = assigned_variable_views("x=ab; cat ${x:-cd}")
        assert sorted(views) == ["x=ab; cat ab", "x=ab; cat cd"]

    def test_keep_decides_which_spellings_become_views(self) -> None:
        asked: list[str] = []

        def keep(spelling: str) -> bool:
            asked.append(spelling)
            return spelling == "abcd"

        views = assigned_variable_views("x=ab; x=zz; y=cd; cat $x$y", keep)
        assert views == ["x=ab; x=zz; y=cd; cat abcd"]
        assert sorted(asked) == ["abcd", "zzcd"]

    def test_each_word_is_spelled_from_its_own_names_only(self) -> None:
        asked: list[str] = []
        command = "a=1; a=2; a=3; a=4; b=5; b=6; b=7; b=8; echo $a; echo $b"
        assigned_variable_views(command, lambda spelling: asked.append(spelling) is None)
        assert sorted(asked) == ["1", "2", "3", "4", "5", "6", "7", "8"]


class TestBoundedWork:
    """No command makes the reading fail, and its work stays polynomial."""

    def test_a_counter_assigned_seventeen_times_is_spelled_per_value(self) -> None:
        command = "; ".join(f"i={n}" for n in range(17)) + "; echo $i"
        views = assigned_variable_views(command)
        assert len(views) == 17
        assert views[-1].endswith("echo 16")

    def test_five_names_assigned_twice_in_one_word_fall_back_to_windows(self) -> None:
        names = ["a", "b", "c", "d", "e"]
        assignments = "; ".join(f"{name}=1; {name}=2" for name in names)
        command = assignments + "; echo " + "".join("$" + name for name in names)
        assert 2 ** len(names) > MAX_WORD_SPELLINGS
        asked: list[str] = []
        assigned_variable_views(command, lambda spelling: asked.append(spelling) is None)
        assert len(asked) <= len(names) * 2 + (len(names) - 1) * 4
        assert "12" in asked

    def test_an_adjacent_pair_is_still_joined_past_the_word_cap(self) -> None:
        noise = "; ".join(f"x=n{n}" for n in range(MAX_WORD_SPELLINGS + 1))
        command = f"{noise}; x=ab; y=cd; cat $x$y"
        views = assigned_variable_views(command, lambda spelling: spelling == "abcd")
        assert views == [f"{noise}; x=ab; y=cd; cat abcd"]

    def test_a_hundred_assignments_finish_fast(self) -> None:
        names = [f"v{n}" for n in range(100)]
        command = (
            "; ".join(f"i={n}" for n in range(100))
            + "; "
            + "; ".join(f"{name}=a; {name}=b" for name in names)
            + "; echo $i "
            + "".join("$" + name for name in names)
        )
        started = time.monotonic()
        assigned_variable_views(command, lambda _spelling: False)
        assert time.monotonic() - started < scaled_seconds(0.2)

    def test_spelling_stops_at_the_command_cap(self) -> None:
        command = "; ".join(f"i={n}" for n in range(MAX_SPELLINGS + 50)) + "; echo $i"
        asked: list[str] = []
        assigned_variable_views(command, lambda spelling: asked.append(spelling) is None)
        assert len(asked) == MAX_SPELLINGS

    def test_no_dollar_means_no_view(self) -> None:
        assert assigned_variable_views("x=ab; cat x") == []
