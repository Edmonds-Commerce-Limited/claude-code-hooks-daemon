"""A worktree as the subject of a no-value vote (GitHub #1199)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_vote
from claude_code_hooks_daemon.core.branch_reject import (
    LedgerLine,
    RejectError,
    branch_still_at_tip,
    branch_tip,
    compute_inventory,
)
from claude_code_hooks_daemon.core.worktree_snapshot import SnapshotError
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    make_repo,
    write,
)

SUBJECT = worktree_vote.subject_of(NAME)


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    made = make_repo(tmp_path)
    write(made / ".claude" / "hooks-daemon.yaml", 'version: "2.0"\n')
    return made


@pytest.fixture
def worktree(repo: Path) -> Path:
    """A merged worktree with one changed and one untracked file."""
    path = add_done_worktree(repo)
    write(path / "work.txt", "changed\n")
    write(path / "note.txt", "a note\n")
    return path


def test_no_branch_can_have_the_name_of_a_worktree(repo: Path) -> None:
    assert worktree_vote.name_of(SUBJECT) == NAME
    assert worktree_vote.name_of("feature/x") is None
    with pytest.raises(Exception, match="check-ref-format"):
        git(repo, "check-ref-format", "--branch", SUBJECT)


def test_its_tip_is_its_state_now(repo: Path, worktree: Path) -> None:
    first = branch_tip(repo, SUBJECT)
    assert branch_tip(repo, SUBJECT) == first
    write(worktree / "note.txt", "another note\n")
    assert branch_tip(repo, SUBJECT) != first


def test_no_ref_is_made_for_it(repo: Path, worktree: Path) -> None:
    before = git(repo, "for-each-ref")
    branch_tip(repo, SUBJECT)
    assert git(repo, "for-each-ref") == before


def test_the_inventory_lists_what_no_other_place_holds(repo: Path, worktree: Path) -> None:
    found = compute_inventory(repo, SUBJECT, "main")
    assert found.commits == (branch_tip(repo, SUBJECT),)
    assert found.paths == ("note.txt", "work.txt")


def test_the_inventory_lists_its_own_commits_too(repo: Path, worktree: Path) -> None:
    git(worktree, "add", "note.txt")
    git(worktree, "commit", "-m", "Only here")
    own = git(worktree, "rev-parse", "HEAD").strip()
    assert set(compute_inventory(repo, SUBJECT, "main").commits) == {
        own,
        branch_tip(repo, SUBJECT),
    }


def test_an_unknown_name_is_an_error(repo: Path) -> None:
    with pytest.raises(worktree_vote.NoWorktreeError):
        worktree_vote.state_of(repo, worktree_vote.subject_of("absent"))
    with pytest.raises(RejectError, match="absent"):
        branch_tip(repo, worktree_vote.subject_of("absent"))


def test_the_main_checkout_is_no_subject(repo: Path) -> None:
    write(repo / "x.txt")
    with pytest.raises(worktree_vote.NoWorktreeError):
        worktree_vote.state_of(repo, worktree_vote.subject_of(repo.name))


def test_a_name_of_two_worktrees_is_refused(repo: Path, worktree: Path, tmp_path: Path) -> None:
    git(repo, "worktree", "add", "--detach", str(tmp_path / "other" / NAME))
    with pytest.raises(SnapshotError, match="more than one"):
        worktree_vote.state_of(repo, SUBJECT)


def test_a_file_the_project_protects_is_refused(repo: Path, worktree: Path) -> None:
    write(
        repo / ".claude" / "hooks-daemon.yaml",
        'version: "2.0"\nhandlers:\n  pre_tool_use:\n    secret_file_guard:\n'
        '      options:\n        protected_paths: ["**/*.zzprot"]\n',
    )
    write(worktree / "demo.zzprot", "not for a vote\n")
    with pytest.raises(SnapshotError, match="protected"):
        worktree_vote.state_of(repo, SUBJECT)


def test_without_a_readable_config_nothing_is_read(repo: Path, worktree: Path) -> None:
    write(repo / ".claude" / "hooks-daemon.yaml", "handlers: [\n")
    with pytest.raises(SnapshotError, match="protected"):
        worktree_vote.state_of(repo, SUBJECT)


def test_a_recorded_removal_is_done_when_the_worktree_is_gone(repo: Path, worktree: Path) -> None:
    line = LedgerLine(
        branch=SUBJECT,
        tip=branch_tip(repo, SUBJECT),
        default_sha="0" * 40,
        verdict_ids=("v",),
        reviewer_agent_ids=("a",),
        reviewer_models=("opus",),
        reply_sha256s=("0" * 64,),
        removed_at=1.0,
        reasons="no value",
    )
    assert branch_still_at_tip(repo, line)
    git(repo, "worktree", "remove", "--force", str(worktree))
    assert not branch_still_at_tip(repo, line)
