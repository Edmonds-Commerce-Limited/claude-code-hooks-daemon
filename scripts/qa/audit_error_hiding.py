#!/usr/bin/env python3
"""Audit codebase for error hiding patterns that violate FAIL FAST principles.

This script uses AST analysis to detect patterns like:
- Silent try/except/pass
- Silent try/except/continue
- Returning None on errors (instead of raising)
- Warning instead of error in critical paths
- Empty except blocks with just logging
- A single-statement handler that assigns a fallback value with no logging
  and no re-raise ("silent-fallback")
- A ``with`` block whose ``suppress()`` names Exception or BaseException, also in a
  tuple ("broad-suppress")

Scope (Plan 00200 Phase 5): this auditor originally scanned ``src/`` only,
commented "production code only" — which left the QA scripts that IMPLEMENT
the gates permanently exempt from the gate they enforce. That is how the
``run_lint.sh`` ``JSONDecodeError`` swallow (fixed in ``fad60fa6``) went
undetected: it lived in ``scripts/``, not ``src/``, AND inside Python
embedded in a ``.sh`` heredoc, AND its shape (bare assignment, not
pass/continue/log) had no matching rule. All three gaps are closed here —
see ``AUDITED_DIRECTORIES``, ``AUDITED_ROOT_FILES``,
``extract_heredoc_python_blocks``, and the ``silent-fallback`` rule below.

Usage:
    python scripts/qa/audit_error_hiding.py [--json]
    python scripts/qa/audit_error_hiding.py --path FILE [--json]  # one file, to stdout

Exit codes:
    0 - No violations found
    1 - Violations found (or other error)
"""

import argparse
import ast
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.strategies.error_hiding.protocol import ErrorHidingStrategy
from claude_code_hooks_daemon.strategies.error_hiding.shell_strategy import (
    ShellErrorHidingStrategy,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import SANCTIONED_HELPER_NAME
from claude_code_hooks_daemon.utils.escape_hatch import is_acceptable_reason
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.scan_scope import walk_files

# Violation types
VIOLATION_TYPES = {
    "silent-pass": "Silent try/except/pass - error is completely ignored",
    "silent-continue": "Silent try/except/continue - error skipped in loop",
    "return-none-on-error": "Returns None on error instead of raising",
    "return-none-via-local": (
        "Handler binds None or an empty default to a local that is returned "
        "after the try - return-none-on-error spelt so the token is not seen"
    ),
    "log-and-continue": (
        "Handler only logs (inline or through a helper) and carries on - "
        "use utils.deliberate_swallow.log_and_continue(..., reason=...) if deliberate"
    ),
    "bare-except": "Bare except clause without specific exception type",
    "silent-fallback": (
        "Exception handler assigns a fallback value with no logging or "
        "re-raise - failure becomes indistinguishable from success"
    ),
    "broad-suppress": (
        "suppress() names Exception or BaseException - every error in the block "
        "is discarded, exactly as with except Exception: pass"
    ),
    "unauditable-file": (
        "The file could not be opened or decoded, so it was never checked "
        "for error-hiding patterns - reported rather than silently skipped"
    ),
}

#: Stable rule IDs of the shell patterns the write-time strategy defines. The
#: strategy's pattern NAME is the shell text itself (``|| true``), which is not an
#: identifier a failing summary can be looked up by, so each gets a kebab-case ID.
RULE_SHELL_OR_TRUE = "shell-or-true"
RULE_SHELL_OR_COLON = "shell-or-colon"
RULE_SHELL_SET_PLUS_E = "shell-set-plus-e"
RULE_SHELL_REDIRECT_ALL_TO_NULL = "shell-redirect-all-to-null"
RULE_SHELL_DISCARD_BOTH_STREAMS = "shell-discard-both-streams"
RULE_SHELL_EMPTY_ERR_TRAP = "shell-empty-err-trap"

SHELL_PATTERN_RULES: dict[str, str] = {
    "|| true": RULE_SHELL_OR_TRUE,
    "|| :": RULE_SHELL_OR_COLON,
    "set +e": RULE_SHELL_SET_PLUS_E,
    "&>/dev/null": RULE_SHELL_REDIRECT_ALL_TO_NULL,
    ">/dev/null 2>&1": RULE_SHELL_DISCARD_BOTH_STREAMS,
    "trap '' ERR": RULE_SHELL_EMPTY_ERR_TRAP,
}

# Directories audited recursively for BOTH Python (*.py) and shell (*.sh,
# *.bash) error-hiding patterns. Widened beyond "src" in Plan 00200 Phase 5:
# the QA scripts that implement the gates must themselves be in scope.
AUDITED_DIRECTORIES: tuple[str, ...] = ("src", "scripts")

# Root-level files (not inside an AUDITED_DIRECTORIES tree) audited
# individually. install.py is the installer entry point; the *.sh scripts
# are the actual bootstrap/wrapper scripts a client's shell executes.
# (The root test_*.sh scripts formerly listed here were removed from the
# repo as part of a concurrent repo-hygiene pass; is_file() below already
# skips missing entries, but there is no reason to keep dead references.)
AUDITED_ROOT_FILES: tuple[str, ...] = (
    "install.py",
    "daemon.sh",
    "init.sh",
    "install.sh",
)

_DEFAULT_EXCLUDE_PATTERNS: tuple[str, ...] = (
    "untracked/",
    ".venv/",
    "venv/",
    "__pycache__/",
    ".git/",
    "build/",
    "dist/",
    ".eggs/",
)


def _is_excluded(path: Path, root: Path, exclude_patterns: tuple[str, ...]) -> bool:
    """Is ``path`` inside one of the excluded directories of ``root``'s tree?

    The patterns name directories to skip INSIDE the tree being scanned, so
    the match is made against the path relative to that tree — never against
    the absolute path. Matching absolutely made every file invisible whenever
    the checkout itself lived under a matching directory, which is this
    project's own sanctioned worktree layout (``untracked/worktrees/<branch>``,
    see ``WORKTREE_DIR_PATTERNS``): the audit then collected nothing, reported
    no violations, and marked every live exclusion stale.

    A path outside ``root`` cannot be made relative to it, so it is judged on
    its absolute form rather than silently included.
    """
    relative = path_relative_to(path, root) if path_is_relative_to(path, root) else path
    return any(pattern in str(relative) for pattern in exclude_patterns)


_SHELL_EXTENSIONS: tuple[str, ...] = (".sh", ".bash")

# Matches a heredoc start line invoking python (python/python3, or a shell
# variable whose name contains PYTHON, e.g. ${VENV_PYTHON}, ${PYTHON_BIN}).  # python-var-guidance-exempt: describes what the regex DETECTS, not how to invoke python
# The marker above must sit on the offending line itself — the check is
# line-scoped, so a nearby explanatory comment does not exempt anything.
# Group 1: "-" for the tab-stripping <<- form, else "".
# Group 2: the (optional) quote character wrapping the delimiter.
# Group 3: the heredoc delimiter itself.
# Deliberately NOT anchored to end-of-line: a redirect commonly trails the
# delimiter on the same line (e.g. `python3 << 'EOF' > "${OUTPUT_FILE}"`).
_PYTHON_HEREDOC_START_RE = re.compile(
    r"(?:\bpython3?\b|\$\{\w*PYTHON\w*\})[^\n]*?<<(-?)\s*(['\"]?)([A-Za-z_]\w*)\2"
)

# Best-effort bash function boundary detector, used only to populate the
# "function" field on shell-pattern violations for drift-proof exclusion
# matching (mirrors this project's `name() {` / `}` at column 0 convention,
# see scripts/venv-include.bash). Falls back to None (module-level) when the
# convention isn't followed — exclusions.json's "lines" matching covers that.
_BASH_FUNCTION_START_RE = re.compile(r"^([A-Za-z_]\w*)\s*\(\)\s*\{?\s*$")


#: Builtins whose result holds exactly the items of their first argument, or
#: none without one: ``iter(())`` is as empty as ``()`` (review 8 n4).
_ITEM_PRESERVING_BUILTINS: frozenset[str] = frozenset(
    {"iter", "tuple", "list", "set", "frozenset", "dict", "reversed", "sorted"}
)


def _is_empty_range(args: list[ast.expr]) -> bool:
    """Whether ``range(*args)`` provably has zero length, from literal int arguments."""
    values: list[int] = []
    for arg in args:
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, int)):
            return False
        values.append(arg.value)
    try:
        return len(range(*values)) == 0
    except (TypeError, ValueError):
        return False


