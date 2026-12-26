"""The pattern of ``go test -run`` is matched against test names, not files.

Any other word of the command, and the same word where the shell expands it, is judged as
before. Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_script_unexpanded_glob import (
    _SUFFIX,
    _bash,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_script_unexpanded_glob import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: Which folder this enters is known only to the running shell.
_EACH = 'for d in "$a" "$b"; do ( cd "$d" &&'
_NAMES = "^(TestA|TestFoo.*)$"

MATCHED = {
    "run": "go test -run 'Test.*' ./...",
    "run-attached": "go test -run='Test.*' ./...",
    "run-double-quotes": 'go test -run "Test.*|.*" ./...',
    "skip": "go test -skip 'Test.*' ./...",
    "bench": "go test -run '^$' -bench 'Test.*' ./...",
    "list": "go test -list 'Test.*' .",
    "directory-option": "go -C sub test -run 'Test.*'",
    "with-a-variable": "GOFLAGS=-v go test -run 'Test.*'",
    "behind-a-wrapper": "timeout 60 go test -run 'Test.*'",
    "in-an-unknown-folder": f"{_EACH} go test -run '{_NAMES}' ./a ); done",
    "attached-in-an-unknown-folder": f"{_EACH} go test -run='{_NAMES}' ./a ); done",
    "skip-in-an-unknown-folder": f"{_EACH} go test -skip '{_NAMES}' ./a ); done",
    "bench-in-an-unknown-folder": f"{_EACH} go test -bench '{_NAMES}' ./a ); done",
    "from-a-variable": f're="{_NAMES}"; {_EACH} go test -run "$re" ./a ); done',
    "from-a-variable-with-options": (
        f're="{_NAMES}"; {_EACH} timeout 90 go test -v -count=1 -run="$re" ./a 2>&1 ); done'
    ),
    "beside-a-search": f"go test -run '{_NAMES}' ./...; grep -rn abc scripts",
    "piped-to-a-filter": "go test -run 'Test.*' ./... 2>&1 | grep -c ok",
}

REACHED = {
    "unquoted": "go test -run *",
    "for-the-test-binary": f"go test ./... -args 'x{_SUFFIX}'",
    "another-option": f"go test -coverprofile 'x{_SUFFIX}'",
    "reader-beside-it": "go test -run 'Test.*'; cat *",
    "reader-in-an-unknown-folder": f"{_EACH} cat * ); done",
    "variable-for-the-test-binary": f're="{_NAMES}"; {_EACH} go test ./a -args -run "$re" ); done',
    "variable-for-another-option": f're="{_NAMES}"; {_EACH} go test -run "$re" -exec "$re" ); done',
    "unquoted-variable": f're="*"; {_EACH} go test -run $re ); done',
    "reader-of-the-variable": f're="*"; {_EACH} go test -run "$re"; cat $re ); done',
    "substitution-in-the-pattern": 'go test -run "$(cat *)"',
}


@pytest.mark.parametrize("command", MATCHED.values(), ids=MATCHED.keys())
def test_a_test_name_pattern_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW


@pytest.mark.parametrize("command", REACHED.values(), ids=REACHED.keys())
def test_a_word_that_reaches_a_file_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY
