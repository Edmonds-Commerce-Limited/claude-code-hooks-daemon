"""End to end: a merged worktree holding only known regenerable output is reaped (#760, #596).

A real repository, a real merged branch and a real linked worktree. Caches and build output at
any depth, a deployed daemon copy, a venv, Composer's proxies in a bin-dir that also holds a
committed script, and a scratch session dir holding only its marker are not work: the worktree
and its branch go. Anything else untracked or ignored keeps the worktree, named in the KEEP line.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import merged_worktree_disposal
from claude_code_hooks_daemon.core.scratch_session import MANIFEST_NAME
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-builtin-1"
_IGNORE = (
    "untracked/\n.claude/worktrees/\n.claude/hooks-daemon/\n__pycache__/\n.mypy_cache/\n"
    ".ruff_cache/\n*.egg-info/\nnode_modules/\n.env\n/vendor/\n/bin/*\n!/bin/console\n"
    ".phpunit.result.cache\n"
)
_COMPOSER_JSON = json.dumps({"config": {"bin-dir": "bin"}})
_COMPOSER_LOCK = json.dumps(
    {"packages": [], "packages-dev": [{"name": "phpunit/phpunit", "bin": ["phpunit"]}]}
)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


def _build_repo(tmp_path: Path, *, lock_committed: bool, ignore: str) -> Path:
    """``main`` with a Composer manifest, plus a merged linked worktree holding nothing."""
    path = tmp_path / "repo"
    (path / "bin").mkdir(parents=True)
    _git(path, "init", "-b", "main")
    (path / ".gitignore").write_text(ignore, encoding="utf-8")
    (path / "composer.json").write_text(_COMPOSER_JSON, encoding="utf-8")
    (path / "bin" / "console").write_text("#!/usr/bin/env php\n", encoding="utf-8")
    tracked = [".gitignore", "composer.json", "bin/console"]
    if lock_committed:
        (path / "composer.lock").write_text(_COMPOSER_LOCK, encoding="utf-8")
        tracked.append("composer.lock")
    _git(path, "add", *tracked)
    _git(path, "commit", "-m", "Initial commit")
    worktree = _worktree(path)
    _git(path, "worktree", "add", "-b", _NAME, str(worktree))
    (worktree / "work.txt").write_text("done\n", encoding="utf-8")
    _git(worktree, "add", "work.txt")
    _git(worktree, "commit", "-m", "Work")
    _git(path, "merge", "--ff-only", _NAME)
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    _git(path, "fetch", "--quiet", "origin")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _build_repo(tmp_path, lock_committed=True, ignore=_IGNORE)


@pytest.fixture
def repo_ignoring_the_lock(tmp_path: Path) -> Path:
    return _build_repo(tmp_path, lock_committed=False, ignore=f"{_IGNORE}composer.lock\n")


@pytest.fixture
def repo_without_the_lock(tmp_path: Path) -> Path:
    return _build_repo(tmp_path, lock_committed=False, ignore=_IGNORE)


def _exclude_locally(repo: Path, *patterns: str) -> None:
    """Add ignore rules that only this clone sees (``info/exclude``)."""
    exclude = Path(
        _git(repo, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").strip()
    )
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("\n".join(patterns) + "\n", encoding="utf-8")


def _worktree(repo: Path) -> Path:
    return repo / ".claude" / "worktrees" / _NAME


def _put(root: Path, relative: str, text: str = "x\n") -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _reap(repo: Path) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=True
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


def _assert_reaped(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _reap(repo) == 0, capsys.readouterr().out
    assert not _worktree(repo).exists()
    assert _NAME not in _git(repo, "branch", "--list", _NAME)


def _assert_kept(repo: Path, capsys: pytest.CaptureFixture[str], named: str) -> None:
    assert _reap(repo) == 1
    assert _worktree(repo).exists()
    assert _NAME in _git(repo, "branch", "--list", _NAME)
    out = capsys.readouterr().out
    assert "KEEP" in out
    assert named in out


def test_cache_and_build_output_at_any_depth_is_not_work(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    _put(worktree, "src/pkg/__pycache__/mod.cpython-313.pyc")
    _put(worktree, "src/pkg.egg-info/PKG-INFO")
    _put(worktree, ".mypy_cache/3.13/mod.meta.json")
    _put(worktree, ".ruff_cache/0.1/cache")
    _put(worktree, "node_modules/left-pad/index.js")
    _put(worktree, ".claude/hooks-daemon/VERSION")
    _put(worktree, "untracked/wt-venv/pyvenv.cfg", "home = /usr/bin\n")
    _put(worktree, "untracked/wt-venv/bin/python")
    _assert_reaped(repo, capsys)


def test_composer_proxies_in_an_occupied_bin_dir_are_not_work(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#760: the bin-dir holds a committed script beside the proxies Composer installs."""
    worktree = _worktree(repo)
    _put(worktree, "bin/phpunit", "#!/usr/bin/env php\n")
    _put(worktree, "bin/.phpunit.result.cache", "{}\n")
    _put(worktree, "vendor/phpunit/phpunit/phpunit")
    _assert_reaped(repo, capsys)


