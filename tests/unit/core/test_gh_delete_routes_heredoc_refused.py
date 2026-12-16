"""Heredoc bodies that a shell receiver runs stay judged by the gh delete judge."""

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
        f"bash <<'EOF'\n{_DELETE}\nEOF",
        f"someprog <<'EOF'\n{_DELETE}\nEOF",
        f"cat <<EOF\n{_DELETE}\nEOF",
    ],
)
def test_runnable_heredoc_bodies_are_still_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True
