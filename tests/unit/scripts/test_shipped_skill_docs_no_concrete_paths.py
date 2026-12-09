"""Shipped skill docs must not embed a concrete absolute home or workspace path."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_ROOTS = (
    REPO_ROOT / "src" / "claude_code_hooks_daemon" / "skills",
    REPO_ROOT / ".claude" / "skills",
)
CONCRETE_PATH = re.compile(r"(?<![\w.<>-])/(?:workspace|home|Users|root)/")


def _skill_docs() -> list[Path]:
    return sorted(doc for root in SKILL_ROOTS for doc in root.rglob("*.md"))


def test_skill_docs_are_discovered() -> None:
    """The guard must scan real files, not silently pass on an empty set."""
    assert _skill_docs()


@pytest.mark.parametrize("doc", _skill_docs(), ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_skill_doc_has_no_concrete_checkout_path(doc: Path) -> None:
    """A shipped skill doc uses placeholders, never a concrete checkout path."""
    offenders = [
        f"{number}: {line.strip()}"
        for number, line in enumerate(doc.read_text().splitlines(), start=1)
        if CONCRETE_PATH.search(line)
    ]
    assert not offenders, f"concrete absolute path in {doc}: {offenders}"