def _call_name(func: ast.expr) -> str | None:
    """The bare or attribute name a call's ``func`` expression names, or None."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_empty_iterable(source: ast.expr) -> bool:
    """Whether ``yield from source`` provably yields nothing: an empty literal, or a builtin of one."""
    if isinstance(source, (ast.Tuple, ast.List, ast.Set)):
        return not source.elts
    if isinstance(source, ast.Dict):
        return not source.keys
    if isinstance(source, ast.Constant):
        return isinstance(source.value, (str, bytes)) and not source.value
    if isinstance(source, ast.GeneratorExp):
        return any(_is_empty_iterable(generator.iter) for generator in source.generators)
    if isinstance(source, ast.IfExp):
        return _is_empty_iterable(source.body) and _is_empty_iterable(source.orelse)
    if isinstance(source, ast.Call):
        name = _call_name(source.func)
        if name in _ITEM_PRESERVING_BUILTINS:
            return not source.args or _is_empty_iterable(source.args[0])
        if name == "range":
            return _is_empty_range(source.args)
        if name == "map":
            return len(source.args) >= 2 and all(_is_empty_iterable(arg) for arg in source.args[1:])
        if name == "chain":
            return not source.keywords and all(_is_empty_iterable(arg) for arg in source.args)
    return False


def _reports_the_exception(expr: ast.expr, exc_name: str | None) -> bool:
    """Whether ``expr`` provably carries the caught failure -- an ALLOWLIST (review 9 m2).

    Three shapes count: the bound exception itself (``except ... as exc``,
    then ``exc`` appearing here, directly, inside a container, or passed to a
    call), and a non-empty string or f-string literal. Anything else -- a
    bare item that happens not to be the exception, an empty container, a
    call with no exception argument -- is presumed NOT to report it. The
    prior denylist presumed the opposite for anything it could not classify,
    which review 9 found let 12 trivial shapes (``yield ()``, ``yield -1``,
    ``yield from range(0)``, ...) pass as if they named the failure.
    """
    if isinstance(expr, ast.Name):
        return expr.id == exc_name
    if isinstance(expr, ast.Constant):
        return isinstance(expr.value, str) and bool(expr.value)
    if isinstance(expr, ast.JoinedStr):
        return any(
            isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value
            for part in expr.values
        ) or any(
            isinstance(part, ast.FormattedValue) and _reports_the_exception(part.value, exc_name)
            for part in expr.values
        )
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        return any(_reports_the_exception(elt, exc_name) for elt in expr.elts)
    if isinstance(expr, ast.Call):
        return any(_reports_the_exception(arg, exc_name) for arg in expr.args) or any(
            _reports_the_exception(kw.value, exc_name) for kw in expr.keywords
        )
    return False


def _names_the_failure(value: ast.expr, exc_name: str | None) -> bool:
    """Whether a ``yield``/``yield from`` expression actually reports something (review 7 n2, review 9 m2).

    ``exc_name`` is the ``except ... as NAME`` binding in scope, or None when
    the handler does not bind one. See :func:`_reports_the_exception` for the
    allowlist a non-empty ``yield``/``yield from`` value is judged against; a
    ``yield from`` additionally needs a provably non-empty source
    (:func:`_is_empty_iterable`).
    """
    if isinstance(value, ast.Yield):
        return value.value is not None and _reports_the_exception(value.value, exc_name)
    if isinstance(value, ast.YieldFrom):
        return not _is_empty_iterable(value.value) and _reports_the_exception(value.value, exc_name)
    return False


# Logger methods that report a failure where an operator will see it.
_SURFACING_LOG_LEVELS: frozenset[str] = frozenset(
    {"warning", "warn", "error", "exception", "critical", "fatal"}
)

# Methods that record a problem on a list, set or similar collection.
_LIST_RECORDING_METHODS: frozenset[str] = frozenset({"append", "extend", "add", "insert"})

# A callee whose name contains one of these hands its arguments to a reader.
_REPORTING_CALL_WORDS: tuple[str, ...] = ("report", "render", "emit")

# Empty constructors a handler substitutes for a result it could not compute.
_EMPTY_DEFAULT_CALLS: frozenset[str] = frozenset({"list", "dict", "tuple", "set", "frozenset"})


def _is_none(value: ast.expr | None) -> bool:
    return value is None or (isinstance(value, ast.Constant) and value.value is None)


def _is_fallback_value(value: ast.expr | None) -> bool:
    """None, or an empty default indistinguishable from "nothing found"."""
    if _is_none(value):
        return True
    if isinstance(value, ast.Constant):
        return isinstance(value.value, str | bytes) and not value.value
    if isinstance(value, ast.List | ast.Tuple | ast.Set):
        return not value.elts
    if isinstance(value, ast.Dict):
        return not value.keys
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id in _EMPTY_DEFAULT_CALLS
        and not value.args
        and not value.keywords
    )


def _walk_own_scope(node: ast.AST) -> Iterator[ast.AST]:
    """Every node in ``node``'s body, not descending into nested scopes."""
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            yield from _walk_own_scope(child)


#: ``level=`` spellings of the named helper that stay below warning.
_QUIET_LEVELS: frozenset[str] = frozenset({"logging.DEBUG", "logging.INFO", "DEBUG", "INFO"})


