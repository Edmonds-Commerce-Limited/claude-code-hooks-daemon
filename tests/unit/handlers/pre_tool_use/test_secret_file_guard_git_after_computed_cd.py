"""A git command that reads no tree is not a reader after a computed cd (Plan 00623).

After a move the guard cannot place (`cd -`), any command that could read a
tree is a doubt and warns. Only `git grep` recurses a tree; `git commit` and
`git status` read the index and lstat the work tree, never through a link, so
they pass without a warning (playbook probes #350/#351).

A subcommand the guard cannot read literally (an expansion, a `-c` that may
define an alias or move the work tree) stays a possible reader.

Synthetic fixtures only: the protected file is a dummy outside the project,
its name assembled so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project
from tests.link_scan_stops import stop_on_unlisted
from tests.not_judged import warning_for

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import (
    link_index,
    path_exclusion,
    protected_file_index,
    recursive_search,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanError,
    ResolutionFailedError,
)

_PROTECTED = "id_" + "rsa"

NOT_READERS = [
    "cd - && git commit -m acceptance -- no-such-acceptance-path",
    "cd - && git status",
    "cd - && git commit -am 'a message'",
    "cd - && git commit -a -q --message=done",
    "cd - && git --no-pager status --short",
    "cd - && git status --porcelain=v2 -z -b",
]

# Review 3 (Plan 00623): each of these printed the dummy in real bash once the
# literal-option check allowed it. An option word the guard cannot read
# literally may expand to `-v`; a config git reads from the environment, the
# landing repository or the home directory can make a dry run or an editor
# print the diff, so a commit is trusted only with a literal message and no
# dry-run, editor or verbose option, and only with no git-steering variable.
HIDDEN_DIFF_OPTIONS = [
    "V=-vv; cd - && git status $V",
    "cd - && git status ${V:--vv}",
    "cd - && git status $'-vv'",
    "cd - && git status $'\\x2dvv'",
    "cd - && git status {-v,-v}",
    "cd - && git commit --dry-run -a $'-v'",
    "cd - && git commit -m x $V",
    "cd - && git commit -m $V",
    "cd - && git commit --dry-run -a",
    "git commit --dry-run && cd - && git commit --dry-run",
    "cd - && git commit -a --long",
    "cd - && git commit -a",
    "cd - && git commit -a -m x -e",
    "cd - && git commit -a -m x --edi",
    "cd - && GIT_EDITOR=cat git commit -a -m x",
    "cd - && GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=commit.verbose GIT_CONFIG_VALUE_0=true"
    " git commit --dry-run -a",
    "export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=commit.verbose GIT_CONFIG_VALUE_0=true;"
    " cd - && git commit -a -m x",
    "cd - && GIT_CONFIG_PARAMETERS=\"'commit.verbose'='true'\" GIT_EDITOR=cat git commit -a",
    "export HOME=/elsewhere; cd - && git status",
]

READERS = [
    "cd - && git grep x",
    "cd - && git grep -r x sub",
    "cd - && git -C sub grep x",
    "cd - && grep -r x .",
    'cd - && git "$SUB" x',
    "cd - && git $(echo grep) x",
    "cd - && git -c alias.s=grep s x",
    "cd - && git --config-env=alias.s=V s x",
]


@dataclass(frozen=True)
class Project:
    root: Path


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    base = tmp_path.resolve()
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    (base / "home").mkdir()
    root = base / "proj"
    (root / "sub").mkdir(parents=True)
    (root / "r.md").write_bytes(b"hello\n")
    # A directory link out of the project, to a directory holding the dummy.
    (root / "sub" / "dl").symlink_to(outside)
    monkeypatch.chdir("/")
    monkeypatch.setenv("HOME", str(base / "home"))
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield Project(root=root)
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _built(project: Project) -> None:
    link_index.prewarm(str(project.root))
    link_index.wait_for_link_index(60.0)
    assert link_index.link_scan_for(str(project.root)) is not None


@pytest.fixture()
def unscanned(project: Project, monkeypatch: pytest.MonkeyPatch) -> Project:
    """No link index, and a fallback walk that stops before it finishes."""
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


def _decision(project: Project, command: str) -> Decision:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _warning(project: Project, command: str) -> str:
    """The warning for a command the guard could not judge; fails on any other verdict."""
    hook_input = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    return warning_for(SecretFileGuardHandler(), hook_input)


@pytest.mark.parametrize("command", NOT_READERS)
def test_a_git_command_that_reads_no_tree_is_allowed_after_a_computed_cd(
    project: Project, command: str
) -> None:
    _built(project)
    assert _decision(project, command) is Decision.ALLOW


@pytest.mark.parametrize("command", NOT_READERS)
def test_a_git_command_that_reads_no_tree_is_no_search_while_the_scan_is_unfinished(
    unscanned: Project, command: str
) -> None:
    # The search walk does not fail closed on it. The word scan is separate: it
    # warns about each relative word that may pass through a link.
    assert recursive_search.search_reads(command, str(unscanned.root)) == []


@pytest.mark.parametrize("command", READERS)
def test_a_possible_reader_after_a_computed_cd_warns(project: Project, command: str) -> None:
    _built(project)
    _warning(project, command)


def test_a_protected_name_after_a_computed_cd_is_denied(project: Project) -> None:
    _built(project)
    command = "cd - && git commit -F sub/dl/" + _PROTECTED
    assert _decision(project, command) is Decision.DENY


@pytest.mark.parametrize("command", HIDDEN_DIFF_OPTIONS)
def test_a_git_command_that_may_print_a_diff_warns_after_a_computed_cd(
    project: Project, command: str
) -> None:
    _built(project)
    _warning(project, command)


@pytest.mark.parametrize("command", HIDDEN_DIFF_OPTIONS)
def test_a_git_command_that_may_print_a_diff_is_a_reader_while_the_scan_is_unfinished(
    unscanned: Project, command: str
) -> None:
    # The search walk itself fails closed on it, not only the word scan.
    with pytest.raises((IncompleteScanError, ResolutionFailedError)):
        recursive_search.search_reads(command, str(unscanned.root))


@pytest.mark.parametrize("command", [c for c in READERS if _PROTECTED in c])
def test_a_reader_naming_a_protected_file_is_denied_while_the_scan_is_stopped_on_its_cap(
    unscanned: Project, command: str
) -> None:
    """The literal re-check denies a protected name whatever stopped the scan."""
    assert _decision(unscanned, command) is Decision.DENY


@pytest.mark.parametrize("command", [c for c in READERS if _PROTECTED not in c])
def test_a_possible_reader_is_warned_about_while_the_scan_is_stopped_on_its_cap(
    unscanned: Project, command: str
) -> None:
    """GitHub #958, the owner's rule: "secret guard dont fail close, fall back to warning".

    A scan that stopped on its cap is a budget stop: the guard could not judge the
    reader, so it is allowed with an advisory saying why.
    """
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(unscanned.root),
    }
    assert handler.matches(hook_input)
    result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW
    assert "could not place" in " ".join(result.context or [])


@pytest.mark.parametrize("command", READERS)
def test_a_possible_reader_is_denied_only_for_a_protected_name_while_a_directory_is_unlisted(
    project: Project, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """GitHub #965: an unlistable directory is a doubt too, so the reader itself warns."""
    stop_on_unlisted(monkeypatch)
    expected = Decision.DENY if _PROTECTED in command else Decision.ALLOW
    assert _decision(project, command) is expected
