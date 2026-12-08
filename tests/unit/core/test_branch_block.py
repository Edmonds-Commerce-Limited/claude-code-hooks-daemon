"""``branch-block``: a branch blocked on a checkable blocker (Plan 00637 Task 4.7, D10)."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_block import (
    BranchBlockError,
    Lookups,
    block_branch,
    blocker_resolved,
    parse_blocker,
    read_block_records,
    unblock_branch,
)
from claude_code_hooks_daemon.core.branch_park import park_branch
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.support.git_fixtures import git_setup_timeout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


class _Gh:
    """An injectable ``gh``: answers ``state`` for each issue number, or fails."""

    def __init__(self, states: dict[str, str] | None = None, *, broken: bool = False) -> None:
        self.states = states or {}
        self.broken = broken
        self.calls: list[Sequence[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(args)
        if self.broken:
            raise GhError("gh is not installed")
        number = args[1].rsplit("/", 1)[-1]
        if number not in self.states:
            raise GhError("gh exited 1: not found")
        return self.states[number] + "\n"


def _lookups(
    gh: _Gh | None = None, plans: dict[int, str] | None = None, default: str = "main"
) -> Lookups:
    known = plans or {}
    return Lookups(gh=gh or _Gh(), plan_status=known.get, default_ref=default)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Tess")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    for name in ("work", "dep"):
        _git(root, "checkout", "-q", "-b", name, "main")
        (root / f"{name}.txt").write_text(name)
        _git(root, "add", f"{name}.txt")
        _git(root, "commit", "-q", "-m", name)
    _git(root, "checkout", "-q", "main")
    return root


class TestParse:
    @pytest.mark.parametrize(
        ("text", "kind", "ident"),
        [
            ("#12", "issue", "12"),
            ("https://github.com/o/r/issues/7", "issue", "7"),
            ("https://github.com/o/r/pull/9", "pr", "9"),
            ("plan:637", "plan", "637"),
            ("dep", "branch", "dep"),
        ],
    )
    def test_the_accepted_shapes(self, text: str, kind: str, ident: str) -> None:
        blocker = parse_blocker(text)
        assert (blocker.kind, blocker.ident) == (kind, ident)

    @pytest.mark.parametrize("text", ["", "waiting for the vendor", "  ", "#", "plan:abc"])
    def test_free_text_refuses(self, text: str) -> None:
        with pytest.raises(BranchBlockError):
            parse_blocker(text)


class TestBlocking:
    def test_an_open_issue_is_accepted_and_recorded(self, repo: Path) -> None:
        block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "open"})))
        record = read_block_records(repo)["work"]
        assert record.blocker == "issue:5"

    def test_a_closed_issue_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="already closed"):
            block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "closed"})))
        assert read_block_records(repo) == {}

    def test_an_unreadable_gh_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="could not be checked"):
            block_branch(repo, "work", "#5", lookups=_lookups(_Gh(broken=True)))

    def test_an_unknown_issue_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="could not be checked"):
            block_branch(repo, "work", "#99", lookups=_lookups(_Gh({"5": "open"})))

    def test_a_pull_request_url_is_looked_up_as_an_issue(self, repo: Path) -> None:
        gh = _Gh({"9": "open"})
        block_branch(repo, "work", "https://github.com/o/r/pull/9", lookups=_lookups(gh))
        assert gh.calls and "repos/o/r/issues/9" in gh.calls[0][1]

    def test_a_live_plan_is_accepted_and_a_terminal_one_refused(self, repo: Path) -> None:
        block_branch(repo, "work", "plan:637", lookups=_lookups(plans={637: "In Progress"}))
        unblock_branch(repo, "work")
        with pytest.raises(BranchBlockError, match="terminal"):
            block_branch(repo, "work", "plan:637", lookups=_lookups(plans={637: "Complete"}))

    def test_an_unknown_plan_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="no plan 637"):
            block_branch(repo, "work", "plan:637", lookups=_lookups())

    def test_another_open_branch_is_accepted(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        assert read_block_records(repo)["work"].blocker == "branch:dep"

    def test_a_missing_branch_blocker_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="no branch"):
            block_branch(repo, "work", "nothing-here", lookups=_lookups())

    def test_a_parked_branch_blocker_is_refused(self, repo: Path) -> None:
        park_branch(repo, "dep", reason="waiting", remote="origin", commit=False, push=False)
        with pytest.raises(BranchBlockError, match="parked"):
            block_branch(repo, "work", "dep", lookups=_lookups())

    def test_a_blocked_branch_blocker_is_refused_so_no_cycle(self, repo: Path) -> None:
        block_branch(repo, "dep", "plan:1", lookups=_lookups(plans={1: "In Progress"}))
        with pytest.raises(BranchBlockError, match="blocked"):
            block_branch(repo, "work", "dep", lookups=_lookups(plans={1: "In Progress"}))

    def test_a_branch_cannot_block_on_itself(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="itself"):
            block_branch(repo, "work", "work", lookups=_lookups())

    def test_the_blocked_branch_must_exist(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="no local branch"):
            block_branch(repo, "ghost", "dep", lookups=_lookups())


class TestResolution:
    def test_a_closed_issue_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "open"})))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(_Gh({"5": "open"}))) is False
        assert blocker_resolved(repo, record, _lookups(_Gh({"5": "closed"}))) is True

    def test_an_unreadable_gh_reads_as_resolved_so_the_branch_counts_as_open(
        self, repo: Path
    ) -> None:
        block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "open"})))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(_Gh(broken=True))) is True

    def test_a_terminal_plan_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "plan:7", lookups=_lookups(plans={7: "In Progress"}))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(plans={7: "Cancelled"})) is True

    def test_a_merged_branch_blocker_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups()) is False
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge dep", "dep")
        assert blocker_resolved(repo, record, _lookups()) is True

    def test_a_deleted_branch_blocker_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        _git(repo, "branch", "-D", "dep")
        assert blocker_resolved(repo, record, _lookups()) is True


class TestUnblock:
    def test_unblocking_removes_the_record(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        unblock_branch(repo, "work")
        assert read_block_records(repo) == {}

    def test_unblocking_an_unblocked_branch_refuses(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="not blocked"):
            unblock_branch(repo, "work")
