"""``scratch-sweep`` after the archiving verbs went (Plan 00657, issue 632).

The default stays a dry run that never creates the archive store. Only ``restore``,
``keep``, ``status``, ``references`` and ``purge-archives`` remain; ``--apply``,
``request`` and ``apply`` are gone (scratch is deleted by the housekeeping step).
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project, git

from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_sweep

_DAY = 86400.0


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _store(project: Path) -> Path:
    return project / "untracked" / "scratch-archive"


def _parse(project: Path, *argv: str) -> argparse.Namespace:
    args = build_parser().parse_args(["scratch-sweep", *argv])
    args.project_root = project
    return args


def _run(args: argparse.Namespace, *, now: float) -> int:
    return int(
        args.func(args, wall_clock=lambda: now, process_cwds=lambda: {1: Path("/elsewhere")})
    )


def _untracked_snapshot(project: Path) -> list[tuple[str, int, int]]:
    found = []
    for dirpath, dirnames, filenames in os.walk(project / "untracked"):
        for name in sorted(dirnames + filenames):
            path = Path(dirpath) / name
            info = path.lstat()
            found.append((str(path), info.st_ino, info.st_mtime_ns))
    return sorted(found)


def _linked_worktree(tree: ScratchTree) -> Path:
    linked = tree.base / "linked"
    git(_project(tree), "worktree", "add", "-q", "-b", "side", str(linked))
    (linked / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    return linked


class TestFlagSurface:
    def test_exactly_these_flags_and_subcommands(self) -> None:
        parser = build_parser()
        (top,) = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        sweep = top.choices["scratch-sweep"]
        flags = {opt for action in sweep._actions for opt in action.option_strings}
        assert flags == {"-h", "--help", "--json", "--root", "--budget-seconds", "--max-inodes"}
        (sub,) = [a for a in sweep._actions if isinstance(a, argparse._SubParsersAction)]
        assert set(sub.choices) == {
            "restore",
            "keep",
            "status",
            "references",
            "purge-archives",
            "held",
            "restore-held",
        }

        def surface(name: str) -> tuple[set[str], list[str]]:
            actions = sub.choices[name]._actions
            options = {opt for action in actions for opt in action.option_strings}
            positionals = [action.dest for action in actions if not action.option_strings]
            return options, positionals

        assert surface("restore") == ({"-h", "--help", "--entry"}, ["archive_id"])
        assert surface("keep") == (
            {"-h", "--help", "--reason", "--hours", "--entry"},
            ["archive_id"],
        )

    @pytest.mark.parametrize(
        "argv", [["--apply"], ["request", "x", "--reason", "r"], ["apply", "--reviewed", "x"]]
    )
    def test_the_archiving_verbs_are_gone(self, argv: list[str]) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch-sweep", *argv])

    def test_the_default_is_a_dry_run(self) -> None:
        args = build_parser().parse_args(["scratch-sweep"])
        assert args.scratch_action is None
        assert args.func is cmd_scratch_sweep

    def test_keep_needs_a_reason(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch-sweep", "keep", "x"])


class TestDryRunNeverCreatesTheStore:
    def test_no_store_and_untracked_unchanged(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        now = time.time() + 3 * _DAY
        tree.file("old/a.txt", b"alpha")
        tree.set_tree_mtime("old", now - 5 * _DAY)
        project = _project(tree)
        before = _untracked_snapshot(project)
        assert _run(_parse(project), now=now) == 0
        assert not _store(project).exists()
        assert _untracked_snapshot(project) == before
        assert "old" in capsys.readouterr().out


class TestRefusals:
    @pytest.mark.parametrize("action", [("restore", "x"), ("keep", "x", "--reason", "r")])
    def test_restore_and_keep_from_a_linked_worktree_are_refused(
        self, tree: ScratchTree, action: tuple[str, ...]
    ) -> None:
        linked = _linked_worktree(tree)
        assert _run(_parse(linked, *action), now=time.time()) == 1
        assert not _store(linked).exists()

    @pytest.mark.parametrize("action", [("restore", "x"), ("keep", "x", "--reason", "r")])
    def test_restore_and_keep_without_a_store_create_none(
        self, tree: ScratchTree, action: tuple[str, ...]
    ) -> None:
        project = _project(tree)
        assert _run(_parse(project, *action), now=time.time()) == 1
        assert not _store(project).exists()
