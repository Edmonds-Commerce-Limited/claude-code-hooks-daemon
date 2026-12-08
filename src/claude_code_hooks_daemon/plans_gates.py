"""The commit gates' checks, run by the ``plans`` verbs (Plan 00649, Task 2.2).

A commit made by ``hooks-daemon plans commit`` runs git as a subprocess, so the
PreToolUse handlers that judge a Bash ``git commit`` never see it. Without this
module the ``plans`` branch would reach GitHub without the secret-word scan.
Each check below is the handler's own public function, so the verb and the
handler cannot drift. Sensitive content and conflict markers always deny; lint
and plan QA follow the mode configured for their handler or policy (``warn``
prints to stderr, ``block`` denies).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.models import Config, handler_options
from claude_code_hooks_daemon.constants import HandlerID
from claude_code_hooks_daemon.handlers.pre_tool_use.conflict_marker_commit_gate import (
    ConflictScanError,
    range_marker_report,
    staged_marker_report,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    configured_scanner,
    scan_index_additions,
    scan_range_additions,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import staged_lint_report
from claude_code_hooks_daemon.plan_qa.context import staged_context
from claude_code_hooks_daemon.plan_qa.report import format_advisory, format_block_reason
from claude_code_hooks_daemon.plan_qa.runner import run_stage
from claude_code_hooks_daemon.plan_qa.types import Level, Stage

_BLOCK: Final[str] = "block"
_PLAN_ROOT: Final[str] = "."


class GateDenied(Exception):
    """A commit gate refused the staged tree; the message is the gate's reason."""


def _lint_options(config: Config) -> dict[str, Any]:
    return handler_options(
        config.handlers.pre_tool_use.get(HandlerID.STAGED_LINT_GATE.config_key)
    )


def _warn(text: str) -> None:
    print(f"WARNING: {text}", file=sys.stderr)


def run_commit_gates(project_root: Path, worktree: Path, message: str) -> None:
    """Run the four gates' checks on the index of ``worktree``.

    ``project_root`` is the checkout whose config and secret word list apply;
    ``worktree`` is the meta worktree whose index is judged.

    Raises:
        GateDenied: A gate refused; nothing in the reason can carry a secret term.
    """
    config = Config.load_or_default(Config.project_config_path(project_root))
    try:
        scanner = configured_scanner(project_root)
        findings = scan_index_additions(worktree, scanner, message)
    except (ImportError, RuntimeError, OSError, ValueError) as exc:
        raise GateDenied(f"sensitive-content check could not run: {exc}") from exc
    if findings:
        raise GateDenied("sensitive content: " + "; ".join(findings))

    try:
        markers = staged_marker_report(worktree)
    except ConflictScanError as exc:
        raise GateDenied(f"conflict marker check could not run: {exc}") from exc
    if markers:
        raise GateDenied(f"conflict marker found on an added line:\n{markers}")

    try:
        lint = staged_lint_report(worktree, _lint_options(config))
    except RuntimeError as exc:
        raise GateDenied(f"lint check could not run: {exc}") from exc
    if lint:
        if str(_lint_options(config).get("mode", "warn")) == _BLOCK:
            raise GateDenied(f"staged lint failed:\n{lint}")
        _warn(f"staged lint:\n{lint}")

    _run_plan_qa(config, worktree, message)


def run_push_gates(project_root: Path, worktree: Path, base: str) -> None:
    """Scan what ``base..HEAD`` of ``worktree`` would publish for sensitive content.

    ``plans commit`` runs the gates, but a raw ``git commit`` in the meta worktree
    or a merge from the remote does not; this is the last check before a push.

    Raises:
        GateDenied: A finding, or the scan could not run (nothing is pushed then).
    """
    try:
        scanner = configured_scanner(project_root)
        findings = scan_range_additions(worktree, scanner, base)
    except (ImportError, RuntimeError, OSError, ValueError) as exc:
        raise GateDenied(f"sensitive-content check could not run: {exc}") from exc
    if findings:
        raise GateDenied("sensitive content in unpushed commits: " + "; ".join(findings))
    try:
        markers = range_marker_report(worktree, base)
    except ConflictScanError as exc:
        raise GateDenied(f"conflict marker check could not run: {exc}") from exc
    if markers:
        raise GateDenied(f"conflict marker found on an added line in unpushed commits:\n{markers}")


def _run_plan_qa(config: Config, worktree: Path, message: str) -> None:
    policy = config.plan_workflow.qa
    if not policy.enabled or policy.commit_gate_mode == "off":
        return
    context = staged_context(
        worktree,
        _PLAN_ROOT,
        policy,
        commit_message=message,
        exclude_paths=config.daemon.exclude_paths,
    )
    findings = run_stage(Stage.COMMIT, context)
    if not findings:
        return
    blockers = [finding for finding in findings if finding.level == Level.BLOCK]
    if blockers and policy.commit_gate_mode == _BLOCK:
        raise GateDenied(f"plan QA failed:\n{format_block_reason(blockers)}")
    _warn(f"plan QA:\n{format_advisory(findings)}")
