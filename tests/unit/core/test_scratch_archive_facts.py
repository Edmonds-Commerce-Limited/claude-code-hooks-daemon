"""The apply run's fresh facts: entry liveness and references (Plan 00627 Task 3.8 unit C).

``entry_in_use`` is the claim's liveness re-check. It must look under BOTH the
entry's name and its ``.sweeping-`` claim name, and must NOT read the root's
ctime or any minimum-age signal: the claim's own rename bumps the root's ctime,
so that signal would make every claim refuse itself.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive_facts import (
    EntryHolders,
    LazyReferences,
    SharedReading,
    container_in_use,
    entry_holders,
    entry_in_use,
)
from claude_code_hooks_daemon.core.scratch_liveness import BackgroundRecords, ProcessCwdReading
from claude_code_hooks_daemon.core.scratch_references import ReferenceSet

ROOT = Path("/p/untracked/scratch")
QUIET = ProcessCwdReading({1: Path("/elsewhere")}, ())
NO_BACKGROUND = BackgroundRecords(())


def live(
    name: str = "e",
    *,
    reading: ProcessCwdReading = QUIET,
    background: BackgroundRecords = NO_BACKGROUND,
    lifetime_only: bool = False,
) -> bool:
    return entry_in_use(
        name,
        root=ROOT,
        relative_root="untracked/scratch",
        reading=reading,
        background=background,
        lifetime_only=lifetime_only,
    )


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

    def test_a_cwd_is_named_with_its_pid_and_shortened_command_line(self) -> None:
        long_command = "gh run watch " + "x" * 300
        reading = ProcessCwdReading(
            {1: Path("/elsewhere"), 7: ROOT / "e" / "deep"},
            (),
            texts={7: f"{long_command}\n\0\nPWD=/q"},
        )
        found = holders_of(reading)
        assert found.held is True
        (line,) = found.holders
        assert line.startswith("process 7 (gh run watch xxx")
        assert line.endswith("...) has its working directory inside")
        assert "PWD" not in line
        assert len(line) < 200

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
        found = holders_of(background=BackgroundRecords((f"make -C {ROOT / 'e'}",)))
        assert found.holders == (f"background command `make -C {ROOT / 'e'}` names it",)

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


class TestEntryInUse:
    def test_nothing_in_use(self) -> None:
        assert live() is False

    @pytest.mark.parametrize("held", ["e", ".sweeping-e", "e/deep", ".sweeping-e/deep"])
    def test_a_cwd_under_either_name_is_live(self, held: str) -> None:
        reading = ProcessCwdReading({1: Path("/elsewhere"), 7: ROOT / held}, ())
        assert live(reading=reading) is True

    def test_a_sibling_sharing_the_prefix_is_not_the_entry(self) -> None:
        reading = ProcessCwdReading({7: ROOT / "ee"}, ())
        assert live(reading=reading) is False

    @pytest.mark.parametrize("held", ["e/log", ".sweeping-e/log", "e/deep/lib.so"])
    def test_a_file_held_open_under_either_name_is_live(self, held: str) -> None:
        """DESIGN.md open-descriptor row: a cwd elsewhere does not hide an open file."""
        reading = ProcessCwdReading({7: Path("/elsewhere")}, (), {7: (ROOT / held,)})
        assert live(reading=reading) is True

    def test_a_file_open_in_a_sibling_sharing_the_prefix_is_not_the_entry(self) -> None:
        reading = ProcessCwdReading({7: Path("/elsewhere")}, (), {7: (ROOT / "ee" / "log",)})
        assert live(reading=reading) is False

    def test_an_unreadable_pid_that_may_be_privileged_is_live(self) -> None:
        """#741 review: a sudo or setuid process may hold the entry where nothing shows it."""
        assert live(reading=ProcessCwdReading({1: Path("/elsewhere")}, (9,))) is True

    def test_a_plain_own_unreadable_pid_alone_does_not_hold_the_entry(self) -> None:
        """GitHub #617/#732: the entry's age protects it, not a refusal."""
        reading = ProcessCwdReading({1: Path("/elsewhere")}, (), unreadable_own=(9,))
        assert live(reading=reading) is False

    def test_a_readable_cwd_holds_the_entry_beside_a_plain_own_unreadable_pid(self) -> None:
        reading = ProcessCwdReading({1: Path("/elsewhere"), 7: ROOT / "e"}, (), unreadable_own=(9,))
        assert live(reading=reading) is True

    def test_a_lifetime_only_entry_is_held_by_a_plain_own_unreadable_pid(self) -> None:
        """An unreadable agent of ours may be writing in an entry only its lifetime made due."""
        reading = ProcessCwdReading({1: Path("/elsewhere")}, (), unreadable_own=(9,))
        assert live(reading=reading, lifetime_only=True) is True

    def test_a_lifetime_only_entry_is_free_when_no_own_pid_is_unreadable(self) -> None:
        assert live(lifetime_only=True) is False

    def test_a_ttl_due_entry_is_free_beside_a_plain_own_unreadable_pid(self) -> None:
        reading = ProcessCwdReading({1: Path("/elsewhere")}, (), unreadable_own=(9,))
        assert live(reading=reading, lifetime_only=False) is False

    def test_no_cwds_at_all_is_live(self) -> None:
        assert live(reading=ProcessCwdReading({}, ())) is True

    def test_unreadable_background_records_are_live(self) -> None:
        assert live(background=BackgroundRecords((), error="torn")) is True

    @pytest.mark.parametrize(
        "command",
        [
            "tail -f /p/untracked/scratch/e/log",
            "tail -f /p/untracked/scratch/.sweeping-e/log",
            "make -C untracked/scratch/e",
            "make -C untracked/scratch/.sweeping-e",
        ],
    )
    def test_a_background_command_naming_either_path_is_live(self, command: str) -> None:
        assert live(background=BackgroundRecords((command,))) is True

    @pytest.mark.parametrize(
        "command",
        [
            "tail -f /p/untracked/scratch/ee/log",
            "make -C untracked/scratch/e2",
            "cat untracked/scratch/e.bak",
        ],
    )
    def test_a_background_command_naming_a_sibling_sharing_the_prefix_is_not_live(
        self, command: str
    ) -> None:
        """Plan 00646: a whole path component is matched, so ``e`` is not ``ee`` or ``e2``."""
        assert live(background=BackgroundRecords((command,))) is False

    @pytest.mark.parametrize(
        "text", ["make -C /p/untracked/scratch/e", "OUT=untracked/scratch/.sweeping-e/log"]
    )
    def test_a_live_process_naming_either_path_is_live(self, text: str) -> None:
        """Plan 00646: a job without a tracked record is still held while it runs."""
        reading = ProcessCwdReading({7: Path("/elsewhere")}, (), {}, {7: text})
        assert live(reading=reading) is True

    def test_takes_no_age_signal_beyond_the_lifetime_flag(self) -> None:
        # The signature itself is the pin: no ctime, birth or min-age input exists; the
        # one flag says the classification found the entry due by its lifetime alone.
        import inspect

        params = set(inspect.signature(entry_in_use).parameters)
        assert params == {"name", "root", "relative_root", "reading", "background", "lifetime_only"}


