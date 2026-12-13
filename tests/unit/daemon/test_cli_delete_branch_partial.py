"""``delete-branch a b c`` deletes the names the guard proves and reports the rest.

The remote path already does this; the local path used to refuse the whole list
when one name was refused. These tests run the real engine against a real repo.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    )
    return result.stdout


def _commit(repo: Path, filename: str, message: str) -> None:
    (repo / filename).write_text(message + "\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", message)


def _merged(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-b", name)
    _commit(repo, f"{name}.txt", f"Add {name}")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--ff-only", name)


def _unproven(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-b", name)
    _commit(repo, f"{name}-only.txt", f"Unique work on {name}")
    _git(repo, "checkout", "main")


def _local(repo: Path) -> set[str]:
    return set(_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    (path / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(path, "init", "-b", "main")
    _commit(path, "base.txt", "Initial commit")
    return path


def _args(repo: Path, names: list[str], **overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "project_root": repo,
        "branches": names,
        "protected_ref": "main",
        "dry_run": False,
        "format": "text",
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


class TestRefusedAndGitFailureTogether:
    def test_both_blockers_are_reported_and_the_earlier_names_deleted(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("done-a", "done-b", "done-c"):
            _merged(repo, name)
        _unproven(repo, "risky")
        real_git = branch_safety._git

        def failing_on_done_c(repo_path: Path, *args: str, **kwargs: Any) -> Any:
            if args[0] == "branch" and args[-1] == "done-c":
                return subprocess.CompletedProcess(args, 1, "", "simulated git refusal")
            return real_git(repo_path, *args, **kwargs)

        monkeypatch.setattr(branch_safety, "_git", failing_on_done_c)

        report = branch_safety.delete_branches(
            repo, ["done-a", "done-b", "done-c", "risky"], skip_refused=True
        )

        assert report.refused is True
        assert report.deleted == ("done-a", "done-b")
        assert any(b.startswith("risky:") for b in report.blockers)
        assert any(b.startswith("done-c:") and "simulated" in b for b in report.blockers)
        assert _local(repo) == {"main", "done-c", "risky"}


class TestMixedList:
    def test_proven_names_are_deleted_and_the_refused_one_kept(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _merged(repo, "done-a")
        _merged(repo, "done-b")
        _unproven(repo, "risky")

        exit_code = cmd_delete_branch(_args(repo, ["done-a", "risky", "done-b"]))

        assert exit_code == 1
        assert _local(repo) == {"main", "risky"}
        err = capsys.readouterr().err
        assert "risky" in err
        assert "done-a" in err and "done-b" in err
        assert "nothing was deleted" not in err

    def test_an_all_refused_list_deletes_nothing(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _unproven(repo, "risky-a")
        _unproven(repo, "risky-b")

        exit_code = cmd_delete_branch(_args(repo, ["risky-a", "risky-b"]))

        assert exit_code == 1
        assert _local(repo) == {"main", "risky-a", "risky-b"}
        assert "nothing was deleted" in capsys.readouterr().err

    def test_a_dry_run_deletes_nothing_and_still_exits_one(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _merged(repo, "done-a")
        _unproven(repo, "risky")

        exit_code = cmd_delete_branch(_args(repo, ["done-a", "risky"], dry_run=True))

        assert exit_code == 1
        assert _local(repo) == {"main", "done-a", "risky"}
        assert "risky" in capsys.readouterr().err

    def test_an_all_proven_dry_run_exits_zero(self, repo: Path) -> None:
        _merged(repo, "done-a")
        assert cmd_delete_branch(_args(repo, ["done-a"], dry_run=True)) == 0
        assert "done-a" in _local(repo)

    def test_json_reports_the_deleted_and_the_blockers(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _merged(repo, "done-a")
        _unproven(repo, "risky")

        exit_code = cmd_delete_branch(_args(repo, ["done-a", "risky"], format="json"))

        assert exit_code == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["deleted"] == ["done-a"]
        assert any(blocker.startswith("risky:") for blocker in payload["blockers"])
