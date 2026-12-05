"""A cd the guard cannot place is judged by what follows it, not denied alone (GitHub #406).

`echo "$(cd d/repo-a && pwd)"` and `for r in a b; do (cd d/$r && pwd); done` named
no protected path yet were denied as "could not be worked out" once the project's
link scan could not finish (a large project), while the same literal cd as a plain
statement was allowed. The cd operand and a bare command name are not paths the
shell reads; any other relative word after the move still is.

Synthetic fixtures only: the protected file is a dummy whose name is assembled
so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"

# A literal cd inside a quoted substitution is read from an unbalanced segment, whose
# target may be mis-split, so it stays a computed move: allowed only with a finished scan.
SCANNED_ONLY = [
    'echo "$(cd fx/repo-a && pwd)"',
]

ALLOWED = [
    "x=$(cd fx/repo-a && pwd); echo $x",
    "cd fx/repo-a && pwd",
    "for r in $LIST; do (cd fx/$r && pwd); done",
    "for r in $LIST; do cd fx/$r && pwd; done",
    "cd fx/$R && pwd",
]

# The words of a loop's list are what `$r` later names, so they are judged as paths:
# allowed while the link scan is complete, named in a denial once it is not.
LOOP_LISTS = [
    "for r in repo-a repo-b; do (cd fx/$r && pwd); done",
    "for r in repo-a repo-b; do cd fx/$r && pwd; done",
]

DENIED = [
    f"for r in repo-a repo-b; do (cd fx/$r && cat {_PROTECTED}); done",
    f"for r in repo-a repo-b; do (cd fx/$r && cat ../{_PROTECTED}); done",
    f'echo "$(cd fx/repo-a && cat {_PROTECTED})"',
    f'echo "$(cd fx/repo-a && cat ../{_PROTECTED})"',
    f"cd fx/$R && cat {_PROTECTED}",
    f"cd fx/$R && cat ../*/{_PROTECTED}",
    "cd fx/$R && cat *",
    "cd fx/$R && cat ./*",
    "cd fx/$R && cat dl/*",
    "cd fx/$R && cat dl/" + _PROTECTED,
    "cd fx/repo-a && cat ../dl/" + _PROTECTED,
    "cd fx/$R && cat $(echo dl)/" + _PROTECTED,
    "for r in dl; do (cd fx/$r && cat " + _PROTECTED + "); done",
    "cd fx/repo-a; cat ../dl/" + _PROTECTED,
    # PR 417 review: `key` is a link out of the project. A name that is also a command
    # name, a `$key` or a cd operand once is still a read wherever it is read in a
    # spelling the scan judges as `key` (quoted, redirected, glued).
    "cd fx/$R && key; cat key",
    'cd fx/$R && key; cat "key"',
    "cd fx/$R && key; cat 'key'",
    "cd fx/$R && key; cat <key",
    "cd fx/$R && key; cat key>/dev/null",
    'cd fx/$R && echo $key; cat "key"',
    "cd fx/$R && echo $key; wc -c <key",
    'cd fx/$R; cd key || cat "key"',
    "cd fx/$R; cd key || cat <key",
    'for key in 1; do :; done; cd fx/$R && cat "key"',
    'cd fx/$R && key; bash -c "cat key"',
    "cd fx/$R && key; xargs cat <<< key",
    "cd fx/$R && key; cat `echo key`",
    "cd fx/$R && key; cat <(cat key)",
    "cd fx/$R && key; source key",
    'echo "$(cd fx/$R && cat key)"',
    'echo "$(cd fx/$R && key; cat "key")"',
    'echo "$(cd fx/$R && key; cat <key)"',
    # A quoted body split at an operator loses its quotes: the target is mis-split, so
    # the directory it really names (a link inside it) must still be reached.
    "cd 'fx/my && dir' && cat lk",
    "echo \"$(cd 'fx/my && dir' && cat lk)\"",
    "cd 'fx/my && dir'; cat lk",
    # A here-doc body is read by the command, one name per line (`cpio -o -L` copies what
    # each link points to). An odd delimiter is not judged as a path, so a command with
    # a here-doc gets no exemption at all.
    "cd fx/$R && cpio -o -L <<'-'\nkey\n-",
    "cd fx/$R && cpio -o --dereference <<'-'\nkey\n-",
    "cd fx/$R && cpio -o -L <<'.'\nkey\n.",
    "cd fx/$R && cpio -o -L <<'--'\nkey\n--",
    "cd fx/$R && cpio -o -L <<'/'\nkey\n/",
    'cd fx/$R && cpio -o <<"-"\nkey\n-',
    "cd fx/$R && cpio -oL <<'-'\nkey\n-",
    "cd fx/$R && tar -c -h -T - <<'-'\nkey\n-",
    "cd fx/$R && tar --dereference -c -T - <<'-'\nkey\n-",
]

# Words that read nothing protected while the link scan is complete, but that the
# guard cannot place once it is not: only the unfinished scan denies them.
DENIED_UNSCANNED = [
    "cd fx/$R && cat dl",
    "cd fx/$R && cat repo-a",
    "cd fx/$R && source repo-a",
    "cd fx/$R && pwd; cat fx",
    "cd fx/$R && cat fx/repo-a; cd fx/repo-a",
    "cd fx/$R && cpio -o -L <<'-'\nkey\n-",
    "cd fx/$R && cat <<'.'\nrepo-a\n.",
]


@dataclass(frozen=True)
class Project:
    root: Path


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    base = tmp_path.resolve()
    root = base / "proj"
    (root / "fx" / "repo-a").mkdir(parents=True)
    (root / "fx" / "repo-b").mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "fx" / "dl").symlink_to(outside)
    (root / "fx" / "repo-a" / "key").symlink_to(outside / _PROTECTED)
    (root / "fx" / "my && dir").mkdir()
    (root / "fx" / "my && dir" / "lk").symlink_to(outside / _PROTECTED)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(root))
        link_index.wait_for_link_index(60.0)
        yield Project(root=root)
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.fixture(params=["scanned", "unscanned"])
def scanned_or_not(
    request: pytest.FixtureRequest, project: Project, monkeypatch: pytest.MonkeyPatch
) -> Project:
    """The project with its link scan finished, then with one that stops early (a large project)."""
    if request.param == "unscanned":
        monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
        monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


def _denial(project: Project, command: str) -> str | None:
    """The deny reason for ``command``, or None when the guard lets it through."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    if not handler.matches(hook_input):
        return None
    result = handler.handle(hook_input)
    return result.reason if result.decision is Decision.DENY else None


