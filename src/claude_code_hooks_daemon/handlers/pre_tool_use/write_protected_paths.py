"""Handler keeping listed paths read-only for agents (Plan 00499).

Some files are maintained outside the agent: an infrastructure-as-code run
places them, or a human edits them, and the agent only ever READS them. This
handler denies every route by which an agent could create, change, move onto or
delete such a file, and never denies reading one.

It is off by default and does nothing without the ``paths`` option, a list of
repository-relative globs. It covers the file tools (``Write``, ``Edit``,
``NotebookEdit``) and the Bash routes the shared write scan can name: a
redirect, ``tee``, a heredoc redirect, ``sed -i``, ``dd of=``, a copy, move,
install or link onto the path, and a deletion or truncation of it
(``rm``, ``unlink``, ``touch``, ``truncate``, ``: >``). Past those precise routes, a command that
names a listed path and is not known to only read it (:data:`READ_ONLY_VERBS`) is denied: wrappers
(``flock``, ``chronic``), brace groups, ``for`` loops, ``bash -c`` / ``eval`` strings and absolute
command paths are read through to the command they run. It is a guard against an agent's mistake,
not against a human or a process running outside Claude Code.

Where a command cannot be read and no listed path is literally named in it (a glob with no
literal part, such as ``**``), the handler cannot decide: it allows with an advisory and an
``UNKNOWN-VERDICT`` log line (Plan 00478). A command that names a listed path still denies.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, Final, NamedTuple

from claude_code_hooks_daemon.constants import HandlerTag, HookInputField
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import repository_root, scan_bash_write_targets
from claude_code_hooks_daemon.utils.find_expression import FIND_EXEC_ACTIONS
from claude_code_hooks_daemon.utils.shell_expansion import (
    TooManyToEnumerateError,
    iter_normalised_shell_words,
    shell_word_spellings,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    shell_word_spans,
    strip_quoted_heredoc_bodies,
)
from claude_code_hooks_daemon.utils.simple_commands import (
    SHELL_INTERPRETERS,
    SimpleCommand,
    brace_variants,
    git_subcommand,
    has_unquoted_glob,
    nested_command_strings,
    simple_commands,
    text_from,
    unquote,
    unroll_for_loops,
)
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

#: Commands known to only READ the files they are given. A command naming a listed
#: path that is on none of these lists is denied (fail closed): what it does to
#: the file is unknown. A write redirect onto the path is judged apart, by the
#: shared write scan, whatever command carries it.
READ_ONLY_VERBS: Final[frozenset[str]] = frozenset(
    {
        # print or search
        "cat",
        "tac",
        "less",
        "more",
        "head",
        "tail",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "wc",
        "nl",
        "od",
        "strings",
        "cut",
        "jq",
        "cmp",
        "diff",
        # describe
        "ls",
        "stat",
        "file",
        "lsattr",
        "du",
        "readlink",
        "realpath",
        "basename",
        "dirname",
        "sha1sum",
        "sha256sum",
        "sha512sum",
        "md5sum",
        "cksum",
        # test
        "test",
        "[",
        "[[",
        "true",
        "false",
        ":",
        # print text
        "echo",
        "printf",
        # read a file into the shell, or change only shell state
        "source",
        ".",
        "export",
        "unset",
        "declare",
        "readonly",
        "local",
        "set",
        "cd",
        "pushd",
        "popd",
        "type",
        "which",
        # filters and viewers; the ones that can write are checked apart
        "sort",
        "uniq",
        "awk",
        "gawk",
        "mawk",
        "xxd",
        "hexdump",
        "column",
        "bat",
        "view",
        "shellcheck",
        "comm",
        "paste",
        "fold",
        "expand",
        "unexpand",
        "rev",
        "base64",
        "tree",
    }
)

#: Options of a command in the read-only set that WRITE the file they are given.
WRITE_OPTIONS: Final[dict[str, frozenset[str]]] = {
    "git": frozenset({"--output"}),
    "less": frozenset({"-o", "-O", "--log-file"}),
    "sort": frozenset({"-o", "--output"}),
    "docker": frozenset({"-o", "--output"}),
}
#: Readers that write their last file operand once they have more than this many.
MAX_READ_OPERANDS: Final[dict[str, int]] = {"xxd": 1, "uniq": 1}
#: ``awk`` options and program text that make it write.
_AWK_VERBS: Final[frozenset[str]] = frozenset({"awk", "gawk", "mawk"})
_AWK_IN_PLACE: Final[str] = "inplace"
_AWK_SYSTEM_RE: Final[re.Pattern[str]] = re.compile(r"\bsystem\s*\(")
#: A lone ``|`` (or ``|&``) is a pipe to or from a command; ``||`` is logical or.
_AWK_PIPE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\|)\|(?!\|)")
_AWK_PRINT_RE: Final[re.Pattern[str]] = re.compile(r"\bprintf?\b")
#: Characters after which a ``/`` opens a regex literal rather than dividing.
_AWK_REGEX_OPENERS: Final[str] = "{(,;!~&|=<>?:\n"
#: A string literal as :func:`_awk_without_literals` leaves it.
_AWK_BLANKED_LITERAL: Final[str] = '""'
#: What may follow a destination that is one whole string literal.
_AWK_EXPRESSION_ENDS: Final[frozenset[str]] = frozenset({"", ";", "}", "\n", ")"})
#: The ``&`` of gawk's two-way ``|&``.
_AWK_PIPE_COPROCESS: Final[str] = "&"
_AWK_GETLINE: Final[str] = "getline"


def _awk_without_literals(program: str) -> str:
    """``program`` with string and regex literals and comments blanked out, so an
    operator inside one is not read as code. A literal that never closes is a
    syntax error awk refuses to run, so the rest of it is blanked too."""
    out: list[str] = []
    index = 0
    while index < len(program):
        char = program[index]
        previous = next((c for c in reversed(out) if not c.isspace() or c == "\n"), "\n")
        if char == "#":
            while index < len(program) and program[index] != "\n":
                index += 1
            continue
        if char == '"' or (char == "/" and previous in _AWK_REGEX_OPENERS):
            closer = char
            index += 1
            while index < len(program) and program[index] != closer:
                if program[index] == "\n" and closer == "/":
                    break
                index += 2 if program[index] == "\\" else 1
            out.append(closer * 2)
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _awk_print_redirects(code: str) -> Iterator[int]:
    """Offset just past each output redirect (``>``/``>>``) of a ``print`` in
    literal-blanked awk ``code``; a ``>`` inside parentheses is a comparison."""
    for statement in _AWK_PRINT_RE.finditer(code):
        depth = 0
        position = statement.end()
        while position < len(code):
            char = code[position]
            if char in "([":
                depth += 1
            elif char in ")]":
                depth -= 1
            elif depth <= 0 and char in ";}\n":
                break
            elif depth <= 0 and char == ">" and code[position + 1 : position + 2] != "=":
                yield position + (2 if code[position + 1 : position + 2] == ">" else 1)
                break
            position += 1


def _awk_program_writes(program: str) -> bool:
    """Whether an awk program can write: an output redirect or pipe in a ``print``,
    a pipe to or from a command, or ``system()``. A comparison (``>=``, ``>`` in
    a condition or in parentheses), a regex alternation, a ``||`` and a quoted bar
    are reads."""
    code = _awk_without_literals(program)
    if _AWK_SYSTEM_RE.search(code) or _AWK_PIPE_RE.search(code):
        return True
    return next(_awk_print_redirects(code), None) is not None


def _awk_literal_at(code: str, position: int) -> bool:
    """Whether the expression at ``position`` of literal-blanked ``code`` is one
    whole string literal (blanked to ``""``), not a concatenation or a variable."""
    rest = code[position:].lstrip(_AWK_PIPE_COPROCESS).lstrip()
    if not rest.startswith(_AWK_BLANKED_LITERAL):
        return False
    after = rest[len(_AWK_BLANKED_LITERAL) :].lstrip(" \t")
    return after[:1] in _AWK_EXPRESSION_ENDS


def _awk_destination_computed(program: str) -> bool:
    """Whether a WRITING awk program computes where it writes (``print > FILENAME``,
    ``> $1``, ``| cmd``, ``system(...)``), as opposed to writing only to string
    literals (``print > "/tmp/out"``, ``print | "sort"``), which the program text
    itself names. ``"cmd" | getline`` reads from a literal command."""
    code = _awk_without_literals(program)
    if _AWK_SYSTEM_RE.search(code):
        return True
    for pipe in _AWK_PIPE_RE.finditer(code):
        before = code[: pipe.start()].rstrip()
        after = code[pipe.end() :].lstrip(_AWK_PIPE_COPROCESS).lstrip()
        if after.startswith(_AWK_GETLINE):
            if not before.endswith(_AWK_BLANKED_LITERAL):
                return True
        elif not _awk_literal_at(code, pipe.end()):
            return True
    return any(not _awk_literal_at(code, at) for at in _awk_print_redirects(code))


#: Options whose value is a file the command only READS, for any command.
READ_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"--env-file", "--vault-password-file", "--vault-pass-file", "--cov"}
)
#: The same, for commands whose ``-f`` / ``--file`` names an input file.
READ_FILE_OPTION_VERBS: Final[frozenset[str]] = frozenset(
    {"docker", "docker-compose", "podman", "podman-compose", "dotenv"}
)
READ_FILE_OPTIONS: Final[frozenset[str]] = frozenset({"-f", "--file"})

#: ``xargs`` options that take a value as the next word.
_XARGS_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-I", "-n", "-L", "-P", "-s", "-d", "-E", "-a", "--arg-file", "--max-args", "--max-procs"}
)
_XARGS_REPLACE_OPTION: Final[str] = "-I"
_XARGS: Final[str] = "xargs"
#: Commands that copy their operands out unless the producer's names are the destination.
_COPY_VERBS: Final[frozenset[str]] = frozenset({"cp", "install", "ln"})
#: Commands and their options that copy or move a directory tree.
_TREE_COPY_VERBS: Final[frozenset[str]] = frozenset({"cp", "mv", "install"})
_TREE_COPY_FLAG_LETTERS: Final[str] = "rRaT"
_TREE_COPY_LONG_FLAGS: Final[frozenset[str]] = frozenset(
    {"--recursive", "--archive", "--no-target-directory"}
)

#: ``find`` flags that change or write files, and those that run a command per file.
_FIND: Final[str] = "find"
_FIND_WRITE_FLAGS: Final[frozenset[str]] = frozenset(
    {"-delete", "-fprint", "-fprint0", "-fls", "-fprintf"}
)
_FIND_NAME_FLAGS: Final[frozenset[str]] = frozenset({"-name", "-iname"})
_FIND_PATH_FLAGS: Final[frozenset[str]] = frozenset(
    {"-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex"}
)
_FIND_EXPRESSION_START: Final[tuple[str, ...]] = ("-", "(", "!", ")")

#: An output redirection, with its target when glued on (group 1 empty otherwise).
_OUTPUT_REDIRECT_TARGET_RE: Final[re.Pattern[str]] = re.compile(r"^(?:[0-9]*>>?|&>>?)(?!&)(.*)$")

#: What introduces a name `xargs` reads its input from.
_XARGS_INPUT_OPERATORS: Final[frozenset[str]] = frozenset({"<<<", "<", "-a", "--arg-file"})

_GOFMT: Final[str] = "gofmt"
#: A word that starts with an expansion, so it may be an option.
_EXPANDED_WORD: Final[re.Pattern[str]] = re.compile(r"[\"']?[$`]")
#: The ``gofmt`` flags that list, print or check. Go flags do not cluster, and any other
#: one (``-w``, ``-cpuprofile``) may write.
_GOFMT_READ_FLAGS: Final[frozenset[str]] = frozenset({"l", "d", "s", "e", "r"})
_RUFF: Final[str] = "ruff"
_RUFF_FIX_OPTIONS: Final[frozenset[str]] = frozenset({"--fix", "--fix-only", "--unsafe-fixes"})
_RUFF_CHECK_OPTIONS: Final[frozenset[str]] = frozenset({"--check", "--diff"})
_DOCKER: Final[str] = "docker"
_DOCKER_BUILD: Final[str] = "build"

#: Verbs that read lines into a variable, for a loop whose body writes through it.
_READ_LOOP_VERBS: Final[frozenset[str]] = frozenset({"read", "mapfile", "readarray"})

#: ``export F=P`` and the like set a variable; read as the plain assignment they are.
_DECLARATION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"(^|[;&|\n(][ \t]*)(?:export|declare|typeset|local|readonly)(?:[ \t]+-[A-Za-z]+)*[ \t]+"
    r"(?=[A-Za-z_][A-Za-z0-9_]*=)"
)

#: Commands whose effect on a file the shared write scan judges precisely
#: (a redirect-free ``cp {p} /tmp/x`` is a read, ``rm {p}`` is not).
SCAN_JUDGED_VERBS: Final[frozenset[str]] = frozenset(
    {"cp", "mv", "install", "ln", "rm", "unlink", "touch", "truncate", "tee", "dd", "sed"}
)

#: ``git`` subcommands that never change a working-tree file's content.
GIT_READ_ONLY_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {
        "diff",
        "log",
        "show",
        "status",
        "blame",
        "annotate",
        "ls-files",
        "ls-tree",
        "grep",
        "add",
        "commit",
        "rev-parse",
        "check-ignore",
        "cat-file",
        "diff-tree",
        "diff-index",
        "diff-files",
        "shortlog",
        "cherry",
        "merge-base",
        "rev-list",
        "for-each-ref",
        "show-ref",
        "describe",
        "name-rev",
        "ls-remote",
        "branch",
        "tag",
        "reflog",
        "show-branch",
    }
)
#: ``git`` subcommands the shared write scan judges (``git rm``, ``git mv``).
GIT_SCAN_JUDGED_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"rm", "mv"})
_GIT: Final[str] = "git"
_GIT_INIT: Final[str] = "init"
_GIT_DIRECTORY: Final[str] = ".git"
#: A text that may hold a command substitution, and so has a second view to judge.
_HOLDS_SUBSTITUTION: Final[re.Pattern[str]] = re.compile(r"\$\(|`")
_EVAL: Final[str] = "eval"

#: Every command this handler has a rule for; behind a wrapper it does not
#: know, the first later word naming one of these is the command the wrapper runs.
_KNOWN_VERBS: Final[frozenset[str]] = (
    READ_ONLY_VERBS | SCAN_JUDGED_VERBS | SHELL_INTERPRETERS | {_GIT, _EVAL}
)

#: How many levels of ``bash -c '...'`` / ``eval`` are read as commands; past it
#: the code is judged by whether it visibly names a listed path.
MAX_SHELL_DEPTH: Final[int] = 3
#: How many variables set before a ``cd`` travel with each later part; past it the
#: result is untrusted, so paths are judged by file name as well.
MAX_CARRIED_ASSIGNMENTS: Final[int] = 32

#: The tool-input field each file tool names its target in.
_FILE_TOOL_TARGET_KEYS: Final[dict[str, str]] = {
    ToolName.WRITE: "file_path",
    ToolName.EDIT: "file_path",
    ToolName.NOTEBOOK_EDIT: "notebook_path",
}

PATHS_OPTION: Final[str] = "paths"

_RECURSIVE: Final[str] = "**"
#: A shell wildcard: `*`, `?`, or a bracket class. A `[` with no closing `]` is a
#: literal character in bash, so it is not one.
_WILDCARDS: Final[re.Pattern[str]] = re.compile(r"[*?]|\[(?:\][^\]]*\]|[^\]]+\])")
#: A value of wildcards alone (``*``, ``**``): it names no file and no folder.
_ONLY_WILDCARDS: Final[re.Pattern[str]] = re.compile(r"[*?]+")
_SSH: Final = "ssh"
#: Signs with which the shell here or on the other host works a word out or splits it.
_WORKED_OUT: Final[re.Pattern[str]] = re.compile(r"[$`\\{]")
_SHELL_SIGNS: Final[re.Pattern[str]] = re.compile(r"[;&|<>()]+")
_EXPANSION_CHARS: Final[str] = "$`"
#: Verbs that never glob an operand themselves: a wildcard the shell left quoted
#: reaches them as text (a jq program, a message), so it names no file. Every
#: other verb (git, tar, unzip, rsync, find, interpreters) may expand it.
_ANSI_C_OPEN: Final[str] = "$'"
_PATHSPEC_FROM_FILE: Final[str] = "--pathspec-from-file"
_NON_GLOBBING_VERBS: Final[frozenset[str]] = frozenset({"gh", "jq", "echo", "printf", "curl"})

#: A command that builds a path from a substitution the scan reads as separate
#: words. Such a path is judged by its file name as well.
_SUBSTITUTION_RE: Final[re.Pattern[str]] = re.compile(r"\$\(|`")

#: Shell syntax whose scope a plain cut at the separators would get wrong.
_NOT_SEQUENTIAL_RE: Final[re.Pattern[str]] = re.compile(r"[(){}`]|<<")
#: A part that sets a variable (`F=value`, `export F=value`).
_ASSIGNMENT_RE: Final[re.Pattern[str]] = re.compile(r"^(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*=")
_EXPORT_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^export\s+")
#: A part that is nothing but a directory change.
_CD_COMMAND_RE: Final[re.Pattern[str]] = re.compile(
    r"^(cd|pushd|popd)(?:\s+(?:-[LP]\s+)?(?:--\s+)?(\"[^\"]*\"|'[^']*'|\S+))?\s*$"
)

#: A redirection on a `cd` (`2>/dev/null`, `>/dev/null 2>&1`, `&> log`): it does
#: not stop the `cd` changing the directory.
_CD_REDIRECT_RE: Final[re.Pattern[str]] = re.compile(r"\s+[0-9]*(?:&>>?|>>?|<)&?\s*[^\s;&|<>]+")

_CD_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:cd|pushd|popd)\b")
_CD_ARGUMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:cd|pushd)\s+(?:-[LP]\s+)?(?:--\s+)?(\"[^\"]*\"|'[^']*'|[^\s;&|()]+)"
)
#: A `cd` argument the handler cannot follow to a directory.
_UNFOLLOWABLE_CD: Final[re.Pattern[str]] = re.compile(r"[$`*?~]|^-$")
#: An awk operand holding one of these is built by the shell (`$PWD/x`, `~+/x`),
#: so it cannot be resolved as a path and is judged by its text.
_UNRESOLVED_OPERAND_CHARS: Final[str] = "$`~"
#: A file name standing for "any file written in this directory": a glob whose
#: last component is wildcard-only matches it exactly when it matches every name.
_DESTINATION_PROBE: Final[str] = "awk-computed-destination"

#: Characters that make a name part of a longer one (`.env` inside `.envrc`).
_NAME_CHARACTER: Final[str] = r"[\w.-]"

#: Why a call could not be judged by name (Plan 00478): no protected text in any of them.
_CAUSE_BRACES: Final[str] = (
    "a command with too many brace spellings to list, and a protected-path glob with no "
    "literal part to look for in it"
)
_CAUSE_UNREADABLE: Final[str] = (
    "command text the shell parser could not read, and a protected-path glob with no "
    "literal part to look for in it"
)
_CAUSE_TOO_DEEP: Final[str] = (
    "shell code nested too deep or too large to read, and a protected-path glob with no "
    "literal part to look for in it"
)
_CAUSE_AWK: Final[str] = (
    "an awk program writing to a destination it computes, which the text does not "
    "literally tie to a protected path"
)
_CAUSE_HIDDEN_TAIL: Final[str] = (
    "a make or go working directory given by a substitution, which hides the words after "
    "it, and a protected-path glob with no literal part to look for in them"
)
_REPHRASE: Final[str] = (
    "Write the command out plainly (no unclosed quotes, long brace groups or computed "
    "destinations) so the guard can read it, or name the protected path literally"
)

#: Added to a refusal of a command that reaches a listed path without spelling it.
_NOT_WRITTEN_OUT: Final[str] = (
    "\n\nThe command does not write this path out. It is refused because a word of it (a "
    "directory such as `.`, a wildcard, a variable or a substitution) may reach the path. "
    "Name the exact files instead, or run the parts one by one to see which one it is."
)

_RULE: Final[Rule] = Rule(
    rule_id=RuleID.WRITE_PROTECTED_PATH,
    blocked="a write, move onto, deletion or truncation of a path the project keeps read-only",
    why="The file is maintained outside the agent (infrastructure-as-code or a human); an agent's change is overwritten or breaks that process",
    fix="Do not change it; ask the human for any change to the file",
    verbose=(
        "WHY BLOCKED:\n"
        "This project lists the path below as maintained OUTSIDE the agent: an\n"
        "infrastructure-as-code (IaC) run places it, or a human edits it. Agents may\n"
        "read it and must never create, change, overwrite, move onto, link over,\n"
        "truncate or delete it, by any tool or any shell command.\n\n"
        "DO INSTEAD:\n"
        "  Leave the file alone and ask the human for the change you need.\n"
        "  Read it with a command known to only read (cat, grep, head, tail, ls, diff,\n"
        "  stat, sort, awk, git diff); any other command that names it is refused\n"
        "  because what it does to the file is unknown. Pipe it instead: cat P | tool."
    ),
)


def _copy_destination(operands: Sequence[str], file_operands: Sequence[str]) -> str | None:
    """Where a `cp` / `mv` puts its sources: the `-t` / `--target-directory` value,
    else the last operand."""
    for position, operand in enumerate(operands):
        if operand.startswith("--target-directory="):
            return operand.partition("=")[2]
        is_target_flag = operand == "--target-directory" or (
            operand.startswith("-") and not operand.startswith("--") and operand.endswith("t")
        )
        if is_target_flag and position + 1 < len(operands):
            return operands[position + 1]
    words = [operand for operand in file_operands if not operand.startswith("-")]
    return words[-1] if words else None


def _xargs_own_input(operands: Sequence[str]) -> list[str]:
    """The names given to ``xargs`` itself: a here-string, an input redirect, ``-a`` / ``--arg-file``."""
    found: list[str] = []
    for position, operand in enumerate(operands):
        following = operands[position + 1 : position + 2]
        if operand.startswith("--arg-file="):
            found.append(operand.partition("=")[2])
        elif operand in _XARGS_INPUT_OPERATORS:
            found.extend(following)
    return found


def _first_word(operands: Sequence[str]) -> str:
    """The first operand that is not an option, or ''."""
    return next((operand for operand in operands if not operand.startswith("-")), "")


def _gofmt_only_reads(operands: Sequence[str]) -> bool:
    """`gofmt` lists or prints unless ``-w`` is given; a word only the shell knows may be it."""
    return not any(
        _EXPANDED_WORD.match(operand)
        or (
            operand.startswith("-")
            and operand.lstrip("-").partition("=")[0] not in _GOFMT_READ_FLAGS
        )
        for operand in operands
    )


def _ruff_only_reads(operands: Sequence[str]) -> bool:
    """`ruff check` without a fix option, or `ruff format --check` / `--diff`."""
    subcommand = _first_word(operands)
    if subcommand == "check":
        return not any(operand in _RUFF_FIX_OPTIONS for operand in operands)
    return subcommand == "format" and any(operand in _RUFF_CHECK_OPTIONS for operand in operands)


def _redirect_targets(command: SimpleCommand) -> list[str]:
    """The files the command's output redirections write (`> f`, `>>f`, `2> f`)."""
    targets: list[str] = []
    words = command.words[1:]
    for position, word in enumerate(words):
        glued = _OUTPUT_REDIRECT_TARGET_RE.match(word)
        if glued is not None:
            if glued.group(1):
                targets.append(unquote(glued.group(1)))
            elif position + 1 < len(words):
                targets.append(unquote(words[position + 1]))
    return targets


