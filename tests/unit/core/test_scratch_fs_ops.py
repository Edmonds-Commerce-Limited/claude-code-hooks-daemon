"""The neutral filesystem helpers the archive claim and the hold store share (#1060)."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_archive_claim, scratch_fs_ops
from claude_code_hooks_daemon.core.scratch_fs_ops import (
    ClaimRefused,
    check_name,
    rename_noreplace_between,
)


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "a\0b"])
def test_check_name_refuses_anything_but_one_plain_name(bad: str) -> None:
    with pytest.raises(ValueError, match="plain entry name"):
        check_name(bad)


def test_check_name_returns_a_plain_name() -> None:
    assert check_name("note") == "note"


def test_the_move_never_replaces(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "f").write_text("one")
    (tmp_path / "b" / "g").write_text("two")
    a_fd = os.open(tmp_path / "a", os.O_RDONLY | os.O_DIRECTORY)
    b_fd = os.open(tmp_path / "b", os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError) as raised:
            rename_noreplace_between(a_fd, "f", b_fd, "g")
        assert raised.value.errno == errno.EEXIST
        rename_noreplace_between(a_fd, "f", b_fd, "h")
    finally:
        os.close(a_fd)
        os.close(b_fd)
    assert (tmp_path / "b" / "h").read_text() == "one"


def test_without_renameat2_nothing_is_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scratch_fs_ops, "RENAMEAT2", None)
    with pytest.raises(ClaimRefused, match="unavailable"):
        rename_noreplace_between(0, "a", 0, "b")


def test_the_claim_module_still_exports_the_helpers() -> None:
    assert scratch_archive_claim.check_name is check_name
    assert scratch_archive_claim.rename_noreplace_between is rename_noreplace_between
    assert scratch_archive_claim.ClaimRefused is ClaimRefused
