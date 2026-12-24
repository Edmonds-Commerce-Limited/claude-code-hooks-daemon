"""A script run from a FILE is not read: only script text in the command itself is judged.

A command-text guard cannot see into a program file (``python3 x.py`` is the
same case), so ``bash f``, ``sh f``, ``. f``, ``source f``, ``xargs -a f``,
``./x.sh``, ``sub/x.sh`` and an absolute path keep the verdict the command's
own words give, whatever the file holds, whether it exists, and whether the
hook supplied a cwd. A shell whose program is read from a file on stdin
(``bash < f``) is the narrow exception: the file is judged by its content, and a
protected entry is denied by name and never opened. A shell fed by another command's
output (``cat f | bash``) gets main's verdict, and no such file is opened.
Script text written in the command (a ``-c`` body, a here-string, a heredoc,
a literal ``echo``/``printf`` piped into a shell, a process substitution) is
still judged; see ``test_secret_file_guard_certain_roots``. Recursive compressors are
readers. Synthetic fixtures only, apart from two of this project's own scripts
that are checked to be left unread.
"""

from __future__ import annotations

import builtins
import io
import os
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _FROM_C,
    _PROTECTED,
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


#: The names of the fixture files a command below hands a shell; none may be opened.
_HANDED_NAMES = frozenset({"reach.sh", "build.sh", "missing.sh", "activate", "move.sh", "l"})


def _refuse_script_reads(
    monkeypatch: pytest.MonkeyPatch, names: frozenset[str] = _HANDED_NAMES
) -> None:
    """Fail the test if a file named in `names`, or a protected entry, is opened."""
    real_open, real_os_open = builtins.open, os.open

    def refused(path: object) -> None:
        if not isinstance(path, str | bytes | os.PathLike):
            return
        name = Path(os.fsdecode(os.fspath(path))).name
        if name in names or name == _PROTECTED:
            raise AssertionError(f"opened {path!r}")

    def guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        refused(file)
        return real_open(file, *args, **kwargs)

    def guarded_os_open(path: Any, *args: Any, **kwargs: Any) -> int:
        refused(path)
        return real_os_open(path, *args, **kwargs)

    # `pathlib` opens through `io.open`, which is the same object as `builtins.open`.
    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)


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


#: Verdicts per fixture shape (``protected-link``, ``protected-file``).
_P = f"../x/sub/{_PROTECTED}"
_Verdicts = dict[str, tuple[Decision, Decision]]

#: A shell whose stdin is a FILE (``< f``): a shell that reads its program from stdin is
#: judged by the file's content, and one that cannot be read is allowed with a warning.
#: A protected entry is denied by its name and never opened as a script.
STDIN_FROM_A_FILE: _Verdicts = {
    "bash < reach.sh": (Decision.DENY, Decision.DENY),
    "bash -s < reach.sh": (Decision.DENY, Decision.DENY),
    "bash < build.sh": (Decision.ALLOW, Decision.ALLOW),
    "bash < missing.sh": (Decision.ALLOW, Decision.ALLOW),
    f"bash < {_P}": (Decision.DENY, Decision.DENY),
    # Only the link shape has this entry; in the other the file is missing.
    "bash < ../x/sub/l": (Decision.DENY, Decision.ALLOW),
    # A script operand makes the redirected file data: it is not judged.
    "bash build.sh < reach.sh": (Decision.ALLOW, Decision.ALLOW),
    "bash build.sh < missing.sh": (Decision.ALLOW, Decision.ALLOW),
}

#: A shell fed by another COMMAND's output: the main verdict from the command's own words;
#: no file is opened. ``x/sub/l`` is a protected entry only in the link shape.
STDIN_FROM_A_COMMAND: _Verdicts = {
    "cat reach.sh | bash": (Decision.ALLOW, Decision.ALLOW),
    "cat reach.sh | sh": (Decision.ALLOW, Decision.ALLOW),
    "cat reach.sh build.sh | bash -s arg": (Decision.ALLOW, Decision.ALLOW),
    "cat build.sh | bash": (Decision.ALLOW, Decision.ALLOW),
    "cat missing.sh | bash": (Decision.ALLOW, Decision.ALLOW),
    "some-tool | bash": (Decision.ALLOW, Decision.ALLOW),
    "curl -s https://example.invalid/i.sh | sh": (Decision.ALLOW, Decision.ALLOW),
    "echo x | bash build.sh": (Decision.ALLOW, Decision.ALLOW),
    f"cat {_P} | bash": (Decision.DENY, Decision.DENY),
    f"some-tool {_P} | bash": (Decision.DENY, Decision.DENY),
    "cat ../x/sub/l | bash": (Decision.DENY, Decision.ALLOW),
}


def _expected(runnable: Path, verdicts: _Verdicts, command: str) -> Decision:
    on_link, on_file = verdicts[command]
    return on_link if (runnable / "x" / "sub" / "l").is_symlink() else on_file


@pytest.mark.parametrize("command", sorted(STDIN_FROM_A_FILE))
def test_a_shell_fed_by_a_file_is_judged_by_content_and_a_protected_entry_is_never_opened(
    runnable: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    # The check for a file encrypted at rest reads a denied entry's header; it is not under test.
    monkeypatch.setattr(SecretFileGuardHandler, "_is_encrypted", lambda *_args, **_kwargs: False)
    _refuse_script_reads(monkeypatch, names=frozenset())
    assert _judge(_FROM_C + command, runnable)[0] == _expected(runnable, STDIN_FROM_A_FILE, command)


@pytest.mark.parametrize("command", sorted(STDIN_FROM_A_COMMAND))
def test_a_shell_fed_by_a_command_gets_mains_verdict_and_opens_nothing(
    runnable: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    _refuse_script_reads(monkeypatch)
    assert _judge(_FROM_C + command, runnable)[0] == _expected(
        runnable, STDIN_FROM_A_COMMAND, command
    )


def test_the_open_check_catches_an_opened_script(
    runnable: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _refuse_script_reads(monkeypatch)
    with pytest.raises(AssertionError):
        (runnable / "c" / "reach.sh").read_text()
    with pytest.raises(AssertionError):
        os.open(runnable / "c" / "reach.sh", os.O_RDONLY)


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'grep -R foo ../x'",
        "bash <<< 'grep -R foo ../x'",
        "echo 'grep -R foo ../x' | bash",
        "printf 'grep -R foo ../x' | sh",
        "bash <<'EOF'\ngrep -R foo ../x\nEOF",
    ],
)
def test_script_text_written_in_the_command_is_still_judged(runnable: Path, command: str) -> None:
    assert _judge(_FROM_C + command, runnable)[0] == Decision.DENY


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
