"""remote_reflog_created: a remote-tracking ref's first recorded time, or None (#797)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_reflog import remote_reflog_created

_REMOTE = "origin"
_NAME = "ci/topic"
_STAMP = 1765930000
_ZERO = "0" * 40
_TIP = "a" * 40
_LOGGER = "claude_code_hooks_daemon.core.branch_reflog"


def _own_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The records this module logged, whatever else logs while the test runs."""
    return [record for record in caplog.records if record.name == _LOGGER]


def _reflog(common_dir: Path) -> Path:
    path = common_dir / "logs" / "refs" / "remotes" / _REMOTE / _NAME
    path.parent.mkdir(parents=True)
    return path


def test_a_missing_reflog_is_none_without_a_log_record(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger=_LOGGER):
        assert remote_reflog_created(tmp_path, _REMOTE, _NAME) is None
    assert _own_records(caplog) == []


def test_the_first_entry_gives_the_time(tmp_path: Path) -> None:
    _reflog(tmp_path).write_text(
        f"{_ZERO} {_TIP} Dev <dev@example.invalid> {_STAMP} +0000\tupdate by push\n"
        f"{_TIP} {_ZERO} Dev <dev@example.invalid> {_STAMP + 99} +0000\tupdate by push\n",
        encoding="utf-8",
    )
    assert remote_reflog_created(tmp_path, _REMOTE, _NAME) == _STAMP


def test_a_clone_only_reflog_is_none(tmp_path: Path) -> None:
    _reflog(tmp_path).write_text(
        f"{_ZERO} {_TIP} Dev <dev@example.invalid> {_STAMP} +0000\tclone: from /srv/origin.git\n",
        encoding="utf-8",
    )
    assert remote_reflog_created(tmp_path, _REMOTE, _NAME) is None


def test_a_clone_entry_then_a_push_gives_the_push_time(tmp_path: Path) -> None:
    _reflog(tmp_path).write_text(
        f"{_ZERO} {_TIP} Dev <dev@example.invalid> {_STAMP} +0000\tclone: from /srv/origin.git\n"
        f"{_TIP} {_TIP} Dev <dev@example.invalid> {_STAMP + 50} +0000\tupdate by push\n",
        encoding="utf-8",
    )
    assert remote_reflog_created(tmp_path, _REMOTE, _NAME) == _STAMP + 50


def test_a_first_line_that_is_not_an_entry_is_none(tmp_path: Path) -> None:
    _reflog(tmp_path).write_text("not a reflog line\n", encoding="utf-8")
    assert remote_reflog_created(tmp_path, _REMOTE, _NAME) is None


def test_an_unreadable_reflog_is_none_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _reflog(tmp_path).write_bytes(b"\xff\xfe\xfa not utf-8\n")
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        assert remote_reflog_created(tmp_path, _REMOTE, _NAME) is None
    own = _own_records(caplog)
    assert len(own) == 1
    assert "remote-tracking reflog" in own[0].getMessage()
