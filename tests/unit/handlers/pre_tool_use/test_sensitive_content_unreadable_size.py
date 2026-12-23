"""A size that cannot be read counts as one byte and the failure is logged with its cause."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
    _ScanPass,
)

_WORKING_TREE_PASS = _ScanPass(target="HEAD")
_HANDLER_LOGGER = "claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content"


def test_an_unreadable_working_tree_size_counts_as_one_byte_and_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    size = SensitiveContentHandler._binary_looking_size(tmp_path, _WORKING_TREE_PASS, "gone.bin")
    assert size == 1
    record = next(r for r in caplog.records if "gone.bin" in r.getMessage())
    assert record.levelno == logging.INFO
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], FileNotFoundError)


def test_a_readable_working_tree_size_is_returned_unlogged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "ok.bin").write_bytes(b"12345")
    caplog.set_level(logging.DEBUG)
    size = SensitiveContentHandler._binary_looking_size(tmp_path, _WORKING_TREE_PASS, "ok.bin")
    assert size == 5
    assert not [r for r in caplog.records if r.name == _HANDLER_LOGGER]
