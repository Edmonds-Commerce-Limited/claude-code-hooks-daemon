"""A string pattern beside a quoted heredoc changes nothing about the heredoc (GitHub #842).

A test suite that writes a stub script and has a ``case`` default arm holds both. The body
of ``cat > file <<'EOF'`` is text to that shell, so a star in it names no file, whatever
stands around it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _bash,
    _edit,
    _write,
    project,
)

from claude_code_hooks_daemon.core import Decision

__all__ = ["project"]

_CASE_STUB = "cat > b << 'EOF'\ncase \"$1\" in --o=*) x=1 ;; esac\nEOF\n"
_ECHO_STUB = "cat > b << 'EOF'\necho *\nEOF\n"

BESIDE = {
    "nothing": "",
    "case-default-arm": 'case "$1" in *) :;; esac\n',
    "test-with-a-star": '[[ "$out" == *"x"* ]] || fail "a"\n',
    "test-without-a-star": "[[ a == b ]]\n",
    "arm-after-a-status": '[ "$?" = 0 ]; case "$1" in *) :;; esac\n',
    "arm-beside-all-arguments": 'f "$*"; case "$1" in *) :;; esac\n',
}
_BESIDE = pytest.mark.parametrize("beside", BESIDE.values(), ids=BESIDE.keys())
_STUB = pytest.mark.parametrize("stub", [_CASE_STUB, _ECHO_STUB], ids=["case", "echo"])
_ROUTE = pytest.mark.parametrize("route", [_write, _edit, _bash], ids=["write", "edit", "bash"])


@_ROUTE
@_STUB
@_BESIDE
class TestAStubBesideAPattern:
    def test_the_pattern_first(self, project: Path, route: object, stub: str, beside: str) -> None:
        assert callable(route)
        assert route(project, beside + stub) == Decision.ALLOW

    def test_the_stub_first(self, project: Path, route: object, stub: str, beside: str) -> None:
        assert callable(route)
        assert route(project, stub + beside) == Decision.ALLOW


@_ROUTE
@_BESIDE
@pytest.mark.parametrize(
    "text",
    [
        "bash << 'EOF'\ncat *\nEOF\n",
        _ECHO_STUB + "cat *\n",
        "cat << 'EOF' | bash\ncat *\nEOF\n",
        "cat > b << EOF\n$(cat *)\nEOF\n",
    ],
    ids=["run-by-bash", "outside-the-heredoc", "piped-to-bash", "unquoted-substitution"],
)
def test_a_star_some_shell_expands_is_refused(
    project: Path, route: object, beside: str, text: str
) -> None:
    assert callable(route)
    assert route(project, beside + text) == Decision.DENY
