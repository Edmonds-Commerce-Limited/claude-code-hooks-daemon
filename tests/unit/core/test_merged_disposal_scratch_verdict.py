"""GitHub #861: a merged worktree's scratch is deleted only when the sweep says DISPOSABLE.

The scratch sweep keeps an entry whose verdict is UNCERTAIN (a file no no-value proof
covers) or REFERENCED (a tracked file names it). Disposing of a merged worktree must
keep it too, and say why, instead of deleting hand-written work with the worktree.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.merged_worktree_disposal import (
    Disposal,
    dispose_leftovers,
    merged_leftovers_disposable,
    scratch_keeper,
)
from tests.unit.core.test_merged_worktree_disposal import _git

_CONFIG = ScratchConfig()


def _later() -> float:
    return time.time() + 48 * 3600


def _worktree(tmp_path: Path) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text("untracked/\n")
    (main / "tracked.txt").write_text("t")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(wt))
    return wt


def _scratch_file(wt: Path, relative: str, text: str) -> Path:
    path = wt / "untracked" / "scratch" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _run(wt: Path, tmp_path: Path) -> Disposal:
    return dispose_leftovers(
        wt,
        events_path=tmp_path / "e.jsonl",
        prove_merged=lambda _worktree: None,
        process_cwds=lambda: {1: Path("/elsewhere")},
        scratch=_CONFIG,
        now=_later(),
    )


def _disposable(wt: Path) -> bool:
    return merged_leftovers_disposable(wt, ("untracked/scratch/",), scratch=_CONFIG, now=_later())


def test_an_uncovered_hand_written_file_keeps_the_scratch(tmp_path: Path) -> None:
    wt = _worktree(tmp_path)
    draft = _scratch_file(wt, "draft/draft.py", "def unfinished():\n    return 42\n")
    assert _disposable(wt) is False
    assert _run(wt, tmp_path).deleted is False
    assert draft.read_text().startswith("def unfinished")
    keeper = scratch_keeper(wt, _CONFIG, _later())
    assert keeper is not None
    assert "draft is UNCERTAIN" in keeper


def test_an_uncovered_file_inside_a_session_keeps_the_scratch(tmp_path: Path) -> None:
    wt = _worktree(tmp_path)
    session = "s-20261101T000000Z-abcdefgh"
    draft = _scratch_file(wt, f"{session}/entry/draft.py", "x = 1\n")
    assert _run(wt, tmp_path).deleted is False
    assert draft.exists()
    keeper = scratch_keeper(wt, _CONFIG, _later())
    assert keeper is not None
    assert f"{session}/entry is UNCERTAIN" in keeper


def test_a_referenced_entry_keeps_the_scratch(tmp_path: Path) -> None:
    wt = _worktree(tmp_path)
    (wt / "docs").mkdir()
    (wt / "docs" / "ref.md").write_text("evidence in untracked/scratch/evidence.log\n")
    _git(wt, "add", "docs/ref.md")
    _git(wt, "commit", "-q", "-m", "reference")
    evidence = _scratch_file(wt, "evidence.log", "the run that proved it\n")
    assert _run(wt, tmp_path).deleted is False
    assert evidence.exists()
    keeper = scratch_keeper(wt, _CONFIG, _later())
    assert keeper is not None
    assert "evidence.log is REFERENCED" in keeper


def test_one_uncovered_entry_among_disposable_ones_keeps_all(tmp_path: Path) -> None:
    wt = _worktree(tmp_path)
    noise = _scratch_file(wt, "noise.log", "noise\n")
    draft = _scratch_file(wt, "notes/plan-draft.py", "x = 1\n")
    assert _run(wt, tmp_path).deleted is False
    assert noise.exists()
    assert draft.exists()


def test_a_classification_that_raises_keeps_the_scratch_and_does_not_propagate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.core.scratch_apply import ScratchSources

    def broken(self: ScratchSources, sweep_root: object, scan_cache: object = None) -> object:
        raise RuntimeError("classification broke")

    monkeypatch.setattr(ScratchSources, "classify", broken)
    wt = _worktree(tmp_path)
    old = _scratch_file(wt, "old.log", "noise\n")
    assert _disposable(wt) is False
    assert _run(wt, tmp_path).deleted is False
    assert old.exists()
    keeper = scratch_keeper(wt, _CONFIG, _later())
    assert keeper is not None
    assert "classification failed (RuntimeError)" in keeper


def test_an_unreadable_process_does_not_make_a_disposable_entry_stuck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-root host lists own-uid processes it cannot read (CI does): liveness is the
    disposal's own check at the delete, so the verdict must not turn into STUCK for them."""
    import dataclasses

    from claude_code_hooks_daemon.core import scratch_liveness

    real = scratch_liveness.read_process_cwds

    def with_unreadable(
        *,
        proc_root: Path = scratch_liveness.PROC_ROOT,
        own_pid: int | None = None,
        euid: int | None = None,
        checkout_owners: frozenset[int] = frozenset(),
    ) -> scratch_liveness.ProcessCwdReading:
        reading = real(
            proc_root=proc_root, own_pid=own_pid, euid=euid, checkout_owners=checkout_owners
        )
        return dataclasses.replace(reading, unreadable=(999_999,))

    monkeypatch.setattr(scratch_liveness, "read_process_cwds", with_unreadable)
    wt = _worktree(tmp_path)
    _scratch_file(wt, "old.log", "noise\n")
    assert scratch_keeper(wt, _CONFIG, _later()) is None
    assert _disposable(wt) is True
    assert _run(wt, tmp_path).deleted is True


def test_a_disposable_entry_is_still_deleted(tmp_path: Path) -> None:
    wt = _worktree(tmp_path)
    _scratch_file(wt, "old.log", "noise\n")
    _scratch_file(wt, "s-20261101T000000Z-abcdefgh/entry/a.log", "noise\n")
    assert _disposable(wt) is True
    assert scratch_keeper(wt, _CONFIG, _later()) is None
    assert _run(wt, tmp_path).deleted is True
    assert not (wt / "untracked" / "scratch").exists()
