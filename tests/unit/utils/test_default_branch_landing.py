"""Tests for default_branch_landing: how work reaches the default branch (issue #629).

Owner rule: a landing on the default branch is a merge commit. Two readings of
a command against real git state back that rule:

* ``fast_forward_landings`` -- a ``git merge``/``git pull`` that would move the
  default branch by fast-forward onto someone's work;
* ``direct_commits_pushed`` -- the non-merge commits a ``git push`` would add to
  the remote default branch, first-parent, minus the commits the rule exempts.

Every test builds a real repository with a bare "remote" under ``tmp_path``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.default_branch_landing import (
    LandingPolicy,
    default_moved_before_push,
    describe_direct_commits,
    direct_commits_pushed,
    fast_forward_landings,
    reapplied_onto_default,
)
from tests.support.git_fixtures import commit_content, run_git

_REMOTE = "origin"
_DEFAULT = "main"
_PLAN_DIR = "CLAUDE/Plan"
_GENERATED = "Auto: hooks daemon regenerated CLAUDE.md handler guidance"
_POLICY = LandingPolicy(plan_dir=_PLAN_DIR, generated_claude_md_subject=_GENERATED)


def _default_for(_repo: Path) -> str | None:
    return _DEFAULT


def _identity(repo: Path) -> None:
    run_git(repo, "config", "user.email", "t@t")
    run_git(repo, "config", "user.name", "tester")
    run_git(repo, "config", "commit.gpgsign", "false")


def _commit_file(repo: Path, rel_path: str, message: str) -> None:
    path = repo / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{message}\n", encoding="utf-8")
    run_git(repo, "add", rel_path)
    run_git(repo, "commit", "-m", message)


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone on ``main`` in sync with a bare ``origin`` holding one root commit."""
    seed = tmp_path / "seed"
    seed.mkdir()
    run_git(seed, "init", "-b", _DEFAULT)
    _identity(seed)
    commit_content(seed, "root")
    bare = tmp_path / "remote.git"
    run_git(tmp_path, "clone", "--bare", str(seed), str(bare))
    work = tmp_path / "work"
    run_git(tmp_path, "clone", str(bare), str(work))
    _identity(work)
    return work


def _topic(repo: Path, name: str = "topic") -> None:
    """A topic branch one commit ahead of main; main stays checked out."""
    run_git(repo, "checkout", "-b", name)
    commit_content(repo, f"{name} work")
    run_git(repo, "checkout", _DEFAULT)


def _ff(command: str, cwd: Path) -> list[str]:
    return fast_forward_landings(command, cwd, _default_for, _REMOTE)


def _pushed(command: str, cwd: Path, policy: LandingPolicy = _POLICY) -> list[str]:
    return [
        found.sha for found in direct_commits_pushed(command, cwd, _default_for, _REMOTE, policy)
    ]


class TestFastForwardLandings:
    @pytest.mark.parametrize(
        "command",
        [
            "git merge --ff-only topic",
            "git merge --ff topic",
            "git merge topic",
            "git pull --ff-only . topic",
        ],
    )
    def test_fast_forward_of_main_onto_a_topic_is_found(self, clone: Path, command: str) -> None:
        _topic(clone)
        assert _ff(command, clone) != []

    def test_found_through_dash_c_from_another_directory(self, clone: Path, tmp_path: Path) -> None:
        _topic(clone)
        assert _ff(f"git -C {clone} merge --ff-only topic", tmp_path) != []

    @pytest.mark.parametrize(
        "command",
        [
            "git merge --no-ff topic",
            "git merge --ff-only origin/main",
            "git merge --ff-only main",
            "git pull --ff-only",
            "git pull --ff-only origin main",
            "git pull",
            "git merge --abort",
            "echo git merge --ff-only topic",
        ],
    )
    def test_merge_commits_and_syncs_are_not_found(self, clone: Path, command: str) -> None:
        _topic(clone)
        assert _ff(command, clone) == []

    def test_plain_merge_that_cannot_fast_forward_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        commit_content(clone, "main moved on")
        assert _ff("git merge topic", clone) == []

    def test_plain_merge_with_merge_ff_false_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "config", "merge.ff", "false")
        assert _ff("git merge topic", clone) == []

    def test_fast_forward_on_a_topic_branch_is_not_found(self, clone: Path) -> None:
        _topic(clone, "other")
        run_git(clone, "checkout", "-b", "work-branch")
        assert _ff("git merge --ff-only other", clone) == []

    def test_unknown_target_is_not_found(self, clone: Path) -> None:
        assert _ff("git merge --ff-only no-such-branch", clone) == []


