"""A here-document a teamchat message verb posts writes nothing (GitHub #1109)."""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_write_protected_paths_working_directory_options import (
    _decision,
    guard,
    root,
)

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)

__all__ = ["guard", "root"]

_BODY = "the seat was blocked on: rm -f qa/record.toml"


@pytest.mark.parametrize(
    "command",
    [
        f"teamchat reply 'x' --team t <<'EOF'\n{_BODY}\nEOF",
        f"teamchat say --to seat --team t <<'EOF'\n{_BODY}\nEOF",
        f"teamchat reply 'x' --team t <<'EOF' && ls\n{_BODY}\nEOF",
        f"timeout 25 teamchat reply 'x' --team t <<'EOF' | cut -c 1-110\n{_BODY}\nEOF",
        f"cd . && timeout 25 teamchat reply 'x' --team t <<'EOF' | cut -c 1-110\n{_BODY}\nEOF",
        "timeout 25 teamchat reply 'x' --team t <<'EOF' | cut -c 1-110\na line break or [ ] ? * in it\nEOF",
    ],
)
def test_a_posted_report_is_allowed(
    guard: WriteProtectedPathsHandler, root: Path, command: str
) -> None:
    assert _decision(guard, root, command) == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "teamchat reply 'x' --team t <<EOF\n$(rm -f qa/record.toml)\nEOF",
        "teamchat reply 'x' --team t <<'EOF'\nhello\nEOF\nrm -f qa/record.toml",
        "teamchat reply 'x' --team t <<'EOF' > qa/record.toml\nhello\nEOF",
        "teamchat run bash <<'EOF'\nrm -f qa/record.toml\nEOF",
        "teamchat() { bash; }; teamchat reply 'x' --team t <<'EOF'\nrm -f qa/record.toml\nEOF",
        "teamchat reply 'x' --team t <<'EOF' | bash\nrm -f qa/record.toml\nEOF",
        "bash <<'EOF'\nrm -f qa/record.toml\nEOF",
    ],
)
def test_a_body_that_can_run_stays_refused(
    guard: WriteProtectedPathsHandler, root: Path, command: str
) -> None:
    assert _decision(guard, root, command) == "deny"
