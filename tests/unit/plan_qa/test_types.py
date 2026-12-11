"""Tests for plan_qa.types — core check-system types (Plan 00144, Task 1.5)."""

from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.plan_qa.types import (
    CheckContext,
    CheckSpec,
    Finding,
    Level,
    Stage,
    plan_dir_prefix,
)


class TestEnums:
    def test_stages(self) -> None:
        assert {stage.value for stage in Stage} == {"edit", "commit", "sweep"}

    def test_levels(self) -> None:
        assert {level.value for level in Level} == {"block", "advise"}


class TestFinding:
    def test_is_frozen(self) -> None:
        finding = Finding(
            check_id="x",
            level=Level.ADVISE,
            message="m",
            remediation="r",
        )
        assert finding.path is None
        # Aliased through Any: the assignment below is exactly what this test
        # verifies raises FrozenInstanceError at runtime (Finding's own
        # __setattr__ override) -- pyright statically (and correctly) rejects
        # it as invalid on the real type, so the alias keeps the mutation
        # attempt itself the thing under test rather than a type error.
        mutable_finding: Any = finding
        with pytest.raises(FrozenInstanceError):
            mutable_finding.message = "other"


class TestCheckContext:
    def test_plan_dir_property(self) -> None:
        context = CheckContext(project_root=Path("/repo"), plan_dir_rel="CLAUDE/Plan")
        assert context.plan_dir == Path("/repo/CLAUDE/Plan")

    def test_policy_defaults(self) -> None:
        context = CheckContext(project_root=Path("/repo"), plan_dir_rel="CLAUDE/Plan")
        assert context.completed_dir == "Completed"
        assert context.cancelled_dir == "Cancelled"
        assert context.require_terminal_date is False
        assert context.legacy_plan_allowlist == frozenset()
        assert context.collision_allowlist == frozenset()
        assert context.file_content is None
        assert context.gitfacts is None
        assert context.tree is None

    def test_is_frozen(self) -> None:
        context = CheckContext(project_root=Path("/repo"), plan_dir_rel="CLAUDE/Plan")
        # See TestFinding.test_is_frozen for why this goes through Any.
        mutable_context: Any = context
        with pytest.raises(FrozenInstanceError):
            mutable_context.plan_dir_rel = "elsewhere"


class TestCheckSpec:
    def test_holds_declarative_metadata(self) -> None:
        spec = CheckSpec(
            check_id="example",
            stage=Stage.SWEEP,
            level=Level.ADVISE,
            sins=("A1", "B2"),
            run=lambda context: [],
        )
        assert spec.check_id == "example"
        assert spec.stage == Stage.SWEEP
        assert spec.sins == ("A1", "B2")
        assert spec.run(CheckContext(project_root=Path("/r"), plan_dir_rel="P")) == []


class TestPlanDirPrefix:
    """The prefix a repository-relative path carries inside the plan directory.

    On the plans branch the plan directory is the worktree root (``.``), so a
    staged path is ``00700-x/PLAN.md`` with no prefix at all (Plan 00649).
    """

    @pytest.mark.parametrize(
        ("plan_dir_rel", "expected"),
        [
            ("CLAUDE/Plan", "CLAUDE/Plan/"),
            ("CLAUDE/Plan/", "CLAUDE/Plan/"),
            (".", ""),
            ("./", ""),
            ("", ""),
            ("./docs/plans", "docs/plans/"),
        ],
    )
    def test_prefix(self, plan_dir_rel: str, expected: str) -> None:
        assert plan_dir_prefix(plan_dir_rel) == expected
        context = CheckContext(project_root=Path("/r"), plan_dir_rel=plan_dir_rel)
        assert context.plan_dir_prefix == expected

    def test_a_root_plan_directory_matches_an_unprefixed_staged_path(self) -> None:
        assert "00700-x/PLAN.md".startswith(plan_dir_prefix("."))
        assert not "00700-x/PLAN.md".startswith(plan_dir_prefix("CLAUDE/Plan"))
