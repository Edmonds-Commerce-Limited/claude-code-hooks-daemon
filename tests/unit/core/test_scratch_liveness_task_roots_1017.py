"""Where #1017 looks for task output, and what it says when a task file cannot be read.

Claude Code's documented temp base on Linux is ``os.tmpdir()``, which honours
``$TMPDIR``; ``CLAUDE_CODE_TMPDIR`` overrides it, and ``/claude-<uid>`` is appended.
:func:`tempfile.gettempdir` is the Python counterpart. A doubt about a task file
still holds the record; each such doubt is now logged at warning, so a hold that
outlives its task can be traced to its cause.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_liveness
from claude_code_hooks_daemon.core.scratch_liveness import (
    default_task_output_roots,
    read_background_records,
)

_NOW = 2_000_000_000.0
_SESSION = "00000000-0000-0000-0000-000000000000"
_TASK = "b00000000"
_COMMAND = "bin/hooks-daemon scratch new x && make -C untracked/scratch/x"
_EXITED = "44 passed in 3.1s\n\n[exited with code 0]\n"
_LOGGER = scratch_liveness.__name__


@pytest.fixture
def fresh_tempdir(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make :func:`tempfile.gettempdir` read the environment again, then restore it."""
    monkeypatch.setattr(tempfile, "tempdir", None)
    yield


class TestTheRootsFollowClaudeCodesTempBase:
    def test_tmpdir_is_the_base_when_no_override_is_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_tempdir: None
    ) -> None:
        monkeypatch.delenv("CLAUDE_CODE_TMPDIR", raising=False)
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        assert default_task_output_roots() == (tmp_path / f"claude-{os.getuid()}",)

    def test_the_override_comes_first(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_tempdir: None
    ) -> None:
        override = tmp_path / "override"
        monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(override))
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        assert default_task_output_roots() == (
            override / f"claude-{os.getuid()}",
            tmp_path / f"claude-{os.getuid()}",
        )

    def test_one_base_named_twice_is_one_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_tempdir: None
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path))
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        assert default_task_output_roots() == (tmp_path / f"claude-{os.getuid()}",)


def _record(state: Path) -> None:
    record = {
        "command": _COMMAND,
        "session_id": _SESSION,
        "background_task_id": _TASK,
        "run_in_background": True,
        "recorded_at": _NOW - 60,
    }
    state.write_text(json.dumps(record) + "\n")


def _task_file(root: Path) -> Path:
    path = root / "-workspace" / _SESSION / "tasks" / f"{_TASK}.output"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _held(state: Path, root: Path) -> tuple[str, ...]:
    records = read_background_records(state, now=_NOW, max_age_hours=24, task_output_roots=(root,))
    assert not records.error, records.error
    return (*records.commands, *records.finished)


def _warned(caplog: pytest.LogCaptureFixture, words: str) -> bool:
    return any(
        record.name == _LOGGER and record.levelno >= logging.WARNING and words in record.message
        for record in caplog.records
    )


class TestADoubtAboutATaskFileHoldsAndWarns:
    def test_an_output_file_that_is_not_utf8(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_bytes(b"\xff\xfe\n[exited with code 0]\n")
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            assert _held(state, tmp_path / "root") == (_COMMAND,)
        assert _warned(caplog, "is not UTF-8")

    def test_an_output_file_that_cannot_be_opened(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        real = tmp_path / "real.output"
        real.write_text(_EXITED)
        _task_file(tmp_path / "root").symlink_to(real)  # never opened through a link
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            assert _held(state, tmp_path / "root") == (_COMMAND,)
        assert _warned(caplog, "could not be opened")

    def test_a_root_that_cannot_be_listed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        state = tmp_path / "bg.jsonl"
        _record(state)
        _task_file(tmp_path / "root").write_text(_EXITED)

        def _refused(_path: object) -> Iterator[os.DirEntry[str]]:
            raise PermissionError("listing refused")

        monkeypatch.setattr(scratch_liveness.os, "scandir", _refused)
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            assert _held(state, tmp_path / "root") == (_COMMAND,)
        assert _warned(caplog, "could not be listed")
