"""Text the shell never executes, and two plain `gh api` shapes, are not judged as deletes."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    gh_delete_routes,
    names_a_gh_delete,
)

_BODY = "refuse gh pr close 5 -d unless canonical"


@pytest.mark.parametrize(
    "command",
    [
        f"git commit -m '{_BODY}'",
        f'git commit -m "{_BODY}"',
        f"git tag -a v1 -m '{_BODY}'",
        f"git merge topic -m '{_BODY}'",
        f"git commit --message='{_BODY}'",
        f"teamchat post --body-file - <<'EOF'\n{_BODY}\nEOF",
        f'teamchat post --body-file - <<"EOF"\n{_BODY}\nEOF',
        f"cat <<'EOF'\n{_BODY}\nEOF",
        f"git commit -F - <<'EOF'\n{_BODY}\nEOF",
        "gh api repos/o/r/git/refs/heads/x",
        "gh api repos/o/r/branches",
        "gh api --paginate repos/o/r/git/refs",
        "gh api -X DELETE repos/o/r/labels/bug",
        "gh api --method DELETE repos/o/r/releases/12",
        "gh api -XDELETE repos/o/r/issues/comments/9",
    ],
)
def test_inert_text_and_plain_api_shapes_are_no_route(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False
