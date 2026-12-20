"""GitHub #970: a caller naming teamchat in ``extra_sinks`` keeps the extra-sink path.

``gh_delete_routes`` passes ``{"teamchat"}`` as its text receivers; the
message-sink early return for a teamchat stage must not pre-empt that.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    gh_delete_routes,
    names_a_gh_delete,
)

_BODY = "refuse gh pr close 5 -d unless canonical"


@pytest.mark.parametrize(
    "command",
    [
        f"teamchat post --body-file - <<'EOF'\n{_BODY}\nEOF",
        f'teamchat post --body-file - <<"EOF"\n{_BODY}\nEOF',
        f"cat <<'EOF' | teamchat say\n{_BODY}\nEOF",
        f"teamchat run <<'EOF'\n{_BODY}\nEOF",
        f"teamchat say <<'EOF'\nthe function {_BODY}\nEOF",
    ],
)
def test_teamchat_text_receiver_bodies_are_not_judged_as_deletes(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False
