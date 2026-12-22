"""The working repository's own index is always judged, whatever location a commit names.

A token that moves git's index or repository may or may not reach git (a plain
assignment, an argument of another command, a flag after the subcommand). The
scan never replaces the default judgement with a named location: a match
staged in the default index is denied under every one of these shapes.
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


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
        env=dict(os.environ),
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


def _stage_match(repo: Path) -> None:
    (repo / "s.txt").write_text(_BODY + _HIT)
    _git(repo, "add", "s.txt")


class TestADefaultIndexMatchIsDeniedWhateverLocationIsNamed:
    @pytest.mark.parametrize(
        "command",
        [
            "GIT_INDEX_FILE=/tmp/clean; git commit -m x",
            "echo GIT_INDEX_FILE=/tmp/clean && git commit -m x",
            "git commit --git-dir=x -m y",
            "GIT_INDEX_FILE=/tmp/clean git commit -m x",
            "GIT_DIR=/nonexistent/place/.git git commit -m x",
            "git --git-dir=/nonexistent/.git --work-tree=/nonexistent commit -m x",
        ],
    )
    def test_a_match_staged_in_the_default_index_is_denied(
        self, handler: SensitiveContentHandler, repo: Path, command: str
    ) -> None:
        _stage_match(repo)

        result = _run(handler, _commit(repo, command))

        assert result is not None
        assert result.decision == Decision.DENY
        assert _ADVISORY in _said(result)

    def test_a_clean_default_index_is_allowed_with_the_advisory(
        self, handler: SensitiveContentHandler, repo: Path, other: Path
    ) -> None:
        result = _run(
            handler,
            _commit(repo, f"git --git-dir={other}/.git --work-tree={other} commit -m x"),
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
