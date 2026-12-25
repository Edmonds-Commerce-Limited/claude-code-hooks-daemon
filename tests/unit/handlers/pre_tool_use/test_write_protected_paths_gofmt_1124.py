"""`gofmt` without `-w` only lists or prints, so it may read a protected folder (GitHub #1124)."""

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


@pytest.mark.parametrize(
    "command",
    [
        "gofmt -l qa",
        "gofmt -l qa/",
        "gofmt -d qa",
        "gofmt -s -l qa",
        "gofmt --l qa",
        "gofmt -e -d qa",
        "gofmt -r 'a -> b' -d qa",
        "gofmt qa/main.go",
        "gofmt -l qa/ && go -C qa mod tidy && git diff --stat && go -C qa vet ./...",
        "find qa -name '*.go' | xargs gofmt -l",
    ],
)
def test_a_listing_is_allowed(guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
    assert _decision(guard, root, command) == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "gofmt -w qa",
        "gofmt -l -w qa",
        "gofmt --w qa",
        "gofmt -w=true qa",
        "gofmt -s -w qa",
        "gofmt qa -w",
        "gofmt -lw qa",
        "gofmt $FLAGS qa",
        'gofmt "$FLAGS" qa',
        "gofmt -cpuprofile qa/record.toml qa",
        "gofmt -l qa > qa/record.toml",
        "goimports -w qa",
        "unknown-tool -l qa",
    ],
)
def test_a_write_stays_refused(guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
    assert _decision(guard, root, command) == "deny"
