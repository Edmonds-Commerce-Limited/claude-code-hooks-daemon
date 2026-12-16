"""Three branch pools: open work, parked, merged (Plan 00571 Phase 3, DESIGN.md sections 1-7).

Each test builds its own small repository, so the shared inventory fixture is
left alone. Commit dates are pinned against ``NOW`` so ages are exact.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    BranchDuplicatesConfig,
    BranchesConfig,
    BranchMergedConfig,
    BranchParkedConfig,
    BranchWipConfig,
    Config,
)
from claude_code_hooks_daemon.constants.branch_guard import POOL_DELETE_CONDITION
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import branch_inventory
from claude_code_hooks_daemon.core.branch_creation import (
    creation_verdict,
    read_labels,
    read_pools,
    write_labels,
)
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchState,
    Pool,
    build_inventory,
    pool_of,
)
from claude_code_hooks_daemon.core.branch_keep import keep_branch, read_branch_keeps
from claude_code_hooks_daemon.core.branch_sweep import (
    group_records,
    open_work_count,
    pool_count,
    render_report,
    report_json,
)
from tests.support.git_fixtures import age_branch_reflog

NOW = 1_800_000_000
DAY = 86_400


def _env(days_ago: float) -> dict[str, str]:
    stamp = f"@{int(NOW - days_ago * DAY)} +0000"
    return {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_DATE": stamp,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }


def _git(repo: Path, *args: str, days_ago: float = 0) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        env=_env(days_ago),
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root", days_ago=40)
    return root


def _work(repo: Path, name: str, *, days_ago: float = 0, start: str = "main") -> str:
    """A branch one tree-identical commit ahead of ``start``; returns its tip."""
    tree = _git(repo, "rev-parse", f"{start}^{{tree}}")
    sha = _git(repo, "commit-tree", tree, "-p", start, "-m", name, days_ago=days_ago)
    _git(repo, "update-ref", f"refs/heads/{name}", sha)
    return sha


def _unique(repo: Path, name: str, *, days_ago: float = 0) -> str:
    """A branch with a real file change, so it is never patch-equivalent."""
    _git(repo, "checkout", "-q", "-b", name, "main")
    (repo / f"{name.replace('/', '_')}.txt").write_text(name)
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", name, days_ago=days_ago)
    _git(repo, "checkout", "-q", "main")
    return _git(repo, "rev-parse", name)


def _park(repo: Path, name: str, *, days_ago: float = 0, reason: str = "waiting") -> str:
    _git(repo, "checkout", "-q", name)
    _git(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "Park branch",
        "-m",
        f"Parked-Reason: {reason}\nParked-By: t",
        days_ago=days_ago,
    )
    _git(repo, "checkout", "-q", "main")
    return _git(repo, "rev-parse", name)


def _merged(repo: Path, name: str) -> None:
    """A branch at main's tip: merged into the default."""
    _git(repo, "branch", name, "main")
    age_branch_reflog(repo, name)


def _remote_only(repo: Path, name: str, sha: str) -> None:
    _git(repo, "update-ref", f"refs/remotes/origin/{name}", sha)


def _config(cap: int = 10, **extra: object) -> BranchesConfig:
    return BranchesConfig.model_validate(
        {
            "default": "main",
            "wip": {"cap": cap, "mode": "block", "count_remote": True, "creation_grace": 0},
            "duplicates": {"mode": "off"},
            **extra,
        }
    )


# --- config ---------------------------------------------------------------------------


class TestPoolConfig:
    def test_bot_owned_defaults_to_dependabot(self) -> None:
        assert BranchesConfig().bot_owned == ["dependabot/*"]

    def test_a_project_exempt_list_does_not_drop_the_bot_default(self) -> None:
        config = BranchesConfig.model_validate({"exempt": ["users/*"]})
        assert config.bot_owned == ["dependabot/*"]

    @pytest.mark.parametrize("pool", ["parked", "merged"])
    def test_pool_defaults(self, pool: str) -> None:
        section = getattr(BranchesConfig(), pool)
        assert section.cap is None
        assert section.max_age_days is None
        assert section.mode == "block"

    def test_pool_models_forbid_unknown_keys(self) -> None:
        with pytest.raises(ValidationError):
            BranchParkedConfig.model_validate({"limit": 3})
        with pytest.raises(ValidationError):
            BranchMergedConfig.model_validate({"limit": 3})

    def test_pool_cap_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            BranchParkedConfig(cap=0)

    @pytest.mark.parametrize("pool", ["parked", "merged"])
    def test_unset_cap_is_the_wip_cap(self, pool: str) -> None:
        config = BranchesConfig.model_validate({"wip": {"cap": 7}})
        assert config.effective_pool_cap(Pool[pool.upper()]) == 7

    def test_unset_cap_follows_the_legacy_wip_option(self) -> None:
        config = Config.model_validate(
            {"handlers": {"session_start": {"branch_sweep": {"options": {"max_open_branches": 4}}}}}
        )
        assert config.branches.effective_pool_cap(Pool.MERGED) == 4

    def test_set_cap_wins(self) -> None:
        config = BranchesConfig.model_validate({"wip": {"cap": 7}, "parked": {"cap": 3}})
        assert config.effective_pool_cap(Pool.PARKED) == 3
        assert config.effective_pool_cap(Pool.MERGED) == 7
        assert config.effective_pool_cap(Pool.OPEN) == 7

    def test_unset_age_is_the_dormancy_block_stage(self) -> None:
        assert BranchesConfig().effective_pool_max_age(Pool.PARKED) == 30
        strict = BranchesConfig.model_validate({"dormancy": {"preset": "strict"}})
        assert strict.effective_pool_max_age(Pool.MERGED) == 7

    def test_set_age_wins(self) -> None:
        config = BranchesConfig.model_validate({"merged": {"max_age_days": 3}})
        assert config.effective_pool_max_age(Pool.MERGED) == 3
        assert config.effective_pool_max_age(Pool.PARKED) == 30


