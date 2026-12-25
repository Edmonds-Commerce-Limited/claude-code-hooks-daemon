"""Shared constants and utilities for lint strategies - DRY."""

import os
import sys
import tempfile
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants.layout import CORE_VENDORED_BUILD_DIR_NAMES
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.strategies.lint.protocol import (
    DeclaresFindingsExitCodes,
    DeclaresOptionalTool,
    NamesUnavailableCause,
    ProvidesCommandValues,
)
from claude_code_hooks_daemon.utils.path_segments import matches_path_segment

#: Prefix for the per-process compiler-output directory, so a leftover is
#: attributable to this daemon when someone goes looking in the temp dir.
_LINT_OUTPUT_DIR_PREFIX = "claude-hooks-daemon-lint-"

# Lint's own domain extras (Plan 00288 Task 3.2, measurement doc §3): a byte-
# compiled cache and VCS internals, neither of which is "vendored/build" but
# both harmless to skip when linting.
_LINT_EXTRA_SKIP_PATH_NAMES: tuple[str, ...] = ("__pycache__", ".git")

# Common paths to skip across ALL languages (vendor, build, etc.) -- the
# canonical core plus lint's own extras, each slash-suffixed so a skip
# pattern never matches a FILE sharing the bare name (see
# ``matches_skip_path``).
COMMON_SKIP_PATHS: tuple[str, ...] = tuple(
    f"{name}/" for name in (*sorted(CORE_VENDORED_BUILD_DIR_NAMES), *_LINT_EXTRA_SKIP_PATH_NAMES)
)


FILE_PLACEHOLDER = "{file}"

#: The running interpreter's own ``bin`` directory - the project venv, where a
#: Python project's console-script linters (``ruff``, ``mypy``) live.
INTERPRETER_BIN_DIR: Final[Path] = Path(sys.executable).parent


#: Standard per-user tool directories under the daemon user's HOME, searched
#: last and only where they exist: ``.local/bin`` (pipx, ``pip --user``),
#: ``.cargo/bin`` (cargo-installed tools) and ``go/bin`` (``go install``).
_HOME_TOOL_DIRS: Final[tuple[str, ...]] = (".local/bin", ".cargo/bin", "go/bin")


def _absolute_path_entries(path_value: str) -> list[Path]:
    """The absolute entries of a ``PATH``-style string; empty and relative ones are dropped.

    An empty entry means the current directory and a relative one is resolved
    against it, so honouring either would let the working tree choose which
    binary runs.
    """
    entries = (Path(entry) for entry in path_value.split(os.pathsep) if entry)
    return [entry for entry in entries if entry.is_absolute()]


def _home_tool_dirs() -> list[Path]:
    """The existing standard per-user tool directories of the daemon user's HOME."""
    try:
        home = Path.home()
    except RuntimeError:
        return []
    return [home / name for name in _HOME_TOOL_DIRS if (home / name).is_dir()]


def lint_search_dirs(
    bin_dirs: tuple[Path, ...], session_path: str | None = None
) -> tuple[Path, ...]:
    """Every directory :func:`resolve_lint_executable` searches, in search order, de-duplicated.

    The order is the workspace ``bin_dirs``, :data:`INTERPRETER_BIN_DIR`, the
    daemon process's ``PATH``, the SESSION's ``PATH`` (stamped on the payload
    from the connected hook process), then the existing standard per-user tool
    directories. A "tool not found" report quotes this list so it says WHY.
    """
    ordered = [
        *bin_dirs,
        INTERPRETER_BIN_DIR,
        *_absolute_path_entries(os.environ.get("PATH", "")),
        *_absolute_path_entries(session_path or ""),
        *_home_tool_dirs(),
    ]
    return tuple(dict.fromkeys(ordered))


def lint_subprocess_env(
    module_env: dict[str, str], session_path: str | None
) -> dict[str, str] | None:
    """The environment a lint subprocess runs with, or None to inherit the daemon's.

    Whenever the session's PATH is known the subprocess gets a ``PATH`` of the
    session's absolute entries followed by the daemon's, de-duplicated; no
    other variable changes. It is applied whenever the session PATH is known,
    not only when the tool itself was found there, because a launcher found on
    the daemon's PATH can equally need an interpreter that only the session's
    PATH holds (``#!/usr/bin/env node``, a ``java`` behind ``ktlint``), and a
    launcher that cannot find it exits 127. Relative and empty entries are
    dropped as in :func:`lint_search_dirs`.

    Args:
        module_env: Extra variables of the file's module context (may be empty).
        session_path: The session's ``PATH`` as stamped on the payload, if any.

    Returns:
        The full environment mapping, or None when there is neither a module
        environment nor a session PATH (the subprocess then inherits as before).
    """
    if not module_env and not session_path:
        return None
    env = {**os.environ, **module_env}
    if session_path:
        entries = [
            *_absolute_path_entries(session_path),
            *_absolute_path_entries(env.get("PATH", "")),
        ]
        env["PATH"] = os.pathsep.join(dict.fromkeys(str(entry) for entry in entries))
    return env


