"""``git tag`` counts as a write only when it is given a tag to make, move or delete.

``git status; git tag -l 'v3*'`` was refused by ``bash_safe_mode`` where it asks for a safety
prelude only before a write, and ``verification_result_gate`` warned about the listing.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.verification_result_gate import (
    VerificationResultGateHandler,
    statements_contain_mutator,
)


@pytest.mark.parametrize(
    "statement",
    [
        "git tag",
        "git tag -l",
        "git tag -l 'v3*'",
        "git tag --list 'v3*'",
        "git -C sub tag --sort=-creatordate",
        "git tag -n3",
        "git tag -n3 --format='%(refname)'",
        "git tag --contains HEAD",
        "git tag --contains=HEAD",
        "git tag --no-contains HEAD",
        "git tag --points-at HEAD",
        "git tag --merged main",
        "git tag --no-merged=main",
        "git tag -v v1.0.0",
        "git tag --verify v1.0.0",
        "git tag 2>&1 | sort",
        "git tag | grep v3",
        "git tag # every one",
        "git tag -l 'v3 *' # all",
    ],
)
def test_a_listing_writes_nothing(statement: str) -> None:
    assert not statements_contain_mutator([statement])


@pytest.mark.parametrize(
    "statement",
    [
        "git tag v1.0.0",
        "git tag -a v1.0.0 -m x",
        "git tag -s v1.0.0",
        "git tag -d v1.0.0",
        "git tag -f v1.0.0 HEAD~1",
        "git tag --delete v1.0.0",
        "git -C sub tag v1.0.0",
        "git tag -F note.txt v1.0.0",
        "git tag -l && git tag v1.0.0",
        "git tag -l | git tag v1.0.0",
        'git tag "$T"',
        # A listing option inside a message or a comment is text, not an option.
        "git tag -a v1 -m 'fix the -l option'",
        "git tag -a v1 -m 'x --contains y'",
        "git tag -a v1 -m 'see --merged main'",
        'git tag -a v1 -m "the -l option"',
        "git tag v1 # -l",
        'git tag "$(next_tag)" -m x',
    ],
)
def test_a_tag_that_is_made_moved_or_deleted_is_a_write(statement: str) -> None:
    assert statements_contain_mutator([statement])


def test_a_verifier_before_a_listing_is_no_finding() -> None:
    event = {"tool_name": "Bash", "tool_input": {"command": "yamllint a.yml\ngit tag -l"}}
    assert not VerificationResultGateHandler().handle(event).context
