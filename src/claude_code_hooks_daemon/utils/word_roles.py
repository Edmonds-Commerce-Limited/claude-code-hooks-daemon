"""The role of every word of a Bash command (Plan 00651, GitHub #478 and #486).

Guards that judge the TEXT of a command read words inside a quoted message as
if they ran: a `printf '...' | teamchat reply ...` body, a `git commit -m`
message, a grep pattern. :func:`classify_command` gives each word one role:

* EXECUTED: text a shell or interpreter runs (a `-c` body, a command path);
* FILE_OPERAND: a path the command opens, writes or changes into;
* MESSAGE: literal text that is only printed, posted or searched for;
* NON_PATH: a command name, subcommand, option word or wrapper operand;
* UNKNOWN: everything else, and the default.

A guard may relax only MESSAGE and NON_PATH words; every other word is judged
exactly as before. Any input the reader cannot place (an unbalanced quote, a
substitution, a heredoc, a group, a comment, nesting past :data:`MAX_NESTING`)
makes the command incomplete and every word UNKNOWN, so doubt never relaxes a
guard.

A word is MESSAGE only when ALL of these hold (DESIGN.md section 2):

1. it is one whole quoted literal that the shell expands nothing in;
2. its statement's command, behind only :data:`RECEIVER_WRAPPERS`, is in
   :data:`PRODUCERS` and the word sits in that producer's message position;
3. every `|` stage after the statement is in :data:`RECEIVERS`, and the
   statement redirects nothing to a file;
4. the whole command runs no script it wrote and holds no
   :data:`EXECUTORS` statement.

Built only from the existing readers: the segment splitter and the
written-script check of :mod:`command_position`, the word reader and wrapper
peeler of :mod:`shell_segmentation`, the grep grammar, and the teamchat sink
grammar of :mod:`message_sink`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import Final

from claude_code_hooks_daemon.utils.command_position import (
    SHELL_NAMES,
    is_plain_data_word,
    is_shell_command_option,
    runs_written_script,
    segment_spans,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import CHECK_STRIDE, check_evaluation_deadline
from claude_code_hooks_daemon.utils.grep_option_grammar import grammar_for, parse_arguments
from claude_code_hooks_daemon.utils.message_sink import (
    MESSAGE_SINK_FLAGS,
    MESSAGE_SINK_VERBS,
    RECEIVER_WRAPPERS,
    is_message_sink_stage,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    is_inert_pipeline_stage,
    peel_command_wrappers,
    resolve_shell_word,
    shell_word_spans,
)

logger = logging.getLogger(__name__)


class WordRole(StrEnum):
    """What the shell and the command do with one word."""

    EXECUTED = "executed"
    FILE_OPERAND = "file"
    MESSAGE = "message"
    NON_PATH = "non_path"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RoledWord:
    """One word, its offsets in the ORIGINAL command, and its role."""

    start: int
    end: int
    raw: str
    value: str | None
    role: WordRole
    why: str


@dataclass(frozen=True)
class CommandRoles:
    """Every word of ``command``; ``complete`` False means every word is UNKNOWN."""

    command: str
    words: tuple[RoledWord, ...]
    complete: bool


#: Why a MESSAGE word is one. A guard may relax some kinds and not others
#: (Plan 00651 Decision 1 keeps printed text a mention for secret_file_guard).
WHY_TEAMCHAT_STDIN: Final[str] = "teamchat stdin"
WHY_PRINTED: Final[str] = "printed text"
WHY_GIT_MESSAGE: Final[str] = "git message"
WHY_GH_BODY: Final[str] = "gh body"
WHY_GH_TITLE: Final[str] = "gh title or notes"
WHY_SEARCH_PATTERN: Final[str] = "search pattern"

_WHY_COMMAND: Final[str] = "command name"
_WHY_COMMAND_PATH: Final[str] = "command path"
_WHY_WRAPPER: Final[str] = "wrapper word"
_WHY_OPTION: Final[str] = "option word"
_WHY_REDIRECT: Final[str] = "redirect"
_WHY_SUBCOMMAND: Final[str] = "subcommand"
_WHY_OPERAND: Final[str] = "file operand"
_WHY_SHELL_BODY: Final[str] = "shell -c body"
_WHY_TEAMCHAT_OPERAND: Final[str] = "teamchat operand"
_NO_REASON: Final[str] = ""

#: How deep a literal `bash -c '...'` body is read inside another.
MAX_NESTING: Final[int] = 3

#: What separates two statements; anything else (`|&`) leaves the command unread.
_SEPARATORS: Final[frozenset[str]] = frozenset({"|", "&&", "||", ";", "\n", "&"})
_PIPE: Final[str] = "|"
#: Unquoted text that makes a word something this reader does not place:
#: a group, subshell, substitution, brace expansion or heredoc.
_UNPLACEABLE: Final[tuple[str, ...]] = ("(", ")", "{", "}", "`", "<<")
_COMMENT: Final[str] = "#"
_QUOTES: Final[str] = "'\""
_BARE_WORD: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_@%+=:,./-]+")
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
#: An option word that cannot carry a value: `-x`, `--long-name`.
_OPTION_WORD: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z0-9]|--[A-Za-z0-9][A-Za-z0-9-]*")
#: Redirects that open no file: `2>&1`, `>&2`, `>/dev/null`.
_INERT_REDIRECT: Final[re.Pattern[str]] = re.compile(r"[0-9]?>&[0-9]|(?:[0-9]?>>?|&>>?)/dev/null")
#: A redirect operator, with its target attached or in the next word.
_REDIRECT: Final[re.Pattern[str]] = re.compile(r"(?P<op>[0-9]*(?:>>?|<|&>>?|>\|))(?P<target>.*)")
_DEV_NULL: Final[str] = "/dev/null"
_UNREADABLE: Final[str] = "\0"


@dataclass(frozen=True)
class _Word:
    start: int
    end: int
    raw: str
    value: str | None


_Roles = dict[int, tuple[WordRole, str]]
_Grammar = Callable[[list[_Word]], "_Roles | None"]


# --- Producer grammars: which argument positions are message text ---------


def _echo(args: list[_Word]) -> _Roles | None:
    roles: _Roles = {}
    index = 0
    while index < len(args) and re.fullmatch(r"-[neE]+", args[index].value or ""):
        roles[index] = (WordRole.NON_PATH, _WHY_OPTION)
        index += 1
    roles.update(dict.fromkeys(range(index, len(args)), (WordRole.MESSAGE, WHY_PRINTED)))
    return roles


def _printf(args: list[_Word]) -> _Roles | None:
    # `printf -v 'a[$(cmd)]' x` runs code and stores rather than prints; an
    # unreadable first word may be that option.
    if (args and args[0].value is None) or any((arg.value or "").startswith("-v") for arg in args):
        return None
    roles: _Roles = {}
    start = 0
    if args and args[0].value == "--":
        roles[0] = (WordRole.NON_PATH, _WHY_OPTION)
        start = 1
    roles.update(dict.fromkeys(range(start, len(args)), (WordRole.MESSAGE, WHY_PRINTED)))
    return roles


_TEAMCHAT_REF: Final[str] = "--ref"


def _teamchat(args: list[_Word]) -> _Roles | None:
    # Its message arrives on stdin; the words only address it. `--ref` names a
    # repository reference, judged as a file to stay conservative.
    if not args or args[0].value not in MESSAGE_SINK_VERBS:
        return None
    roles: _Roles = {0: (WordRole.NON_PATH, _WHY_SUBCOMMAND)}
    index = 1
    while index < len(args):
        arg = args[index]
        if arg.raw.startswith("-"):
            flag, equals, _value = arg.raw.partition("=")
            if flag not in MESSAGE_SINK_FLAGS:
                return None
            if flag == _TEAMCHAT_REF:
                if equals:
                    roles[index] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
                else:
                    roles[index] = (WordRole.NON_PATH, _WHY_OPTION)
                    if index + 1 < len(args):
                        roles[index + 1] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
                    index += 1
            elif not equals:
                roles[index] = (WordRole.NON_PATH, _WHY_OPTION)
        elif arg.raw[0] in _QUOTES and (arg.value or "").startswith("-"):
            return None
        elif _BARE_WORD.fullmatch(arg.raw):
            roles[index] = (WordRole.NON_PATH, _WHY_TEAMCHAT_OPERAND)
        index += 1
    return roles


_GIT_SAFE_GLOBALS: Final[frozenset[str]] = frozenset({"--no-pager", "-P", "--no-optional-locks"})
_GIT_DIRECTORY: Final[str] = "-C"
_GIT_MESSAGE_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"commit", "tag", "merge"})
_GIT_NOTES: Final[tuple[str, str]] = ("notes", "add")
_GIT_MESSAGE_FLAGS: Final[frozenset[str]] = frozenset({"-m", "--message"})
_GIT_FILE_FLAGS: Final[frozenset[str]] = frozenset({"-F", "--file"})
#: A short cluster ending in `-m`; every letter before it is a flag that takes
#: no value (a value-taking letter would swallow the rest of the cluster).
_GIT_MESSAGE_CLUSTER: Final[re.Pattern[str]] = re.compile(r"-[aqvnef]*m")
#: `s` is left out: `git merge -s` takes a strategy as its value.
_GIT_BOOLEAN_SHORT: Final[re.Pattern[str]] = re.compile(r"-[aqvnef]+")
#: Long flags of commit, tag and merge that take no value.
_GIT_BOOLEAN_LONG: Final[frozenset[str]] = frozenset(
    {
        "--all",
        "--amend",
        "--allow-empty",
        "--annotate",
        "--dry-run",
        "--edit",
        "--ff",
        "--force",
        "--include",
        "--no-commit",
        "--no-edit",
        "--no-ff",
        "--no-post-rewrite",
        "--no-status",
        "--no-verify",
        "--only",
        "--porcelain",
        "--quiet",
        "--short",
        "--sign",
        "--signoff",
        "--status",
        "--verbose",
    }
)
#: Long flags that take no value on `git merge` only: `git commit --squash`
#: takes a commit as its value, so on commit it would swallow a following `-m`.
_GIT_MERGE_BOOLEAN_LONG: Final[frozenset[str]] = frozenset({"--squash"})
_GIT_MERGE: Final[str] = "merge"
_END_OF_OPTIONS: Final[str] = "--"
_STDIN: Final[str] = "-"


def _is_git_boolean_flag(word: str, subcommand: str | None) -> bool:
    """Whether ``word`` is a flag of ``subcommand`` known to take no value."""
    if subcommand == _GIT_MERGE and word in _GIT_MERGE_BOOLEAN_LONG:
        return True
    return word in _GIT_BOOLEAN_LONG or _GIT_BOOLEAN_SHORT.fullmatch(word) is not None


def _git(args: list[_Word]) -> _Roles | None:
    # A global option other than `-C DIR` and the inert three may load a
    # config that runs a command (`-c core.pager=...`), so it voids.
    roles: _Roles = {}
    index = 0
    while index < len(args) and (args[index].value or "-").startswith("-"):
        value = args[index].value
        if value == _GIT_DIRECTORY and index + 1 < len(args):
            roles[index] = (WordRole.NON_PATH, _WHY_OPTION)
            roles[index + 1] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
            index += 2
        elif value in _GIT_SAFE_GLOBALS:
            roles[index] = (WordRole.NON_PATH, _WHY_OPTION)
            index += 1
        else:
            return None
    if index >= len(args):
        return roles
    subcommand = args[index].value
    roles[index] = (WordRole.NON_PATH, _WHY_SUBCOMMAND)
    index += 1
    if (subcommand, args[index].value if index < len(args) else None) == _GIT_NOTES:
        roles[index] = (WordRole.NON_PATH, _WHY_SUBCOMMAND)
        index += 1
    elif subcommand not in _GIT_MESSAGE_SUBCOMMANDS:
        return roles
    while index < len(args):
        value = args[index].value or ""
        if value == _END_OF_OPTIONS:
            break
        if value in _GIT_MESSAGE_FLAGS or _GIT_MESSAGE_CLUSTER.fullmatch(value):
            if index + 1 < len(args):
                roles[index + 1] = (WordRole.MESSAGE, WHY_GIT_MESSAGE)
            index += 2
        elif value in _GIT_FILE_FLAGS:
            if index + 1 < len(args):
                stdin = args[index + 1].value == _STDIN
                roles[index + 1] = (
                    (WordRole.NON_PATH, _WHY_OPTION)
                    if stdin
                    else (WordRole.FILE_OPERAND, _WHY_OPERAND)
                )
            index += 2
        elif value.startswith("--file=") or (value.startswith("-F") and len(value) > 2):
            roles[index] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
            index += 1
        elif value.startswith("-") and not _is_git_boolean_flag(value, subcommand):
            # An option this reader does not know may take the next word as its
            # value (even one that starts with `-`), so no later `-m` is trusted.
            break
        else:
            index += 1
    return roles


#: `gh <group> <action>` that take prose, and the flags whose value is prose
#: or a file holding it.
_GH_PROSE: Final[dict[str, frozenset[str]]] = {
    "issue": frozenset({"create", "comment", "edit", "review", "merge"}),
    "pr": frozenset({"create", "comment", "edit", "review", "merge"}),
    "release": frozenset({"create", "edit"}),
}
_GH_BODY_FLAGS: Final[frozenset[str]] = frozenset({"--body", "-b"})
_GH_PROSE_FLAGS: Final[dict[str, frozenset[str]]] = {
    "issue": frozenset({"--body", "-b", "--title", "-t"}),
    "pr": frozenset({"--body", "-b", "--title", "-t"}),
    "release": frozenset({"--notes", "-n", "--title", "-t"}),
}
#: Flags of the prose commands that take a value which is neither prose nor a file.
_GH_OTHER_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--repo",
        "-R",
        "--label",
        "-l",
        "--assignee",
        "-a",
        "--base",
        "-B",
        "--head",
        "-H",
        "--milestone",
        "-m",
        "--project",
        "-p",
        "--reviewer",
        "-r",
    }
)
#: Flags that take no value.
_GH_BOOLEAN_FLAGS: Final[frozenset[str]] = frozenset(
    {"--web", "-w", "--draft", "-d", "--fill", "--editor", "-e", "--edit-last", "--prerelease"}
)
_GH_FILE_FLAGS: Final[dict[str, frozenset[str]]] = {
    "issue": frozenset({"--body-file", "-F"}),
    "pr": frozenset({"--body-file", "-F"}),
    "release": frozenset({"--notes-file", "-F"}),
}


def _gh(args: list[_Word]) -> _Roles | None:
    if len(args) < 2:
        return {}
    group, action = args[0].value or "", args[1].value
    if action not in _GH_PROSE.get(group, frozenset()):
        return {}
    roles: _Roles = {
        0: (WordRole.NON_PATH, _WHY_SUBCOMMAND),
        1: (WordRole.NON_PATH, _WHY_SUBCOMMAND),
    }
    index = 2
    while index < len(args) - 1:
        value = args[index].value
        if value in _GH_BODY_FLAGS and value in _GH_PROSE_FLAGS[group]:
            roles[index + 1] = (WordRole.MESSAGE, WHY_GH_BODY)
        elif value in _GH_PROSE_FLAGS[group]:
            roles[index + 1] = (WordRole.MESSAGE, WHY_GH_TITLE)
        elif value in _GH_FILE_FLAGS[group]:
            roles[index + 1] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
        elif value in _GH_OTHER_VALUE_FLAGS:
            pass
        elif value == _END_OF_OPTIONS or (
            (value or "").startswith("-")
            and value not in _GH_BOOLEAN_FLAGS
            and (value or "").partition("=")[0] not in _GH_OTHER_VALUE_FLAGS
        ):
            # An option this reader does not know may take the next word as its
            # value, even `-b`, so no later body flag is trusted.
            break
        else:
            index += 1
            continue
        # The word after a value flag is that flag's value, never a flag itself.
        index += 2
    for index, arg in enumerate(args):
        flag, equals, _value = (arg.value or "").partition("=")
        if equals and flag in _GH_FILE_FLAGS[group]:
            roles[index] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
    return roles


_RG_PREPROCESSORS: Final[tuple[str, ...]] = ("--pre", "--pre-glob")
#: A double-quoted variable (`"$1"`, `"$file"`, `"${file}"`): one word, value unknown.
_SINGLE_VARIABLE_WORD: Final[re.Pattern[str]] = re.compile(
    r'"\$(?:[0-9]|[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})"'
)
#: What stands for such a word while the options are read; it is a plain operand.
_VARIABLE_STAND_IN: Final[str] = "VARIABLE_OPERAND"
_GREP_PATTERN_FLAGS: Final[frozenset[str]] = frozenset({"-e", "--regexp"})
_GREP_FILE_FLAGS: Final[frozenset[str]] = frozenset({"-f", "--file"})


def _search(head: str) -> _Grammar:
    def grammar(args: list[_Word]) -> _Roles | None:
        unresolved = [index for index, arg in enumerate(args) if arg.value is None]
        if any(not _SINGLE_VARIABLE_WORD.fullmatch(args[index].raw) for index in unresolved):
            return None
        words = [_VARIABLE_STAND_IN if arg.value is None else arg.value for arg in args]
        if any(word.split("=", 1)[0] in _RG_PREPROCESSORS for word in words):
            return None
        parsed = parse_arguments(grammar_for(head), words)
        if parsed.uncertain:
            return None
        roles: _Roles = {}
        operands = list(parsed.operands)
        if not parsed.pattern_supplied and operands:
            roles[operands.pop(0)] = (WordRole.MESSAGE, WHY_SEARCH_PATTERN)
        for index in operands:
            roles[index] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
        # Only the parser knows which `-e` is an option (not an operand after `--`,
        # not the value of another option), so the value words come from it.
        for option, index in parsed.value_words:
            if option in _GREP_PATTERN_FLAGS:
                roles[index] = (WordRole.MESSAGE, WHY_SEARCH_PATTERN)
            elif option in _GREP_FILE_FLAGS:
                roles[index] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
        # A variable may stand only in a file-operand place after the pattern: one
        # that stood where an option or the pattern goes would change the reading.
        pattern_at = min(
            (index for index, (role, _why) in roles.items() if role is WordRole.MESSAGE),
            default=None,
        )
        if unresolved and (
            pattern_at is None
            or any(
                index < pattern_at or roles.get(index, (None, ""))[0] is not WordRole.FILE_OPERAND
                for index in unresolved
            )
        ):
            return None
        return roles

    return grammar


_AWK_PROGRAM_FILE: Final[str] = "-f"
_AWK_ASSIGN: Final[str] = "-v"


#: What may follow a regex literal's opening slash in awk: the start of a program or
#: of an expression, never an operand (where the slash divides).
_AWK_REGEX_PRECEDERS: Final[str] = "{};~!(&,\n"
#: Names a regex-only program may use; none of them opens a file or runs a command.
_AWK_SAFE_NAMES: Final[frozenset[str]] = frozenset(
    {"print", "BEGIN", "END", "NR", "NF", "FNR", "FS", "OFS", "RS", "ORS", "next", "exit"}
    | {"length", "tolower", "toupper", "substr"}
)
#: What is left of a program once its regex literals are blanked: no quote (a string
#: names a file or command), no `<` `>` `|` (getline, redirect, pipe), no `[` (ARGV),
#: no `@` (include), no `#`, no `/` (a division, or a regex this reader did not place).
_AWK_SAFE_REMAINDER: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_$ \t\n{};,=!~+*%.()&-]*")
_AWK_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _awk_without_regex_literals(program: str) -> str:
    """``program`` with each regex literal ``/.../`` (slashes included) removed."""
    kept: list[str] = []
    index = 0
    previous = "\n"
    while index < len(program):
        char = program[index]
        if char == "/" and previous in _AWK_REGEX_PRECEDERS:
            end = index + 1
            while end < len(program) and program[end] not in "/\n":
                end += 2 if program[end] == "\\" else 1
            if end >= len(program) or program[end] != "/":
                return program
            index = end + 1
            kept.append(" ")
            continue
        kept.append(char)
        if not char.isspace():
            previous = char
        index += 1
    return "".join(kept)


def _is_regex_only_awk_program(program: str | None) -> bool:
    """Whether ``program`` only matches input: regex literals, fields and print.

    An awk program is code: ``system``, ``getline``, a redirect or an ``ARGV``
    assignment open or run what it names, so anything this does not positively
    read as a match-and-print program is left to be judged as written.
    """
    if program is None or not program.strip():
        return False
    remainder = _awk_without_regex_literals(program)
    return bool(
        _AWK_SAFE_REMAINDER.fullmatch(remainder)
        and all(name in _AWK_SAFE_NAMES for name in _AWK_NAME.findall(remainder))
    )


def _awk(args: list[_Word]) -> _Roles | None:
    # The program stays UNKNOWN until Phase 5 (Decision 1); operands are files.
    roles: _Roles = {}
    program_seen = False
    index = 0
    while index < len(args):
        value = args[index].value
        if value == _AWK_PROGRAM_FILE and index + 1 < len(args):
            roles[index + 1] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
            program_seen = True
            index += 2
            continue
        if value == _AWK_ASSIGN:
            index += 2
            continue
        if value is not None and value.startswith("-"):
            index += 1
            continue
        if not program_seen:
            if _is_regex_only_awk_program(value):
                roles[index] = (WordRole.MESSAGE, WHY_SEARCH_PATTERN)
            program_seen = True
        elif value is None or "=" not in value:
            roles[index] = (WordRole.FILE_OPERAND, _WHY_OPERAND)
        index += 1
    return roles


def _reader(args: list[_Word]) -> _Roles | None:
    return {
        index: (WordRole.FILE_OPERAND, _WHY_OPERAND)
        for index, arg in enumerate(args)
        if not (arg.value or "").startswith("-")
    }


#: The producers, the grammar that places their message text, and why that
#: text is only printed, posted or searched for.
PRODUCERS: Final[dict[str, tuple[_Grammar, str]]] = {
    "echo": (_echo, "prints its arguments after -n/-e/-E"),
    "printf": (_printf, "prints its format and arguments; -v voids (it stores and can run)"),
    "teamchat": (_teamchat, "a message verb posts stdin; its words only address the post"),
    "git": (_git, "commit/tag/merge/notes add store -m text; -F FILE is a read"),
    "gh": (_gh, "issue/pr/release prose flags post text; *-file flags read a file"),
    "grep": (_search("grep"), "the pattern is matched, never opened; operands are files"),
    "egrep": (_search("egrep"), "the pattern is matched, never opened; operands are files"),
    "fgrep": (_search("fgrep"), "the pattern is matched, never opened; operands are files"),
    "rg": (_search("rg"), "the pattern is matched; --pre/--pre-glob run a command and void"),
}

#: Commands that open every operand; they produce no message text.
_FILE_GRAMMARS: Final[dict[str, _Grammar]] = {
    **dict.fromkeys(
        (
            "cat",
            "tac",
            "head",
            "tail",
            "less",
            "more",
            "wc",
            "sort",
            "uniq",
            "nl",
            "tee",
            "cd",
            "ls",
            "diff",
            "stat",
            "file",
            "base64",
            "md5sum",
            "sha1sum",
            "sha256sum",
        ),
        _reader,
    ),
    "awk": _awk,
    "gawk": _awk,
    "mawk": _awk,
}

#: The downstream stages a producer's output may reach, and why none of them
#: runs or opens a path named in that text.
RECEIVERS: Final[tuple[tuple[Callable[[str], bool], str], ...]] = (
    (is_message_sink_stage, "a bare teamchat message verb posts its stdin and runs nothing"),
    (is_inert_pipeline_stage, "a data sink (cat, wc, grep, tee, ...) only reads stdin as bytes"),
)

#: Statements that run text they are given; one anywhere voids every MESSAGE.
EXECUTORS: Final[frozenset[str]] = frozenset(
    {"eval", "source", ".", "xargs", "parallel", "watch", "ssh"}
)


# --- Reading the command ----------------------------------------------------


def _unquoted_text(raw: str) -> str:
    """The characters of ``raw`` the shell reads outside any quote or escape."""
    kept: list[str] = []
    index = 0
    while index < len(raw):
        char = raw[index]
        if char == "\\":
            index += 2
        elif raw.startswith("$'", index):
            index = raw.find("'", index + 2) + 1 or len(raw)
        elif char == "'":
            index = raw.find("'", index + 1) + 1 or len(raw)
        elif char == '"':
            index += 1
            while index < len(raw) and raw[index] != '"':
                index += 2 if raw[index] == "\\" else 1
            index += 1
        else:
            kept.append(char)
            index += 1
    return "".join(kept)


def _read_words(segment: str, offset: int) -> list[_Word] | None:
    """The words of one segment, or None when any part of it cannot be placed."""
    spans = shell_word_spans(segment)
    uncovered = list(segment)
    for start, end in spans:
        uncovered[start:end] = [" "] * (end - start)
    if "".join(uncovered).strip(" \t\n"):
        return None
    words: list[_Word] = []
    for position, (start, end) in enumerate(spans):
        if position % CHECK_STRIDE == 0:
            # A guard's evaluation deadline, when one is bound (a no-op otherwise).
            check_evaluation_deadline()
        raw = segment[start:end]
        unquoted = _unquoted_text(raw)
        if raw.startswith(_COMMENT) or any(mark in unquoted for mark in _UNPLACEABLE):
            return None
        words.append(_Word(offset + start, offset + end, raw, resolve_shell_word(raw)))
    return words


def _stage_texts(command: str, spans: list[tuple[int, int]], index: int) -> list[str]:
    """The text of each `|` stage after the statement at ``index``."""
    stages: list[str] = []
    for follower in range(index + 1, len(spans)):
        if command[spans[follower - 1][1] : spans[follower][0]] != _PIPE:
            break
        stages.append(command[spans[follower][0] : spans[follower][1]])
    return stages


def _only_receivers(stages: list[str]) -> bool:
    return all(any(accepts(stage) for accepts, _reason in RECEIVERS) for stage in stages)


def output_reaches_only_receivers(command: str, statement_span: tuple[int, int]) -> bool:
    """Whether the output of the statement at ``statement_span`` reaches only
    :data:`RECEIVERS` (or nothing): the generalised ``_pipeline_may_run_output``.

    Args:
        command: The whole command.
        statement_span: The statement's ``(start, end)`` as
            :func:`command_position.segment_spans` gives it.

    Returns:
        False for a span that is not one of the command's statements.
    """
    spans = segment_spans(command)
    if statement_span not in spans:
        return False
    return _only_receivers(_stage_texts(command, spans, spans.index(statement_span)))


def every_pipe_stage_is_receiver(command: str) -> bool:
    """Whether every stage that follows a `|` anywhere in ``command`` is a :data:`RECEIVERS` stage.

    A stored text (a git message) may be read back by a later pipe and run
    (`git log -1 --format=%B | sh`), so a guard that blanks stored messages
    needs every piped stage to be one that runs and opens nothing it is fed.

    Args:
        command: The whole Bash command.

    Returns:
        False when any piped stage is not a receiver, or the command is unreadable.
    """
    spans = segment_spans(command)
    stages = [
        command[start:end]
        for (_, previous_end), (start, end) in pairwise(spans)
        if command[previous_end:start] == _PIPE
    ]
    return _only_receivers(stages)


@dataclass(frozen=True)
class _Context:
    """What the whole command and the pipeline allow one statement."""

    messages_allowed: bool
    stages: tuple[str, ...]
    depth: int


def _roled(word: _Word, role: WordRole, why: str = _NO_REASON) -> RoledWord:
    return RoledWord(word.start, word.end, word.raw, word.value, role, why)


def _redirect_roles(words: list[_Word], roles: _Roles) -> tuple[list[int], bool]:
    """Role every redirect word; return the other words' indexes and whether a
    file is opened by a redirect (which voids MESSAGE for the statement)."""
    plain: list[int] = []
    opens_file = False
    index = 0
    while index < len(words):
        word = words[index]
        unquoted = _unquoted_text(word.raw)
        if "<" not in unquoted and ">" not in unquoted:
            plain.append(index)
            index += 1
            continue
        found = _REDIRECT.fullmatch(word.raw)
        if _INERT_REDIRECT.fullmatch(word.raw):
            roles[index] = (WordRole.NON_PATH, _WHY_REDIRECT)
        elif found is None:
            opens_file = True
        elif found.group("target"):
            roles[index] = (WordRole.FILE_OPERAND, _WHY_REDIRECT)
            opens_file = True
        else:
            roles[index] = (WordRole.NON_PATH, _WHY_REDIRECT)
            if index + 1 < len(words):
                target = words[index + 1]
                output = ">" in found.group("op")
                if output and target.value == _DEV_NULL:
                    roles[index + 1] = (WordRole.NON_PATH, _WHY_REDIRECT)
                else:
                    roles[index + 1] = (WordRole.FILE_OPERAND, _WHY_REDIRECT)
                    opens_file = True
            index += 1
        index += 1
    return plain, opens_file


def _statement(words: list[_Word], context: _Context) -> list[RoledWord] | None:
    """The roles of one statement's words; None when a nested body is unreadable."""
    roles: _Roles = {}
    plain, opens_file = _redirect_roles(words, roles)
    assigns = False
    while plain and _ASSIGNMENT.match(words[plain[0]].raw):
        assigns = True
        plain = plain[1:]
    names, start = peel_command_wrappers([words[i].value or _UNREADABLE for i in plain])
    nested: list[RoledWord] = []
    if plain and not assigns and set(names) <= RECEIVER_WRAPPERS and start < len(plain):
        for i in plain[:start]:
            roles[i] = (WordRole.NON_PATH, _WHY_WRAPPER)
        message_ok = (
            context.messages_allowed and not opens_file and _only_receivers(list(context.stages))
        )
        found = _command_roles(words, plain[start:], roles, message_ok, context)
        if found is None:
            return None
        nested = found
    out = [
        _roled(word, *roles.get(index, (WordRole.UNKNOWN, _NO_REASON)))
        for index, word in enumerate(words)
    ]
    return out + nested


