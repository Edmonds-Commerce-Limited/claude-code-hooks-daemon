"""RootRecursionGuardHandler - block recursive scanners rooted at catastrophic paths.

Plan 00142, Layer A. Written after an orphaned ``ugrep -rl "class X" /`` ran
unreaped for ~115 minutes at >1000% CPU (see
``untracked/hooks-daemon-runaway-background-shell-harvester.md``).

The handler blocks a recursive scanner — ``grep -r/-R/-rl``, ``ugrep -r``,
``rgrep``, ``find``, ``fd``/``fdfind``, ``rg`` — whose path argument resolves to
a catastrophic root location (``/``, ``/proc``, ``/sys``, ``/home``, ``/root``,
``~``, ``$HOME``). Recursing from such a root walks the entire filesystem
(including ``/proc``, network mounts, container overlays) and, where ``grep`` is
aliased to multi-threaded ``ugrep``, saturates every core.

``du`` and ``ls -R`` are in scope too (ledger N385): they walk the same tree
for the same cost, so ``du -sh /`` and ``ls -R /`` are blocked, while ``ls /``,
``ls -la /`` and ``du -sh /workspace`` are not. The command is read past
wrappers (``sudo``, ``time``, ``env``) and into ``bash -c '...'`` bodies, and
the current user's home directory (``$HOME`` spelled out) is the home tree.

Why ``pipe_blocker`` does not catch this: it allowlists ``grep``/``find`` as
"cheap" filters and guards against output truncation, not resource blow-up. And
``... | head`` does NOT bound a ``-l``/``-rl`` scan — ``head`` closes the pipe,
but a producer that matches nothing never writes, so it never receives SIGPIPE
and runs to completion across the whole disk.

Escape hatch (mirrors git_stash's ``MUST_STASH_BECAUSE=``):
    MUST_SCAN_ROOT_BECAUSE="reason"; grep -rl x /
"""

import os
import posixpath
import re
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command, grep_targets
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.command_evasion import (
    PIPE_AT_LINE_END,
    strip_reserved_word_prefix,
)
from claude_code_hooks_daemon.utils.command_position import (
    SHELL_NAMES,
    is_shell_command_option,
)
from claude_code_hooks_daemon.utils.escape_hatch import command_declares_hatch
from claude_code_hooks_daemon.utils.find_expression import FIND_EXEC_ACTIONS
from claude_code_hooks_daemon.utils.path_exclusion import resolve_project_root
from claude_code_hooks_daemon.utils.path_predicates import path_is_file
from claude_code_hooks_daemon.utils.shell_segmentation import (
    peel_command_wrappers,
    split_unquoted_spans,
)
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

# Full first-fire teaching content (Plan 00116), preserving the pre-migration
# handler's rich prose verbatim.
_ROOT_RECURSION_VERBOSE_CONTENT = (
    "A recursive scanner (grep -r/-rl, ugrep, find, fd, rg, du, ls -R) was pointed "
    "at /, /proc, /sys, /home, /root, ~ or $HOME. This walks the ENTIRE "
    "filesystem (including /proc, network mounts, container overlays) and, "
    "where grep is aliased to multi-threaded ugrep, saturates every core. "
    "An incident like this ran for ~115 minutes at >1000% CPU.\n\n"
    "`... | head` does NOT bound the work: head closes the pipe, but a -l/-rl "
    "scan that matches nothing never writes, so it never gets SIGPIPE and runs "
    "to completion across the whole disk.\n\n"
    "DO THIS INSTEAD — scope the search to the project:\n"
    '  rg -l "pattern" .\n'
    '  grep -rl "pattern" "$CLAUDE_PROJECT_DIR"\n'
    "Prefer rg (respects .gitignore, far cheaper) over grep -r.\n\n"
    "ESCAPE HATCH (if you truly must scan from a root):\n"
    '  MUST_SCAN_ROOT_BECAUSE="explain why"; grep -rl x /'
)

# Escape hatch: MUST_SCAN_ROOT_BECAUSE="non-empty reason" bypasses the block.
_ESCAPE_HATCH: Final = "MUST_SCAN_ROOT_BECAUSE"

# Scanners that ALWAYS recurse from their path argument (no flag required).
_ALWAYS_RECURSIVE_SCANNERS: Final[frozenset[str]] = frozenset(
    {"find", "fd", "fdfind", "rg", "rgrep"}
)

