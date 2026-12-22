"""Commit-time scans cover every staged text file, wherever the commit names its location.

A commit prefixed with a token that moves git's index or repository is still
judged, from the place it runs in, exactly as one without it. When the value is
a literal on the command line the scan reads what the commit records there. A
value the shell computes cannot be read, so the commit is judged from where it
runs and an advisory says that may not be what the commit records.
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


def _commit(repo: Path, command: str, cwd: Path | None = None) -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd or repo),
    }


def _stage(repo: Path) -> None:
    (repo / "s.txt").write_text(_BODY + _HIT)
    _git(repo, "add", "s.txt")


def _said(result: Any) -> str:
    return "\n".join([result.reason or "", *(result.context or [])])


def _run(handler: SensitiveContentHandler, hook_input: dict[str, Any]) -> Any:
    """Dispatch as the daemon does: ``matches`` first, ``handle`` only when it matched."""
    if not handler.matches(hook_input):
        return None
    return handler.handle(hook_input)


_NO_OP_PREFIXES = [
    "GIT_OBJECT_DIRECTORY={repo}/.git/objects git commit -m x",
    "GIT_OBJECT_DIRECTORY=.git/objects git commit -m x",
    "GIT_DIR={repo}/.git git commit -m x",
    "GIT_DIR=.git git commit -m x",
    "GIT_WORK_TREE={repo} git commit -m x",
    "GIT_WORK_TREE=. git commit -m x",
    "GIT_COMMON_DIR={repo}/.git git commit -m x",
    "git -c core.worktree={repo} commit -m x",
]


class TestANoOpLocationPrefixDoesNotTurnTheScanOff:
    @pytest.mark.parametrize("template", _NO_OP_PREFIXES)
    def test_a_staged_match_is_denied_and_the_advisory_is_added(
        self, handler: SensitiveContentHandler, repo: Path, template: str
    ) -> None:
        _stage(repo)

        result = _run(handler, _commit(repo, template.format(repo=repo)))

        assert result is not None
        assert result.decision == Decision.DENY
        assert _ADVISORY in _said(result)

    @pytest.mark.parametrize("template", _NO_OP_PREFIXES)
    def test_a_clean_commit_is_allowed_with_the_advisory(
        self, handler: SensitiveContentHandler, repo: Path, template: str
    ) -> None:
        result = _run(handler, _commit(repo, template.format(repo=repo)))

        assert result is not None
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in _said(result)

    def test_an_unrelated_config_override_carries_no_advisory(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo)

        result = _run(handler, _commit(repo, "git -c user.name=x commit -m x"))

        assert result is not None
        assert result.decision == Decision.DENY
        assert _ADVISORY not in _said(result)


_CONFIG_FORMS = [
    "git --config-env=core.worktree=SOME_ENV commit -m x",
    "git --config-env core.worktree=SOME_ENV commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.worktree GIT_CONFIG_VALUE_0={repo} git commit -m x",
    "GIT_CONFIG_PARAMETERS=\"'core.worktree={repo}'\" git commit -m x",
]


class TestConfigThatMovesTheWorkTreeIsAdvisoryOnly:
    @pytest.mark.parametrize("template", _CONFIG_FORMS)
    def test_the_advisory_appears_on_a_clean_commit(
        self, handler: SensitiveContentHandler, repo: Path, template: str
    ) -> None:
        result = _run(handler, _commit(repo, template.format(repo=repo)))

        assert result is not None
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in _said(result)

    @pytest.mark.parametrize("template", _CONFIG_FORMS)
    def test_a_staged_match_is_still_denied_with_the_advisory(
        self, handler: SensitiveContentHandler, repo: Path, template: str
    ) -> None:
        _stage(repo)

        result = _run(handler, _commit(repo, template.format(repo=repo)))

        assert result is not None
        assert result.decision == Decision.DENY
        assert _ADVISORY in _said(result)


class TestAShellComputedValueIsJudgedFromWhereTheCommitRuns:
    @pytest.mark.parametrize(
        "command",
        [
            "GIT_INDEX_FILE=$SOME_INDEX git commit -m x",
            "GIT_DIR=$(pwd)/.git git commit -m x",
            "GIT_WORK_TREE=`pwd` git commit -m x",
            "GIT_DIR=.g* git commit -m x",
        ],
    )
    def test_the_cwd_judgement_denies_and_the_advisory_is_added(
        self, handler: SensitiveContentHandler, repo: Path, command: str
    ) -> None:
        _stage(repo)

        result = _run(handler, _commit(repo, command))

        assert result is not None
        assert result.decision == Decision.DENY
        assert _ADVISORY in _said(result)

    def test_a_clean_commit_is_allowed_with_the_advisory(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        result = _run(handler, _commit(repo, "GIT_INDEX_FILE=$SOME_INDEX git commit -m x"))

        assert result is not None
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in _said(result)


