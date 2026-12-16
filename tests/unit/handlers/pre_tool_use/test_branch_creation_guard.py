"""Tests for the branch_creation_guard PreToolUse handler (Plan 00558 Task 4.2)."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchDuplicatesConfig,
    BranchesConfig,
    BranchParkedConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.constants.branch_guard import (
    BRANCH_LIMIT_PRINCIPLE,
    POOL_DELETE_CONDITION,
)
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    open_work_charge,
    write_labels,
)
from claude_code_hooks_daemon.core.branch_keep import CompletionKeep
from claude_code_hooks_daemon.core.branch_reject import (
    VOTE_DECIDE,
    VOTE_DEFEND,
    DispatchRecord,
    Inventory,
    RejectRequest,
    RejectStore,
    compose_prompt,
    main_checkout,
    new_id,
    prompt_digest,
)
from claude_code_hooks_daemon.core.branch_reject_markers import (
    DECIDER_AGENT_TYPE,
    REVIEWER_AGENT_TYPE,
)
from claude_code_hooks_daemon.core.dispatch_write_capability import dispatch_may_create_branch
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_reject_dispatch_gate import (
    BranchRejectDispatchGateHandler,
)
from claude_code_hooks_daemon.install.agent_assets import (
    BRANCH_REJECT_DECIDER_AGENT_NAME,
    BRANCH_REJECT_REVIEWER_AGENT_NAME,
    deployed_agent_path,
    spec_by_name,
    spec_source_path,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _branch(repo: Path, name: str) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}").strip()
    sha = _git(repo, "commit-tree", tree, "-p", "main", "-m", name).strip()
    _git(repo, "update-ref", f"refs/heads/{name}", sha)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _branch(root, "one")
    _branch(root, "two")
    return root


@pytest.fixture
def handler(repo: Path) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=2, mode="block", creation_grace=0),
        duplicates=BranchDuplicatesConfig(mode="warn"),
    )
    guard._project_root_override = repo
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _agent(cwd: Path, **tool_input: Any) -> dict[str, Any]:
    return {"tool_name": "Agent", "tool_input": tool_input, "cwd": str(cwd)}


class TestMatches:
    def test_bash_creation_matches(self, handler: BranchCreationGuardHandler, repo: Path) -> None:
        assert handler.matches(_bash("git switch -c fresh", repo)) is True

    def test_bash_non_creation_does_not_match(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash("git switch one", repo)) is False

    def test_isolated_agent_matches(self, handler: BranchCreationGuardHandler, repo: Path) -> None:
        assert handler.matches(_agent(repo, isolation="worktree", name="x")) is True
        task = {"tool_name": "Task", "tool_input": {"isolation": "worktree"}, "cwd": str(repo)}
        assert handler.matches(task) is True

    def test_plain_agent_does_not_match(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        assert handler.matches(_agent(repo, prompt="x")) is False

    def test_other_tool_does_not_match(self, handler: BranchCreationGuardHandler) -> None:
        assert handler.matches({"tool_name": "Read", "tool_input": {}}) is False


class TestHandle:
    def test_creation_at_cap_is_denied(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith("BLOCKED [R-BRANCH-WIP-CAP]")
        assert "one" in result.reason and BRANCH_LIMIT_PRINCIPLE in result.reason

    def test_wip_cap_deny_demands_finishing_not_continuing(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "continue in one" not in result.reason
        assert "Finish (merge)" in result.reason
        assert "park" in result.reason and "proves nothing is lost" in result.reason

    def test_a_full_parked_pool_is_denied_under_its_own_rule(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        tree = _git(repo, "rev-parse", "main^{tree}").strip()
        message = "park\n\nParked-Reason: waiting\nParked-By: t\n"
        work = _git(repo, "commit-tree", tree, "-p", "main", "-m", "unmerged work").strip()
        sha = _git(repo, "commit-tree", tree, "-p", work, "-m", message).strip()
        _git(repo, "update-ref", "refs/heads/held", sha)
        other_work = _git(repo, "commit-tree", tree, "-p", "main", "-m", "other work").strip()
        other = _git(repo, "commit-tree", tree, "-p", other_work, "-m", message).strip()
        _git(repo, "update-ref", "refs/heads/held2", other)
        handler._branches = handler._branches.model_copy(
            update={
                "wip": BranchWipConfig(cap=9, mode="block"),
                "parked": BranchParkedConfig(cap=1),
            }
        )
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith("BLOCKED [R-BRANCH-PARKED-POOL]")
        assert "branch-park held --clear" in result.reason

    def test_dash_c_directory_is_judged(
        self, handler: BranchCreationGuardHandler, repo: Path, tmp_path: Path
    ) -> None:
        result = handler.handle(_bash(f"git -C {repo} switch -c fresh", tmp_path))
        assert result.decision == Decision.DENY

    def test_reset_of_existing_branch_is_allowed(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_bash("git checkout -B one main", repo))
        assert result.decision == Decision.ALLOW
        assert result.context == []

    def test_under_cap_allows(self, handler: BranchCreationGuardHandler, repo: Path) -> None:
        handler._branches = handler._branches.model_copy(
            update={"wip": BranchWipConfig(cap=5, mode="block")}
        )
        result = handler.handle(_bash("git switch -c fresh", repo))
        assert result.decision == Decision.ALLOW
        assert result.context == []

    def test_warn_mode_allows_with_context(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        handler._branches = handler._branches.model_copy(
            update={"wip": BranchWipConfig(cap=2, mode="warn")}
        )
        result = handler.handle(_bash("git switch -c fresh", repo))
        assert result.decision == Decision.ALLOW
        assert any("Open work branches" in line for line in result.context)

    def test_git_failure_allows_with_advisory(
        self, handler: BranchCreationGuardHandler, tmp_path: Path
    ) -> None:
        result = handler.handle(_bash("git switch -c fresh", tmp_path / "gone"))
        assert result.decision == Decision.ALLOW
        assert any("could not judge" in line for line in result.context)

    def test_labels_snapshot_orders_the_list(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        write_labels(
            repo / LABELS_RELATIVE_PATH,
            [{"name": "two", "group": "contained-nowhere", "action": "git push -u origin two"}],
        )
        result = handler.handle(_bash("git switch -c fresh", repo))
        assert result.reason is not None
        assert "git push -u origin two" in result.reason

    @pytest.mark.parametrize(
        "command",
        [
            "git switch -c fresh",
            "git switch -C fresh",
            "git switch --create fresh",
            "git checkout -b fresh",
            "git checkout -B fresh",
            "git branch fresh",
            "git branch fresh main",
            "git worktree add -b fresh ../wt-fresh",
            "git worktree add -B fresh ../wt-fresh",
            "git worktree add ../wt-fresh",
        ],
    )
    def test_every_bash_creation_route_is_denied_listing_the_open_branches(
        self, handler: BranchCreationGuardHandler, repo: Path, command: str
    ) -> None:
        result = handler.handle(_bash(command, repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith("BLOCKED [R-BRANCH-WIP-CAP]")
        assert "one" in result.reason and "two" in result.reason
        assert BRANCH_LIMIT_PRINCIPLE in result.reason

    @pytest.mark.parametrize("tool_name", ["Agent", "Task"])
    def test_every_isolated_dispatch_route_is_denied_listing_the_open_branches(
        self, handler: BranchCreationGuardHandler, repo: Path, tool_name: str
    ) -> None:
        hook_input = {
            "tool_name": tool_name,
            "tool_input": {"isolation": "worktree", "name": "fresh"},
            "cwd": str(repo),
        }
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "one" in result.reason and "two" in result.reason

    def test_isolated_agent_at_cap_is_denied(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_agent(repo, isolation="worktree", name="one"))
        assert result.decision == Decision.DENY

    def test_isolated_agent_duplicate_warns(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        handler._branches = handler._branches.model_copy(
            update={"wip": BranchWipConfig(cap=5, mode="block")}
        )
        result = handler.handle(_agent(repo, isolation="worktree", name="one-2"))
        assert result.decision == Decision.ALLOW
        assert any("continue there" in line for line in result.context)


class TestBranchPracticeAdvisories:
    """Recovery-copy names and nested worktrees draw an advisory, never a deny."""

    @pytest.fixture
    def roomy(self, handler: BranchCreationGuardHandler) -> BranchCreationGuardHandler:
        handler._branches = handler._branches.model_copy(
            update={"wip": BranchWipConfig(cap=50, mode="block")}
        )
        return handler

    def test_recovery_shaped_branch_is_pointed_at_merge_or_the_vote(
        self, roomy: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = roomy.handle(_bash("git switch -c rescue/plan-9", repo))
        assert result.decision == Decision.ALLOW
        assert any("branch-reject request rescue/plan-9" in line for line in result.context)
        assert not any("refs/archive" in line for line in result.context)

    def test_ordinary_branch_draws_no_archive_advice(
        self, roomy: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = roomy.handle(_bash("git switch -c fresh", repo))
        assert not any("refs/archive" in line for line in result.context)

    def test_recovery_advice_does_not_hide_the_cap_deny(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_bash("git switch -c backup/x", repo))
        assert result.decision == Decision.DENY

    def test_nested_worktree_names_the_main_checkout(
        self, roomy: BranchCreationGuardHandler, repo: Path, tmp_path: Path
    ) -> None:
        linked = tmp_path / "linked"
        _git(repo, "worktree", "add", "-q", "-b", "three", str(linked))
        result = roomy.handle(_bash("git worktree add -b four inner", linked))
        assert result.decision == Decision.ALLOW
        assert any(
            "never nested" in line and str(repo.resolve()) in line for line in result.context
        )

    def test_worktree_from_the_main_checkout_draws_no_nesting_advice(
        self, roomy: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = roomy.handle(_bash("git worktree add -b four .claude/worktrees/four", repo))
        assert not any("never nested" in line for line in result.context)

    def test_guidance_states_the_practice(self, handler: BranchCreationGuardHandler) -> None:
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "refs/archive" not in guidance and "never nested" in guidance
        assert "no backup is kept" in guidance


def test_rule_fixes_and_guidance_never_offer_an_unproven_delete(
    handler: BranchCreationGuardHandler,
) -> None:
    guidance = handler.get_claude_md()
    assert guidance is not None
    texts = [guidance]
    for rule in handler.get_rules():
        texts.extend([rule.fix, rule.why])
    joined = "\n".join(texts)
    for word in ("allow-unproven", "bundle", "valueless"):
        assert word not in joined
    by_id = {rule.rule_id: rule for rule in handler.get_rules()}
    for rule_id in ("R-BRANCH-WIP-CAP", "R-BRANCH-DORMANT", "R-BRANCH-PARKED-POOL"):
        assert POOL_DELETE_CONDITION in by_id[rule_id].fix
    assert "branch-reject request" in by_id["R-BRANCH-MERGED-POOL"].fix
    assert "your own assertion never counts" in by_id["R-BRANCH-MERGED-POOL"].fix
    assert "short, bounded" in guidance


def test_wip_cap_text_states_the_grace_dependency(handler: BranchCreationGuardHandler) -> None:
    """N649: the deny is at cap + grace, so a grace of 0 denies at the cap and the text says so."""
    by_id = {rule.rule_id: rule for rule in handler.get_rules()}
    guidance = handler.get_claude_md()
    assert guidance is not None
    for text in (by_id["R-BRANCH-WIP-CAP"].blocked, guidance):
        assert "grace of 0" in text
        assert "at the cap itself it only warns" not in text.split("PARKED")[0]


def test_rules_guidance_and_acceptance_tests(handler: BranchCreationGuardHandler) -> None:
    assert [rule.rule_id for rule in handler.get_rules()] == [
        "R-BRANCH-WIP-CAP",
        "R-BRANCH-DORMANT",
        "R-BRANCH-PARKED-POOL",
        "R-BRANCH-MERGED-POOL",
        "R-BRANCH-SINGLE-BRANCH-MODE",
    ]
    guidance = handler.get_claude_md()
    assert guidance is not None and "wip.cap" in guidance
    assert handler.get_acceptance_tests()


class TestSetupWorktreeScript:
    """Plan 00606 Task 1.3: the script runs `git worktree add` itself."""

    def test_script_invocation_matches(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash("./scripts/setup_worktree.sh worktree-fresh", repo)) is True

    def test_script_invocation_is_denied_at_the_cap(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_bash("bash scripts/setup_worktree.sh worktree-fresh", repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith("BLOCKED [R-BRANCH-WIP-CAP]")

    def test_script_invocation_is_allowed_when_creation_is_allowed(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        handler._branches = BranchesConfig(
            default="main", wip=BranchWipConfig(cap=9, mode="block", creation_grace=0)
        )
        result = handler.handle(_bash("./scripts/setup_worktree.sh worktree-fresh", repo))
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "cat scripts/setup_worktree.sh",
            'echo "./scripts/setup_worktree.sh worktree-fresh"',
        ],
    )
    def test_a_mention_does_not_match(
        self, handler: BranchCreationGuardHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, repo)) is False


def _kept(
    repo: Path,
    name: str,
    *,
    citation: str = "",
    age_days: float = 1.0,
    remote: str = "",
    tip: str | None = None,
) -> None:
    """A vote-3 ``complete`` on ``name``: its completion record (Plan 00637 D7)."""
    tip = tip or _git(repo, "rev-parse", f"refs/heads/{name}").strip()
    RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir).write_completion(
        CompletionKeep(
            verdict_id=new_id(),
            branch=name,
            tip=tip,
            commits=(tip,),
            remote=remote,
            recorded_at=time.time() - age_days * 86_400.0,
            citation=citation,
        )
    )


class TestKeptBranches:
    """A KEEP is completion work: the guard names it until it is cited, and counts it open."""

    def test_an_uncited_kept_branch_is_named(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        _kept(repo, "one")
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "one: kept, no completion work" in result.reason
        assert "branch-reject cite one" in result.reason
        kept = [line for line in result.reason.splitlines() if "kept" in line.lower()]
        assert kept and not any("human" in line for line in kept)

    def test_a_cited_live_keep_is_not_named(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        _kept(repo, "one", citation="Plan 00637 Task 4.4")
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "kept, no completion work" not in result.reason

    def test_an_overdue_keep_is_named_with_both_routes(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        days = BranchesConfig().effective_pool_max_age("merged")
        _kept(repo, "one", citation="#12", age_days=days + 1)
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "one: kept and overdue" in result.reason
        assert "branch-reject request one" in result.reason

    def test_a_parked_kept_branch_counts_in_the_open_pool(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        tree = _git(repo, "rev-parse", "main^{tree}").strip()
        message = "park\n\nParked-Reason: waiting\nParked-By: t\n"
        work = _git(repo, "commit-tree", tree, "-p", "main", "-m", "kept work").strip()
        parked = _git(repo, "commit-tree", tree, "-p", work, "-m", message).strip()
        _git(repo, "update-ref", "refs/heads/three", parked)
        config = handler._branches
        before = open_work_charge(repo, config)
        _kept(repo, "three")
        assert open_work_charge(repo, config) == before + 1

    @pytest.mark.parametrize("merged", [True, False])
    def test_a_reused_name_is_not_named_by_the_old_record(
        self, handler: BranchCreationGuardHandler, repo: Path, merged: bool
    ) -> None:
        days = BranchesConfig().effective_pool_max_age("merged")
        _kept(repo, "one", age_days=days + 1)
        if merged:
            _git(repo, "merge", "-q", "--no-ff", "--no-edit", "one")
        _git(repo, "branch", "-q", "-D", "one")
        tree = _git(repo, "rev-parse", "main^{tree}").strip()
        new = _git(repo, "commit-tree", tree, "-p", "main", "-m", "new work, old name").strip()
        _git(repo, "update-ref", "refs/heads/one", new)
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "one: kept" not in result.reason

    def test_a_reused_parked_name_is_not_counted_open_by_the_old_record(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        old = _git(repo, "rev-parse", "refs/heads/two").strip()
        _git(repo, "branch", "-q", "-D", "two")
        tree = _git(repo, "rev-parse", "main^{tree}").strip()
        message = "park\n\nParked-Reason: waiting\nParked-By: t\n"
        work = _git(repo, "commit-tree", tree, "-p", "main", "-m", "other work").strip()
        parked = _git(repo, "commit-tree", tree, "-p", work, "-m", message).strip()
        _git(repo, "update-ref", "refs/heads/two", parked)
        config = handler._branches
        before = open_work_charge(repo, config)
        _kept(repo, "two", tip=old)
        assert open_work_charge(repo, config) == before

    def test_a_remote_only_keep_reads_its_remote_copy(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        days = BranchesConfig().effective_pool_max_age("merged")
        _kept(repo, "one", citation="#12", age_days=days + 1, remote="origin")
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "one: kept and overdue" not in result.reason
        tip = _git(repo, "rev-parse", "refs/heads/one").strip()
        _git(repo, "update-ref", "refs/remotes/origin/one", tip)
        result = handler.handle(_bash("git checkout -b fresh", repo))
        assert result.reason is not None
        assert "one: kept and overdue" in result.reason


def _acceptance_kept_test(handler: BranchCreationGuardHandler) -> Any:
    return next(
        test
        for test in handler.get_acceptance_tests()
        if test.title == "an uncited kept branch is named at creation"
    )


class TestKeptAcceptanceEntry:
    """The kept-branch playbook entry is declared, never run (Plan 00637 D7).

    A kept branch must hold unmerged work, which real cleanup cannot remove under the
    ancestry-only delete rule, so no setup or cleanup exists. TestKeptBranches covers the line.
    """

    def test_entry_is_declared_unproducible_with_no_fixture(
        self, handler: BranchCreationGuardHandler
    ) -> None:
        test = _acceptance_kept_test(handler)
        assert test.harness_cannot_produce
        assert not test.setup_commands
        assert not test.cleanup_commands


class TestAuthorisedReleaseExemption:
    """Plan 00665 C3: a full pool never refuses an authorised release.

    ``release/*`` is a protected name by default, and a protected name is never
    counted as open work, so the pool never judges it at all. These tests drop it
    from ``protected_names`` so the on-disk release state is what decides.
    """

    @pytest.fixture(autouse=True)
    def _release_is_judged_as_work(self, handler: BranchCreationGuardHandler) -> None:
        handler._branches = handler._branches.model_copy(update={"protected_names": ["main"]})

    def test_release_branch_is_judged_even_while_it_is_a_protected_name(self, repo: Path) -> None:
        guard = BranchCreationGuardHandler()
        guard._branches = BranchesConfig(
            default="main", wip=BranchWipConfig(cap=2, mode="block", creation_grace=0)
        )
        guard._project_root_override = repo
        assert guard.handle(_bash("git switch -c release/3.80.0", repo)).decision == Decision.DENY

    def test_release_branch_passes_a_full_pool_when_state_records_it(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        (repo / "untracked").mkdir()
        (repo / "untracked/release-state.json").write_text('{"version": "3.80.0"}')
        result = handler.handle(_bash("git switch -c release/3.80.0", repo))
        assert result.decision == Decision.ALLOW

    def test_release_branch_is_refused_without_on_disk_state(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        result = handler.handle(_bash("git switch -c release/3.80.0", repo))
        assert result.decision == Decision.DENY

    def test_state_for_another_version_does_not_exempt(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        (repo / "untracked").mkdir()
        (repo / "untracked/release-state.json").write_text('{"version": "3.79.0"}')
        result = handler.handle(_bash("git switch -c release/3.80.0", repo))
        assert result.decision == Decision.DENY

    def test_open_authorisation_window_exempts_only_the_release_branch(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        now = int(time.time() * 1000)
        (repo / "untracked").mkdir()
        (repo / "untracked/release-authorisation.json").write_text(
            f'{{"sent_ms": {now - 1000}, "valid_until_ms": {now + 600000}}}'
        )
        assert (
            handler.handle(_bash("git switch -c release/3.80.0", repo)).decision == Decision.ALLOW
        )
        assert handler.handle(_bash("git switch -c ordinary", repo)).decision == Decision.DENY

    def test_other_creation_in_the_same_command_is_still_judged(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        (repo / "untracked").mkdir()
        (repo / "untracked/release-state.json").write_text('{"version": "3.80.0"}')
        command = "git switch -c release/3.80.0 && git branch ordinary"
        assert handler.handle(_bash(command, repo)).decision == Decision.DENY


class TestUpgradeAndGrandfathering:
    """Plan 00665 C3: the upgrade commit and pre-existing branches pass a full pool."""

    def test_plain_commit_at_a_full_pool_is_not_matched(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        command = "git commit -m 'Upgrade hooks daemon to v3.80.0'"
        assert handler.matches(_bash(command, repo)) is False

    def test_creating_an_existing_branch_name_at_a_full_pool_is_allowed(
        self, handler: BranchCreationGuardHandler, repo: Path
    ) -> None:
        assert handler.handle(_bash("git switch -c one", repo)).decision == Decision.ALLOW


class TestMainCheckoutResolution:
    def test_state_only_in_the_main_checkout_exempts_a_linked_worktree_run(
        self,
        handler: BranchCreationGuardHandler,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        linked = tmp_path / "linked"
        _git(repo, "worktree", "add", "--detach", str(linked), "main")
        (repo / "untracked").mkdir()
        (repo / "untracked/release-state.json").write_text('{"version": "3.80.0"}')
        assert not (linked / "untracked").exists()
        handler._project_root_override = None
        monkeypatch.setattr(ProjectContext, "project_root", classmethod(lambda cls: repo))
        allowed = handler.handle(_bash("git switch -c release/3.80.0", linked))
        assert allowed.decision == Decision.ALLOW
        assert handler.handle(_bash("git switch -c ordinary", linked)).decision == Decision.DENY


class TestRemovalVoteDispatchOverTheCap:
    """The vote that clears an over-cap pool is not itself refused by the cap (#747, #712)."""

    @pytest.fixture
    def vote_repo(
        self, repo: Path, handler: BranchCreationGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> Path:
        _branch(repo, "three")  # three open branches against a cap of two
        for name in (BRANCH_REJECT_REVIEWER_AGENT_NAME, BRANCH_REJECT_DECIDER_AGENT_NAME):
            spec = spec_by_name(name)
            target = deployed_agent_path(spec, repo)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(spec_source_path(spec), target)
        untracked = repo / "untracked" / "daemon"
        untracked.mkdir(parents=True)
        monkeypatch.setattr(
            BranchRejectDispatchGateHandler, "_project_root", staticmethod(lambda: repo)
        )
        monkeypatch.setattr(
            BranchRejectDispatchGateHandler, "_untracked_dir", staticmethod(lambda: untracked)
        )
        return repo

    @staticmethod
    def _request(repo: Path, vote: int = VOTE_DEFEND) -> tuple[str, str]:
        nonce = new_id()
        prompt = compose_prompt(
            nonce=nonce,
            branch="one",
            tip="1" * 40,
            default_sha="2" * 40,
            commits=(("3" * 40, "add feature"),),
            paths=("src/feature.py",),
            keep_reasons=(),
            reasons="superseded by the merged rewrite",
        )
        RejectStore(repo / BranchesConfig().reject.state_dir).write_request(
            RejectRequest(
                nonce=nonce,
                branch="one",
                tip="1" * 40,
                default_sha="2" * 40,
                inventory=Inventory(commits=("3" * 40,), paths=("src/feature.py",)),
                reviewers_required=1,
                prompt_sha256=prompt_digest(prompt),
                created_at=1_800_000_000.0,
                vote=vote,
            )
        )
        return nonce, prompt

    @staticmethod
    def _dispatch(repo: Path, prompt: str, subagent_type: str) -> dict[str, Any]:
        return {
            "session_id": "s1",
            "tool_use_id": "toolu_1",
            "tool_name": "Agent",
            "cwd": str(repo),
            "tool_input": {
                "subagent_type": subagent_type,
                "description": "branch review",
                "prompt": prompt,
            },
        }

    def test_the_printed_prompt_with_a_live_nonce_is_allowed_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        _nonce, prompt = self._request(vote_repo)
        event = self._dispatch(vote_repo, prompt, REVIEWER_AGENT_TYPE)
        assert handler.matches(event) is False

    def test_the_check_records_nothing(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        _nonce, prompt = self._request(vote_repo)
        handler.matches(self._dispatch(vote_repo, prompt, REVIEWER_AGENT_TYPE))
        assert not (vote_repo / BranchesConfig().reject.state_dir / "dispatches").exists()

    def test_an_unknown_nonce_is_refused_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        _nonce, prompt = self._request(vote_repo)
        stale = prompt.replace(_nonce, new_id())
        event = self._dispatch(vote_repo, stale, REVIEWER_AGENT_TYPE)
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY

    def test_a_dispatched_nonce_is_refused_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        nonce, prompt = self._request(vote_repo)
        RejectStore(vote_repo / BranchesConfig().reject.state_dir).create_dispatch(
            DispatchRecord(nonce=nonce, session_id="s0", tool_use_id="t0", agent_id="")
        )
        event = self._dispatch(vote_repo, prompt, REVIEWER_AGENT_TYPE)
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY

    def test_the_prompt_under_another_type_is_refused_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        _nonce, prompt = self._request(vote_repo)
        event = self._dispatch(vote_repo, prompt, "unlisted-writer")
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY

    def test_an_ordinary_dispatch_is_refused_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        event = self._dispatch(vote_repo, "do some work", "unlisted-writer")
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY

    def test_a_decider_dispatch_with_a_live_nonce_is_allowed_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        _nonce, prompt = self._request(vote_repo, VOTE_DECIDE)
        event = self._dispatch(vote_repo, prompt, DECIDER_AGENT_TYPE)
        assert handler.matches(event) is False

    def test_the_reviewer_type_with_a_decider_prompt_is_refused_over_the_cap(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        _nonce, prompt = self._request(vote_repo, VOTE_DECIDE)
        event = self._dispatch(vote_repo, prompt, REVIEWER_AGENT_TYPE)
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY

    def test_a_disabled_dispatch_gate_gives_the_vote_no_exemption(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        """With the gate off nothing records the dispatch, so its verdict could never count."""
        config = vote_repo / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir(exist_ok=True)
        config.write_text(
            "version: '1.0'\nhandlers:\n  pre_tool_use:\n"
            "    branch_reject_dispatch_gate:\n      enabled: false\n"
        )
        _nonce, prompt = self._request(vote_repo)
        event = self._dispatch(vote_repo, prompt, REVIEWER_AGENT_TYPE)
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY

    def test_the_vote_dispatch_is_still_branch_creating_by_its_declared_bash(
        self, vote_repo: Path
    ) -> None:
        """The exemption is the guard's; what a declared Bash counts as is unchanged."""
        _nonce, prompt = self._request(vote_repo)
        event = self._dispatch(vote_repo, prompt, REVIEWER_AGENT_TYPE)
        assert dispatch_may_create_branch(event, vote_repo) is True

    def test_an_ordinary_bash_bearing_dispatch_stays_capped(
        self, handler: BranchCreationGuardHandler, vote_repo: Path
    ) -> None:
        agent = vote_repo / ".claude" / "agents" / "bash-worker.md"
        agent.write_text("---\nname: bash-worker\ntools: Read, Bash\n---\nbody\n")
        event = self._dispatch(vote_repo, "do some work", "bash-worker")
        assert handler.matches(event) is True
        assert handler.handle(event).decision == Decision.DENY
