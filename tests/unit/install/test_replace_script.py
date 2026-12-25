"""``replace_script``: a deployed script is swapped for a complete new file (GitHub #1049)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from claude_code_hooks_daemon.install.replace_script import replace_script


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_a_new_script_is_executable_whatever_the_umask(tmp_path: Path) -> None:
    target = tmp_path / "hooks" / "stop"
    before = os.umask(0o077)
    try:
        replace_script(target, "echo new\n")
    finally:
        os.umask(before)
    assert target.read_text() == "echo new\n"
    assert _mode(target) == 0o755


@pytest.mark.parametrize(("old", "new"), [(0o644, 0o755), (0o775, 0o775)])
def test_an_existing_script_keeps_its_mode_and_gains_the_execute_bits(
    tmp_path: Path, old: int, new: int
) -> None:
    target = tmp_path / "stop"
    target.write_text("echo old\n")
    target.chmod(old)
    held = tmp_path / "held"
    os.link(target, held)
    replace_script(target, "echo new\n")
    assert (target.read_text(), held.read_text()) == ("echo new\n", "echo old\n")
    assert _mode(target) == new


def test_a_document_beside_the_hooks_does_not_become_executable(tmp_path: Path) -> None:
    target = tmp_path / "README.md"
    target.write_text("old\n")
    target.chmod(0o644)
    replace_script(target, "new\n", make_executable=False)
    assert _mode(target) == 0o644


def test_a_link_is_followed(tmp_path: Path) -> None:
    real = tmp_path / "shared"
    real.write_text("echo old\n")
    link = tmp_path / "stop"
    link.symlink_to(real)
    replace_script(link, "echo new\n")
    assert link.is_symlink()
    assert real.read_text() == "echo new\n"


def test_a_failure_leaves_the_old_script_and_no_other_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "stop"
    target.write_text("echo old\n")

    def refuse(self: Path, to: Path) -> Path:
        raise PermissionError(f"{self} to {to}")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(PermissionError):
        replace_script(target, "echo new\n")
    assert [(entry.name, entry.read_text()) for entry in tmp_path.iterdir()] == [
        ("stop", "echo old\n")
    ]


@pytest.mark.parametrize(("user", "handed_over"), [(0, True), (1000, False)])
def test_root_gives_the_new_script_to_the_owner_of_the_old_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, user: int, handed_over: bool
) -> None:
    target = tmp_path / "stop"
    target.write_text("echo old\n")
    old = target.stat()
    given: list[tuple[str, int, int]] = []

    def chown(path: Path, uid: int, gid: int) -> None:
        given.append((path.read_text(), uid, gid))

    monkeypatch.setattr(os, "geteuid", lambda: user)
    monkeypatch.setattr(os, "chown", chown)
    replace_script(target, "echo new\n")
    assert given == ([("echo new\n", old.st_uid, old.st_gid)] if handed_over else [])
    assert target.read_text() == "echo new\n"
