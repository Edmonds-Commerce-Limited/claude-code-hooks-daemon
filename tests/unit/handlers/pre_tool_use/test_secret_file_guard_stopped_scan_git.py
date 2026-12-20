"""A git command after ``git -C <abs>`` is not denied because the link scan stopped (GitHub #958).

Two downstream shapes, both denied as an unscanned word in a project too large
to scan for links in full:

- ``git -C <abs> add f && git -C <abs> commit -m "<multi-line message>" && git -C <abs> push``:
  the segment splitter cuts the message mid-quote, the loose segment makes the
  literal ``-C`` move computed, and ``git`` itself was then judged as a read.
- ``git -C <main checkout> status --porcelain --untracked-files=no | wc -l`` from a
  linked-worktree cwd: the ``no`` of ``--untracked-files=no`` was judged as a path.

The link scan is forced to stop on its cap here, as on a large tree. Synthetic
fixtures only: the protected name is assembled, because this file is judged by
the guard it tests.
"""

from __future__ import annotations

import subprocess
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

_PROTECTED = "id_" + "rsa"
_GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]


def _git(*args: str) -> None:
    subprocess.run([*_GIT, *args], check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    root.mkdir()
    _git("init", "-q", str(root))
    (root / "f.py").write_text("x = 1\n")
    (root / "keys").mkdir()
    (root / "keys" / _PROTECTED).write_bytes(b"DUMMY\n")
    _git("-C", str(root), "add", "f.py")
    _git("-C", str(root), "commit", "-qm", "init")
    _git("-C", str(root), "worktree", "add", "-q", "-b", "wt", str(root / "untracked" / "wt"))
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    # The project's link scan stops on its directory cap, as on a large tree.
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(command: str, cwd: Path) -> tuple[Decision, str]:
    """The decision, and the reason or the advisory text, for a Bash ``command`` run at ``cwd``."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
        # Its own transcript, so a deny here never marks the rule disclosed for another test.
        "transcript_path": str(cwd / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, result.reason or " ".join(result.context or [])


def _cwds(root: Path) -> list[Path]:
    return [root, root / "untracked" / "wt"]


def test_the_link_scan_is_forced_to_stop(project: Path) -> None:
    """The precondition of every test here."""
    assert sfm.effective_cwds('cd "$dir"', str(project)).unscanned


class TestAGitCommitWithAMultiLineMessage:
    @pytest.mark.parametrize(
        "message",
        [
            "Fix guard\n\nthe cd && add step, then\ncommit it",
            "Fix guard\n\nthe add step, then\ncommit it",
            "Fix\n\nbody",
        ],
    )
    @pytest.mark.parametrize("quote", ['"', "'"])
    def test_add_commit_push_through_git_c_is_allowed(
        self, project: Path, message: str, quote: str
    ) -> None:
        a = str(project)
        command = (
            f"git -C {a} add f.py && git -C {a} commit -m {quote}{message}{quote}"
            f" && git -C {a} push"
        )
        for cwd in _cwds(project):
            decision, text = _judge(command, cwd)
            assert decision == Decision.ALLOW, text


class TestAnOptionValueIsNotARead:
    @pytest.mark.parametrize(
        "template",
        [
            "git -C {a} status --porcelain --untracked-files=no | wc -l",
            "git -C {a} status --untracked-files=no",
            "git -C {a} branch --show-current",
            "git -C {a} status --porcelain --untracked-files=no | wc -l\n"
            "git -C {a} branch --show-current",
        ],
    )
    def test_from_the_checkout_and_from_a_linked_worktree(
        self, project: Path, template: str
    ) -> None:
        command = template.format(a=project)
        for cwd in _cwds(project):
            decision, text = _judge(command, cwd)
            assert decision == Decision.ALLOW, text


class TestAProtectedReadIsStillRefused:
    def test_a_literal_protected_path_after_git_c_is_denied(self, project: Path) -> None:
        a = str(project)
        command = f'git -C {a} commit -m "a\n\nb" && cat {a}/keys/{_PROTECTED}'
        for cwd in _cwds(project):
            decision, _text = _judge(command, cwd)
            assert decision == Decision.DENY
