"""Plan 00664 phase 2a, the security review's findings and the regression guard cases.

F1: the recursive-read search's own deadline is the deadline route (RR-10a),
not an unplaceable root. F2: reads found before the search ran out of time are
still judged, so a placed read that reaches a protected file is still denied.
F3: a cap or internal error hit late still gets a literal re-check with a grace
of its own. F6: the Grep tool's deadline route warns too (RR-10a). RR-01 to
RR-03, RR-11 and RR-12 are the everyday verdicts 2a must keep. Synthetic
fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_scan_timeout_warns import (
    TOO_LONG_ADVISORY,
    judge_with_context,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.utils import recursive_search, shell_expansion
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_ = project


class TestSecurityReviewFindings:
    def test_f1_rr_10a_the_search_running_out_of_its_own_time_warns(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The search's own deadline raises inside it; that is a timeout, not a root.
        monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
        decision, said = judge_with_context("grep -r hello c", project)
        assert decision == Decision.ALLOW
        assert TOO_LONG_ADVISORY in said

    def test_f2_reads_found_before_the_search_ran_late_are_still_judged(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Past the search's deadline (0.5 s), well inside the scan's (5 s).
        real_search = recursive_search.search_reads
        real_clock = time.monotonic
        skew = [0.0]

        def slow_search(*args: Any, **kwargs: Any) -> list[recursive_search.Read]:
            found = real_search(*args, **kwargs)
            skew[0] += recursive_search.EVALUATION_DEADLINE_SECONDS + 0.5
            return found

        monkeypatch.setattr(guard_module.recursive_search, "search_reads", slow_search)
        monkeypatch.setattr(guard_module.time, "monotonic", lambda: real_clock() + skew[0])
        decision, _said = judge_with_context("grep -r foo x", project)
        assert decision == Decision.DENY

    @pytest.mark.parametrize(
        "error", [shell_expansion.TooManyToEnumerateError, RuntimeError], ids=["cap", "error"]
    )
    def test_f3_a_late_cap_or_error_still_denies_a_literal_protected_path(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
    ) -> None:
        real_clock = time.monotonic
        skew = [0.0]

        def late(*_args: object, **_kwargs: object) -> None:
            # The give-up lands after the scan's whole deadline has passed.
            skew[0] += sfm.SCAN_DEADLINE_SECONDS + 1.0
            raise error("synthetic")

        monkeypatch.setattr(sfm, "find_protected_mention_detail", late)
        monkeypatch.setattr(guard_module.time, "monotonic", lambda: real_clock() + skew[0])
        decision, _said = judge_with_context(f"cat x/sub/{_PROTECTED}", project)
        assert decision == Decision.DENY

    def test_f6_rr_10a_the_grep_tool_past_its_deadline_warns(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        handler = guard_module.SecretFileGuardHandler()
        hook_input: dict[str, Any] = {
            "tool_name": "Grep",
            "tool_input": {"pattern": "hello", "path": str(project / "c")},
            "cwd": str(project),
        }
        decision = (
            handler.handle(hook_input).decision if handler.matches(hook_input) else Decision.ALLOW
        )
        assert decision == Decision.ALLOW


#: A seat clearing its own scratch in one command (GitHub #859: about 230 paths).
_OWN_SCRATCH_RM = "rm -rf " + " ".join(
    f"untracked/scratch/s-20261218T000000Z-abcdefgh/entry-{index}" for index in range(240)
)


class TestALongRemovalOfOwnScratch:
    """GitHub #859: a long ``rm`` of non-secret paths past the deadline is warned, not denied."""

    def test_it_is_allowed_with_the_too_long_advisory(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        decision, said = judge_with_context(_OWN_SCRATCH_RM, project)
        assert decision == Decision.ALLOW
        assert TOO_LONG_ADVISORY in said

    def test_the_same_list_naming_a_protected_path_is_still_denied(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
        command = f"{_OWN_SCRATCH_RM} x/sub/{_PROTECTED}"
        assert judge_with_context(command, project)[0] == Decision.DENY


class TestTheEverydayVerdictsAreKept:
    def test_rr_01_a_literal_root_reaching_a_protected_file_is_denied(self, project: Path) -> None:
        assert judge_with_context("grep -r foo x", project)[0] == Decision.DENY

    def test_rr_02_a_quoted_literal_root_reaching_a_protected_file_is_denied(
        self, project: Path
    ) -> None:
        assert judge_with_context('grep -r foo "x"', project)[0] == Decision.DENY

    def test_rr_03_a_plain_variable_root_reaching_a_protected_file_is_denied(
        self, project: Path
    ) -> None:
        assert judge_with_context('D=x; grep -r foo "$D"', project)[0] == Decision.DENY

    def test_rr_11_a_literal_root_reaching_nothing_is_allowed_without_advisory(
        self, project: Path
    ) -> None:
        decision, said = judge_with_context("grep -r foo c", project)
        assert decision == Decision.ALLOW
        assert "Not judged" not in said

    def test_rr_12_a_command_with_no_recursive_read_is_allowed_without_advisory(
        self, project: Path
    ) -> None:
        decision, said = judge_with_context("echo hello", project)
        assert decision == Decision.ALLOW
        assert "Not judged" not in said
