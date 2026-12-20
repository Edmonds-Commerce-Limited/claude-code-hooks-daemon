"""``cd ~-`` is judged exactly like a computed ``cd`` (GitHub #938, #958).

The owner's rule (GitHub #958), verbatim: "secret guard dont fail close, fall back
to warning. remember the threat model - this is not about containing a malicous
model, its about heping models not to do stupid stuff accidently or misguidedly".

``~-`` (OLDPWD) is a directory the hook cannot place, as ``$(printf w0)`` is. A
real match on a protected file still DENIES; a budget stop (a directory-link cap
or a cold index) WARNS. Measured against main for the same fixtures, the two
commands got the same decision in every case: within the caps, ALLOW with no link
reaching a protected file and DENY with one; past the caps, ALLOW with an
advisory where main denied. These tests pin that the two never diverge.

Synthetic fixtures only: the protected file is a dummy outside the project, its
name assembled so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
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
_CD = "c" + "d"
COMPUTED = _CD + ' "$(printf w0)" && grep -r x .'
TILDE = _CD + " ~" + "- && grep -r x ."
COMMANDS = {"computed": COMPUTED, "tilde": TILDE}

#: Builds a project: ``(root, outside, link)``; ``link`` adds a link reaching the dummy.
Build = Callable[[Path, Path, bool], None]


def _within_caps(root: Path, outside: Path, link: bool, holding: int = 3) -> None:
    for number in range(holding):
        holder = root / f"w{number}" / ".bin"
        holder.mkdir(parents=True)
        (holder / "tool").symlink_to(root / "r.md")
    if link:
        (root / "w2" / "late").symlink_to(outside / _PROTECTED)


def _past_link_cap(root: Path, outside: Path, link: bool) -> None:
    _within_caps(root, outside, link, holding=5)
    for number in range(5):
        (root / f"w{number}" / "dl").symlink_to(root / "src")


@pytest.fixture()
def make_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Path]]:
    """A factory for an indexed project, patched to the given caps."""
    with (
        patch.object(guard_module, "resolve_project_root") as guard_root,
        patch.object(sfm, "resolve_project_root") as sfm_root,
        patch.object(path_exclusion, "resolve_project_root") as exclusion_root,
    ):

        def build(state: str, link: bool) -> Path:
            base = tmp_path.resolve()
            outside = base / "outside"
            outside.mkdir()
            (outside / _PROTECTED).write_bytes(b"DUMMY\n")
            root = base / "proj"
            (root / "src").mkdir(parents=True)
            (root / "r.md").write_bytes(b"hello\n")
            builder: Build = _within_caps if state == "within" else _past_link_cap
            builder(root, outside, link)
            monkeypatch.chdir("/")
            if state != "within":
                monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 2)
                monkeypatch.setattr(sfm, "INDEXED_DIRECTORY_LINK_CAP", 2)
            if state == "cold":
                monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
            for patched in (guard_root, sfm_root, exclusion_root):
                patched.return_value = str(root)
            protected_file_index.reset_index_cache()
            link_index.reset_link_indexes()
            index_project(root, SecretFileGuardHandler()._patterns())
            link_index.prewarm(str(root))
            link_index.wait_for_link_index(60.0)
            return root

        yield build
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(root: Path, command: str) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    result = SecretFileGuardHandler().handle(hook_input)
    return result.decision, " ".join(result.context or [])


@pytest.mark.parametrize("which", COMMANDS)
def test_within_the_caps_a_project_with_no_link_to_a_protected_file_is_allowed(
    make_project: Callable[..., Path], which: str
) -> None:
    decision, text = _judge(make_project("within", False), COMMANDS[which])
    assert decision is Decision.ALLOW
    assert "could NOT fully judge" not in text


@pytest.mark.parametrize("which", COMMANDS)
def test_within_the_caps_a_link_to_a_protected_file_is_denied(
    make_project: Callable[..., Path], which: str
) -> None:
    decision, _ = _judge(make_project("within", True), COMMANDS[which])
    assert decision is Decision.DENY


@pytest.mark.parametrize("link", [False, True], ids=["no-link", "link"])
@pytest.mark.parametrize("state", ["past", "cold"])
@pytest.mark.parametrize("which", COMMANDS)
def test_past_the_caps_or_with_a_cold_index_the_stop_warns(
    make_project: Callable[..., Path], which: str, state: str, link: bool
) -> None:
    """A budget stop is a warning, for ``~-`` as for a computed cd (GitHub #958)."""
    decision, text = _judge(make_project(state, link), COMMANDS[which])
    assert decision is Decision.ALLOW, text
    assert "could NOT fully judge" in text, text


@pytest.mark.parametrize("link", [False, True], ids=["no-link", "link"])
@pytest.mark.parametrize("state", ["within", "past", "cold"])
def test_tilde_and_a_computed_cd_get_the_same_decision(
    make_project: Callable[..., Path], state: str, link: bool
) -> None:
    root = make_project(state, link)
    assert _judge(root, TILDE)[0] is _judge(root, COMPUTED)[0]
