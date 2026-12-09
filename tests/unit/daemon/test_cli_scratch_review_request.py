"""``scratch-sweep request <entry...> --reason R``: the reviewed clearing route, step 1 (issue #608).

Runs through the real parser and the real sweep on a real git project. The request
records the nominated entries' facts and prints the fixed reviewer prompt; it never
archives, removes or changes an entry.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project

from claude_code_hooks_daemon.core.scratch_review import ReviewStore
from claude_code_hooks_daemon.core.scratch_review_markers import PROMPT_MARKER, prompt_nonce
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_sweep

_DAY = 86400.0
_HOUR = 3600.0


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _run(tree: ScratchTree, *argv: str, now: float, cwds: dict[int, Path] | None = None) -> int:
    args = build_parser().parse_args(["scratch-sweep", "request", *argv])
    args.project_root = _project(tree)
    seen = cwds if cwds is not None else {1: Path("/elsewhere")}
    return cmd_scratch_sweep(args, wall_clock=lambda: now, process_cwds=lambda: seen)


def _store(tree: ScratchTree) -> ReviewStore:
    return ReviewStore(_project(tree) / "untracked" / "scratch-review")


class TestARequestPrintsTheFixedPrompt:
    def test_an_idle_entry_is_recorded_and_its_prompt_printed(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        now = time.time() + 3 * _DAY
        tree.file("old-copy/a.txt", b"alpha")
        tree.set_tree_mtime("old-copy", now - 2 * _DAY)
        assert _run(tree, "old-copy", "--reason", "an abandoned copy", now=now) == 0
        out = capsys.readouterr().out
        assert out.startswith(PROMPT_MARKER)
        nonce = prompt_nonce(out)
        assert nonce is not None
        request = _store(tree).read_request(nonce)
        assert request is not None
        assert request.reason == "an abandoned copy"
        assert [entry.name for entry in request.entries] == ["old-copy"]
        assert "untracked/scratch/old-copy" in out
        assert "referenced by a tracked file: no" in out
        assert "git: no repository at the entry's top" in out
        # The request changes nothing in the scratch root.
        assert (tree.root / "old-copy" / "a.txt").read_bytes() == b"alpha"
        # Names, never contents.
        assert "alpha" not in out

    def test_a_young_entry_may_be_nominated(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        now = time.time() + 3 * _DAY
        tree.file("young/a.txt", b"alpha", mtime=now - 2 * _HOUR)
        assert _run(tree, "young", "--reason", "regenerable", now=now) == 0
        assert prompt_nonce(capsys.readouterr().out) is not None


class TestARequestRefusesWhatTheSweepProtects:
    def _refused(self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], *argv: str) -> str:
        now = time.time() + 3 * _DAY
        assert _run(tree, *argv, now=now) == 1
        captured = capsys.readouterr()
        assert PROMPT_MARKER not in captured.out
        assert not (_project(tree) / "untracked" / "scratch-review" / "requests").exists()
        return captured.err

    def test_a_scratch_keep_entry_is_refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tree.file("pinned/a.txt", b"alpha")
        tree.file("pinned/.scratch-keep", b"hold\n")
        tree.set_tree_mtime("pinned", time.time() - 2 * _DAY)
        assert "pinned" in self._refused(tree, capsys, "pinned", "--reason", "r")

    def test_an_entry_in_use_is_refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tree.file("busy/a.txt", b"alpha")
        tree.set_tree_mtime("busy", time.time() - 2 * _DAY)
        now = time.time() + 3 * _DAY
        held = {7: tree.root.resolve() / "busy"}
        assert _run(tree, "busy", "--reason", "r", now=now, cwds=held) == 1
        assert "busy" in capsys.readouterr().err

    def test_an_unknown_entry_is_refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert "missing" in self._refused(tree, capsys, "missing", "--reason", "r")

    def test_one_refused_entry_refuses_the_whole_request(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tree.file("old/a.txt", b"alpha")
        tree.set_tree_mtime("old", time.time() - 2 * _DAY)
        self._refused(tree, capsys, "old", "missing", "--reason", "r")
        assert (tree.root / "old" / "a.txt").exists()

    def test_a_blank_reason_is_refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tree.file("old/a.txt", b"alpha")
        tree.set_tree_mtime("old", time.time() - 2 * _DAY)
        assert "reason" in self._refused(tree, capsys, "old", "--reason", "  ")