def _published_topic(repo: Path) -> None:
    """A topic one commit ahead of main, pushed to origin; main checked out."""
    _topic(repo)
    run_git(repo, "push", _REMOTE, "topic")


class TestFastForwardPullsAndFetchHead:
    """I1: a plain pull of a topic, and a merge of FETCH_HEAD, fast-forward main."""

    @pytest.mark.parametrize(
        "command",
        [
            "git pull origin topic",
            "git pull --no-rebase origin topic",
            "git pull origin topic:topic",
            "git pull origin refs/heads/topic",
        ],
    )
    def test_plain_pull_of_a_topic_is_found(self, clone: Path, command: str) -> None:
        _published_topic(clone)
        assert _ff(command, clone) != []

    def test_pull_with_pull_ff_false_is_not_found(self, clone: Path) -> None:
        _published_topic(clone)
        run_git(clone, "config", "pull.ff", "false")
        assert _ff("git pull origin topic", clone) == []

    def test_pull_with_pull_ff_only_is_found_even_with_merge_ff_false(self, clone: Path) -> None:
        _published_topic(clone)
        run_git(clone, "config", "merge.ff", "false")
        run_git(clone, "config", "pull.ff", "only")
        assert _ff("git pull origin topic", clone) != []

    def test_pull_of_an_unresolvable_source_fails_closed(self, clone: Path) -> None:
        assert _ff("git pull origin not-fetched-yet", clone) != []

    def test_merge_of_fetch_head_after_fetching_a_topic_is_found(self, clone: Path) -> None:
        _published_topic(clone)
        assert _ff("git fetch origin topic && git merge FETCH_HEAD", clone) != []

    def test_ff_only_merge_of_a_fetched_topic_head_is_found(self, clone: Path) -> None:
        _published_topic(clone)
        run_git(clone, "fetch", _REMOTE, "topic")
        assert _ff("git merge --ff-only FETCH_HEAD", clone) != []

    @pytest.mark.parametrize(
        "command",
        [
            "git fetch && git merge --ff-only FETCH_HEAD",
            "git fetch origin && git merge FETCH_HEAD",
            "git fetch origin main && git merge --ff-only FETCH_HEAD",
        ],
    )
    def test_merge_of_the_fetched_default_is_a_sync(self, clone: Path, command: str) -> None:
        _published_topic(clone)
        assert _ff(command, clone) == []

    def test_merge_of_a_fetch_head_already_on_the_remote_default_is_a_sync(
        self, clone: Path
    ) -> None:
        _published_topic(clone)
        run_git(clone, "fetch", _REMOTE)
        assert _ff("git merge --ff-only FETCH_HEAD", clone) == []


