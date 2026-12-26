"""The staged lint gate ends inside its own limit, and says which files it did not check (#1067)."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from tests.load_scaling import scaled_seconds
from tests.support.git_fixtures import run_git

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.dispatch_cancellation import (
    DispatchCancellation,
    bind_dispatch_cancellation,
    reset_dispatch_cancellation,
)
from claude_code_hooks_daemon.handlers.pre_tool_use import staged_lint_gate
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import StagedLintGateHandler

_SLOW = "def slow() -> None: ...\n"
_BROKEN = "def broken(\n"


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Path]:
    run_git(tmp_path, "init", "-q", "-b", "main")
    module = "claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate"
    with (
        patch(f"{module}.ProjectContext.project_root", return_value=tmp_path),
        patch(f"{module}.resolve_project_root", return_value=str(tmp_path)),
    ):
        yield tmp_path


@pytest.fixture
def linter(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """A linter that sleeps until its limit on a file named ``slow*``; the limits it was given."""
    limits: list[float] = []
    real = subprocess.run

    def run(argv: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        limit = options["timeout"]
        assert isinstance(limit, (int, float))
        limits.append(limit)
        if any(Path(word).name.startswith("slow") for word in argv):
            return real(["sleep", "30"], capture_output=True, text=True, timeout=limit, check=False)
        return subprocess.CompletedProcess(argv, 1, stdout="broken.py:1: bad", stderr="")

    # The gate's own name for the module: git, which others call through it, stays real.
    fake = SimpleNamespace(
        run=run,
        TimeoutExpired=subprocess.TimeoutExpired,
        CompletedProcess=subprocess.CompletedProcess,
    )
    monkeypatch.setattr(staged_lint_gate, "subprocess", fake)
    return limits


def _commit(repo: Path, handler: StagedLintGateHandler, **files: str) -> GatingResult:
    for name, content in files.items():
        (repo / f"{name}.py").write_text(content, encoding="utf-8")
        run_git(repo, "add", f"{name}.py")
    return handler.handle({"tool_name": "Bash", "tool_input": {"command": 'git commit -m "x"'}})


def _limited(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    monkeypatch.setattr(Timeout, "STAGED_LINT_GATE", seconds)


def test_the_gate_limit_leaves_most_of_the_chain_to_the_others() -> None:
    assert Timeout.STAGED_LINT_GATE <= Timeout.CHAIN_DEADLINE_DEFAULT / 3


def test_several_slow_files_share_one_limit(
    repo: Path, linter: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _limited(monkeypatch, 0.5)
    started = time.monotonic()
    result = _commit(repo, StagedLintGateHandler(), slow1=_SLOW, slow2=_SLOW, slow3=_SLOW)
    assert time.monotonic() - started < scaled_seconds(10)
    assert result.decision == Decision.ALLOW
    [line] = result.context
    assert "3 staged files were not checked" in line
    assert len(linter) == 1


def test_one_slow_file_is_named(
    repo: Path, linter: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _limited(monkeypatch, 0.5)
    result = _commit(repo, StagedLintGateHandler(), slow1=_SLOW)
    [line] = result.context
    assert "1 staged file was not checked" in line
    assert "slow1.py" in line


def test_a_failure_found_before_the_limit_still_denies(
    repo: Path, linter: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _limited(monkeypatch, 0.5)
    handler = StagedLintGateHandler()
    handler._mode = "block"
    result = _commit(repo, handler, a_broken=_BROKEN, slow1=_SLOW)
    assert result.decision == Decision.DENY
    assert "a_broken.py" in (result.reason or "")
    assert "1 staged file was not checked" in (result.reason or "")


def test_the_gate_takes_no_more_than_the_chain_has_left(
    repo: Path, linter: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _limited(monkeypatch, 5)
    token = DispatchCancellation(
        deadline=time.perf_counter() + Timeout.STAGED_LINT_GATE_CHAIN_MARGIN + 1
    )
    bound = bind_dispatch_cancellation(token)
    try:
        _commit(repo, StagedLintGateHandler(), slow1=_SLOW)
    finally:
        reset_dispatch_cancellation(bound)
    assert linter
    assert all(limit <= 1 for limit in linter)


def test_with_nothing_left_no_linter_is_started(
    repo: Path, linter: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    bound = bind_dispatch_cancellation(DispatchCancellation(deadline=time.perf_counter()))
    try:
        result = _commit(repo, StagedLintGateHandler(), slow1=_SLOW)
    finally:
        reset_dispatch_cancellation(bound)
    assert result.decision == Decision.ALLOW
    assert "1 staged file was not checked" in result.context[0]
    assert linter == []
