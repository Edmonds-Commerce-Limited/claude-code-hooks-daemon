"""Pin: no branch removal, park or block message asks a human (Plan 00637 D11).

The human is never asked to delete a branch, nor to confirm or approve its
removal. Every string literal in the daemon source that talks about a branch,
worktree or remote ref and also asks a person to act is a failure here. The
route for work nobody wants is the no-value verdict (`branch-reject`), which
an independent reviewer decides, never a person.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Final

import pytest

SRC_ROOT: Final[Path] = Path(__file__).resolve().parents[2] / "src" / "claude_code_hooks_daemon"

_PERSON = r"(?:human|owner|user|operator|person)"
#: A message asking a person to act: ask, escalate, confirm, delete, decide.
ASKS_A_HUMAN: Final[re.Pattern[str]] = re.compile(
    rf"\bask(?:ing)?\s+(?:a\s+|the\s+|your\s+)?{_PERSON}"
    rf"|\bescalat\w*\s+to\s+(?:a\s+|the\s+)?{_PERSON}"
    rf"|\b{_PERSON}\s+(?:confirmed|deletes|files\s+or\s+deletes|must\s+decide"
    r"|to\s+(?:run|remove|delete|decide|confirm|approve))"
    rf"|\bconfirm\w*\s+with\s+(?:a\s+|the\s+)?{_PERSON}"
    r"|\bhuman[- ]only\b|\bfor\s+the\s+owner\b|\bthe\s+human\s+who\s+owns",
    re.IGNORECASE,
)
#: The subject the removal, park and block messages are about.
ABOUT_A_BRANCH: Final[re.Pattern[str]] = re.compile(
    r"\bbranch|\bworktree|\bremote\s+(?:ref|delete)|\bpark|\bremoval|\bverdict|\blimit\b",
    re.IGNORECASE,
)
#: Stand-in rulings (what a delegate may not decide) name branch deletes among the
#: things reserved to a person; they are policy for a delegate, not a removal message.
STAND_IN_POLICY: Final[frozenset[str]] = frozenset(
    {"handlers/stop/auto_continue_stop.py", "utils/stand_in_cron.py"}
)
_SEGMENT_SPLIT: Final[re.Pattern[str]] = re.compile(r"\.\s+|[|\n]+")


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _text_of(node: ast.expr) -> str | None:
    """The text of a string literal, with a placeholder for each f-string field."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "{}"
            for part in node.values
        )
    return None


def human_asks_in(path: Path) -> list[str]:
    """Segments of string literals in ``path`` that ask a person about a branch."""
    if path.relative_to(SRC_ROOT).as_posix() in STAND_IN_POLICY:
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstring_nodes(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.expr) or id(node) in skip:
            continue
        text = _text_of(node)
        if text is None:
            continue
        for segment in _SEGMENT_SPLIT.split(text):
            if ASKS_A_HUMAN.search(segment) and ABOUT_A_BRANCH.search(segment):
                found.append(f"{path.relative_to(SRC_ROOT)}:{node.lineno}: {segment.strip()}")
    return found


def test_the_pin_recognises_a_human_ask() -> None:
    """The detector fires on the old wordings and stays quiet on the new ones."""
    asks = [
        "delete the branch only when the human deletes it themselves",
        "a branch is deleted when nothing is lost or a human confirmed it",
        "or ask the human who owns the branch to decide",
        "remote delete of origin/x is for the owner",
        "a branch is human-only, so ask the human to run it",
    ]
    for text in asks:
        assert ASKS_A_HUMAN.search(text) and ABOUT_A_BRANCH.search(text), text
    quiet = "take the branch through `hooks-daemon branch-reject request <name>`"
    assert not ASKS_A_HUMAN.search(quiet)


def test_no_branch_message_asks_a_human() -> None:
    """No removal, park or block message tells a person to delete, confirm or approve."""
    offenders: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        offenders.extend(human_asks_in(path))
    if offenders:
        pytest.fail("messages that ask a human about a branch:\n" + "\n".join(offenders))
