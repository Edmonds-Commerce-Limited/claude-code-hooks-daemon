"""A literal assigned after a command in an `&&` chain is known to that chain (GitHub #1033).

`cd D && O=x && echo > $O/f`: the echo runs only if `O=x` ran, so `$O` is `x`
there. Anywhere the assignment may not have run (after `;`, `||` or `&`, or before
it), the name stays unknown.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.shell_segmentation import known_variables


class TestTheRestOfTheChainKnowsIt:
    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("cd /d && O=/r/s && echo x > $O/f", {"O": "/r/s"}),
            ("cd /d && V=/r/a && O=/r/s && echo x > $O/f", {"V": "/r/a", "O": "/r/s"}),
            # A braced `${O}` makes the statement read as nesting, so it is never
            # read for assignments (a limit for leading assignments too).
            ("cd /d && O=/r/s && a && echo x > $O/f", {"O": "/r/s"}),
            # A pipeline binds tighter than `&&`: it runs only if O= ran.
            ("cd /d && O=/r/s && git archive t | tar -x -C $O && ls $O", {"O": "/r/s"}),
            ("G=/r/g && cd $G/c && O=/r/s && echo > $O/f", {"G": "/r/g", "O": "/r/s"}),
        ],
    )
    def test_a_reader_later_in_the_chain(self, command: str, expected: dict[str, str]) -> None:
        assert known_variables(command) == expected


class TestWhereTheAssignmentMayNotHaveRun:
    @pytest.mark.parametrize(
        "command",
        [
            # After `;` the reader runs even when the cd failed and O= never ran.
            "cd /d && O=/r/s; echo x > $O/f",
            "cd /d && O=/r/s && a\necho x > $O/f",
            # `a && O=x && b || c $O` runs c when a failed.
            "cd /d && O=/r/s && b || echo x > $O/f",
            # A background job ends the list: c runs whatever happened before.
            "cd /d && O=/r/s && b & echo x > $O/f",
            # Read before it is set.
            "cd /d && echo $O && O=/r/s && echo > $O/f",
        ],
    )
    def test_the_name_stays_unknown(self, command: str) -> None:
        assert "O" not in known_variables(command)

    def test_a_leading_assignment_is_still_known_everywhere(self) -> None:
        assert known_variables("O=/r/s && cd /d; echo > $O/f") == {"O": "/r/s"}