# --- inventory: bot-owned and pool membership -----------------------------------------


class TestPoolOf:
    @pytest.mark.parametrize(
        ("state", "pool"),
        [
            (BranchState.LIVE, Pool.OPEN),
            (BranchState.DORMANT, Pool.OPEN),
            (BranchState.UNCLASSIFIED, Pool.OPEN),
            (BranchState.PARKED, Pool.PARKED),
            (BranchState.MERGED_DEFAULT, Pool.MERGED),
            (BranchState.MERGED_LINE, Pool.MERGED),
            # Merged means ancestry of the live default only: these are open work.
            (BranchState.PATCH_EQUIVALENT, Pool.OPEN),
            (BranchState.CONTENT_PRESERVED, Pool.OPEN),
            # Non-ancestor work carried only by a park marker still counts toward the cap.
            (BranchState.PARK_CARRIED, Pool.OPEN),
            (BranchState.EXEMPT, None),
            (BranchState.DEFAULT, None),
            (BranchState.PROTECTED, None),
            (BranchState.INTEGRATION_LINE, None),
            (BranchState.BOT_OWNED, None),
        ],
    )
    def test_each_state_has_one_pool(self, state: BranchState, pool: Pool | None) -> None:
        assert pool_of(state) == pool


class TestBotOwned:
    def test_dependabot_branch_is_bot_owned_and_in_no_pool(self, repo: Path) -> None:
        sha = _unique(repo, "scratch")
        _git(repo, "branch", "-D", "scratch")
        _remote_only(repo, "dependabot/pip/foo-1.2", sha)
        inventory = build_inventory(repo, _config(), now=NOW)
        record = inventory.records["dependabot/pip/foo-1.2"]
        assert record.state == BranchState.BOT_OWNED
        assert pool_count(inventory, Pool.OPEN) == 0

    def test_bot_owned_is_listed_in_its_own_group_without_all(self, repo: Path) -> None:
        sha = _unique(repo, "scratch")
        _git(repo, "branch", "-D", "scratch")
        _remote_only(repo, "dependabot/npm/bar", sha)
        inventory = build_inventory(repo, _config(), now=NOW)
        assert [r.name for r in group_records(inventory).bot_owned] == ["dependabot/npm/bar"]
        text = "\n".join(render_report(inventory, _config(), cap=10))
        assert "Bot-owned" in text and "dependabot/npm/bar" in text

    def test_bot_branches_do_not_count_toward_the_creation_cap(self, repo: Path) -> None:
        _unique(repo, "one")
        for index in range(3):
            sha = _work(repo, f"tmp{index}")
            _git(repo, "branch", "-D", f"tmp{index}")
            _remote_only(repo, f"dependabot/pip/p{index}", sha)
        assert creation_verdict(repo, _config(cap=2), "fresh").decision == "allow"

    def test_a_custom_bot_glob_is_honoured(self, repo: Path) -> None:
        sha = _unique(repo, "scratch")
        _git(repo, "branch", "-D", "scratch")
        _remote_only(repo, "renovate/foo", sha)
        config = _config(bot_owned=["dependabot/*", "renovate/*"])
        assert build_inventory(repo, config, now=NOW).records["renovate/foo"].state == (
            BranchState.BOT_OWNED
        )


# --- the pool split ---------------------------------------------------------------------


