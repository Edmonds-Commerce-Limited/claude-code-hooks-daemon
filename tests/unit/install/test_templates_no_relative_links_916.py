"""GitHub #916: a shipped template carries no relative link that dies where it is installed.

Every markdown template is written into a client project at a configurable place:
the core documents under ``<docs dir>/core/``, ``PlanJournalling.md`` beside the plan
directory, the plan templates inside it. A relative link between two of them holds
only for the default layout, and a link into this repository's own tree never holds.
A client's docs QA then reports the link as dead (a coordination repository with its
docs under ``CLAUDE/coordination`` did). So a template names other documents as
plain text; a link inside a fenced example is not a link and is not checked, exactly
as docs QA does not check it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.markdown_links import extract_link_targets

_TEMPLATES = Path(__file__).resolve().parents[3] / "src/claude_code_hooks_daemon/install/templates"


def _relative_links(path: Path) -> list[str]:
    return [
        target
        for target in extract_link_targets(path.read_text(encoding="utf-8"))
        if "://" not in target and not target.startswith(("#", "mailto:"))
    ]


def _templates() -> list[Path]:
    return sorted(_TEMPLATES.rglob("*.md"))


def test_the_templates_are_found() -> None:
    names = {path.name for path in _templates()}
    assert {"PlanWorkflow.core.md", "PlanJournalling.md"} <= names


@pytest.mark.parametrize("path", _templates(), ids=lambda path: str(path.relative_to(_TEMPLATES)))
def test_a_template_carries_no_relative_link(path: Path) -> None:
    assert _relative_links(path) == []


def test_a_fenced_example_link_is_not_a_link() -> None:
    text = "Index:\n\n```markdown\n- [00001](00001-example-plan/PLAN.md)\n```\n"
    assert extract_link_targets(text) == []