class TestDirectCommitsPushed:
    def test_non_merge_commit_on_main_is_found_for_implicit_push(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        assert len(_pushed("git push", clone)) == 1

    @pytest.mark.parametrize(
        "command",
        [
            "git push origin main",
            "git push origin HEAD:main",
            "git push origin +main:refs/heads/main",
            "git push -u origin main",
            "git push --force-with-lease origin main",
        ],
    )
    def test_explicit_refspecs_naming_main_are_found(self, clone: Path, command: str) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        assert len(_pushed(command, clone)) == 1

    def test_pushing_a_topic_onto_main_from_the_topic_is_found(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "checkout", "topic")
        assert len(_pushed("git push origin HEAD:main", clone)) == 1

    @pytest.mark.parametrize(
        "command",
        [
            "git push origin topic",
            "git push --dry-run origin main",
            "git push --delete origin topic",
            "git push origin :topic",
            "git push --tags",
            "echo git push origin main",
        ],
    )
    def test_pushes_that_do_not_move_main_are_not_found(self, clone: Path, command: str) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        assert _pushed(command, clone) == []

    def test_a_merge_commit_landing_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "merge", "--no-ff", "-m", "Merge topic", "topic")
        assert _pushed("git push origin main", clone) == []

    def test_commits_behind_a_merge_second_parent_are_not_counted(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic")
        _commit_file(clone, "src/one.py", "topic one")
        _commit_file(clone, "src/two.py", "topic two")
        run_git(clone, "checkout", _DEFAULT)
        run_git(clone, "merge", "--no-ff", "-m", "Merge topic", "topic")
        assert _pushed("git push", clone) == []

    def test_plan_directory_only_commit_is_exempt(self, clone: Path) -> None:
        _commit_file(clone, f"{_PLAN_DIR}/00001-x/PLAN.md", "plan")
        _commit_file(clone, f"{_PLAN_DIR}/00001-x/JOURNAL/entry.md", "journal")
        assert _pushed("git push origin main", clone) == []

    def test_commit_touching_plan_dir_and_code_is_found(self, clone: Path) -> None:
        (clone / "src").mkdir()
        (clone / "src" / "a.py").write_text("x\n", encoding="utf-8")
        plan = clone / _PLAN_DIR / "00001-x"
        plan.mkdir(parents=True)
        (plan / "PLAN.md").write_text("x\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-m", "mixed")
        assert len(_pushed("git push origin main", clone)) == 1

    def test_configured_plan_directory_is_honoured(self, clone: Path) -> None:
        _commit_file(clone, "docs/plans/00001-x/PLAN.md", "plan")
        policy = LandingPolicy(plan_dir="docs/plans/", generated_claude_md_subject=_GENERATED)
        assert _pushed("git push origin main", clone, policy) == []
        assert len(_pushed("git push origin main", clone)) == 1

    def test_generated_claude_md_commit_is_exempt(self, clone: Path) -> None:
        _commit_file(clone, "CLAUDE.md", _GENERATED)
        assert _pushed("git push origin main", clone) == []

    def test_generated_subject_on_other_files_is_found(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", _GENERATED)
        assert len(_pushed("git push origin main", clone)) == 1

    def test_only_the_new_commits_are_judged(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "already pushed")
        run_git(clone, "push", "origin", _DEFAULT)
        _topic(clone)
        run_git(clone, "merge", "--no-ff", "-m", "Merge topic", "topic")
        assert _pushed("git push origin main", clone) == []

    def test_root_commit_is_exempt(self, tmp_path: Path) -> None:
        bare = tmp_path / "empty.git"
        run_git(tmp_path, "init", "--bare", "-b", _DEFAULT, str(bare))
        work = tmp_path / "fresh"
        work.mkdir()
        run_git(work, "init", "-b", _DEFAULT)
        _identity(work)
        run_git(work, "remote", "add", _REMOTE, str(bare))
        _commit_file(work, "README.md", "initial commit")
        assert _pushed("git push -u origin main", work) == []
        _commit_file(work, "src/a.py", "second, direct")
        assert len(_pushed("git push -u origin main", work)) == 1

    def test_unresolvable_source_is_not_found(self, clone: Path) -> None:
        assert _pushed("git push origin no-such-branch:main", clone) == []

    def test_found_commit_carries_subject_and_paths(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        found = direct_commits_pushed("git push", clone, _default_for, _REMOTE, _POLICY)
        assert found[0].subject == "direct code commit"
        assert found[0].paths == ("src/a.py",)


def _reapply(command: str, cwd: Path) -> list[str]:
    return reapplied_onto_default(command, cwd, _default_for)


class TestReappliedOntoDefault:
    @pytest.mark.parametrize(
        "command",
        [
            "git cherry-pick abc1234",
            "git cherry-pick -x topic",
            "git rebase topic",
            "git rebase -i HEAD~2",
            "git pull --rebase",
            "git pull -r origin main",
            "git pull --rebase=merges origin topic",
            "git -c pull.rebase=true pull",
        ],
    )
    def test_reapplying_on_main_is_found(self, clone: Path, command: str) -> None:
        _commit_file(clone, "src/local.py", "local work on main")
        assert _reapply(command, clone) != []

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase --abort",
            "git rebase --quit",
            "git cherry-pick --abort",
            "git pull --rebase=false",
            "git pull --no-rebase",
            "git pull",
            "git pull --ff-only",
            "echo git cherry-pick abc1234",
        ],
    )
    def test_non_reapplying_commands_on_main_are_not_found(self, clone: Path, command: str) -> None:
        assert _reapply(command, clone) == []

    def test_plain_pull_with_pull_rebase_configured_is_found(self, clone: Path) -> None:
        _commit_file(clone, "src/local.py", "local work on main")
        run_git(clone, "config", "pull.rebase", "true")
        assert _reapply("git pull", clone) != []

    @pytest.mark.parametrize(
        "command",
        ["git pull --ff-only", "git pull", "git pull --ff-only origin main", "git pull --rebase"],
    )
    def test_rebasing_pull_with_nothing_local_is_not_found(self, clone: Path, command: str) -> None:
        """I2: a rebase of no local commits re-applies nothing; --ff-only never rebases."""
        run_git(clone, "config", "pull.rebase", "true")
        assert _reapply(command, clone) == []

    def test_ff_only_pull_with_local_commits_and_pull_rebase_is_not_found(
        self, clone: Path
    ) -> None:
        _commit_file(clone, "src/local.py", "local work on main")
        run_git(clone, "config", "pull.rebase", "true")
        assert _reapply("git pull --ff-only", clone) == []

    def test_ff_only_pull_in_a_reference_clone_is_not_found(
        self, clone: Path, tmp_path: Path
    ) -> None:
        run_git(clone, "config", "pull.rebase", "true")
        assert _reapply(f"git -C {clone} pull --ff-only", tmp_path) == []

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main topic",
            "git rebase --onto main main~0 topic",
            "git rebase -X theirs main topic",
        ],
    )
    def test_rebase_of_a_named_topic_from_main_is_not_found(
        self, clone: Path, command: str
    ) -> None:
        """I3: a rebase with a branch argument rewrites that branch, not main."""
        _topic(clone)
        assert _reapply(command, clone) == []

    def test_rebase_naming_main_as_its_branch_from_a_topic_is_found(self, clone: Path) -> None:
        _on_topic(clone)
        assert _reapply("git rebase topic main", clone) != []

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main",
            "git rebase origin/main",
            "git rebase HEAD",
            "git rebase --onto main main",
            "git rebase --onto=origin/main origin/main",
        ],
    )
    def test_rebase_onto_head_itself_on_main_is_not_found(self, clone: Path, command: str) -> None:
        """A rebase whose upstream (and --onto) is HEAD's own commit rewrites nothing."""
        assert _reapply(command, clone) == []

    def test_rebase_onto_its_remote_copy_with_local_commits_is_found(self, clone: Path) -> None:
        _commit_file(clone, "src/local.py", "local work on main")
        assert _reapply("git rebase origin/main", clone) != []

    def test_rebase_of_main_behind_a_topic_is_found(self, clone: Path) -> None:
        """Main behind the topic: the rebase fast-forwards main onto it."""
        _topic(clone)
        assert _reapply("git rebase topic", clone) != []

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase -i topic",
            "git rebase --exec true topic",
            "git rebase --root",
            "git rebase --onto origin/main topic",
            "git rebase topic main",
            "git rebase",
            "git rebase no-such-ref",
            "git fetch && git rebase topic",
            "git checkout main && git rebase topic",
        ],
    )
    def test_rebase_that_may_rewrite_main_is_still_found(self, clone: Path, command: str) -> None:
        """Main sits on the topic's commit: any other effect, an unresolvable base
        or an earlier git run in the command fails closed."""
        _topic(clone)
        run_git(clone, "reset", "--hard", "topic")
        assert _reapply(command, clone) != []

    def test_rebasing_pull_of_a_topic_with_nothing_local_is_found(self, clone: Path) -> None:
        assert _reapply("git pull --rebase origin topic", clone) != []

    @pytest.mark.parametrize(
        "command", ["git cherry-pick abc1234", "git rebase main", "git pull --rebase"]
    )
    def test_reapplying_on_a_topic_branch_is_not_found(self, clone: Path, command: str) -> None:
        run_git(clone, "checkout", "-b", "topic")
        assert _reapply(command, clone) == []


