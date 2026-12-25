"""Which lint findings an edit brought into a file (GitHub #1095).

A linter judges the whole file, so an edit of one line of a long script is answered with every
finding the script already had. To tell them apart the text before the edit is linted too, and a
finding counts as old when the same rule said the same thing about an equal line there. Line
numbers are not compared, since an edit moves the lines below it.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any, Final

from claude_code_hooks_daemon.constants import HookInputField, ToolName
from claude_code_hooks_daemon.strategies.lint.protocol import LintFinding
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

_LINE_NUMBER: Final = re.compile(r"\bline \d+")
_ORIGINAL_FILE: Final = "originalFile"


def text_before_edit(hook_input: dict[str, Any], after: str) -> str | None:
    """The file's text before the ``Edit`` that left ``after``, or None when it cannot be told.

    The text the tool reports is used when the edit leads from it to ``after``. Without one the
    replacement is taken back, which needs the new text to stand in ``after`` exactly once.
    """
    if hook_input.get(HookInputField.TOOL_NAME) != ToolName.EDIT:
        return None
    edit = hook_input.get(HookInputField.TOOL_INPUT) or {}
    old, new = edit.get("old_string"), edit.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str) or not old:
        return None
    everywhere = bool(edit.get("replace_all"))
    response = hook_input.get(HookInputField.TOOL_RESPONSE)
    original = response.get(_ORIGINAL_FILE) if isinstance(response, dict) else None
    if isinstance(original, str) and original.replace(old, new, -1 if everywhere else 1) == after:
        return original
    if everywhere or not new or after.find(new) != after.rfind(new) or new not in after:
        return None
    return after.replace(new, old, 1)


def introduced_findings(
    before: str, old: list[LintFinding], after: str, found: list[LintFinding]
) -> list[LintFinding]:
    """Those of ``found`` in ``after`` that ``old`` in ``before`` does not account for."""
    known = Counter(_keys(before, old))
    new: list[LintFinding] = []
    for finding, key in zip(found, _keys(after, found), strict=True):
        if known[key]:
            known[key] -= 1
        else:
            new.append(finding)
    return new


def _keys(text: str, findings: list[LintFinding]) -> list[tuple[str, str, str]]:
    lines = text.splitlines()
    return [
        (
            finding.rule,
            _LINE_NUMBER.sub("line", finding.message),
            lines[finding.line - 1].strip() if 0 < finding.line <= len(lines) else "",
        )
        for finding in findings
    ]


def json_records(output: str) -> list[dict[str, Any]] | None:
    """The objects of the JSON list a linter printed, or None when it printed something else."""
    records: object = None
    try:
        records = json.loads(output)
    except ValueError as exc:
        log_and_continue(
            logger, exc, reason="a linter that printed no JSON has listed no findings to compare"
        )
    if not isinstance(records, list) or not all(isinstance(each, dict) for each in records):
        return None
    return records
