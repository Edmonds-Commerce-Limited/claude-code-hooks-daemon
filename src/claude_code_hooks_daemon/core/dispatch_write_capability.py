"""Whether a sub-agent dispatch can create a branch (Plan 00665 G9a).

A dispatch only adds work to the open pool when the agent can write: an
``isolation: "worktree"`` dispatch gets a branch of its own, and any other
dispatch can create one only through a write-capable tool. A reader, with or
without Bash, creates nothing by being dispatched. A branch its Bash makes gets
the same Bash cap check the main thread gets, with that check's known limits
(``created_branches`` recognises only some branch-making commands).
Anything this module cannot establish counts as able to create (fail closed).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: The only tools known to be unable to write or run a command. Every other name,
#: including one this list has never heard of, is treated as able to make a branch.
#: In a fixed order, so a message that names them reads the same every time.
READ_ONLY_TOOL_NAMES: tuple[str, ...] = ("Read", "Glob", "Grep", "WebFetch", "WebSearch")
READ_ONLY_TOOLS: frozenset[str] = frozenset(READ_ONLY_TOOL_NAMES)

#: Read-only tools plus Bash: a branch Bash makes meets the Bash cap check, not this one.
READER_TOOLS: frozenset[str] = READ_ONLY_TOOLS | {"Bash"}

#: Built-in agent types whose whole tool set is read-only (Explore and Plan hold Bash).
READ_ONLY_BUILTIN_TYPES: frozenset[str] = frozenset({"claude-code-guide"})

_AGENTS_RELATIVE_PATH = Path(".claude") / "agents"
_ISOLATION_KEY = "isolation"
_ISOLATION_WORKTREE = "worktree"
_SUBAGENT_TYPE_KEY = "subagent_type"
_FRONTMATTER_FENCE = "---"
_TOOLS_KEY = "tools"
_TOOLS_LINE = re.compile(r"^tools:(.*)$")
_BLOCK_ITEM = re.compile(r"^\s+-\s*(.*)$")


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
    front_lines = lines[1:end]
    try:
        front: Any = yaml.safe_load("\n".join(front_lines))
    except yaml.YAMLError as exc:
        # Claude Code reads agent frontmatter as plain `key: value` lines, so prose such
        # as a description holding ": " is valid there while strict YAML rejects it.
        log_and_continue(
            logger,
            exc,
            reason=f"{definition} frontmatter is not strict YAML; reading its tools line",
            level=logging.DEBUG,
        )
        front = {_TOOLS_KEY: _lenient_tools(front_lines)} if _has_tools_line(front_lines) else {}
    if not isinstance(front, dict) or _TOOLS_KEY not in front:
        return None
    tools = front[_TOOLS_KEY]
    if isinstance(tools, str):
        return frozenset(_tool_name(part) for part in tools.split(","))
    if isinstance(tools, list):
        return frozenset(_tool_name(str(part)) for part in tools)
    raise ValueError(f"unreadable tools declaration in {definition}")


def _has_tools_line(front_lines: list[str]) -> bool:
    """Whether a top-level ``tools:`` key appears in the frontmatter lines."""
    return any(_TOOLS_LINE.match(line) for line in front_lines)


def _lenient_tools(front_lines: list[str]) -> str | list[str]:
    """The ``tools:`` value read line by line: inline, ``[a, b]``, or a ``- item`` block.

    Raises:
        ValueError: The value is neither an inline list nor a block of ``- item`` lines.
    """
    for index, line in enumerate(front_lines):
        found = _TOOLS_LINE.match(line)
        if found is None:
            continue
        value = found.group(1).strip()
        if value.startswith("[") and value.endswith("]"):
            return value[1:-1]
        if value:
            return value
        items: list[str] = []
        for following in front_lines[index + 1 :]:
            item = _BLOCK_ITEM.match(following)
            if item is None:
                break
            items.append(item.group(1).strip().strip("'\""))
        if not items:
            raise ValueError("a `tools:` key with no readable value")
        return items
    raise ValueError("no `tools:` key")


def _tool_name(entry: str) -> str:
    """The tool name of a ``tools:`` entry, without any ``(scope)``; empty stays empty."""
    return entry.split("(", 1)[0].strip()


def dispatch_may_create_branch(hook_input: dict[str, Any], project_root: Path) -> bool:
    """True unless the dispatch provably cannot create a branch.

    Args:
        hook_input: An Agent/Task hook input.
        project_root: The project whose ``.claude/agents`` defines custom agent types.

    Returns:
        False for a non-isolated dispatch whose agent type lists tools that are
        all readers (read-only tools, Bash), and for a non-isolated built-in
        read-only type. True otherwise, including whenever that is unknown.
    """
    tool_input = hook_input.get(HookInputField.TOOL_INPUT)
    if not isinstance(tool_input, dict):
        return True
    if tool_input.get(_ISOLATION_KEY) == _ISOLATION_WORKTREE:
        return True
    kind = tool_input.get(_SUBAGENT_TYPE_KEY)
    if not isinstance(kind, str) or not kind or "/" in kind or "\\" in kind or ".." in kind:
        return True
    definition = project_root / _AGENTS_RELATIVE_PATH / f"{kind}.md"
    if not definition.is_file():
        return kind not in READ_ONLY_BUILTIN_TYPES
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
