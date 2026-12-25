"""A directory handed to a script or program run is a doubt the guard reports.

The quarantine guard never reads a script file's text, so it cannot see that a script
searches the directory it is handed. A run of a script or program (an interpreter with a
script, a path-qualified executable, ``source``/``.``) whose operand is a directory holding
a DETAIL artefact is therefore allowed with an advisory that names the directory
(GitHub #1082), whatever the interpreter. An operand only the shell can place is a
doubt too (GitHub #988). A run handed only clean directories, or nothing, is allowed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _indexed,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils.recursive_search import (
    _SCRIPT_INTERPRETER,
    _SHELL_HEADS,
    _runs_a_program,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_SCRIPT = 'grep -rn "$2" "$1"\n'


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A plan folder holding a DETAIL artefact, a clean folder, and a searching script."""
    plan = tmp_path / "CLAUDE" / "Plan" / "00001-topic"
    plan.mkdir(parents=True)
    (plan / "topic-opus-security-DETAIL.md").write_text("raw")
    (plan / "PLAN.md").write_text("# plan\n")
    (tmp_path / "clean").mkdir()
    (tmp_path / "clean" / "notes.md").write_text("fine")
    for name in ("scan.sh", "scan.py", "scan.js"):
        script = tmp_path / name
        script.write_text(_SCRIPT)
        script.chmod(0o755)
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


_PLAN = "CLAUDE/Plan/00001-topic"


def _assert_reported(result: GatingResult) -> None:
    """Allowed, with an advisory that names the folder the artefact lies in."""
    assert result.decision == Decision.ALLOW
    assert result.context and "could NOT fully judge" in result.context[0]
    assert "CLAUDE" in result.context[0]


@pytest.mark.parametrize(
    "command",
    [
        f"bash scan.sh {_PLAN} mechanics",
        f"sh scan.sh {_PLAN} mechanics",
        f"bash -e ./scan.sh {_PLAN} mechanics",
        f"python3 scan.py {_PLAN}",
        f"perl scan.sh {_PLAN}",
        f"./scan.sh {_PLAN} mechanics",
        f"timeout 5 ./scan.sh {_PLAN} mechanics",
        f"nohup ./scan.sh {_PLAN}",
        "bash scan.sh CLAUDE/Plan mechanics",
        "bash scan.sh CLAUDE mechanics",
        f"cd {_PLAN} && bash ../../../scan.sh . mechanics",
        f"source scan.sh {_PLAN}",
        f". scan.sh {_PLAN}",
    ],
)
def test_a_run_handed_a_directory_holding_an_artefact_is_reported(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    _assert_reported(handler.handle(payload))


@pytest.mark.parametrize("option", ["--dir=", "--dir "])
def test_a_folder_given_as_a_long_options_value_warns(
    handler: QuarantineArtefactReadGuardHandler, project: Path, option: str
) -> None:
    """GitHub #1082: the value of an option names a folder; it is no proof of a read."""
    payload = _hook_input("Bash", {"command": f"node scan.js {option}{_PLAN}"}, cwd=project)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert _PLAN in result.context[0]


def test_a_run_by_absolute_path_is_judged_the_same(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    command = f"{project / 'scan.sh'} {project / _PLAN} mechanics"
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    _assert_reported(handler.handle(payload))


def test_an_operand_only_the_shell_can_place_is_a_doubt(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    """GitHub #988, owner rule 41: a doubt warns; it is no proven reach, so it never denies."""
    payload = _hook_input("Bash", {"command": 'D=$(tool); bash scan.sh "$D" x'}, cwd=project)
    result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    assert result.context and "could NOT fully judge" in result.context[0]


def test_an_operand_whose_value_the_command_shows_is_judged(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    payload = _hook_input("Bash", {"command": f'D={_PLAN}; bash scan.sh "$D" x'}, cwd=project)
    _assert_reported(handler.handle(payload))


@pytest.mark.parametrize(
    "command",
    [
        "bash scan.sh clean mechanics",
        "python3 scan.py clean",
        "./scan.sh clean mechanics",
        "bash scan.sh",
        "./scan.sh --help",
        "python3 -m json.tool clean/notes.md",
        f"ls {_PLAN}",
        f"git -C {_PLAN} status",
        f"mkdir -p {_PLAN}/JOURNAL",
    ],
)
def test_a_run_handed_only_clean_paths_or_a_content_free_command_is_allowed(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        # The acceptance playbook's own probes (#933 CI): a background `&` ends the run,
        # so `wait $!` is a separate command, never the script's operands.
        "false && setsid ./scan.sh & wait $!",
        "set -euo pipefail; false && timeout 600 ./scan.sh & wait $!",
        "./scan.sh clean & wait $!",
        # An inline body is shell or program text, never a script file or a path.
        "bash -n -c 'git commit -m \"now allows `git branch` so it holds\"'",
        "bash -c 'echo `date`'",
        "bash -lc 'echo hi'",
        "sh -ec 'echo hi'",
        "python3 -c 'print(1)'",
        "node -e 'console.log(1)'",
        "perl -e 'print 1'",
        "ruby -e 'puts 1'",
    ],
)
def test_a_background_run_or_an_inline_body_is_no_script_operand(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        f"python3 -m pytest {_PLAN}",
        f"python -m pytest -q {_PLAN}",
        f"pypy3 -m json.tool {_PLAN}/PLAN.md",
        "python3 -m pytest tests/",
        "csh -fc 'echo hi'",
        "tcsh -fc 'echo hi'",
        "fish -lc 'echo hi'",
        "fish -c 'echo hi'",
        "ash -c 'echo hi'",
    ],
)
def test_a_module_run_or_a_clustered_inline_body_is_no_script_operand(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    """``python3 -m MODULE ARGS`` runs a module, not a script file; ``-c`` may sit in a cluster."""
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        f"ash scan.sh {_PLAN}",
        f"csh scan.sh {_PLAN}",
        f"tcsh scan.sh {_PLAN}",
        f"fish scan.sh {_PLAN}",
        f"mksh scan.sh {_PLAN}",
        f"python3 scan.py {_PLAN}",
    ],
)
def test_every_shell_run_on_a_script_is_judged_a_program_run(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    _assert_reported(handler.handle(payload))


def test_every_shell_head_is_a_script_interpreter() -> None:
    """The two sets agree: a head read as a shell is also recognised as an interpreter."""
    for shell in _SHELL_HEADS:
        assert _SCRIPT_INTERPRETER.fullmatch(shell), shell


@pytest.mark.parametrize(
    ("words", "head", "expected"),
    [
        (["python3", "-m", "pytest", "tests/"], "python3", False),
        (["pypy3", "-m", "pytest", "tests/"], "pypy3", False),
        (["python3", "scan.py", "tests/"], "python3", True),
        (["python3", "-u", "scan.py"], "python3", True),
        (["csh", "-fc", "echo hi"], "csh", False),
        (["ash", "x.sh", "qdir"], "ash", True),
    ],
)
def test_runs_a_program_stops_at_a_module_run(words: list[str], head: str, expected: bool) -> None:
    assert _runs_a_program(words, head) is expected


@pytest.mark.parametrize(
    "command",
    [
        f"./scan.sh {_PLAN} & wait $!",
        f"bash -e scan.sh {_PLAN} & wait",
    ],
)
def test_a_run_before_a_background_amp_is_still_judged(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    _assert_reported(handler.handle(payload))


def test_a_search_in_an_inline_body_is_still_denied(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    command = f"bash -c 'grep -rn x {_PLAN}'"
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.DENY