# Grep-family scanners that recurse ONLY when given an -r/-R style flag.
_GREP_FAMILY_SCANNERS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep", "ugrep"})

# Long recursion flags for the grep family.
_GREP_RECURSIVE_LONG: Final[frozenset[str]] = frozenset({"--recursive", "--dereference-recursive"})

# `du` and `ls -R` walk a tree exactly as `find` does, so a catastrophic root
# costs the same disk walk whatever the tool prints. `du` always walks (its
# depth option limits the printing, not the walk); `ls` only with -R.
_DU: Final = "du"
_LS: Final = "ls"
_LS_RECURSIVE_LONG: Final[frozenset[str]] = frozenset({"--recursive"})

# A short-flag cluster like -rl, -Rn, -rm1 (recursion bundled with other flags).
_SHORT_FLAG_CLUSTER_RE: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z][A-Za-z0-9]*")

# Shell separators that delimit independent command segments, longest first.
# ``&`` is deliberately NOT split on (it appears inside redirections like
# ``2>&1``). Read quote-aware, so a ``;`` inside ``bash -c '...'`` stays in the body.
_SEGMENT_SEPARATORS: Final[tuple[str, ...]] = ("||", "&&", ";", "|", "\n")
_PIPE: Final = "|"

# A `bash -c` body is read as a command of its own, to this nesting.
_MAX_SHELL_NESTING: Final = 3

# Home-relative tokens that denote the user's entire home tree.
_HOME_EXACT: Final[frozenset[str]] = frozenset({"~", "$HOME", "${HOME}"})

# Default catastrophic roots. ``/`` is matched EXACTLY (never as a prefix, or it
# would block every absolute path). ``/home`` and ``/root`` are matched exactly
# (so a project living under them is not blocked); ``/proc``/``/sys`` match the
# dir or any descendant. ``~``/``$HOME`` are handled separately.
_DEFAULT_PREFIX_ROOTS: Final[tuple[str, ...]] = ("/proc", "/sys")
_DEFAULT_EXACT_ROOTS: Final[frozenset[str]] = frozenset({"/", "/home", "/root"})


def _command_token_basename(token: str) -> str:
    """Return the bare command name from a (possibly path-qualified) token."""
    return token.rsplit("/", 1)[-1]


_CHILDREN_GLOB: Final = "/*"


def _normalised(path: str) -> str:
    """An absolute ``path`` in normal form (``/workspace/..``, ``/./``, ``//proc``); else ``path``.

    ``posixpath.normpath`` keeps exactly two leading slashes (POSIX leaves
    ``//`` implementation-defined), but Linux reads ``//proc`` as ``/proc``, so
    the leading run collapses to one. A relative or home-relative path is
    returned unchanged: its place depends on a base or a spelling.
    """
    if not path.startswith("/"):
        return path
    return "/" + posixpath.normpath(path).lstrip("/")


def _spelled_out_home() -> str | None:
    """The current user's ``HOME`` as a scan root, or None when it is not one.

    ``/home/user`` is ``~`` spelled out, so it is a root like ``~``, including
    when it HOLDS the project (``/home/user/proj``): scanning it walks the whole
    home directory, far more than the project. It is not a root when it equals
    the project root or lies inside it (a container whose HOME is the project):
    scanning it is then the ordinary project scan this guard allows.
    """
    home = os.environ.get("HOME", "").rstrip("/")
    if not home:
        return None
    project = (resolve_project_root() or "").rstrip("/")
    if project and (home == project or home.startswith(project + "/")):
        return None
    return home


class _Verdict(IntEnum):
    """What the guard concluded about a command; a larger value outranks a smaller one."""

    SAFE = 0
    UNKNOWN = 1  # a root under /proc or /sys could not be stat'ed: file or tree?
    DANGEROUS = 2


