"""A folder handed to a script or program is a doubt, not a read (GitHub #1082).

``./tool DIR`` and ``./tool --root DIR`` say where the tool works; whether it prints a
file below DIR is not known, so the call is allowed with an advisory that names the
folder. The daemon's own launcher, known by its real path and never by its spelling,
prints none. An artefact written out anywhere in the command is refused.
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
from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils.lexical_reach import lexical_reach

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_PLAN = "CLAUDE/Plan/00001-topic"
_ARTEFACT = f"{_PLAN}/topic-opus-security-DETAIL.md"


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project with an artefact, two scripts, and the daemon's launcher behind a link."""
    root = tmp_path / "project"
    for relative in ("bin/hooks-daemon", "scan.sh", "other/bin/hooks-daemon"):
        script = root / relative
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("#!/bin/sh\necho ok\n")
    (root / _PLAN).mkdir(parents=True)
    (root / _ARTEFACT).write_text("raw")
    (root / "clean").mkdir()
    linked = root / ".claude" / "hooks-daemon" / "bin"
    linked.mkdir(parents=True)
    (linked / "hooks-daemon").symlink_to(root / "bin" / "hooks-daemon")
    monkeypatch.setattr(guard, "daemon_bin_path", lambda: linked / "hooks-daemon")
    _indexed(handler, root, monkeypatch)
    return root


def _judge(handler: QuarantineArtefactReadGuardHandler, root: Path, command: str) -> GatingResult:
    command = command.replace("ROOT", str(root))
    return handler.handle(_hook_input("Bash", {"command": command}, cwd=root))


@pytest.mark.parametrize(
    "command",
    [
        "bin/hooks-daemon worktree-reap --project-root ROOT",
        "bin/hooks-daemon worktree-reap --project-root=ROOT",
        "bin/hooks-daemon status --project-root .",
        "./bin/hooks-daemon worktree-reap --reap --whole --only x --project-root ROOT > out.txt",
        "ROOT/bin/hooks-daemon --project-root ROOT status",
        ".claude/hooks-daemon/bin/hooks-daemon status --project-root ROOT",
        "cd clean && ../bin/hooks-daemon status --project-root ..",
        "timeout 60 bin/hooks-daemon status --project-root ROOT",
        './bin/hooks-daemon status --project-root "$D"',
        "./scan.sh --root clean",
    ],
)
def test_the_daemons_own_launcher_and_a_clean_folder_pass_in_silence(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    result = _judge(handler, project, command)
    assert result.decision == Decision.ALLOW
    assert not result.context


@pytest.mark.parametrize(
    "command",
    [
        "./scan.sh --root ROOT",
        "./scan.sh --root=ROOT",
        "bash scan.sh --root CLAUDE x",
        "python3 tools/scan.py --root CLAUDE",
        # The same spelling below another folder is another program.
        "other/bin/hooks-daemon status --project-root ROOT",
        "cd other && bin/hooks-daemon status --project-root ROOT",
        'cd "$D" && bin/hooks-daemon status --project-root ROOT',
        "./scan.sh ROOT",
        "./scan.sh .",
        "./scan.sh CLAUDE/Plan",
        "./scan.sh -v CLAUDE/Plan",
        "./scan.sh -- CLAUDE/Plan",
        "./scan.sh --root clean CLAUDE/Plan",
        "./scan.sh CLAUDE/Plan/*",
        "cd ROOT && python3 -I tools/look.py ROOT",
        "python3 -I tools/look.py CLAUDE | cut -c 1-80",
        "source scan.sh CLAUDE",
        # A word the guard cannot place is a doubt too.
        "./scan.sh CLAUDE/Plan/@(00001-topic)",
    ],
)
def test_a_folder_handed_to_a_program_is_reported_not_refused(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    result = _judge(handler, project, command)
    assert result.decision == Decision.ALLOW
    assert result.context
    assert "could NOT fully judge" in result.context[0]


@pytest.mark.parametrize("command", ["./scan.sh --root CLAUDE", "./scan.sh x CLAUDE clean"])
def test_the_advisory_names_the_folder(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    result = _judge(handler, project, command)
    assert f"`{project}/CLAUDE`" in result.context[0]


def test_a_refused_search_names_the_folder_that_led_to_it(
    handler: QuarantineArtefactReadGuardHandler, project: Path
) -> None:
    result = _judge(handler, project, "git status --short; grep -r x CLAUDE")
    assert result.decision == Decision.DENY
    assert f"`{project}/CLAUDE`" in (result.reason or "")


@pytest.mark.parametrize(
    "command",
    [
        f"./scan.sh {_ARTEFACT}",
        f"./scan.sh clean {_ARTEFACT}",
        f"python3 -I tools/look.py ROOT/{_ARTEFACT}",
        f"./scan.sh {_PLAN}/topic*",
        "./scan.sh CLAUDE; grep -r x CLAUDE",
        f"./scan.sh --file {_ARTEFACT}",
        f"./scan.sh --file={_ARTEFACT}",
        f"./scan.sh --file {_PLAN}/topic*",
        f"bin/hooks-daemon probe --file {_ARTEFACT}",
        "bin/hooks-daemon status --project-root ROOT; grep -r x CLAUDE",
        "./scan.sh --root ROOT && cat CLAUDE/Plan/*/*",
        "grep -r --include '*.md' x CLAUDE",
    ],
)
def test_a_read_that_is_known_is_still_refused(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str
) -> None:
    assert _judge(handler, project, command).decision == Decision.DENY


@pytest.mark.parametrize(
    ("command", "reached"),
    [
        ("./scan.sh --root CLAUDE", False),
        ("./scan.sh --root=CLAUDE", False),
        ("./scan.sh --root clean CLAUDE", False),
        ("./scan.sh -v CLAUDE", False),
        (f"./scan.sh {_PLAN}/topic*", True),
        ("grep -r x CLAUDE", True),
    ],
)
def test_the_check_after_a_stopped_scan_uses_the_same_rule(
    handler: QuarantineArtefactReadGuardHandler, project: Path, command: str, reached: bool
) -> None:
    index = handler._index(handler._effective_globs())
    assert index is not None
    found = lexical_reach(command, str(project), index, program_operands=True)
    assert (found is not None) is reached
