"""Tests for the Stop and SubagentStop branch judgement (Plan 00558 Task 4.4)."""

from __future__ import annotations

import dataclasses
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import branch_stop_guard as stop_guard_module
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_keep import CompletionKeep, keep_branch
from claude_code_hooks_daemon.core.branch_park import park_branch, park_history_for
from claude_code_hooks_daemon.core.branch_records import (
    CREATOR_KEY,
    TOUCHED_KEY,
    touched_by_session,
)
from claude_code_hooks_daemon.core.branch_reject import (
    Inventory,
    RejectRequest,
    RejectStore,
    main_checkout,
    new_id,
)
from claude_code_hooks_daemon.core.branch_stop_guard import (
    StopCheck,
    StopJudgement,
    judge_stop,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.git_fixtures import age_branch_reflog, commit_content, content_tree

SESSION = "sess-1"
AGENT = "agent-1"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _touch(repo: Path, branch: str, agent: str = "") -> None:
    _git(repo, "config", "--add", f"branch.{branch}.{TOUCHED_KEY}", f"{SESSION}:{agent}")
    # The touch recorder names the first agent to touch a branch as its creator (Plan 00665 F2).
    key = f"branch.{branch}.{CREATOR_KEY}"
    absent = subprocess.run(["git", "-C", str(repo), "config", "--get", key], check=False)
    if agent and absent.returncode != 0:
        _git(repo, "config", key, f"{SESSION}:{agent}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    # The inventory cache lives under untracked/, which a real checkout ignores.
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _branch(repo: Path, name: str, *, push: bool = False, commit: bool = True) -> None:
    _git(repo, "branch", name, "main")
    if commit:
        tree = tmp_commit(repo, name)
        # An unlabelled update (no -m), as a script's reflog reads. The stop guard counts any
        # entry it does not recognise as work; the inventory needs the branch to be past the
        # unstarted grace window before it reads such a branch as merged.
        _git(repo, "update-ref", f"refs/heads/{name}", tree)
        age_branch_reflog(repo, name)
    if push:
        _git(repo, "push", "-q", "origin", name)


def tmp_commit(repo: Path, name: str) -> str:
    """A content commit on top of ``name`` (its tree adds one file), not yet on any ref."""
    tree = content_tree(repo, _git(repo, "rev-parse", f"{name}^{{tree}}").strip())
    parent = _git(repo, "rev-parse", name).strip()
    return _git(repo, "commit-tree", tree, "-p", parent, "-m", f"work on {name}").strip()


def _judge(
    repo: Path,
    *,
    agent: str | None = None,
    handoff: bool = False,
    config: BranchesConfig | None = None,
    budget: float = Timeout.GIT_STOP_GUARD_BUDGET,
    agent_cwd: Path | None = None,
) -> StopJudgement:
    cfg = config or BranchesConfig()
    inventory = build_inventory(repo, cfg)
    return judge_stop(
        repo,
        inventory,
        cfg,
        session_id=SESSION,
        agent_id=agent,
        handoff=handoff,
        budget=budget,
        agent_cwd=agent_cwd,
    )


def _checks(judgement: StopJudgement) -> set[tuple[str, StopCheck]]:
    return {(f.branch, f.check) for f in judgement.findings}


class TestTouchedBySession:
    def test_maps_branch_to_agent_ids(self, repo: Path) -> None:
        _branch(repo, "a")
        _touch(repo, "a")
        _touch(repo, "a", AGENT)
        assert touched_by_session(repo, SESSION) == {"a": {"", AGENT}}

    def test_other_session_ignored(self, repo: Path) -> None:
        _branch(repo, "a")
        _git(repo, "config", "--add", f"branch.a.{TOUCHED_KEY}", "other:")
        assert touched_by_session(repo, SESSION) == {}


class TestDirty:
    def test_untracked_file_in_branch_worktree_blocks(self, repo: Path, tmp_path: Path) -> None:
        _branch(repo, "work", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "work")
        (wt / "new.txt").write_text("x")
        _touch(repo, "work")
        judgement = _judge(repo)
        assert (("work", StopCheck.DIRTY)) in _checks(judgement)

    def test_clean_pushed_branch_is_clean(self, repo: Path, tmp_path: Path) -> None:
        _branch(repo, "work", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "work")
        _touch(repo, "work")
        assert _judge(repo).findings == ()

    def test_subagent_dirty_not_judged_for_coordinator(self, repo: Path, tmp_path: Path) -> None:
        _branch(repo, "work", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "work")
        (wt / "new.txt").write_text("x")
        _touch(repo, "work", AGENT)
        assert _judge(repo).findings == ()
        assert (("work", StopCheck.DIRTY)) in _checks(_judge(repo, agent=AGENT))

    def test_an_unknown_worktree_listing_is_not_called_clean(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _touch(repo, "work")
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        unknown = dataclasses.replace(
            inventory.records["work"], worktree=None, worktree_known=False
        )
        inventory = dataclasses.replace(inventory, records={**inventory.records, "work": unknown})
        judgement = judge_stop(
            repo, inventory, cfg, session_id=SESSION, agent_id=None, budget=Timeout.GIT_CONTEXT
        )
        assert judgement.incomplete is True


def _main_checkout_on_merged_branch(repo: Path) -> None:
    """Issue 540's shape: the main checkout sits on a merged branch with prior tracked dirt."""
    (repo / "cfg.txt").write_text("one\n")
    _git(repo, "add", "cfg.txt")
    _git(repo, "commit", "-q", "-m", "cfg")
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "checkout", "-q", "-b", "work")
    commit_content(repo, "work")
    _git(repo, "push", "-q", "origin", "work")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge work", "work")
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "checkout", "-q", "work")
    (repo / "cfg.txt").write_text("changed before the agent started\n")
    _touch(repo, "work", AGENT)


def _commands(judgement: StopJudgement) -> list[str]:
    return [command for finding in judgement.findings for command in finding.commands]


class TestSubagentJudgedByItsOwnWorktree:
    """Issue 540: a sub-agent is never held to the main checkout's branch or its dirt."""

    def test_main_checkout_dirt_stays_held_but_worded_neutrally(self, repo: Path) -> None:
        """No baseline records which dirt predates the agent, so none is eased."""
        _main_checkout_on_merged_branch(repo)
        judgement = _judge(repo, agent=AGENT, agent_cwd=repo)
        held = [f for f in judgement.findings if not f.advisory]
        assert [f.check for f in held] == [StopCheck.DIRTY]
        assert "may predate this sub-agent" in held[0].note
        assert not any("add -A" in c for c in held[0].commands)
        assert not any("worktree remove" in c or "branch -d" in c for c in _commands(judgement))

    def test_new_dirt_in_the_main_checkout_holds_the_subagent(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "checkout", "-q", "work")
        (repo / "made-by-agent.txt").write_text("x")
        _touch(repo, "work", AGENT)
        held = [
            f.check for f in _judge(repo, agent=AGENT, agent_cwd=repo).findings if not f.advisory
        ]
        assert held == [StopCheck.DIRTY]

    def test_unpushed_commits_in_the_main_checkout_stay_held(self, repo: Path) -> None:
        _branch(repo, "work")
        _git(repo, "checkout", "-q", "work")
        _touch(repo, "work", AGENT)
        judgement = _judge(repo, agent=AGENT, agent_cwd=repo)
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("work", StopCheck.UNPUSHED)]
        assert all(f.note == "" for f in judgement.findings)

    def test_a_cwd_in_a_worktree_subdirectory_resolves_to_that_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _branch(repo, "feat", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "feat")
        (wt / "sub" / "deeper").mkdir(parents=True)
        (wt / "sub" / "deeper" / "new.txt").write_text("x")
        budget = stop_guard_module._Budget(Timeout.GIT_STOP_GUARD_BUDGET, repo)
        found = stop_guard_module._agent_worktree(repo, wt / "sub" / "deeper", budget)
        assert found == stop_guard_module.AgentWorktree(path=wt.resolve(), is_main=False)
        _touch(repo, "feat", AGENT)
        judgement = _judge(repo, agent=AGENT, agent_cwd=wt / "sub" / "deeper")
        held = [(f.branch, f.check, f.note) for f in judgement.findings if not f.advisory]
        assert held == [("feat", StopCheck.DIRTY, "")]

    def test_a_cwd_outside_the_repo_keeps_the_prior_verdict_with_the_note(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _main_checkout_on_merged_branch(repo)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        _git(elsewhere, "init", "-q")
        budget = stop_guard_module._Budget(Timeout.GIT_STOP_GUARD_BUDGET, repo)
        assert stop_guard_module._agent_worktree(repo, elsewhere, budget) is None
        judgement = _judge(repo, agent=AGENT, agent_cwd=elsewhere)
        held = [f for f in judgement.findings if not f.advisory]
        assert [f.check for f in held] == [StopCheck.DIRTY]
        assert all("could not be determined" in f.note for f in judgement.findings)

    def test_an_unknown_agent_worktree_keeps_the_prior_verdict(self, repo: Path) -> None:
        _main_checkout_on_merged_branch(repo)
        judgement = _judge(repo, agent=AGENT, agent_cwd=None)
        held = [f for f in judgement.findings if not f.advisory]
        assert [f.check for f in held] == [StopCheck.DIRTY]
        assert any("could not be determined" in f.note for f in judgement.findings)

    def test_a_cwd_outside_the_repo_still_blocks_on_unpushed_commits(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _branch(repo, "work")
        _git(repo, "checkout", "-q", "work")
        _touch(repo, "work", AGENT)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        _git(elsewhere, "init", "-q")
        judgement = _judge(repo, agent=AGENT, agent_cwd=elsewhere)
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("work", StopCheck.UNPUSHED)]
        assert all("could not be determined" in f.note for f in judgement.findings)

    def test_a_missing_cwd_still_blocks_on_unpushed_commits(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _branch(repo, "work")
        _git(repo, "checkout", "-q", "work")
        _touch(repo, "work", AGENT)
        judgement = _judge(repo, agent=AGENT, agent_cwd=tmp_path / "gone")
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("work", StopCheck.UNPUSHED)]
        assert all("could not be determined" in f.note for f in judgement.findings)

    def test_an_unreadable_main_still_blocks_on_unpushed_commits(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _branch(repo, "work")
        _branch(repo, "feat", push=True)
        _git(repo, "checkout", "-q", "work")
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "feat")
        _touch(repo, "work", AGENT)
        monkeypatch.setattr(stop_guard_module._Budget, "main_worktree", lambda _self: None)
        judgement = _judge(repo, agent=AGENT, agent_cwd=wt)
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("work", StopCheck.UNPUSHED)]

    def test_unreadable_worktree_listing_still_never_offers_removing_main(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _main_checkout_on_merged_branch(repo)
        monkeypatch.setattr(stop_guard_module._Budget, "main_worktree", lambda _self: None)
        judgement = _judge(repo, agent=AGENT, agent_cwd=repo)
        held = [f for f in judgement.findings if not f.advisory]
        assert [f.check for f in held] == [StopCheck.DIRTY]
        assert "may predate this sub-agent" in held[0].note
        assert not any("worktree remove" in c for c in _commands(judgement))

    def test_the_agents_own_linked_worktree_is_still_judged(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _branch(repo, "feat", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "feat")
        (wt / "new.txt").write_text("x")
        _touch(repo, "feat", AGENT)
        judgement = _judge(repo, agent=AGENT, agent_cwd=wt)
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("feat", StopCheck.DIRTY)]

    @staticmethod
    def _merged_in_a_worktree(repo: Path, tree: Path) -> None:
        """The parent merged ``feat`` while the sub-agent still runs in ``tree``."""
        _branch(repo, "feat", push=True)
        _git(repo, "worktree", "add", "-q", str(tree), "feat")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "feat", AGENT)

    def test_a_merged_branch_in_the_agents_own_worktree_is_the_parents(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """GitHub #1021: the remedy would delete the directory the agent runs in."""
        self._merged_in_a_worktree(repo, tmp_path / "wt")
        judgement = _judge(repo, agent=AGENT, agent_cwd=tmp_path / "wt")
        merged = [f for f in judgement.findings if f.check == StopCheck.MERGED]
        assert [(f.branch, f.advisory) for f in merged] == [("feat", True)]
        assert "after it has stopped" in merged[0].note
        assert _commands(judgement) == []

    def test_dirt_beside_it_still_holds_the_agent(self, repo: Path, tmp_path: Path) -> None:
        self._merged_in_a_worktree(repo, tmp_path / "wt")
        (tmp_path / "wt" / "new.txt").write_text("x")
        judgement = _judge(repo, agent=AGENT, agent_cwd=tmp_path / "wt")
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("feat", StopCheck.DIRTY)]

    def test_the_parent_is_still_held_to_it(self, repo: Path, tmp_path: Path) -> None:
        self._merged_in_a_worktree(repo, tmp_path / "wt")
        held = [(f.branch, f.check) for f in _judge(repo).findings if not f.advisory]
        assert held == [("feat", StopCheck.MERGED)]
        assert any("worktree remove" in command for command in _commands(_judge(repo)))

    def test_a_merged_branch_in_another_worktree_still_holds_the_agent(
        self, repo: Path, tmp_path: Path
    ) -> None:
        self._merged_in_a_worktree(repo, tmp_path / "wt")
        _branch(repo, "mine", push=True)
        _git(repo, "worktree", "add", "-q", str(tmp_path / "own"), "mine")
        judgement = _judge(repo, agent=AGENT, agent_cwd=tmp_path / "own")
        held = [(f.branch, f.check) for f in judgement.findings if not f.advisory]
        assert held == [("feat", StopCheck.MERGED)]

    def test_coordinator_still_judges_its_own_main_checkout(self, repo: Path) -> None:
        _main_checkout_on_merged_branch(repo)
        _touch(repo, "work")
        held = [f.check for f in _judge(repo).findings if not f.advisory]
        assert held == [StopCheck.DIRTY]


