"""Scope of the whole-command judge: gh word spellings, prose values and narrow triggers."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteUnreadable,
    gh_delete_routes,
    names_a_gh_delete,
)

_ALLOWED = [
    "gh issue comment 5 --body 'run gh pr close -d later'",
    "gh pr create -t 'rename x' -b 'graphql alias -d'",
    "gh pr create --title 'rename x' --body-file notes-gh-pr-close-d.txt",
    "gh issue edit 5 -t 'git/refs rename' -b 'DELETE and PATCH'",
    "gh pr list --head fix/rename-x",
    "gh pr list && ls -d x",
    "gh api -X POST repos/o/r/issues/1/comments -f body=x",
]

_REFUSED = [
    "\\gh pr merge 7 --delete-branch",
    "gh>/dev/null pr merge 7 --delete-branch",
    "g''h pr merge 7 --delete-branch",
    '"g"h pr merge 7 -d',
    "g\\h pr merge 7 --delete-branch",
    "gh${IFS}pr merge 7 -d",
    "{gh,pr,merge,7,-d}",
    "bash -c 'gh pr close 5 -d'",
    "gh pr close 5 -d",
    "gh pr close 5 -ad",
    "gh pr list && gh pr close 5 -d",
    'gh issue comment 5 --body "$(gh pr close 5 -d)"',
    "gh api -X DELETE repos/o/r",
    "gh api -X DELETE repos/o/r/",
    "gh api --method delete repos/O/R",
    "gh api -X POST repos/o/r/branches/main/rename -f new_name=x",
]


@pytest.mark.parametrize("command", _ALLOWED)
def test_prose_values_and_unrelated_words_are_no_route(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED)
def test_unattributable_or_repository_level_commands_are_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True
