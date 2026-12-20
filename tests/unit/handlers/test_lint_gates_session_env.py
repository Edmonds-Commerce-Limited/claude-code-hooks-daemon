"""A lint tool found on the session PATH runs with that PATH, and a launcher fault is not a finding.

GitHub #825 review: sdkman's ``ktlint`` is a ``#!/bin/sh`` launcher that runs
``java`` by searching PATH. Both are on the session's PATH only. Finding the
launcher but running it with the daemon's PATH made it exit 127, which a
strategy with no declared findings codes reports as a lint failure and DENIES
every write. The subprocess therefore gets the session PATH first, and an exit
of 126/127 (cannot execute / not found) is never a finding.
"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import (
    StagedLintGateHandler,
)
from claude_code_hooks_daemon.strategies.lint.common import is_findings_exit
from claude_code_hooks_daemon.strategies.lint.kotlin_strategy import KotlinLintStrategy
from claude_code_hooks_daemon.strategies.lint.python_strategy import PythonLintStrategy


class _LauncherStrategy(PythonLintStrategy):
    """A strategy with no findings codes whose cheap command is the fake launcher."""

    @property
    def default_lint_command(self) -> str:
        return "n825launcher {file}"


def _exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def session_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A session-only bin holding a launcher and the helper it needs."""
    session = tmp_path / "sdkman" / "bin"
    _exe(session / "n825java", "#!/bin/sh\nexit 0\n")
    _exe(session / "ktlint", '#!/bin/sh\nexec n825java -jar "$0" "$@"\n')
    _exe(session / "n825launcher", '#!/bin/sh\nexec n825java "$0" "$@"\n')
    (tmp_path / "daemon-path").mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path / 'daemon-path'}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return session


class TestLintOnEditRunsWithTheSessionPath:
    def test_launcher_needing_a_session_only_helper_is_allowed(
        self, tmp_path: Path, session_bin: Path
    ) -> None:
        target = tmp_path / "x.kt"
        target.write_text("fun main() {}\n")

        result = LintOnEditHandler()._run_lint_command(
            {HookInputField.SESSION_PATH: str(session_bin)},
            "ktlint {file}",
            str(target),
            "Kotlin",
            KotlinLintStrategy(),
        )

        assert result is None

    def test_a_launcher_exiting_127_is_an_advisory_not_a_deny(
        self, tmp_path: Path, session_bin: Path
    ) -> None:
        # No session PATH stamped: the helper is not found, the launcher exits 127.
        target = tmp_path / "x.kt"
        target.write_text("fun main() {}\n")
        _exe(tmp_path / "daemon-path" / "ktlint", "#!/bin/sh\nexit 127\n")

        result = LintOnEditHandler()._run_lint_command(
            {}, "ktlint {file}", str(target), "Kotlin", KotlinLintStrategy()
        )

        assert result is not None
        assert result.decision == Decision.ALLOW
        assert "NOT checked" in " ".join(result.context)

    def test_a_launcher_exiting_126_is_an_advisory_not_a_deny(
        self, tmp_path: Path, session_bin: Path
    ) -> None:
        target = tmp_path / "x.kt"
        target.write_text("fun main() {}\n")
        _exe(tmp_path / "daemon-path" / "ktlint", "#!/bin/sh\nexit 126\n")

        result = LintOnEditHandler()._run_lint_command(
            {}, "ktlint {file}", str(target), "Kotlin", KotlinLintStrategy()
        )

        assert result is not None
        assert result.decision == Decision.ALLOW

    def test_an_ordinary_nonzero_exit_is_still_a_finding(self, tmp_path: Path) -> None:
        assert is_findings_exit(KotlinLintStrategy(), 1) is True
        assert is_findings_exit(KotlinLintStrategy(), 126) is False
        assert is_findings_exit(KotlinLintStrategy(), 127) is False


class TestStagedLintGateRunsWithTheSessionPath:
    def test_launcher_needing_a_session_only_helper_passes(
        self, tmp_path: Path, session_bin: Path
    ) -> None:
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")

        diagnosis = StagedLintGateHandler()._syntax_check(
            str(target), _LauncherStrategy(), str(session_bin)
        )

        assert diagnosis is None

    def test_a_launcher_exiting_127_does_not_fail_the_commit(
        self, tmp_path: Path, session_bin: Path
    ) -> None:
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")

        # Same launcher, but the session PATH is not known: helper not found, exit 127.
        _exe(tmp_path / "daemon-path" / "n825launcher", "#!/bin/sh\nexit 127\n")
        diagnosis = StagedLintGateHandler()._syntax_check(str(target), _LauncherStrategy(), None)

        assert diagnosis is None
