"""Scratch-sweep progress lines (issue #617): a long walk is never silent."""

from __future__ import annotations

from claude_code_hooks_daemon.core.scratch_progress import SweepProgress


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _progress(
    clock: _Clock, every_seconds: float = 5.0, every_entries: int = 100
) -> tuple[SweepProgress, list[str]]:
    lines: list[str] = []
    return (
        SweepProgress(
            lines.append, clock=clock, every_seconds=every_seconds, every_entries=every_entries
        ),
        lines,
    )


class TestSweepProgress:
    def test_the_start_and_the_end_of_a_root_are_always_said(self) -> None:
        progress, lines = _progress(_Clock())
        progress("/p/untracked/scratch", 0, 3)
        progress("/p/untracked/scratch", 1, 3)
        progress("/p/untracked/scratch", 3, 3)
        assert lines == [
            "scratch-sweep: judging 3 entries of /p/untracked/scratch",
            "scratch-sweep: judged 3/3 entries of /p/untracked/scratch (0s)",
        ]

    def test_a_line_every_n_entries(self) -> None:
        progress, lines = _progress(_Clock(), every_entries=2)
        for done in range(6):
            progress("/r", done, 9)
        assert lines[1:] == [
            "scratch-sweep: judged 2/9 entries of /r (0s)",
            "scratch-sweep: judged 4/9 entries of /r (0s)",
        ]

    def test_a_line_every_few_seconds_however_slow_the_entries(self) -> None:
        clock = _Clock()
        progress, lines = _progress(clock, every_seconds=5.0)
        progress("/r", 0, 1000)
        clock.now = 4.0
        progress("/r", 1, 1000)
        clock.now = 6.0
        progress("/r", 2, 1000)
        clock.now = 8.0
        progress("/r", 3, 1000)
        assert lines[1:] == ["scratch-sweep: judged 2/1000 entries of /r (6s)"]

    def test_an_empty_root_says_so_once(self) -> None:
        progress, lines = _progress(_Clock())
        progress("/r", 0, 0)
        assert lines == ["scratch-sweep: judging 0 entries of /r"]

    def test_a_note_is_written_as_it_is(self) -> None:
        progress, lines = _progress(_Clock())
        progress.note("read 12 processes")
        assert lines == ["scratch-sweep: read 12 processes"]