class TestPoolSplit:
    def test_parked_branches_leave_the_wip_count(self, repo: Path) -> None:
        _unique(repo, "one")
        _unique(repo, "two")
        _park(repo, "two")
        inventory = build_inventory(repo, _config(), now=NOW)
        assert open_work_count(inventory) == 1
        assert pool_count(inventory, Pool.PARKED) == 1
        assert creation_verdict(repo, _config(cap=2), "fresh", now=NOW).decision == "allow"

    def test_merged_branches_leave_the_wip_count(self, repo: Path) -> None:
        _unique(repo, "one")
        _merged(repo, "done")
        inventory = build_inventory(repo, _config(), now=NOW)
        assert open_work_count(inventory) == 1
        assert pool_count(inventory, Pool.MERGED) == 1
        assert creation_verdict(repo, _config(cap=2), "fresh", now=NOW).decision == "allow"

    def test_a_cherry_picked_branch_stays_in_the_open_count(self, repo: Path) -> None:
        """Merged is ancestry only: the same patch on main does not leave the open pool."""
        _unique(repo, "one")
        _unique(repo, "picked")
        _git(repo, "cherry-pick", "--no-commit", "picked")
        _git(repo, "commit", "-q", "-m", "same patch, another commit")
        inventory = build_inventory(repo, _config(), now=NOW)
        assert inventory.records["picked"].state == BranchState.PATCH_EQUIVALENT
        assert open_work_count(inventory) == 2
        assert pool_count(inventory, Pool.OPEN) == 2
        assert pool_count(inventory, Pool.MERGED) == 0

    def test_a_remote_merged_copy_leaves_the_wip_count(self, repo: Path) -> None:
        _unique(repo, "one")
        _remote_only(repo, "main", _git(repo, "rev-parse", "main"))
        _remote_only(repo, "done", _git(repo, "rev-parse", "main"))
        assert creation_verdict(repo, _config(cap=2), "fresh", now=NOW).decision == "allow"

    def test_a_patch_equivalent_label_still_counts_as_open_work(self, repo: Path) -> None:
        _unique(repo, "one")
        tip = _unique(repo, "cherry")
        labels = {
            "cherry": {
                "group": "patch-equivalent",
                "action": None,
                "stage": None,
                "local_tip": tip,
            }
        }
        verdict = creation_verdict(repo, _config(cap=2), "fresh", labels=labels, now=NOW)
        assert verdict.decision == "deny"

    def test_the_wip_deny_lists_open_work_only(self, repo: Path) -> None:
        _unique(repo, "one")
        _unique(repo, "two")
        _merged(repo, "done")
        _unique(repo, "held")
        _park(repo, "held")
        verdict = creation_verdict(repo, _config(cap=2), "fresh", now=NOW)
        assert verdict.decision == "deny"
        listed = "\n".join(line for line in verdict.lines if line.startswith("  - "))
        assert "one" in listed and "two" in listed
        assert "done" not in listed and "held" not in listed

    def test_open_work_beats_parked_within_one_group(self, repo: Path) -> None:
        """A local parked copy and a remote unparked copy of one name: open work wins."""
        before = _unique(repo, "one")
        _park(repo, "one")
        _remote_only(repo, "one", before)
        _unique(repo, "two")
        assert creation_verdict(repo, _config(cap=2), "fresh", now=NOW).decision == "deny"

    def test_report_footer_names_each_pool_key(self, repo: Path) -> None:
        _unique(repo, "one")
        _merged(repo, "done")
        inventory = build_inventory(repo, _config(), now=NOW)
        text = "\n".join(render_report(inventory, _config(), cap=10))
        assert "Open work: 1 of 10 (branches.wip.cap)" in text
        assert "Parked: 0 of 10 (branches.parked.cap)" in text
        assert "Merged, not deleted: 1 of 10 (branches.merged.cap)" in text

    def test_json_carries_pool_per_record_and_pool_counts(self, repo: Path) -> None:
        _unique(repo, "one")
        _merged(repo, "done")
        sha = _work(repo, "tmp")
        _git(repo, "branch", "-D", "tmp")
        _remote_only(repo, "dependabot/x", sha)
        inventory = build_inventory(repo, _config(), now=NOW)
        document = report_json(inventory, cap=10, config=_config())
        pools = {record["name"]: record["pool"] for record in document["branches"]}
        assert pools == {"done": "merged", "one": "open", "main": None, "dependabot/x": None}
        assert document["pools"]["open"] == {"count": 1, "cap": 10}
        assert document["pools"]["merged"] == {"count": 1, "cap": 10}
        assert document["pools"]["parked"] == {"count": 0, "cap": 10}


# --- the parked pool ----------------------------------------------------------------------


def _parked_repo(repo: Path, count: int, *, days_ago: float = 1) -> None:
    for index in range(count):
        _unique(repo, f"held{index}")
        _park(repo, f"held{index}", days_ago=days_ago)


