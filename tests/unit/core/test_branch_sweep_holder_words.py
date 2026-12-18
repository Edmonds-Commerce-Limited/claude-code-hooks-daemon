"""The sweep's dry-run line names the line that actually holds a merged remote branch.

A remote branch merged only into a pushed, declared integration line (owner ruling Q33:
a merge into a declared line is finished work) is proven by that line, not by the
default. The dry run said "proven merged into <default>" whatever the holder was, so a
reader, and any record built from the line, named a proof that did not exist.

The default branch is named ``trunk`` throughout: nothing may assume ``main``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep

_DEFAULT = "trunk"
_LINE = "release/1"
_CONFIG = BranchesConfig(default=_DEFAULT, integration_lines=["release/*"])
_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout.strip()


def _write(repo: Path, name: str, text: str, message: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", _DEFAULT, str(bare))
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", _DEFAULT)
    _write(path, "a.txt", "a0\n", "init")
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "-u", "origin", _DEFAULT)
    _git(path, "remote", "set-head", "origin", "--auto")
    return path


def _merged_branch(repo: Path, name: str, into: str) -> None:
    """Push ``name`` with one commit, merge it into ``into`` by merge commit, push both."""
    _git(repo, "checkout", "-q", "-b", name, _DEFAULT)
    _write(repo, f"{name.replace('/', '-')}.txt", "work\n", f"{name} work")
    _git(repo, "push", "--quiet", "origin", name)
    _git(repo, "checkout", "-q", into)
    _git(repo, "merge", "-q", "--no-ff", "-m", f"Merge {name}", name)
    _git(repo, "push", "--quiet", "origin", into)
    _git(repo, "checkout", "-q", _DEFAULT)
    _git(repo, "fetch", "--quiet", "origin")


def _line_for(repo: Path, name: str) -> str:
    report = clean_sweep(repo, _CONFIG, dry_run=True, remote=True)
    (line,) = [c for c in report.commands if c.startswith(f"would delete remote origin/{name} ")]
    return line


class TestTheDryRunNamesTheHolder:
    def test_a_branch_merged_only_into_a_declared_line_names_that_line(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "-b", _LINE, _DEFAULT)
        _git(repo, "push", "--quiet", "origin", _LINE)
        _git(repo, "checkout", "-q", _DEFAULT)
        _merged_branch(repo, "fix", _LINE)
        line = _line_for(repo, "fix")
        assert f"proven merged into {_LINE}" in line
        assert f"proven merged into {_DEFAULT}" not in line

    def test_a_branch_merged_into_the_default_still_names_the_default(self, repo: Path) -> None:
        _merged_branch(repo, "feat", _DEFAULT)
        assert f"proven merged into {_DEFAULT}" in _line_for(repo, "feat")
