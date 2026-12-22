"""Commit-time scans cover renamed files.

git's default rename detection reports a renamed-and-edited file with status
``R``; its added lines must be scanned exactly like any other addition.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)
from claude_code_hooks_daemon.utils import secret_redaction as sr

_PATTERN = {"name": "probe-marker", "pattern": "PROBE-MARKER-[0-9]+", "description": "d"}
_HIT = "this line carries PROBE-MARKER-42\n"
_BODY = "".join(f"line number {i} of the original file\n" for i in range(40))


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()
    yield
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "probe@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "old.txt").write_text(_BODY)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return root


@pytest.fixture()
def handler() -> SensitiveContentHandler:
    gate = SensitiveContentHandler()
    gate._public_patterns = [_PATTERN]
    return gate


def _commit(repo: Path, command: str = "git commit -m x") -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}


def _rename_and_edit(repo: Path, old: str = "old.txt", new: str = "new.txt") -> None:
    _git(repo, "mv", old, new)
    (repo / new).write_text((repo / new).read_text() + _HIT)
    _git(repo, "add", new)


class TestRenamedFilesAreScanned:
    def test_a_renamed_and_edited_file_is_denied(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _rename_and_edit(repo)

        result = handler.handle(_commit(repo))

        assert result.decision == Decision.DENY
        assert "probe-marker" in (result.reason or "")

    def test_the_same_edit_without_a_rename_is_denied_too(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "old.txt").write_text(_BODY + _HIT)
        _git(repo, "add", "old.txt")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_an_unchanged_rename_is_allowed(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "mv", "old.txt", "new.txt")

        assert handler.matches(_commit(repo)) is False

    def test_commit_all_with_a_rename_and_an_unstaged_edit_is_denied(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "mv", "old.txt", "new.txt")
        (repo / "new.txt").write_text(_BODY + _HIT)

        result = handler.handle(_commit(repo, "git commit -a -m x"))

        assert result.decision == Decision.DENY

    def test_a_repo_local_renames_true_setting_changes_nothing(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.renames", "true")
        _rename_and_edit(repo)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_repo_local_copies_setting_still_scans_the_destination(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.renames", "copies")
        _rename_and_edit(repo)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_copy_beside_a_modified_source_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.renames", "copies")
        (repo / "old.txt").write_text(_BODY + "touched\n")
        (repo / "copy.txt").write_text(_BODY + _HIT)
        _git(repo, "add", "-A")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_rename_that_also_changes_the_mode_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "mv", "old.txt", "new.txt")
        (repo / "new.txt").write_text(_BODY + _HIT)
        (repo / "new.txt").chmod(0o755)
        _git(repo, "add", "new.txt")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_two_renames_in_one_commit_are_both_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "second.txt").write_text("".join(f"second {i} body\n" for i in range(40)))
        _git(repo, "add", "second.txt")
        _git(repo, "commit", "-q", "-m", "second")
        _git(repo, "mv", "old.txt", "new_a.txt")
        _rename_and_edit(repo, "second.txt", "new_b.txt")

        result = handler.handle(_commit(repo))

        assert result.decision == Decision.DENY
        assert "new_b.txt" in (result.reason or "")

    def test_a_textconv_driver_does_not_change_what_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.hide.textconv", "echo clean")
        (repo / ".gitattributes").write_text("*.txt diff=hide\n")
        (repo / "old.txt").write_text(_BODY + _HIT)
        _git(repo, "add", "old.txt")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_an_external_diff_driver_does_not_change_what_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.external", "true")
        (repo / "old.txt").write_text(_BODY + _HIT)
        _git(repo, "add", "old.txt")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_an_empty_file_renamed_is_allowed_without_a_crash(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "empty.txt").write_text("")
        _git(repo, "add", "empty.txt")
        _git(repo, "commit", "-q", "-m", "empty")
        _git(repo, "mv", "empty.txt", "renamed_empty.txt")

        assert handler.matches(_commit(repo)) is False

    def test_a_binary_file_renamed_and_edited_has_its_added_bytes_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        blob = b"\x00\x01\x02" * 300
        (repo / "blob.bin").write_bytes(blob)
        _git(repo, "add", "blob.bin")
        _git(repo, "commit", "-q", "-m", "blob")
        _git(repo, "mv", "blob.bin", "blob2.bin")
        (repo / "blob2.bin").write_bytes(blob + b"PROBE-MARKER-7\x00")
        _git(repo, "add", "blob2.bin")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_binary_file_renamed_unchanged_is_allowed_without_a_crash(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "blob.bin").write_bytes(b"\x00\x01\x02" * 300)
        _git(repo, "add", "blob.bin")
        _git(repo, "commit", "-q", "-m", "blob")
        _git(repo, "mv", "blob.bin", "blob2.bin")

        assert handler.handle(_commit(repo)).decision == Decision.ALLOW