class TestParkedPool:
    def test_parked_pool_under_cap_and_fresh_allows(self, repo: Path) -> None:
        _parked_repo(repo, 2)
        config = _config(parked={"cap": 3})
        assert creation_verdict(repo, config, "fresh", now=NOW).decision == "allow"

    def test_parked_pool_exactly_at_cap_allows_with_a_warning(self, repo: Path) -> None:
        """Issue 387: a cap is the number allowed, so a pool AT it still lets work start."""
        _parked_repo(repo, 2)
        verdict = creation_verdict(repo, _config(parked={"cap": 2}), "fresh", now=NOW)
        assert verdict.decision == "warn"
        assert verdict.rule_id is None
        text = "\n".join(verdict.lines)
        assert "Parked branches: 2 (cap 2" in text and "are at the cap" in text
        assert "before starting another" not in text

    def test_parked_pool_over_cap_denies_with_its_own_rule(self, repo: Path) -> None:
        _parked_repo(repo, 3)
        verdict = creation_verdict(repo, _config(parked={"cap": 2}), "fresh", now=NOW)
        assert verdict.decision == "deny"
        assert verdict.rule_id == RuleID.BRANCH_PARKED_POOL
        text = "\n".join(verdict.lines)
        assert "Parked branches: 3 (cap 2" in text and "are over the cap" in text
        assert "are at the cap" not in text
        assert "branches.parked.cap" in text
        assert "held0" in text and "held1" in text
        assert "branch-park held0 --clear" in text
        assert "delete-branch" in text
        assert POOL_DELETE_CONDITION in text

    def test_unset_parked_cap_follows_the_wip_cap(self, repo: Path) -> None:
        _parked_repo(repo, 3)
        assert creation_verdict(repo, _config(cap=2), "fresh", now=NOW).decision == "deny"
        assert creation_verdict(repo, _config(cap=3), "fresh", now=NOW).decision == "warn"

    def test_a_stale_park_still_denies_when_the_pool_is_only_at_cap(self, repo: Path) -> None:
        _parked_repo(repo, 2, days_ago=40)
        verdict = creation_verdict(repo, _config(parked={"cap": 2}), "fresh", now=NOW)
        assert verdict.decision == "deny"
        assert verdict.rule_id == RuleID.BRANCH_PARKED_POOL

    def test_a_stale_parked_branch_denies_under_the_cap(self, repo: Path) -> None:
        _parked_repo(repo, 1, days_ago=31)
        verdict = creation_verdict(repo, _config(), "fresh", now=NOW)
        assert verdict.decision == "deny"
        assert verdict.rule_id == RuleID.BRANCH_PARKED_POOL
        text = "\n".join(verdict.lines)
        assert "stale" in text.lower() and "31d" in text
        assert "branches.parked.max_age_days" in text
        assert "new reason" in text

    def test_max_age_days_override_sets_staleness(self, repo: Path) -> None:
        _parked_repo(repo, 1, days_ago=5)
        assert creation_verdict(repo, _config(), "fresh", now=NOW).decision == "allow"
        config = _config(parked={"max_age_days": 5})
        assert creation_verdict(repo, config, "fresh", now=NOW).decision == "deny"

    def test_warn_mode_warns_and_off_mode_ignores(self, repo: Path) -> None:
        _parked_repo(repo, 2, days_ago=40)
        warn = creation_verdict(repo, _config(parked={"cap": 2, "mode": "warn"}), "f", now=NOW)
        assert warn.decision == "warn" and warn.rule_id is None
        assert warn.lines
        off = creation_verdict(repo, _config(parked={"cap": 2, "mode": "off"}), "f", now=NOW)
        assert off.decision == "allow" and off.lines == ()

    def test_wip_cap_still_wins_the_rule_id(self, repo: Path) -> None:
        _parked_repo(repo, 2, days_ago=40)
        _unique(repo, "open1")
        verdict = creation_verdict(repo, _config(cap=1), "fresh", now=NOW)
        assert verdict.rule_id == RuleID.BRANCH_WIP_CAP
        assert "Parked branches" in "\n".join(verdict.lines)

    def test_a_non_work_new_name_is_allowed_before_any_pool_is_judged(self, repo: Path) -> None:
        _parked_repo(repo, 2, days_ago=40)
        verdict = creation_verdict(repo, _config(parked={"cap": 1}), "main", now=NOW)
        assert verdict.decision == "allow"

    def test_inventory_marks_a_stale_parked_branch(self, repo: Path) -> None:
        _unique(repo, "old")
        _park(repo, "old", days_ago=30)
        _unique(repo, "new")
        _park(repo, "new", days_ago=1)
        records = build_inventory(repo, _config(), now=NOW).records
        assert records["old"].stale is True
        assert records["new"].stale is False

    def test_inventory_stale_respects_off_mode(self, repo: Path) -> None:
        _unique(repo, "old")
        _park(repo, "old", days_ago=31)
        config = _config(parked={"mode": "off"})
        assert build_inventory(repo, config, now=NOW).records["old"].stale is False

    def test_inventory_counts_consecutive_reparks(self, repo: Path) -> None:
        _unique(repo, "held")
        _park(repo, "held", reason="one")
        _park(repo, "held", reason="two")
        _park(repo, "held", reason="three")
        records = build_inventory(repo, _config(), now=NOW).records
        assert records["held"].park_count == 3

    def test_sweep_report_flags_stale_and_reparks(self, repo: Path) -> None:
        _unique(repo, "held")
        _park(repo, "held", days_ago=30, reason="one")
        inventory = build_inventory(repo, _config(), now=NOW)
        text = "\n".join(render_report(inventory, _config(), cap=10))
        assert "STALE (past branches.parked.max_age_days 30)" in text
        _park(repo, "held", days_ago=30, reason="two")
        inventory = build_inventory(repo, _config(), now=NOW)
        text = "\n".join(render_report(inventory, _config(), cap=10))
        assert "re-parked 2 times" in text

    def test_json_carries_stale_and_park_count(self, repo: Path) -> None:
        _unique(repo, "held")
        _park(repo, "held", days_ago=30)
        document = report_json(build_inventory(repo, _config(), now=NOW), cap=10, config=_config())
        record = next(r for r in document["branches"] if r["name"] == "held")
        assert record["stale"] is True and record["park_count"] == 1

    def test_labels_snapshot_round_trips_stale(self, tmp_path: Path) -> None:
        path = tmp_path / "labels.json"
        write_labels(path, [{"name": "a", "group": "parked", "stale": True}])
        assert read_labels(path)["a"]["stale"] == "true"