def _command_roles(
    words: list[_Word], argv: list[int], roles: _Roles, message_ok: bool, context: _Context
) -> list[RoledWord] | None:
    """Fill ``roles`` for the command at ``argv``; return any nested body's words."""
    head = words[argv[0]].value
    if head is None:
        return []
    if "/" in head:
        roles[argv[0]] = (WordRole.EXECUTED, _WHY_COMMAND_PATH)
        return []
    roles[argv[0]] = (WordRole.NON_PATH, _WHY_COMMAND)
    args = [words[i] for i in argv[1:]]
    if head in SHELL_NAMES:
        return _shell_roles(args, argv[1:], roles, message_ok, context)
    producer = PRODUCERS.get(head)
    grammar = producer[0] if producer is not None else _FILE_GRAMMARS.get(head)
    found = grammar(args) if grammar is not None else {}
    if found is None:
        return []
    printed_to_sink = len(context.stages) == 1 and is_message_sink_stage(context.stages[0])
    for offset, (role, why) in found.items():
        word = args[offset]
        if role is WordRole.MESSAGE:
            if not (message_ok and word.raw[0] in _QUOTES and is_plain_data_word(word.raw, True)):
                role, why = WordRole.UNKNOWN, _NO_REASON
            elif why == WHY_PRINTED and printed_to_sink:
                why = WHY_TEAMCHAT_STDIN
        roles[argv[1 + offset]] = (role, why)
    for offset, word in enumerate(args):
        if offset not in found and _OPTION_WORD.fullmatch(word.raw):
            roles[argv[1 + offset]] = (WordRole.NON_PATH, _WHY_OPTION)
    return []


