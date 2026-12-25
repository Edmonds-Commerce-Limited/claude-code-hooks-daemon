"""write_protected_paths: a git query over a loop variable writes no file (GitHub #1026).

``for b in $(git branch -r); do git cherry main "$b"; done`` hands ``git cherry`` a word
nobody can place. What it prints depends on that word; that it writes nothing does not.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_write_protected_paths_operands_after_substitution import (
    _decision,
    guard,
    root,
)

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)

__all__ = ["guard", "root"]

_LOOP = "for b in $(git branch -r); do {}; done"

QUERIES = [
    'git cherry main "$b"',
    'echo "$(git cherry main "$b")"',
    'git merge-base --is-ancestor "$b" main',
    'git rev-list --count main.."$b"',
    'git rev-list --count main "$b"',
    'git for-each-ref --contains "$b"',
    'git show-ref "$b"',
    'git describe "$b"',
    'git name-rev "$b"',
    'git ls-remote origin "$b"',
    'git branch --contains "$b"',
    'git diff-index "$b"',
]

WRITERS = [
    'git checkout main -- "$b"',
    'git restore "$b"',
    'git apply "$b"',
    'git rm "$b"',
    'git cherry main "$b" > kit/record.toml',
    "git rev-list main | tee kit/record.toml",
    'git diff-index --output=kit/record.toml "$b"',
]


@pytest.mark.parametrize("body", QUERIES)
def test_a_query_is_allowed(guard: WriteProtectedPathsHandler, root: Path, body: str) -> None:
    assert _decision(guard, root, _LOOP.format(body)) == "allow"


@pytest.mark.parametrize("body", WRITERS)
def test_a_writer_stays_refused(guard: WriteProtectedPathsHandler, root: Path, body: str) -> None:
    assert _decision(guard, root, _LOOP.format(body)) == "deny"


def test_a_redirect_nobody_can_place_is_judged_as_for_any_reader(
    guard: WriteProtectedPathsHandler, root: Path
) -> None:
    said = {
        _decision(guard, root, _LOOP.format(f'{reader} > "$b"'))
        for reader in ("echo x", "git log", "git cherry main")
    }
    assert len(said) == 1