# --- the merged pool ----------------------------------------------------------------------


def _merged_distinct(repo: Path, name: str) -> str:
    """A branch at a fresh main tip, so each merged branch is its own piece of work."""
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"main {name}", days_ago=1)
    _git(repo, "branch", name, "main")
    age_branch_reflog(repo, name)
    return _git(repo, "rev-parse", name)


def _keep(repo: Path, tip: str, branch: str, *, days_ago: float, reason: str = "audit") -> None:
    keep_branch(
        repo,
        [tip],
        branch=branch,
        reason=reason,
        remote="origin",
        user="t",
        now=NOW - days_ago * DAY,
    )


class TestMergedPool:
    def test_unkept_merged_is_stale(self, repo: Path) -> None:
        _merged_distinct(repo, "done")
        record = build_inventory(repo, _config(), now=NOW).records["done"]
        assert record.stale is True and record.kept_reason is None

    def test_kept_merged_inside_its_age_is_not_stale(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "done"), "done", days_ago=2)
        record = build_inventory(repo, _config(), now=NOW).records["done"]
        assert record.stale is False
        assert record.kept_reason == "audit" and record.kept_by == "t"
        assert record.kept_at == NOW - 2 * DAY

    def test_a_keep_covers_only_its_branch_not_one_at_the_same_tip(self, repo: Path) -> None:
        tip = _merged_distinct(repo, "kept")
        _git(repo, "branch", "twin", "kept")
        age_branch_reflog(repo, "twin")
        _keep(repo, tip, "kept", days_ago=2)
        records = build_inventory(repo, _config(), now=NOW).records
        assert records["kept"].kept_reason == "audit" and records["kept"].stale is False
        assert records["twin"].kept_reason is None and records["twin"].stale is True

    def test_a_kept_branch_stays_a_member_of_the_pool_but_leaves_its_count(
        self, repo: Path
    ) -> None:
        """The guard's membership equals the sweep's; only the count drops the standing keep.

        ``read_pools`` reads the real clock, so the keep is stamped against it too: a stamp
        made against the fixed NOW would sit far enough ahead to lapse as a wrong clock.
        """
        real_now = time.time()
        keep_branch(
            repo,
            [_merged_distinct(repo, "kept")],
            branch="kept",
            reason="audit",
            remote="origin",
            user="t",
            now=real_now - 2 * DAY,
        )
        _merged_distinct(repo, "plain")
        config = _config()
        inventory = build_inventory(repo, config, now=real_now)
        sweep_members = {
            name for name, r in inventory.records.items() if pool_of(r.state) == Pool.MERGED
        }
        reading = read_pools(repo, config)
        guard_members = {name for work in reading.groups[Pool.MERGED] for name in work.names}
        assert guard_members == sweep_members == {"kept", "plain"}
        assert reading.counts[Pool.MERGED] == 1
        assert reading.counts[Pool.MERGED] == pool_count(inventory, Pool.MERGED)

    def test_a_lapsed_keep_is_stale_again(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "done"), "done", days_ago=31)
        record = build_inventory(repo, _config(), now=NOW).records["done"]
        assert record.stale is True and record.kept_reason == "audit"

    def test_a_keep_stamped_slightly_in_the_future_has_age_zero_and_is_not_stale(
        self, repo: Path
    ) -> None:
        _keep(repo, _merged_distinct(repo, "done"), "done", days_ago=-0.5)
        record = build_inventory(repo, _config(), now=NOW).records["done"]
        assert record.stale is False and record.kept_reason == "audit"

    def test_merged_max_age_override(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "done"), "done", days_ago=6)
        config = _config(merged={"max_age_days": 5})
        assert build_inventory(repo, config, now=NOW).records["done"].stale is True

    def test_worktree_held_merged_is_not_stale(self, repo: Path, tmp_path: Path) -> None:
        _merged_distinct(repo, "held")
        _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "held")
        assert build_inventory(repo, _config(), now=NOW).records["held"].stale is False

    def test_off_mode_never_stale(self, repo: Path) -> None:
        _merged_distinct(repo, "done")
        config = _config(merged={"mode": "off"})
        assert build_inventory(repo, config, now=NOW).records["done"].stale is False

    def test_merged_exactly_at_cap_allows_with_a_warning(self, repo: Path) -> None:
        for name in ("a", "b"):
            _merged_distinct(repo, name)
        verdict = creation_verdict(repo, _config(merged={"cap": 2}), "fresh", now=NOW)
        assert verdict.decision == "warn"
        assert verdict.rule_id is None
        assert "are at the cap" in "\n".join(verdict.lines)

    def test_merged_over_cap_heading_says_over(self, repo: Path) -> None:
        for name in ("a", "b", "c"):
            _merged_distinct(repo, name)
        verdict = creation_verdict(repo, _config(merged={"cap": 2}), "fresh", now=NOW)
        assert "are over the cap" in "\n".join(verdict.lines)

    def test_a_stale_merged_branch_is_named_when_the_pool_is_only_at_cap(self, repo: Path) -> None:
        """Under the open cap it warns rather than refuses (Plan 00656 R3)."""
        tip = _merged_distinct(repo, "a")
        labels = {
            "a": {
                "group": "merged",
                "action": None,
                "stage": None,
                "stale": "true",
                "local_tip": tip,
            }
        }
        verdict = creation_verdict(
            repo, _config(merged={"cap": 1}), "fresh", labels=labels, now=NOW
        )
        assert verdict.decision == "warn"
        assert "neither deleted nor kept" in "\n".join(verdict.lines)

    def test_merged_over_cap_warns_under_the_open_cap_with_its_clean_line(self, repo: Path) -> None:
        for name in ("a", "b", "c"):
            _merged_distinct(repo, name)
        verdict = creation_verdict(repo, _config(merged={"cap": 2}), "fresh", now=NOW)
        assert verdict.decision == "warn"
        text = "\n".join(verdict.lines)
        assert "Merged branches: 3 (cap 2, branches.merged.cap)" in text
        assert "branch-sweep --clean" in text
        assert "branch-keep a --reason" in text
        assert "branch-sweep deletes only what its proof shows loses nothing" in text
        assert "branch-reject request" in text
        assert "your own assertion never counts" in text

    def test_a_merged_branch_with_a_worktree_is_routed_to_the_sweep_never_a_keep(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """N845: the sweep disposes of its worktree's scratch; a keep is only the named fallback."""
        for name in ("a", "held"):
            _merged_distinct(repo, name)
        _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "held")
        verdict = creation_verdict(repo, _config(merged={"cap": 2}), "fresh", now=NOW)
        text = "\n".join(verdict.lines)
        assert "-> keep it: " not in next(
            line for line in verdict.lines if "branch-keep held" in line
        )
        held = next(
            line for line in verdict.lines if "-> " in line and "permanently deletes" in line
        )
        assert "branch-sweep --clean" in held and "--apply" in held
        # The sweep comes first; a keep is offered only for what it still refuses.
        assert held.index("branch-sweep --clean") < held.index("branch-keep held")
        assert "KEPT, PROTECTED or in use" in held
        assert "branch-keep a --reason" in text

    def test_clean_line_names_remote_when_a_remote_copy_exists(self, repo: Path) -> None:
        sha = _merged_distinct(repo, "a")
        _remote_only(repo, "a", sha)
        verdict = creation_verdict(repo, _config(merged={"cap": 1}), "fresh", now=NOW)
        assert "branch-sweep --clean --remote" in "\n".join(verdict.lines)

    def test_under_cap_with_no_stale_label_allows(self, repo: Path) -> None:
        _merged_distinct(repo, "a")
        assert creation_verdict(repo, _config(merged={"cap": 3}), "fresh", now=NOW).decision == (
            "allow"
        )

    def test_a_stale_label_is_named_under_the_cap(self, repo: Path) -> None:
        tip = _merged_distinct(repo, "a")
        labels = {"a": {"group": "merged", "stale": "true", "local_tip": tip}}
        verdict = creation_verdict(repo, _config(), "fresh", labels=labels, now=NOW)
        assert verdict.decision == "warn"
        text = "\n".join(verdict.lines)
        assert "stale" in text.lower() and "branches.merged.max_age_days" in text
        assert "neither deleted nor kept" in text
        assert text.index("neither deleted nor kept") < text.index("branches.merged.max_age_days")

    def test_a_label_whose_branch_gained_commits_is_not_trusted(self, repo: Path) -> None:
        """A merged+stale label recorded at an old tip must not outlive new commits."""
        old_tip = _merged_distinct(repo, "a")
        labels = {
            "a": {"group": "merged", "stale": "true", "local_tip": old_tip, "remote_tip": None}
        }
        _git(repo, "checkout", "-q", "a")
        (repo / "new.txt").write_text("live work")
        _git(repo, "add", ".")
        _git(repo, "commit", "-q", "-m", "new live work")
        _git(repo, "checkout", "-q", "main")
        verdict = creation_verdict(repo, _config(), "fresh", labels=labels, now=NOW)
        assert verdict.decision == "allow"

    def test_a_label_still_at_its_tip_is_trusted(self, repo: Path) -> None:
        tip = _merged_distinct(repo, "a")
        labels = {"a": {"group": "merged", "stale": "true", "local_tip": tip, "remote_tip": None}}
        verdict = creation_verdict(repo, _config(), "fresh", labels=labels, now=NOW)
        assert verdict.decision == "warn"
        assert "neither deleted nor kept" in "\n".join(verdict.lines)

    def test_a_moved_branch_counts_as_open_work(self, repo: Path) -> None:
        old_tip = _unique(repo, "one")
        _unique(repo, "two")
        labels = {
            "one": {"group": "merged", "stale": None, "local_tip": old_tip, "remote_tip": None}
        }
        _git(repo, "checkout", "-q", "one")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "more")
        _git(repo, "checkout", "-q", "main")
        verdict = creation_verdict(repo, _config(cap=2), "fresh", labels=labels, now=NOW)
        assert verdict.rule_id == RuleID.BRANCH_WIP_CAP

    def test_the_cap_list_does_not_show_a_moved_branch_by_its_old_label(self, repo: Path) -> None:
        old_tip = _unique(repo, "one")
        _unique(repo, "two")
        labels = {
            "one": {
                "group": "merged",
                "action": "delete-branch one",
                "stale": None,
                "local_tip": old_tip,
                "remote_tip": None,
            }
        }
        _git(repo, "checkout", "-q", "one")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "more")
        _git(repo, "checkout", "-q", "main")
        verdict = creation_verdict(repo, _config(cap=2), "fresh", labels=labels, now=NOW)
        text = "\n".join(verdict.lines)
        assert "[merged]" not in text
        assert "delete-branch one" not in text

    def test_labels_snapshot_records_both_tips(self, tmp_path: Path) -> None:
        path = tmp_path / "labels.json"
        write_labels(path, [{"name": "a", "local_tip": "abc", "remote_tip": None}])
        assert read_labels(path)["a"]["local_tip"] == "abc"
        assert read_labels(path)["a"]["remote_tip"] is None

    def test_warn_and_off_modes(self, repo: Path) -> None:
        _merged_distinct(repo, "a")
        warn = creation_verdict(repo, _config(merged={"cap": 1, "mode": "warn"}), "f", now=NOW)
        assert warn.decision == "warn" and warn.rule_id is None
        off = creation_verdict(repo, _config(merged={"cap": 1, "mode": "off"}), "f", now=NOW)
        assert off.decision == "allow"

    def test_json_carries_kept_fields(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "done"), "done", days_ago=2)
        document = report_json(build_inventory(repo, _config(), now=NOW), cap=10, config=_config())
        record = next(r for r in document["branches"] if r["name"] == "done")
        assert record["kept_reason"] == "audit" and record["stale"] is False
        assert record["kept_at"] == NOW - 2 * DAY

    def test_kept_merged_branches_leave_the_merged_cap_count(self, repo: Path) -> None:
        """N796: a keep with a recorded reason frees its slot, so creation is not refused."""
        for name in ("a", "b", "c"):
            _keep(repo, _merged_distinct(repo, name), name, days_ago=1)
        config = _config(merged={"cap": 2})
        assert pool_count(build_inventory(repo, config, now=NOW), Pool.MERGED) == 0
        assert creation_verdict(repo, config, "fresh", now=NOW).decision == "allow"

    def test_an_unkept_branch_still_counts_beside_kept_ones(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "a"), "a", days_ago=1)
        _merged_distinct(repo, "b")
        config = _config(merged={"cap": 1})
        assert pool_count(build_inventory(repo, config, now=NOW), Pool.MERGED) == 1
        verdict = creation_verdict(repo, config, "fresh", now=NOW)
        assert "Merged branches: 1 (cap 1" in "\n".join(verdict.lines)

    def test_a_lapsed_keep_counts_again(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "a"), "a", days_ago=31)
        config = _config(merged={"cap": 1})
        assert pool_count(build_inventory(repo, config, now=NOW), Pool.MERGED) == 1
        verdict = creation_verdict(repo, config, "fresh", now=NOW)
        assert "Merged branches: 1" in "\n".join(verdict.lines)

    def test_a_twin_without_a_keep_keeps_the_pair_counted(self, repo: Path) -> None:
        tip = _merged_distinct(repo, "kept")
        _git(repo, "branch", "twin", "kept")
        age_branch_reflog(repo, "twin")
        _keep(repo, tip, "kept", days_ago=1)
        config = _config(merged={"cap": 5})
        assert pool_count(build_inventory(repo, config, now=NOW), Pool.MERGED) == 1

    def test_the_kept_line_names_the_keeper_and_the_date(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "kept1"), "kept1", days_ago=2)
        text = "\n".join(
            render_report(build_inventory(repo, _config(), now=NOW), _config(), cap=10)
        )
        day = time.strftime("%Y-%m-%d", time.gmtime(NOW - 2 * DAY))
        assert f"kept: audit (by t on {day})" in text

    def test_sweep_report_shows_kept_and_stale(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "kept1"), "kept1", days_ago=2)
        _merged_distinct(repo, "loose")
        inventory = build_inventory(repo, _config(), now=NOW)
        text = "\n".join(render_report(inventory, _config(), cap=10))
        assert "kept: audit" in text
        assert "STALE" in text and "branch-keep" in text

    def test_sweep_names_an_unkept_branch_as_unkept_not_as_aged(self, repo: Path) -> None:
        _merged_distinct(repo, "loose")
        text = "\n".join(
            render_report(build_inventory(repo, _config(), now=NOW), _config(), cap=10)
        )
        assert "STALE (neither deleted nor kept)" in text
        assert "past branches.merged.max_age_days" not in text

    def test_sweep_names_a_lapsed_keep_with_its_age_limit(self, repo: Path) -> None:
        _keep(repo, _merged_distinct(repo, "old"), "old", days_ago=31)
        text = "\n".join(
            render_report(build_inventory(repo, _config(), now=NOW), _config(), cap=10)
        )
        assert "STALE (keep lapsed, past branches.merged.max_age_days 30)" in text


