"""A directory handed to a script or program run is a recursive read of that directory.

The quarantine guard never reads a script file's text, so it cannot see that a script
searches the directory it is handed. A run of a script or program (an interpreter with a
script, a path-qualified executable, ``source``/``.``) whose operand is a directory holding
a DETAIL artefact is therefore judged as the recursive read it can be, whatever the
interpreter. An operand only the shell can place is a doubt, and is denied. A run handed
only clean directories, or nothing, is allowed.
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

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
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


@pytest.mark.parametrize(
    "command",
    [
        f"bash scan.sh {_PLAN} mechanics",
        f"sh scan.sh {_PLAN} mechanics",
        f"bash -e ./scan.sh {_PLAN} mechanics",
        f"python3 scan.py {_PLAN}",
        f"node scan.js --dir={_PLAN}",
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
def test_a_run_handed_a_directory_holding_an_artefact_is_denied(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.DENY


def test_a_run_by_absolute_path_is_judged_the_same(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    command = f"{project / 'scan.sh'} {project / _PLAN} mechanics"
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.DENY


def test_an_operand_only_the_shell_can_place_is_a_doubt(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    payload = _hook_input("Bash", {"command": f'D={_PLAN}; bash scan.sh "$D" x'}, cwd=project)
    assert handler.handle(payload).decision == Decision.DENY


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
        f"./scan.sh {_PLAN} & wait $!",
        f"bash -e scan.sh {_PLAN} & wait",
        f"bash -c 'grep -rn x {_PLAN}'",
    ],
)
def test_a_run_before_a_background_amp_or_an_inline_reader_is_still_judged(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    payload = _hook_input("Bash", {"command": command}, cwd=project)
    assert handler.handle(payload).decision == Decision.DENY