def _root_verdict(token: str) -> _Verdict:
    """Judge whether ``token`` is a scan root that walks a whole catastrophic tree.

    ``/``, ``/home``, ``/root``, ``/proc``, ``/sys``, ``~`` and ``$HOME`` are
    the trees themselves (a trailing slash is the same root). A subdirectory of
    the home tree (``~/projects``) is a project root, and an existing FILE under
    ``/proc`` or ``/sys`` is a single read: neither walks the tree. A path under
    ``/proc`` or ``/sys`` that cannot be stat'ed is UNKNOWN, not a tree.
    """
    # An all-slash token (`//`) names the filesystem root, as `/` does; `''` names nothing.
    root = _normalised(token).rstrip("/") or token[:1]
    if root.endswith(_CHILDREN_GLOB):
        # `/*` is every child of the root: a walk of the same tree.
        root = root[: -len(_CHILDREN_GLOB)].rstrip("/") or "/"
    if root in _HOME_EXACT or root in _DEFAULT_EXACT_ROOTS:
        return _Verdict.DANGEROUS
    if root == _spelled_out_home():
        return _Verdict.DANGEROUS
    if any(root.startswith(prefix + "/") for prefix in _DEFAULT_PREFIX_ROOTS):
        is_file = path_is_file(root, unreadable_means=None)
        if is_file is None:
            return _Verdict.UNKNOWN
        return _Verdict.SAFE if is_file else _Verdict.DANGEROUS
    return _Verdict.DANGEROUS if root in _DEFAULT_PREFIX_ROOTS else _Verdict.SAFE


@dataclass(frozen=True)
class _ScanSyntax:
    """The option syntax that tells a scanner's operands apart."""

    short_values: str  # short options whose value is the next word (or attached)
    long_values: frozenset[str]  # long options whose value is the next word
    pattern_options: str = ""  # short options that SUPPLY the pattern
    pattern_long: frozenset[str] = frozenset()  # long options that supply the pattern
    depth_short: str = ""  # short option bounding the depth
    depth_long: frozenset[str] = frozenset()  # long options bounding the depth
    path_long: frozenset[str] = frozenset()  # long options whose value IS a scan root
    pattern_operand: bool = True  # the first operand is a pattern, not a path


_GREP_SYNTAX: Final = _ScanSyntax(
    short_values="efmABCdD",
    long_values=frozenset(
        {"regexp", "file", "max-count", "after-context", "before-context", "context"}
        | {"include", "exclude", "exclude-from", "exclude-dir", "include-dir", "directories"}
        | {"devices", "label", "binary-files"}
    ),
    pattern_options="ef",
    pattern_long=frozenset({"regexp", "file"}),
)
_RG_SYNTAX: Final = _ScanSyntax(
    short_values="efmABCgtTjMrEd",
    long_values=frozenset(
        {"regexp", "file", "max-count", "after-context", "before-context", "context", "glob"}
        | {"iglob", "type", "type-not", "type-add", "max-depth", "threads", "max-filesize"}
        | {"replace", "engine", "encoding", "pre", "pre-glob", "sort", "sortr", "colors"}
        | {"ignore-file", "max-columns", "path-separator"}
    ),
    pattern_options="ef",
    pattern_long=frozenset({"regexp", "file", "files"}),
    depth_short="d",
    depth_long=frozenset({"max-depth"}),
)
_FD_SYNTAX: Final = _ScanSyntax(
    short_values="deEtSjc",
    long_values=frozenset(
        {"max-depth", "extension", "exclude", "type", "size", "threads", "color", "min-depth"}
        | {"exact-depth", "changed-within", "changed-before", "owner", "format", "ignore-file"}
        | {"max-results", "search-path", "base-directory"}
    ),
    depth_short="d",
    depth_long=frozenset({"max-depth"}),
    path_long=frozenset({"search-path", "base-directory"}),
)
_DU_SYNTAX: Final = _ScanSyntax(
    short_values="dBtX",
    long_values=frozenset(
        {"max-depth", "block-size", "threshold", "exclude", "exclude-from", "files0-from"}
    ),
    pattern_operand=False,
)
_LS_SYNTAX: Final = _ScanSyntax(
    short_values="IwT",
    long_values=frozenset(
        {"ignore", "hide", "width", "tabsize", "block-size", "format", "sort", "time"}
        | {"time-style", "quoting-style", "indicator-style"}
    ),
    pattern_operand=False,
)
_SYNTAX_BY_COMMAND: Final[dict[str, _ScanSyntax]] = {
    **dict.fromkeys(_GREP_FAMILY_SCANNERS | {"rgrep"}, _GREP_SYNTAX),
    _DU: _DU_SYNTAX,
    _LS: _LS_SYNTAX,
    "rg": _RG_SYNTAX,
    "fd": _FD_SYNTAX,
    "fdfind": _FD_SYNTAX,
}

