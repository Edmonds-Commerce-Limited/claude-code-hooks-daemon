"""A script that starts by changing to its own directory is judged from that directory (GitHub #739).

``cd "$(dirname "${BASH_SOURCE[0]}")"`` and the ``$0`` form name the directory of
the file being written, which the Write payload carries, so the cd is judged like a
literal one. A cd inside ``$( )`` runs in a subshell and never moves the script.
A relative word that then reaches a protected file is still denied.

Synthetic fixtures only; the protected name is assembled so this file never spells one.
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
SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"
_SOURCE_DIR = 'cd "$(dirname "${BASH_SOURCE[0]}")"\n'
_ZERO_DIR = 'cd "$(dirname "$0")"\n'
_ASSIGNED = 'script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'


@pytest.fixture(params=["scanned", "unscanned", "many-directories"])
def root(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """A project with a dummy protected file at its top and an empty ``scripts/``."""
    project_root = tmp_path.resolve() / "proj"
    (project_root / "scripts").mkdir(parents=True)
    (project_root / _PROTECTED).write_bytes(b"DUMMY\n")
    if request.param == "many-directories":
        for number in range(40):
            (project_root / "scripts" / f"d{number}").mkdir()
            (project_root / f"top{number}").mkdir()
    if request.param == "unscanned":
        monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
        monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(project_root)),
        patch.object(sfm, "resolve_project_root", return_value=str(project_root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(project_root)),
    ):
        index_project(project_root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(project_root))
        link_index.wait_for_link_index(60.0)
        yield project_root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(root: Path, name: str, content: str) -> Any:
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(root / name), "content": content},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return None
    return handler.handle(hook_input)


def _outcome(root: Path, name: str, content: str) -> str:
    """``allow`` (nothing said), ``warn`` (allowed with a not-judged note) or ``deny``."""
    result = _judge(root, name, content)
    if result is None:
        return "allow"
    if result.decision is Decision.DENY:
        return "deny"
    return "warn"


CLEAN = [
    SHEBANG + _SOURCE_DIR + "ansible-playbook -i ../../../inventory gather.yml --check\n",
    SHEBANG + _ZERO_DIR + "ansible-playbook -i ../../../inventory gather.yml --check\n",
    SHEBANG + _SOURCE_DIR + "make -C ../build all\n",
    SHEBANG
    + _ASSIGNED
    + 'repo_root="$script_dir"\nwhile [ ! -e "$repo_root/.git" ]; do repo_root="$(dirname "$repo_root")"; done\n'
    + 'source "${repo_root}/lib/common.bash"\n',
    SHEBANG + _ASSIGNED + 'source "${script_dir}/lib.bash"\n',
]


@pytest.mark.parametrize("content", CLEAN)
def test_a_script_changing_to_its_own_directory_is_allowed_without_a_warning(
    root: Path, content: str
) -> None:
    assert _outcome(root, "scripts/run.bash", content) == "allow"


def test_a_cd_inside_a_substitution_does_not_move_the_script(root: Path) -> None:
    content = SHEBANG + 'x="$(cd "$DIR" && pwd)"\nmake -C sub all\n'
    assert _outcome(root, "scripts/run.bash", content) == "allow"


DENIED = [
    SHEBANG + _SOURCE_DIR + f"cat ../{_PROTECTED}\n",
    SHEBANG + _ZERO_DIR + f"cat ../{_PROTECTED}\n",
    SHEBANG + _SOURCE_DIR + f"cat ../*/../{_PROTECTED}\n",
    SHEBANG + _ASSIGNED + f'cat "$script_dir/../{_PROTECTED}"\n',
    SHEBANG + 'cd "$(dirname "$0")/.."\n' + f"cat {_PROTECTED}\n",
    SHEBANG + 'cd "$(cd "$(dirname "$0")" && pwd)"\n' + f"cat ../{_PROTECTED}\n",
    SHEBANG + 'up="$(cd .. && pwd)"\n' + f'cat "$up/{_PROTECTED}"\n',
]


@pytest.mark.parametrize("content", DENIED)
def test_a_relative_path_reaching_a_protected_file_after_the_own_directory_is_denied(
    root: Path, content: str
) -> None:
    assert _outcome(root, "scripts/run.bash", content) == "deny"


def test_the_nested_own_directory_query_is_a_placed_move(root: Path) -> None:
    content = SHEBANG + 'cd "$(cd "$(dirname "$0")" && pwd)"\nmake -C ../build all\n'
    assert _outcome(root, "scripts/run.bash", content) == "allow"


def test_a_cd_to_an_unknown_directory_keeps_its_verdict(root: Path) -> None:
    """Unchanged by this fix: a runtime directory, then a relative word, is still refused."""
    content = SHEBANG + 'cd "$dir"\n' + f"cat {_PROTECTED}\n"
    assert _outcome(root, "scripts/run.bash", content) == "deny"
    assert _outcome(root, "scripts/run.bash", SHEBANG + 'cd "$dir"\nmake -C sub all\n') in {
        "allow",
        "warn",
    }


_PROTECTED_DIRECTORY = "conf.sec" + "ret.d"


def test_a_query_naming_a_protected_directory_is_still_denied(root: Path) -> None:
    (root / "scripts" / _PROTECTED_DIRECTORY).mkdir()
    content = SHEBANG + f'd="$(cd {_PROTECTED_DIRECTORY} && pwd)"\n' + 'cat "$d/notes"\n'
    assert _outcome(root, "scripts/run.bash", content) == "deny"


def test_a_query_naming_an_absolute_protected_directory_is_still_denied(root: Path) -> None:
    """The replaced query is the bare absolute path, whose name the guard still reads."""
    protected = root / "scripts" / _PROTECTED_DIRECTORY
    protected.mkdir()
    content = SHEBANG + f'd="$(cd {protected} && pwd)"\n' + 'cat "$d/notes"\n'
    assert _outcome(root, "scripts/run.bash", content) == "deny"


def test_an_edit_is_not_placed(root: Path) -> None:
    """An edit fragment cannot show whether it lands in a nested body, so its lookup stays unplaced."""
    target = root / "scripts" / "run.bash"
    target.write_text(SHEBANG + "echo old\n", encoding="utf-8")
    hook_input: dict[str, Any] = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(target),
            "old_string": "echo old\n",
            "new_string": _SOURCE_DIR + "cat sub/notes\n",
        },
        "cwd": str(root),
    }
    write_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(target), "content": _SOURCE_DIR + "cat sub/notes\n"},
        "cwd": str(root),
    }
    with patch.object(
        guard_module, "place_own_directory", wraps=guard_module.place_own_directory
    ) as placed:
        SecretFileGuardHandler().matches(hook_input)
        assert placed.call_count == 0
        SecretFileGuardHandler().matches(write_input)
        assert placed.call_count == 1


def test_an_edit_is_judged_like_a_write(root: Path) -> None:
    target = root / "scripts" / "run.bash"
    target.write_text(SHEBANG + "echo old\n", encoding="utf-8")
    hook_input: dict[str, Any] = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(target),
            "old_string": "echo old\n",
            "new_string": _ZERO_DIR + f"cat ../{_PROTECTED}\n",
        },
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    assert handler.matches(hook_input)
    assert handler.handle(hook_input).decision is Decision.DENY