def _on_topic(repo: Path) -> None:
    """A topic one commit ahead of main, checked out."""
    _topic(repo)
    run_git(repo, "checkout", "topic")


def _moved(command: str, cwd: Path) -> list[str]:
    return default_moved_before_push(command, cwd, _default_for, _REMOTE)


class TestSwitchesInTheSameCommand:
    """C1: a switch earlier in the command decides the branch later runs judge."""

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout main && git merge --ff-only topic && git push origin main",
            "git switch main && git merge topic",
            "git checkout main; git merge --ff-only topic",
        ],
    )
    def test_fast_forward_after_a_switch_to_main_is_found(self, clone: Path, command: str) -> None:
        _on_topic(clone)
        assert _ff(command, clone) != []

    def test_fast_forward_after_a_switch_away_from_main_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "branch", "other")
        assert _ff("git checkout other && git merge --ff-only topic", clone) == []

    def test_cherry_pick_after_a_switch_to_main_is_found(self, clone: Path) -> None:
        _on_topic(clone)
        assert _reapply("git switch main && git cherry-pick topic && git push", clone) != []

    def test_rebase_after_a_switch_away_from_main_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        assert _reapply("git checkout topic && git rebase main", clone) == []

    def test_rebasing_pull_after_a_switch_to_main_is_found(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "local work on main")
        _on_topic(clone)
        assert _reapply("git checkout main && git pull --rebase && git push", clone) != []