# A scan bounded to this many levels below its root does not walk the tree.
_BOUNDED_DEPTH: Final = 1


def _depth_within_bound(value: str | None) -> bool:
    return value is not None and value.isdigit() and int(value) <= _BOUNDED_DEPTH


def _find_roots(args: list[str]) -> tuple[list[str], bool]:
    """The start paths of a ``find`` and whether ``-maxdepth`` bounds it."""
    index = 0
    while index < len(args):
        if args[index] in ("-H", "-L", "-P") or args[index].startswith("-O"):
            index += 1
        elif args[index] == "-D":
            index += 2
        else:
            break
    roots: list[str] = []
    while index < len(args) and not args[index].startswith(("-", "(", "!", ",")):
        roots.append(args[index])
        index += 1
    # `-exec`/`-ok` hand every entry to another command, which may recurse.
    runs_a_command = any(arg in FIND_EXEC_ACTIONS for arg in args)
    bounded = not runs_a_command and any(
        arg == "-maxdepth" and _depth_within_bound(following)
        for arg, following in zip(args, [*args[1:], ""], strict=True)
    )
    return roots, bounded


def _search_roots(syntax: _ScanSyntax, args: list[str]) -> tuple[list[str], bool]:
    """The paths a grep/rg/fd-style scan walks and whether a depth option bounds it.

    The first operand is the PATTERN (unless an option supplies it), so
    ``rg "/home" src/`` scans ``src/`` only. An option's value is not an operand.
    """
    operands: list[str] = []
    roots: list[str] = []
    pattern_given = False
    bounded = False
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            operands.extend(args[index:])
            break
        value: str | None = None
        if arg.startswith("--"):
            name, equals, attached = arg[2:].partition("=")
            pattern_given = pattern_given or name in syntax.pattern_long
            takes_next = not equals and name in syntax.long_values
            value = attached if equals else (args[index] if takes_next else None)
            index += takes_next
            if name in syntax.path_long and value is not None:
                roots.append(value)
            if name in syntax.depth_long:
                bounded = bounded or _depth_within_bound(value)
        elif arg.startswith("-") and len(arg) > 1:
            for position, letter in enumerate(arg[1:], 1):
                if letter in syntax.short_values:
                    pattern_given = pattern_given or letter in syntax.pattern_options
                    attached = arg[position + 1 :]
                    takes_next = not attached
                    value = attached or (args[index] if index < len(args) else None)
                    index += takes_next
                    if letter in syntax.depth_short:
                        bounded = bounded or _depth_within_bound(value)
                    break
        else:
            operands.append(arg)
    skipped = 0 if pattern_given or not syntax.pattern_operand else 1
    return roots + operands[skipped:], bounded


def _tokenize(segment: str) -> list[str]:
    """Tokenize a command segment, tolerating shell syntax shlex cannot parse."""
    try:
        return linear_shlex.split(segment)
    except ValueError:
        # Unbalanced quotes etc. — fall back to whitespace splitting so detection
        # still runs (fail-safe toward catching the dangerous case).
        return segment.split()


# Pipe consumers that only read, count or format what they are given. A depth
# bound limits the work only when the next stage is one of these (or absent):
# `xargs`, `parallel`, `while read` and the like run a command on every entry.
_DATA_CONSUMERS: Final = frozenset(
    {"sort", "uniq", "wc", "grep", "egrep", "fgrep", "cat", "head", "tail", "cut", "tr", "tee"}
    | {"awk", "less", "more", "column", "nl", "jq", "cmp", "diff", "basename", "dirname"}
)
_PREFIX_COMMANDS: Final = frozenset({"sudo", "env", "command", "nice", "time"})


def _stage_head(segment: str) -> str:
    """The command a pipeline stage runs, past assignments, ``sudo``/``env`` and options."""
    for token in _tokenize(segment):
        name = _command_token_basename(token)
        if re.match(r"^\w+=", token) or name in _PREFIX_COMMANDS or token.startswith("-"):
            continue
        return name
    return ""


def _is_data_consumer(segment: str) -> bool:
    """Whether a pipeline stage only reads what it is piped."""
    return _stage_head(segment) in _DATA_CONSUMERS


