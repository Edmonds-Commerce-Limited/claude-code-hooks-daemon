"""The real rule set renders whole, and the resident block stays within budget.

Two defects this guards, both found in a client's CLAUDE.md:

1. A ``|`` in a rule's text split its table row, even inside a code span, and
   the GFM parser dropped the surplus cells, so the Fix of R-CURL-PIPE-SHELL
   (and every other rule with a pipe) silently vanished from the block.
2. Every enforced rule was a padded four-column table row, and nothing measured
   the block, so it grew to about 150k characters without anyone noticing.

Both are checked over EVERY discovered handler, with nothing promoted, which is
a fresh install's default and the largest the progressive tier can be.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import ClaudeMdConfig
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


def _real_handlers() -> list[_RealGuidance]:
    discovered = discover_handler_rules()
    assert len(discovered) > 50, "discovery found too few handlers to be the real set"
    return [_RealGuidance(h.config_key, h.claude_md, h.rules) for h in discovered]


def _block(tmp_path: Path, rules_format: str) -> str:
    (tmp_path / "CLAUDE.md").write_text("# Project\n")
    ClaudeMdInjector(
        workspace_root=tmp_path, handlers=_real_handlers(), rules_format=rules_format
    ).inject()
    content = (tmp_path / "CLAUDE.md").read_text()
    start = content.index("<hooksdaemon>")
    end = content.index("</hooksdaemon>") + len("</hooksdaemon>")
    return content[start:end]


def _table_rows(block: str) -> list[str]:
    lines = block.splitlines()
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
    rows = _table_rows(_block(tmp_path, "table"))
    assert len(rows) == len(_all_rule_ids())
    broken = [row for row in rows if len(_UNESCAPED_PIPE.split(row)) != 6]
    assert broken == [], f"rows that do not split into 4 cells: {broken}"


@pytest.mark.parametrize("rule_id", _PIPE_BEARING_RULES)
def test_a_pipe_bearing_rule_keeps_its_fix_in_the_table(tmp_path: Path, rule_id: str) -> None:
    row = next(r for r in _table_rows(_block(tmp_path, "table")) if r.startswith(f"| {rule_id} "))
    cells = [cell.strip() for cell in _UNESCAPED_PIPE.split(row)[1:-1]]
    assert len(cells) == 4
    assert cells[3], f"{rule_id} lost its Fix cell: {row}"


@pytest.mark.parametrize("rule_id", _PIPE_BEARING_RULES)
def test_a_pipe_bearing_rule_keeps_its_fix_in_the_list(tmp_path: Path, rule_id: str) -> None:
    line = next(
        line for line in _block(tmp_path, "list").splitlines() if line.startswith(f"- {rule_id}: ")
    )
    assert " -> " in line and line.rsplit(" -> ", 1)[1].strip(), line


def test_every_rule_has_one_list_line(tmp_path: Path) -> None:
    lines = _block(tmp_path, "list").splitlines()
    for rule_id in _all_rule_ids():
        assert sum(line.startswith(f"- {rule_id}: ") for line in lines) == 1, rule_id


def test_the_default_block_is_within_the_default_size_limit(tmp_path: Path) -> None:
    """The size gate: growth past the budget fails here, not in a client's CLAUDE.md.

    Every handler is included and nothing is promoted, so this is the largest
    block a default install can generate. Raise the limit only deliberately,
    with the reason in the commit, and say it in the release notes.
    """
    limit = ClaudeMdConfig().max_block_chars
    block = _block(tmp_path, ClaudeMdConfig().rules_format)
    assert len(block) <= limit, f"default block is {len(block)} chars, budget {limit}"
