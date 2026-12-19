"""A stopped link walk warns and allows; it never denies as "entry 1" (GitHub #952).

The secret guard warns and never fails closed on what it could not judge (owner
rule). A plain ``cp`` of one file in a clone under scratch was denied as a
recursive search reaching a protected file when the link walk's deadline was
already spent (a slow evaluation, a cold link index). Synthetic fixtures only:
the protected name is assembled, because this file is judged by the guard it tests.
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
from claude_code_hooks_daemon.utils import (
    link_index,
    link_reach,
    path_exclusion,
    protected_file_index,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    (root / "keys").mkdir(parents=True)
    (root / "keys" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "qa").mkdir()
    (root / "qa" / "go.sum").write_bytes(b"sum\n")
    clone = root / "untracked" / "scratch" / "sess" / "clone"
    (clone / "qa").mkdir(parents=True)
    (clone / "qa" / "go.sum").write_bytes(b"sum\n")
    (clone / "keys").mkdir()
    (clone / "keys" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "tree" / "deep").mkdir(parents=True)
    (root / "tree" / "deep" / "plain.txt").write_bytes(b"hello\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    # Every link walk starts with its deadline already spent, and no link index is built.
    monkeypatch.setattr(link_reach, "DEADLINE_SECONDS", -1.0)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(command: str, root: Path) -> tuple[Decision, str]:
    """The decision, and the reason or the advisory text, for a Bash ``command`` run at ``root``."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
        # Its own transcript, so a deny here never marks the rule disclosed for another test.
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    text = result.reason or " ".join(result.context or [])
    return result.decision, text


class TestACopyOfOneFileIsNotAWalk:
    @pytest.mark.parametrize(
        "command",
        [
            "cp untracked/scratch/sess/clone/qa/go.sum untracked/scratch/sess/copy.txt",
            "cp untracked/scratch/sess/clone/qa/go.sum qa/go.sum",
            "cp qa/go.sum untracked/scratch/sess/copy.txt",
        ],
    )
    def test_cp_of_one_plain_file_is_allowed(self, project: Path, command: str) -> None:
        assert _judge(command, project) == (Decision.ALLOW, "")


class TestAStoppedWalkWarns:
    def test_a_recursive_read_whose_walk_stopped_is_allowed_with_the_reason(
        self, project: Path
    ) -> None:
        decision, text = _judge("grep -R hello tree", project)
        assert decision == Decision.ALLOW
        assert "the walk passed its deadline" in text
        assert "entry 1" not in text

    def test_a_protected_file_under_the_root_is_still_refused(self, project: Path) -> None:
        decision, _text = _judge("grep -R hello keys", project)
        assert decision == Decision.DENY

    def test_a_copy_of_a_tree_holding_a_protected_file_is_still_refused(
        self, project: Path
    ) -> None:
        decision, _text = _judge(
            "cp -r untracked/scratch/sess/clone untracked/scratch/sess/copy", project
        )
        assert decision == Decision.DENY
