"""An unreadable command is a delete only when its text could carry a ref delete (#757, #851)."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_PROSE = "printf '%s\\n' \"the merge's head sha gh run list\""

_NOT_DELETES = [
    "printf '%s\\n' \"the merge's head sha gh run list\" | cat >/dev/null",
    "printf '%s\\n' \"the merge's head sha gh run list\" | timeout 5 cat",
    "printf '%s\\n' \"the merge's head sha gh run list\" | cat",
    "printf '%s\\n' \"the merge head sha gh run list\" | cat >/dev/null",
    "printf '%s\\n' \"the merge's head sha run list\" | cat >/dev/null",
    'gh issue create --repo o/r --title "the branch\'s restart" --body-file f.md',
    'gh issue close 604 --comment "the play\'s own copy"',
    "gh api -X PATCH repos/a/b/issues/1 -f state=closed",
    "gh api 'repos/o/r/git/trees/abc?recursive=1' --jq "
    "'.truncated, (.tree[] | select(.path | test(\"^src/.*_(linux|windows)(_test)?\\\\.go$\")) | .path)'",
    "gh api repos/o/r/issues --jq '.[] | \"the default branch's name\"' >/dev/null; echo \"it's\"",
    "for p in 1 2; do gh api repos/o/r/pulls/$p --jq '.title' 2>&1; done; echo \"it's\"",
    "gh api repos/o/r/contents/$DIR --jq '.[0:9]' 2>/dev/null; echo \"it's\" | cat > /dev/null",
]

_DELETES = [
    "gh api -X DELETE repos/o/r/git/refs/heads/x",
    "gh api --method DELETE repos/o/r/git/refs/heads/x",
    "gh pr merge 5 --delete-branch",
    "timeout 5 gh api -X DELETE repos/o/r/git/refs/heads/x",
    "timeout 5 gh api --method DELETE repos/o/r/git/refs/heads/x",
    "timeout 5 gh pr merge 5 --delete-branch",
    "bash -c 'gh api -X DELETE repos/o/r/git/refs/heads/x'",
    "bash -c 'gh pr merge 5 --delete-branch'",
    f"{_PROSE}; gh api -X DELETE repos/o/r/git/refs/heads/x",
    f"{_PROSE}; gh api --method DELETE repos/o/r/git/refs/heads/x",
    f"{_PROSE}; gh pr merge 5 --delete-branch",
    'gh api -X DELETE "repos/o/r/git/refs/heads/$BRANCH"',
    'gh api --method DELETE "repos/o/r/git/refs/heads/$BRANCH"',
    "for b in $BRANCHES; do gh api -X DELETE repos/o/r/git/refs/heads/$b; done",
    "gh pr merge $N --delete-branch",
]


@pytest.mark.parametrize("command", _NOT_DELETES)
def test_unreadable_text_without_delete_markers_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _DELETES)
def test_unreadable_text_with_delete_markers_stays_a_delete(command: str) -> None:
    assert names_a_gh_delete(command) is True
