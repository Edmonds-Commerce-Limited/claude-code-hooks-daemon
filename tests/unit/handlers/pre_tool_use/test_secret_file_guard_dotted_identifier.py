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
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_quoted_text import (
    Project,
    _run,
    project,
)

from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler

_ = project

_WORD = "sec" + "ret"
_PLURAL = _WORD + "s"


def _edit_result(project: Project, name: str, new_string: str) -> GatingResult:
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
    )


def _edit(project: Project, name: str, new_string: str) -> Decision:
    return _edit_result(project, name, new_string).decision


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
    # A name ending in a config or data extension is a real secret file name, not an id.
    ("rules.go", f'const x = "config.{_PLURAL}.yaml"\n'),
    ("rules.py", f'p = "app.{_PLURAL}.json"\n'),
    ("rules.ts", f"const p = 'app.{_PLURAL}.toml';\n"),
    ("rules.go", f'const x = "app.{_PLURAL}.env"\n'),
    ("rules.go", f'const x = "app.{_PLURAL}.properties"\n'),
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

    def test_a_protected_file_deeper_in_the_project_still_denies(self, project: Project) -> None:
        name = f"gqaci.{_PLURAL}.local"
        deep = project.root / "deep" / "conf"
        deep.mkdir(parents=True)
        (deep / name).write_bytes(b"DUMMY\n")
        index_project(project.root, SecretFileGuardHandler()._patterns())
        assert _edit(project, "rules.go", f'const x = "{name}"\n') == Decision.DENY

    def test_same_id_with_no_such_file_anywhere_is_allowed(self, project: Project) -> None:
        deep = project.root / "deep" / "conf"
        deep.mkdir(parents=True)
        (deep / "other.txt").write_bytes(b"x\n")
        index_project(project.root, SecretFileGuardHandler()._patterns())
        assert _edit(project, "rules.go", f'const x = "gqaci.{_PLURAL}.local"\n') == Decision.ALLOW

    def test_without_an_index_the_identifier_is_allowed_with_an_advisory(
        self, project: Project
    ) -> None:
        with patch.object(SecretFileGuardHandler, "_index", return_value=None):
            result = _edit_result(project, "rules.go", f'const x = "gqaci.{_PLURAL}.local"\n')
        assert result.decision == Decision.ALLOW
        assert "index of protected files was not available" in " ".join(result.context)

    def test_without_an_index_a_file_in_the_project_root_still_denies(
        self, project: Project
    ) -> None:
        name = f"gqaci.{_PLURAL}.local"
        (project.root / name).write_bytes(b"DUMMY\n")
        with patch.object(SecretFileGuardHandler, "_index", return_value=None):
            assert _edit(project, "rules.go", f'const x = "{name}"\n') == Decision.DENY

    def test_with_an_index_there_is_no_advisory(self, project: Project) -> None:
        result = _edit_result(project, "rules.go", f'const x = "gqaci.{_PLURAL}.local"\n')
        assert result.decision == Decision.ALLOW
        assert not result.context

    @pytest.mark.parametrize(
        "extension", ["json", "yaml", "yml", "toml", "ini", "env", "conf", "cfg", "txt"]
    )
    def test_a_config_or_data_extension_keeps_the_mention(
        self, project: Project, extension: str
    ) -> None:
        text = f'const x = "app.{_PLURAL}.{extension}"\n'
        assert _edit(project, "rules.go", text) == Decision.DENY

    @pytest.mark.parametrize(
        "suffix",
        [
            "json.bak",
            "yaml.enc",
            "yaml.gpg",
            "yaml.j2",
            "yaml.example",
            "key",
            "pem",
            "jsonc",
            "json5",
            "xml",
            "tfvars",
            "hcl",
            "sops",
            "YAML",
            "JSON",
            "ENV",
        ],
    )
    def test_any_later_extension_part_keeps_the_mention(
        self, project: Project, suffix: str
    ) -> None:
        text = f'const x = "app.{_PLURAL}.{suffix}"\n'
        assert _edit(project, "rules.go", text) == Decision.DENY

    @pytest.mark.parametrize(
        "token",
        [
            f"cfg.{_PLURAL}.Env",
            f"cfg.{_PLURAL}.Ini",
            f"app.{_PLURAL}.yamlx",
            f"pkg.{_PLURAL}.Manager",
            f"cfg.{_WORD}Key",
            f"gqaci.{_PLURAL}.local",
        ],
    )
    def test_a_member_access_or_longer_word_is_still_an_identifier(
        self, project: Project, token: str
    ) -> None:
        assert _edit(project, "rules.go", f"var y = {token}\n") == Decision.ALLOW

    def test_a_non_dot_led_stem_keeps_its_mention(self, project: Project) -> None:
        text = 'const x = "ops.vault_' + "pass" + 'word"\n'
        assert _edit(project, "rules.go", text) == Decision.DENY

    def test_issue_repro_without_protected_file(self, project: Project) -> None:
        for entry in Path(project.vault).iterdir():
            entry.unlink()
        assert _edit(project, "rules.go", f'const x = "gqaci.{_PLURAL}.local"\n') == Decision.ALLOW
