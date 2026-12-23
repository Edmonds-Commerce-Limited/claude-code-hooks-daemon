"""``scratch retire --worktree-manifest <file>`` applies named entries to many worktrees (#1091).

One line per worktree, fields separated by TAB: ``<path>\\t<entry>\\t<entry>...``. Each worktree is
judged on its own by ``dispose_worktree_scratch``; the batch adds only the table, the budget and
the exit code.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_worktree_dispose
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_retire
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git
from tests.unit.core.test_scratch_worktree_dispose_named_1091 import (
    _ELSEWHERE,
    _events,
    _file,
)


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _add(gp: GitProject, name: str) -> Path:
    path = gp.tree.base / name
    git(gp.project, "worktree", "add", "-q", "-b", f"b-{name.replace(' ', '-')}", str(path))
    return path


def _manifest(gp: GitProject, *lines: str) -> Path:
    path = gp.tree.base / "manifest.tsv"
    path.write_text("\n".join(lines) + "\n")
    return path


def _args(
    gp: GitProject,
    manifest: Path,
    *,
    dry_run: bool = False,
    now: bool = True,
) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=gp.project,
        entries=[],
        worktree=None,
        worktree_manifest=str(manifest),
        dry_run=dry_run,
        now=now,
    )


def _run(args: argparse.Namespace, budget_clock: Callable[[], float] | None = None) -> int:
    return cmd_scratch_retire(
        args, environ={}, process_cwds=lambda: _ELSEWHERE, budget_clock=budget_clock
    )


class _Clock:
    """A budget clock that reads zero for ``calm`` calls, then far past any budget."""

    def __init__(self, calm: int) -> None:
        self.calm = calm
        self.calls = 0

    def __call__(self) -> float:
        self.calls += 1
        return 0.0 if self.calls <= self.calm else 1e9


class TestBatchRun:
    def test_three_worktrees_one_referenced_entry_kept_and_named_exit_one(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two, three = _add(gp, "wt-one"), _add(gp, "wt-two"), _add(gp, "wt-three")
        a = _file(one, "a.md")
        b = _file(two, "probe.md")
        c = _file(three, "c.md")
        commit_file(two, "docs/ref.md", "see untracked/scratch/probe.md\n")
        manifest = _manifest(gp, f"{one}\ta.md", f"{two}\tprobe.md", f"{three}\tc.md")
        code = _run(_args(gp, manifest))
        out = capsys.readouterr().out
        assert code == 1
        assert not a.exists()
        assert not c.exists()
        assert b.exists()
        assert "probe.md" in out
        assert "kept" in out
        assert "removed" in out
        kept_row = next(line for line in out.splitlines() if "probe.md" in line)
        assert "REFERENCED" in kept_row or "tracked" in kept_row.lower()
        assert len(_events(gp)) == 2

    def test_worktrees_are_judged_in_file_order(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two, three = _add(gp, "wt-zz"), _add(gp, "wt-aa"), _add(gp, "wt-mm")
        for path in (one, two, three):
            _file(path, "n.md")
        manifest = _manifest(gp, f"{one}\tn.md", f"{two}\tn.md", f"{three}\tn.md")
        assert _run(_args(gp, manifest)) == 0
        out = capsys.readouterr().out
        # File order, not sorted order: wt-zz, then wt-aa, then wt-mm.
        positions = [out.index(str(path)) for path in (one, two, three)]
        assert positions == sorted(positions)

    def test_all_removed_exits_zero(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two = _add(gp, "wt-one"), _add(gp, "wt-two")
        a = _file(one, "a.md")
        b = _file(two, "b.md")
        manifest = _manifest(gp, "# a comment", "", f"{one}\ta.md", f"{two}\tb.md")
        assert _run(_args(gp, manifest)) == 0
        assert not a.exists()
        assert not b.exists()
        assert "2 removed" in capsys.readouterr().out

    def test_an_unregistered_directory_is_one_refused_row_and_the_rest_run(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two = _add(gp, "wt-one"), _add(gp, "wt-two")
        stray = gp.tree.base / "stray"
        stray.mkdir()
        a = _file(one, "a.md")
        b = _file(two, "b.md")
        manifest = _manifest(gp, f"{one}\ta.md", f"{stray}\tx.md", f"{two}\tb.md")
        code = _run(_args(gp, manifest))
        out = capsys.readouterr().out
        assert code == 1
        assert not a.exists()
        assert not b.exists()
        assert "not a registered linked worktree" in out

    def test_a_process_inside_one_worktree_refuses_only_that_one(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two = _add(gp, "wt-one"), _add(gp, "wt-two")
        a = _file(one, "a.md")
        b = _file(two, "b.md")
        manifest = _manifest(gp, f"{one}\ta.md", f"{two}\tb.md")
        args = _args(gp, manifest)
        code = cmd_scratch_retire(args, environ={}, process_cwds=lambda: {7: one})
        assert code == 1
        assert a.exists()
        assert not b.exists()
        assert "refused" in capsys.readouterr().out


class TestPathsAndLines:
    def test_a_tab_separated_path_with_a_space_works(self, gp: GitProject) -> None:
        spaced = _add(gp, "wt with space")
        note = _file(spaced, "a.md")
        manifest = _manifest(gp, f"{spaced}\ta.md")
        assert _run(_args(gp, manifest)) == 0
        assert not note.exists()

    def test_a_space_separated_line_is_one_refused_row(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one = _add(gp, "wt-one")
        note = _file(one, "a.md")
        manifest = _manifest(gp, f"{one} a.md")
        code = _run(_args(gp, manifest))
        out = capsys.readouterr().out
        assert code == 1
        assert note.exists()
        assert "tab" in out
        assert "line 1" in out

    def test_a_relative_worktree_path_is_refused_and_not_judged(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        one, two = _add(gp, "wt-one"), _add(gp, "wt-two")
        a = _file(one, "a.md")
        b = _file(two, "b.md")
        # From the worktrees' parent the relative name WOULD resolve to wt-one: it is still refused.
        monkeypatch.chdir(gp.tree.base)
        manifest = _manifest(gp, "wt-one\ta.md", f"{two}\tb.md")
        code = _run(_args(gp, manifest))
        out = capsys.readouterr().out
        assert code == 1
        assert a.exists()
        assert not b.exists()
        assert "refused: line 1: worktree path must be absolute" in out
        assert len(_events(gp)) == 1

    def test_the_same_worktree_twice_refuses_the_second_and_names_the_first(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one = _add(gp, "wt-one")
        a = _file(one, "a.md")
        b = _file(one, "b.md")
        manifest = _manifest(gp, f"{one}\ta.md", f"{one}\tb.md")
        code = _run(_args(gp, manifest))
        out = capsys.readouterr().out
        assert code == 1
        assert not a.exists()
        assert b.exists()
        assert "already judged at line 1" in out
        assert len(_events(gp)) == 1


class TestBudget:
    def test_the_remaining_worktrees_are_not_judged_and_the_rerun_is_printed(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two, three = _add(gp, "wt-one"), _add(gp, "wt-two"), _add(gp, "wt-three")
        a = _file(one, "a.md")
        b = _file(two, "b.md")
        c = _file(three, "c.md")
        manifest = _manifest(gp, f"{one}\ta.md", f"{two}\tb.md", f"{three}\tc.md")
        # One read to start the run, one before the first worktree, then the budget is gone.
        code = _run(_args(gp, manifest), budget_clock=_Clock(calm=2))
        out = capsys.readouterr().out
        assert code == 1
        assert not a.exists()
        assert b.exists()
        assert c.exists()
        assert out.count("not judged: budget") == 2
        remaining = Path(f"{manifest}.remaining")
        assert str(remaining) in out
        assert f"re-run the rest: scratch retire --worktree-manifest {remaining}" in out
        assert remaining.read_text().splitlines() == [f"{two}\tb.md", f"{three}\tc.md"]

    def test_an_existing_remaining_file_is_never_overwritten(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one, two = _add(gp, "wt-one"), _add(gp, "wt-two")
        _file(one, "a.md")
        b = _file(two, "b.md")
        manifest = _manifest(gp, f"{one}\ta.md", f"{two}\tb.md")
        remaining = Path(f"{manifest}.remaining")
        earlier = b"an earlier run's rest\tkeep.md\n"
        remaining.write_bytes(earlier)
        code = _run(_args(gp, manifest), budget_clock=_Clock(calm=2))
        captured = capsys.readouterr()
        assert code == 1
        assert b.exists()
        assert remaining.read_bytes() == earlier
        assert "re-run the manifest from line 2" in captured.err
        assert "re-run the rest:" not in captured.out


class TestDryRun:
    def test_dry_run_removes_nothing_and_exits_zero_when_all_would_go(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one = _add(gp, "wt-one")
        a = _file(one, "a.md")
        manifest = _manifest(gp, f"{one}\ta.md")
        assert _run(_args(gp, manifest, dry_run=True)) == 0
        assert a.exists()
        assert "would" in capsys.readouterr().out

    def test_dry_run_exits_one_when_one_entry_would_be_kept(self, gp: GitProject) -> None:
        one, two = _add(gp, "wt-one"), _add(gp, "wt-two")
        a = _file(one, "a.md")
        _file(two, "probe.md")
        commit_file(two, "docs/ref.md", "see untracked/scratch/probe.md\n")
        manifest = _manifest(gp, f"{one}\ta.md", f"{two}\tprobe.md")
        assert _run(_args(gp, manifest, dry_run=True)) == 1
        assert a.exists()


class TestManifestRefusals:
    def test_a_missing_manifest_is_refused_before_anything_is_judged(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one = _add(gp, "wt-one")
        a = _file(one, "a.md")
        code = _run(_args(gp, gp.tree.base / "nope.tsv"))
        assert code != 0
        assert a.exists()
        assert "manifest" in capsys.readouterr().err

    def test_an_unreadable_manifest_is_refused_before_anything_is_judged(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        one = _add(gp, "wt-one")
        a = _file(one, "a.md")
        manifest = gp.tree.base / "binary.tsv"
        manifest.write_bytes(b"\xff\xfe\x00bad\n")
        code = _run(_args(gp, manifest))
        assert code != 0
        assert a.exists()
        assert "manifest" in capsys.readouterr().err

    def test_a_manifest_that_is_a_directory_is_refused(self, gp: GitProject) -> None:
        assert _run(_args(gp, gp.tree.base)) != 0


class TestParser:
    def test_exclusive_with_worktree(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as raised:
            build_parser().parse_args(
                ["scratch", "retire", "--worktree-manifest", "m.tsv", "--worktree", "/x"]
            )
        assert raised.value.code == 2
        assert "not allowed with" in capsys.readouterr().err

    def test_exclusive_with_bare_entries(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as raised:
            build_parser().parse_args(
                ["scratch", "retire", "--worktree-manifest", "m.tsv", "note.md"]
            )
        assert raised.value.code == 2
        assert "not allowed with" in capsys.readouterr().err

    def test_the_manifest_alone_parses(self) -> None:
        args = build_parser().parse_args(["scratch", "retire", "--worktree-manifest", "m.tsv"])
        assert args.worktree_manifest == "m.tsv"
        assert args.entries == []

    def test_the_help_has_the_mode_sentence(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch", "retire", "--help"])
        text = " ".join(capsys.readouterr().out.split())
        assert "--worktree-manifest" in text
        assert "Applies the named entries of many worktrees in one run" in text


class TestDeletionBeforeAWorktreeRefusal:
    def test_a_credentials_entry_deleted_before_the_refusal_still_has_its_removed_row(
        self,
        gp: GitProject,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        one = _add(gp, "wt-one")
        kept = _file(one, "a.md")
        folder = kept.parent / ".aws"
        folder.mkdir()
        (folder / "token.txt").write_text("TOPSEKRIT-value-7f3a")
        monkeypatch.setattr(
            scratch_worktree_dispose,
            "judge_scratch_root",
            lambda sources: (None, "classification incomplete"),
        )
        code = _run(_args(gp, _manifest(gp, f"{one}\ta.md")))
        out = capsys.readouterr().out
        assert code == 1
        assert not folder.exists()
        assert kept.exists()
        removed_row = next(line for line in out.splitlines() if ".aws" in line)
        assert "removed" in removed_row
        assert "1 removed" in out
        assert "classification incomplete" in out
        assert "TOPSEKRIT" not in out