def _shell_roles(
    args: list[_Word], indexes: list[int], roles: _Roles, message_ok: bool, context: _Context
) -> list[RoledWord] | None:
    """A shell's `-c` body is EXECUTED; a single-quoted literal body is read
    again one level down, its MESSAGE words kept only if ``message_ok``."""
    for offset, arg in enumerate(args[:-1]):
        value = arg.value
        if value is None or not value.startswith("-"):
            break
        if not is_shell_command_option(value):
            continue
        body = args[offset + 1]
        roles[indexes[offset + 1]] = (WordRole.EXECUTED, _WHY_SHELL_BODY)
        raw = body.raw
        if not (len(raw) >= 2 and raw[0] == raw[-1] == "'" and "'" not in raw[1:-1]):
            return []
        inner = _classify(raw[1:-1], context.depth + 1)
        if not inner.complete:
            return None
        shift = body.start + 1
        return [
            RoledWord(
                word.start + shift,
                word.end + shift,
                word.raw,
                word.value,
                word.role if message_ok or word.role is not WordRole.MESSAGE else WordRole.UNKNOWN,
                word.why if message_ok or word.role is not WordRole.MESSAGE else _NO_REASON,
            )
            for word in inner.words
        ]
    return []


def _incomplete(command: str) -> CommandRoles:
    """Every word UNKNOWN: whatever the word reader can still see, unjudged."""
    words = tuple(
        RoledWord(start, end, command[start:end], None, WordRole.UNKNOWN, _NO_REASON)
        for start, end in shell_word_spans(command)
    )
    return CommandRoles(command=command, words=words, complete=False)


