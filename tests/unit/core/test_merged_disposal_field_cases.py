"""#696 field cases: a merged worktree whose leftovers lose nothing reaps in one step.

Real git repositories: a main checkout and a linked worktree, proven merged by the test's
proof. Three leftovers that a removal cannot lose work through:

- a symlink, which goes as the link alone: what it points at is never followed, opened or
  touched, so the target directory and every file in it are unchanged afterwards;
- a gitignored run log directly under ``untracked/``;
- the same tree in two worktrees, which gets the same verdict whatever else the worktree
  holds (a Composer manifest made a ``vendor`` link disposable in one and not the other).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core import merged_worktree_disposal as disposal

_TWO_DAYS = 48 * 3600
_COMPOSER_JSON = '{"name": "t/t"}\n'
_COMPOSER_LOCK = '{"packages": [], "packages-dev": []}\n'


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _dispose(worktree: Path, tmp_path: Path, **kwargs: Any) -> disposal.Disposal:
    kwargs.setdefault("scratch", ScratchConfig())
    kwargs.setdefault("prove_merged", lambda _worktree: None)
    kwargs.setdefault("now", time.time() + _TWO_DAYS)
    kwargs.setdefault("process_cwds", lambda: {1: Path("/elsewhere")})
    return disposal.dispose_leftovers(worktree, events_path=tmp_path / "events.jsonl", **kwargs)


def _exclude(worktree: Path, *patterns: str) -> None:
    common = Path(_git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    (common / "info").mkdir(exist_ok=True)
    (common / "info" / "exclude").write_text("".join(f"{each}\n" for each in patterns))


def _repo(tmp_path: Path, name: str, tracked: dict[str, str]) -> Path:
    """A main checkout ignoring ``untracked/``, with ``tracked`` committed; returns a worktree."""
    main = tmp_path / f"{name}-main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text("untracked/\n")
    for relative, text in tracked.items():
        (main / relative).parent.mkdir(parents=True, exist_ok=True)
        (main / relative).write_text(text)
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    worktree = tmp_path / f"{name}-wt"
    _git(main, "worktree", "add", "-q", "-b", name, str(worktree))
    return worktree


def _snapshot(directory: Path) -> dict[str, tuple[str, int]]:
    """Every path under ``directory`` with its content and mtime, read without following links."""
    found: dict[str, tuple[str, int]] = {}
    for root, dirs, files in os.walk(directory):
        for name in [*dirs, *files]:
            path = Path(root) / name
            info = path.lstat()
            text = path.read_text() if path.is_file() else ""
            found[str(path.relative_to(directory))] = (text, info.st_mtime_ns)
    return found


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A directory outside every worktree, like the main checkout's dependency directory."""
    target = tmp_path / "outside-vendor"
    (target / "pkg").mkdir(parents=True)
    (target / "pkg" / "lib.php").write_text("<?php\n")
    (target / "autoload.php").write_text("<?php // autoload\n")
    return target


