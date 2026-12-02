"""Every rule of the real rule set renders as a whole table row.

A ``|`` in a rule's text split its table row, even inside a code span, and the
GFM parser dropped the surplus cells, so the Fix of R-CURL-PIPE-SHELL (and of
every other rule with a pipe) silently vanished from the injected CLAUDE.md
block. This builds the block from EVERY discovered handler, with nothing
promoted so every rule is a row, and checks each row. The table is the
``claude_md.rules_format: table`` escape hatch since Plan 00644 made the tiered
layout the default, so the format is asked for explicitly.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.claude_md_format import ClaudeMdRulesFormat
from claude_code_hooks_daemon.core.claude_md_injector import ClaudeMdInjector
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.rule_explain.lookup import discover_handler_rules

_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
_PIPE_BEARING_RULES = ("R-CURL-PIPE-SHELL", "R-PIPE-TO-TAIL", "R-ERROR-HIDING")


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _project_context() -> None:
    """Handlers that read ProjectContext in ``__init__`` must be constructed, not skipped."""
    if not ProjectContext.is_initialized():
        ProjectContext.initialize(_project_root() / ".claude" / "hooks-daemon.yaml")


class _RealGuidance:
    """One discovered handler's guidance and rules, as the injector reads them."""

    def __init__(self, name: str, claude_md: str | None, rules: tuple[Rule, ...]) -> None:
        self.name = name
        self._claude_md = claude_md
        self._rules = list(rules)

    def get_claude_md(self) -> str | None:
        return self._claude_md

    def get_acceptance_tests(self) -> list[Any]:
        return []

    def get_rules(self) -> list[Rule]:
        return self._rules


def _table_rows(tmp_path: Path) -> list[str]:
    discovered = discover_handler_rules()
    assert len(discovered) > 50, "discovery found too few handlers to be the real set"
    handlers = [_RealGuidance(h.config_key, h.claude_md, h.rules) for h in discovered]
    (tmp_path / "CLAUDE.md").write_text("# Project\n")
    ClaudeMdInjector(
        workspace_root=tmp_path, handlers=handlers, rules_format=ClaudeMdRulesFormat.TABLE
    ).inject()
    lines = (tmp_path / "CLAUDE.md").read_text().splitlines()
    header = next(i for i, line in enumerate(lines) if line.startswith("| ID"))
    rows = []
    for line in lines[header + 2 :]:
        if not line.startswith("|"):
            break
        rows.append(line)
    return rows


def _all_rule_ids() -> set[str]:
    return {rule.rule_id for handler in discover_handler_rules() for rule in handler.rules}


def test_the_rules_that_carry_a_pipe_are_still_declared() -> None:
    """Precondition: the named rules exist, or the checks below test nothing."""
    assert set(_PIPE_BEARING_RULES) <= _all_rule_ids()


def test_every_table_row_has_exactly_four_cells(tmp_path: Path) -> None:
    rows = _table_rows(tmp_path)
    assert len(rows) == len(_all_rule_ids())
    broken = [row for row in rows if len(_UNESCAPED_PIPE.split(row)) != 6]
    assert broken == [], f"rows that do not split into 4 cells: {broken}"


@pytest.mark.parametrize("rule_id", _PIPE_BEARING_RULES)
def test_a_pipe_bearing_rule_keeps_its_fix(tmp_path: Path, rule_id: str) -> None:
    row = next(r for r in _table_rows(tmp_path) if r.startswith(f"| {rule_id} "))
    cells = [cell.strip() for cell in _UNESCAPED_PIPE.split(row)[1:-1]]
    assert len(cells) == 4
    assert cells[3], f"{rule_id} lost its Fix cell: {row}"