def session_path_from_hook_input(hook_input: dict[str, Any]) -> str | None:
    """The session's PATH the daemon stamped on a payload, or None when absent."""
    value = hook_input.get(HookInputField.SESSION_PATH)
    return value if isinstance(value, str) and value else None


def resolve_lint_executable(
    executable: str, bin_dirs: tuple[Path, ...], session_path: str | None = None
) -> str | None:
    """Resolve a lint tool name to a runnable path, or None if absent.

    The ONE resolver both lint gates use (`lint_on_edit` at Write/Edit time,
    `staged_lint_gate` at commit time), so the two can never launch different
    binaries for the same file. When the gate skipped the sub-project's tool
    directories, a pinned ``node_modules/.bin`` copy linted the file at edit
    time and a global ``PATH`` copy re-linted it at commit.

    Search order (see :func:`lint_search_dirs`): ``bin_dirs`` (the file's own
    workspace tool directories, e.g. ``vendor/bin``, ``node_modules/.bin``) in
    order, then :data:`INTERPRETER_BIN_DIR`, the daemon's ``PATH``, the
    session's ``PATH`` and the standard per-user tool directories. The
    workspace comes first because a project pins its linter version in its own
    manifest (Plan 00296). The session's ``PATH`` is searched because the
    daemon may have been started by a process whose own ``PATH`` lacks the
    directories the session's shell finds a tool in (GitHub #825). Relative
    and empty ``PATH`` entries are never searched. An absolute ``executable``
    is returned unchanged.

    Returning None rather than guessing is deliberate: callers treat an absent
    tool as "not checked", never as a failure, because a tool that is not
    installed must never block anyone.

    Args:
        executable: The command's first element, bare or absolute.
        bin_dirs: The file's resolved workspace ``bin_dirs``.
        session_path: The session's ``PATH`` as stamped on the payload, if any.

    Returns:
        The absolute path to run, or None when the tool is not found.
    """
    if Path(executable).is_absolute():
        return executable
    for directory in lint_search_dirs(bin_dirs, session_path):
        candidate = directory / executable
        # eacces-safe-exempt: resolving the LINTER binary from configured tool
        # directories, not the file under lint.
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


#: ``env`` flags that take no value.
_ENV_VALUELESS_FLAGS: Final[frozenset[str]] = frozenset(
    {"-i", "-0", "-v", "--ignore-environment", "--null", "--debug"}
)
#: ``env`` flags whose value is the next argument.
_ENV_VALUE_FLAGS: Final[frozenset[str]] = frozenset({"-u", "--unset"})


def _env_tool_index(argv: list[str]) -> int | None:
    """Index of the tool behind ``argv[0]`` (``env``), or None when it cannot be told.

    Skips ``NAME=VALUE`` assignments, ``--`` and the options of
    :data:`_ENV_VALUELESS_FLAGS` / :data:`_ENV_VALUE_FLAGS`. Any other option
    (``-S``, ``-C DIR``, ...) changes how the rest is read, so the shape is
    not guessed: None leaves the argv untouched.
    """
    index = 1
    while index < len(argv):
        word = argv[index]
        if word == "--":
            index += 1
            break
        if word in _ENV_VALUE_FLAGS:
            index += 2
        elif word in _ENV_VALUELESS_FLAGS or word.startswith("--unset="):
            index += 1
        elif word.startswith("-"):
            return None
        elif "=" in word:
            index += 1
        else:
            break
    return index if index < len(argv) else None


def resolve_wrapped_tool(
    parts: list[str], resolve: Callable[[str], str | None]
) -> list[str] | None:
    """Resolve a lint argv's real tool, looking through a leading ``env`` wrapper.

    ``env [NAME=VALUE ...] tool args`` makes ``env`` the command's first
    element, so resolving only that element leaves ``tool`` to ``PATH``, which
    never holds a workspace tool directory such as Composer's ``bin-dir``. The
    wrapper itself and the tool behind it are each rewritten to the absolute
    path :func:`resolve_lint_executable` finds; a bare command is resolved the
    same way and is otherwise unchanged.

    Args:
        parts: The argv built from the lint command template.
        resolve: The gate's own executable resolver (name -> absolute path or
            None), normally :func:`resolve_lint_executable` bound to the
            file's workspace ``bin_dirs``.

    Returns:
        A new argv with absolute executables, or None when the command's
        executable or the tool behind an ``env`` wrapper is not found (an
        absent tool means "not checked", never a failure).
    """
    resolved_head = resolve(parts[0])
    if resolved_head is None:
        return None
    result = [resolved_head, *parts[1:]]
    if Path(parts[0]).name != "env":
        return result
    index = _env_tool_index(result)
    if index is None:
        return result
    resolved_tool = resolve(result[index])
    if resolved_tool is None:
        return None
    result[index] = resolved_tool
    return result


