"""What holds an entry: the holders ``entry_holders`` names (Plan 00665).

It looks under BOTH the entry's name and its ``.sweeping-`` claim name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive_facts import (
    EntryHolders,
    entry_holders,
)
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading

ROOT = Path("/p/untracked/scratch")
QUIET = ProcessCwdReading({1: Path("/elsewhere")}, ())


def holders_of(reading: ProcessCwdReading = QUIET) -> EntryHolders:
    return entry_holders("e", root=ROOT, relative_root="untracked/scratch", reading=reading)


class TestEntryHolders:
    def test_nothing_holds_a_quiet_entry(self) -> None:
        found = holders_of()
        assert found == EntryHolders()
        assert found.held is False
        assert found.describe() == ""

    def test_a_cwd_is_named_with_its_pid_and_program_name_only(self) -> None:
        reading = ProcessCwdReading(
            {1: Path("/elsewhere"), 7: ROOT / "e" / "deep"},
            (),
            texts={7: "/usr/bin/gh run watch --token SECRETVALUE 42\n\0\nPWD=/q"},
        )
        found = holders_of(reading)
        assert found.held is True
        assert found.holders == ("process 7 (gh) has its working directory inside",)

    def test_an_open_path_and_a_command_line_are_named(self) -> None:
        reading = ProcessCwdReading(
            {1: Path("/elsewhere"), 8: Path("/elsewhere")},
            (),
            open_paths={1: (ROOT / "e" / "log",)},
            texts={8: f"tail -f {ROOT / 'e' / 'log'}"},
        )
        found = holders_of(reading)
        assert any("process 1" in line and "open" in line for line in found.holders)
        assert any("process 8" in line and "command line" in line for line in found.holders)

    @pytest.mark.parametrize("callers", [frozenset({8}), frozenset()], ids=["caller", "other"])
    def test_a_shell_this_command_runs_in_is_said_to_be_one_and_still_holds(
        self, callers: frozenset[int]
    ) -> None:
        reading = ProcessCwdReading(
            {1: Path("/elsewhere"), 8: Path("/elsewhere")},
            (),
            texts={8: f"bash -c run {ROOT / 'e'}"},
            callers=callers,
        )
        found = holders_of(reading)
        assert found.held is True
        assert len(found.holders) == 1
        assert found.holders[0].startswith("process 8 (bash) names it in its command line")
        assert ("this command was started from it" in found.holders[0]) is bool(callers)

    @pytest.mark.parametrize(
        "advice",
        [
            "the shell of this call: run the command alone, in a call that does not name the path",
            "a session started for this path: it has to end first",
        ],
        ids=["shell", "session"],
    )
    def test_the_advice_fits_each_kind_of_caller(self, advice: str) -> None:
        reading = ProcessCwdReading(
            {8: Path("/elsewhere")},
            (),
            texts={8: f"bash -c run {ROOT / 'e'}"},
            callers=frozenset({8}),
        )
        assert advice in holders_of(reading).holders[0]

    @pytest.mark.parametrize(
        ("reading", "reason"),
        [
            (ProcessCwdReading({1: Path("/x")}, (5,)), "1 process(es) unreadable"),
            (ProcessCwdReading({}, ()), "no process working directory"),
        ],
    )
    def test_unknown_liveness_is_reported_as_the_reason(
        self, reading: ProcessCwdReading, reason: str
    ) -> None:
        found = holders_of(reading)
        assert found.held is True
        assert reason in found.unknown
        assert found.describe().startswith("liveness unknown: ")
