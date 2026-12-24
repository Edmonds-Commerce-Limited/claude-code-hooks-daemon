"""The scratch-TTL release note says it supersedes the old instructions, and states the migration rule.

Plan 00665: a seat reading an older release's notes would follow scratch instructions that no
longer work (`--ttl-hours`, `--purpose`, a keep marker, `scratch-sweep-apply`). So the callout says
near its top that it supersedes them. It states the migration's exact date rule and what the
migration spares, so seats on the latest version see it before it acts (reviewer's condition on
the 24h notice). The callout moves from the holding area into the versioned guide at release
time, so it is found by name anywhere under CLAUDE/UPGRADES.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
CALLOUT_NAME = "scratch-by-declared-time-limit.md"


def _callout() -> str:
    found = sorted((REPO_ROOT / "CLAUDE" / "UPGRADES").rglob(CALLOUT_NAME))
    assert len(found) == 1, f"expected one {CALLOUT_NAME}, found {found}"
    return found[0].read_text(encoding="utf-8")


def test_it_says_near_the_top_that_it_supersedes_every_earlier_scratch_instruction() -> None:
    lines = [line for line in _callout().splitlines() if line.strip()]
    head = "\n".join(lines[:6])
    assert "supersedes the scratch instructions in every earlier release's notes" in head


def test_it_states_the_migrations_date_rule() -> None:
    text = _callout()
    assert "24 hours after" in text
    assert "The first time the upgraded daemon sees a checkout" in text
    assert "untracked/scratch-migration.json" in text


def test_it_says_what_the_migration_spares() -> None:
    text = _callout()
    assert "seen in the last 24 hours" in text
    assert "a process has its working directory inside" in text
    assert "holding a git repository" in text


def test_it_names_the_verb_that_cleans_done_worktrees() -> None:
    text = _callout()
    assert "bin/hooks-daemon worktree-reap --reap --whole" in text
    assert "a done worktree the automatic cleanup does not cover" in text


def test_it_says_auto_apply_is_gone() -> None:
    assert "scratch.sweep.auto_apply" in _callout()
