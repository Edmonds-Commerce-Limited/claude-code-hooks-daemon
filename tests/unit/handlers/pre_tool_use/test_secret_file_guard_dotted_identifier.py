"""GitHub #969: a dotted identifier or id in authored source is not a secret path.

The shipped secret-named glob matches a dotted id such as ``gqaci.<word>s.local``
only as a glob over a file name; in a ``.go``/``.py``/``.ts`` file such a token
is a string id or a member access whose protected word merely continues into a
longer identifier. A name that spells the protected stem exactly, a hidden name,
a path with a slash, and anything in a shell script keep denying.
Synthetic fixtures only: protected words are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_quoted_text import (
    Project,
    _run,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

_WORD = "sec" + "ret"
_PLURAL = _WORD + "s"


def _edit(project: Project, name: str, new_string: str) -> Decision:
    path = project.root / "untracked" / "scratch" / "x" / name
    return _run(
        {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(path),
                "old_string": "head\n",
                "new_string": "head\n" + new_string,
            },
            "cwd": str(path.parent),
        }
    ).decision


def _write(project: Project, name: str, content: str) -> Decision:
    path = project.root / "untracked" / "scratch" / "x" / name
    return _run(
        {
            "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": content},
            "cwd": str(path.parent),
        }
    ).decision


ALLOWED = [
    ("rules.go", f'const x = "gqaci.{_PLURAL}.local"\n'),
    ("rules.go", f"var y = cfg.{_PLURAL}Path\n"),
    ("rules.go", f'const x = "gqaci.{_WORD}Store.local"\n'),
    ("rules.py", f'RULE_ID = "gqaci.{_PLURAL}.local"\n'),
    ("rules.ts", f"const x = 'gqaci.{_PLURAL}.local';\n"),
    ("rules.js", f'const x = "gqaci.{_PLURAL}.local";\n'),
]

DENIED = [
    ("rules.go", f'const x = "app.{_WORD}"\n'),
    ("rules.go", f'const x = "prod.{_WORD}.key"\n'),
    ("rules.go", f'const x = "vault/app.{_WORD}"\n'),
    ("rules.go", f'const x = ".{_WORD}"\n'),
    ("rules.py", f'p = "app.{_WORD}"\n'),
    ("rules.py", f'p = "x/gqaci.{_PLURAL}.local"\n'),
    ("rules.ts", f"const p = 'prod.{_WORD}.key';\n"),
]


_GLOB = "*." + _PLURAL + "*"

BASH_ALLOWED = [
    f"teamchat say --to someone <<'EOF'\nset gqaci.{_PLURAL}.local in config\nEOF",
    f"echo gqaci.{_PLURAL}.local",
    f"teamchat say --to someone <<'EOF'\nthe pattern is {_GLOB} here\nEOF",
    f"git commit -q -m x && teamchat say --to someone <<'EOF'\nthe pattern is {_WORD} here\nEOF",
]

BASH_DENIED = [
    f"cat ~/.{_WORD}",
    f"cat {_GLOB}",
]


class TestBashMentionOfADottedIdentifier:
    """Bash-tool route: recorded as regression tests for the same report."""

    @pytest.mark.parametrize("command", BASH_ALLOWED)
    def test_text_or_identifier_is_allowed(self, project: Project, command: str) -> None:
        result = _run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "cwd": str(project.root),
            }
        )
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize("command", BASH_DENIED)
    def test_real_paths_still_deny(self, project: Project, command: str) -> None:
        result = _run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "cwd": str(project.root),
            }
        )
        assert result.decision == Decision.DENY


class TestDottedIdentifierInSource:
    @pytest.mark.parametrize(("name", "text"), ALLOWED)
    def test_identifier_or_id_is_allowed_on_edit(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.ALLOW

    @pytest.mark.parametrize(("name", "text"), ALLOWED)
    def test_identifier_or_id_is_allowed_on_write(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _write(project, name, "head\n" + text) == Decision.ALLOW

    @pytest.mark.parametrize(("name", "text"), DENIED)
    def test_real_protected_name_or_path_still_denies(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.DENY

    @pytest.mark.parametrize("name", ["run.sh", "run.bash"])
    def test_shell_scripts_are_unchanged(self, project: Project, name: str) -> None:
        assert _write(project, name, f"cat gqaci.{_PLURAL}.local\n") == Decision.DENY

    def test_a_present_file_of_that_name_still_denies(self, project: Project) -> None:
        name = f"gqaci.{_PLURAL}.local"
        (project.root / name).write_bytes(b"DUMMY\n")
        assert _edit(project, "rules.go", f'const x = "{name}"\n') == Decision.DENY

    def test_issue_repro_without_protected_file(self, project: Project) -> None:
        for entry in Path(project.vault).iterdir():
            entry.unlink()
        assert _edit(project, "rules.go", f'const x = "gqaci.{_PLURAL}.local"\n') == Decision.ALLOW
