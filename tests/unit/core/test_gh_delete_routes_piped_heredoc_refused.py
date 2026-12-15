"""Heredoc bodies piped on to a shell stay judged by the gh delete judge."""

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
        f"cat <<'EOF' | bash\n{_DELETE}\nEOF",
        f"cat <<EOF | bash\n{_DELETE}\nEOF",
        f"teamchat post <<'EOF' | bash\n{_DELETE}\nEOF",
    ],
)
def test_piped_heredoc_bodies_are_still_refused(command: str) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True