def _classify(command: str, depth: int) -> CommandRoles:
    if depth > MAX_NESTING:
        return _incomplete(command)
    spans = segment_spans(command)
    statements: list[list[_Word]] = []
    for index, (start, end) in enumerate(spans):
        if index and command[spans[index - 1][1] : start] not in _SEPARATORS:
            return _incomplete(command)
        words = _read_words(command[start:end], start)
        # A blank statement may only END the command (`a;`, `a &`): one
        # in the middle is `|&` or a leading operator this reader cannot place.
        if words is None or (not words and index < len(spans) - 1):
            return _incomplete(command)
        statements.append(words)
    heads = {word.value for words in statements for word in words[:1] if word.value is not None}
    allowed = not runs_written_script(command) and not heads & EXECUTORS
    roled: list[RoledWord] = []
    for index, words in enumerate(statements):
        if not words:
            continue
        stages = tuple(_stage_texts(command, spans, index))
        found = _statement(words, _Context(allowed, stages, depth))
        if found is None:
            return _incomplete(command)
        roled.extend(found)
    return CommandRoles(command=command, words=tuple(roled), complete=True)


def classify_command(command: str, *, depth: int = 0) -> CommandRoles:
    """The role of every word of ``command``. Never raises.

    Args:
        command: The whole Bash command.
        depth: How many literal `-c` bodies this one sits inside; past
            :data:`MAX_NESTING` the command is incomplete.

    Returns:
        The words in reading order (a nested body's words follow its shell
        statement). ``complete`` False means every word is UNKNOWN.
    """
    try:
        return _classify(command, depth)
    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason="word_roles could not read the command; every word is judged as written",
        )
        return CommandRoles(command=command, words=(), complete=False)