def _variable_is_a_file(command: SimpleCommand, reads_only: bool) -> bool:
    """Is a variable used where the command takes a file to change: an operand
    of a command that does not only read, or the target of an output redirection?"""
    if any("$" in target for target in _redirect_targets(command)):
        return True
    return not reads_only and any("$" in operand for operand in command.operands)


def _copies_a_tree(operand: str) -> bool:
    """Is ``operand`` a ``cp`` / ``mv`` flag that copies or moves a directory tree?"""
    if operand in _TREE_COPY_LONG_FLAGS:
        return True
    if operand.startswith("--") or not operand.startswith("-"):
        return False
    return any(letter in operand[1:] for letter in _TREE_COPY_FLAG_LETTERS)


def _segments(path: str) -> list[str]:
    return [part for part in path.split("/") if part]


def _matches_in_full(path: Sequence[str], glob: Sequence[str]) -> bool:
    """Do the components of ``path`` match those of ``glob``? ``**`` spans directories."""
    if not glob:
        return not path
    head, rest = glob[0], glob[1:]
    if head == _RECURSIVE:
        return any(_matches_in_full(path[skip:], rest) for skip in range(len(path) + 1))
    return bool(path) and fnmatch.fnmatchcase(path[0], head) and _matches_in_full(path[1:], rest)


