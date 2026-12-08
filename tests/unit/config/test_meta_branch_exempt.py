"""The plans meta branch is never work: hybrid storage adds it to ``branches.exempt`` (Plan 00649)."""

from __future__ import annotations

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.branch_inventory import BranchState, is_work_branch


def _config(storage: str, extra: str = "") -> Config:
    return Config.model_validate(
        {
            "plan_workflow": {"storage": storage, "meta_branch": "plans"},
            "branches": {"exempt": [extra] if extra else []},
        }
    )


def test_tree_storage_leaves_exempt_untouched() -> None:
    assert Config().branches.exempt == []


def test_hybrid_storage_exempts_the_meta_branch() -> None:
    assert _config("hybrid").branches.exempt == ["plans"]


def test_meta_branch_storage_exempts_the_meta_branch() -> None:
    assert _config("meta_branch").branches.exempt == ["plans"]


def test_declared_exempt_entries_are_kept_and_not_duplicated() -> None:
    assert _config("hybrid", "release/*").branches.exempt == ["release/*", "plans"]
    declared = Config.model_validate(
        {"plan_workflow": {"storage": "hybrid"}, "branches": {"exempt": ["plans"]}}
    )
    assert declared.branches.exempt == ["plans"]


def test_a_custom_meta_branch_name_is_exempted() -> None:
    config = Config.model_validate(
        {"plan_workflow": {"storage": "hybrid", "meta_branch": "plan-store"}}
    )
    assert config.branches.exempt == ["plan-store"]


def test_the_inventory_never_counts_the_meta_branch_as_work() -> None:
    config = _config("hybrid")
    assert is_work_branch("plans", config.branches, "main") is False
    assert is_work_branch("feature", config.branches, "main") is True
    assert BranchState.EXEMPT is not None
