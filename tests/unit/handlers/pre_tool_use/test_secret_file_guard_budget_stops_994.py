"""A move into a tree too big to scan for links warns, it never denies (GitHub #994).

Owner rule 41: budget and unknown cases warn, a real protected link denies. These are
the shapes refused on a working seat whose project held more directory links than the
link scan's cap, with no protected path anywhere in them: ``git -C`` at a literal
directory, a literal ``cd`` followed by a variable-built path, and a ``cd`` to a
variable. A scan stopped on its cap (the ``built`` and ``cold`` projects) is a doubt,
so each is allowed; one stopped on a directory it cannot list (``unlisted``) is not a
budget stop and may still deny. A literal protected name after the move is denied
whatever stopped the scan.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_unscanned_plain_words import (
    _PROTECTED,
    Project,
    _bash_denied,
    project,
)
from tests.vault_payloads import vault_file_bytes

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_ = project
#: Short enough that every evaluation passes its deadline before it places a word.
_SPENT: float = 1e-9


def _shapes(project: Project) -> list[str]:
    root = project.root
    return [
        f"git -C {root} grep -n 'Unscanned\\|Incomplete' -- sub",
        f"cd {root} && S=sub/s1 && rm -rf $S/x && mkdir -p $S/x",
        f"W={root}; S=$W/sub; cd $W && PYTHONPATH=$S:$W timeout 300 python -m pytest t.py",
        f"git -C {root} archive -o sub/h.tar HEAD sub && tar -xf sub/h.tar -C sub",
    ]


@pytest.mark.parametrize("which", range(4), ids=["git-C-grep", "cd-then-var", "cd-var", "archive"])
def test_a_reported_move_with_no_protected_path_is_not_denied_on_a_budget_stop(
    project: Project, which: int
) -> None:
    if project.unlisted:
        pytest.skip("an unlistable directory is not a budget stop")
    command = _shapes(project)[which]
    assert not _bash_denied(project, command), command


@pytest.fixture()
def spent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project whose ``keys`` directory holds a protected file, judged with no time left."""
    root = tmp_path.resolve() / "proj"
    (root / "keys").mkdir(parents=True)
    (root / "keys" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "sub").mkdir()
    (root / "sub" / "notes.txt").write_text("x")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        lengthen_deadlines(monkeypatch, _SPENT)
        yield root
    protected_file_index.reset_index_cache()


def _spent_decision(root: Path, command: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


@pytest.mark.parametrize(
    "command",
    ["grep -r DUMMY keys", "grep -r DUMMY .", "rg DUMMY", "cat keys/*", "tar -cf o.tar keys"],
)
def test_a_reach_the_index_knows_is_denied_under_a_spent_deadline(
    spent: Path, command: str
) -> None:
    """A spent deadline excuses an unknown, never a reach the index answers (#994 review)."""
    assert _spent_decision(spent, command) == Decision.DENY


@pytest.mark.parametrize("command", ["grep -r x sub", "cat sub/*", "cp sub/notes.txt b.txt"])
def test_a_directory_with_no_protected_file_is_allowed_under_a_spent_deadline(
    spent: Path, command: str
) -> None:
    assert _spent_decision(spent, command) == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "python3 -m pytest keys",
        "python3 -c 'print(1)' keys",
        # This guard's full evaluation reads no script run's operands (#994 third pass).
        "bash run.sh keys",
        "./run.sh keys",
        "find keys",
        "(grep -r x sub)",
        "cd - && grep -r x .",
    ],
)
def test_the_give_up_recheck_never_denies_what_the_full_evaluation_allows(
    spent: Path, command: str
) -> None:
    """A module run or an inline body hands its operands to no script (#911, #994 review)."""
    assert _spent_decision(spent, command) == Decision.ALLOW


def test_a_directory_reach_is_a_search_deny_not_a_literal_mention(spent: Path) -> None:
    """A tree read is denied under the read rule, as the in-time search deny is.

    With the deadline spent, building the full explanation runs out of time as well, so
    the deny carries the short form (rule and class); the decision is unaffected.
    """
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": "grep -r DUMMY keys"},
        "cwd": str(spent),
    }
    result = SecretFileGuardHandler().handle(hook_input)
    assert result.decision == Decision.DENY
    assert "[R-SECRET-READ]" in (result.reason or "")


@pytest.mark.parametrize("command", ["(grep -r DUMMY keys)", "{ grep -r DUMMY keys; }"])
def test_a_grouped_reach_is_denied_under_a_spent_deadline(spent: Path, command: str) -> None:
    assert _spent_decision(spent, command) == Decision.DENY


#: Matches a protected glob by name; written as an encrypted vault, so it is not protected.
_ENCRYPTED = "group_vars/all/vault" + "_passwords.yml"
#: Each shape with the full evaluation's verdict. The exemption takes no glob (Plan
#: 00459), so the glob is denied in time too; the re-check must match every verdict.
_ENCRYPTED_SHAPES = (
    (f"cat {_ENCRYPTED}", Decision.ALLOW),
    ("cat group_vars/all/*", Decision.DENY),
    ("grep -r x group_vars", Decision.ALLOW),
    ("tar -cf o.tar group_vars", Decision.ALLOW),
)


def _encrypted_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, *, spent: bool
) -> Decision:
    root = tmp_path.resolve() / ("spent" if spent else "in-time")
    target = root / _ENCRYPTED
    target.parent.mkdir(parents=True)
    target.write_bytes(vault_file_bytes())
    protected_file_index.reset_index_cache()
    try:
        with (
            patch.object(guard_module, "resolve_project_root", return_value=str(root)),
            patch.object(sfm, "resolve_project_root", return_value=str(root)),
            patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
        ):
            index_project(root, SecretFileGuardHandler()._patterns())
            if spent:
                lengthen_deadlines(monkeypatch, _SPENT)
            else:
                lengthen_deadlines(monkeypatch)
            return _spent_decision(root, command)
    finally:
        protected_file_index.reset_index_cache()


def test_naming_an_encrypted_vault_file_is_allowed_in_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: the full evaluation exempts a file encrypted at rest (Plan 00459)."""
    command = f"cat {_ENCRYPTED}"
    assert _encrypted_decision(tmp_path, monkeypatch, command, spent=False) == Decision.ALLOW


@pytest.mark.parametrize(("command", "verdict"), _ENCRYPTED_SHAPES)
def test_the_give_up_recheck_honours_the_encrypted_exemption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, verdict: Decision
) -> None:
    """A spent deadline reaches the full evaluation's verdict on an encrypted file (#994)."""
    assert _encrypted_decision(tmp_path, monkeypatch, command, spent=False) == verdict
    assert _encrypted_decision(tmp_path, monkeypatch, command, spent=True) == verdict


@pytest.mark.parametrize("which", range(4), ids=["git-C-grep", "cd-then-var", "cd-var", "archive"])
def test_a_literal_protected_name_after_the_move_is_still_denied(
    project: Project, which: int
) -> None:
    command = f"{_shapes(project)[which]} && cat {_PROTECTED}"
    assert _bash_denied(project, command), command
