"""GitHub #1084: a new script run by path is judged, and a finding in it is a warning.

Only a script git does not track, and only a firm finding: a tracked script has been
through review, and a script that could not be judged stays silent.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said

from claude_code_hooks_daemon.core import Decision

_ = project

_READS = f"#!/bin/bash\ncat x/sub/{_PROTECTED}\n"


@pytest.fixture
def scripts(project: Path) -> Path:
    """The project as a git repository, with a new script that names a protected file."""
    if not (project / ".git").exists():
        _git(project, "init", "--quiet")
    (project / "c" / "new.sh").write_text(_READS)
    (project / "c" / "clean.sh").write_text("#!/bin/bash\necho hello\n")
    return project


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        timeout=git_setup_timeout(),
    )


@pytest.mark.parametrize(
    "command",
    [
        "bash c/new.sh",
        "bash -x c/new.sh one two",
        "sh -o pipefail c/new.sh",
        "./c/new.sh",
        "c/new.sh | wc -l",
        "source c/new.sh",
        ". c/new.sh",
        "cd c && ./new.sh",
        "echo start; timeout 20 bash c/new.sh",
    ],
)
def test_a_new_script_naming_a_protected_file_is_warned_about(scripts: Path, command: str) -> None:
    decision, said = _said(command, scripts)

    assert decision is Decision.ALLOW
    assert "new.sh" in said
    assert "git does not track" in said


@pytest.mark.parametrize(
    "command",
    [
        "bash c/clean.sh",
        "bash c/missing.sh",
        "cat c/new.sh",
        "bash -c 'echo hi' c/new.sh",
        "bash -n c/new.sh",
        "echo c/new.sh",
    ],
)
def test_any_other_command_is_quiet(scripts: Path, command: str) -> None:
    assert _said(command, scripts) == (Decision.ALLOW, "")


def test_a_tracked_script_is_not_judged(scripts: Path) -> None:
    _git(scripts, "add", "-f", "c/new.sh")

    assert _said("bash c/new.sh", scripts) == (Decision.ALLOW, "")


def test_a_program_that_is_no_shell_script_is_not_read_as_one(scripts: Path) -> None:
    (scripts / "c" / "tool").write_text(_READS.replace("/bin/bash", "/usr/bin/env python3"))

    assert _said("./c/tool", scripts) == (Decision.ALLOW, "")


def test_a_script_that_could_not_be_judged_stays_silent(scripts: Path) -> None:
    (scripts / "c" / "open.sh").write_text('#!/bin/bash\nbash -s < "$1"\n')

    assert _said("bash c/open.sh", scripts) == (Decision.ALLOW, "")


def test_the_same_text_written_out_is_still_refused(scripts: Path) -> None:
    decision, _said_text = _said(f"bash c/new.sh; cat x/sub/{_PROTECTED}", scripts)

    assert decision is Decision.DENY
