"""write_protected_paths: a wildcard that cannot expand is not judged as a glob (#527).

`gh pr view 19 --json reviews --jq '.reviews[] | .state'` was denied with
`.env.*.local` listed: the quoted jq program held `[`, and a wildcard operand
facing a wildcard listed component matched with no comparison at all. Two
defects stacked: both-wildcard components were never compared, and a quoted
operand (which the shell never expands) was judged as a glob.
"""

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options

_LISTED = [".env.local", ".env.*.local"]


@pytest.fixture
def guard(tmp_path: Path) -> WriteProtectedPathsHandler:
    handler = WriteProtectedPathsHandler(project_root=tmp_path)
    apply_handler_options(handler, {"paths": _LISTED})
    return handler


def _verdict(guard: WriteProtectedPathsHandler, root: Path, command: str) -> str:
    event: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not guard.matches(event):
        return "nomatch"
    return guard.handle(event).decision.value


class TestAWildcardThatNamesNoListedFileIsAllowed:
    """Operands that cannot name `.env.<x>.local` are not denied."""

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr view 19 --json reviews --jq '.reviews[] | .state'",
            "jq '.x[]' data.json",
            "gh api x --jq '.x[]'",
            "foo '.x[]'",
            "foo '.x*'",
            'foo ".x?"',
            "foo .x[]",
            "foo .x*",
        ],
    )
    def test_allowed(self, guard: WriteProtectedPathsHandler, tmp_path: Path, command: str) -> None:
        assert _verdict(guard, tmp_path, command) == "nomatch"


class TestANamingOperandIsStillDenied:
    """The guard stays closed where an operand can reach a listed file."""

    @pytest.mark.parametrize(
        "command",
        [
            "foo .e*",
            "foo .env.*.local",
            "foo '.env.prod.local'",
            "foo .env.prod.local",
            "cat > .env.prod.local",
            # Tools that glob their own operands: a quoted wildcard still reaches the file.
            "git checkout -- '.env.*'",
            "git restore --source=HEAD '.env.*'",
            "git clean -fdx -- '.env.*'",
            "git stash push -- '.env.*'",
            "unzip -o a.zip '.env.*'",
            "tar -xf a.tar --wildcards '.env.*'",
            "rsync -a --include='.env.*' src/ ./",
            "python3 -c 'pass' '.env.*'",
            "foo '.env.*'",
        ],
    )
    def test_denied(self, guard: WriteProtectedPathsHandler, tmp_path: Path, command: str) -> None:
        assert _verdict(guard, tmp_path, command) == "deny"