class TestUnpushed:
    def test_unpushed_commits_block_main_thread(self, repo: Path) -> None:
        _branch(repo, "work")
        _touch(repo, "work")
        judgement = _judge(repo)
        assert _checks(judgement) == {("work", StopCheck.UNPUSHED)}
        finding = judgement.findings[0]
        assert any("git merge --no-ff work" in c for c in finding.commands)
        assert any("branch-reject request work" in c for c in finding.commands)
        assert not any("push" in c for c in finding.commands)
        assert not finding.advisory

    @staticmethod
    def _published_then_advanced(repo: Path) -> None:
        _branch(repo, "work")
        _git(repo, "push", "-q", "origin", "work")
        _git(repo, "branch", "-q", "--set-upstream-to=origin/work", "work")
        _git(repo, "checkout", "-q", "work")
        commit_content(repo, "more work")
        _git(repo, "checkout", "-q", "main")
        _touch(repo, "work")

    def test_a_branch_with_an_upstream_may_also_be_pushed(self, repo: Path) -> None:
        self._published_then_advanced(repo)
        finding = _judge(repo).findings[0]
        assert "git push origin work" in finding.commands

    def test_a_push_remote_block_removes_the_push_line(self, repo: Path) -> None:
        self._published_then_advanced(repo)
        _git(repo, "config", "branch.work.pushRemote", "no-public-push")
        finding = _judge(repo).findings[0]
        assert not any("push" in c for c in finding.commands)

    def test_a_branch_touched_then_switched_away_from_is_still_judged(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "-b", "work")
        commit_content(repo, "unpushed work")
        _touch(repo, "work")
        _touch(repo, "work", AGENT)
        _git(repo, "checkout", "-q", "main")
        assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
        assert _checks(_judge(repo)) == {("work", StopCheck.UNPUSHED)}
        assert _checks(_judge(repo, agent=AGENT)) == {("work", StopCheck.UNPUSHED)}

    def test_pushed_branch_is_clean(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _touch(repo, "work")
        assert _judge(repo).findings == ()

    def test_coordinator_owns_subagent_unpushed(self, repo: Path) -> None:
        _branch(repo, "work")
        _touch(repo, "work", AGENT)
        judgement = _judge(repo)
        assert _checks(judgement) == {("work", StopCheck.UNPUSHED)}
        assert not judgement.findings[0].advisory

    @pytest.mark.parametrize(
        ("mode", "expect"), [("block", False), ("advise", True), ("off", None)]
    )
    def test_subagent_unpushed_follows_config(
        self, repo: Path, mode: str, expect: bool | None
    ) -> None:
        _branch(repo, "work")
        _touch(repo, "work", AGENT)
        config = BranchesConfig.model_validate({"stop_guard": {"unpushed_subagent": mode}})
        judgement = _judge(repo, agent=AGENT, config=config)
        if expect is None:
            assert judgement.findings == ()
        else:
            assert judgement.findings[0].advisory is expect

    def test_branch_merged_locally_into_default_is_handed_over(self, repo: Path) -> None:
        _branch(repo, "work")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _touch(repo, "work", AGENT)
        # Merged but present: the merged check fires, the unpushed one does not.
        assert _checks(_judge(repo)) == {("work", StopCheck.MERGED)}


def _park(repo: Path, name: str) -> None:
    """Park ``name`` locally (trailer commit, no push): the park of an unpushable branch."""
    park_branch(repo, name, reason="push refused: no write access", remote="origin", push=False)


def _commit_on(repo: Path, name: str) -> None:
    """Move ``name`` one commit past its tip, as later work on a parked branch does."""
    _git(repo, "update-ref", f"refs/heads/{name}", tmp_commit(repo, name))


class TestParkFollowsBranch:
    """Plan 00640: a park keeps covering later commits on top of the parked tip."""

    def test_parked_tip_is_handed_over(self, repo: Path) -> None:
        _branch(repo, "work")
        _park(repo, "work")
        _touch(repo, "work")
        assert _judge(repo).findings == ()

    def test_commit_after_park_is_still_handed_over(self, repo: Path) -> None:
        _branch(repo, "work")
        _park(repo, "work")
        _commit_on(repo, "work")
        _touch(repo, "work")
        assert _judge(repo).findings == ()

    def test_unparked_branch_is_still_denied(self, repo: Path) -> None:
        _branch(repo, "work")
        _commit_on(repo, "work")
        _touch(repo, "work")
        assert _checks(_judge(repo)) == {("work", StopCheck.UNPUSHED)}

    def test_tip_not_descending_from_the_parked_tip_is_judged(self, repo: Path) -> None:
        _branch(repo, "work")
        _park(repo, "work")
        # Rewritten history: a sibling commit off main replaces the parked line.
        rewritten = _git(
            repo,
            "commit-tree",
            content_tree(repo, _git(repo, "rev-parse", "main^{tree}").strip()),
            "-p",
            "main",
            "-m",
            "rewritten",
        ).strip()
        _git(repo, "update-ref", "refs/heads/work", rewritten)
        _touch(repo, "work")
        assert _checks(_judge(repo)) == {("work", StopCheck.UNPUSHED)}

    def test_park_past_its_max_age_no_longer_covers(self, repo: Path) -> None:
        _branch(repo, "work")
        _park(repo, "work")
        _commit_on(repo, "work")
        _git(repo, "config", "branch.work.hooksDaemonParkedAt", "1000000000")
        _touch(repo, "work")
        assert _checks(_judge(repo)) == {("work", StopCheck.UNPUSHED)}


class TestExpiredPark:
    """Plan 00637 D9: an expired park holds the owner's stop and is only named to others."""

    @staticmethod
    def _expired(repo: Path) -> None:
        _branch(repo, "work")
        _park(repo, "work")
        history = park_history_for(repo, "work")
        assert history is not None
        _git(repo, "config", f"hooksdaemon.park-{history.first_tip}.firstat", "1000000000")

    def test_the_session_that_touched_it_is_blocked(self, repo: Path) -> None:
        self._expired(repo)
        _touch(repo, "work")
        found = [f for f in _judge(repo).findings if f.check == StopCheck.EXPIRED_PARK]
        assert [(f.branch, f.advisory) for f in found] == [("work", False)]

    def test_both_routes_are_named(self, repo: Path) -> None:
        self._expired(repo)
        _touch(repo, "work")
        (finding,) = [f for f in _judge(repo).findings if f.check == StopCheck.EXPIRED_PARK]
        assert any("branch-reject" in command for command in finding.commands)
        assert any("resume" in command for command in finding.commands)
        assert "complete" in finding.note

    def test_another_session_is_told_but_not_blocked(self, repo: Path) -> None:
        self._expired(repo)
        found = [f for f in _judge(repo).findings if f.check == StopCheck.EXPIRED_PARK]
        assert [(f.branch, f.advisory) for f in found] == [("work", True)]

    def test_an_unexpired_park_raises_nothing(self, repo: Path) -> None:
        _branch(repo, "work")
        _park(repo, "work")
        _touch(repo, "work")
        assert _judge(repo).findings == ()


class TestMerged:
    def test_branch_only_fast_forwarded_is_not_merged_work(
        self, repo: Path, tmp_path: Path
    ) -> None:
        # A sub-agent's first step is often `git merge --ff-only main`: the
        # branch moves, but only onto commits main already has.
        _branch(repo, "fresh", push=True, commit=False)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "fresh")
        commit_content(repo, "main moves on")
        _git(wt, "merge", "-q", "--ff-only", "main")
        _touch(repo, "fresh")
        assert ("fresh", StopCheck.MERGED) not in _checks(_judge(repo))

    def test_branch_that_never_moved_is_not_merged_work(self, repo: Path, tmp_path: Path) -> None:
        # A worktree branch made for a sub-agent that has not committed yet sits
        # at the default tip, so ancestry calls it merged; nothing was merged.
        _branch(repo, "fresh", push=True, commit=False)
        _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "fresh")
        _touch(repo, "fresh")
        assert ("fresh", StopCheck.MERGED) not in _checks(_judge(repo))

    def test_merged_not_deleted_blocks_with_commands(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work")
        judgement = _judge(repo)
        assert _checks(judgement) == {("work", StopCheck.MERGED)}
        commands = " ".join(judgement.findings[0].commands)
        assert daemon_cli_command_for_docs("delete-branch", "work") in commands
        assert "git branch -d" not in commands
        assert daemon_cli_command_for_docs("delete-branch", "--remote-only", "work") in commands
        assert "git push" not in commands

    def test_merged_branch_checked_out_in_the_main_worktree_is_not_a_finding(
        self, repo: Path
    ) -> None:
        # Issue 379: the main checkout cannot be removed and its checked-out branch cannot
        # be deleted, so no remedy exists; the stop must not name one.
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", "work")
        _touch(repo, "work")
        judgement = _judge(repo)
        assert ("work", StopCheck.MERGED) not in _checks(judgement)
        assert all(str(repo) not in " ".join(f.commands) for f in judgement.findings)

    def test_subagent_stop_with_main_checkout_on_a_merged_branch_is_not_held(
        self, repo: Path
    ) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", "work")
        _touch(repo, "work", AGENT)
        assert _judge(repo, agent=AGENT).findings == ()

    def test_main_checkout_branch_is_not_held_when_the_guard_runs_from_a_linked_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", "work")
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", "--detach", str(wt))
        _touch(repo, "work", AGENT)
        assert _judge(wt, agent=AGENT).findings == ()

    def test_unknown_main_worktree_never_names_a_removal_of_the_checkout(self, repo: Path) -> None:
        # With the git budget spent the main worktree cannot be read; the judgement is
        # incomplete and no removal command could name the main checkout.
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", "work")
        _touch(repo, "work", AGENT)
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        judgement = judge_stop(repo, inventory, cfg, session_id=SESSION, agent_id=AGENT, budget=0.0)
        assert all(str(repo) not in " ".join(f.commands) for f in judgement.findings)
        assert judgement.incomplete

    def test_unreadable_worktree_list_reports_merged_as_advisory_without_a_removal(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Only `git worktree list` fails; the budget is intact, so every other check runs.
        # A genuinely abandoned merged branch is still reported, but never as a block and
        # never with a worktree removal that could name the main checkout.
        _branch(repo, "work", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "work")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work", AGENT)
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        real_run_git = run_git

        def failing_worktree_list(cwd: Path, *args: str, **kwargs: Any) -> Any:
            if args[:2] == ("worktree", "list"):
                return SimpleNamespace(returncode=128, stdout="", stderr="boom")
            return real_run_git(cwd, *args, **kwargs)

        monkeypatch.setattr(stop_guard_module, "run_git", failing_worktree_list)
        judgement = judge_stop(repo, inventory, cfg, session_id=SESSION, agent_id=AGENT)
        merged = [f for f in judgement.findings if f.check == StopCheck.MERGED]
        assert len(merged) == 1
        assert merged[0].advisory
        assert "worktree remove" not in " ".join(merged[0].commands)
        assert "main worktree could not be read" in merged[0].note
        assert judgement.incomplete

    def test_kept_main_checkout_branch_is_not_held(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", "work")
        _touch(repo, "work", AGENT)
        keep_branch(
            repo,
            [_git(repo, "rev-parse", "work").strip()],
            branch="work",
            reason="host shared checkout is on it",
            remote="origin",
            user="t",
            now=time.time(),
        )
        assert _judge(repo, agent=AGENT).findings == ()

    def test_merged_branch_in_a_linked_worktree_still_names_the_removal(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _branch(repo, "work", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "work")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work")
        findings = _judge(repo).findings
        assert any("git worktree remove" in " ".join(f.commands) for f in findings)

    def test_a_kept_merged_branch_is_not_a_finding(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work")
        keep_branch(
            repo,
            [_git(repo, "rev-parse", "work").strip()],
            branch="work",
            reason="kept for the test",
            remote="origin",
            user="t",
            now=time.time(),
        )
        assert ("work", StopCheck.MERGED) not in _checks(_judge(repo))

    def test_a_lapsed_keep_is_still_a_finding_even_with_the_merged_pool_off(
        self, repo: Path
    ) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work")
        keep_branch(
            repo,
            [_git(repo, "rev-parse", "work").strip()],
            branch="work",
            reason="kept long ago",
            remote="origin",
            user="t",
            now=time.time() - 100000 * 86400,
        )
        config = BranchesConfig.model_validate({"merged": {"mode": "off"}})
        assert ("work", StopCheck.MERGED) in _checks(_judge(repo, config=config))

    def test_dirty_merged_branch_in_the_main_worktree_is_still_reported(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", "work")
        (repo / "new.txt").write_text("x")
        _touch(repo, "work")
        assert _checks(_judge(repo)) == {("work", StopCheck.DIRTY)}

    def test_unpushed_branch_in_the_main_worktree_is_still_reported(self, repo: Path) -> None:
        _branch(repo, "work")
        _git(repo, "switch", "-q", "work")
        _touch(repo, "work")
        assert ("work", StopCheck.UNPUSHED) in _checks(_judge(repo))

    def test_merged_branch_in_the_linked_worktree_the_guard_runs_from_is_still_reported(
        self, repo: Path, tmp_path: Path
    ) -> None:
        # Run from a linked worktree: it is not the main worktree, so its finding stands.
        _branch(repo, "work", push=True)
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(wt), "work")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work")
        assert ("work", StopCheck.MERGED) in _checks(_judge(wt))

    def test_handoff_waives_merged_only(self, repo: Path) -> None:
        _branch(repo, "work", push=True)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
        _git(repo, "push", "-q", "origin", "main")
        _touch(repo, "work", AGENT)
        assert _judge(repo, agent=AGENT, handoff=True).findings == ()

    def test_handoff_keeps_unpushed_and_reports_tips(self, repo: Path) -> None:
        _branch(repo, "work")
        _touch(repo, "work", AGENT)
        judgement = _judge(repo, agent=AGENT, handoff=True, config=_advise())
        assert _checks(judgement) == {("work", StopCheck.UNPUSHED)}
        assert judgement.tips == {"work": _git(repo, "rev-parse", "work").strip()}


def _advise() -> BranchesConfig:
    return BranchesConfig.model_validate({"stop_guard": {"unpushed_subagent": "advise"}})


class TestExclusions:
    def test_default_branch_excluded(self, repo: Path) -> None:
        commit_content(repo, "ahead")
        _touch(repo, "main")
        assert _judge(repo).findings == ()

    def test_default_branch_included_on_request(self, repo: Path) -> None:
        commit_content(repo, "ahead")
        _touch(repo, "main")
        config = BranchesConfig.model_validate({"stop_guard": {"include_default": True}})
        assert _checks(_judge(repo, config=config)) == {("main", StopCheck.UNPUSHED)}

    def test_untouched_branch_never_judged(self, repo: Path) -> None:
        _branch(repo, "work")
        assert _judge(repo).findings == ()


class TestBudget:
    def test_exhausted_budget_is_incomplete_not_a_finding(self, repo: Path) -> None:
        _branch(repo, "work")
        _touch(repo, "work")
        judgement = _judge(repo, budget=0.0)
        assert judgement.incomplete
        assert judgement.findings == ()

    def test_budget_fits_inside_the_chain_deadline(self) -> None:
        assert Timeout.GIT_STOP_GUARD_BUDGET < Timeout.CHAIN_DEADLINE_DEFAULT


def _kept_for_completion(
    repo: Path, name: str, *, age_days: float, remote: str = "", tip: str | None = None
) -> None:
    """A vote-3 ``complete`` on ``name``'s tip, recorded ``age_days`` ago."""
    tip = tip or _git(repo, "rev-parse", f"refs/heads/{name}").strip()
    store = RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)
    store.write_completion(
        CompletionKeep(
            verdict_id=new_id(),
            branch=name,
            tip=tip,
            commits=(tip,),
            remote=remote,
            recorded_at=time.time() - age_days * 86_400.0,
        )
    )


class TestOverdueKeep:
    """An overdue completion record blocks the owning or touching session only (D7)."""

    _DAYS = BranchesConfig().effective_pool_max_age("merged")

    def test_an_overdue_keep_blocks_the_session_that_touched_it(self, repo: Path) -> None:
        _branch(repo, "kept", push=True)
        _touch(repo, "kept")
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1)
        judgement = _judge(repo)
        (finding,) = [f for f in judgement.findings if f.check == StopCheck.OVERDUE_KEEP]
        assert finding.branch == "kept"
        assert not finding.advisory
        assert any("branch-reject request" in command for command in finding.commands)
        assert not any("delete" in command for command in finding.commands)

    def test_a_coordinator_is_blocked_on_its_sub_agent_s_overdue_keep(self, repo: Path) -> None:
        _branch(repo, "kept", push=True)
        _touch(repo, "kept", AGENT)
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1)
        assert ("kept", StopCheck.OVERDUE_KEEP) in _checks(_judge(repo))

    def test_another_session_is_not_blocked(self, repo: Path) -> None:
        _branch(repo, "kept", push=True)
        _git(repo, "config", "--add", f"branch.kept.{TOUCHED_KEY}", "other-session:")
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1)
        assert ("kept", StopCheck.OVERDUE_KEEP) not in _checks(_judge(repo))

    def test_a_live_keep_does_not_block(self, repo: Path) -> None:
        _branch(repo, "kept", push=True)
        _touch(repo, "kept")
        _kept_for_completion(repo, "kept", age_days=1)
        assert ("kept", StopCheck.OVERDUE_KEEP) not in _checks(_judge(repo))

    @pytest.mark.parametrize("merged", [True, False])
    def test_a_reused_name_is_not_held_by_the_old_record(self, repo: Path, merged: bool) -> None:
        _branch(repo, "kept", push=True)
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1)
        if merged:
            _git(repo, "merge", "-q", "--no-ff", "--no-edit", "kept")
            _git(repo, "push", "-q", "origin", "main")
        _git(repo, "branch", "-q", "-D", "kept")
        _git(repo, "push", "-q", "origin", "--delete", "kept")
        tree = content_tree(repo, _git(repo, "rev-parse", "main^{tree}").strip())
        new = _git(repo, "commit-tree", tree, "-p", "main", "-m", "new work, old name").strip()
        _git(repo, "update-ref", "refs/heads/kept", new)
        _git(repo, "push", "-q", "origin", "kept")
        _touch(repo, "kept")
        assert ("kept", StopCheck.OVERDUE_KEEP) not in _checks(_judge(repo))

    def test_a_remote_only_keep_holds_the_local_branch_carrying_its_work(self, repo: Path) -> None:
        _branch(repo, "kept", push=True)
        _touch(repo, "kept")
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1, remote="origin")
        assert ("kept", StopCheck.OVERDUE_KEEP) in _checks(_judge(repo))

    def test_a_remote_only_keep_on_other_work_does_not_hold_the_local_branch(
        self, repo: Path
    ) -> None:
        _branch(repo, "kept", push=True)
        _touch(repo, "kept")
        tree = content_tree(repo, _git(repo, "rev-parse", "main^{tree}").strip())
        other = _git(repo, "commit-tree", tree, "-p", "main", "-m", "the remote's work").strip()
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1, remote="origin", tip=other)
        assert ("kept", StopCheck.OVERDUE_KEEP) not in _checks(_judge(repo))

    def test_a_removal_request_lodged_after_the_date_releases_the_stop(self, repo: Path) -> None:
        _branch(repo, "kept", push=True)
        _touch(repo, "kept")
        _kept_for_completion(repo, "kept", age_days=self._DAYS + 1)
        tip = _git(repo, "rev-parse", "refs/heads/kept").strip()
        store = RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)
        store.write_request(
            RejectRequest(
                nonce=new_id(),
                branch="kept",
                tip=tip,
                default_sha=tip,
                inventory=Inventory(commits=(tip,), paths=()),
                reviewers_required=1,
                prompt_sha256="b" * 64,
                created_at=time.time(),
                reasons="kept and never finished",
            )
        )
        assert ("kept", StopCheck.OVERDUE_KEEP) not in _checks(_judge(repo))