def _ssh_words(operand: str, raw: str) -> list[tuple[str, str]]:
    """The words of a quoted command line given to ``ssh``, each unquoted and as written.

    An operand that is no such line, or that cannot be split for certain, is its own one word.
    """
    whole = [(operand, raw)]
    if (
        _WILDCARDS.search(operand) is None
        or has_unquoted_glob(raw)
        or _WORKED_OUT.search(operand) is not None
    ):
        return whole
    spans = shell_word_spans(operand)
    left = operand
    for start, end in spans:
        left = left[:start] + " " * (end - start) + left[end:]
    if len(spans) < 2 or left.strip():
        return whole
    found: list[tuple[str, str]] = []
    for start, end in spans:
        word = operand[start:end]
        pieces = [word] if "'" in word or '"' in word else _SHELL_SIGNS.split(word)
        found.extend((unquote(piece), piece) for piece in pieces if piece)
    return found


def _is_ancestor(path: Sequence[str], glob: Sequence[str]) -> bool:
    """Could ``path`` be a directory that holds a file ``glob`` names?

    Removing or moving such a directory removes the protected file with it.
    Below a recursive ``**`` no particular directory is singled out, so only
    the directories above it count.
    """
    if not path:
        return bool(glob)
    if not glob or glob[0] == _RECURSIVE:
        return False
    return fnmatch.fnmatchcase(path[0], glob[0]) and _is_ancestor(path[1:], glob[1:])


def _segment_could_match(token: str, listed: str, *, dotted: bool = False) -> bool:
    """Could a path component written as ``token`` be one ``listed`` describes?

    Wildcards follow the shell: a wildcard component never matches a name that
    starts with a dot unless it starts with one itself. With ``dotted`` (a git
    pathspec, which git matches itself) a wildcard matches a leading dot too.
    """
    token_wild = _WILDCARDS.search(token) is not None
    listed_wild = _WILDCARDS.search(listed) is not None
    if not token_wild and not listed_wild:
        return token == listed
    if token_wild and not dotted and listed.startswith(".") and not token.startswith("."):
        return False
    if token_wild and not listed_wild:
        return fnmatch.fnmatchcase(listed, token)
    if listed_wild and not token_wild:
        return fnmatch.fnmatchcase(token, listed)
    # Both are patterns: two names can only be shared when the text before each
    # one's first wildcard agrees.
    token_prefix = _WILDCARDS.split(token, maxsplit=1)[0]
    listed_prefix = _WILDCARDS.split(listed, maxsplit=1)[0]
    shorter, longer = sorted((token_prefix, listed_prefix), key=len)
    if not longer.startswith(shorter):
        return False
    # ... and so must the text after each one's last wildcard.
    token_suffix = _WILDCARDS.split(token)[-1]
    listed_suffix = _WILDCARDS.split(listed)[-1]
    shorter, longer = sorted((token_suffix, listed_suffix), key=len)
    return longer.endswith(shorter)


def _could_match(token: Sequence[str], listed: Sequence[str], *, dotted: bool = False) -> bool:
    """Could a shell wildcard path, as components, expand to a listed path or to a
    directory that holds one? ``token`` may stop early: that is a directory."""
    if not token:
        return True
    if not listed:
        return False
    if listed[0] == _RECURSIVE:
        # A git pathspec's trailing wildcard names files, not a directory to search below;
        # a wildcard with more components after it can stand for any directory depth.
        absorbs = not (dotted and len(token) == 1 and _WILDCARDS.search(token[0]))
        return _could_match(token, listed[1:], dotted=dotted) or (
            absorbs and _could_match(token[1:], listed, dotted=dotted)
        )
    if not _segment_could_match(token[0], listed[0], dotted=dotted):
        return False
    if _could_match(token[1:], listed[1:], dotted=dotted):
        return True
    # Git's own pathspec `*` also crosses `/`: a wildcard with components after it may
    # span several listed directories.
    spans = dotted and len(token) > 1 and "*" in token[0]
    return spans and _could_match(token, listed[1:], dotted=dotted)


#: A git pathspec's magic prefix: ``:(glob,top)`` or the short form ``:/``, ``:!``, ``:^``.
_LONG_MAGIC_RE: Final[re.Pattern[str]] = re.compile(r"^:\(([^)]*)\)")
_SHORT_MAGIC_RE: Final[re.Pattern[str]] = re.compile(r"^:([!^/]*):?")


class _Pathspec(NamedTuple):
    """A git pathspec read apart from its magic."""

    text: str
    from_top: bool
    exclude: bool = False
    icase: bool = False


def _strip_pathspec_magic(operand: str) -> _Pathspec:
    """``operand`` without a git pathspec's magic prefix, and what the magic said.

    ``:(glob).env.*`` and ``:/.env.x`` name ``.env.*`` and ``.env.x``; the latter from
    the top of the repository rather than from the working directory. An exclusion
    (``:!x``, ``:(exclude)x``) selects nothing itself, and ``:(icase)`` ignores case.
    """
    long = _LONG_MAGIC_RE.match(operand)
    if long is not None:
        words = long.group(1).split(",")
        return _Pathspec(
            operand[long.end() :], "top" in words, "exclude" in words, "icase" in words
        )
    short = _SHORT_MAGIC_RE.match(operand)
    if short is not None and operand != ":":
        magic = short.group(1)
        return _Pathspec(operand[short.end() :], "/" in magic, "!" in magic or "^" in magic)
    return _Pathspec(operand, False)


#: ``git`` options whose value is the next word.
_GIT_VALUE_OPTIONS: Final[frozenset[str]] = frozenset({"-C", "-c", "--work-tree", "--git-dir"})