def _is_surfacing_sanctioned_call(call: ast.Call) -> bool:
    """The named helper with a reason, logging at warning or above (its default)."""
    if not _is_sanctioned_helper_call(call):
        return False
    level = next((kw.value for kw in call.keywords if kw.arg == "level"), None)
    return level is None or ast.unparse(level) not in _QUIET_LEVELS


def _handler_surfaces_the_error(handler: ast.ExceptHandler, surfaced_lists: set[str]) -> bool:
    """Does the handler re-raise, log at warning or above, or record a
    problem on a list that its function returns, raises, logs or reports?"""
    for child in _walk_own_scope(handler):
        if isinstance(child, ast.Raise):
            return True
        if isinstance(child, ast.Call) and _is_surfacing_sanctioned_call(child):
            return True
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            if child.func.attr in _SURFACING_LOG_LEVELS:
                return True
            if (
                child.func.attr in _LIST_RECORDING_METHODS
                and ast.unparse(child.func.value) in surfaced_lists
            ):
                return True
    return False


def _lists_surfaced_in(scope: list[ast.AST]) -> set[str]:
    """Every name or attribute path that is returned, raised, or passed to a
    logging or reporting call somewhere in the function."""
    carriers: list[ast.AST] = []
    for node in scope:
        if isinstance(node, ast.Return) and node.value is not None:
            carriers.append(node.value)
        elif isinstance(node, ast.Raise):
            carriers.extend(part for part in (node.exc, node.cause) if part is not None)
        elif isinstance(node, ast.Call) and _is_reporting_call(node):
            carriers.extend(node.args)
            carriers.extend(keyword.value for keyword in node.keywords)
    return {
        ast.unparse(expr)
        for carrier in carriers
        for expr in ast.walk(carrier)
        if isinstance(expr, ast.Name | ast.Attribute)
    }


def _is_reporting_call(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute):
        if func.attr in _SURFACING_LOG_LEVELS:
            return True
        if func.attr == "write" and ast.unparse(func.value) == "sys.stderr":
            return True
        name = func.attr
    elif isinstance(func, ast.Name):
        name = func.id
    else:
        return False
    lowered = name.lower()
    return lowered == "print" or any(word in lowered for word in _REPORTING_CALL_WORDS)


def _fallback_bindings(stmt: ast.stmt) -> Iterator[ast.Name]:
    """The names ``stmt`` binds to a fallback value, tuple unpacking included."""
    if isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            yield from _paired_fallback_names(target, stmt.value)
    elif (
        isinstance(stmt, ast.AnnAssign)
        and isinstance(stmt.target, ast.Name)
        and stmt.value is not None
        and _is_fallback_value(stmt.value)
    ):
        yield stmt.target


def _paired_fallback_names(target: ast.expr, value: ast.expr) -> Iterator[ast.Name]:
    if isinstance(target, ast.Name):
        if _is_fallback_value(value):
            yield target
    elif (
        isinstance(target, ast.Tuple | ast.List)
        and isinstance(value, ast.Tuple | ast.List)
        and len(target.elts) == len(value.elts)
    ):
        for sub_target, sub_value in zip(target.elts, value.elts, strict=True):
            yield from _paired_fallback_names(sub_target, sub_value)


def _names_bound_to_a_fallback(handler: ast.ExceptHandler) -> dict[str, int]:
    """Each name the handler binds to a fallback, with the line of the last binding."""
    names: dict[str, int] = {}
    for stmt in _walk_own_scope(handler):
        if isinstance(stmt, ast.stmt):
            for target in _fallback_bindings(stmt):
                names[target.id] = max(names.get(target.id, 0), stmt.lineno)
    return names


def _returns_of_a_local(scope: list[ast.AST]) -> list[tuple[str, int]]:
    """``(name, line)`` for each return that hands back a local's fallback.

    Either ``return name``, or ``return None`` / a bare ``return`` directly
    under ``if name is None:`` / ``if not name:``.
    """
    found: list[tuple[str, int]] = []
    for node in scope:
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
            found.append((node.value.id, node.lineno))
        elif isinstance(node, ast.If):
            name = _name_tested_for_emptiness(node.test)
            if name is None:
                continue
            found.extend(
                (name, stmt.lineno)
                for stmt in node.body
                if isinstance(stmt, ast.Return) and _is_none(stmt.value)
            )
    return found


def _name_tested_for_emptiness(test: ast.expr) -> str | None:
    if (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Is)
        and _is_none(test.comparators[0])
    ):
        return test.left.id
    if (
        isinstance(test, ast.UnaryOp)
        and isinstance(test.op, ast.Not)
        and isinstance(test.operand, ast.Name)
    ):
        return test.operand.id
    return None


def _flow_start(
    try_node: ast.Try, handler: ast.ExceptHandler, bound_line: int, return_line: int
) -> int | None:
    """The line after which a rebinding would stop the handler's fallback
    reaching ``return_line``, or None when it cannot reach it at all."""
    try_end: int = try_node.end_lineno or try_node.lineno
    if return_line > try_end:
        return try_end
    if try_node.finalbody:
        finally_start = try_node.finalbody[0].lineno
        if finally_start <= return_line <= try_end:
            return finally_start - 1
    handler_end: int = handler.end_lineno or handler.lineno
    if bound_line < return_line <= handler_end:
        return bound_line
    return None


def _is_rebound_between(scope: list[ast.AST], name: str, after: int, before: int) -> bool:
    """Is ``name`` given a real value on a line strictly between the two?

    Binding the same kind of fallback again (an outer handler's ``x = None``)
    is not a rebinding: the value still means "the call failed". Nor is an
    augmented assignment, which builds on the fallback rather than replacing it.
    """
    fallback_targets = {
        id(target)
        for node in scope
        if isinstance(node, ast.stmt)
        for target in _fallback_bindings(node)
    }
    fallback_targets.update(id(node.target) for node in scope if isinstance(node, ast.AugAssign))
    return any(
        isinstance(node, ast.Name)
        and node.id == name
        and isinstance(node.ctx, ast.Store)
        and id(node) not in fallback_targets
        and after < node.lineno < before
        for node in scope
    )


_WARNING_OR_ABOVE_NAMES: frozenset[str] = frozenset({"WARNING", "WARN", "ERROR", "CRITICAL"})


def _caught_name_rebound_before(handler: ast.ExceptHandler, call: ast.Call) -> bool:
    """Is the caught name assigned, deleted or otherwise rebound ahead of ``call``?

    Unlike ``_is_rebound_between`` a fallback binding (``exc = None``) counts:
    the log must receive the exception that was caught, not a stand-in.
    """
    return any(
        isinstance(node, ast.Name)
        and node.id == handler.name
        and isinstance(node.ctx, ast.Store | ast.Del)
        and node.lineno <= call.lineno
        for stmt in handler.body
        for node in ast.walk(stmt)
    )


