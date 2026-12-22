"""The commit-time scans deny everything the released line denied.

``LINE_DENIES`` records, per row and gate, whether the released line's gate
denied the commit. The rows run again here against the current gates, and a
row the line denied must still be denied. A row the line allowed may be denied
now: that is the scans covering more, and is not asserted either way.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.remote_docs_commit_gate import (
    RemoteDocsCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import (
    StagedLintGateHandler,
)
from claude_code_hooks_daemon.utils import secret_redaction as sr

GATES = ("sensitive_content", "staged_lint_gate", "remote_docs_commit_gate")
_PATTERN = {"name": "probe-marker", "pattern": "PROBE-MARKER-[0-9]+", "description": "d"}
_HIT = "this line carries PROBE-MARKER-42\n"
_BODY = "".join(f"# line number {i} of the original file\n" for i in range(12))
_BROKEN = "def broken(\n"
_DOC = "remote-docs/example.com"

_SCENARIOS = ("plain", "renamed", "renamed_edited", "worktree_edit")

#: (row id, scenario, command template, where the hook runs: "repo" or "away")
_PLAIN_COMMANDS: tuple[tuple[str, str], ...] = (
    ("bare", "git commit -m x"),
    ("env-prefix", "FOO=1 git commit -m x"),
    ("dash-C", "git -C {repo} commit -m x"),
    ("cd", "cd {repo} && git commit -m x"),
)
_TOKEN_COMMANDS: tuple[tuple[str, str], ...] = (
    ("GIT_INDEX_FILE", "GIT_INDEX_FILE={repo}/.git/index git commit -m x"),
    ("GIT_INDEX_FILE-missing", "GIT_INDEX_FILE=/nonexistent/idx git commit -m x"),
    ("GIT_DIR", "GIT_DIR={repo}/.git git commit -m x"),
    ("GIT_WORK_TREE", "GIT_WORK_TREE={repo} git commit -m x"),
    ("GIT_COMMON_DIR", "GIT_COMMON_DIR={repo}/.git git commit -m x"),
    ("GIT_OBJECT_DIRECTORY", "GIT_OBJECT_DIRECTORY={repo}/.git/objects git commit -m x"),
    ("--git-dir", "git --git-dir={repo}/.git commit -m x"),
    ("--work-tree", "git --work-tree={repo} commit -m x"),
    ("-c core.worktree", "git -c core.worktree={repo} commit -m x"),
    ("--config-env", "git --config-env=core.worktree=SOME_ENV commit -m x"),
    (
        "GIT_CONFIG_*",
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.worktree GIT_CONFIG_VALUE_0={repo} "
        "git commit -m x",
    ),
    ("unseen-assignment", "GIT_INDEX_FILE=/tmp/clean; git commit -m x"),
    ("echoed-assignment", "echo GIT_INDEX_FILE=/tmp/clean && git commit -m x"),
    ("flag-after-subcommand", "git commit --git-dir=x -m y"),
)


def _build_rows() -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for scenario in _SCENARIOS:
        for name, command in _PLAIN_COMMANDS:
            template = command.replace("commit -m", "commit -a -m")
            rows.append(
                (
                    f"{scenario}/{name}",
                    scenario,
                    template if scenario == "worktree_edit" else command,
                )
            )
    for scenario in ("plain", "renamed"):
        for name, command in _TOKEN_COMMANDS:
            rows.append((f"{scenario}/{name}", scenario, command))
    return rows


ROWS = _build_rows()

#: Whether the released line's gate denied the row, filled from a run of the
#: same rows against ``origin/release/3.80.16``.
_ALL_GATES = frozenset(GATES)
_LINT_AND_DOCS = frozenset({"staged_lint_gate", "remote_docs_commit_gate"})
_LINE_DENYING_GATES: dict[str, frozenset[str]] = {
    "plain/bare": _ALL_GATES,
    "plain/env-prefix": _ALL_GATES,
    "plain/dash-C": _LINT_AND_DOCS,
    "plain/cd": _LINT_AND_DOCS,
    "worktree_edit/bare": frozenset({"sensitive_content"}),
    "worktree_edit/env-prefix": frozenset({"sensitive_content"}),
    **{f"plain/{name}": _ALL_GATES for name, _ in _TOKEN_COMMANDS},
}
LINE_DENIES: dict[str, dict[str, bool]] = {
    row: {gate: gate in _LINE_DENYING_GATES.get(row, frozenset()) for gate in GATES}
    for row, _, _ in ROWS
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
        env=dict(os.environ),
    )


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _make_repo(root: Path, scenario: str) -> None:
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "probe@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "commit.gpgsign", "false")
    _write(root, "README.md", "# repo\n")
    if scenario in ("renamed", "renamed_edited"):
        _write(root, "old.txt", _BODY + _HIT)
        _write(root, "old.py", _BODY + _BROKEN)
        _write(root, f"{_DOC}/old.md", _BODY + "prose without provenance\n")
    if scenario == "worktree_edit":
        _write(root, "t.txt", _BODY)
        _write(root, "t.py", _BODY)
        _write(root, f"{_DOC}/t.md", _BODY)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    if scenario == "plain":
        _write(root, "s.txt", _BODY + _HIT)
        _write(root, "bad.py", _BROKEN)
        _write(root, f"{_DOC}/bad.md", "prose without provenance\n")
        _git(root, "add", "-A")
    if scenario in ("renamed", "renamed_edited"):
        _git(root, "mv", "old.txt", "new.txt")
        _git(root, "mv", "old.py", "new.py")
        _git(root, "mv", f"{_DOC}/old.md", f"{_DOC}/new.md")
        if scenario == "renamed_edited":
            for rel in ("new.txt", "new.py", f"{_DOC}/new.md"):
                with (root / rel).open("a") as handle:
                    handle.write("# edited\n")
        _git(root, "add", "-A")
    if scenario == "worktree_edit":
        with (root / "t.txt").open("a") as handle:
            handle.write(_HIT)
        _write(root, "t.py", _BODY + _BROKEN)
        _write(root, f"{_DOC}/t.md", "prose without provenance\n")


def run_row(tmp: Path, scenario: str, command: str) -> dict[str, bool]:
    """Whether each gate denies ``command`` run against a repo staged as ``scenario``."""
    repo = tmp / "repo"
    away = tmp / "away"
    away.mkdir()
    _make_repo(repo, scenario)
    command = command.format(repo=repo)
    cwd = away if command.startswith(("cd ", "git -C ")) else repo
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }

    sensitive = SensitiveContentHandler()
    sensitive._public_patterns = [_PATTERN]
    lint = StagedLintGateHandler()
    lint._mode = "block"
    docs = RemoteDocsCommitGateHandler()
    docs.project_root_reader = lambda: repo
    target = (
        "claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate."
        "ProjectContext.project_root"
    )
    verdicts: dict[str, bool] = {}
    for gate, handler in zip(GATES, (sensitive, lint, docs), strict=True):
        with patch(target, return_value=repo):
            result = handler.handle(hook_input) if handler.matches(hook_input) else None
        verdicts[gate] = result is not None and result.decision == Decision.DENY
    return verdicts


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()
    yield
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()


@pytest.mark.parametrize(("row", "scenario", "command"), ROWS, ids=[row[0] for row in ROWS])
def test_everything_the_line_denied_is_still_denied(
    tmp_path: Path, row: str, scenario: str, command: str
) -> None:
    verdicts = run_row(tmp_path, scenario, command)

    regressions = [
        gate for gate in GATES if LINE_DENIES.get(row, {}).get(gate, False) and not verdicts[gate]
    ]
    assert regressions == []
