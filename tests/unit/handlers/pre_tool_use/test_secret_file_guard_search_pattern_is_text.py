"""GitHub #478: a search command's PATTERN is text, never a path.

A quoted regex such as ``.*<word>`` handed to grep, rg or an awk program reads
like a hidden-file glob but is matched against input, never opened. Everything
that does name a file stays judged: file operands, ``-f`` pattern files, rg
``-g``/``--glob``/``--iglob``/``--files``, ``awk -f``, and operands after the
pattern.

Synthetic fixtures only; the placeholders come from the quoted-text tests.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_quoted_text import (
    _PROTECTED_NAME,
    _SECRET_GLOB,
    _SUFFIX,
    Project,
    _bash,
    _write,
    project,
)

from claude_code_hooks_daemon.core import Decision

__all__ = ["project"]

#: A regex that reads like a hidden-file glob over the protected suffix.
_REGEX = ".*" + _SUFFIX


class TestPatternIsText:
    """The pattern operand and its flag forms are allowed."""

    @pytest.mark.parametrize(
        "template",
        [
            "ps aux | grep -E -- '{regex}' | grep -v grep | awk '{{print $2}}'",
            "grep -E -- '{regex}' notes/a.txt",
            "grep -E '{regex}' notes/a.txt",
            "grep '{regex}' notes/a.txt",
            "egrep -- '{regex}' notes/a.txt",
            "fgrep -e '{regex}' notes/a.txt",
            "grep --regexp '{regex}' notes/a.txt",
            "rg -- '{regex}' notes/a.txt",
            "rg -e '{regex}' notes/a.txt",
            "awk '/{regex}/ {{print}}' notes/a.txt",
            "awk '$0 ~ /{regex}/ {{print $1}}' notes/a.txt",
            "ps aux | awk '/{regex}/ {{print $2}}'",
        ],
    )
    def test_pattern_text_is_allowed(self, project: Project, template: str) -> None:
        result = _bash(template.format(regex=_REGEX), project.root)
        assert result.decision == Decision.ALLOW

    def test_written_script_passing_pattern_to_grep_is_allowed(self, project: Project) -> None:
        script = "#!/usr/bin/env bash\ngrep -E '" + _REGEX + '\' "$1"\n'
        result = _write(project.root / "check.sh", script)
        assert result.decision == Decision.ALLOW


class TestFileNamesStayJudged:
    """Nothing that names a file is relaxed."""

    def test_grep_file_operand_denies(self, project: Project) -> None:
        result = _bash(f"grep x {project.protected}", project.root)
        assert result.decision == Decision.DENY

    def test_grep_operand_after_pattern_and_double_dash_denies(self, project: Project) -> None:
        result = _bash(f"grep -E -- '{_REGEX}' {project.protected}", project.root)
        assert result.decision == Decision.DENY

    def test_grep_operand_glob_after_pattern_denies(self, project: Project) -> None:
        result = _bash(f"grep x vault/{_SECRET_GLOB}", project.root)
        assert result.decision == Decision.DENY

    def test_rg_glob_flag_denies(self, project: Project) -> None:
        result = _bash(f"rg -g '{_SECRET_GLOB}' x vault", project.root)
        assert result.decision == Decision.DENY

    def test_rg_iglob_flag_denies(self, project: Project) -> None:
        result = _bash(f"rg --iglob '{_SECRET_GLOB}' x vault", project.root)
        assert result.decision == Decision.DENY

    def test_grep_pattern_file_denies(self, project: Project) -> None:
        result = _bash(f"grep -f {project.protected} notes/a.txt", project.root)
        assert result.decision == Decision.DENY

    def test_grep_long_pattern_file_denies(self, project: Project) -> None:
        result = _bash(f"grep --file={project.protected} notes/a.txt", project.root)
        assert result.decision == Decision.DENY

    def test_awk_file_operand_denies(self, project: Project) -> None:
        result = _bash(f"awk '{{print}}' {project.protected}", project.root)
        assert result.decision == Decision.DENY

    def test_awk_regex_program_with_protected_operand_denies(self, project: Project) -> None:
        result = _bash(f"awk '/{_REGEX}/' {project.protected}", project.root)
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize(
        "program",
        [
            'BEGIN{{system("cat {path}")}}',
            'BEGIN{{while((getline l < "{path}")>0) print l}}',
            '{{print $1/2; print system("cat {path}")/2}}',
        ],
    )
    def test_awk_program_that_opens_or_runs_denies(self, project: Project, program: str) -> None:
        command = "awk '" + program.format(path=project.protected) + "' notes/a.txt"
        assert _bash(command, project.root).decision == Decision.DENY

    @pytest.mark.parametrize(
        "template",
        [
            "grep x -- -e '{path}'",
            "grep x -- -f '{path}'",
            "grep -r x --exclude-dir -e '{path}'",
            "grep -r x --exclude -e '{path}'",
            "rg x -g -e '{path}'",
            "rg x -g -f '{path}'",
        ],
    )
    def test_dash_e_that_is_not_an_option_leaves_the_next_word_a_file(
        self, project: Project, template: str
    ) -> None:
        command = template.format(path=project.protected)
        assert _bash(command, project.root).decision == Decision.DENY

    @pytest.mark.parametrize(
        "template",
        [
            "grep x -- -e '{path}'",
            "grep -r x --exclude-dir -e '{path}'",
            "rg x -g -e '{path}'",
        ],
    )
    def test_written_script_dash_e_that_is_not_an_option_denies(
        self, project: Project, template: str
    ) -> None:
        script = "#!/usr/bin/env bash\n" + template.format(path=project.protected) + "\n"
        assert _write(project.root / "check.sh", script).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        ["grep -e '{regex}' notes/a.txt", "grep --regexp '{regex}' notes/a.txt"],
    )
    def test_real_dash_e_still_makes_its_value_text(self, project: Project, command: str) -> None:
        assert _bash(command.format(regex=_REGEX), project.root).decision == Decision.ALLOW

    def test_awk_program_file_denies(self, project: Project) -> None:
        result = _bash(f"awk -f {project.protected} notes/a.txt", project.root)
        assert result.decision == Decision.DENY

    def test_redirect_from_protected_file_denies(self, project: Project) -> None:
        result = _bash(f"grep x < {project.protected}", project.root)
        assert result.decision == Decision.DENY

    def test_written_script_reading_protected_file_denies(self, project: Project) -> None:
        script = f"#!/usr/bin/env bash\ngrep x {Path(project.protected)}\n"
        result = _write(project.root / "check.sh", script)
        assert result.decision == Decision.DENY

    def test_written_script_variable_pattern_file_still_judged(self, project: Project) -> None:
        script = f'#!/usr/bin/env bash\ngrep -f "$1" {project.protected}\n'
        result = _write(project.root / "check.sh", script)
        assert result.decision == Decision.DENY

    def test_written_script_pattern_then_protected_operand_denies(self, project: Project) -> None:
        script = f"#!/usr/bin/env bash\ngrep -E '{_REGEX}' \"$1\" {project.protected}\n"
        result = _write(project.root / "check.sh", script)
        assert result.decision == Decision.DENY

    @pytest.mark.parametrize(
        "template",
        [
            "grep '{name}' notes/a.txt",
            "grep '{name}' notes/a.txt | xargs cat",
            "grep -E '{regex}' notes/a.txt",
            "ps aux | grep -E -- '{regex}' | grep -v grep | awk '{{print $2}}'",
            "awk '/{regex}/ {{print}}' notes/a.txt",
            "grep x {path}",
            "grep -f {path} notes/a.txt",
        ],
    )
    def test_script_line_is_judged_as_the_same_bash_command(
        self, project: Project, template: str
    ) -> None:
        line = template.format(name=_PROTECTED_NAME, regex=_REGEX, path=project.protected)
        script = "#!/usr/bin/env bash\n" + line + "\n"
        bash_verdict = _bash(line, project.root).decision
        script_verdict = _write(project.root / "check.sh", script).decision
        assert script_verdict == bash_verdict

    def test_protected_name_constant_is_not_spelled_as_pattern(self) -> None:
        assert _PROTECTED_NAME.endswith(_SUFFIX)
