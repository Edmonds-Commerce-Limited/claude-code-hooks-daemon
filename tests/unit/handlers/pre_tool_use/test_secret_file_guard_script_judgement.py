"""A script run from a FILE is not read: only script text in the command itself is judged.

A command-text guard cannot see into a program file (``python3 x.py`` is the
same case), so ``bash f``, ``sh f``, ``. f``, ``source f``, ``xargs -a f``,
``./x.sh``, ``sub/x.sh`` and an absolute path keep the verdict the command's
own words give, whatever the file holds, whether it exists, and whether the
hook supplied a cwd. Script text the command carries (a ``-c`` body, a
here-string, a heredoc, a pipe into a shell, a process substitution) is still
judged; see ``test_secret_file_guard_certain_roots``. Recursive compressors are
readers. Synthetic fixtures only, apart from two of this project's own scripts
that are checked to be left unread.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _FROM_C,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import recursive_search

_ = project

#: This checkout's root: the two project scripts below are run from here.
_REPOSITORY = Path(__file__).resolve().parents[4]


@pytest.fixture
def runnable(project: Path) -> Path:
    """``c/reach.sh`` (whose text reads a protected tree) made executable, as ``./`` needs."""
    (project / "c" / "reach.sh").chmod(0o755)
    (project / "c" / "build.sh").chmod(0o755)
    return project


def _refuse_script_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(path: str, name: str) -> str:
        raise AssertionError(f"read {path}")

    monkeypatch.setattr(recursive_search, "_read_script_file", refuse)


#: A script run from a file, as main judges it: by the command's words alone. The text
#: of ``reach.sh`` reads a protected tree; it is not read, so the command is allowed.
FILE_SCRIPT_RUNS = [
    f"{_FROM_C}bash build.sh",
    f"{_FROM_C}bash reach.sh",
    f"{_FROM_C}sh reach.sh",
    f"{_FROM_C}bash -e reach.sh arg",
    f"{_FROM_C}bash ./reach.sh",
    f"{_FROM_C}. reach.sh",
    f"{_FROM_C}source reach.sh",
    f"{_FROM_C}./reach.sh",
    f"{_FROM_C}../c/reach.sh",
    f"{_FROM_C}nohup ./reach.sh",
    f"{_FROM_C}timeout 5 ./reach.sh",
    f"{_FROM_C}xargs -a reach.sh grep -R foo",
    f"{_FROM_C}xargs --arg-file=reach.sh grep -R foo",
    f"{_FROM_C}. move.sh; grep -R foo sub",
    f"{_FROM_C}source activate",
    f"{_FROM_C}. activate && grep -R foo .",
    f"{_FROM_C}bash missing.sh",
    f"{_FROM_C}some-tool --flag; bash missing.sh",
    f"{_FROM_C}echo 'grep -R foo ../x' > gen.sh; bash gen.sh",
    "bash c/reach.sh",
    "source c/activate",
]


@pytest.mark.parametrize("command", FILE_SCRIPT_RUNS)
def test_a_script_run_from_a_file_is_not_read(
    runnable: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    _refuse_script_reads(monkeypatch)
    assert _judge(command, runnable)[0] == Decision.ALLOW


def test_a_script_run_by_its_absolute_path_is_not_read(
    runnable: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _refuse_script_reads(monkeypatch)
    assert _judge(_FROM_C + str(runnable / "c" / "reach.sh"), runnable)[0] == Decision.ALLOW


@pytest.mark.parametrize(
    "command", ["bash c/build.sh", "source c/activate", "./c/reach.sh", "bash missing.sh"]
)
def test_a_relative_script_with_no_hook_cwd_keeps_its_verdict(command: str) -> None:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    assert handler.matches(hook_input) is False


@pytest.mark.parametrize(
    "command", ["bash scripts/setup_worktree.sh", "./scripts/qa/run_security_check.sh"]
)
def test_the_projects_own_scripts_run_from_its_root_are_allowed(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    _refuse_script_reads(monkeypatch)
    assert recursive_search.search_reads(command, str(_REPOSITORY)) == []


def test_script_text_in_the_command_is_still_judged(runnable: Path) -> None:
    assert _judge(f"{_FROM_C}bash < reach.sh", runnable)[0] == Decision.DENY
    assert _judge(f"{_FROM_C}cat reach.sh | bash", runnable)[0] == Decision.DENY
    assert _judge(f"{_FROM_C}bash -c 'grep -R foo ../x'", runnable)[0] == Decision.DENY
    assert _judge(f"{_FROM_C}bash <<< 'grep -R foo ../x'", runnable)[0] == Decision.DENY


@pytest.mark.parametrize(
    "command",
    [
        "gzip -rc x",
        "gzip -r x",
        "gzip -cr x > o.gz",
        "gzip --recursive x",
        "gzip --rec x",
        "zstd -r -c x",
        "zstd -r x",
        "pigz -r x",
        "pigz -rc x",
    ],
)
def test_a_recursive_compressor_is_a_reader(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize(
    "command", ["gzip -rc src", "gzip -c c/clean.txt", "zstd -r src", "gzip -c x/y/plain.txt"]
)
def test_a_compressor_on_a_clean_tree_or_named_files_stays_allowed(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW
