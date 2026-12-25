"""The read-only stash listing passes wherever the shell accepts it (GitHub #1114).

A closing bracket or backtick directly after `list` or `show` is the end of the word, so
`$(git stash list)` is the listing. Creating a stash in the same place stays refused.
"""

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.git_stash import GitStashHandler


def _refused(command: str) -> bool:
    return GitStashHandler().matches({"tool_name": "Bash", "tool_input": {"command": command}})


@pytest.mark.parametrize(
    "command",
    [
        "n=$(git -C a stash list)",
        'test -n "$(git -C a stash list)" && echo yes',
        "x=`git -C a stash show`",
        "(git stash list)",
        "git stash list|wc -l",
        "git stash list>out.txt",
        "git stash list;echo done",
        "git stash show&&echo done",
        "echo $(git stash list) $(git stash show)",
        "teamchat reply 'x' --team a <<'EOF'\nthe listing (git stash list) is refused\nEOF",
        "teamchat reply 'x' --team a <<'EOF'\nsomeone ran (git stash) there\nEOF",
    ],
)
def test_the_listing_passes(command: str) -> None:
    assert _refused(command) is False


@pytest.mark.parametrize(
    "command",
    [
        "n=$(git stash)",
        "n=$(git stash push)",
        "x=`git stash`",
        'test -n "$(git -C a stash push -m x)" && echo yes',
        "(git stash)",
        "git stash|cat",
        # A listing beside it does not make a stash a listing.
        "echo $(git stash list) $(git stash)",
        "echo $(git stash) $(git stash list)",
        'git stash push -m "$(git stash list)"',
        # Not the listing, only a word that starts like it.
        "git stash listing",
        "git stash show-me",
        "bash <<'EOF'\ngit stash\nEOF",
    ],
)
def test_creating_a_stash_is_refused_in_the_same_places(command: str) -> None:
    assert _refused(command) is True
