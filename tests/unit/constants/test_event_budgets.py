"""Per-event time budgets (Plan 00512, issue #82).

WorktreeCreate and WorktreeRemove run git, not a guard's judgement, so the 20s
guard chain deadline is the wrong budget for them. These tests pin the ordering
handler budget < chain deadline < client wait for every event with its own
budget, that every other event keeps the guard deadline, and that the shell
client and the relay forwarder mirror the same numbers.
"""

from __future__ import annotations

import re
import subprocess
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import ChainConfig, TransportConfig
from claude_code_hooks_daemon.constants.events import EventType
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.handlers.worktree_create import worktree_create_handler as wch
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)
from claude_code_hooks_daemon.handlers.worktree_remove import worktree_remove_handler as wrh
from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
    WorktreeRemoveHandler,
)
from claude_code_hooks_daemon.install.forwarder_generator import build_relay_guard_block

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BUDGET_EVENTS = [EventType.WORKTREE_CREATE, EventType.WORKTREE_REMOVE]


def _recorded_git_timeouts(
    module: Any, handler: Any, hook_input: dict[str, Any], *also: Any
) -> list[float]:
    """Run ``handler`` with every git call failing; return each call's timeout.

    ``also`` names further modules whose ``run_git`` the handler reaches.
    """
    timeouts: list[float] = []

    def fake_run_git(cwd: Path, *args: str, timeout: float = 0, **_: Any) -> Any:
        timeouts.append(timeout)
        return subprocess.CompletedProcess(["git", *args], 1, "", "boom")

    with ExitStack() as stack:
        for target in (module, *also):
            stack.enter_context(patch.object(target, "run_git", fake_run_git))
        try:
            handler.handle(hook_input)
        except subprocess.CalledProcessError:
            pass
    return timeouts


