"""The daemon's start path must not import command-only code (Plan 00648 Task 2.1).

``daemon.cli`` is the daemon's entry module, so anything it imports at module
level is resident in every running daemon. Commands that a running daemon never
executes import their own helpers inside the command function instead.
"""

import json
import subprocess
import sys

import pytest

from claude_code_hooks_daemon.constants import Timeout

#: Modules only a CLI command needs; none may be loaded by importing the daemon.
COMMAND_ONLY_MODULES = (
    "claude_code_hooks_daemon.core.branch_inventory",
    "claude_code_hooks_daemon.utils.github_issue_validity",
    "claude_code_hooks_daemon.utils.workable_issues",
    "claude_code_hooks_daemon.issue_report.build",
    "claude_code_hooks_daemon.issue_report.upstream",
    "claude_code_hooks_daemon.install.release_notes",
    "claude_code_hooks_daemon.install.repair_install",
    "claude_code_hooks_daemon.utils.report_scrubbing",
    "mdformat",
)


def _loaded_after_import(statement: str) -> set[str]:
    """Run ``statement`` in a fresh interpreter and return the loaded module names."""
    code = f"import json, sys; {statement}; print(json.dumps(sorted(sys.modules)))"
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.REQUEST_LONG,
    )
    return set(json.loads(done.stdout))


class TestDaemonStartImportFootprint:
    """Importing the daemon entry modules leaves command-only modules unloaded."""

    @pytest.mark.parametrize("module", COMMAND_ONLY_MODULES)
    def test_cli_and_server_import_leaves_module_unloaded(self, module: str) -> None:
        loaded = _loaded_after_import(
            "import claude_code_hooks_daemon.daemon.cli, claude_code_hooks_daemon.daemon.server"
        )
        assert module not in loaded