class TestAnOutwardSymlinkGoesAsTheLinkAlone:
    def test_a_top_level_link_reaps_and_its_target_is_unchanged(
        self, tmp_path: Path, outside: Path
    ) -> None:
        worktree = _repo(tmp_path, "top", {"tracked.txt": "t"})
        _exclude(worktree, "deps")
        (worktree / "deps").symlink_to(outside)
        before = _snapshot(outside)

        result = _dispose(worktree, tmp_path)

        assert result.deleted is True, result.lines
        assert not (worktree / "deps").is_symlink()
        assert _snapshot(outside) == before

    def test_a_nested_link_beside_tracked_files_reaps_and_its_target_is_unchanged(
        self, tmp_path: Path, outside: Path
    ) -> None:
        worktree = _repo(tmp_path, "nested", {"app/main.php": "<?php\n"})
        _exclude(worktree, "app/vendor")
        (worktree / "app" / "vendor").symlink_to(outside)
        before = _snapshot(outside)

        result = _dispose(worktree, tmp_path)

        assert result.deleted is True, result.lines
        assert not (worktree / "app" / "vendor").is_symlink()
        assert (worktree / "app" / "main.php").exists()
        assert _snapshot(outside) == before

    def test_a_link_to_a_file_reaps_and_the_file_is_unchanged(
        self, tmp_path: Path, outside: Path
    ) -> None:
        worktree = _repo(tmp_path, "file", {"tracked.txt": "t"})
        _exclude(worktree, ".env.local")
        (worktree / ".env.local").symlink_to(outside / "autoload.php")
        before = _snapshot(outside)

        result = _dispose(worktree, tmp_path)

        assert result.deleted is True, result.lines
        assert not (worktree / ".env.local").is_symlink()
        assert _snapshot(outside) == before

    def test_an_ignored_regular_file_still_keeps_the_worktree(self, tmp_path: Path) -> None:
        worktree = _repo(tmp_path, "regular", {"tracked.txt": "t"})
        _exclude(worktree, ".env.local")
        (worktree / ".env.local").write_text("SECRET_FREE=1\n")

        result = _dispose(worktree, tmp_path)

        assert result.deleted is False
        assert (worktree / ".env.local").read_text() == "SECRET_FREE=1\n"


class TestARunLogUnderUntrackedIsDisposable:
    def test_a_log_directly_under_untracked_goes(self, tmp_path: Path) -> None:
        worktree = _repo(tmp_path, "log", {"tracked.txt": "t"})
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "lint.log").write_text("E501 ...\n")

        result = _dispose(worktree, tmp_path)

        assert result.deleted is True, result.lines
        assert not (worktree / "untracked" / "lint.log").exists()

    def test_a_log_beside_bytecode_caches_reaps_in_one_step(self, tmp_path: Path) -> None:
        worktree = _repo(tmp_path, "pycache", {"src/pkg/mod.py": "x = 1\n"})
        _exclude(worktree, "__pycache__/")
        (worktree / "src" / "pkg" / "__pycache__").mkdir()
        (worktree / "src" / "pkg" / "__pycache__" / "mod.cpython-313.pyc").write_bytes(b"\0")
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "ruff.log").write_text("ok\n")

        result = _dispose(worktree, tmp_path)

        assert result.deleted is True, result.lines
        assert not (worktree / "src" / "pkg" / "__pycache__").exists()
        assert not (worktree / "untracked" / "ruff.log").exists()

    @pytest.mark.parametrize("relative", ["untracked/notes.txt", "untracked/reports/run.log"])
    def test_other_files_under_untracked_still_keep_it(self, tmp_path: Path, relative: str) -> None:
        worktree = _repo(tmp_path, "other", {"tracked.txt": "t"})
        (worktree / relative).parent.mkdir(parents=True)
        (worktree / relative).write_text("work\n")

        result = _dispose(worktree, tmp_path)

        assert result.deleted is False
        assert (worktree / relative).read_text() == "work\n"


class TestIdenticalTreesGetTheSameVerdict:
    @pytest.mark.parametrize(
        "tracked",
        [
            {"tracked.txt": "t"},
            {"tracked.txt": "t", "composer.json": _COMPOSER_JSON, "composer.lock": _COMPOSER_LOCK},
        ],
        ids=["no-composer", "composer"],
    )
    def test_a_vendor_link_reaps_with_or_without_a_composer_manifest(
        self, tmp_path: Path, outside: Path, tracked: dict[str, str]
    ) -> None:
        worktree = _repo(tmp_path, "same", tracked)
        _exclude(worktree, "vendor")
        (worktree / "vendor").symlink_to(outside)
        before = _snapshot(outside)

        result = _dispose(worktree, tmp_path)

        assert result.deleted is True, result.lines
        assert not (worktree / "vendor").is_symlink()
        assert _snapshot(outside) == before