class TestPoolPassHonoursTheBudget:
    """The pool pass shares the sweep's time budget and its cache (release review D4)."""

    def test_an_exhausted_budget_makes_no_pool_git_calls(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _unique(repo, "held")
        _park(repo, "held", days_ago=31)
        _merged_distinct(repo, "done")
        calls: list[str] = []
        real_park_count = branch_inventory._park_count
        real_read_keeps = read_branch_keeps

        def park_count(*args: Any, **kwargs: Any) -> int | None:
            calls.append("park_count")
            return real_park_count(*args, **kwargs)

        def read_keeps(*args: Any, **kwargs: Any) -> Any:
            calls.append("read_keeps")
            return real_read_keeps(*args, **kwargs)

        monkeypatch.setattr(branch_inventory, "_park_count", park_count)
        monkeypatch.setattr(branch_inventory, "read_branch_keeps", read_keeps)
        inventory = build_inventory(repo, _config(sweep={"budget_ms": 0}), now=NOW)
        assert calls == []
        assert inventory.records["held"].park_count is None
        # Unknown is not stale: a skipped notes read must not call a kept branch stale.
        assert inventory.records["done"].stale is False

    def test_the_park_count_is_served_from_the_cache(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _unique(repo, "held")
        _park(repo, "held", days_ago=1)
        first = build_inventory(repo, _config(), now=NOW)
        assert first.records["held"].park_count == 1

        def fail(*args: Any, **kwargs: Any) -> int | None:
            raise AssertionError("park count recomputed instead of read from the cache")

        monkeypatch.setattr(branch_inventory, "_park_count", fail)
        second = build_inventory(repo, _config(), now=NOW)
        assert second.records["held"].park_count == 1

    def test_a_cached_park_count_survives_an_exhausted_budget(self, repo: Path) -> None:
        _unique(repo, "held")
        _park(repo, "held", days_ago=1)
        build_inventory(repo, _config(), now=NOW)
        inventory = build_inventory(repo, _config(sweep={"budget_ms": 0}), now=NOW)
        assert inventory.records["held"].park_count == 1


def test_duplicates_still_cover_parked_work(repo: Path) -> None:
    """The duplicate warning is about names, not pools: a parked twin still warns."""
    _unique(repo, "fix-login")
    _park(repo, "fix-login")
    config = BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=10),
        duplicates=BranchDuplicatesConfig(mode="warn"),
    )
    assert creation_verdict(repo, config, "fix-login-2", now=NOW).decision == "warn"
