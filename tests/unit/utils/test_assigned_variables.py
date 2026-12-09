"""Views of a Bash command with its own literal variable assignments substituted (GitHub #484)."""

import pytest

from claude_code_hooks_daemon.utils.assigned_variables import (
    MAX_ASSIGNED_VIEWS,
    AssignedViewsCapError,
    assigned_variable_views,
)
from claude_code_hooks_daemon.utils.resolution_failure import ResolutionFailedError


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
            ("x=ab; cat ${x:-q}", None),
        ],
    )
    def test_view(self, command: str, view: str | None) -> None:
        assert assigned_variable_views(command) == ([] if view is None else [view])

    def test_a_name_assigned_twice_yields_a_view_per_value(self) -> None:
        views = assigned_variable_views("x=ab; x=cd; cat $x")
        assert sorted(views) == ["x=ab; x=cd; cat ab", "x=ab; x=cd; cat cd"]

    def test_combinations_past_the_cap_raise_a_resolution_failure(self) -> None:
        names = [f"v{i}" for i in range(8)]
        assignments = "; ".join(f"{name}=a; {name}=b" for name in names)
        command = assignments + "; cat " + "".join("$" + name for name in names)
        assert 2 ** len(names) > MAX_ASSIGNED_VIEWS
        with pytest.raises(AssignedViewsCapError):
            assigned_variable_views(command)
        assert issubclass(AssignedViewsCapError, ResolutionFailedError)

    def test_no_dollar_means_no_view(self) -> None:
        assert assigned_variable_views("x=ab; cat x") == []
