"""GitHub #757 (B): `alias` and quoted message text are no remote delete by themselves.

`alias` is a trigger token, read anywhere in the text. That made two harmless shapes
refuse as a remote branch delete:

* `gh alias list`, which only prints the alias config; and
* a quoted message piped to `teamchat` (`printf '%s\\n' '<text naming gh and alias>' |
  teamchat say ...`). `teamchat` reads its stdin as message text and runs nothing, as it
  already does for a heredoc body.

`gh alias set|import|delete` and a pipe into a program that runs its input keep the
strict reading, and a refusal now names the trigger token it read.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteNotCanonical,
    gh_delete_routes,
    names_a_gh_delete,
)

_MESSAGE = (
    "printf '%s\\n' 'Queue change: read the repro, a for-loop of job reads through gh api "
    "and gh alias list are denied as a remote branch delete'"
)


@pytest.mark.parametrize(
    "command",
    [
        "gh alias list",
        "gh alias list --repo o/r",
        f"{_MESSAGE} | teamchat say --to-coordinator --team t",
        f"{_MESSAGE} | timeout 28 teamchat say --to-coordinator --team t",
        f"{_MESSAGE} | timeout 28 teamchat reply '$abc' --team t",
        "echo 'gh alias set rm \"pr merge --delete-branch\"' | teamchat say --to x",
    ],
    ids=[
        "alias-list",
        "alias-list-with-option",
        "message-to-teamchat",
        "message-to-teamchat-behind-timeout",
        "message-reply-behind-timeout",
        "delete-words-in-a-message",
    ],
)
def test_an_alias_listing_or_a_message_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False
    assert gh_delete_routes(command) == []


@pytest.mark.parametrize(
    "command",
    [
        "gh alias set rm 'api -X DELETE repos/o/r/git/refs/heads/x'",
        "gh alias import aliases.yml",
        "gh alias delete rm",
        "echo 'gh pr close 5 -d' | sh",
        "printf '%s\\n' 'gh alias set rm x' | bash",
        "printf '%s\\n' 'gh pr close 5 -d' | timeout 28 sh",
        "printf '%s\\n' 'hi' | teamchat say --to x && gh alias set rm 'pr merge -d'",
        "true && gh alias set rm 'pr merge -d'",
    ],
    ids=[
        "alias-set-delete",
        "alias-import",
        "alias-delete",
        "message-piped-to-a-shell",
        "alias-set-piped-to-bash",
        "pipe-to-a-shell-behind-timeout",
        "message-then-alias-set",
        "list-with-alias-set",
    ],
)
def test_an_alias_write_or_a_pipe_into_a_runner_stays_refused(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X DELETE repos/o/r/git/refs/heads/feature",
        "gh pr merge 5 --delete-branch",
        "gh pr close 5 -d",
    ],
)
def test_every_canonical_delete_spelling_is_still_a_delete(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh alias set rm 'pr merge -d'",
        "true && gh alias set rm 'pr merge -d'",
        "echo 'gh alias set rm x' | sh",
    ],
    ids=["single-step", "in-a-list", "piped-to-a-shell"],
)
def test_a_refusal_names_the_trigger_token_it_read(command: str) -> None:
    with pytest.raises(GhDeleteNotCanonical) as refused:
        gh_delete_routes(command)
    assert "`alias`" in refused.value.reason
