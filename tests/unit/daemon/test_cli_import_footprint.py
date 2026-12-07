"""The daemon's start path must not import command-only code (Plan 00648 Task 2.1).

``daemon.cli`` is the daemon's entry module, so anything it imports at module
level is resident in every running daemon. The daemon start also runs
``HandlerRegistry().discover()``, which imports every handler module, so the
footprint is measured after discovery as well: that is what a running daemon holds.
Commands that a running daemon never executes import their own helpers inside the
command function instead.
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

#: Command-only modules that stay out of a daemon that has also run handler discovery.
#: ``branch_inventory``, ``github_issue_validity``, ``workable_issues`` and
#: ``issue_report.upstream`` are not listed: enabled handlers use them at runtime
#: (branch_sweep, github_issue_assignment_guard, idle_workable_issue_stop_gate,
#: issue_filing_gate), so discovery loads them legitimately.
ABSENT_AFTER_DISCOVERY = (
    "claude_code_hooks_daemon.issue_report.build",
    "claude_code_hooks_daemon.issue_report.assemble",
    "claude_code_hooks_daemon.install.release_notes",
    "claude_code_hooks_daemon.install.repair_install",
    "claude_code_hooks_daemon.utils.report_scrubbing",
    "mdformat",
    # Step 8b (startup budget): loaded when a handler acts, not when it is registered.
    "claude_code_hooks_daemon.core.scratch_verdict",
    "claude_code_hooks_daemon.core.scratch_inventory",
    "claude_code_hooks_daemon.core.scratch_caps",
    "claude_code_hooks_daemon.core.scratch_store_view",
    "claude_code_hooks_daemon.core.scratch_liveness",
    "claude_code_hooks_daemon.install.auto_upgrade",
    "claude_code_hooks_daemon.core.worktree_judging",
)

_IMPORT_ENTRY_MODULES = (
    "import claude_code_hooks_daemon.daemon.cli, claude_code_hooks_daemon.daemon.server"
)
_DISCOVER_HANDLERS = (
    "from claude_code_hooks_daemon.handlers.registry import HandlerRegistry; "
    "HandlerRegistry().discover()"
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
        loaded = _loaded_after_import(_IMPORT_ENTRY_MODULES)
        assert module not in loaded


class TestRunningDaemonImportFootprint:
    """After handler discovery, the modules no handler needs are still unloaded."""

    @pytest.mark.parametrize("module", ABSENT_AFTER_DISCOVERY)
    def test_discovery_leaves_module_unloaded(self, module: str) -> None:
        loaded = _loaded_after_import(f"{_IMPORT_ENTRY_MODULES}; {_DISCOVER_HANDLERS}")
        assert module not in loaded

    def test_discovery_loads_a_module_only_a_handler_imports(self) -> None:
        """Without this, a discovery that imported nothing would pass every absence check."""
        loaded = _loaded_after_import(f"{_IMPORT_ENTRY_MODULES}; {_DISCOVER_HANDLERS}")
        assert "claude_code_hooks_daemon.issue_report.upstream" in loaded
