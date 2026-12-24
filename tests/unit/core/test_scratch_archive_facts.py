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
from claude_code_hooks_daemon.core.scratch_liveness import BackgroundRecords, ProcessCwdReading

ROOT = Path("/p/untracked/scratch")
QUIET = ProcessCwdReading({1: Path("/elsewhere")}, ())
NO_BACKGROUND = BackgroundRecords(())


def holders_of(
    reading: ProcessCwdReading = QUIET, background: BackgroundRecords = NO_BACKGROUND
) -> EntryHolders:
    return entry_holders(
        "e", root=ROOT, relative_root="untracked/scratch", reading=reading, background=background
    )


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

    def test_a_background_command_is_named(self) -> None:
        command = f"make -C {ROOT / 'e'} TOKEN=SECRETVALUE"
        found = holders_of(background=BackgroundRecords((command,)))
        assert found.holders == ("a background command (make) names it",)

    @pytest.mark.parametrize(
        ("reading", "background", "reason"),
        [
            (ProcessCwdReading({1: Path("/x")}, (5,)), NO_BACKGROUND, "1 process(es) unreadable"),
            (ProcessCwdReading({}, ()), NO_BACKGROUND, "no process working directory"),
            (QUIET, BackgroundRecords((), error="records unreadable"), "records unreadable"),
        ],
    )
    def test_unknown_liveness_is_reported_as_the_reason(
        self, reading: ProcessCwdReading, background: BackgroundRecords, reason: str
    ) -> None:
        found = holders_of(reading, background)
        assert found.held is True
        assert reason in found.unknown
        assert found.describe().startswith("liveness unknown: ")