class TestLazyReferences:
    def test_built_once_lazily(self) -> None:
        calls: list[int] = []

        def build() -> ReferenceSet:
            calls.append(1)
            return ReferenceSet(sites={"named": ("README.md",)})

        refs = LazyReferences(build)
        assert calls == []
        assert refs("named") is True
        assert refs("other") is False
        assert calls == [1]

    def test_unknown_set_is_referenced(self) -> None:
        refs = LazyReferences(lambda: ReferenceSet(unknown="git grep failed"))
        assert refs("anything") is True

    def test_an_unsearchable_name_is_referenced(self) -> None:
        refs = LazyReferences(lambda: ReferenceSet())
        assert refs("we ird$name") is True

    def test_a_build_that_raises_is_referenced_every_time(self) -> None:
        def build() -> ReferenceSet:
            raise OSError("no git")

        refs = LazyReferences(build)
        assert refs("a") is True
        assert refs("b") is True


class TestRootNamed:
    """Task 4.3: a session container is held by what names the parent root, not its siblings."""

    def test_a_site_naming_one_child_does_not_name_the_root(self) -> None:
        refs = LazyReferences(lambda: ReferenceSet(sites={"s-x": ("README.md",)}))
        assert refs.root_named() is False

    def test_a_root_site_or_an_unknown_set_names_the_root(self) -> None:
        assert LazyReferences(lambda: ReferenceSet(root_sites=("README.md",))).root_named()
        assert LazyReferences(lambda: ReferenceSet(unknown="no git")).root_named()

    def test_a_failed_build_names_the_root(self) -> None:
        def build() -> ReferenceSet:
            raise OSError("boom")

        assert LazyReferences(build).root_named() is True


