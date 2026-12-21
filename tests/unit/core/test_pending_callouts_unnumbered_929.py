"""GitHub #929: a pending callout carries no ordinal, so parallel PRs cannot collide.

Each PR used to take the next free NNN from the main it branched from, so PRs open
at the same time took the same number and the second to land was renamed by hand.
The release folds callouts under their audience headings, so arrival order bought
nothing the rename did not cost. A callout is now named by its slug alone; the
release step moves every callout, whatever its name. Names already carrying an
ordinal stay valid until the release that folds them in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.release_slate import (
    CALLOUT_NAME_PATTERN,
    PENDING_RELEASE_NOTES_DIR,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    "name",
    ["worktree-copy-guard-reads-a-quoted-path.md", "a.md", "x2-y.md", "079-legacy-name.md"],
)
def test_a_callout_name_is_a_slug_or_a_legacy_ordinal(name: str) -> None:
    assert CALLOUT_NAME_PATTERN.fullmatch(name)


@pytest.mark.parametrize(
    "name",
    [
        "7-short-ordinal.md",
        "1234-long-ordinal.md",
        "Upper-case.md",
        "space here.md",
        "x.txt",
        "-x.md",
    ],
)
def test_a_malformed_callout_name_is_refused(name: str) -> None:
    assert not CALLOUT_NAME_PATTERN.fullmatch(name)


def _text(relative: str) -> str:
    return (_REPO_ROOT / relative).read_text(encoding="utf-8")


def test_the_readme_names_callouts_by_slug_alone() -> None:
    readme = _text(f"{PENDING_RELEASE_NOTES_DIR}/README.md")
    naming = readme.split("## File naming", 1)[1].split("\n## ", 1)[0]
    assert "kebab-case-slug.md" in naming
    assert "NNN" not in naming, "the naming rule must not ask a PR to pick an ordinal"


@pytest.mark.parametrize(
    "doc", ["CLAUDE/development/RELEASING.md", ".claude/agents/release-agent.md"]
)
def test_the_release_step_takes_every_callout_whatever_its_name(doc: str) -> None:
    text = _text(doc)
    for ordinal_only in ("NNN-*.md", "[0-9][0-9][0-9]-*.md"):
        assert ordinal_only not in text, f"{doc} still selects callouts by {ordinal_only}"