class TestDefaultMovedBeforePush:
    """C1: a push in the same command as a run that may move the default branch."""

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout main && git merge --ff-only topic && git push origin main",
            "git switch main && git cherry-pick topic && git push",
            "git checkout main && git reset --hard topic && git push origin main",
            "git branch -f main topic && git push origin main",
            "git update-ref refs/heads/main topic && git push origin main",
            "git checkout -B main topic && git push origin main",
            "git push origin main:main && git checkout main && git merge topic; git push",
        ],
    )
    def test_push_after_a_default_move_is_found(self, clone: Path, command: str) -> None:
        _on_topic(clone)
        assert _moved(command, clone) != []

    @pytest.mark.parametrize(
        "command",
        [
            "git checkout main && git merge --no-ff topic && git push origin main",
            "git checkout main && git pull --ff-only && git push origin main",
            "git checkout main && git merge --ff-only origin/main && git push",
            "git merge --ff-only main && git push origin topic",
            "git checkout main && git merge --ff-only topic && git push origin topic",
            "git push origin main && git checkout main && git merge topic",
            "git merge topic",
        ],
    )
    def test_push_without_a_default_move_before_it_is_not_found(
        self, clone: Path, command: str
    ) -> None:
        _on_topic(clone)
        assert _moved(command, clone) == []


def _origin_url(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "config", "--get", "remote.origin.url"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _pushed_topic_with_work(repo: Path) -> None:
    """On a topic one direct commit ahead of main, already pushed as the topic."""
    run_git(repo, "checkout", "-b", "topic")
    _commit_file(repo, "src/topic.py", "topic direct commit")
    run_git(repo, "push", _REMOTE, "topic")


class TestPushDestinations:
    """I4: every way a push can name the remote and the destination."""

    @pytest.mark.parametrize(
        "command", ["git push --repo=origin topic:main", "git push --repo origin topic:main"]
    )
    def test_repo_option_names_the_remote(self, clone: Path, command: str) -> None:
        _pushed_topic_with_work(clone)
        assert len(_pushed(command, clone)) == 1

    def test_url_of_a_configured_remote_uses_that_remote(self, clone: Path) -> None:
        _pushed_topic_with_work(clone)
        assert len(_pushed(f"git push {_origin_url(clone)} topic:main", clone)) == 1

    def test_unfetched_remote_fails_closed(self, clone: Path, tmp_path: Path) -> None:
        _pushed_topic_with_work(clone)
        other = tmp_path / "other.git"
        run_git(tmp_path, "init", "--bare", "-b", _DEFAULT, str(other))
        found = direct_commits_pushed(
            f"git push {other} topic:main", clone, _default_for, _REMOTE, _POLICY
        )
        assert [commit.subject for commit in found] == ["topic direct commit"]
        assert found[0].base_unknown is True
        assert "Fetch the remote's default branch first" in describe_direct_commits(found)

    def test_fetched_remote_commit_is_not_marked_unknown(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        found = direct_commits_pushed("git push", clone, _default_for, _REMOTE, _POLICY)
        assert found[0].base_unknown is False

    def test_push_default_upstream_to_main_is_found(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "work", "origin/main")
        _commit_file(clone, "src/a.py", "direct code commit")
        run_git(clone, "config", "push.default", "upstream")
        assert len(_pushed("git push", clone)) == 1

    def test_remote_push_refspec_config_is_used(self, clone: Path) -> None:
        _pushed_topic_with_work(clone)
        run_git(clone, "config", "remote.origin.push", "refs/heads/topic:refs/heads/main")
        assert len(_pushed("git push origin", clone)) == 1
        assert len(_pushed("git push", clone)) == 1

    def test_glob_refspec_onto_main_is_found(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        assert len(_pushed("git push origin 'refs/heads/*:refs/heads/*'", clone)) == 1

    def test_push_default_matching_pushes_main_from_a_topic(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        run_git(clone, "checkout", "-b", "topic")
        run_git(clone, "config", "push.default", "matching")
        assert len(_pushed("git push", clone)) == 1

    def test_push_default_nothing_pushes_nothing(self, clone: Path) -> None:
        _commit_file(clone, "src/a.py", "direct code commit")
        run_git(clone, "config", "push.default", "nothing")
        assert _pushed("git push", clone) == []

    def test_push_default_current_from_a_topic_is_not_found(self, clone: Path) -> None:
        _pushed_topic_with_work(clone)
        run_git(clone, "config", "push.default", "current")
        assert _pushed("git push", clone) == []
