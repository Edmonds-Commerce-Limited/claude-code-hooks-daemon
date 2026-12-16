"""Whether a sub-agent dispatch can create a branch (Plan 00665 G9a).

A dispatch only adds work to the open pool when the agent can write: an
``isolation: "worktree"`` dispatch gets a branch of its own, and any other
dispatch can create one only through a write-capable tool. A reader, with or
without Bash, creates nothing by being dispatched: a branch or plan its Bash
makes is judged at that command. The branch-removal vote's agents exist to shrink
the pool, so they are never capped while they hold no write tool, isolated or not.
Anything this module cannot establish counts as able to create (fail closed).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.core.branch_reject_markers import REVIEW_AGENT_TYPES
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: The only tools known to be unable to write or run a command. Every other name,
#: including one this list has never heard of, is treated as able to make a branch.
READ_ONLY_TOOLS: frozenset[str] = frozenset({"Read", "Glob", "Grep", "WebFetch", "WebSearch"})

#: Read-only tools plus Bash: a branch Bash makes is judged at its own command.
READER_TOOLS: frozenset[str] = READ_ONLY_TOOLS | {"Bash"}

#: Built-in agent types whose whole tool set is read-only (Explore and Plan hold Bash).
READ_ONLY_BUILTIN_TYPES: frozenset[str] = frozenset({"claude-code-guide"})

_AGENTS_RELATIVE_PATH = Path(".claude") / "agents"
_ISOLATION_KEY = "isolation"
_ISOLATION_WORKTREE = "worktree"
_SUBAGENT_TYPE_KEY = "subagent_type"
_FRONTMATTER_FENCE = "---"
_TOOLS_KEY = "tools"


def _declared_tools(definition: Path) -> frozenset[str] | None:
    """The ``tools:`` of an agent definition; None when it declares none (inherits all).

    Each entry is reduced to its name before any ``(`` scope.

    Raises:
        OSError: The file could not be read.
        UnicodeDecodeError: The file is not text.
        yaml.YAMLError: The frontmatter is not YAML.
    """
    lines = definition.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != _FRONTMATTER_FENCE:
        return None
    end = next(
        (i for i, line in enumerate(lines[1:], start=1) if line.strip() == _FRONTMATTER_FENCE),
        None,
    )
    if end is None:
        return None
    front: Any = yaml.safe_load("\n".join(lines[1:end]))
    if not isinstance(front, dict) or _TOOLS_KEY not in front:
        return None
    tools = front[_TOOLS_KEY]
    if isinstance(tools, str):
        return frozenset(_tool_name(part) for part in tools.split(","))
    if isinstance(tools, list):
        return frozenset(_tool_name(str(part)) for part in tools)
    raise ValueError(f"unreadable tools declaration in {definition}")


def _tool_name(entry: str) -> str:
    """The tool name of a ``tools:`` entry, without any ``(scope)``; empty stays empty."""
    return entry.split("(", 1)[0].strip()


def dispatch_may_create_branch(hook_input: dict[str, Any], project_root: Path) -> bool:
    """True unless the dispatch provably cannot create a branch.

    Args:
        hook_input: An Agent/Task hook input.
        project_root: The project whose ``.claude/agents`` defines custom agent types.

    Returns:
        False for a dispatch whose agent type lists tools that are all readers
        (read-only tools, Bash) and that is not isolated, and for an isolated
        dispatch of a branch-removal vote agent that holds no write tool; also
        False for a built-in read-only type. True otherwise, including whenever
        that is unknown.
    """
    tool_input = hook_input.get(HookInputField.TOOL_INPUT)
    if not isinstance(tool_input, dict):
        return True
    isolated = tool_input.get(_ISOLATION_KEY) == _ISOLATION_WORKTREE
    kind = tool_input.get(_SUBAGENT_TYPE_KEY)
    if not isinstance(kind, str) or not kind or "/" in kind or "\\" in kind or ".." in kind:
        return True
    if isolated and kind not in REVIEW_AGENT_TYPES:
        return True
    definition = project_root / _AGENTS_RELATIVE_PATH / f"{kind}.md"
    if not definition.is_file():
        return isolated or kind not in READ_ONLY_BUILTIN_TYPES
    try:
        tools = _declared_tools(definition)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="dispatch_write_capability: the agent definition could not be read; "
            "the dispatch is counted as able to create a branch",
        )
        return True
    return not tools or not tools <= READER_TOOLS
