"""Branch hygiene fall-backs leave a record of the failure they replace.

Each of these paths keeps going on a failure by design (a park is never blocked by
doubt, a refusal's wording never fails the refusal), so the failure must still be
logged where it would otherwise vanish.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision, branch_park
from claude_code_hooks_daemon.core.branch_creation import labels_snapshot
from claude_code_hooks_daemon.core.branch_delete_decision import Scope, SupersededOutOfTime
from claude_code_hooks_daemon.core.dispatch_write_capability import _declared_tools

_CORE = "claude_code_hooks_daemon.core."


def _warnings(caplog: pytest.LogCaptureFixture, module: str = "") -> list[logging.LogRecord]:
    return [
        r
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith(_CORE + module)
    ]


class TestLabelsSnapshot:
    def test_absent_snapshot_is_none_without_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        assert labels_snapshot(tmp_path / "absent.json") is None
        assert _warnings(caplog) == []

    def test_unreadable_snapshot_is_none_with_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        bad = tmp_path / "labels.json"
        bad.write_text("{not json", encoding="utf-8")
        caplog.set_level(logging.DEBUG)
        assert labels_snapshot(bad) is None
        assert _warnings(caplog, "branch_creation")

    def test_a_failing_existence_check_is_none_with_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with patch.object(Path, "exists", side_effect=PermissionError("denied")):
            assert labels_snapshot(tmp_path / "labels.json") is None
        assert _warnings(caplog, "branch_creation")


def _batch_holder(tmp_path: Path, deadline: float) -> str | None:
    return branch_delete_decision._batch_holder(
        tmp_path,
        BranchesConfig(),
        "feature/x",
        "a" * 40,
        "origin/main",
        ("feature/y",),
        {},
        {},
        Scope.REMOTE,
        "origin/",
        (),
        True,
        deadline,
        lambda: 0.0,
    )


class TestBatchHolderOutOfTime:
    def test_running_out_mid_search_names_no_holder_and_logs_it_quietly(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The miss is recorded at DEBUG: a louder record prints a traceback (#811)."""
        caplog.set_level(logging.DEBUG)
        with (
            patch.object(branch_delete_decision, "_holder", return_value=None),
            patch.object(branch_delete_decision, "_superseded", side_effect=SupersededOutOfTime()),
        ):
            found = _batch_holder(tmp_path, deadline=10.0)
        assert found is None
        assert _warnings(caplog, "branch_delete_decision") == []
        logged = [
            r
            for r in caplog.records
            if r.levelno == logging.DEBUG and r.name.startswith(_CORE + "branch_delete_decision")
        ]
        assert logged and "feature/x" in logged[0].getMessage()

    def test_a_spent_deadline_skips_the_search_quietly(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with (
            patch.object(branch_delete_decision, "_holder", return_value=None),
            patch.object(branch_delete_decision, "_superseded") as superseded,
        ):
            found = _batch_holder(tmp_path, deadline=0.0)
        assert found is None
        superseded.assert_not_called()
        assert _warnings(caplog) == []


class TestFinishedHolderGitFailure:
    def test_git_failure_reads_as_not_finished_and_logs_it(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with (
            patch(
                "claude_code_hooks_daemon.utils.git_sync.resolve_default_branch",
                return_value="main",
            ),
            patch.object(branch_delete_decision, "never_a_candidate", return_value=None),
            patch.object(
                branch_delete_decision,
                "decide_deletions",
                side_effect=subprocess.SubprocessError("git failed"),
            ),
        ):
            holder = branch_park._finished_holder(tmp_path, "feature/x", None, BranchesConfig())
        assert holder is None
        warned = _warnings(caplog, "branch_park")
        assert warned and "feature/x" in warned[0].getMessage()


class TestDeclaredToolsLenientRead:
    def test_non_yaml_frontmatter_still_reads_tools_and_records_why(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        agent = tmp_path / "agent.md"
        agent.write_text(
            "---\nname: x\ndescription: reads: things: here\ntools: Read, Grep\n---\nbody\n",
            encoding="utf-8",
        )
        caplog.set_level(logging.DEBUG)
        assert _declared_tools(agent) == frozenset({"Read", "Grep"})
        assert any(
            r.levelno == logging.DEBUG
            and r.name == "claude_code_hooks_daemon.core.dispatch_write_capability"
            for r in caplog.records
        )