def test_a_scratch_session_dir_holding_only_its_marker_is_not_work(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#596: the hooks write the marker themselves; it is inside its TTL here."""
    _put(_worktree(repo), f"untracked/scratch/s-20261216T000000Z-abcdefgh/{MANIFEST_NAME}", "{}\n")
    _assert_reaped(repo, capsys)


def test_an_ignored_env_file_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    _put(worktree, "src/pkg/__pycache__/mod.cpython-313.pyc")
    env = _put(worktree, ".env", "TOKEN=placeholder\n")
    _assert_kept(repo, capsys, ".env")
    assert env.read_text(encoding="utf-8") == "TOKEN=placeholder\n"


def test_a_note_beside_the_session_marker_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session = "untracked/scratch/s-20261216T000000Z-abcdefgh"
    _put(_worktree(repo), f"{session}/{MANIFEST_NAME}", "{}\n")
    _put(_worktree(repo), f"{session}/notes.md", "work in progress\n")
    _assert_kept(repo, capsys, "untracked/")


def test_a_nested_repository_inside_a_cache_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Plan 00665 O10 still holds: a clone's unpushed commits exist nowhere else."""
    _put(_worktree(repo), "node_modules/forked/.git/HEAD", "ref: refs/heads/main\n")
    _assert_kept(repo, capsys, "node_modules/")
    assert (_worktree(repo) / "node_modules/forked/.git/HEAD").exists()


def test_a_bin_dir_file_the_lock_does_not_name_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _put(_worktree(repo), "bin/hand-written-tool", "#!/bin/sh\n")
    _assert_kept(repo, capsys, "bin/hand-written-tool")


_SESSION = "untracked/scratch/s-20261101T000000Z-abcdefgh"


def test_scratch_past_its_ttl_is_not_work(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scratch past its TTL that the sweep proves holds no value (a log) is not work."""
    monkeypatch.setattr(merged_worktree_disposal, "_now", lambda: time.time() + 48 * 3600)
    _put(_worktree(repo), f"{_SESSION}/run.log", "consumed\n")
    _assert_reaped(repo, capsys)


def test_scratch_inside_its_ttl_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _put(_worktree(repo), f"{_SESSION}/notes.md", "fresh\n")
    _assert_kept(repo, capsys, "untracked/scratch/")
    assert (_worktree(repo) / _SESSION / "notes.md").exists()


def test_a_venv_made_in_place_beside_a_note_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    _put(worktree, "untracked/mywork/pyvenv.cfg", "home = /usr/bin\n")
    _put(worktree, "untracked/mywork/bin/python")
    note = _put(worktree, "untracked/mywork/analysis.md", "findings\n")
    _assert_kept(repo, capsys, "untracked/mywork/")
    assert note.read_text(encoding="utf-8") == "findings\n"


def test_build_and_dist_count_only_at_the_top_level(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    _exclude_locally(repo, "build/", "dist/")
    _put(worktree, "src/build/generated.py")
    _put(worktree, "pkg/dist/notes.txt")
    _assert_kept(repo, capsys, "src/build/")
    assert (worktree / "pkg/dist/notes.txt").exists()


@pytest.mark.parametrize("fixture", ["repo_ignoring_the_lock", "repo_without_the_lock"])
def test_an_uncommitted_lock_file_reaps_no_composer_output(
    fixture: str, request: pytest.FixtureRequest, capsys: pytest.CaptureFixture[str]
) -> None:
    """The proxies are named by a COMMITTED lock only; an ignored or untracked one is not that."""
    repo = request.getfixturevalue(fixture)
    worktree = _worktree(repo)
    _put(worktree, "composer.lock", _COMPOSER_LOCK)
    _put(worktree, "bin/phpunit", "#!/usr/bin/env php\n")
    _assert_kept(repo, capsys, "composer.lock")
    assert (worktree / "bin/phpunit").exists()


def test_a_cache_symlink_is_unlinked_and_its_target_is_untouched(
    repo: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    outside = tmp_path / "outside-cache"
    kept = _put(outside, "keep.txt", "not the worktree's\n")
    _exclude_locally(repo, ".ruff_cache")
    (_worktree(repo) / ".ruff_cache").symlink_to(outside, target_is_directory=True)
    _assert_reaped(repo, capsys)
    assert kept.read_text(encoding="utf-8") == "not the worktree's\n"


def test_composer_proxies_installed_as_symlinks_are_judged_by_name(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    _put(worktree, "vendor/phpunit/phpunit/phpunit")
    (worktree / "bin/phpunit").symlink_to("../vendor/phpunit/phpunit/phpunit")
    _assert_reaped(repo, capsys)


def test_a_symlink_in_the_bin_dir_the_lock_does_not_name_goes_as_the_link_alone(
    repo: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """#696: every symlink gets one verdict, whatever the lock names: only the link goes."""
    target = tmp_path / "tool"
    target.write_text("#!/bin/sh\n", encoding="utf-8")
    (_worktree(repo) / "bin/mine").symlink_to(target)
    _assert_reaped(repo, capsys)
    assert target.read_text(encoding="utf-8") == "#!/bin/sh\n"


def test_a_regular_file_in_the_bin_dir_the_lock_does_not_name_keeps_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    (worktree / "bin/mine").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    _assert_kept(repo, capsys, "bin/mine")
    assert (worktree / "bin/mine").exists()