class TestBudgetOrdering:
    @pytest.mark.parametrize("event", _BUDGET_EVENTS)
    def test_handler_budget_below_deadline_below_client_wait(self, event: EventType) -> None:
        budget = Timeout.EVENT_HANDLER_BUDGET[event]
        deadline = ChainConfig().deadline_for(event)
        wait = Timeout.EVENT_CLIENT_WAIT[event]
        assert deadline is not None
        assert budget < deadline < wait
        assert wait - deadline >= Timeout.CHAIN_DEADLINE_SOCKET_MARGIN_SECONDS

    def test_worktree_create_git_budget_fits_the_chain_deadline(self) -> None:
        deadline = ChainConfig().deadline_for(EventType.WORKTREE_CREATE)
        assert deadline is not None
        assert Timeout.GIT_WORKTREE < deadline

    def test_create_handler_worst_case_git_time_is_within_its_budget(self, tmp_path: Path) -> None:
        timeouts = _recorded_git_timeouts(
            wch,
            WorktreeCreateHandler(),
            {"cwd": str(tmp_path), "name": "x", "prompt_id": "p", "session_id": "s"},
            worktree_side,
            branch_safety,
        )
        assert timeouts, "the handler made no git call"
        # The branch-cap verdict's calls run in core modules: at worst a
        # for-each-ref and a worktree list, both at the load-scaled metadata ceiling.
        verdict = Timeout.GIT_BRANCH_METADATA_MAX * Timeout.GIT_BRANCH_CREATION_CALLS
        assert sum(timeouts) + verdict <= Timeout.EVENT_HANDLER_BUDGET[EventType.WORKTREE_CREATE]

    def test_create_budget_is_two_adds_two_undos_and_the_verdict_and_record(self) -> None:
        """Pin the arithmetic: a retried add fits, so the next edit cannot shrink it silently."""
        attempts = Timeout.GIT_WORKTREE_ADD_ATTEMPTS
        assert attempts == 2  # the base add and ONE retry
        cleanup_calls = Timeout.GIT_WORKTREE_PRECHECK_CALLS + attempts * (
            Timeout.GIT_WORKTREE_UNDO_CALLS
        )
        assert Timeout.GIT_WORKTREE_CLEANUP_CALLS == cleanup_calls
        # Eight undo calls plus the branch-held check's two (worktree list, rev-parse).
        assert Timeout.GIT_WORKTREE_UNDO_CALLS == 10
        expected = (
            attempts * Timeout.GIT_WORKTREE_ADD_MAX
            + Timeout.GIT_WORKTREE_SEED_BASE
            + Timeout.GIT_WORKTREE_CLEANUP_MAX * cleanup_calls
            + Timeout.GIT_BRANCH_METADATA_MAX * Timeout.GIT_BRANCH_CREATION_CALLS
            + (Timeout.GIT_CREATOR_LOCK_WAIT_MAX + Timeout.GIT_BRANCH_METADATA_MAX)
            * Timeout.GIT_BRANCH_RECORD_CALLS
        )
        assert Timeout.EVENT_HANDLER_BUDGET[EventType.WORKTREE_CREATE] == expected
        assert expected == 560

    def test_a_timed_out_add_and_its_retry_at_the_ceiling_fit_the_budget(
        self, tmp_path: Path
    ) -> None:
        """Both adds time out on a saturated host: every git call at its ceiling still fits."""
        from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

        timeouts: list[float] = []
        adds = 0

        def fake_run_git(cwd: Path, *args: str, timeout: float = 0, **_: Any) -> Any:
            nonlocal adds
            timeouts.append(timeout)
            if args[:2] == ("worktree", "add"):
                adds += 1
                return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "")
            return subprocess.CompletedProcess(["git", *args], 1, "", "boom")

        handler = WorktreeCreateHandler()
        with (
            patch.object(wch, "run_git", fake_run_git),
            patch.object(worktree_side, "run_git", fake_run_git),
            patch.object(branch_safety, "run_git", fake_run_git),
            patch("claude_code_hooks_daemon.utils.load_scaling.os.getloadavg") as loadavg,
            patch.object(WorktreeCreateHandler, "_judge_branch_cap"),
            pytest.raises(subprocess.CalledProcessError),
        ):
            loadavg.return_value = (700.0, 700.0, 700.0)
            handler.handle({"cwd": str(tmp_path), "name": "x", "prompt_id": "p", "session_id": "s"})
        assert adds == Timeout.GIT_WORKTREE_ADD_ATTEMPTS
        verdict = Timeout.GIT_BRANCH_METADATA_MAX * Timeout.GIT_BRANCH_CREATION_CALLS
        assert sum(timeouts) + verdict <= Timeout.EVENT_HANDLER_BUDGET[EventType.WORKTREE_CREATE]

    def test_checked_out_refusal_passes_its_timeout_to_both_git_calls(self, tmp_path: Path) -> None:
        """The listing succeeds empty, so the admin-dir pass's rev-parse runs and is bounded too."""
        calls: list[tuple[tuple[str, ...], float]] = []

        def fake_run_git(cwd: Path, *args: str, timeout: float = 0, **_: Any) -> Any:
            calls.append((args, timeout))
            if args[:2] == ("worktree", "list"):
                return subprocess.CompletedProcess(["git", *args], 0, "", "")
            return subprocess.CompletedProcess(["git", *args], 1, "", "boom")

        with patch.object(branch_safety, "run_git", fake_run_git):
            refusal = branch_safety.checked_out_refusal(
                tmp_path, "b", timeout=Timeout.GIT_WORKTREE_CLEANUP_MAX
            )
        assert refusal is not None
        assert [args[0] for args, _ in calls] == ["worktree", "rev-parse"]
        assert all(value <= Timeout.GIT_WORKTREE_CLEANUP_MAX for _, value in calls)

    def test_creation_verdict_calls_are_short(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
        from claude_code_hooks_daemon.core import branch_creation, branch_inventory

        timeouts: list[float] = []

        def fake_run_git(cwd: Path, *args: str, timeout: float = 0, **_: Any) -> Any:
            timeouts.append(timeout)
            if args[0] == "for-each-ref":
                # The default's ref is listed, so the --merged call runs too.
                rows = "".join(
                    f"refs/heads/{name}\x00" + "1" * 40 + "\x000\x00\x00\x00\n"
                    for name in ("a", "main")
                )
                return subprocess.CompletedProcess(["git", *args], 0, rows, "")
            return subprocess.CompletedProcess(["git", *args], 1, "", "boom")

        config = BranchesConfig(default="main", wip=BranchWipConfig(cap=1, creation_grace=0))
        with (
            patch.object(branch_creation, "run_git", fake_run_git),
            patch.object(branch_inventory, "run_git", fake_run_git),
        ):
            assert branch_creation.creation_verdict(tmp_path, config, "b").decision == "deny"
        assert len(timeouts) == Timeout.GIT_BRANCH_CREATION_CALLS
        assert all(value <= Timeout.GIT_BRANCH_METADATA_MAX for value in timeouts)

    def test_remove_handler_worst_case_git_time_is_within_its_budget(self, tmp_path: Path) -> None:
        worktree = tmp_path / "wt"
        worktree.mkdir()
        timeouts = _recorded_git_timeouts(
            wrh,
            WorktreeRemoveHandler(),
            {"cwd": str(tmp_path), "worktree_path": str(worktree)},
            worktree_side,
        )
        # The listing fails, then the prune's classification fails, so nothing is pruned.
        assert len(timeouts) == 2
        assert sum(timeouts) <= Timeout.EVENT_HANDLER_BUDGET[EventType.WORKTREE_REMOVE]


class TestGuardEventsKeepTheGuardDeadline:
    @pytest.mark.parametrize(
        "event", [e for e in EventType if e not in _BUDGET_EVENTS], ids=lambda e: e.value
    )
    def test_every_other_event_keeps_the_configured_deadline(self, event: EventType) -> None:
        assert ChainConfig().deadline_for(event) == Timeout.CHAIN_DEADLINE_DEFAULT == 20
        assert ChainConfig(deadline_seconds=7).deadline_for(event) == 7

    @pytest.mark.parametrize("event", _BUDGET_EVENTS)
    def test_disabled_deadline_stays_disabled(self, event: EventType) -> None:
        assert ChainConfig(deadline_seconds=None).deadline_for(event) is None

    @pytest.mark.parametrize("event", _BUDGET_EVENTS)
    def test_a_configured_deadline_cannot_undercut_the_event_budget(self, event: EventType) -> None:
        assert (
            ChainConfig(deadline_seconds=5).deadline_for(event)
            == Timeout.EVENT_CHAIN_DEADLINE[event]
        )


class TestSlowAddStillYieldsThePath:
    def test_add_slower_than_the_guard_deadline_answers_within_the_event_deadline(
        self, tmp_path: Path
    ) -> None:
        """An add that outlives a guard-sized deadline still returns its path."""
        slow_seconds = 0.6
        guard_sized = 0.2

        def slow_add(cwd: str, path: Path, branch: str, **_: float) -> None:
            import time

            time.sleep(slow_seconds)
            path.mkdir(parents=True)

        handler = WorktreeCreateHandler()
        chain = HandlerChain()
        chain.add(handler)
        hook_input = {"cwd": str(tmp_path), "name": "slow", "prompt_id": "p", "session_id": "s"}

        with (
            patch.object(WorktreeCreateHandler, "_git_worktree_add", staticmethod(slow_add)),
            patch.object(WorktreeCreateHandler, "_repo_root", staticmethod(lambda cwd: cwd)),
            patch.dict(Timeout.EVENT_CHAIN_DEADLINE, {EventType.WORKTREE_CREATE: slow_seconds * 5}),
        ):
            deadline = ChainConfig(deadline_seconds=guard_sized).deadline_for(
                EventType.WORKTREE_CREATE
            )
            result = chain.execute(hook_input, deadline_seconds=deadline)

        assert result.result.worktree_path is not None
        assert Path(result.result.worktree_path).is_dir()


class TestClientMirrors:
    def test_init_sh_default_wait_matches_the_event_table(self) -> None:
        source = (_REPO_ROOT / "init.sh").read_text(encoding="utf-8")
        found = dict(re.findall(r"^\s*(Worktree\w+)\) _event_socket_wait=(\d+);;", source, re.M))
        expected = {str(e.value): str(Timeout.EVENT_CLIENT_WAIT[e]) for e in _BUDGET_EVENTS}
        assert found == expected

    @pytest.mark.parametrize(
        ("bash_key", "event"),
        [("worktree-remove", EventType.WORKTREE_REMOVE), ("pre-tool-use", EventType.PRE_TOOL_USE)],
    )
    def test_relay_guard_waits_for_the_event_budget(
        self, bash_key: str, event: EventType, tmp_path: Path
    ) -> None:
        block = build_relay_guard_block(bash_key, TransportConfig(), tmp_path / "u", tmp_path)
        wait = Timeout.EVENT_CLIENT_WAIT.get(event, TransportConfig().timeout_seconds)
        assert f'--timeout-ms "{int(wait * 1000)}"' in block
