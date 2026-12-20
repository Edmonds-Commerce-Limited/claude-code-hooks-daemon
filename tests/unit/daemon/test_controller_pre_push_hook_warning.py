"""The deferred pre-push install step says so loudly when it cannot install (issue 919)."""

import logging
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.daemon.controller import DaemonController

_CONFIG = "version: '2.0'\ndaemon:\n  idle_timeout_seconds: 600\nhandlers: {}\n"
_STEP = "pre-push hook install"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(_CONFIG, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "git@github.com:example/example.git"],
        cwd=tmp_path,
        check=True,
    )
    return tmp_path


def _run_install_step(project: Path) -> None:
    controller = DaemonController()
    with patch("claude_code_hooks_daemon.daemon.controller.ClaudeMdInjector"):
        controller.initialise(
            handler_config={}, workspace_root=project, defer_nonessential_startup=True
        )
    steps = dict(controller.take_deferred_startup())
    steps[_STEP]()


class TestPrePushInstallLogging:
    def test_manual_is_a_warning_naming_the_gap(
        self, project: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch("claude_code_hooks_daemon.pre_push_guard.install_pre_push_hook") as install,
            patch(
                "claude_code_hooks_daemon.pre_push_guard.pre_push_hook_gap",
                return_value="GAP-DETAIL /shared/hooks",
            ),
            caplog.at_level(logging.INFO),
        ):
            install.return_value = "manual"
            _run_install_step(project)
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any("GAP-DETAIL /shared/hooks" in r.getMessage() for r in warnings)

    def test_manual_with_no_gap_reason_is_still_a_warning_saying_the_check_is_off(
        self, project: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """install refused for a reason the gap check cannot name: still loud, never silent."""
        with (
            patch("claude_code_hooks_daemon.pre_push_guard.install_pre_push_hook") as install,
            patch("claude_code_hooks_daemon.pre_push_guard.pre_push_hook_gap", return_value=None),
            caplog.at_level(logging.INFO),
        ):
            install.return_value = "manual"
            _run_install_step(project)
        warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert any(
            "pre-push hook: manual" in message and "landing check is off" in message
            for message in warnings
        )

    def test_installed_stays_info(self, project: Path, caplog: pytest.LogCaptureFixture) -> None:
        with (
            patch("claude_code_hooks_daemon.pre_push_guard.install_pre_push_hook") as install,
            caplog.at_level(logging.INFO),
        ):
            install.return_value = "installed"
            _run_install_step(project)
        records = [r for r in caplog.records if "pre-push hook" in r.getMessage()]
        assert records
        assert all(r.levelno == logging.INFO for r in records)