def _option_recurses(
    arg: str, letters: str, syntax: _ScanSyntax, long_names: frozenset[str]
) -> bool:
    """Whether one option word asks a tool to recurse.

    A short cluster is read letter by letter up to the first letter that takes
    a value, because what follows that letter is the value and not more
    options: ``-rm1`` recurses, ``-m1r`` is a max-count of ``1r``.
    """
    if arg.startswith("--"):
        return arg in long_names
    if _SHORT_FLAG_CLUSTER_RE.fullmatch(arg) is None:
        return False
    for letter in arg[1:]:
        if letter in letters:
            return True
        if letter in syntax.short_values:
            return False
    return False


def _recurses(command: str, args: list[str]) -> bool:
    """Whether ``command`` with ``args`` walks the tree below its path operands."""
    if command in _ALWAYS_RECURSIVE_SCANNERS or command == _DU:
        return True
    if command in _GREP_FAMILY_SCANNERS:
        return any(_option_recurses(arg, "rR", _GREP_SYNTAX, _GREP_RECURSIVE_LONG) for arg in args)
    if command == _LS:
        return any(_option_recurses(arg, "R", _LS_SYNTAX, _LS_RECURSIVE_LONG) for arg in args)
    return False


def _command_start(tokens: list[str]) -> int:
    """Index of the word that names the command ``tokens`` run.

    Past ``VAR=value`` assignments and the shared wrapper table (``sudo -u bob``,
    ``env``, ``nice -n 5``, ``timeout 60``, ``command``), in any order.
    """
    index = 0
    while index < len(tokens):
        if re.match(r"^\w+=", tokens[index]):
            index += 1
            continue
        _, step = peel_command_wrappers(tokens[index:])
        if not step:
            break
        index += step
    return index


def _shell_body_verdict(args: list[str], depth: int) -> _Verdict:
    """The verdict on the ``-c`` string of a shell invocation."""
    for position, arg in enumerate(args):
        if not arg.startswith("-"):
            return _Verdict.SAFE
        if is_shell_command_option(arg):
            # The string is the first operand: options (and `--`) may still precede it.
            operands = [word for word in args[position + 1 :] if not word.startswith("-")]
            return _command_verdict(operands[0], depth + 1) if operands else _Verdict.SAFE
    return _Verdict.SAFE


def _segment_verdict(segment: str, feeds_xargs: bool = False, depth: int = 0) -> _Verdict:
    """Judge a single command segment: a root-rooted recursive scan, or not.

    ``feeds_xargs``: its output is piped to ``xargs``, which runs a command on
    every entry, so a depth bound no longer limits the work.
    """
    tokens = _tokenize(strip_reserved_word_prefix(segment))
    index = _command_start(tokens)
    if index >= len(tokens):
        return _Verdict.SAFE

    command = _command_token_basename(tokens[index])
    args = tokens[index + 1 :]

    if command in SHELL_NAMES:
        return _shell_body_verdict(args, depth) if depth < _MAX_SHELL_NESTING else _Verdict.SAFE

    if not _recurses(command, args):
        return _Verdict.SAFE

    if command == "find":
        roots, bounded = _find_roots(args)
    else:
        roots, bounded = _search_roots(_SYNTAX_BY_COMMAND[command], args)
    if bounded and not feeds_xargs:
        return _Verdict.SAFE
    # The worst root decides: a catastrophic root still denies beside an unstat-able one.
    return max((_root_verdict(root) for root in roots), default=_Verdict.SAFE)


def _command_verdict(command: str, depth: int = 0) -> _Verdict:
    """The worst verdict over the segments of ``command``.

    Segments are split quote-aware, so a ``;`` inside ``bash -c '...'`` stays in
    the body; ``depth`` counts the ``-c`` bodies already entered.
    """
    # A pipe that ends a line continues the pipeline onto the next one.
    command = PIPE_AT_LINE_END.sub("| ", command)
    spans = split_unquoted_spans(command, _SEGMENT_SEPARATORS)
    return max(
        (
            _segment_verdict(
                command[start:end],
                feeds_xargs=index + 1 < len(spans)
                and command[end : spans[index + 1][0]] == _PIPE
                and not _is_data_consumer(command[spans[index + 1][0] : spans[index + 1][1]]),
                depth=depth,
            )
            for index, (start, end) in enumerate(spans)
        ),
        default=_Verdict.SAFE,
    )


