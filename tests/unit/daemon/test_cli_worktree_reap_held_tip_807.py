"""``worktree-reap --whole`` and a tip that the default branch does not hold (GitHub #807).

The rules are in Plan 00665, DESIGN-reap-remote-held-tip.md: a declared line holds the tip, a
live remote branch holds a detached tip, or ``delete-branch`` itself would delete the branch of
a worktree that was named. Real repositories with a real bare remote; nothing mocks git.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    LATER,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    worktree_of,
    write,
    write_config,
)
from tests.unit.core.test_branch_reject import _issue, _reviewer
from tests.unit.daemon.test_cli_worktree_vote_1199 import _answer, _ask

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_reject import RejectStore
from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap, OpenFiles
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import BranchClassification
from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

TOPIC = "topic"
LINE = "release/9.9"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    made = make_repo(tmp_path)
    write_config(made, 'version: "2.0"\nbranches:\n  integration_lines: ["release/*"]\n')
    (made / ".claude" / "hooks-daemon").mkdir()
    return made


@pytest.fixture
def store(repo: Path) -> RejectStore:
    return RejectStore(repo / BranchesConfig().reject.state_dir)


def _topic(repo: Path) -> Path:
    """A worktree on ``topic`` with one commit that is nowhere else."""
    where = worktree_of(repo, TOPIC)
    git(repo, "worktree", "add", "-b", TOPIC, str(where))
    write(where / "topic.txt", "topic\n")
    git(where, "add", "topic.txt")
    git(where, "commit", "-m", "Work of topic")
    return where


def _tip(where: Path) -> str:
    return git(where, "rev-parse", "HEAD").strip()


def _push(where: Path, target: str) -> None:
    git(where, "push", "--quiet", "origin", f"HEAD:refs/heads/{target}")
    git(where, "fetch", "--quiet", "origin")


def _merged(repo: Path) -> None:
    git(repo, "merge", "--ff-only", TOPIC)
    git(repo, "push", "--quiet", "origin", "main")
    git(repo, "fetch", "--quiet", "origin")


def _own_copy(repo: Path) -> None:
    _push(worktree_of(repo, TOPIC), TOPIC)


def _other_holder(repo: Path) -> None:
    _push(worktree_of(repo, TOPIC), "keeper")


def _superseded(repo: Path) -> None:
    """The same change as another commit on another remote branch."""
    side = repo.parent / "side"
    git(repo, "worktree", "add", "--detach", str(side), "main")
    write(side / "other.txt", "other\n")
    git(side, "add", "other.txt")
    git(side, "commit", "-m", "Other work")
    git(side, "cherry-pick", TOPIC)
    _push(side, "keeper")
    git(repo, "worktree", "remove", str(side))


def _on_a_line(repo: Path) -> None:
    _push(worktree_of(repo, TOPIC), LINE)


#: What makes ``delete-branch`` call a branch safe.
SAFE: dict[str, Callable[[Path], None]] = {
    "default": _merged,
    "own-copy": _own_copy,
    "other-holder": _other_holder,
    "superseded": _superseded,
    "declared-line": _on_a_line,
}
#: Their branch goes with the worktree.
WITH_ITS_BRANCH = {"default", "declared-line"}
HELD = [name for name in SAFE if name not in WITH_ITS_BRANCH]


def _delete(repo: Path) -> int:
    return cmd_delete_branch(
        argparse.Namespace(
            project_root=repo,
            branches=[TOPIC],
            protected_ref=None,
            dry_run=False,
            format="text",
        )
    )


def _exists(repo: Path) -> bool:
    return bool(git(repo, "for-each-ref", f"refs/heads/{TOPIC}").strip())


def _reachable(repo: Path, commit: str) -> bool:
    """Whether any ref of ``repo`` still holds ``commit``."""
    return bool(git(repo, "for-each-ref", "--contains", commit).strip())


def _drop_remote(repo: Path, name: str) -> None:
    """Another clone deletes the branch; this one then fetches and prunes."""
    git(repo.parent / "origin.git", "update-ref", "-d", f"refs/heads/{name}")
    git(repo, "fetch", "--quiet", "--prune", "origin")


def _named(repo: Path) -> int:
    return run_reap(repo, only=[TOPIC])


def _kept(out: str, where: Path) -> str:
    line = line_for(out, TOPIC)
    assert line.startswith("KEEP"), out
    assert where.is_dir()
    return line


class TestADeclaredLineHoldsIt:
    def test_the_worktree_and_its_branch_go_and_the_commit_stays(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = _topic(repo)
        tip = _tip(where)
        _push(where, LINE)
        run_reap(repo)
        out = capsys.readouterr().out
        assert line_for(out, TOPIC).startswith("REAPED"), out
        assert not where.exists()
        assert not _exists(repo)
        _drop_remote(repo, LINE)
        assert _reachable(repo, tip)

    def test_a_detached_one_goes_and_its_commit_stays(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = _topic(repo)
        tip = _tip(where)
        _push(where, LINE)
        git(where, "checkout", "--quiet", "--detach")
        git(repo, "branch", "-D", TOPIC)
        run_reap(repo)
        assert not where.exists(), capsys.readouterr().out
        _drop_remote(repo, LINE)
        assert _reachable(repo, tip)


class TestARemoteBranchHoldsADetachedTip:
    @pytest.fixture
    def where(self, repo: Path) -> Path:
        made = _topic(repo)
        _push(made, "keeper")
        git(made, "checkout", "--quiet", "--detach")
        git(repo, "branch", "-D", TOPIC)
        return made

    def test_it_goes_and_its_commit_stays(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tip = _tip(where)
        run_reap(repo)
        out = capsys.readouterr().out
        assert "held by the live remote branch origin/keeper" in line_for(out, TOPIC)
        assert not where.exists()
        _drop_remote(repo, "keeper")
        assert _reachable(repo, tip)

    def test_the_plan_names_it_and_removes_nothing(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_reap(repo, reap=False)
        assert line_for(capsys.readouterr().out, TOPIC).startswith("WOULD REAP")
        assert where.is_dir()

    def test_one_commit_more_than_the_remote_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "more.txt")
        git(where, "add", "more.txt")
        git(where, "commit", "-m", "Only here")
        run_reap(repo)
        assert "no live branch of origin holds it" in _kept(capsys.readouterr().out, where)

    def test_a_remote_branch_that_is_gone_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The last fetch still shows the branch; the remote does not have it."""
        git(repo.parent / "origin.git", "update-ref", "-d", "refs/heads/keeper")
        git(repo, "config", "remote.origin.prune", "false")
        run_reap(repo)
        _kept(capsys.readouterr().out, where)

    def test_a_remote_that_does_not_answer_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "remote", "set-url", "origin", str(repo.parent / "absent.git"))
        run_reap(repo)
        assert where.is_dir(), capsys.readouterr().out

    def test_a_remote_commit_this_clone_lacks_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The branch moved on elsewhere and is not fetched, so nothing here can read it."""
        bare = repo.parent / "origin.git"
        other = repo.parent / "other"
        git(repo.parent, "clone", "--quiet", "-b", "keeper", str(bare), str(other))
        write(other / "later.txt")
        git(other, "add", "later.txt")
        git(other, "commit", "-m", "Later")
        git(other, "push", "--quiet", "origin", "keeper")
        git(repo, "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
        run_reap(repo)
        _kept(capsys.readouterr().out, where)

    def test_an_untracked_file_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "note.txt")
        run_reap(repo)
        assert "untracked file: note.txt" in _kept(capsys.readouterr().out, where)

    def test_a_lock_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "worktree", "lock", str(where))
        run_reap(repo)
        _kept(capsys.readouterr().out, where)

    def test_a_process_in_it_keeps_it(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_reap(repo, process_cwds={1: Path("/x"), 4242: where})
        _kept(capsys.readouterr().out, where)


class TestDeleteBranchWouldDeleteTheBranch:
    @pytest.mark.parametrize("proof", HELD)
    def test_a_named_worktree_goes_and_the_branch_stays(
        self, repo: Path, proof: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = _topic(repo)
        tip = _tip(where)
        SAFE[proof](repo)
        _named(repo)
        out = capsys.readouterr().out
        assert line_for(out, TOPIC).startswith("REAPED"), out
        assert f"branch {TOPIC} stays" in out
        assert f"delete-branch {TOPIC}" in out
        assert not where.exists()
        assert git(repo, "rev-parse", f"refs/heads/{TOPIC}").strip() == tip

    @pytest.mark.parametrize("proof", HELD)
    def test_one_that_was_not_named_stays_and_the_line_says_how(
        self, repo: Path, proof: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = _topic(repo)
        SAFE[proof](repo)
        run_reap(repo)
        assert f"--only {TOPIC}" in _kept(capsys.readouterr().out, where)

    @pytest.mark.parametrize("proof", sorted(SAFE))
    def test_the_two_verbs_finish_together(
        self, repo: Path, proof: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """``delete-branch``, the command it names, then ``delete-branch`` again."""
        where = _topic(repo)
        SAFE[proof](repo)
        assert _delete(repo) == 1
        said = capsys.readouterr()
        command = next(part for part in (said.out + said.err).split("`") if "worktree-reap" in part)
        words = shlex.split(command)
        run_reap(repo, only=[words[words.index("--only") + 1]])
        assert not where.exists(), capsys.readouterr().out
        if proof in WITH_ITS_BRANCH:
            assert not _exists(repo)
        else:
            assert _delete(repo) == 0
            assert not _exists(repo)

    def test_the_refusal_says_the_branch_goes_only_where_it_does(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _topic(repo)
        _own_copy(repo)
        assert _delete(repo) == 1
        said = capsys.readouterr()
        assert "worktree-reap" in said.out + said.err
        assert "and deletes the branch" not in said.out + said.err

    def test_the_proofs_above_are_every_safe_tier(self) -> None:
        """A new safe tier has to be added to ``SAFE``, or the two verbs could part again."""
        tiers = {
            value
            for name, value in vars(branch_safety).items()
            if name.startswith("TIER_") and isinstance(value, str)
        }
        safe = {tier for tier in tiers if BranchClassification(name="x", tier=tier).is_safe}
        assert safe == branch_safety.MERGED_TIERS | {branch_safety.TIER_REMOTE_HELD}

    def test_a_branch_nothing_holds_stays(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = _topic(repo)
        _named(repo)
        line = _kept(capsys.readouterr().out, where)
        assert "delete-branch would keep" in line
        assert f"branch-reject request {TOPIC}" in line

    @pytest.mark.parametrize("failure", [OSError("no git"), subprocess.TimeoutExpired("git", 1)])
    def test_a_judgement_that_fails_keeps_it(
        self,
        repo: Path,
        failure: Exception,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        where = _topic(repo)
        _own_copy(repo)

        def failing(*_args: object, **_kwargs: object) -> None:
            raise failure

        monkeypatch.setattr(branch_safety, "delete_branches", failing)
        _named(repo)
        assert "git failed" in _kept(capsys.readouterr().out, where)

    def test_a_commit_made_during_the_removal_keeps_it(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = _topic(repo)
        _own_copy(repo)

        def commit(path: Path) -> None:
            git(path, "commit", "--allow-empty", "-m", "Meanwhile")

        run_reap(repo, only=[TOPIC], before_reread=commit)
        assert "tip moved from" in _kept(capsys.readouterr().out, where)

    @pytest.mark.parametrize("detached", [False, True])
    @pytest.mark.parametrize("target", [LINE, TOPIC])
    def test_the_automatic_cleanup_takes_none_of_them(
        self, repo: Path, target: str, detached: bool
    ) -> None:
        where = _topic(repo)
        _push(where, target)
        if detached:
            git(where, "checkout", "--quiet", "--detach")
        outcome = AutomaticWholeReap(
            repo,
            BranchesConfig(default="main", integration_lines=["release/*"]),
            "main",
            process_cwds=lambda: {1: Path("/x")},
            open_files_fn=OpenFiles,
            now_fn=lambda: time.time() + LATER,
        ).reap(where)
        assert not outcome.removed
        assert "is not an ancestor of" in outcome.line
        assert where.is_dir()


class TestVotes:
    """``topic`` is held nowhere else, so only votes let it go."""

    @pytest.fixture
    def where(self, repo: Path) -> Path:
        return _topic(repo)

    @staticmethod
    def _vote(repo: Path, store: RejectStore) -> None:
        # One reviewer answers one vote, so this is not the one who judges the changes.
        voter = _reviewer(agent_id="reviewer2")
        _issue(repo, store, branch=TOPIC, reviewer=voter, issued_at=time.time() - 60)

    @staticmethod
    def _vote_on_changes(
        repo: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = _ask(repo, TOPIC)
        out, err = capsys.readouterr()
        assert code == 0, err
        (entry,) = json.loads(out)["requests"]
        request = store.read_request(entry["nonce"])
        assert request is not None
        _answer(store, request)

    def test_a_vote_on_this_tip_lets_the_worktree_go_and_the_branch_after_it(
        self, repo: Path, where: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._vote(repo, store)
        _named(repo)
        assert not where.exists(), capsys.readouterr().out
        assert _exists(repo)
        assert _delete(repo) == 0
        assert not _exists(repo)

    def test_a_vote_on_an_older_tip_keeps_it(
        self, repo: Path, where: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._vote(repo, store)
        write(where / "more.txt")
        git(where, "add", "more.txt")
        git(where, "commit", "-m", "After the vote")
        _named(repo)
        _kept(capsys.readouterr().out, where)

    def test_changes_and_an_unmerged_tip_go_with_both_votes(
        self, repo: Path, where: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "note.txt", "a note\n")
        self._vote(repo, store)
        self._vote_on_changes(repo, store, capsys)
        assert _delete(repo) == 1
        refused = capsys.readouterr()
        assert f"--only {TOPIC}" in refused.out + refused.err
        _named(repo)
        assert not where.exists(), capsys.readouterr().out
        assert _exists(repo)
        assert _delete(repo) == 0
        assert not _exists(repo)

    def test_a_change_after_the_votes_keeps_it(
        self, repo: Path, where: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "note.txt", "a note\n")
        self._vote(repo, store)
        self._vote_on_changes(repo, store, capsys)
        write(where / "note.txt", "changed later\n")
        _named(repo)
        _kept(capsys.readouterr().out, where)

    def test_the_vote_on_the_branch_alone_keeps_the_changes(
        self, repo: Path, where: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "note.txt", "a note\n")
        self._vote(repo, store)
        _named(repo)
        line = _kept(capsys.readouterr().out, where)
        assert f"branch-reject request --worktree {TOPIC}" in line

    def test_with_neither_vote_the_line_names_both(
        self, repo: Path, where: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "note.txt", "a note\n")
        _named(repo)
        line = _kept(capsys.readouterr().out, where)
        assert f"branch-reject request {TOPIC}" in line
        assert f"branch-reject request --worktree {TOPIC}" in line

    def test_the_vote_on_the_changes_alone_keeps_the_commit(
        self, repo: Path, where: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(where / "note.txt", "a note\n")
        self._vote_on_changes(repo, store, capsys)
        _named(repo)
        line = _kept(capsys.readouterr().out, where)
        assert f"branch-reject request {TOPIC}" in line


def test_a_merged_worktree_goes_as_before(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    where = add_done_worktree(repo, TOPIC)
    _named(repo)
    assert "proved against" in line_for(capsys.readouterr().out, TOPIC)
    assert not where.exists()
    assert not _exists(repo)
