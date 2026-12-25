"""A remote branch only a release line holds stays while its pull request is open (GitHub #966)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import open_pr_keeps
from claude_code_hooks_daemon.core.branch_cleanup import (
    CleanupReport,
    clean_sweep,
    delete_remote_branches,
    judge_remote_branches,
)
from claude_code_hooks_daemon.core.branch_open_pr_record import HandedPr
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.unit.core.test_branch_cleanup_remote import _git, _pushed, _remote_branches, bare, repo

_ = (bare, repo)
_CONFIG = BranchesConfig(default="main", integration_lines=["release/*"])
_LINE = "release/next"
_GITHUB = "git@github.com:team/repo.git"
_OTHER_FORGE = "https://forge.example.invalid/team/repo.git"


@pytest.fixture
def line(repo: Path) -> Path:
    """``topic`` is merged into the pushed release line only, ``done`` into main."""
    return _with_line(repo, keep_local=False)


def _with_line(repo: Path, *, keep_local: bool) -> Path:
    _pushed(repo, "done", merge=True, keep_local=False)
    _pushed(repo, "topic", merge=False, keep_local=keep_local)
    _git(repo, "checkout", "-q", "-b", _LINE)
    _git(repo, "merge", "--no-ff", "-q", "-m", "Merge topic", "origin/topic")
    _git(repo, "push", "--quiet", "origin", _LINE)
    _git(repo, "checkout", "-q", "main")
    return repo


def _hosted(repo: Path, bare: Path, url: str) -> None:
    """The remote is written as ``url``; git still reaches the bare repository."""
    _git(repo, "config", f"url.{bare}.insteadOf", url)
    _git(repo, "config", "remote.origin.url", url)


def _answers(monkeypatch: pytest.MonkeyPatch, prs: dict[str, HandedPr] | GhError) -> list[Path]:
    asked: list[Path] = []

    def heads(repo: Path) -> dict[str, HandedPr]:
        asked.append(repo)
        if isinstance(prs, GhError):
            raise prs
        return prs

    monkeypatch.setattr(open_pr_keeps, "open_pr_heads", heads)
    return asked


def _sweep(repo: Path, *, dry_run: bool = False) -> CleanupReport:
    return clean_sweep(repo, _CONFIG, dry_run=dry_run, remote=True)


_PR = HandedPr(number=7, base="main", head_sha="a" * 40)


def test_the_head_of_an_open_pull_request_stays_until_the_default_has_it(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _GITHUB)
    _answers(monkeypatch, {"topic": _PR, "done": _PR})
    report = _sweep(line)
    assert report.deleted_remote == ("origin/done",), "main holds it: the request shows as merged"
    assert "topic" in _remote_branches(bare)
    said = next(text for text in report.skipped if text.startswith("origin/topic: "))
    assert "#7" in said and _LINE in said and "main" in said
    assert "branch-keep topic" in said


def test_the_dry_run_does_not_offer_it(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _GITHUB)
    _answers(monkeypatch, {"topic": _PR})
    offered = "\n".join(_sweep(line, dry_run=True).commands)
    assert "origin/done" in offered
    assert "origin/topic" not in offered


def test_a_delete_by_name_keeps_it_with_the_same_reason(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _GITHUB)
    _answers(monkeypatch, {"topic": _PR, "done": _PR})
    proof, refused = judge_remote_branches(line, _CONFIG, "main", ["topic", "done"])
    assert set(proof.tips) == {"done"}
    report = delete_remote_branches(line, _CONFIG, "main", ["topic", "done"])
    assert report.deleted_remote == ("origin/done",)
    assert "topic" in _remote_branches(bare)
    assert list(report.skipped) == refused
    [said] = refused
    assert said.startswith("origin/topic: ") and "#7" in said and _LINE in said


def test_a_delete_by_name_without_an_open_pull_request_goes_as_before(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _GITHUB)
    _answers(monkeypatch, {})
    report = delete_remote_branches(line, _CONFIG, "main", ["topic"])
    assert report.deleted_remote == ("origin/topic",)


@pytest.mark.parametrize("remote", [True, False])
def test_no_command_to_delete_it_is_printed_beside_its_local_copy(
    repo: Path, bare: Path, monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    _hosted(_with_line(repo, keep_local=True), bare, _GITHUB)
    _answers(monkeypatch, {"topic": _PR})
    report = clean_sweep(repo, _CONFIG, dry_run=True, remote=remote)
    assert any("would delete the branch topic" in text for text in report.commands)
    assert not any("delete-branch --remote-only topic" in text for text in report.commands)
    assert any("origin/topic stays" in text and "#7" in text for text in report.commands)


def test_a_branch_with_no_open_pull_request_goes_as_before(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _GITHUB)
    _answers(monkeypatch, {})
    assert set(_sweep(line).deleted_remote) == {"origin/done", "origin/topic"}


def test_an_unreadable_answer_from_github_keeps_it(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _GITHUB)
    _answers(monkeypatch, GhError("gh is not logged in"))
    report = _sweep(line)
    assert report.deleted_remote == ("origin/done",)
    assert any("gh is not logged in" in text for text in report.skipped)


def test_another_forge_gh_cannot_read_changes_nothing(
    line: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hosted(line, bare, _OTHER_FORGE)
    asked = _answers(monkeypatch, GhError("no known host"))
    assert set(_sweep(line).deleted_remote) == {"origin/done", "origin/topic"}
    assert asked, "an enterprise host gh does know is honoured"


def test_a_remote_without_a_host_is_not_asked_about(
    line: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _answers(monkeypatch, {"topic": _PR})
    assert set(_sweep(line).deleted_remote) == {"origin/done", "origin/topic"}
    assert not asked


def test_nothing_is_asked_when_the_default_holds_every_branch(
    repo: Path, bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pushed(repo, "done", merge=True, keep_local=False)
    _hosted(repo, bare, _GITHUB)
    asked = _answers(monkeypatch, {"done": _PR})
    assert _sweep(repo).deleted_remote == ("origin/done",)
    assert not asked


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("git@github.com:o/r.git", "github.com"),
        ("git@github.com-work:o/r.git", "github.com"),
        ("https://user@github.com/o/r", "github.com"),
        ("ssh://git@ssh.github.com:443/o/r.git", "github.com"),
        ("https://ghe.example.invalid:8443/o/r", "ghe.example.invalid"),
        ("/srv/git/r.git", None),
        ("../r.git", None),
        ("file:///srv/git/r.git", None),
    ],
)
def test_the_host_of_a_remote_address(url: str, host: str | None) -> None:
    assert open_pr_keeps.host_of(url) == host