# ── The Grep and Glob tools (Plan 00650 Task 2.3) ───────────────────────────
#
# In Code Mode a script calls `Grep`/`Glob` directly instead of running a Bash
# search. Both walk the tree below their `path` (the payload cwd when none is
# given), so a catastrophic root there is the same walk `grep -r x /` is.
# Neither tool has a depth option, and a Glob pattern filters what is listed
# rather than bounding the walk, so a Glob is judged by its root alone, like a
# `find` with no `-maxdepth`. A relative pattern never moves that root; one that
# is itself absolute or home-relative (`/**/*.conf`, `~/**`) starts the walk at
# its literal head, and one that climbs (`../**`) is judged where it climbs to.
# There is no escape hatch on these tools: a deliberate whole-disk scan goes
# through Bash, where `MUST_SCAN_ROOT_BECAUSE` is declared in the command.

_GLOB_PATTERN_FIELD: Final = "pattern"
_GLOB_PATH_FIELD: Final = "path"
_WILDCARD_CHARS: Final = "*?[{"
_HOME_PREFIXES: Final[tuple[str, ...]] = ("~", "$HOME", "${HOME}")
_PARENT: Final = ".."


def _anchored(path: str) -> bool:
    """Whether ``path`` names its own place (absolute or home-relative), needing no base."""
    return path.startswith("/") or path.startswith(_HOME_PREFIXES)


def _placed(base: str | None, path: str) -> str | None:
    """``path`` placed under ``base``; None when it is relative and there is no absolute base.

    An absolute result is normalised (:func:`_normalised`); a home-relative one
    is kept literal, because ``~``/``$HOME`` is judged by its spelling.
    """
    if _anchored(path):
        return _normalised(path)
    if base is None or not _anchored(base):
        return None
    return _normalised(posixpath.join(base, path))


def _literal_head(pattern: str) -> str:
    """``pattern`` up to, not including, its first wildcard component."""
    components = pattern.split("/")
    cut = next(
        (i for i, part in enumerate(components) if any(c in part for c in _WILDCARD_CHARS)),
        len(components),
    )
    head = "/".join(components[:cut])
    return head or ("/" if pattern.startswith("/") else ".")


def _search_tool_roots(hook_input: dict[str, Any]) -> list[str]:
    """The roots a ``Grep`` or ``Glob`` call walks, placed against the payload cwd.

    A root that cannot be placed (relative, with no absolute cwd) is left out:
    there is nothing to judge, and the project-relative case is the common one.
    """
    tool_name = hook_input.get(HookInputField.TOOL_NAME)
    tool_input = hook_input.get(HookInputField.TOOL_INPUT)
    if tool_name not in (ToolName.GREP, ToolName.GLOB) or not isinstance(tool_input, dict):
        return []
    raw_cwd = hook_input.get(HookInputField.CWD)
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else None
    if tool_name == ToolName.GREP:
        candidates = [_placed(cwd, target) for target in grep_targets(tool_input)] or [cwd]
    else:
        path = tool_input.get(_GLOB_PATH_FIELD)
        base = _placed(cwd, path) if isinstance(path, str) and path else cwd
        pattern = tool_input.get(_GLOB_PATTERN_FIELD)
        candidates = _glob_roots(base, pattern if isinstance(pattern, str) else "")
    return [root for root in candidates if root]


def _glob_roots(base: str | None, pattern: str) -> list[str | None]:
    """The roots a Glob walks: its base, unless the pattern names a place of its own.

    A relative pattern (`etc/*.conf`) only filters what is listed under the
    base, so the base is judged as it stands (PR #500 review). An absolute or
    home-relative pattern starts the walk at its literal head instead. A
    pattern whose head climbs (`../..`) leaves the base, so the climbed-to
    directory is judged beside the base.
    """
    head = _literal_head(pattern) if pattern else "."
    if _anchored(head):
        return [_placed(base, head)]
    if head.split("/", 1)[0] == _PARENT:
        return [base, _placed(base, head)]
    return [base]