def _logs_the_caught_exception_at_warning(call: ast.Call, handler: ast.ExceptHandler) -> bool:
    """The sanctioned helper, handed the caught exception, at warning or above.

    A return of None after it is a logged, documented result. A debug/info
    level, a call that does not pass the caught exception, a caught name
    rebound before the call, a ``**`` unpacking (whose level cannot be read)
    or an unrecognisable level does not count.
    """
    exc_name = handler.name
    if exc_name is None or not _is_sanctioned_helper_call(call):
        return False
    if any(kw.arg is None for kw in call.keywords):
        return False
    if not any(isinstance(arg, ast.Name) and arg.id == exc_name for arg in call.args[1:2]):
        return False
    if _caught_name_rebound_before(handler, call):
        return False
    level = next((kw.value for kw in call.keywords if kw.arg == "level"), None)
    if level is None:
        return True
    name = level.attr if isinstance(level, ast.Attribute) else getattr(level, "id", "")
    return name in _WARNING_OR_ABOVE_NAMES


#: Logger methods whose call makes a handler body "log-like" at any level.
_ALL_LOG_LEVELS: frozenset[str] = _SURFACING_LOG_LEVELS | {"info", "debug"}


def _is_trivial_continuation(stmt: ast.stmt) -> bool:
    """A statement that lets execution carry on without doing anything real."""
    if isinstance(stmt, ast.Pass | ast.Continue | ast.Break):
        return True
    if isinstance(stmt, ast.Return):
        value = stmt.value
        # A truthy constant (``return 1``) is a failure exit code or a flag the
        # caller reads, not an empty answer standing in for a result.
        if isinstance(value, ast.Constant):
            return not value.value
        return _is_none(value) or _is_fallback_value(value)
    if isinstance(stmt, ast.Assign):
        falsy_constant = isinstance(stmt.value, ast.Constant) and not stmt.value.value
        return falsy_constant or any(True for _ in _fallback_bindings(stmt))
    return False


def _hands_the_failure_to_a_reader(call: ast.Call) -> bool:
    """A call that records the failure where the caller reads it back.

    Appending to a collection or setting the exception on a future is
    surfacing, not swallowing, so a handler containing one is not flagged.
    """
    return (
        _is_console_report(call)
        or _is_report_buffer_write(call)
        or (
            isinstance(call.func, ast.Attribute)
            and (call.func.attr in _LIST_RECORDING_METHODS or call.func.attr == "set_exception")
        )
    )


def _is_report_buffer_write(call: ast.Call) -> bool:
    """``self.output(...)``: a diagnostic report writing a line into its own body.

    The report is what the reader is handed, so a failure written into it is
    surfaced, not logged and forgotten.
    """
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "output"
        and isinstance(func.value, ast.Name)
        and func.value.id == "self"
    )


def _is_console_report(call: ast.Call) -> bool:
    """``print(...)`` or ``sys.stderr.write(...)``: the user is told on the console."""
    if _call_name(call.func) in ("print", "handleError"):
        # ``logging.Handler.handleError`` is the logging machinery's own report
        # of a failed emit: it prints the traceback to stderr.
        return True
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "write"
        and any(stream in ast.unparse(func.value).lower() for stream in ("stderr", "stdout"))
    )


def _is_sanctioned_helper_call(call: ast.Call) -> bool:
    """The named helper, called with a ``reason`` that is specific.

    A reason built at run time (an f-string or a name) cannot be judged here
    and is accepted; a missing, empty or placeholder literal is not.
    """
    if _call_name(call.func) != SANCTIONED_HELPER_NAME:
        return False
    reason = next((kw.value for kw in call.keywords if kw.arg == "reason"), None)
    if reason is None:
        return False
    if isinstance(reason, ast.Constant):
        return isinstance(reason.value, str) and is_acceptable_reason(reason.value)
    return True


def _is_log_like_call(call: ast.Call, exc_name: str | None) -> bool:
    """A logger-level call, or a call that is handed the caught exception."""
    func = call.func
    # Telling the user on stdout/stderr is surfacing the failure, not logging it.
    if _is_console_report(call):
        return False
    if isinstance(func, ast.Attribute):
        if func.attr in _ALL_LOG_LEVELS:
            return True
    if any(kw.arg == "exc_info" for kw in call.keywords):
        return True
    if exc_name is None:
        return False
    operands = [*call.args, *(kw.value for kw in call.keywords)]
    return any(_carries_the_exception(operand, exc_name) for operand in operands)


def _carries_the_exception(expr: ast.expr, exc_name: str) -> bool:
    """Whether ``expr`` hands the caught exception itself over as a value.

    The exception counts when it is the operand, sits in an f-string, a
    ``%``-format, a container, or is an argument of a nested call
    (``str(exc)``). An attribute read off it or off ``type(exc)`` does not:
    ``digest.update(type(exc).__name__.encode())`` folds the failure into a
    computed value, it does not log anything.
    """
    if isinstance(expr, ast.Name):
        return expr.id == exc_name
    if isinstance(expr, ast.FormattedValue):
        return _carries_the_exception(expr.value, exc_name)
    if isinstance(expr, ast.JoinedStr):
        return any(_carries_the_exception(part, exc_name) for part in expr.values)
    if isinstance(expr, ast.BinOp):
        return _carries_the_exception(expr.left, exc_name) or _carries_the_exception(
            expr.right, exc_name
        )
    if isinstance(expr, ast.List | ast.Tuple | ast.Set):
        return any(_carries_the_exception(elt, exc_name) for elt in expr.elts)
    if isinstance(expr, ast.Call):
        return any(
            _carries_the_exception(operand, exc_name)
            for operand in (*expr.args, *(kw.value for kw in expr.keywords))
        )
    return False


#: Exceptions whose suppression discards every ordinary error.
_BROAD_EXCEPTION_NAMES: frozenset[str] = frozenset({"Exception", "BaseException"})


def _is_broad_exception_name(expr: ast.expr) -> bool:
    """``Exception``, ``BaseException`` or the same through ``builtins.``, or a tuple holding one."""
    if isinstance(expr, ast.Name):
        return expr.id in _BROAD_EXCEPTION_NAMES
    if isinstance(expr, ast.Attribute):
        return (
            expr.attr in _BROAD_EXCEPTION_NAMES
            and isinstance(expr.value, ast.Name)
            and expr.value.id == "builtins"
        )
    if isinstance(expr, ast.Tuple):
        return any(_is_broad_exception_name(elt) for elt in expr.elts)
    return False


def _is_broad_suppress(expr: ast.expr) -> bool:
    """A ``suppress(...)`` / ``contextlib.suppress(...)`` call naming a broad exception."""
    return (
        isinstance(expr, ast.Call)
        and _call_name(expr.func) == "suppress"
        and any(_is_broad_exception_name(arg) for arg in expr.args)
    )


