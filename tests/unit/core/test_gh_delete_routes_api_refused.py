"""Other `gh api` shapes stay refused by the gh delete judge."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteUnreadable,
    gh_delete_routes,
    names_a_gh_delete,
)


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X DELETE repos/o/r/git/refs/heads/x",
        "gh api -X DELETE repos/o/r/branches/x",
        "gh api -X DELETE repos/o/r/labels/../git/refs/heads/x",
        "gh api -X DELETE repos/o/r/git%2Frefs/heads/x",
        "gh api -X DELETE graphql",
        "gh api -X DELETE repos/o/r/labels/bug; echo",
        "gh api -X DELETE repos/o/r/labels/bug -f a=b",
        "gh api repos/o/r/git/refs/heads/x -X PATCH",
        "gh api repos/o/r/git/refs/heads/x -f sha=1",
        "gh api repos/o/r/git/refs/heads/x --input body.json",
        "gh api repos/o/r/git/refs/heads/x repos/o/r/labels",
        "gh api repos/o/r/git/refs/heads/x -X DELETE | cat",
        "FOO=1 gh api repos/o/r/git/refs/heads/x",
        "gh api $E",
    ],
)
def test_other_api_shapes_are_still_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True
