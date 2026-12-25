"""An `ls`, a plan path and a number pattern in separate statements are no scan (GitHub #1120)."""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_plan_number_helper_inside_plan_listing import (
    _bash,
    _handler,
    _project_root,
    _reset_data_layer,
)

__all__ = ["_project_root", "_reset_data_layer"]


@pytest.mark.parametrize(
    "command",
    [
        "git log --oneline -E --grep='R25([^0-9]|$)' | cut -c1-170; "
        "ls -l untracked/scratch/t/f.txt; git show abc -- CLAUDE/Plan docs",
        "ls -l untracked/x && git show abc -- CLAUDE/Plan && grep '[0-9]' notes.md",
        "ls CLAUDE/Plan/ && grep -c '[0-9]' notes.md",
        "ls CLAUDE/Plan/\ngrep -c '^[0-9]' notes.md",
        "ls CLAUDE/Plan/ && git log --grep='[0-9]'",
        "ls CLAUDE/Plan/ | cat; git log -1 | grep '^[0-9]'",
    ],
)
def test_separate_statements_are_judged_on_their_own(tmp_path: Path, command: str) -> None:
    assert _handler(tmp_path).matches(_bash(command)) is False


@pytest.mark.parametrize(
    "command",
    [
        "ls CLAUDE/Plan/ | grep -E '^[0-9]+'",
        "cd /x && ls CLAUDE/Plan | grep '[0-9]' && echo done",
        "echo a; ls CLAUDE/Plan | cat | grep '^[0-9]'",
        "ls CLAUDE/Plan |\n  grep '^[0-9]'",
        "N=$(ls CLAUDE/Plan | grep '^[0-9]'); echo $N",
        "bash -c \"ls CLAUDE/Plan | grep '^[0-9]'\"",
        "bash -c \"cd x; ls CLAUDE/Plan | grep '^[0-9]'\"",
        "grep '^[0-9]' <(ls CLAUDE/Plan)",
        "{ ls CLAUDE/Plan; ls docs; } | grep '^[0-9]'",
        "(ls CLAUDE/Plan; ls docs) | grep '^[0-9]'",
        "for d in CLAUDE/Plan; do ls CLAUDE/Plan; done | grep '^[0-9]'",
        "if true; then ls CLAUDE/Plan | egrep '^[0-9]'; fi",
    ],
)
def test_a_listing_piped_to_a_number_filter_is_a_scan(tmp_path: Path, command: str) -> None:
    assert _handler(tmp_path).matches(_bash(command)) is True