#: Per verb, the options whose value only changes the directory the command runs in.
#: Each is confirmed by that tool's documentation to do nothing else: `go -C dir`
#: ("change to dir before running the command"; `--C` and `-C=dir` too), GNU make
#: `-C dir`, `-Cdir`, `--directory=dir` and `--directory dir`.
_WORKING_DIRECTORY_OPTIONS: Final[dict[str, frozenset[str]]] = {
    "go": frozenset({"-C", "--C"}),
    "make": frozenset({"-C", "--directory"}),
}

#: go reads `-C` only as its first argument: anywhere later it is passed on to the
#: program, so the command still runs where it was started.
_FIRST_ARGUMENT_ONLY: Final[frozenset[str]] = frozenset({"go"})


#: make's short options that take a value (`-C dir`, `-f file`, `-I dir`, `-o file`,
#: `-W file`, and `-j`/`-l` whose value is optional, read only when attached).
_MAKE_VALUE_LETTERS: Final[str] = "CfIjloW"
_MAKE_OPTIONAL_VALUE_LETTERS: Final[str] = "jl"


def _make_cluster_value(word: str) -> tuple[str, str] | None:
    """The first value-taking letter of a make short-option cluster, with the rest
    of the word attached to it (the letters before it take no value); ``None`` when
    the cluster has none. An option taking a value consumes the rest of the
    cluster, so the first such letter decides it (`-kC work`, `-sCdir`, `-fCwork`)."""
    for index, letter in enumerate(word[1:], start=1):
        if letter in _MAKE_VALUE_LETTERS:
            return letter, word[index + 1 :]
    return None


def _working_directory(
    verb: str, operands: Sequence[tuple[str, str]], base: str
) -> tuple[str, frozenset[int], bool]:
    """The directory a verb's working-directory options move it to, which
    operand positions hold those options and their values, and whether the words
    after an unfollowable directory may be hidden.

    The last is set when the directory option has no value left or its
    unfollowable value is the last word read: a substitution ends the words a
    command is read from, so what follows it was never seen.

    A value the shell would still expand (a variable, a substitution, a
    wildcard, `~`) cannot be followed, so it is left to be judged as an operand.
    Only an option the tool itself reads counts: go's `-C` must come first, and
    make reads no option after `--`. make takes `=` only in its long form:
    `-C=dir` is the directory `=dir` to make, which the glued branch gives.
    """
    options = _WORKING_DIRECTORY_OPTIONS.get(verb)
    if options is None:
        return base, frozenset(), False
    directory = base
    consumed: set[int] = set()
    hidden = False
    position = 0
    end = min(1, len(operands)) if verb in _FIRST_ARGUMENT_ONLY else len(operands)
    while position < end:
        word, raw = operands[position]
        if word == "--":
            break
        option, equals, value = word.partition("=")
        long_form = verb == "go" or option.startswith("--")
        taken = 1
        if option in options and equals and long_form:
            pass
        elif verb == "make" and not word.startswith("--") and word.startswith("-"):
            cluster = _make_cluster_value(word)
            if cluster is None:
                position += 1
                continue
            letter, attached = cluster
            takes_next = not attached and letter not in _MAKE_OPTIONAL_VALUE_LETTERS
            if takes_next and position + 1 >= len(operands):
                hidden = hidden or letter == "C"
                position += 1
                continue
            if takes_next:
                taken = 2
            if letter != "C":
                position += taken
                continue
            if takes_next:
                value, raw = operands[position + 1]
            else:
                value = attached
        elif word in options and position + 1 < len(operands):
            value, raw = operands[position + 1]
            taken = 2
        else:
            hidden = hidden or word in options
            position += 1
            continue
        if _UNFOLLOWABLE_CD.search(value) or _SUBSTITUTION_RE.search(raw):
            hidden = hidden or position + taken >= len(operands)
            position += taken
            continue
        directory = os.path.normpath(str(Path(directory) / value))
        consumed.update(range(position, position + taken))
        position += taken
    return directory, frozenset(consumed), hidden


def _command_text(hook_input: dict[str, Any]) -> str:
    """The Bash command line of a hook call."""
    return str(hook_input[HookInputField.TOOL_INPUT].get("command", ""))


def _narrows_a_pathspec(command: SimpleCommand) -> bool:
    """Whether a ``git`` command names a positive pathspec besides its subcommand."""
    positives = 0
    previous = ""
    for operand, _raw in command.file_operand_words:
        if not operand.startswith("-") and previous not in _GIT_VALUE_OPTIONS:
            if not _strip_pathspec_magic(operand).exclude:
                positives += 1
        previous = operand
    return positives > 1


def _names_chain(written: Sequence[str], glob: str) -> bool:
    """Do the last components of ``written`` name ``glob``'s file, or a directory above
    it together with the whole chain of directories that leads to it?

    A bare directory name (`.claude`, `ccy`) is not enough: it is the name of
    unrelated directories everywhere.
    """
    parts = [part for part in _segments(glob) if part != _RECURSIVE]
    if not written or not parts:
        return False
    if fnmatch.fnmatchcase(written[-1], parts[-1]):
        return True
    for last in range(1, len(parts) - 1):
        if _is_all_wildcard(parts[last]) or len(written) < last + 1:
            continue
        tail = written[len(written) - last - 1 :]
        if all(fnmatch.fnmatchcase(name, part) for name, part in zip(tail, parts, strict=False)):
            return True
    return False


def _is_all_wildcard(part: str) -> bool:
    return not part.strip("*?")


def _name_pattern(glob: str) -> re.Pattern[str] | None:
    """A pattern finding the literal part of ``glob``'s file name in free text,
    only as a whole name; ``None`` when the name has no literal part."""
    parts = _segments(glob)
    last = parts[-1] if parts else ""
    fragments = [fragment for fragment in _WILDCARDS.split(last) if fragment]
    if not fragments:
        return None
    fragment = max(fragments, key=len)
    start = last.find(fragment)
    before = f"(?<!{_NAME_CHARACTER})" if start == 0 else ""
    after = f"(?!{_NAME_CHARACTER})" if start + len(fragment) == len(last) else ""
    return re.compile(f"{before}{re.escape(fragment)}{after}")


def _directory_pattern(glob: str) -> re.Pattern[str] | None:
    """A pattern finding the longest run of literal directories above ``glob``'s
    wildcard-only last component in free text, as whole names (`protected/`,
    `./protected/x`, `"protected"/x`, `/root/protected/x`); ``None`` when no
    directory above it is literal (`**`, `*/**`): unreadable text is then warned
    about rather than denied, since no listed path is named in it."""
    runs: list[list[str]] = [[]]
    for part in _segments(glob)[:-1]:
        if part == _RECURSIVE or _WILDCARDS.search(part):
            runs.append([])
        else:
            runs[-1].append(part)
    chain = max(runs, key=len)
    if not chain:
        return None
    joined = "[\"']*/[\"']*".join(re.escape(part) for part in chain)
    return re.compile(f"(?<!{_NAME_CHARACTER}){joined}(?!{_NAME_CHARACTER})")


def _split_sequence(command: str) -> list[str] | None:
    """``command`` cut at the separators that run its parts one after another
    (`;`, `&&`, `||`, a newline), outside quotes; ``None`` if a quote never closes."""
    parts: list[str] = []
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        pair = command[index : index + 2]
        if quote:
            if char == "\\" and quote == '"':
                current.append(command[index : index + 2])
                index += 2
                continue
            quote = "" if char == quote else quote
        elif char == "\\":
            current.append(command[index : index + 2])
            index += 2
            continue
        elif char in "'\"":
            quote = char
        elif char in ";\n" or pair in ("&&", "||"):
            parts.append("".join(current))
            current = []
            index += 1 if char in ";\n" else 2
            continue
        current.append(char)
        index += 1
    if quote:
        return None
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _option_problem(options: Mapping[str, Any]) -> str | None:
    """Why the ``paths`` option is unusable, or None."""
    if PATHS_OPTION not in options:
        return None
    value = options[PATHS_OPTION]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return f"{PATHS_OPTION} must be a list of repository-relative path globs"
    for item in value:
        if not item.strip():
            return f"{PATHS_OPTION} must not hold an empty path"
        if item.startswith("/") or ".." in _segments(item):
            return f"{PATHS_OPTION} entries are relative to the repository root: {item!r}"
    return None


