"""SessionStart says an unchanged branch report once per session (#391, Plan 00668).

A compaction, resume or clear of the same session re-ran the whole branch report
(about 3 KB on a seat with a full pool) although nothing had changed. A brand-new
session still gets the full report; a repeat of exactly what this session last saw
becomes one pointer line, keeping any CONTAINED NOWHERE line, which is named on
every source on purpose.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.unit.handlers.session_start.test_branch_sweep import _commit, _git

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.core.branch_inventory import BranchInventoryError
from claude_code_hooks_daemon.handlers.session_start.branch_sweep import BranchSweepHandler

_ROOT = "claude_code_hooks_daemon.handlers.session_start.branch_sweep.ProjectContext.project_root"
_BUILD = "claude_code_hooks_daemon.handlers.session_start.branch_sweep.build_inventory"
_SESSION = "sess-short-form"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _commit(root, "base", days_ago=40)
    for name in ("one", "two", "three"):
        _git(root, "checkout", "-q", "-b", name)
        _commit(root, name)
        _git(root, "checkout", "-q", "main")
    return root


def _handler(untracked: Path) -> BranchSweepHandler:
    handler = BranchSweepHandler()
    handler._branches = BranchesConfig(wip=BranchWipConfig(cap=1, count_remote=False))
    handler._untracked_override = untracked
    return handler


def _payload(tmp_path: Path, source: str, session: str = _SESSION) -> dict[str, Any]:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"type": "user"}\n' * 3)
    return {
        HookInputField.HOOK_EVENT_NAME: "SessionStart",
        HookInputField.SESSION_ID: session,
        HookInputField.TRANSCRIPT_PATH: str(transcript),
        "source": source,
    }


def _branch_text(handler: BranchSweepHandler, repo: Path, payload: dict[str, Any]) -> str:
    with patch(_ROOT, return_value=repo):
        return "\n".join(handler._branch_lines(payload))


def test_a_resume_with_nothing_changed_gets_one_pointer_line(repo: Path, tmp_path: Path) -> None:
    handler = _handler(tmp_path / "untracked")
    first = _branch_text(handler, repo, _payload(tmp_path, "startup"))
    again = _branch_text(handler, repo, _payload(tmp_path, "resume"))
    assert "BRANCH POOLS" in first
    assert "BRANCH POOLS" not in again
    assert "unchanged" in again and "branch-preflight" in again
    assert len(again) < len(first) // 3


@pytest.mark.parametrize("source", ["compact", "clear"])
def test_a_compaction_or_clear_gets_the_whole_report_again(
    repo: Path, tmp_path: Path, source: str
) -> None:
    """Review finding 2: compaction and clear drop the context that held the report,
    so that is exactly when it must be said in full."""
    handler = _handler(tmp_path / "untracked")
    _branch_text(handler, repo, _payload(tmp_path, "startup"))
    assert "BRANCH POOLS" in _branch_text(handler, repo, _payload(tmp_path, source))


@pytest.mark.parametrize("source", ["compact", "clear"])
def test_a_compaction_or_clear_resets_what_stop_and_the_ladder_told(
    repo: Path, tmp_path: Path, source: str
) -> None:
    from claude_code_hooks_daemon.core import branch_ladder
    from claude_code_hooks_daemon.core.branch_inventory import Pool
    from claude_code_hooks_daemon.core.branch_ladder import LadderLevel, LadderThrottle
    from claude_code_hooks_daemon.core.branch_stop_gate import STATE_KIND
    from claude_code_hooks_daemon.utils.spend_ledger import read_state, state_path, write_state

    untracked = tmp_path / "untracked"
    stop_state = state_path(untracked, _SESSION, STATE_KIND, "main")
    write_state(stop_state, {"advice_told": ["x"], "principle_told": True, "blocks": 2})
    throttle = LadderThrottle(untracked=lambda: untracked)
    assert throttle.should_show(_SESSION, Pool.OPEN, LadderLevel.WARN)
    # The reset runs first in handle(), so even a branch report that returns early (here a
    # failed inventory; single-branch mode is the other) still resets what Stop told.
    with (
        patch.object(branch_ladder, "SESSION_THROTTLE", throttle),
        patch(_BUILD, side_effect=BranchInventoryError("git failed")),
        patch(_ROOT, return_value=repo),
    ):
        _handler(untracked).handle(_payload(tmp_path, source))
    assert read_state(stop_state) == {"blocks": 2}
    assert throttle.should_show(_SESSION, Pool.OPEN, LadderLevel.WARN)


def test_a_resume_leaves_what_stop_told_alone(repo: Path, tmp_path: Path) -> None:
    from claude_code_hooks_daemon.core.branch_stop_gate import STATE_KIND
    from claude_code_hooks_daemon.utils.spend_ledger import read_state, state_path, write_state

    untracked = tmp_path / "untracked"
    stop_state = state_path(untracked, _SESSION, STATE_KIND, "main")
    write_state(stop_state, {"advice_told": ["x"], "principle_told": True})
    with patch(_ROOT, return_value=repo):
        _handler(untracked).handle(_payload(tmp_path, "resume"))
    assert read_state(stop_state) == {"advice_told": ["x"], "principle_told": True}


def test_a_change_brings_the_full_report_back(repo: Path, tmp_path: Path) -> None:
    handler = _handler(tmp_path / "untracked")
    _branch_text(handler, repo, _payload(tmp_path, "startup"))
    _git(repo, "checkout", "-q", "-b", "four")
    _commit(repo, "four")
    _git(repo, "checkout", "-q", "main")
    assert "BRANCH POOLS" in _branch_text(handler, repo, _payload(tmp_path, "resume"))


def test_a_new_session_always_gets_the_full_report(repo: Path, tmp_path: Path) -> None:
    handler = _handler(tmp_path / "untracked")
    _branch_text(handler, repo, _payload(tmp_path, "startup"))
    other = _branch_text(handler, repo, _payload(tmp_path, "startup", session="another"))
    assert "BRANCH POOLS" in other


def test_the_record_survives_a_daemon_restart(repo: Path, tmp_path: Path) -> None:
    _branch_text(_handler(tmp_path / "untracked"), repo, _payload(tmp_path, "startup"))
    restarted = _handler(tmp_path / "untracked")
    assert "BRANCH POOLS" not in _branch_text(restarted, repo, _payload(tmp_path, "resume"))


def test_a_contained_nowhere_branch_is_still_named(repo: Path, tmp_path: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "lost")
    _commit(repo, "lost", days_ago=10)
    _git(repo, "checkout", "-q", "main")
    handler = _handler(tmp_path / "untracked")
    _branch_text(handler, repo, _payload(tmp_path, "startup"))
    again = _branch_text(handler, repo, _payload(tmp_path, "compact"))
    assert "CONTAINED NOWHERE: lost" in again
