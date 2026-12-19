"""A recursive read whose root the guard cannot place with certainty is denied.

Three ways a read root's spelling hides where it reads:

* a nested shell's own options or startup files: ``bash -P -c`` starts its body
  with physical directory moves, and a shell that reads startup files (``-i``,
  ``-l``, ``--login``, ``--rcfile``, ``BASH_ENV``, ``ENV``, any ``zsh``) may set
  options or move before the body runs;
* ANSI-C or locale quoting, or an expansion, beside a glob or a ``..``
  (``$'..'``, ``$'s'*``): the word the reader sees is not the word written;
* an extended glob (``+(sub)``, ``@(a|b)``, ``!(y)``): the shell expands it to
  directories the plain glob reader does not list.

Physical moves the guard parses in full are modelled; everything else is denied
with a message that says how to rephrase.

Tree: ``a/dl`` links to ``x/y``; ``x/sub`` holds a protected entry (a link to a
dummy outside the project, or a dummy file); ``c`` holds nothing protected.
Synthetic fixtures only: the protected name is assembled so this file never
spells one, and so is the directory-change word, because this file is itself
judged by the guard it tests.
"""

from __future__ import annotations

from collections.abc import Iterator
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
_REPHRASE = "Rephrase with a plain path"


def _build(base: Path, shape: str) -> Path:
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    root = base / "proj"
    (root / "x" / "y").mkdir(parents=True)
    (root / "x" / "y" / "plain.txt").write_bytes(b"hello\n")
    (root / "x" / "sub").mkdir()
    if shape == "link":
        (root / "x" / "sub" / "l").symlink_to(outside / _PROTECTED)
    else:
        (root / "x" / "sub" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "a").mkdir()
    (root / "a" / "notes.txt").write_bytes(b"hello\n")
    (root / "a" / "dl").symlink_to(root / "x" / "y", target_is_directory=True)
    (root / "c").mkdir()
    (root / "c" / "clean.txt").write_bytes(b"hello\n")
    return root


@pytest.fixture(params=["link", "file"], ids=["protected-link", "protected-file"])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    root = _build(tmp_path.resolve(), request.param)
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
        assert link_index.link_scan_for(str(root)) is not None
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(command: str, cwd: Path) -> tuple[Decision, str]:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, result.reason or ""


#: A nested shell whose own options start its body with physical moves.
SHELL_STARTUP_PHYSICAL = [
    f"bash -P -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash -Pc '{_CD} a/dl/..; grep -R foo .'",
    f"bash -eP -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash --norc -P -c '{_CD} a/dl/..; grep -R foo .'",
    f"bash -P -c '{_CD} a/dl && {_CD} .. && grep -R foo .'",
    f"bash -P -c '{_CD} a/dl/..; grep -R foo sub'",
    f"bash -c -P '{_CD} a/dl/..; grep -R foo .'",
    f"bash -o pipefail -P -c '{_CD} a/dl/..; grep -R foo .'",
    f"sh -P -c '{_CD} a/dl/..; grep -R foo .'",
    f"dash -P -c '{_CD} a/dl/..; grep -R foo .'",
    f"bash -o physical -c '{_CD} a/dl/.. && grep -R foo .'",
]

#: A nested shell that may read startup files before its body: the body's reads are denied.
SHELL_STARTUP_FILES = [
    f"BASH_ENV=e.sh bash -c '{_CD} a/dl/..; grep -R foo .'",
    "BASH_ENV=e.sh bash -c 'grep -R foo c'",
    "export BASH_ENV=e.sh; bash -c 'grep -R foo c'",
    "env BASH_ENV=e.sh bash -c 'grep -R foo c'",
    "ENV=e.sh sh -i -c 'grep -R foo c'",
    "bash -i -c 'grep -R foo c'",
    "bash -l -c 'grep -R foo c'",
    "bash -lc 'grep -R foo c'",
    "bash --login -c 'grep -R foo c'",
    "bash --rcfile e.sh -i -c 'grep -R foo c'",
    "zsh -c 'grep -R foo c'",
]

#: ANSI-C or locale quoting, or an expansion, beside a glob or a ``..``.
QUOTED_OR_EXPANDED_ROOTS = [
    "grep -R foo a/dl/$'..'/*/",
    "grep -R foo a/dl/..$'/'*/",
    "grep -R foo x/$'s'*/",
    "grep -R foo a/dl/$'s'*/../",
    'grep -R foo a/dl/$"..""/"*/',
    "grep -R foo a/dl/$'\\x2e\\x2e'/sub/",
    "grep -R foo $OLDPWD/x/*/",
    "grep -R foo $OLDPWD/a/dl/../*/",
    "grep -R foo ${OLDPWD}/a/dl/../sub",
]