class WriteProtectedPathsHandler(PreToolUseHandlerBase):
    """Deny any agent write to a configured path; reading is never denied.

    Opt-in: ships disabled, and without ``paths`` it matches nothing.
    """

    default_enabled = False

    #: Injected by the registry from the handler's options (``self._<key>``).
    _paths: list[str] | None = None

    _TOOLS: ClassVar[frozenset[str]] = frozenset({*_FILE_TOOL_TARGET_KEYS, ToolName.BASH})

    def __init__(self, project_root: Path | None = None) -> None:
        super().__init__(
            handler_id=HandlerID.WRITE_PROTECTED_PATHS,
            priority=Priority.WRITE_PROTECTED_PATHS,
            terminal=True,
            tags=[HandlerTag.SAFETY, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        self._project_root = project_root
        self._last: tuple[str, str | None, str | None] | None = None
        self._unknown_cause: str | None = None

    def get_default_enabled(self) -> bool:
        """Off until a project lists the paths it keeps read-only."""
        return False

    @staticmethod
    def validate_options(options: Mapping[str, Any]) -> dict[str, str]:
        """Refuse a malformed ``paths`` value; the handler then protects nothing."""
        problem = _option_problem(options)
        return {PATHS_OPTION: problem} if problem is not None else {}

    # ------------------------------------------------------------------
    # Where is a path, relative to the project?
    # ------------------------------------------------------------------

    def _root(self) -> Path:
        return self._project_root or ProjectContext.project_root()

    def _roots(self, cwd: str) -> list[str]:
        """The project root and the repository root the call runs in (a worktree
        is a separate checkout of the same project), as written and resolved."""
        found = [str(self._root())]
        enclosing = repository_root(cwd)
        if enclosing is not None:
            found.append(enclosing)
        return list(dict.fromkeys([*found, *(os.path.realpath(root) for root in found)]))

    @staticmethod
    def _relative(path: str, roots: Sequence[str]) -> Iterator[list[str]]:
        """``path`` below each root it sits under, as components."""
        for form in dict.fromkeys((os.path.normpath(path), os.path.realpath(path))):
            for root in roots:
                if form == root or form.startswith(root.rstrip("/") + "/"):
                    yield _segments(form[len(root) :])

    def _globs(self) -> list[str]:
        # `validate_options` withholds a malformed value, so this is a list of strings.
        return [glob for glob in (self._paths or []) if glob.strip()]

    def _protecting(
        self, path: str, roots: Sequence[str], *, directories: bool = True
    ) -> str | None:
        """The glob keeping ``path`` (or, with ``directories``, a file inside it) read-only."""
        globs = self._globs()
        for relative in self._relative(path, roots):
            for glob in globs:
                parts = _segments(glob)
                if _matches_in_full(relative, parts) or (
                    directories and _is_ancestor(relative, parts)
                ):
                    return glob
        return None

    def _protecting_by_name(self, path: str) -> str | None:
        """The glob whose file name, or directory chain, ``path`` ends with."""
        written = _segments(path)
        return next((glob for glob in self._globs() if _names_chain(written, glob)), None)

    def _token_naming(
        self, token: str, roots: Sequence[str], bases: Sequence[str], *, dotted: bool = False
    ) -> str | None:
        """The glob an unresolved destination ``token`` visibly names, else None.

        Where the token writes is unknown, so it is judged by what it SAYS. A
        token built from an expansion (`$DIR/name`) has an unknown directory, so
        only its final component is judged, whole. A plain wildcard is expanded
        the way the shell would from each directory the command may be in: a
        `*` stays inside one component and never matches a leading dot.
        """
        if any(char in token for char in _EXPANSION_CHARS):
            written = _segments(token)
            if not written or any(char in written[-1] for char in _EXPANSION_CHARS):
                return None
            return next((glob for glob in self._globs() if _names_chain(written, glob)), None)
        for base in bases:
            written = _segments(os.path.normpath(str(Path(base) / token)))
            for root in roots:
                for glob in self._globs():
                    if _could_match(written, [*_segments(root), *_segments(glob)], dotted=dotted):
                        return glob
        return None

    def _pathspec_naming(
        self, pathspec: str, roots: Sequence[str], bases: Sequence[str]
    ) -> str | None:
        """The glob a git pathspec's wildcard could select, else None.

        Git matches the pathspec itself: ``*`` matches a leading dot and crosses
        directories, so a pathspec that opens with a wildcard is also read from
        every directory below the top.
        """
        glob = self._token_naming(pathspec, roots, bases, dotted=True)
        written = _segments(pathspec)
        if glob is not None or not written or _WILDCARDS.search(written[0]) is None:
            return glob
        for listed in self._globs():
            parts = _segments(listed)
            if any(
                _could_match(written, parts[start:], dotted=True)
                for start in range(len(parts))
                if parts[start] != _RECURSIVE
            ):
                return listed
        return None

    def _text_naming(
        self, text: str, *, cause: str, computed_destination: bool = False
    ) -> str | None:
        """The glob that command text we could not read visibly names, else None.

        A glob whose last component is wildcard-only (`dir/**`) is named by its
        literal directory chain. A glob with no literal part at all (`**`) has
        nothing to look for in the text, so the text cannot be judged: that is
        recorded as an unknown verdict (``cause``), not a denial.

        ``computed_destination`` is for text that is a WRITING program whose
        destination it computes (an awk `print > $1`): what it names says
        nothing about where it writes, so a wildcard-only glob that the text
        does not literally mention is an unknown verdict as well.
        """
        for glob in self._globs():
            name = _name_pattern(glob)
            directory = _directory_pattern(glob) if name is None else None
            pattern = name or directory
            if pattern is None:
                self._note_unknown(cause)
            elif pattern.search(text):
                return glob
            elif computed_destination and name is None:
                self._note_unknown(cause)
        return None

    def _unread_naming(self, unreadable: str | None) -> str | None:
        """The glob the text the shared scan could not read names, else None."""
        if unreadable is None:
            return None
        return self._text_naming(unreadable, cause=_CAUSE_UNREADABLE)

    def _note_unknown(self, cause: str) -> None:
        """Remember the first reason this call could not be judged by name."""
        if self._unknown_cause is None:
            self._unknown_cause = cause

    @staticmethod
    def _runs(command: str, working: str) -> tuple[list[tuple[str | None, str]], bool]:
        """Where each part of a command runs, and whether that is only a guess.

        Returns ``(text, directory)`` pairs, ``text`` being ``None`` for the whole
        command. Without a ``cd`` that is the whole command in the hook's
        directory. A plain sequence of commands is cut at its separators and
        each part is placed in the directory a literal ``cd`` left it in. Anything
        the cut cannot be trusted with (subshells, groups, substitutions,
        heredocs) is judged whole from every directory the command names, which
        over-claims rather than misses. A ``cd`` it cannot follow (`cd "$D"`,
        `cd -`, `popd`) or a path built by a substitution makes the result
        untrusted, so paths are also judged by file name.
        """
        untrusted = _SUBSTITUTION_RE.search(command) is not None
        if _CD_WORD_RE.search(command) is None:
            return [(None, working)], untrusted
        parts = None if _NOT_SEQUENTIAL_RE.search(command) else _split_sequence(command)
        if parts is None:
            bases = [working]
            for raw in _CD_ARGUMENT_RE.findall(command):
                argument = raw.strip("\"'")
                if _UNFOLLOWABLE_CD.search(argument):
                    untrusted = True
                else:
                    bases.append(os.path.normpath(str(Path(bases[-1]) / argument)))
            unfollowed = len(_CD_WORD_RE.findall(command)) != len(bases) - 1
            return [(None, base) for base in bases], untrusted or unfollowed
        runs: list[tuple[str | None, str]] = []
        directory = working
        # The last assignment of each variable, in order of last use: a bounded
        # carry, so a long run of assignments is not re-read by every later part.
        assignments: dict[str, str] = {}
        for part in parts:
            change = _CD_COMMAND_RE.match(_CD_REDIRECT_RE.sub("", part))
            if change is None:
                untrusted = untrusted or _CD_WORD_RE.search(part) is not None
                # Each part is read alone, so the variables set before it travel with it.
                runs.append(("; ".join([*assignments.values(), part]), directory))
                if _ASSIGNMENT_RE.match(part):
                    assignment = _EXPORT_PREFIX_RE.sub("", part)
                    name = assignment.partition("=")[0]
                    assignments.pop(name, None)
                    assignments[name] = assignment
                    if len(assignments) > MAX_CARRIED_ASSIGNMENTS:
                        # The oldest is dropped, so a later `$NAME` may be unresolved.
                        assignments = dict(list(assignments.items())[1:])
                        untrusted = True
                continue
            argument = (change.group(2) or "").strip("\"'")
            if change.group(1) == "popd" or not argument or _UNFOLLOWABLE_CD.search(argument):
                untrusted = True
            else:
                directory = os.path.normpath(str(Path(directory) / argument))
        return runs, untrusted

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def _verdict(self, hook_input: dict[str, Any]) -> tuple[str | None, str | None]:
        """``(glob, cause)``: the glob this call breaks, or why it could not be judged.

        ``(None, None)`` means the call leaves every listed path alone. A glob wins
        over a cause. ``matches`` and ``handle`` ask about the same call back to
        back, so the last answer is kept and the command is read once.
        """
        key = repr(
            (
                hook_input.get(HookInputField.TOOL_NAME),
                hook_input.get(HookInputField.TOOL_INPUT),
                hook_input.get(HookInputField.CWD),
            )
        )
        if self._last is not None and self._last[0] == key:
            return self._last[1], self._last[2]
        self._unknown_cause = None
        glob = self._judge(hook_input)
        cause = None if glob is not None else self._unknown_cause
        self._last = (key, glob, cause)
        return glob, cause

    def _judge(self, hook_input: dict[str, Any]) -> str | None:
        if not self._globs():
            return None
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        cwd = hook_input.get(HookInputField.CWD)
        working = cwd if isinstance(cwd, str) and cwd else str(self._root())
        roots = self._roots(working)

        key = _FILE_TOOL_TARGET_KEYS.get(str(tool_name))
        if key is not None:
            named = hook_input.get(HookInputField.TOOL_INPUT, {}).get(key)
            if not isinstance(named, str) or not named:
                return None
            return self._protecting(str(Path(working) / named), roots)
        if tool_name != ToolName.BASH:
            return None
        return self._bash_violation({**hook_input, HookInputField.CWD: working}, roots, working)

    def _bash_violation(
        self, hook_input: dict[str, Any], roots: Sequence[str], working: str
    ) -> str | None:
        """The glob a shell command breaks, judged from every directory it may run in."""
        raw = hook_input[HookInputField.TOOL_INPUT].get("command", "")
        command = raw if isinstance(raw, str) else ""
        return self._spelled_violation(command, hook_input, roots, working, 0, set())

    def _spelled_violation(
        self,
        command: str,
        hook_input: dict[str, Any],
        roots: Sequence[str],
        working: str,
        depth: int,
        judged: set[tuple[str, str]],
    ) -> str | None:
        """The glob ``command`` breaks once its brace groups and ``for`` loops are spelled out.

        ``judged`` holds the nested command strings already judged from a
        directory, so a body repeated by each spelling of an outer group is
        read once.
        """
        # A quoted-delimiter body fed to a command that only reads it is data:
        # bash never brace-expands it. A body a shell or interpreter runs stays.
        command = strip_quoted_heredoc_bodies(_DECLARATION_PREFIX_RE.sub(r"\1", command))
        # A message a teamchat verb posts is data too, so a seat can report a refusal (#1109).
        command = strip_quoted_heredoc_bodies(command, text_readers_only=True)
        try:
            variants = list(brace_variants(command))
        except TooManyToEnumerateError:
            # Too many spellings to list: the command is judged by whether it
            # visibly names a listed path.
            return self._text_naming(command, cause=_CAUSE_BRACES)
        for variant in variants:
            glob = self._command_violation(
                unroll_for_loops(variant), hook_input, roots, working, depth, judged
            )
            if glob is not None:
                return glob
        return None

    def _scan_text(
        self,
        text: str,
        base: str,
        hook_input: dict[str, Any],
        roots: Sequence[str],
        untrusted: bool,
    ) -> tuple[str | None, list[str], str | None]:
        """What the shared write scan makes of ``text`` run in ``base``: the glob
        it breaks, the destinations it could not place and the text it could not read."""
        tool_input = hook_input[HookInputField.TOOL_INPUT]
        part = {**hook_input, HookInputField.TOOL_INPUT: {**tool_input, "command": text}}
        scan = scan_bash_write_targets({**part, HookInputField.CWD: base}, include_mutations=True)
        for path in scan.paths:
            glob = self._protecting(path, roots)
            if glob is None and untrusted:
                glob = self._protecting_by_name(path)
            if glob is not None:
                return glob, [], None
        return None, list(scan.unresolved), scan.unreadable

    def _command_violation(
        self,
        command: str,
        hook_input: dict[str, Any],
        roots: Sequence[str],
        working: str,
        depth: int,
        judged: set[tuple[str, str]],
    ) -> str | None:
        """The glob a command, its braces already spelled out, breaks."""
        runs, untrusted = self._runs(command, working)
        bases = list(dict.fromkeys(directory for _, directory in runs))
        unresolved: list[str] = []
        unreadable: str | None = None
        pathspecs: set[str] = set()
        for run, base in runs:
            text = command if run is None else run
            pathspecs.update(
                operand
                for found in simple_commands(text, known_verbs=_KNOWN_VERBS, lift=False)
                if found.verb == _GIT
                for operand, _raw in found.file_operand_words
            )
            glob, tokens, unread = self._scan_text(text, base, hook_input, roots, untrusted)
            if glob is not None:
                return glob
            unresolved.extend(token for token in tokens if token not in unresolved)
            unreadable = unreadable if unreadable is not None else unread
            glob = self._verbs_violation(text, (base, roots, untrusted, hook_input), depth, judged)
            if glob is not None:
                return glob
        # What the scan could not place is unknown, not nothing: it is denied
        # only when it visibly names a listed path.
        # A ``git`` pathspec was judged as one, by ``_git_operand_naming``.
        for token in unresolved:
            if token in pathspecs:
                continue
            glob = self._token_naming(token, roots, bases)
            if glob is not None:
                return glob
        return self._unread_naming(unreadable)

    # ------------------------------------------------------------------
    # Judging the verb each simple command runs (Plan 00499 Phase 1b)
    # ------------------------------------------------------------------

    def _verbs_violation(
        self,
        text: str,
        where: tuple[str, Sequence[str], bool, dict[str, Any]],
        depth: int,
        judged: set[tuple[str, str]],
    ) -> str | None:
        """The glob a simple command of ``text`` breaks, judged by its verb.

        The shared scan names the routes it knows; this reads what the command
        IS. A command that names a listed path and is not known to only read is
        denied, whatever wraps it. Code handed to a shell is read as commands.
        """
        # Two views, refused if EITHER refuses: the text split as written (what was
        # always judged), and the one that reads each closed substitution as a word
        # so the operands after it are seen (#982). The second only ever adds.
        views = [False, True] if _HOLDS_SUBSTITUTION.search(text) else [False]
        for lift in views:
            commands = simple_commands(text, known_verbs=_KNOWN_VERBS, lift=lift)
            for command in commands:
                glob = self._command_verdict(command, commands, where, depth, judged)
                if glob is not None:
                    return glob
            glob = self._read_loop_violation(commands, where)
            if glob is not None:
                return glob
        return None

    def _command_verdict(
        self,
        command: SimpleCommand,
        commands: list[SimpleCommand],
        where: tuple[str, Sequence[str], bool, dict[str, Any]],
        depth: int,
        judged: set[tuple[str, str]],
    ) -> str | None:
        """The glob one simple command breaks; ``commands`` are all of its text's."""
        verb = command.verb
        # A verb the scan judges is re-read from its own text: the scan may not
        # have seen it as written (`time -p rm`, `command rm`, a variable set by `export`).
        if verb in SCAN_JUDGED_VERBS or command.reread:
            glob = self._rescanned(command.text, where)
            if glob is not None:
                return glob
        bodies = nested_command_strings(command)
        for body in bodies:
            glob = self._nested_violation(body, where, depth, judged)
            if glob is not None:
                return glob
        if bodies or verb in SHELL_INTERPRETERS or verb == _EVAL:
            return None
        if verb in SCAN_JUDGED_VERBS:
            return self._tree_copy_violation(command, where)
        if verb == _XARGS:
            return self._xargs_violation(command, commands, where, depth, judged)
        if self._reads_only(command):
            return self._reader_writes_violation(command, where)
        if verb == _FIND:
            acts, glob = self._find_violation(command, where)
            if not acts or glob is not None:
                return glob
        return self._unknown_command_violation(command, where)

    @staticmethod
    def _reads_only(command: SimpleCommand) -> bool:
        """Is the command known to only read the files it is given?"""
        if command.verb == _GIT:
            return git_subcommand(command) in GIT_READ_ONLY_SUBCOMMANDS
        if command.verb == _RUFF:
            return _ruff_only_reads(command.operands)
        if command.verb == _GOFMT:
            return _gofmt_only_reads(command.operands)
        if command.verb == _DOCKER:
            return _first_word(command.operands) == _DOCKER_BUILD
        return command.verb in READ_ONLY_VERBS

    def _wide_naming(self, word: str, roots: Sequence[str], base: str) -> str | None:
        """The glob a word names: the file, a directory above it, or a wildcard
        or brace group that could reach it. Used where nothing is known of what
        the command does with it."""
        candidates = [word, *(word.split(":") if ":" in word else [])]
        if "=" in word:
            candidates.append(word.partition("=")[2])
        for candidate in candidates:
            if not candidate:
                continue
            if _WILDCARDS.search(candidate) or any(char in candidate for char in _EXPANSION_CHARS):
                glob = self._token_naming(candidate, roots, [base])
            else:
                glob = self._protecting(str(Path(base) / candidate), roots)
            if glob is not None:
                return glob
        return None

    def _read_loop_violation(
        self,
        commands: list[SimpleCommand],
        where: tuple[str, Sequence[str], bool, dict[str, Any]],
    ) -> str | None:
        """A ``read`` loop whose body changes what it reads, judged by the input.

        The body's operand is a variable (`rm "$f"`), so the file is named by
        whatever feeds the loop: every word of the text counts.
        """
        base, roots, _untrusted, _hook_input = where
        if not any(command.verb in _READ_LOOP_VERBS for command in commands):
            return None
        mutators = [
            command
            for command in commands
            if command.verb not in _READ_LOOP_VERBS
            and command.verb not in SHELL_INTERPRETERS
            and _variable_is_a_file(command, self._reads_only(command))
        ]
        if not mutators:
            return None
        for command in commands:
            for word in command.operands:
                glob = self._wide_naming(word, roots, base)
                if glob is not None:
                    return glob
        return None

    def _xargs_violation(
        self,
        command: SimpleCommand,
        commands: list[SimpleCommand],
        where: tuple[str, Sequence[str], bool, dict[str, Any]],
        depth: int,
        judged: set[tuple[str, str]],
    ) -> str | None:
        """``xargs`` read as the wrapper it is: the command it runs is judged like any
        other, and when that command does not only read, the names its producer
        prints are its operands."""
        base, roots, _untrusted, _hook_input = where
        operands = command.operands
        position = 0
        replacement = ""
        while position < len(operands):
            operand = operands[position]
            if operand == "--":
                position += 1
                break
            if not operand.startswith("-") or operand == "-":
                break
            if operand == _XARGS_REPLACE_OPTION and position + 1 < len(operands):
                replacement = operands[position + 1]
            elif operand.startswith(_XARGS_REPLACE_OPTION):
                replacement = operand[len(_XARGS_REPLACE_OPTION) :]
            position += 2 if operand in _XARGS_VALUE_OPTIONS else 1
        inner_text = text_from(command.words, 1 + position)
        if not inner_text:
            return None
        glob = self._verbs_violation(inner_text, where, depth, judged)
        if glob is not None:
            return glob
        inner = simple_commands(inner_text, known_verbs=_KNOWN_VERBS)
        if not inner or self._reads_only(inner[0]):
            return None
        args = inner[0].operands
        copies_out = (
            inner[0].verb in _COPY_VERBS
            and bool(replacement)
            and replacement in args
            and args[-1] != replacement
        )
        if copies_out:
            return None
        for word in _xargs_own_input(operands):
            glob = self._wide_naming(word, roots, base)
            if glob is not None:
                return glob
        for other in commands:
            if other.group != command.group or other is command:
                continue
            if other.verb == _FIND and not self._find_could_reach(other.operands):
                continue
            for word in other.operands:
                glob = self._wide_naming(word, roots, base)
                if glob is not None:
                    return glob
        return None

    def _find_violation(
        self, command: SimpleCommand, where: tuple[str, Sequence[str], bool, dict[str, Any]]
    ) -> tuple[bool, str | None]:
        """Whether ``find`` acts (deletes, writes or runs a changing command), and
        the glob it breaks when it does so over a tree holding a listed file that
        its name filters could select."""
        base, roots, _untrusted, _hook_input = where
        operands = command.operands
        acts = any(operand in _FIND_WRITE_FLAGS for operand in operands) or any(
            operand in FIND_EXEC_ACTIONS
            and position + 1 < len(operands)
            and unquote(operands[position + 1]).rsplit("/", 1)[-1] not in READ_ONLY_VERBS
            for position, operand in enumerate(operands)
        )
        if not acts:
            return False, None
        starts: list[str] = []
        for operand in operands:
            if operand.startswith(_FIND_EXPRESSION_START):
                break
            starts.append(operand)
        if not self._find_could_reach(operands):
            return True, None
        for start in starts or ["."]:
            glob = self._wide_naming(start, roots, base)
            if glob is not None:
                return True, glob
        return True, None

    def _find_could_reach(self, operands: Sequence[str]) -> bool:
        """Could this ``find``'s filters select a listed file? No when every file it
        finds is chosen by ``-name`` patterns that cannot match one."""
        names = [
            operands[i + 1]
            for i, operand in enumerate(operands[:-1])
            if operand in _FIND_NAME_FLAGS
        ]
        by_path = any(operand in _FIND_PATH_FLAGS for operand in operands)
        return not names or by_path or self._could_select(names)

    def _could_select(self, patterns: list[str]) -> bool:
        """Could a ``-name`` pattern select the file name a listed path ends in?"""
        for glob in self._globs():
            listed = _segments(glob)[-1:]
            if listed and any(_segment_could_match(pattern, listed[0]) for pattern in patterns):
                return True
        return False

    def _tree_copy_violation(
        self, command: SimpleCommand, where: tuple[str, Sequence[str], bool, dict[str, Any]]
    ) -> str | None:
        """``cp -r`` / ``mv -T`` onto the directory that holds a listed file."""
        base, roots, _untrusted, _hook_input = where
        if command.verb not in _TREE_COPY_VERBS:
            return None
        operands = command.operands
        if not any(_copies_a_tree(operand) for operand in operands):
            return None
        destination = _copy_destination(operands, command.file_operands)
        if destination is None:
            return None
        return self._protecting_parent(str(Path(base) / destination), roots)

    def _reader_writes_violation(
        self, command: SimpleCommand, where: tuple[str, Sequence[str], bool, dict[str, Any]]
    ) -> str | None:
        """A command in the read-only set, used in a way that writes a file."""
        base, roots, untrusted, _hook_input = where
        verb = command.verb
        operands = command.operands
        options = WRITE_OPTIONS.get(verb, frozenset())
        for position, operand in enumerate(operands):
            name, equals, value = operand.partition("=")
            written = ""
            if name in options:
                written = value if equals else "".join(operands[position + 1 : position + 2])
            else:
                written = next(
                    (
                        operand[len(option) :]
                        for option in options
                        if len(option) == 2 and operand.startswith(option) and len(operand) > 2
                    ),
                    "",
                )
            if written:
                glob = self._operand_naming(written, roots, base, untrusted)
                if glob is not None:
                    return glob
        files = [operand for operand in command.file_operands if not operand.startswith("-")]
        if len(files) > MAX_READ_OPERANDS.get(verb, len(files)):
            return self._operand_naming(files[-1], roots, base, untrusted)
        if verb in _AWK_VERBS:
            if any(_AWK_IN_PLACE in operand for operand in operands):
                return next(
                    (
                        glob
                        for operand in files
                        if (glob := self._operand_naming(operand, roots, base, untrusted))
                    ),
                    None,
                )
            programs = [operand for operand in files if _awk_program_writes(operand)]
            if programs:
                # A program writing to a destination it computes (`print >
                # FILENAME`, `> $1`) may write over any file it is given, so a
                # listed path named among the operands denies (Plan 00478
                # review C3). A program writing only to string literals is
                # judged by its text alone: its operands are only read (I-3).
                if any(_awk_destination_computed(program) for program in programs):
                    glob = self._awk_operands_naming(
                        [operand for operand in files if operand not in programs],
                        roots,
                        base,
                        untrusted,
                    )
                    if glob is not None:
                        return glob
                # A relative destination lands in the working directory, so one
                # inside a listed directory is written over (second review M-1).
                glob = self._listed_directory_holding(base, roots)
                if glob is not None:
                    return glob
                for program in programs:
                    glob = self._text_naming(program, cause=_CAUSE_AWK, computed_destination=True)
                    if glob is not None:
                        return glob
        return None

    def _awk_operands_naming(
        self, operands: Sequence[str], roots: Sequence[str], base: str, untrusted: bool
    ) -> str | None:
        """The glob a file operand of an awk program with a computed destination names.

        An operand resolved as a path is judged as one. An operand built from an
        expansion (`$PWD/protected/x`, `~+/protected/x`) cannot be resolved, so
        it is judged by its text, as the whole program was at base: the literal
        part after the expansion naming a listed path or its directory counts
        (second review I-4), and under a glob with no literal part (`**`) it
        could be any file, so it counts too.
        """
        for operand in operands:
            glob = self._operand_naming(operand, roots, base, untrusted)
            if glob is None and any(char in operand for char in _UNRESOLVED_OPERAND_CHARS):
                glob = self._unresolved_operand_naming(operand)
            if glob is not None:
                return glob
        return None

    def _unresolved_operand_naming(self, operand: str) -> str | None:
        """The glob the text of an operand that cannot be resolved could name."""
        for glob in self._globs():
            pattern = _name_pattern(glob) or _directory_pattern(glob)
            if pattern is None or pattern.search(operand):
                return glob
        return None

    def _listed_directory_holding(self, base: str, roots: Sequence[str]) -> str | None:
        """The wildcard-only glob (`protected/**`) that any file in ``base`` matches."""
        probe = str(Path(base) / _DESTINATION_PROBE)
        glob = self._protecting(probe, roots, directories=False)
        return glob if glob is not None and _name_pattern(glob) is None else None

    def _rescanned(
        self, text: str, where: tuple[str, Sequence[str], bool, dict[str, Any]]
    ) -> str | None:
        """The glob the shared scan finds in a command it did not see as written:
        its verb sat behind an absolute path or a wrapper."""
        base, roots, untrusted, hook_input = where
        glob, unresolved, unreadable = self._scan_text(text, base, hook_input, roots, untrusted)
        if glob is not None:
            return glob
        for token in unresolved:
            glob = self._token_naming(token, roots, [base])
            if glob is not None:
                return glob
        return self._unread_naming(unreadable)

    def _nested_violation(
        self,
        body: str,
        where: tuple[str, Sequence[str], bool, dict[str, Any]],
        depth: int,
        judged: set[tuple[str, str]],
    ) -> str | None:
        """The glob code handed to a shell (``bash -c BODY``) breaks."""
        base, roots, _untrusted, hook_input = where
        if (body, base) in judged:
            return None
        judged.add((body, base))
        if depth >= MAX_SHELL_DEPTH:
            return self._deep_violation(body, roots, base)
        return self._spelled_violation(body, hook_input, roots, base, depth + 1, judged)

    def _deep_violation(self, body: str, roots: Sequence[str], base: str) -> str | None:
        """Code nested past the depth bound: no verb is trusted, and any word that
        names a listed path, a directory above it, or could reach it is a denial.

        Linear: the nested code is decoded in one flat pass
        (``iter_normalised_shell_words``); past its own depth or size bound the
        text is judged by whether it visibly names the file.
        """
        try:
            for word in iter_normalised_shell_words(body):
                spellings = [word]
                if "{" in word:
                    spellings = list(dict.fromkeys(shell_word_spellings(word))) or [word]
                for spelled in spellings:
                    glob = self._wide_naming(spelled, roots, base)
                    if glob is not None:
                        return glob
        except (TooManyToEnumerateError, TimeoutError):
            return self._text_naming(body, cause=_CAUSE_TOO_DEEP)
        return None

    def _unknown_command_violation(
        self, command: SimpleCommand, where: tuple[str, Sequence[str], bool, dict[str, Any]]
    ) -> str | None:
        """The glob an unrecognised command names: it may do anything to what it names."""
        base, roots, untrusted, hook_input = where
        read_options = READ_VALUE_OPTIONS
        if command.verb in READ_FILE_OPTION_VERBS:
            read_options = read_options | READ_FILE_OPTIONS
        skip_value = False
        words = command.file_operand_words
        base, moved, hidden = _working_directory(command.verb, words, base)
        if hidden and _SUBSTITUTION_RE.search(_command_text(hook_input)):
            glob = self._text_naming(_command_text(hook_input), cause=_CAUSE_HIDDEN_TAIL)
            if glob is not None:
                return glob
        for index, (operand, raw) in enumerate(words):
            if index in moved:
                continue
            if skip_value:
                skip_value = False
                continue
            option, equals, _value = operand.partition("=")
            if option in read_options:
                skip_value = not equals
                continue
            if command.verb == _GIT and git_subcommand(command) == _GIT_INIT:
                glob = self._git_init_naming(operand, where)
                if glob is not None:
                    return glob
                continue
            if command.verb == _GIT:
                glob = self._git_operand_naming(
                    operand, roots, base, untrusted, narrowed=_narrows_a_pathspec(command)
                )
                if glob is not None:
                    return glob
                continue
            glob = self._operand_naming(
                operand,
                roots,
                base,
                untrusted,
                parent=True,
                # The shell never expands a quoted wildcard, but a verb that globs
                # its own operands does: only a verb known not to may take it literally.
                literal=command.verb in _NON_GLOBBING_VERBS and not has_unquoted_glob(raw),
                quoted=not has_unquoted_glob(raw),
                # An escape that could not be decoded was read as any text at all.
                dotted=_ANSI_C_OPEN in raw,
            )
            if glob is not None and command.verb == _SSH:
                line = _ssh_words(operand, raw)
                if line != [(operand, raw)]:
                    glob = self._ssh_line_naming(line, roots, base, untrusted)
            if glob is not None:
                return glob
        # A verb the scan knows, run by a command this handler does not: the
        # directories it would remove count as well.
        # (`git rm` is not that verb: its operands are pathspecs, judged above.)
        for position, word in enumerate(command.words[1:], start=1):
            if command.verb != _GIT and unquote(word) in SCAN_JUDGED_VERBS:
                return self._rescanned(text_from(command.words, position), where)
        return None

    def _ssh_line_naming(
        self,
        line: Sequence[tuple[str, str]],
        roots: Sequence[str],
        base: str,
        untrusted: bool,
    ) -> str | None:
        """The glob a word of a line given to ``ssh`` names, asked only of a line that as one
        word names one: so no word is judged more strictly than the line (GitHub #736)."""
        for word, written in line:
            glob = self._operand_naming(
                word,
                roots,
                base,
                untrusted,
                parent=True,
                literal=not has_unquoted_glob(written),
            )
            if glob is not None:
                return glob
        return None

    def _git_init_naming(
        self, operand: str, where: tuple[str, Sequence[str], bool, dict[str, Any]]
    ) -> str | None:
        """The glob a word of ``git init`` names: it creates the directory it is given and
        ``.git`` in it, and leaves every file already there alone."""
        base, roots, untrusted, _hook_input = where
        if any(char in operand for char in _EXPANSION_CHARS) or _WILDCARDS.search(operand):
            return self._operand_naming(operand, roots, base, untrusted, parent=True, dotted=True)
        path = str(Path(base) / operand.rpartition("=")[2])
        return self._protecting(path, roots, directories=False) or self._protecting(
            str(Path(path) / _GIT_DIRECTORY), roots
        )

    def _git_operand_naming(
        self,
        operand: str,
        roots: Sequence[str],
        base: str,
        untrusted: bool,
        narrowed: bool = False,
    ) -> str | None:
        """The glob a ``git`` operand names, read as git reads a pathspec.

        With ``narrowed`` a positive pathspec is present, so an exclusion only
        narrows it and names nothing itself.

        Git expands a pathspec itself, so a quoted wildcard still selects files
        and one ``*`` matches a leading dot. A magic prefix (``:(glob)``, ``:/``) is
        dropped. A list of pathspecs read from a file cannot be read here, so it
        is taken to name a listed path.
        """
        if operand.startswith(_PATHSPEC_FROM_FILE):
            return next(iter(self._globs()), None)
        spec = _strip_pathspec_magic(operand)
        if spec.exclude and narrowed:
            return None
        # An exclusion, or nothing at all, leaves the rest of the tree selected.
        pathspec = spec.text if spec.text and not spec.exclude else "."
        if not spec.icase:
            return self._pathspec_from(pathspec, spec.from_top, roots, base, untrusted)
        return self._folded(
            lambda: self._pathspec_from(
                pathspec.lower(), spec.from_top, [r.lower() for r in roots], base.lower(), untrusted
            )
        )

    def _folded(self, judge: Callable[[], str | None]) -> str | None:
        """Run ``judge`` with every listed glob lower-cased; the glob returned is the listed one."""
        listed = self._paths
        lowered = [glob.lower() for glob in self._globs()]
        self._paths = lowered
        try:
            glob = judge()
        finally:
            self._paths = listed
        return None if glob is None else self._globs()[lowered.index(glob)]

    def _pathspec_from(
        self, pathspec: str, from_top: bool, roots: Sequence[str], base: str, untrusted: bool
    ) -> str | None:
        """The glob a pathspec, read from the top or from ``base``, names."""
        for where in roots if from_top else [base]:
            if pathspec == ".":
                # The whole tree below ``where``: it holds every listed file under it.
                glob = self._protecting(where, roots)
                if glob is not None:
                    return glob
                continue
            glob = (
                self._pathspec_naming(pathspec, roots, [where])
                if _WILDCARDS.search(pathspec)
                else None
            )
            if glob is None:
                glob = self._operand_naming(
                    pathspec, roots, where, untrusted, parent=True, dotted=True
                )
            if glob is not None:
                return glob
        return None

    def _operand_naming(
        self,
        operand: str,
        roots: Sequence[str],
        base: str,
        untrusted: bool,
        *,
        parent: bool = False,
        literal: bool = False,
        quoted: bool = False,
        dotted: bool = False,
    ) -> str | None:
        """The glob an operand of an unrecognised command names: the file itself, a
        wildcard that could expand to it, ``--option=VALUE`` or ``HOST:PATH`` naming
        it, and with ``parent`` the directory that holds it (a destination).

        With ``literal`` the operand's wildcard characters were quoted, so they
        stand for themselves and the operand is judged as the path it spells. With
        ``dotted`` a wildcard also stands for a name that starts with a dot. With
        ``quoted`` the shell expands nothing in the operand, so a part behind its ``=``
        or ``:`` that is wildcards alone is a value (``'ext-dom:*'``, any version)."""
        candidates = [operand]
        if "=" in operand:
            candidates.append(operand.partition("=")[2])
        if ":" in operand:
            candidates.extend(operand.split(":"))
        for candidate in candidates:
            if not candidate:
                continue
            if quoted and candidate != operand and _ONLY_WILDCARDS.fullmatch(candidate):
                continue
            wild = not literal and _WILDCARDS.search(candidate) is not None
            if wild or any(char in candidate for char in _EXPANSION_CHARS):
                glob = self._token_naming(candidate, roots, [base], dotted=dotted)
            else:
                path = str(Path(base) / candidate)
                glob = self._protecting(path, roots, directories=False)
                if glob is None and parent:
                    glob = self._protecting_parent(path, roots)
                if glob is None and untrusted:
                    glob = self._protecting_by_name(candidate)
            if glob is not None:
                return glob
        return None

    def _protecting_parent(self, path: str, roots: Sequence[str]) -> str | None:
        """The glob whose file sits directly in ``path``, when its directory is spelled out."""
        globs = [glob for glob in self._globs() if _RECURSIVE not in _segments(glob)[:-1]]
        for relative in self._relative(path, roots):
            for glob in globs:
                parts = _segments(glob)
                if len(parts) > 1 and _matches_in_full(relative, parts[:-1]):
                    return glob
        return None

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True when the call would change a listed path."""
        # A verdict is kept only between `matches` and the `handle` that follows
        # it, so an earlier answer is never reused for a later call.
        self._last = None
        if hook_input.get(HookInputField.TOOL_NAME) not in self._TOOLS:
            return False
        glob, cause = self._verdict(hook_input)
        return glob is not None or cause is not None

    def get_rules(self) -> list[Rule]:
        """The Rule backing this handler's denial."""
        return [_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny, saying the file is maintained outside the agent."""
        glob, cause = self._verdict(hook_input)
        self._last = None
        if glob is None:
            if cause is not None:
                return unknown_verdict_allow("write_protected_paths", cause, _REPHRASE)
            return GatingResult(decision=Decision.ALLOW)
        reason = f"{RuleFormatter().verbose(_RULE)}\n\nPROTECTED PATH: {glob}"
        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH:
            pattern = _name_pattern(glob) or _directory_pattern(glob)
            if pattern is None or pattern.search(_command_text(hook_input)) is None:
                reason += _NOT_WRITTEN_OUT
        return GatingResult.deny(reason)

    # ------------------------------------------------------------------
    # Guidance and acceptance
    # ------------------------------------------------------------------

    def get_claude_md(self) -> str | None:
        """Resident guidance: what is protected and who to ask."""
        return (
            "## write_protected_paths — files maintained outside the agent are read-only\n\n"
            "Paths listed under `handlers.pre_tool_use.write_protected_paths.options.paths` "
            "are maintained by infrastructure-as-code or by a human. You may read them "
            "with a command known to only read (below). "
            "`Write`, `Edit` and `NotebookEdit` on one are denied, and so is a Bash command "
            "that redirects into it, `tee`s, `dd`s or `sed -i`s it, copies, moves, "
            "installs or links (`ln`) onto it, or `touch`es, `truncate`s, `rm`s or `unlink`s it "
            "(or removes or moves a directory holding it, as `rm -rf` and `mv` do). A "
            "wildcard is denied when the shell could expand it to the file.\n\n"
            "**Any other command that names the file is denied too**, unless it is known to "
            "only read (`cat`, `grep`, `head`, `tail`, `ls`, `diff`, `stat`, `sort`, `awk`, "
            "`xxd`, `hexdump`, `column`, `shellcheck`, `git diff`, ...): `perl -i`, `rsync` "
            "or `tar -C` into its directory, `find` with `-delete` or `-exec rm` over a tree "
            "holding it, `xargs`, a `read` loop, `flock ... rm` and the like. A reader used "
            "to write (`git diff --output=P`, `sort -o P`, `less -o P`) is a write. Brace "
            "groups (`{a,b}`), `for` loops, `bash -c '...'`, `eval`, `export F=P; rm $F`, a "
            "path to a command (`/bin/rm`) and wrappers (`time`, `command`, `flock`) are read "
            "through to the command they run. Code nested more than three shells deep is "
            "denied when any word in it names the file, the directory above it, or a "
            "wildcard or brace group that could reach it.\n\n"
            "**A tool that is not a known reader is refused even to read the file.** Pipe it "
            "instead: `cat P | tool`. A path given as the value of an input-file option "
            "(`--env-file P`, `docker compose -f P`, `--vault-password-file P`) is a read.\n\n"
            "**Known gaps**: code inside an interpreter (`python -c`/`open()`, `perl -e`) "
            "and a heredoc fed to one reach the file without being seen. Hostile "
            "respellings are out of scope under the careless-agent threat model "
            '(CLAUDE/ARCHITECTURE.md, "Threat model: the agent is careless, not hostile"): '
            "`X=rm; $X P`, bracket globs such as `[l]ocal`, quoted command strings passed "
            "to `ssh`, `watch`, `tmux` or `env -S`, `git -c alias.x=!...`, hard or "
            "symbolic links to the file, a verb hidden in `$(...)`, and code piped or "
            "here-stringed into a shell. The rule is the same whether or not the guard "
            "sees the route. Quote a heredoc delimiter (`<<'EOF'`) when its body only "
            "mentions the path.\n\n"
            "**When the guard cannot tell, it warns instead of denying.** Where a command "
            "cannot be read (an unclosed quote, a brace group with too many spellings, shell "
            "code nested too deep) and the listed glob has no literal name to look for in "
            "it (`**`, `*`), the call is allowed with an advisory and one `UNKNOWN-VERDICT` "
            "log line. Text that literally names a listed path is still denied. An awk "
            'program writing only to string literals (`print > "/tmp/out"`) is judged by '
            "its program text and only reads its operands; one writing to a computed "
            "destination (`print > FILENAME`, `> $1`) is denied when a file operand names a "
            "listed path (`awk '{print > FILENAME}' protected/x`, also `$PWD/protected/x`), "
            "and any writing awk run inside a listed directory is denied.\n\n"
            "**When it is denied, do not look for another route to the same file.** Ask the "
            "human for the change you need; the file is theirs (or the IaC's) to place."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """A near-miss that must allow, and the deny declared as undrivable."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="write protected paths - echo that only names a file",
                command='echo "ccy.env.local is maintained by IaC"',
                dispatch_as_bash=True,
                description=(
                    "Mentioning a file name in text is not writing it: nothing is "
                    "redirected, copied, moved or deleted."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses echo - safe to execute; touches no file.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="write protected paths - write to a listed path",
                command="Write, or run `echo x > <a listed path>` / `rm <a listed path>`",
                description=(
                    "Denied with the message that the file is maintained outside the "
                    "agent (IaC or a human) and the human is the one to ask."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"IaC", r"human", r"PROTECTED PATH"],
                safety_notes=(
                    "A probe that fires only if the handler is loaded would WRITE the "
                    "real protected file when it is not. Never probe it live."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                harness_cannot_produce=(
                    "The protected paths are the project's own configuration, and a probe "
                    "against one would create or destroy the real file if the handler were "
                    "not loaded. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_write_protected_paths.py over "
                    "temporary files."
                ),
            ),
        ]