def message_spans(command: str) -> tuple[tuple[int, int], ...]:
    """The ``(start, end)`` of every MESSAGE word, in order."""
    return tuple(
        sorted(
            (word.start, word.end)
            for word in classify_command(command).words
            if word.role is WordRole.MESSAGE
        )
    )


def without_message_text(
    command: str,
    placeholder: str = "MESSAGE_TEXT",
    *,
    reasons: frozenset[str] | None = None,
) -> str:
    """``command`` with each MESSAGE word (quotes included) replaced by ``placeholder``.

    Unchanged when the command is incomplete, since it then has no MESSAGE word.

    Args:
        command: The whole Bash command.
        placeholder: The text put in place of each blanked word.
        reasons: When given, only MESSAGE words whose ``why`` is in it are blanked
            (a guard that still counts printed text as a mention passes the
            teamchat, git and gh reasons only).
    """
    spans = sorted(
        (word.start, word.end)
        for word in classify_command(command).words
        if word.role is WordRole.MESSAGE and (reasons is None or word.why in reasons)
    )
    for start, end in reversed(spans):
        command = command[:start] + placeholder + command[end:]
    return command


def non_path_words(command: str) -> frozenset[str]:
    """The resolved values of the NON_PATH words of ``command``."""
    return frozenset(
        word.value
        for word in classify_command(command).words
        if word.role is WordRole.NON_PATH and word.value is not None
    )
