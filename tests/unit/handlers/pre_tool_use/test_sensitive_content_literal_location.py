"""A location named by a literal on the command line is the one the scan reads.

``GIT_INDEX_FILE``, ``GIT_DIR``, ``GIT_WORK_TREE``, ``--git-dir`` and
``--work-tree`` change what a commit records. When the value is a literal, the
commit-time scan covers what the commit records there, resolved from the
directory the commit runs in, exactly as git would.
"""

from __future__ import annotations

import os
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
_ADVISORY = "alternate git location"


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()
    yield
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
        env={**os.environ, **env} if env else None,
    )


def _make_repo(root: Path) -> Path:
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
def repo(tmp_path: Path) -> Path:
    return _make_repo(tmp_path / "repo")


@pytest.fixture()
def other(tmp_path: Path) -> Path:
    root = _make_repo(tmp_path / "other")
    (root / "s.txt").write_text(_BODY + _HIT)
    _git(root, "add", "s.txt")
    return root


@pytest.fixture()
def handler() -> SensitiveContentHandler:
    gate = SensitiveContentHandler()
    gate._public_patterns = [_PATTERN]
    return gate


def _commit(repo: Path, command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}


def _said(result: Any) -> str:
    return "\n".join([result.reason or "", *(result.context or [])])


def _run(handler: SensitiveContentHandler, hook_input: dict[str, Any]) -> Any:
    """Dispatch as the daemon does: ``matches`` first, ``handle`` only when it matched."""
    if not handler.matches(hook_input):
        return None
    return handler.handle(hook_input)


def _alternate_index_with_match(repo: Path, index: Path) -> None:
    _git(repo, "read-tree", "HEAD", env={"GIT_INDEX_FILE": str(index)})
    (repo / "s.txt").write_text(_BODY + _HIT)
    _git(repo, "add", "s.txt", env={"GIT_INDEX_FILE": str(index)})


class TestALiteralLocationIsWhatTheScanReads:
    def test_a_literal_index_file_holding_a_match_is_denied(
        self, handler: SensitiveContentHandler, repo: Path, tmp_path: Path
    ) -> None:
        alternate = tmp_path / "scratch.index"
        _alternate_index_with_match(repo, alternate)

        result = _run(handler, _commit(repo, f"GIT_INDEX_FILE={alternate} git commit -m x"))

        assert result is not None
        assert result.decision == Decision.DENY

    def test_a_relative_index_file_is_read_from_the_commit_directory(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _alternate_index_with_match(repo, repo / "scratch.index")

        result = _run(handler, _commit(repo, "GIT_INDEX_FILE=scratch.index git commit -m x"))

        assert result is not None
        assert result.decision == Decision.DENY

    def test_a_git_dir_and_work_tree_pair_is_denied_for_a_match_staged_there(
        self, handler: SensitiveContentHandler, repo: Path, other: Path
    ) -> None:
        command = f"git --git-dir={other}/.git --work-tree={other} commit -m x"

        result = _run(handler, _commit(repo, command))

        assert result is not None
        assert result.decision == Decision.DENY

    def test_the_git_dir_environment_variable_is_denied_for_a_match_staged_there(
        self, handler: SensitiveContentHandler, repo: Path, other: Path
    ) -> None:
        result = _run(handler, _commit(repo, f"GIT_DIR={other}/.git git commit -m x"))

        assert result is not None
        assert result.decision == Decision.DENY

    def test_a_literal_pointing_at_a_clean_place_does_not_deny_a_match_staged_here(
        self, handler: SensitiveContentHandler, repo: Path, tmp_path: Path
    ) -> None:
        clean = _make_repo(tmp_path / "clean")
        (repo / "s.txt").write_text(_BODY + _HIT)
        _git(repo, "add", "s.txt")

        result = _run(
            handler,
            _commit(repo, f"git --git-dir={clean}/.git --work-tree={clean} commit -m x"),
        )

        assert result is not None
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in _said(result)

    def test_dash_c_into_another_repository_stays_judged(
        self, handler: SensitiveContentHandler, repo: Path, other: Path
    ) -> None:
        result = _run(handler, _commit(repo, f"git -C {other} commit -m x"))

        assert result is not None
        assert result.decision == Decision.DENY

    def test_an_unreachable_literal_location_allows_with_the_advisory(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "s.txt").write_text(_BODY + _HIT)
        _git(repo, "add", "s.txt")

        result = _run(handler, _commit(repo, "GIT_DIR=/nonexistent/place/.git git commit -m x"))

        assert result is not None
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in _said(result)