#: A substitution group holding a space, beside a ``..``: one word to the shell.
SPACED_SUBSTITUTION_ROOTS = [
    f"{_CD} a/dl && grep -R foo `pwd -P`/..",
    "grep -R foo `readlink -f a/dl`/..",
    "zip -r o.zip `pwd -P`/..",
    f"{_CD} a/dl && grep -R foo $(pwd -P)/..",
    "grep -R foo $(readlink -f a/dl)/..",
]

#: A dot glob that matches ``..`` where the shell does not skip dot entries.
DOT_GLOB_ROOTS = [
    "sh -c 'grep -R foo a/dl/.*/'",
    "dash -c 'grep -R foo a/dl/.?/'",
    "shopt -u globskipdots; grep -R foo a/dl/.?/",
    "sh -c 'zip -r o.zip a/dl/.*'",
    "grep -R foo a/dl/.*/",
    "grep -R foo a/dl/.[.]/",
    "grep -R foo a/dl/.[!a]/",
]

#: ``$PWD`` after a possible move: still not placed.
PWD_AFTER_A_MOVE = [
    f"{_CD} a/dl && grep -R foo $PWD/..",
    f"{_CD} a && grep -R foo $PWD/../x/*/",
    "env -C a grep -R foo $PWD/../x/*/",
]

#: ``$PWD`` with no move before it is the hook cwd, judged as a plain path.
PWD_PLACED_ALLOWED = [
    'grep -R foo "$PWD"/c/*.txt',
    "grep -R foo $PWD/c",
    "grep -R foo ${PWD}/c",
    'grep -R foo "${PWD}/c"',
    'grep -R foo "$PWD/c"',
    "grep -R foo a/dl/[.][.]/",
    "grep -R foo c/.[!.]*",
]

PWD_PLACED_DENIED = [
    "grep -R foo $PWD/x",
    'grep -R foo "$PWD"/x/*/',
    "grep -R foo ${PWD}/a/dl/..",
]

#: Extended globs, with and without ``shopt -s extglob`` before them.
EXTGLOB_ROOTS = [
    "shopt -s extglob; grep -R foo x/+(sub)/",
    "shopt -s extglob\ngrep -R foo x/+(sub)/",
    "grep -R foo x/+(sub)/",
    "grep -R foo a/dl/../@(sub|q)/",
    "grep -R foo x/!(y)/",
    "grep -R foo x/*(sub)/",
    "grep -R foo x/?(sub)/",
    "shopt -s extglob; grep -R foo a/dl/../+(sub)/",
]

#: Reads the guard places with certainty and that never reach the entry: still allowed.
STILL_ALLOWED = [
    f"bash -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash +P -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash -P +P -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash +o physical -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash --posix -c '{_CD} a/dl/.. && grep -R foo .'",
    f"bash -P -c 'pwd'; {_CD} a/dl/.. && grep -R foo .",
    "bash -P -c 'grep -R foo c'",
    "bash -i -c 'echo hi'",
    "zsh -c 'echo hi'",
    "grep -R foo $'c'",
    "grep -R foo $PWD/c/",
    "grep -R 'foo+(' c",
    "grep -R foo 'c'/*",
]


@pytest.mark.parametrize("command", SHELL_STARTUP_PHYSICAL)
def test_a_shell_started_physical_places_its_body_where_it_really_is(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize("command", SHELL_STARTUP_FILES)
def test_a_shell_that_may_read_startup_files_has_its_reads_denied(
    project: Path, command: str
) -> None:
    decision, reason = _judge(command, project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


@pytest.mark.parametrize("command", QUOTED_OR_EXPANDED_ROOTS)
def test_a_quoted_or_expanded_root_beside_a_glob_or_parent_is_denied(
    project: Path, command: str
) -> None:
    decision, reason = _judge(command, project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


@pytest.mark.parametrize("command", EXTGLOB_ROOTS)
def test_an_extended_glob_root_is_denied(project: Path, command: str) -> None:
    decision, reason = _judge(command, project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


@pytest.mark.parametrize("command", STILL_ALLOWED)
def test_reads_placed_with_certainty_stay_allowed(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW


@pytest.mark.parametrize(
    "command", [*SPACED_SUBSTITUTION_ROOTS, *DOT_GLOB_ROOTS, *PWD_AFTER_A_MOVE]
)
def test_a_root_hidden_by_a_group_dot_glob_or_moved_pwd_is_denied(
    project: Path, command: str
) -> None:
    decision, reason = _judge(command, project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


@pytest.mark.parametrize("command", PWD_PLACED_ALLOWED)
def test_pwd_with_no_move_is_judged_at_the_hook_cwd(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW


@pytest.mark.parametrize("command", PWD_PLACED_DENIED)
def test_pwd_with_no_move_reaching_the_entry_is_denied(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.DENY