def _search_tool_verdict(hook_input: dict[str, Any]) -> _Verdict:
    """The worst verdict over the roots a Grep/Glob call walks; SAFE for any other tool."""
    return max(
        (_root_verdict(root) for root in _search_tool_roots(hook_input)), default=_Verdict.SAFE
    )


def _hook_verdict(hook_input: dict[str, Any]) -> _Verdict:
    """The guard's verdict on one tool call: a Bash command, or a Grep/Glob search."""
    command = get_bash_command(hook_input)
    if command:
        # Escape hatch: explicit justification bypasses the block.
        if command_declares_hatch(command, _ESCAPE_HATCH):
            return _Verdict.SAFE
        return _command_verdict(command)
    return _search_tool_verdict(hook_input)


class RootRecursionGuardHandler(PreToolUseHandlerBase):
    """Block recursive scanners (grep -r, find, fd, rg, ...) rooted at ``/``/home/etc."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.ROOT_RECURSION_GUARD,
            priority=Priority.ROOT_RECURSION_GUARD,
            tags=[HandlerTag.SAFETY, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        self._rule = Rule(
            rule_id=RuleID.ROOT_RECURSION_CATASTROPHIC,
            blocked="`grep -r`/`find`/`rg`/`du`/`ls -R`/... rooted at `/`, `/proc`, `/sys`, `/home`, `/root`, `~`, `$HOME`",
            why="Walks the entire filesystem and can pin every CPU core for hours",
            fix='Scope the search to the project (e.g. `rg -l "pattern" .`)',
            verbose=_ROOT_RECURSION_VERBOSE_CONTENT,
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return _hook_verdict(hook_input) is not _Verdict.SAFE

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [self._rule]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block a catastrophic root; allow with an advisory a root that cannot be stat'ed.

        Plan 00478: a path under ``/proc``/``/sys`` that cannot be stat'ed is
        neither a file nor a tree as far as the guard knows, so it warns.
        A command that ALSO holds a catastrophic root is still blocked.

        Block with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G): the first fire for a
        given agent is verbose (full teaching content); subsequent fires for
        the SAME agent are terse. An event with no transcript_path fails
        toward verbose every time (unknown disclosure state -> more info)
        since there is no key to track against.
        """
        if _hook_verdict(hook_input) is _Verdict.UNKNOWN:
            return unknown_verdict_allow(
                "root_recursion_guard",
                "a recursive scan of a path under /proc or /sys that could not be stat'ed, "
                "so it is not known whether it is a single file or a whole tree",
                "Name a single file, or a narrower directory, so the guard can tell",
            )
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(
            transcript_path, RuleID.ROOT_RECURSION_CATASTROPHIC
        ):
            message = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.ROOT_RECURSION_CATASTROPHIC)
            message = self._formatter.verbose(self._rule)

        return GatingResult(decision=Decision.DENY, reason=message)

    def get_claude_md(self) -> str | None:
        return (
            "## root_recursion_guard — recursive scans rooted at / are blocked\n\n"
            "A recursive scanner whose path argument resolves to a catastrophic root "
            "location is blocked, because it walks the entire filesystem and can pin "
            "every CPU core for hours.\n\n"
            "**Blocked** (recursive scanner + dangerous root path):\n\n"
            "- `grep -r`/`-R`/`-rl`, `ugrep -r`, `rgrep`, `find`, `fd`/`fdfind`, `rg`, "
            "`du`, `ls -R`\n"
            "- pointed at `/`, `/proc`, `/sys`, `/home`, `/root`, `~`, `$HOME` (or your "
            "home directory spelled out)\n"
            "- behind a wrapper (`sudo`, `time`, `env`) or inside `bash -c '...'`\n"
            "- the `Grep` and `Glob` tools (Code Mode scripts call them directly) "
            "when their `path` is such a root, or when they name no path and the "
            "cwd is one; an absolute or home-relative `Glob` pattern (`/**/*.conf`, "
            "`~/**`) is rooted at its literal head. These tools have no escape "
            "hatch: a deliberate whole-disk scan goes through Bash\n\n"
            "**Allowed**: the same scanners scoped to the project — "
            '`rg -l "x" .`, `grep -rl "x" "$CLAUDE_PROJECT_DIR"`, '
            "`grep -rl x src/`, `find . -name y`. Non-recursive `grep x /etc/hosts` "
            "is not affected. The guard judges the scan ROOT: a pattern operand "
            '(`rg "/home" src/`), a single file (`grep -r foo /proc/self/status`), '
            "a subdirectory of home (`~/projects`, `$HOME/proj`) and a scan bounded to "
            "one level (`find / -maxdepth 1`, `rg --max-depth 1 x /`) are allowed. "
            "`grep -r x /`, `find / -name x`, `du -sh /` and `rg x ~` stay blocked; "
            "`ls /`, `ls -la /` and `du -sh .` are allowed. A scan of a path under "
            "`/proc` or `/sys` that cannot be stat'ed is ALLOWED with an advisory "
            "(it is not known to be a tree); a catastrophic root in the same command "
            "still blocks.\n\n"
            "**Note**: `... | head` does NOT bound a `-l`/`-rl` scan — a producer that "
            "matches nothing never writes, so it never receives SIGPIPE and runs to "
            "completion across the whole disk.\n\n"
            "**Escape hatch** (rare legitimate whole-disk scan):\n"
            "```\n"
            'MUST_SCAN_ROOT_BECAUSE="explain why"; grep -rl x /\n'
            "```"
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # Stated once; the prose is rendered from it (Plan 00243).
        grep_probe = ToolPayload(
            tool_name=ToolName.GREP, tool_input={"pattern": "needle", "path": "/"}
        )
        glob_probe = ToolPayload(
            tool_name=ToolName.GLOB, tool_input={"pattern": "**/*.conf", "path": "/"}
        )
        tool_safety = (
            "Denied at PreToolUse, before the tool walks anything. Pattern 'needle' is "
            "not class-name shaped, so lsp_enforcement stays out of a live run."
        )
        return [
            AcceptanceTest(
                title="Grep tool rooted at / blocked",
                command=grep_probe.as_instruction(),
                tool_payload=grep_probe,
                description="Code Mode scripts call Grep directly; a Grep at / walks the disk",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"CLAUDE_PROJECT_DIR"],
                safety_notes=tool_safety,
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Glob tool rooted at / blocked",
                command=glob_probe.as_instruction(),
                tool_payload=glob_probe,
                description="A Glob at / lists the whole filesystem, so it is judged by its root",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED"],
                safety_notes=tool_safety,
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="recursive grep rooted at / blocked",
                command='false && grep -rl "class X" /',
                dispatch_as_bash=True,
                description="Blocks grep -rl rooted at / — steer to a scoped search",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"BLOCKED",
                    # The deny text scopes via "$CLAUDE_PROJECT_DIR", not an
                    # expanded project path (v3.55.0 Test 64).
                    r"CLAUDE_PROJECT_DIR",
                    r"MUST_SCAN_ROOT_BECAUSE",
                ],
                safety_notes=(
                    "'false &&' short-circuits so grep never executes. Detection happens "
                    "at the PreToolUse hook stage before the shell runs anything, so a "
                    "correct deny never lets the command run; the short-circuit is a second "
                    "layer of safety, not the mechanism relied on. NOTE: this command must "
                    "NOT be wrapped in echo — the handler tokenizes the command with shlex "
                    "and inspects the first real word of each shell segment, so "
                    'echo "grep -rl ... /" makes echo the detected command and silently '
                    "defeats detection."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="find rooted at / blocked",
                command="false && find / -type d -name phparkitect",
                dispatch_as_bash=True,
                description="Blocks find rooted at / (always recursive)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"head"],
                safety_notes=(
                    "'false &&' short-circuits so find never executes. See the previous "
                    "test's safety_notes for why this must not be wrapped in echo instead."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="scoped recursive grep allowed",
                command='false && grep -rl "needle" src',
                dispatch_as_bash=True,
                description="Allows a recursive scan scoped to a project subdirectory",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "The root is a literal project-relative path, not a shell expansion: "
                    "flaggable_content_channel_guard cannot place an expanded root such "
                    "as the project-dir variable, so that shape would draw its advisory in a "
                    "full-daemon run. The variable root stays covered by this handler's "
                    "unit tests. "
                    "'false &&' short-circuits so grep never executes even though this "
                    "case is allowed by this handler. Pattern is 'needle' (not a "
                    "class-name-shaped string) so this does not incidentally trip "
                    "lsp_enforcement's symbol-lookup heuristic in a live end-to-end run."
                ),
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
