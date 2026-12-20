"""Running out of time while only WORDING a refusal never prints a traceback (#811, #943).

Both catches are wording only: the branch is already refused, so nothing about the
verdict changes. A WARNING with ``exc_info`` made the CLI print a raw traceback.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import Scope, SupersededOutOfTime


def _out_of_time(*_args: Any, **_kwargs: Any) -> None:
    raise SupersededOutOfTime


def _loud(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_held_labels_out_of_time_is_unworded_and_quiet(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    monkeypatch.setattr(branch_delete_decision, "_superseded", _out_of_time)
    with caplog.at_level(logging.DEBUG):
        labels = branch_delete_decision._held_labels(
            tmp_path,
            BranchesConfig(),
            "feat",
            "abc",
            "main",
            {},
            {},
            Scope.LOCAL,
            True,
            100.0,
            lambda: 0.0,
        )
    assert labels == ()
    assert _loud(caplog) == []


def test_batch_holder_out_of_time_is_unworded_and_quiet(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    monkeypatch.setattr(branch_delete_decision, "_superseded", _out_of_time)
    monkeypatch.setattr(branch_delete_decision, "_holder", lambda *_a, **_k: None)
    with caplog.at_level(logging.DEBUG):
        holder = branch_delete_decision._batch_holder(
            tmp_path,
            BranchesConfig(),
            "feat",
            "abc",
            "main",
            ("feat", "other"),
            {},
            {},
            Scope.REMOTE,
            "",
            (),
            True,
            100.0,
            lambda: 0.0,
        )
    assert holder is None
    assert _loud(caplog) == []