def _decision(project: Project, command: str) -> Decision:
    return Decision.ALLOW if _denial(project, command) is None else Decision.DENY


@pytest.mark.parametrize("command", ALLOWED)
def test_a_cd_that_reaches_no_protected_path_is_allowed(
    scanned_or_not: Project, command: str
) -> None:
    assert _denial(scanned_or_not, command) is None


def test_a_literal_cd_in_a_quoted_substitution_is_allowed_with_a_finished_scan(
    project: Project,
) -> None:
    for command in SCANNED_ONLY:
        assert _denial(project, command) is None


@pytest.mark.parametrize("command", LOOP_LISTS)
def test_a_loop_list_is_allowed_while_the_link_scan_is_complete(
    project: Project, command: str
) -> None:
    assert _denial(project, command) is None


@pytest.mark.parametrize("command", LOOP_LISTS)
def test_a_loop_list_word_is_named_when_the_link_scan_is_not_complete(
    unscanned: Project, command: str
) -> None:
    reason = _denial(unscanned, command)
    assert reason is not None
    assert "`repo-a`" in reason


@pytest.mark.parametrize("command", DENIED)
def test_a_read_after_any_cd_is_still_denied(scanned_or_not: Project, command: str) -> None:
    assert _decision(scanned_or_not, command) is Decision.DENY


@pytest.fixture()
def unscanned(project: Project, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


@pytest.mark.parametrize("command", DENIED_UNSCANNED)
def test_a_relative_word_read_after_an_unplaced_cd_is_denied(
    unscanned: Project, command: str
) -> None:
    assert _decision(unscanned, command) is Decision.DENY


def test_an_unplaced_word_is_named_in_the_denial(unscanned: Project) -> None:
    project = unscanned
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": "cd fx/$R && cat repo-a"},
        "cwd": str(project.root),
    }
    assert handler.matches(hook_input)
    reason = handler.handle(hook_input).reason
    assert reason is not None
    assert "`repo-a`" in reason
    assert "could not place" in reason
    assert "could not be worked out" not in reason


