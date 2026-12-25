"""Plan 00672 case 8: ``printf -v`` building a ``cd``/HOME command that ``script -qec`` runs.

R-SECRET-SCRIPT-AUTHOR ("at a decoded form of a word") denies a command that builds a
``cd``/HOME line with ``printf -v`` and hands it to ``script -qec``. The scratch
directory comes from ``mktemp`` under the repository root. Three tests, protected files
created in ``tmp_path`` only:

- 8a: the fixture root HOLDS a vault-password-class file: the command is allowed, at
  most with a not-judged warning that names the case;
- 8b: the same command with NO such file: allowed. A deny in 8a only means a misplaced
  word; a deny in both means an invented match. The pair sets the cause text;
- 8c: a ``printf -v`` whose format builds a read of a real protected path, run by
  ``script -qec`` or ``bash -c``, is still denied.

The protected name is assembled at run time because this file is itself judged by the
guard it tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_VAULT_FILE = "vault" + "_passwords.yml"
_MENTION_HEADING = "mentions a protected path"
_SITE = "at a decoded form of a word"


def _fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, with_vault_file: bool
) -> Iterator[Path]:
    root = tmp_path.resolve() / "repo"
    (root / "untracked" / "scratch").mkdir(parents=True)
    (root / "group_vars" / "all").mkdir(parents=True)
    (root / "group_vars" / "all" / "plain.yml").write_text("a: 1\n")
    if with_vault_file:
        (root / "group_vars" / "all" / _VAULT_FILE).write_bytes(b"DUMMY\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.fixture
def with_vault_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """8a: a repository root that holds a vault-password-class file."""
    yield from _fixture(tmp_path, monkeypatch, with_vault_file=True)


@pytest.fixture
def without_vault_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """8b: the same root without that file."""
    yield from _fixture(tmp_path, monkeypatch, with_vault_file=False)


def _said(command: str, root: Path) -> tuple[Decision, str]:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


def _build_and_run(root: Path, runner: str) -> str:
    """SCRATCH from mktemp under the root; a printf -v command built from it; run by ``runner``."""
    return (
        f"SCRATCH=$(mktemp -d {root}/untracked/scratch/XXXXXX) && "
        'printf -v cmd \'cd %q && HOME=%q bash -lc true\' "$SCRATCH" "$SCRATCH" && '
        f"{runner}"
    )


_RUNNERS = {
    "script-qec": 'script -qec "$cmd" /dev/null',
    "bash-c": 'bash -c "$cmd"',
}


def _authored(body: str, root: Path) -> tuple[Decision, str]:
    """The same lines authored into a ``.bash`` file: the R-SECRET-SCRIPT-AUTHOR route."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(root / "run.bash"),
            "content": "#!/usr/bin/env bash\n" + body,
        },
        "cwd": str(root),
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


class TestCase8AuthoredAsAScript:
    """The reported rule is the script-author one: the same lines in a ``.bash`` Write."""

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_with_the_vault_file_present_it_is_allowed(
        self, with_vault_file: Path, runner: str
    ) -> None:
        """8a on the authoring route."""
        decision, said = _authored(_build_and_run(with_vault_file, runner) + "\n", with_vault_file)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_without_the_vault_file_it_is_allowed(
        self, without_vault_file: Path, runner: str
    ) -> None:
        """8b on the authoring route."""
        decision, said = _authored(
            _build_and_run(without_vault_file, runner) + "\n", without_vault_file
        )
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_a_built_read_of_a_protected_path_is_denied(
        self, with_vault_file: Path, runner: str
    ) -> None:
        """8c on the authoring route, inverse safety."""
        target = with_vault_file / "group_vars" / "all" / _VAULT_FILE
        decision, said = _authored(f"printf -v cmd 'cat %s' {target}\n{runner}\n", with_vault_file)
        assert decision == Decision.DENY, said


class TestCase8aTheRootHoldsAVaultPasswordFile:
    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_the_command_is_allowed(self, with_vault_file: Path, runner: str) -> None:
        """RED now if denied: `$cmd` is a decoded word the guard cannot place, a deny naming a class."""
        decision, said = _said(_build_and_run(with_vault_file, runner), with_vault_file)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_a_warning_if_any_names_the_case_not_a_mention(
        self, with_vault_file: Path, runner: str
    ) -> None:
        """RED now: no protected name matched the command, so the mention heading is wrong."""
        _decision, said = _said(_build_and_run(with_vault_file, runner), with_vault_file)
        assert _MENTION_HEADING not in said, said


class TestCase8bTheSameRootWithoutThatFile:
    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_the_command_is_allowed(self, without_vault_file: Path, runner: str) -> None:
        """A deny here means an invented match (the result of 8a vs 8b sets the cause text)."""
        decision, said = _said(_build_and_run(without_vault_file, runner), without_vault_file)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_a_warning_if_any_is_not_a_mention(self, without_vault_file: Path, runner: str) -> None:
        _decision, said = _said(_build_and_run(without_vault_file, runner), without_vault_file)
        assert _MENTION_HEADING not in said, said


class TestCase8cAPrintfBuiltReadOfARealProtectedPathIsStillDenied:
    """Inverse safety: the format builds a read of a real protected path."""

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_a_built_read_of_a_protected_path_is_denied(
        self, with_vault_file: Path, runner: str
    ) -> None:
        target = with_vault_file / "group_vars" / "all" / _VAULT_FILE
        command = f"printf -v cmd 'cat %s' {target} && {runner}"
        decision, said = _said(command, with_vault_file)
        assert decision == Decision.DENY, said

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_a_literal_protected_path_beside_the_cd_command_is_denied(
        self, with_vault_file: Path, runner: str
    ) -> None:
        target = with_vault_file / "group_vars" / "all" / _VAULT_FILE
        command = f"{_build_and_run(with_vault_file, runner)}; cat {target}"
        decision, said = _said(command, with_vault_file)
        assert decision == Decision.DENY, said
        assert _VAULT_FILE in said or "Matched protected-path class" in said, said

    @pytest.mark.parametrize("runner", _RUNNERS.values(), ids=_RUNNERS.keys())
    def test_the_same_built_read_of_a_clean_file_is_not_denied_for_a_match(
        self, with_vault_file: Path, runner: str
    ) -> None:
        plain = with_vault_file / "group_vars" / "all" / "plain.yml"
        command = f"printf -v cmd 'cat %s' {plain} && {runner}"
        decision, said = _said(command, with_vault_file)
        assert decision == Decision.ALLOW, said