class ErrorHidingVisitor(ast.NodeVisitor):
    """AST visitor to detect error hiding patterns."""

    def __init__(self, filepath: Path) -> None:
        self.filepath = filepath
        self.violations: list[dict[str, Any]] = []
        self._seen: set[tuple[str, int, str]] = set()
        self.in_test_file = "test_" in filepath.name or filepath.parent.name == "tests"
        self._function_stack: list[str] = []

    def visit_Try(self, node: ast.Try) -> None:
        """Check try/except blocks for error hiding."""
        for handler in node.handlers:
            # Check for bare except (no exception type)
            if handler.type is None and not self.in_test_file:
                self._add_violation(
                    node,
                    "bare-except",
                    "Bare except clause - specify exception type",
                )

            # Check handler body for violations
            if len(handler.body) == 1:
                stmt = handler.body[0]

                # Pattern: try/except/pass
                if isinstance(stmt, ast.Pass):
                    self._add_violation(
                        node,
                        "silent-pass",
                        "Exception silently discarded with pass",
                    )

                # Pattern: try/except/continue
                elif isinstance(stmt, ast.Continue):
                    self._add_violation(
                        node,
                        "silent-continue",
                        "Exception silently skipped with continue",
                    )

                # Pattern: try/except/<bare assignment> - the exception is
                # replaced by a fallback value with no logging and no
                # re-raise, so the caller can never distinguish "clean run"
                # from "the check that produced this value never ran".
                # This is the exact shape of the run_lint.sh JSONDecodeError
                # swallow that motivated Plan 00200.
                elif isinstance(stmt, ast.Assign):
                    self._add_violation(
                        node,
                        "silent-fallback",
                        "Exception handler assigns a fallback value with no "
                        "logging or re-raise - failure becomes indistinguishable "
                        "from success",
                    )

            # Check for log-and-continue pattern
            if self._is_log_and_continue(handler):
                self._add_violation(
                    node,
                    "log-and-continue",
                    "Logs error but continues execution",
                )

        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        """Check ``with`` blocks whose ``suppress()`` names a broad exception."""
        self._check_broad_suppress(node)
        self.generic_visit(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        """An ``async with`` hides errors the same way a plain one does."""
        self._check_broad_suppress(node)
        self.generic_visit(node)

    def _check_broad_suppress(self, node: ast.With | ast.AsyncWith) -> None:
        if any(_is_broad_suppress(item.context_expr) for item in node.items):
            self._add_violation(
                node,
                "broad-suppress",
                "suppress() names Exception or BaseException - catch only the "
                "specific exception expected, or handle it",
            )

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Check function definitions for return-none-on-error pattern."""
        self._check_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """An async function hides errors the same ways a plain one does."""
        self._check_function(node)

    def _check_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._function_stack.append(node.name)
        for child in ast.walk(node):
            if isinstance(child, ast.Try):
                for handler in child.handlers:
                    # A generator that yields a result naming the failure and
                    # then stops has reported it, not returned None. A
                    # constant yield (`yield 0`, `yield None`, a bare
                    # `yield`) or an empty `yield from ()` names nothing
                    # about the failure, so it does not count (review 7 n2).
                    yielded = False
                    # The sanctioned helper, called in this body before the
                    # return with the caught exception at warning or above,
                    # has logged the failure.
                    logged = False
                    for stmt in handler.body:
                        if (
                            isinstance(stmt, ast.Expr)
                            and isinstance(stmt.value, ast.Call)
                            and _logs_the_caught_exception_at_warning(stmt.value, handler)
                        ):
                            logged = True
                        if isinstance(stmt, ast.Expr) and _names_the_failure(
                            stmt.value, handler.name
                        ):
                            yielded = True
                        if (
                            isinstance(stmt, ast.Return)
                            and not yielded
                            and not logged
                            and _is_none(stmt.value)
                        ):
                            self._add_violation(
                                child,
                                "return-none-on-error",
                                "Returns None on error instead of raising",
                            )
        self._check_fallback_returned_through_a_local(node)

        self.generic_visit(node)
        self._function_stack.pop()

    def _check_fallback_returned_through_a_local(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> None:
        """00466 N29: judge the flow, not the ``return None`` token.

        A handler that binds None (or an empty default) to a local, which the
        function then returns with nothing rebinding it, behaves exactly like
        ``return None`` in the handler. The return may come later in the same
        handler, in the ``try``'s ``finally:``, or anywhere after the ``try``;
        the ``try``'s own ``else:`` never runs after a handler. It is not
        hiding when the handler re-raises, logs at warning or above, or records
        the problem on a list the function surfaces.
        """
        scope = list(_walk_own_scope(node))
        returns = _returns_of_a_local(scope)
        surfaced_lists = _lists_surfaced_in(scope)
        for try_node in (stmt for stmt in scope if isinstance(stmt, ast.Try)):
            for handler in try_node.handlers:
                if _handler_surfaces_the_error(handler, surfaced_lists):
                    continue
                for name, bound_line in _names_bound_to_a_fallback(handler).items():
                    if any(
                        returned == name
                        and (start := _flow_start(try_node, handler, bound_line, line)) is not None
                        and not _is_rebound_between(scope, name, start, line)
                        for returned, line in returns
                    ):
                        self._add_violation(
                            handler,
                            "return-none-via-local",
                            f"Handler binds a fallback to '{name}' that is returned "
                            "with no warning-or-above log, no re-raise and no "
                            "surfaced problem",
                        )

    def _is_log_and_continue(self, handler: ast.ExceptHandler) -> bool:
        """Does the handler only log (however spelt) and then carry on?

        Owner ruling B4 (N296). A body is flagged when it never raises, every
        statement is a call, a pass/continue/break, or a return/assignment of a
        trivial fallback, and at least one call is log-like. The sanctioned
        form, the named helper called with a real reason, is never flagged.
        """
        if any(isinstance(node, ast.Raise) for node in _walk_own_scope(handler)):
            return False
        calls: list[ast.Call] = []
        for stmt in handler.body:
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                calls.append(stmt.value)
            elif not _is_trivial_continuation(stmt):
                return False
        if any(
            _is_sanctioned_helper_call(call) or _hands_the_failure_to_a_reader(call)
            for call in calls
        ):
            return False
        return any(_is_log_like_call(call, handler.name) for call in calls)

    def _add_violation(self, node: ast.AST, rule: str, message: str) -> None:
        """Add a violation to the list, deduplicating by (file, line, rule)."""
        line: int = getattr(node, "lineno", 0)
        key = (str(self.filepath), line, rule)
        if key in self._seen:
            return
        self._seen.add(key)
        self.violations.append(
            {
                "file": str(self.filepath),
                "line": line,
                "function": self._function_stack[-1] if self._function_stack else None,
                "rule": rule,
                "message": message,
                "description": VIOLATION_TYPES.get(rule, "Unknown violation"),
            }
        )


def audit_file(filepath: Path) -> list[dict[str, Any]]:
    """Audit a single Python file for error hiding patterns."""
    try:
        with open(filepath, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=str(filepath))

        visitor = ErrorHidingVisitor(filepath)
        visitor.visit(tree)
        return visitor.violations

    except SyntaxError:
        # Skip files with syntax errors
        return []
    except (OSError, UnicodeDecodeError) as exc:
        # The file could not be opened or decoded at all — reported as a
        # finding rather than silently contributing zero violations, which
        # was indistinguishable from "this file is clean". A bare
        # `except Exception: print(...); return []` here used to be the
        # exact shape this auditor exists to catch, committed by the
        # auditor itself.
        return [
            {
                "file": str(filepath),
                "line": 0,
                "function": None,
                "rule": "unauditable-file",
                "message": f"Could not read {filepath} for error-hiding audit: {exc}",
                "description": VIOLATION_TYPES["unauditable-file"],
            }
        ]


def audit_directory(
    directory: Path,
    exclude_patterns: tuple[str, ...] = _DEFAULT_EXCLUDE_PATTERNS,
    root: Path | None = None,
) -> list[dict[str, Any]]:
    """Audit all Python files in a directory.

    ``root`` is the tree the exclusion patterns are relative to (the
    workspace when called from :func:`collect_python_violations`); it
    defaults to ``directory`` itself. See :func:`_is_excluded`.
    """
    all_violations = []

    for py_file in collect_python_files(directory, exclude_patterns, root):
        all_violations.extend(audit_file(py_file))

    return all_violations


def collect_python_files(
    directory: Path,
    exclude_patterns: tuple[str, ...] = _DEFAULT_EXCLUDE_PATTERNS,
    root: Path | None = None,
) -> list[Path]:
    """Every non-excluded ``*.py`` file under ``directory``."""
    base = directory if root is None else root
    return sorted(
        py_file
        for py_file in walk_files(directory, "*.py")
        if not _is_excluded(py_file, base, exclude_patterns)
    )


def extract_heredoc_python_blocks(content: str) -> list[tuple[int, str]]:
    """Find python-invocation heredocs in shell source; return their bodies.

    Each result is ``(body_start_line, source)`` where ``body_start_line`` is
    the 1-based line number of the FIRST line of the heredoc body within
    ``content`` — callers use it to offset AST line numbers back onto the
    original file (see ``audit_heredoc_python``).

    Only heredocs whose start line invokes python (``python``/``python3``, or
    a shell variable containing ``PYTHON`` such as ``${VENV_PYTHON}``) are  python-var-guidance-exempt: the shape DETECTED, not a recommendation
    extracted. A heredoc feeding some other command (``cat <<EOF``, or a
    ``while read ... done <<EOF`` loop) is left alone.
    """
    lines = content.splitlines()
    blocks: list[tuple[int, str]] = []
    total = len(lines)
    i = 0
    while i < total:
        match = _PYTHON_HEREDOC_START_RE.search(lines[i])
        if match is None:
            i += 1
            continue

        strip_leading_whitespace = match.group(1) == "-"
        delimiter = match.group(3)

        body_start_index = i + 1  # 0-based index of the first body line
        body_lines: list[str] = []
        j = body_start_index
        terminated = False
        while j < total:
            candidate = lines[j].strip() if strip_leading_whitespace else lines[j]
            if candidate == delimiter:
                terminated = True
                break
            body_lines.append(lines[j])
            j += 1

        if terminated:
            blocks.append((body_start_index + 1, "\n".join(body_lines)))
            i = j + 1
        else:
            # Unterminated heredoc (e.g. a truncated/malformed file) — there
            # is nothing coherent to audit; move past the start line only.
            i += 1

    return blocks


def audit_heredoc_python(filepath: Path) -> list[dict[str, Any]]:
    """Extract and audit Python embedded in shell heredocs (Plan 00200 Phase 5).

    This closes the exact hiding place of the ``run_lint.sh``
    ``JSONDecodeError`` swallow that motivated this plan: Python logic living
    inside a ``python3 << 'EOF'`` heredoc in a ``.sh`` file was invisible to
    the ``*.py``-only auditor twice over (wrong file extension, wrong
    directory). Violations are reported against the ORIGINAL ``.sh`` file
    with line numbers offset onto the real file, not the extracted fragment.
    """
    try:
        content = filepath.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"could not read {filepath}: {exc}") from exc

    violations: list[dict[str, Any]] = []
    for body_start_line, source in extract_heredoc_python_blocks(content):
        try:
            tree = ast.parse(source, filename=str(filepath))
        except SyntaxError:
            # Unquoted heredocs allow shell ${VAR} interpolation inside the
            # body, which is not valid Python until the shell expands it.
            # Skip rather than false-positive on an unparseable fragment —
            # audit_file() already treats a genuine SyntaxError the same way.
            continue
        ast.increment_lineno(tree, body_start_line - 1)
        visitor = ErrorHidingVisitor(filepath)
        visitor.visit(tree)
        violations.extend(visitor.violations)

    return violations


def _enclosing_bash_function(content: str, line: int) -> str | None:
    """Best-effort nearest-preceding ``name() {`` for a given line number.

    Approximate by design: it does not track brace depth, relying instead on
    this project's convention of closing shell functions with a bare ``}``
    at column 0 (see scripts/venv-include.bash). Used only to populate the
    "function" field on shell-pattern violations for drift-proof exclusion
    matching; a violation with no function context lands at module level,
    which exclusions.json's "lines" matching already supports.
    """
    lines = content.splitlines()
    current: str | None = None
    for lineno in lines[: max(line - 1, 0)]:
        match = _BASH_FUNCTION_START_RE.match(lineno)
        if match:
            current = match.group(1)
        elif lineno == "}":
            current = None
    return current


def audit_shell_patterns(filepath: Path, strategy: ErrorHidingStrategy) -> list[dict[str, Any]]:
    """Scan a shell file for language-level error-hiding patterns.

    Reuses ``strategy.patterns`` (Plan 00200 Phase 5 Task 5.3) instead of
    reimplementing the regex list, so the write-time ``error_hiding_blocker``
    handler and this batch auditor can never disagree about what counts as
    shell error-hiding.
    """
    try:
        content = filepath.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"could not read {filepath}: {exc}") from exc

    violations: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for pattern in strategy.patterns:
        if pattern.name not in SHELL_PATTERN_RULES:
            raise ValueError(
                f"shell pattern {pattern.name!r} has no rule ID: add it to SHELL_PATTERN_RULES "
                "and scripts/qa/qa-rules.json"
            )
        for match in re.finditer(pattern.regex, content, re.MULTILINE):
            line = content.count("\n", 0, match.start()) + 1
            rule = SHELL_PATTERN_RULES[pattern.name]
            key = (line, rule)
            if key in seen:
                continue
            seen.add(key)
            violations.append(
                {
                    "file": str(filepath),
                    "line": line,
                    "function": _enclosing_bash_function(content, line),
                    "rule": rule,
                    "message": pattern.suggestion,
                    "description": f"Shell error-hiding pattern ({pattern.name}): {pattern.example}",
                }
            )

    return violations


def collect_shell_files(
    workspace: Path, exclude_patterns: tuple[str, ...] = _DEFAULT_EXCLUDE_PATTERNS
) -> list[Path]:
    """Gather every ``.sh`` / ``.bash`` file under the audited roots."""
    files: list[Path] = []

    for rel in AUDITED_DIRECTORIES:
        directory = workspace / rel
        if not directory.is_dir():
            continue
        for pattern in ("*.sh", "*.bash"):
            for shell_file in walk_files(directory, pattern):
                if _is_excluded(shell_file, workspace, exclude_patterns):
                    continue
                files.append(shell_file)

    for rel in AUDITED_ROOT_FILES:
        candidate = workspace / rel
        if candidate.suffix in _SHELL_EXTENSIONS and candidate.is_file():
            files.append(candidate)

    return sorted(files)


def collect_workspace_python_files(workspace: Path) -> list[Path]:
    """Every ``.py`` file the audit covers: audited dirs + audited root files."""
    files: list[Path] = []

    for rel in AUDITED_DIRECTORIES:
        directory = workspace / rel
        if directory.is_dir():
            files.extend(collect_python_files(directory, _DEFAULT_EXCLUDE_PATTERNS, workspace))

    for rel in AUDITED_ROOT_FILES:
        candidate = workspace / rel
        if candidate.suffix == ".py" and candidate.is_file():
            files.append(candidate)

    return files


def collect_python_violations(workspace: Path) -> list[dict[str, Any]]:
    """Audit every ``.py`` file under the audited roots (dirs + root files)."""
    return [
        violation
        for py_file in collect_workspace_python_files(workspace)
        for violation in audit_file(py_file)
    ]


def collect_shell_violations(workspace: Path) -> list[dict[str, Any]]:
    """Audit every shell file under the audited roots: embedded Python heredocs
    (Task 5.2) plus shell-language patterns reused from the write-time
    handler's strategy (Task 5.3)."""
    shell_strategy = ShellErrorHidingStrategy()
    violations: list[dict[str, Any]] = []

    for shell_file in collect_shell_files(workspace):
        violations.extend(audit_heredoc_python(shell_file))
        violations.extend(audit_shell_patterns(shell_file, shell_strategy))

    return violations


def format_violation_report(violations: list[dict[str, Any]]) -> str:
    """Format violations into a readable report."""
    if not violations:
        return "✅ No error hiding violations found!\n"

    # Group by file
    by_file: dict[str, list[dict[str, Any]]] = {}
    for v in violations:
        file = v["file"]
        if file not in by_file:
            by_file[file] = []
        by_file[file].append(v)

    # Build report
    lines = [f"❌ Found {len(violations)} error hiding violation(s)\n"]

    for file, file_violations in sorted(by_file.items()):
        lines.append(f"\n{file}:")
        for v in sorted(file_violations, key=lambda x: x["line"]):
            lines.append(f"  Line {v['line']}: {v['rule']}")
            lines.append(f"    {v['message']}")
            # A stale-exclusion finding carries no description — its message
            # already says everything. Demanding one crashed the text report
            # on exactly the runs that had something to report.
            description = v.get("description")
            if description:
                lines.append(f"    ({description})")

    return "\n".join(lines)


def load_exclusions(script_dir: Path) -> list[dict[str, Any]]:
    """Load intentional-pattern exclusions from JSON file."""
    exclusions_file = script_dir / "error_hiding_exclusions.json"
    if not exclusions_file.exists():
        return []
    try:
        with open(exclusions_file, encoding="utf-8") as f:
            data = json.load(f)
        exclusions = data.get("exclusions", []) if isinstance(data, dict) else []
        # Only well-formed entries are honoured. A malformed one is dropped
        # rather than trusted, which can only make the audit STRICTER — the
        # safe direction for a check whose job is to find hidden errors.
        return [entry for entry in exclusions if isinstance(entry, dict)]
    except Exception as e:
        print(f"Warning: could not load exclusions file: {e}", file=sys.stderr)
        return []


def apply_exclusions(
    violations: list[dict[str, Any]], exclusions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Remove violations that match an intentional-pattern exclusion entry.

    Exclusions support two matching strategies:
    - ``function``: matches by enclosing function name + rule (drift-proof)
    - ``lines``: matches by line number (legacy, drifts on code edits)

    Function-based matching is preferred. Line-based is kept for backward
    compatibility and for violations at module level.
    """
    if not exclusions:
        return violations

    return [v for v in violations if not any(_exclusion_matches(v, excl) for excl in exclusions)]


def _exclusion_matches(violation: dict[str, Any], exclusion: dict[str, Any]) -> bool:
    """Does this exclusion entry suppress this violation?

    Sole definition of the matching rule. apply_exclusions() and
    find_stale_exclusions() both call it, so "what an exclusion suppresses"
    and "what counts as an exclusion suppressing nothing" can never drift
    apart into two subtly different answers.
    """
    file_suffix = exclusion.get("file", "")
    if not violation["file"].endswith(file_suffix):
        return False
    excl_rule = exclusion.get("rule", "")
    if excl_rule and violation["rule"] != excl_rule:
        return False
    # Function-based match (preferred — immune to line drift)
    if "function" in exclusion:
        return bool(violation.get("function") == exclusion["function"])
    # Line-based match (retained for module-level and shell-script sites,
    # where there is no enclosing function to key on)
    return violation["line"] in exclusion.get("lines", [])


def find_stale_exclusions(
    violations: list[dict[str, Any]], exclusions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Exclusions that suppress nothing — reported so drift cannot stay silent.

    An exclusion is a standing licence to ignore a specific finding. When it
    stops matching, exactly two things can have happened, and they have
    opposite remedies:

    1. It DRIFTED. Line-keyed entries move out of alignment whenever code is
       inserted above them; function-keyed entries orphan when the function is
       renamed. The entry now exempts the wrong site while the real finding
       resurfaces somewhere else, which reads as a brand-new violation with no
       hint that a suppression caused it. Observed twice in one session in
       upgrade_version.sh.
    2. The underlying code was FIXED. The licence is spent and should be
       withdrawn, or it will silently cover a future re-introduction.

    Both are invisible without this check, because a suppression file is only
    ever consulted to REMOVE findings — nothing previously asked whether each
    entry still earned its place.

    Takes the UNFILTERED violation list.
    """
    stale: list[dict[str, Any]] = []
    for exclusion in exclusions:
        if any(_exclusion_matches(v, exclusion) for v in violations):
            continue
        target = exclusion.get("function") or exclusion.get("lines", [])
        stale.append(
            {
                "file": exclusion.get("file", "<unknown>"),
                "line": 0,
                "rule": "stale-exclusion",
                "function": exclusion.get("function"),
                "message": (
                    f"Exclusion for {exclusion.get('file', '<unknown>')} "
                    f"({exclusion.get('rule', 'any rule')} @ {target}) matches no "
                    "finding. Either it has DRIFTED off its target (code moved "
                    "above it), in which case realign it — or the code was fixed, "
                    "in which case delete/remove the entry so it cannot silently "
                    "cover a future re-introduction."
                ),
            }
        )
    return stale


def write_json_output(violations: list[dict[str, Any]], output_path: Path) -> None:
    """Write violations as JSON to output_path for QA pipeline consumption."""
    import json

    output_path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "summary": {
            "passed": len(violations) == 0,
            "total_violations": len(violations),
        },
        "violations": violations,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def run_audit(workspace: Path, json_mode: bool) -> int:
    """Audit ``workspace`` and return the process exit code.

    Split out of :func:`main` so the whole run — including the
    collected-nothing failure below — is reachable against an arbitrary
    workspace instead of only against this checkout.
    """
    if not json_mode:
        print("Auditing codebase for error hiding patterns...")
        print(f"Workspace: {workspace}\n")

    # A run that collected no files reports "no violations" and no stale
    # exclusions to match against — indistinguishable from a clean codebase,
    # and precisely how the absolute-path exclusion bug stayed quiet. There is
    # always something to audit in a real checkout, so zero candidates is a
    # broken invocation and is reported as a failure (Plan 00364 Task 5.4).
    candidates = collect_workspace_python_files(workspace) + collect_shell_files(workspace)
    if not candidates:
        print(
            f"error-hiding audit: no Python or shell files found under {workspace} "
            f"(searched {', '.join(AUDITED_DIRECTORIES)} plus "
            f"{', '.join(AUDITED_ROOT_FILES)}). Nothing was audited, so this run "
            "proves nothing — check the workspace path and the exclusion patterns.",
            file=sys.stderr,
        )
        return 1

    # Audit AUDITED_DIRECTORIES + AUDITED_ROOT_FILES (Plan 00200 Phase 5:
    # widened beyond "production code only" src/, which left the QA scripts
    # that IMPLEMENT the gates permanently exempt from the gate they enforce).
    all_violations = collect_python_violations(workspace) + collect_shell_violations(workspace)

    # Apply exclusions for intentional patterns (documented in
    # error_hiding_exclusions.json). They are read from the WORKSPACE being
    # audited, not from this file's own directory: an exclusion is a licence
    # for a specific finding in a specific tree, and reading another tree's
    # licences would report every one of them as stale.
    exclusions = load_exclusions(workspace / "scripts" / "qa")

    # Audit the exclusions themselves BEFORE applying them, against the
    # unfiltered set. A suppression file is otherwise only ever consulted to
    # REMOVE findings, so nothing asks whether each entry still earns its
    # place -- and a drifted entry exempts an innocent site while the real
    # finding resurfaces elsewhere looking like a brand-new violation.
    stale = find_stale_exclusions(all_violations, exclusions)

    all_violations = apply_exclusions(all_violations, exclusions) + stale

    if json_mode:
        output_path = workspace / "untracked" / "qa" / "error_hiding.json"
        write_json_output(all_violations, output_path)
    else:
        # Print report
        print(format_violation_report(all_violations))

    # Summary
    if all_violations:
        if not json_mode:
            print(f"\n⚠️  Action Required: Fix {len(all_violations)} violation(s)")
            print("These patterns violate FAIL FAST principles.")
        return 1

    if not json_mode:
        print("✅ All checks passed - no error hiding detected!")
    return 0


def _single_file_problem(path: Path) -> str | None:
    """Why ``path`` cannot be audited as one file, or None."""
    if not path.exists():
        return f"{path}: no such file"
    if not path.is_file():
        return f"{path}: not a file (--path takes one file)"
    if path.suffix != ".py" and path.suffix not in _SHELL_EXTENSIONS:
        return f"{path}: not a Python or shell file, so nothing was examined"
    return None


def out_of_scope_reason(path: Path, workspace: Path) -> str | None:
    """Why the tree run would not judge ``path``, or None when it would.

    A file inside the workspace is judged only if the tree run collects it, and
    that is decided by the tree run's own collectors, so the two cannot
    disagree. A file outside the workspace has no tree-run verdict to match, so
    it is judged as given.

    Cost, on purpose: the answer comes from collecting the whole audited set, which
    walks ``src/`` and ``scripts/`` to decide one file. A narrower test would be a
    second copy of the collectors' rules that could disagree with them; the single
    source of truth is worth the walk.
    """
    resolved = path.resolve()
    if not path_is_relative_to(resolved, workspace.resolve()):
        return None
    collected = {
        file.resolve()
        for file in (*collect_workspace_python_files(workspace), *collect_shell_files(workspace))
    }
    if resolved in collected:
        return None
    return (
        "it is outside the audited directories "
        f"({', '.join(AUDITED_DIRECTORIES)}) and root files, or in an excluded directory"
    )


def audit_single_file(path: Path, workspace: Path) -> list[dict[str, Any]]:
    """Audit ``path`` exactly as the tree run would, exclusions included.

    A Python file gets the AST audit; a shell file gets its embedded Python
    heredocs and the shell-language patterns. The exclusions are read from the
    workspace, as in :func:`run_audit`, so a finding the tree run excuses is
    excused here too and the two runs cannot disagree.
    """
    if path.suffix == ".py":
        violations = audit_file(path)
    else:
        violations = audit_heredoc_python(path) + audit_shell_patterns(
            path, ShellErrorHidingStrategy()
        )
    return apply_exclusions(violations, load_exclusions(workspace / "scripts" / "qa"))


def run_single_file(path: Path, workspace: Path, json_mode: bool) -> int:
    """Audit one file (DETECTOR-SPEC 5.2) and report on stdout. Writes no artefact."""
    problem = _single_file_problem(path)
    if problem is None:
        reason = out_of_scope_reason(path, workspace)
        if reason is not None:
            problem = f"{path}: not judged by the tree run ({reason}), so nothing was examined"
    if problem is not None:
        print(f"audit_error_hiding: {problem}", file=sys.stderr)
        return 1
    violations = audit_single_file(path, workspace)
    if json_mode:
        report = {
            "summary": {
                "passed": not violations,
                "total_violations": len(violations),
                "files_scanned": 1,
            },
            "violations": violations,
        }
        print(json.dumps(report, indent=2))
    else:
        print(format_violation_report(violations))
    return 1 if violations else 0


def main() -> int:
    """Main entry point: audit this checkout, or one file with ``--path FILE``."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--json", action="store_true", dest="json_mode")
    parser.add_argument("--path", type=Path, default=None, help="audit this one file")
    args = parser.parse_args()
    workspace = Path(__file__).parent.parent.parent
    if args.path is not None:
        return run_single_file(args.path, workspace, args.json_mode)
    return run_audit(workspace, json_mode=args.json_mode)


if __name__ == "__main__":
    sys.exit(main())