# GitHub #421: a script WRITTEN to disk holding `tar -C "${R}" evidence` was denied as
# "could not be worked out". `tar -C DIR` moves like a cd, so it is judged like one.
SCRIPT_HEAD = '#!/usr/bin/env bash\nset -euo pipefail\nR="${1:-fx/repo-a}"\n'

SCRIPT_ALLOWED = [
    'tar -cf - -C "${R}" evidence',
    'tar -cf - -C "$R" evidence',
    'tar -cf - --directory="${R}" evidence',
    'tar -cf - --directory "${R}" evidence',
    'tar -cf "${R}.tar" -C "${R}" evidence docs',
    'echo start\ntar -cf - -C "${R}" evidence\necho done',
]

SCRIPT_DENIED = [
    f"cat {_PROTECTED}",
    f"cat fx/repo-a/../../{_PROTECTED}",
    "tar -cf - -C fx/repo-a key",
    "tar -cf - --directory=fx/repo-a key",
    f'tar -cf - -C "$R" {_PROTECTED}',
    f'tar -C "$R" -cf - {_PROTECTED}',
    f'echo ok\ntar -cf - -C "${{R}}" evidence\ncat {_PROTECTED}',
    f'echo ok\ntar -cf - -C "${{R}}" evidence\ncat fx/repo-a/../../{_PROTECTED}',
]

# `key` is a link out of the project, reached through a directory computed at run time:
# only a finished link scan can place it, so an unfinished one lets the script be
# written with an advisory (the command that runs it is still judged when it runs).
SCRIPT_DENIED_WHEN_SCANNED = [
    'tar -C "$R" -cf - key',
    'tar -cf - -C "${R}" key',
    'tar -cf - --directory="${R}" key',
    'tar -cf - -C "${R}" evidence key',
]


def _script_denial(project: Project, body: str) -> str | None:
    """The deny reason for a Write of a bash script holding ``body``, or None."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(project.root / "plan" / "run.bash"),
            "content": SCRIPT_HEAD + body + "\n",
        },
        "cwd": str(project.root),
    }
    if not handler.matches(hook_input):
        return None
    result = handler.handle(hook_input)
    return result.reason if result.decision is Decision.DENY else None


@pytest.mark.parametrize("body", SCRIPT_ALLOWED)
def test_a_script_with_a_tar_directory_that_reads_nothing_protected_is_written(
    scanned_or_not: Project, body: str
) -> None:
    assert _script_denial(scanned_or_not, body) is None


@pytest.mark.parametrize("body", SCRIPT_DENIED)
def test_a_script_that_reads_a_protected_path_is_still_denied(
    scanned_or_not: Project, body: str
) -> None:
    assert _script_denial(scanned_or_not, body) is not None


@pytest.mark.parametrize("body", SCRIPT_DENIED_WHEN_SCANNED)
def test_a_link_reached_through_a_computed_tar_directory_is_denied_with_a_finished_scan(
    project: Project, body: str
) -> None:
    assert _script_denial(project, body) is not None


def test_an_unfinished_scan_allows_the_script_with_an_advisory_naming_the_word(
    unscanned: Project,
) -> None:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(unscanned.root / "plan" / "run.bash"),
            "content": SCRIPT_HEAD + 'tar -cf - -C "${R}" evidence\n',
        },
        "cwd": str(unscanned.root),
    }
    assert handler.matches(hook_input)
    result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW
    advisory = " ".join(result.context or [])
    assert "`#!/usr/bin/env`" in advisory
    assert "line 1" in advisory
    assert "link scan did not finish" in advisory


@pytest.mark.parametrize(
    "command",
    [
        'R=$X; tar -cf - -C "$R" evidence',
        'tar -cf - --directory="$R" evidence',
    ],
)
def test_the_same_tar_line_run_as_a_command_is_still_denied_with_an_unfinished_scan(
    unscanned: Project, command: str
) -> None:
    assert _decision(unscanned, command) is Decision.DENY
