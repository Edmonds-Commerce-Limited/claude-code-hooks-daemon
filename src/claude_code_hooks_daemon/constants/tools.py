"""Claude Code tool name constants - single source of truth.

This module defines all Claude Code tool names used in hook events.
These are the tool names that appear in the toolName field of hook inputs.

Usage:
    from claude_code_hooks_daemon.constants import ToolName

    # In handler matches():
    def matches(self, hook_input: dict[str, Any]) -> bool:
        tool_name = hook_input.get("toolName")
        return tool_name == ToolName.BASH

    # Type-safe comparisons:
    if tool_name in [ToolName.WRITE, ToolName.EDIT]:
        # Handle file operations
        pass
"""

from __future__ import annotations

from typing import Literal


class ToolName:
    """Claude Code tool names - single source of truth.

    These are the exact tool names as they appear in Claude Code's hook
    input JSON (camelCase format matching the toolName field).

    Tool Categories:
        - Command execution: Bash
        - File operations: Write, Edit, Read, Glob, Grep
        - Web access: WebSearch, WebFetch
        - Task management: Task, TaskCreate, TaskUpdate, TaskGet, TaskList
        - Skills: Skill
        - Plan mode: EnterPlanMode, ExitPlanMode
        - Questions: AskUserQuestion
        - Notebook: NotebookEdit
        - Session crons: CronDelete, CronList, CronCreate
        - Code Mode: REPL
    """

    # Command execution
    BASH = "Bash"

    # File operations
    WRITE = "Write"
    EDIT = "Edit"
    READ = "Read"
    GLOB = "Glob"
    GREP = "Grep"

    # Web access
    WEB_SEARCH = "WebSearch"
    WEB_FETCH = "WebFetch"

    # Task management. Subagent dispatch arrives as "Task" in older Claude
    # Code builds and as "Agent" in current ones (>= 2.1.x) — handlers that
    # gate dispatch must match SUBAGENT_DISPATCH_TOOL_NAMES, not one literal.
    TASK = "Task"
    AGENT = "Agent"
    # A background script that orchestrates many subagents (Plan 00472).
    WORKFLOW = "Workflow"
    TASK_CREATE = "TaskCreate"
    TASK_UPDATE = "TaskUpdate"
    TASK_GET = "TaskGet"
    TASK_LIST = "TaskList"
    TASK_OUTPUT = "TaskOutput"
    TASK_STOP = "TaskStop"
    SEND_MESSAGE = "SendMessage"

    # Skills
    SKILL = "Skill"

    # Plan mode
    ENTER_PLAN_MODE = "EnterPlanMode"
    EXIT_PLAN_MODE = "ExitPlanMode"

    # User interaction
    ASK_USER_QUESTION = "AskUserQuestion"

    # Notebook operations
    NOTEBOOK_EDIT = "NotebookEdit"

    # Code intelligence
    LSP = "LSP"

    # Publishing (renders a local file to a page hosted outside the project)
    ARTIFACT = "Artifact"

    # Code Mode (experimental): a script that calls other tools. PreToolUse for
    # the script carries the JavaScript in tool_input.code; each call the script
    # makes fires its own hooks under the usual tool name (Plan 00650).
    REPL = "REPL"

    # Session crons. CronDelete was confirmed to reach PreToolUse in this
    # project's own verdict log rather than assumed from the tool's existence;
    # CronList and CronCreate are the other two the usage pause leaves open
    # (Plan 00479 Task 4.2).
    CRON_DELETE = "CronDelete"
    CRON_LIST = "CronList"
    CRON_CREATE = "CronCreate"

    # The three cron tools are DEFERRED built-ins whose schema loads only via
    # ToolSearch (CLAUDE/Plan/Completed/00293-tool-inventory-disable-and-token-savings/
    # RESEARCH-context-fat.md:382), so a session confined to them needs this too.
    TOOL_SEARCH = "ToolSearch"


# Type alias for valid tool names (for type checking)
ToolNameLiteral = Literal[
    "Bash",
    "Write",
    "Edit",
    "Read",
    "Glob",
    "Grep",
    "WebSearch",
    "WebFetch",
    "Task",
    "Agent",
    "Workflow",
    "TaskCreate",
    "TaskUpdate",
    "TaskGet",
    "TaskList",
    "TaskOutput",
    "TaskStop",
    "SendMessage",
    "Skill",
    "EnterPlanMode",
    "ExitPlanMode",
    "AskUserQuestion",
    "NotebookEdit",
    "LSP",
    "Artifact",
    "CronDelete",
    "CronList",
    "CronCreate",
    "ToolSearch",
    "REPL",
]


# Both names a subagent dispatch can arrive under (see ToolName.TASK note).
SUBAGENT_DISPATCH_TOOL_NAMES: frozenset[str] = frozenset({ToolName.TASK, ToolName.AGENT})


__all__ = ["SUBAGENT_DISPATCH_TOOL_NAMES", "ToolName", "ToolNameLiteral"]
