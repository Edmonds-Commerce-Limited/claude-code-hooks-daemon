"""Commit-time scans cover every staged text file, whatever the diff shape.

Repository attributes and diff configuration change how git prints a diff:
whether a text file is called binary, how the file headers are prefixed, and
how added lines are laid out. None of that may change which added lines are
scanned.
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
_BODY = "".join(f"line number {i} of the original file\n" for i in range(10))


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
    (root / "README.md").write_text("# repo\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return root


@pytest.fixture()
def handler() -> SensitiveContentHandler:
    gate = SensitiveContentHandler()
    gate._public_patterns = [_PATTERN]
    return gate


def _commit(repo: Path, command: str = "git commit -m x", cwd: Path | None = None) -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd or repo),
    }


def _stage(repo: Path, relpath: str, content: str | bytes) -> None:
    path = repo / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content)
    _git(repo, "add", relpath)


class TestAttributeForcedBinaryIsStillScanned:
    @pytest.mark.parametrize("attribute", ["-diff", "binary"])
    def test_attributes_staged_in_the_same_commit_do_not_hide_the_file(
        self, handler: SensitiveContentHandler, repo: Path, attribute: str
    ) -> None:
        _stage(repo, ".gitattributes", f"s.txt {attribute}\n")
        _stage(repo, "s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize("attribute", ["-diff", "binary"])
    def test_attributes_committed_earlier_do_not_hide_the_file(
        self, handler: SensitiveContentHandler, repo: Path, attribute: str
    ) -> None:
        _stage(repo, ".gitattributes", f"s.txt {attribute}\n")
        _git(repo, "commit", "-q", "-m", "attrs")
        _stage(repo, "s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_commit_all_is_not_hidden_by_an_attribute_either(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, ".gitattributes", "s.txt -diff\n")
        _stage(repo, "s.txt", _BODY)
        _git(repo, "commit", "-q", "-m", "attrs and file")
        (repo / "s.txt").write_text(_BODY + _HIT)

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.DENY

    def test_a_real_binary_blob_is_still_skipped(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "blob.bin", b"\x00\x01\x02" * 100 + b"PROBE-MARKER-7\x00")

        assert handler.handle(_commit(repo)).decision == Decision.ALLOW

    def test_a_real_binary_blob_is_still_skipped_on_commit_all(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "blob.bin", b"\x00\x01\x02" * 100)
        _git(repo, "commit", "-q", "-m", "blob")
        (repo / "blob.bin").write_bytes(b"\x00\x01\x02" * 100 + b"PROBE-MARKER-7\x00")

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.ALLOW


class TestDiffPrefixConfigDoesNotChangeWhatIsScanned:
    @pytest.mark.parametrize(
        ("key", "value"),
        [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true")],
    )
    def test_a_staged_file_is_scanned_under_any_prefix_setting(
        self, handler: SensitiveContentHandler, repo: Path, key: str, value: str
    ) -> None:
        _git(repo, "config", key, value)
        _stage(repo, "s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize(
        ("key", "value"),
        [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true")],
    )
    def test_commit_all_is_scanned_under_any_prefix_setting(
        self, handler: SensitiveContentHandler, repo: Path, key: str, value: str
    ) -> None:
        _stage(repo, "s.txt", _BODY)
        _git(repo, "commit", "-q", "-m", "file")
        _git(repo, "config", key, value)
        (repo / "s.txt").write_text(_BODY + _HIT)

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.DENY

    def test_a_file_under_a_directory_named_b_is_scanned_without_a_prefix(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.noprefix", "true")
        _stage(repo, "b/s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("diff.algorithm", "patience"),
            ("diff.algorithm", "histogram"),
            ("diff.indentHeuristic", "false"),
            ("diff.suppressBlankEmpty", "true"),
            ("diff.context", "5"),
            ("diff.interHunkContext", "9"),
            ("color.diff", "always"),
            ("color.ui", "always"),
            ("diff.relative", "true"),
            ("core.quotePath", "false"),
        ],
    )
    def test_other_diff_settings_do_not_change_the_scan(
        self, handler: SensitiveContentHandler, repo: Path, key: str, value: str
    ) -> None:
        _git(repo, "config", key, value)
        _stage(repo, "sub/s.txt", _BODY + _HIT)

        result = handler.handle(_commit(repo, cwd=repo / "sub"))

        assert result.decision == Decision.DENY


class TestAddedLinesAreNeverReadAsDiffStructure:
    def test_an_added_line_shaped_like_a_file_header_does_not_redirect_the_scan(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "s.txt", "++ b/other.txt\n" + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_line_separator_inside_an_added_line_does_not_split_it(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "s.txt", "harmless\x0cPROBE-MARKER-42\n")

        assert handler.handle(_commit(repo)).decision == Decision.DENY