class TestContainerInUse:
    """Plan 00646 Task 2.5: a session holds every child only by the sweep's own rule."""

    def held(
        self, reading: ProcessCwdReading, background: BackgroundRecords = NO_BACKGROUND
    ) -> bool:
        return container_in_use(
            "s-1",
            root=ROOT,
            relative_root="untracked/scratch",
            reading=reading,
            background=background,
        )

    def test_work_inside_one_child_holds_no_sibling(self) -> None:
        assert self.held(ProcessCwdReading({7: ROOT / "s-1" / "work"}, ())) is False

    def test_a_cwd_at_the_session_holds(self) -> None:
        assert self.held(ProcessCwdReading({7: ROOT / "s-1"}, ())) is True

    def test_text_naming_a_child_holds_no_sibling(self) -> None:
        reading = ProcessCwdReading({1: Path("/e")}, (), {}, {9: f"job {ROOT}/s-1/work/o"})
        assert self.held(reading) is False

    def test_unknown_liveness_holds(self) -> None:
        assert self.held(ProcessCwdReading({}, ())) is True
        assert self.held(QUIET, BackgroundRecords((), error="torn")) is True

    def test_a_plain_own_unreadable_pid_alone_does_not_hold_the_session(self) -> None:
        """GitHub #617/#732: the session's children are protected by their age instead."""
        assert self.held(ProcessCwdReading({1: Path("/e")}, (), unreadable_own=(4,))) is False

    def test_an_unreadable_pid_that_may_be_privileged_holds_the_session(self) -> None:
        assert self.held(ProcessCwdReading({1: Path("/e")}, (4,))) is True


class TestSharedReading:
    def test_entries_checked_in_one_instant_share_one_read(self) -> None:
        reads: list[int] = []

        def read() -> ProcessCwdReading:
            reads.append(1)
            return QUIET

        shared = SharedReading(read, lambda: 100.0)
        for _ in range(50):
            assert shared() is QUIET
        assert len(reads) == 1

    def test_a_reading_older_than_its_bound_is_read_again(self) -> None:
        now = [0.0]
        reads: list[int] = []

        def read() -> ProcessCwdReading:
            reads.append(1)
            return QUIET

        shared = SharedReading(read, lambda: now[0], max_age_seconds=2.0)
        shared()
        now[0] = 1.9
        shared()
        now[0] = 2.0
        shared()
        assert len(reads) == 2

    def test_a_clock_that_goes_backwards_reads_again(self) -> None:
        now = [10.0]
        reads: list[int] = []

        def read() -> ProcessCwdReading:
            reads.append(1)
            return QUIET

        shared = SharedReading(read, lambda: now[0])
        shared()
        now[0] = 5.0
        shared()
        assert len(reads) == 2

    def test_a_discarded_reading_is_read_again_at_once(self) -> None:
        reads: list[int] = []

        def read() -> ProcessCwdReading:
            reads.append(1)
            return QUIET

        shared = SharedReading(read, lambda: 100.0)
        shared()
        shared()
        shared.discard()
        shared()
        assert len(reads) == 2