#: Shell exit codes for "found but cannot execute" and "command not found".
_LAUNCHER_FAULT_EXIT_CODES: Final[frozenset[int]] = frozenset({126, 127})


def unavailable_reason(strategy: object, output: str) -> str:
    """Why the tool could not judge a file, on one line; empty when it said nothing.

    The strategy's own word where it has one (:class:`NamesUnavailableCause`), else the
    first line of the output.
    """
    if isinstance(strategy, NamesUnavailableCause):
        return strategy.tool_unavailable_cause(output)
    return output.strip().splitlines()[0] if output.strip() else ""


def is_findings_exit(strategy: object, returncode: int) -> bool:
    """Whether a NON-ZERO lint exit is a finding about the file.

    The ONE answer both lint gates use (`lint_on_edit` and `staged_lint_gate`),
    so an exit that only faults an edit's check can never fail a commit. A
    strategy implementing :class:`DeclaresFindingsExitCodes` names its findings
    codes and every other code is a fault; any other strategy keeps the
    original rule, every non-zero exit is a finding, EXCEPT 126 and 127: a
    launcher that cannot execute its payload or cannot find the interpreter it
    needs says nothing about the file, so those are a fault, never a finding.

    Args:
        strategy: The strategy that owns the command, or None for none.
        returncode: The command's non-zero exit code.

    Returns:
        True to report the output as a lint failure, False to treat the run as
        not having checked the file.
    """
    if isinstance(strategy, DeclaresFindingsExitCodes):
        return returncode in strategy.findings_exit_codes
    return returncode not in _LAUNCHER_FAULT_EXIT_CODES


def lint_tool_is_optional(strategy: object) -> bool:
    """Whether a missing tool for ``strategy`` is skipped silently (no advisory)."""
    return isinstance(strategy, DeclaresOptionalTool) and strategy.lint_tool_is_optional


def build_lint_argv(
    template: str,
    file_path: str,
    strategy: object,
    *,
    effective_path: str | None = None,
) -> list[str]:
    """Turn a lint command template into an argv list. The ONE place this is done.

    The template is split on whitespace FIRST and each placeholder is then
    replaced only where it is a whole element, so a substituted value is always
    exactly one argument: a path with a space is not re-tokenised, and a path or
    manifest value carrying a flag cannot append that flag to the linter's own
    command line (Plan 00412 class 7). Substituting into the string and
    splitting afterwards would do both.

    ``{file}`` becomes ``effective_path`` (default ``file_path``; Go lints the
    package directory rather than the file). A strategy implementing
    :class:`ProvidesCommandValues` also fills its own placeholders (Rust's
    ``{edition}``), so every caller that runs a strategy template gets them
    filled. A template that does not mention a placeholder is unaffected.
    """
    placeholders = {FILE_PLACEHOLDER: effective_path if effective_path is not None else file_path}
    if isinstance(strategy, ProvidesCommandValues):
        placeholders.update(
            {f"{{{name}}}": value for name, value in strategy.command_values(file_path).items()}
        )
    return [placeholders.get(part, part) for part in template.split()]


@lru_cache(maxsize=1)
def lint_output_dir() -> str:
    """One directory for every artefact a lint command is told to emit.

    A syntax check that compiles has to put its output somewhere, and beside
    the user's source file is the one place it must not go. Kotlin (``-d``)
    and Rust (``--out-dir``) each named a FIXED path in the shared temp
    directory, which hands two problems to a multi-user host: the name is
    predictable, so another user can pre-create it as a symlink and steer
    compiler output through it, and two concurrent lint runs write into the
    same place regardless of who owns it.

    ``mkdtemp`` answers both -- an unguessable name, created 0700, once per
    process -- and being resolved here rather than spelled in each strategy
    means a third caller cannot reintroduce a literal.

    Not cleaned up on exit: the artefacts are small, the daemon is long-lived,
    and a strategy that deleted the directory mid-process would break the next
    lint run in the same process.

    Returns:
        Absolute path to the shared per-process output directory.
    """
    return tempfile.mkdtemp(prefix=_LINT_OUTPUT_DIR_PREFIX)


def matches_skip_path(file_path: str, skip_paths: tuple[str, ...]) -> bool:
    """Check if file path matches any skip path pattern, segment-bounded.

    A thin re-export of :func:`~claude_code_hooks_daemon.utils.path_segments.
    matches_path_segment` (Plan 00458), which now holds the one
    implementation every skip-list site shares -- this function's own
    docstring is where the segment-vs-substring fix was first written, and
    every other site was moved onto it rather than re-deriving it (see
    ``CLAUDE/Security/AsymmetricSiblingProtection.md``). Kept under this name
    because lint/ESLint strategies import it by this name; no
    ``project_root`` is passed here, so behaviour is unchanged: segment-
    bounded directly against ``file_path`` as given.

    Args:
        file_path: Full file path to check.
        skip_paths: Tuple of path patterns to skip.

    Returns:
        True if the file is in a skip path.
    """
    return matches_path_segment(file_path, skip_paths)
