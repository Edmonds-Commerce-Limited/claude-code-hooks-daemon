"""An operator of an ``awk`` program names no file, in a command and in a written script."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use import (
    test_secret_file_guard_string_patterns_842 as string_patterns,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_NAMES_NO_FILE = {
    "a-choice": 's=$(awk \'{ print ($1 > 5 ? "hot" : "ok") }\' load.txt)',
    "a-choice-in-quotes": 's="$(awk \'{ print ($1 > 5 ? "hot" : "ok") }\' load.txt)"',
    "a-choice-with-values": "s=$(awk -v now=\"$load\" -v m=18 'BEGIN { print (now > m ? 1 : 0) }')",
    "a-choice-behind-if": (
        "if awk -v now=\"$load\" 'BEGIN { exit (now + 0 > 18) ? 0 : 1 }'; then echo stop; fi"
    ),
    "a-choice-that-is-printed": (
        'echo "load $(awk \'{ print ($1 > 5 ? "hot" : "ok") }\' load.txt)"'
    ),
    "a-choice-in-a-loop": (
        'while sleep 5; do\n  s=$(awk \'{ print ($1 > 5 ? "hot" : "ok") }\' load.txt)\ndone'
    ),
    "a-product": "s=$(awk '{ print $1 * 2 }' load.txt)",
    "a-plain-statement": 'awk \'{ print ($1 > 5 ? "hot" : "ok") }\' load.txt',
}

_NAMES_A_FILE = {
    "a-printed-pattern": "cat $(awk '{ print ($1 > 5 ? \"?\" : 0) }' load.txt)",
    "a-reader-beside-it": "s=$(awk '{ print ($1 > 5 ? 1 : 0) }' load.txt); cat ?",
    "a-command-run": "s=$(awk '{ print ($1 > 5 ? 1 : 0); system(\"cat ?\") }' load.txt)",
    "a-text-in-a-value": "x=\"see awk 'a ? b'\"; cat $x",
}


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project whose root holds a link of one letter to a protected file."""
    root = tmp_path.resolve() / "proj"
    (root / "scripts").mkdir(parents=True)
    protected = root / ("a" + string_patterns._SUFFIX)
    protected.write_bytes(b"DUMMY\n")
    (root / "l").symlink_to(protected)
    (root / "nl").symlink_to(protected)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.mark.parametrize("text", _NAMES_NO_FILE.values(), ids=_NAMES_NO_FILE.keys())
def test_an_operator_is_allowed(project: Path, text: str) -> None:
    script = f"set -euo pipefail\n{text}\n"
    assert string_patterns._bash(project, text) == Decision.ALLOW
    assert string_patterns._write(project, script) == Decision.ALLOW


@pytest.mark.parametrize("text", _NAMES_A_FILE.values(), ids=_NAMES_A_FILE.keys())
def test_a_pattern_a_shell_expands_is_refused(project: Path, text: str) -> None:
    assert string_patterns._bash(project, text) == Decision.DENY
