"""decide_stop files a stopping sub-agent's own unmerged branch for the vote (Plan 00665 F1)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_stop_gate as gate
from claude_code_hooks_daemon.core.branch_reject import RejectStore, main_checkout
from claude_code_hooks_daemon.core.branch_removal_request import FiledRemoval, RemovalNotFiled
from claude_code_hooks_daemon.core.branch_stop_gate import decide_stop
from tests.unit.core.test_branch_stop_guard_removal import AGENT, SESSION, _git, _work, repo

__all__ = ["repo"]


def _stop(repo: Path, tmp_path: Path, *, agent: str | None) -> tuple[str | None, tuple[str, ...]]:
    decision = decide_stop(
        repo,
        BranchesConfig(),
        tmp_path / "untracked",
        session_id=SESSION,
        agent_id=agent,
        handoff=False,
        now=time.time(),
    )
    return decision.reason, decision.context


def _store(repo: Path) -> RejectStore:
    return RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)


def test_the_stop_is_allowed_and_the_request_is_on_file(repo: Path, tmp_path: Path) -> None:
    _work(repo, "work", creator=f"{SESSION}:{AGENT}")
    tip = _git(repo, "rev-parse", "work").strip()
    reason, context = _stop(repo, tmp_path, agent=AGENT)
    assert reason is None
    assert any("filed for the no-value removal vote" in line for line in context)
    (request,) = _store(repo).requests()
    assert (request.branch, request.tip) == ("work", tip)
    assert _git(repo, "ls-remote", "--heads", "origin", "work").strip() == ""
    assert _git(repo, "rev-parse", "work").strip() == tip


def test_a_second_stop_does_not_file_again(repo: Path, tmp_path: Path) -> None:
    _work(repo, "work", creator=f"{SESSION}:{AGENT}")
    _stop(repo, tmp_path, agent=AGENT)
    _, context = _stop(repo, tmp_path, agent=AGENT)
    assert any("already on file" in line for line in context)
    assert len(_store(repo).requests()) == 1


def test_a_refused_filing_falls_back_to_the_push_demand(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> FiledRemoval:
        raise RemovalNotFiled("the no-value route is unavailable here")

    monkeypatch.setattr(gate, "file_removal", refuse)
    _work(repo, "work", creator=f"{SESSION}:{AGENT}")
    reason, _ = _stop(repo, tmp_path, agent=AGENT)
    assert reason is not None
    assert "git merge --no-ff work" in reason
    assert "git push" not in reason


def test_the_main_thread_files_nothing(repo: Path, tmp_path: Path) -> None:
    _work(repo, "work", creator=f"{SESSION}:")
    reason, _ = _stop(repo, tmp_path, agent=None)
    assert reason is not None
    assert "git merge --no-ff work" in reason
    assert not (main_checkout(repo) / BranchesConfig().reject.state_dir).exists()
