"""A commit message that can substitute, and a here-string, stay judged."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteUnreadable,
    gh_delete_routes,
    names_a_gh_delete,
)

_DELETE = "gh pr close 5 -d"


@pytest.mark.parametrize(
    "command",
    [
        f'git commit -m "$({_DELETE})"',
        f'git commit -m "`{_DELETE}`"',
        f'git commit -m "$X"; {_DELETE}',
        f"bash <<< '{_DELETE}'",
    ],
)
def test_substituting_messages_and_here_strings_are_still_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True
