"""PipeBlockerHandler - three-tier decision for commands piped to tail/head.

Three-tier logic:
  1. Matches whitelist?  → ALLOW (grep, awk, jq, ls, git tag, etc.)
  2. Matches blacklist?  → DENY: "expensive command, use temp file"
  3. Unknown?           → ALLOW with an advisory (Plan 00478, "warn dont block"):
     the producer is on neither list, so the guard cannot tell whether it is
     expensive; the advisory names the capture helper and ``extra_whitelist``
     and one ``UNKNOWN-VERDICT`` log line is written.

Uses Strategy Pattern: all language-specific blacklist patterns are delegated to
PipeBlockerStrategy implementations registered in PipeBlockerStrategyRegistry.
The handler itself has ZERO language awareness.
"""

import logging
import os
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import (
    Decision,
    GatingResult,
    get_data_layer,
)
from claude_code_hooks_daemon.core.apply_once import ApplyOnce, LazyLanguageFilterMixin
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.strategies.pipe_blocker.common import UNIVERSAL_WHITELIST_PATTERNS
from claude_code_hooks_daemon.strategies.pipe_blocker.registry import PipeBlockerStrategyRegistry
from claude_code_hooks_daemon.utils.cli_command import (
    ECHD_CAPTURE_NAME,
    echd_capture_path,
    echd_capture_path_for_docs,
)
from claude_code_hooks_daemon.utils.command_evasion import (
    SHELL_RESERVED_COMMAND_PREFIXES,
    strip_reserved_word_prefix,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_LIFECYCLE_GUIDANCE
from claude_code_hooks_daemon.utils.shell_segmentation import (
    END_OF_OPTIONS,
    FLAG_PREFIX,
    LONE_DASH,
    blank_leading_cd_operand,
    command_word,
    iter_shell_words,
    peel_command_wrappers,
    resolve_shell_word,
    split_unquoted,
    split_unquoted_spans,
    strip_inert_spans,
    strip_message_bodies,
    strip_unrun_heredoc_bodies,
)
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

logger = logging.getLogger(__name__)

# Config key hints shown in unknown-command message
_CONFIG_HINT_EXTRA_WHITELIST = "extra_whitelist"
_CONFIG_YAML_KEY = "pipe_blocker"

# Compiled-pattern cache for the project-configured extra_whitelist /
# extra_blacklist entries. The same handful of patterns are matched on every
# piped command, so compiling once is worth it. An uncompilable pattern is
# cached as None -- a client typo must not be re-attempted per event, and must
# not take the handler down: a pattern that cannot compile matches nothing, so
# the command simply falls through to the normal verdict.
_COMPILED_EXTRA_CACHE: dict[str, "re.Pattern[str] | None"] = {}


def _compiled_extra_pattern(pattern: str) -> "re.Pattern[str] | None":
    """Compile a configured extra_* pattern case-insensitively, caching by source."""
    if pattern in _COMPILED_EXTRA_CACHE:
        return _COMPILED_EXTRA_CACHE[pattern]
    try:
        compiled: re.Pattern[str] | None = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unparseable configured pattern is ignored and never matches; the built-in rules still apply, and the error names the option to fix",
            level=logging.ERROR,
        )
        compiled = None
    _COMPILED_EXTRA_CACHE[pattern] = compiled
    return compiled


def _matches_any_configured(patterns: list[str], source_segment: str) -> bool:
    """True when any configured RAW pattern matches the segment."""
    for pattern in patterns:
        compiled = _compiled_extra_pattern(pattern)
        if compiled is not None and compiled.search(source_segment):
            return True
    return False


# Default preview line count suggested in the echd-capture recommendation.
_ECHD_CAPTURE_DEFAULT_LINES = 20
# Name of the deployed capture helper (Plan 00164 Phase 6). Its location is
# owned by utils.cli_command (echd_capture_path), beside the CLI wrapper.
_ECHD_CAPTURE_NAME = ECHD_CAPTURE_NAME

# Sanity-check thresholds before templating a remediation block (Plan 00209
# §1 / Task 1.2). Field report: a heredoc journal entry whose PROSE described
# an earlier pipe block tripped detection (correct — the literal characters
# of a pipe-to-pager were present). The defect was what happened NEXT: the
# matched "command" was run through the extra_whitelist/echd-capture
# templates, which extracted "the" (the first word of a SENTENCE) as a binary
# name and offered `extra_whitelist: - "^the\\b"` plus a full remediation
# block — a correct safety decision presented as broken, and several hundred
# lines of the agent's own prose echoed back into a denial reason. Detection
# itself is NOT changed (Non-Goals) — only whether the verbose template is
# safe to build from what was matched.
#
# Prose is identified by ENGLISH, never by length. Segment length was the
# original second trigger (>80 chars ⇒ prose) and it was wrong in principle,
# not merely mistuned: in this repository an 80-character command is the
# ordinary case, since worktree branch names are 32 characters and absolute
# paths are long by construction. It fired on
# `git merge-tree --write-tree --name-only main agent-<32-chars> 2>&1` (82
# chars) and told the agent "no action needed beyond retrying" — false for a
# real command, which re-blocks identically. Raising the bound would only
# move the boundary; the defect was treating length as sufficient evidence.
# Context economy, the length trigger's other justification, is already
# handled independently by _MAX_ECHOED_COMMAND_CHARS below.
#
# What actually separates the two is function-word density: English prose
# runs 30-50% closed-class words, a command runs 0%.
_PROSE_FUNCTION_WORD_RATIO = 0.20

# Below this many tokens a ratio is noise, not evidence: "cat a" is 50%
# function words on a sample of two, and is a real command.
_MIN_TOKENS_FOR_FUNCTION_WORD_RATIO = 6

# Shell QUOTING marks the one place English legitimately lives inside a real
# command — `docker run --name "the box that is in the room"` is 45% function
# words and entirely executable.
#
# Two shapes, because testing only the first was itself a false-positive bug
# caught while probing this fix: an opened quote can begin a token
# (`--name "the`) OR follow an option assignment mid-token
# (`note="this`). Matching only the former classified
# `kubectl annotate pod x note="this is the thing that was broken"` as prose
# — a narrower instance of the exact defect being fixed.
#
# Deliberately NOT plain containment: an apostrophe inside an English word
# ("doesn't") would then read as quoting and exempt genuine prose.
_QUOTE_CHARACTERS = ('"', "'")
_QUOTED_ASSIGNMENT_MARKERS = ('="', "='")

# Closed-class English function words (articles, pronouns, conjunctions,
# prepositions, common auxiliary verbs, wh-words) — never a valid Unix
# command name, so a first token drawn from this set is always prose. This
# is what actually happened in the field report: the sentence "the guardrail
# blocks piping straight to a pager... | tail" had "the" as its first word.
_COMMON_ENGLISH_FUNCTION_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "and",
        "or",
        "but",
        "so",
        "because",
        "if",
        "when",
        "while",
        "as",
        "which",
        "who",
        "whom",
        "what",
        "why",
        "how",
        "where",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "from",
        "by",
        "about",
    }
)

# Leading/trailing punctuation stripped from a candidate first token before
# comparing against the function-word set (heredoc prose often starts
# mid-sentence, or the token was quoted).
_LEADING_TRAILING_PUNCTUATION = ".,;:!?\"'()[]{}"

# Task 1.3: the echoed COMMAND line is capped at this many characters
# regardless of path (blacklisted/unknown/prose) — the full text is rarely
# what makes a block actionable, and re-quoting a long command wastes
# context. Applied uniformly, not just to the prose fallback.
_MAX_ECHOED_COMMAND_CHARS = 500
_TRUNCATION_SUFFIX = "… [truncated]"

# Shell separators that end one command and begin the next. A NEWLINE is one of
# them: omitting it meant a multi-line command never split, so the producer for
# "cd /workspace\ngrep foo | head" resolved to the whole two-line string and no
# anchored whitelist pattern (e.g. ^grep\b) could match it — denying a
# whitelisted producer purely because of how the caller laid the command out.
# Ordered longest-first so "&&" is preferred over a bare "&" prefix match.
_CHAIN_SEPARATORS: tuple[str, ...] = ("&&", "||", ";", "\n")

# The shell pipe. Split separately from the chain separators because the pipe
# split must run AFTER the chain split has narrowed to the final command.
_PIPE_SEPARATORS: tuple[str, ...] = ("|",)

# Command-substitution openers (Plan 00221). Each RUNS a command and
# substitutes its output, so a pipe inside one is truncating the output of the
# command INSIDE it, not of whatever appears to its left in the outer command.
#
# Reading the producer from the outer text was a laundering route, not a
# cosmetic mis-label: `echo` is whitelisted because echoing is cheap, so
# `echo $(pytest tests/ | head -1)` resolved its producer to `echo` and was
# ALLOWED while the output actually being thrown away was pytest's. Any
# expensive command could be wrapped that way, and nesting hid it further.
#
# All three openers are two characters wide, so content begins two past the
# opener. `<(`/`>(` (process substitution) do not expand inside double quotes;
# treating them as if they did can only narrow the region to an inner command,
# which fails CLOSED, so the distinction is deliberately not tracked.
_SUBSTITUTION_OPENERS: tuple[str, ...] = ("$(", "<(", ">(")
_SUBSTITUTION_OPENER_WIDTH = 2
_SUBSTITUTION_CLOSER = ")"

# A subshell opens with a bare `(`; it closes with the same `)` as `$(`.
_SUBSHELL_OPENER = "("

# Backticks are the older substitution spelling. They do not nest — the same
# character opens and closes — so a frame records which spelling opened it.
_BACKTICK = "`"

_SINGLE_QUOTE = "'"
_DOUBLE_QUOTE = '"'
_BACKSLASH = "\\"

# A single quote that opens the program argument of a shell run with `-c`
# (`bash -c '`, `sh -lc '`, `zsh -l -c '`): the text before the quote ends with
# the shell word, optional flags, and a flag cluster carrying `c`.
_SHELL_STRING_OPENER = "'"
#
# The shell word must sit at a COMMAND position: the last command of the text
# before the quote starts with optional assignments, wrappers (`sudo`, `env`)
# and a path, then the shell. `echo bash -c '...'` passes the words to echo as
# data, so it is not a shell program.
#
# Read word by word, once: a wrapper's name can also be the word of an option
# (`env -a env`), and one expression trying both readings doubles its work at
# every repeat, inside a hook that runs before every command.
_SHELL_WRAPPERS = frozenset({"sudo", "env", "exec", "command", "nohup", "time"})
_SHELLS_WITH_C = frozenset({"sh", "bash", "dash", "zsh", "ksh"})
_ASSIGNMENT_WORD = re.compile(r"\w+=.*", re.DOTALL)
_OPTION_ARGUMENT = re.compile(r"\w+")
_CLUSTER_WITH_C = re.compile(r"-[A-Za-z]*c")


def _is_option(word: str) -> bool:
    return word.startswith("-") and len(word) > 1


def _ends_in_shell_c(head: str) -> bool:
    """Is ``head`` a shell run up to and including its ``-c`` and the blank after it?"""
    words = head.split()
    if not words or not head[-1].isspace() or not _CLUSTER_WITH_C.fullmatch(words[-1]):
        return False
    names = [word.rpartition("/")[2] for word in words]
    # Where a command may start, and where a wrapper's option may stand.
    command = [False] * (len(words) + 2)
    option = [False] * (len(words) + 2)
    command[0] = True
    only_assignments = True
    for index, word in enumerate(words):
        only_assignments = only_assignments and bool(_ASSIGNMENT_WORD.fullmatch(word))
        if only_assignments:
            command[index + 1] = True
        if command[index] and names[index] in _SHELL_WRAPPERS:
            command[index + 1] = option[index + 1] = True
        if option[index] and _is_option(word):
            command[index + 1] = option[index + 1] = True
            if index + 1 < len(words) and _OPTION_ARGUMENT.fullmatch(words[index + 1]):
                command[index + 2] = option[index + 2] = True
    # The shell is followed by options alone, so it is the last word that is none, or a later one.
    for index in range(len(words) - 2, -1, -1):
        if command[index] and names[index] in _SHELLS_WITH_C:
            return True
        if not _is_option(words[index]):
            return False
    return False


# Returned when the pipe is not inside any substitution: scan from the start
# of the command, which is the pre-existing top-level behaviour.
_TOP_LEVEL_CONTENT_START = 0

# Shell words a producer can still start with once leading reserved words are
# stripped (Plan 00422 N25): the words that CLOSE a compound command, as in
# `for ...; done | tail`, plus the reserved words themselves as a backstop. None
# is a program, so none may ever be offered as a whitelist pattern.
_COMPOUND_CLOSERS: tuple[str, ...] = ("done", "fi", "esac", "}")
_SHELL_WORDS_THAT_ARE_NOT_PRODUCERS: frozenset[str] = frozenset(
    _COMPOUND_CLOSERS + SHELL_RESERVED_COMMAND_PREFIXES
)


@dataclass(frozen=True, slots=True)
class _Runner:
    """A tool that runs the command named after it (`uv run pytest`, `xargs pytest`).

    Attributes:
        subcommand: The word that must follow the tool for it to run a command
            (`run` for `uv run`), or None when the tool itself runs it (`xargs`).
        value_flags: Flags whose following word is a value, not the command.
    """

    subcommand: str | None
    value_flags: frozenset[str]


# Plan 00478 review C2: the blacklist is matched on the command a producer
# RUNS, not only on its first word. While an unknown producer denied, a wrapped
# pytest denied too, so the blacklist never needed to see through wrappers;
# once unknown became a warning it did. `COMMAND_WRAPPERS` (env, timeout, sudo,
# nice, ...) is the shared table; these runners are the ones it does not carry,
# because the other guards that read it have no reason to see through them.
# Lenient on purpose: this only ever WIDENS a deny, so an unknown flag is
# skipped rather than treated as the end of the wrapper.
_RUNNERS: dict[str, _Runner] = {
    "uv": _Runner(
        "run",
        frozenset(
            {
                "--with",
                "--with-requirements",
                "--with-editable",
                "--python",
                "-p",
                "--project",
                "--directory",
                "--package",
                "--extra",
                "--group",
                "--env-file",
                "--index",
                "--from",
            }
        ),
    ),
    "poetry": _Runner("run", frozenset({"-C", "--directory", "-P", "--project"})),
    "pipenv": _Runner("run", frozenset()),
    "pdm": _Runner("run", frozenset({"-p", "--project"})),
    "hatch": _Runner("run", frozenset()),
    "pnpm": _Runner("exec", frozenset({"-C", "--dir", "--filter"})),
    "npx": _Runner(None, frozenset({"-p", "--package"})),
    "bunx": _Runner(None, frozenset()),
    "xargs": _Runner(
        None,
        frozenset(
            {
                "-a",
                "-d",
                "-E",
                "-I",
                "-L",
                "-n",
                "-P",
                "-s",
                "--arg-file",
                "--delimiter",
                "--eof",
                "--replace",
                "--max-lines",
                "--max-args",
                "--max-procs",
                "--max-chars",
            }
        ),
    ),
}
# `python -m <module>` / `python3.13 -m <module>` runs the module.
_PYTHON_INTERPRETER = re.compile(r"python[0-9.]*")
_PYTHON_MODULE_FLAG = "-m"
# Shells whose `-c` body is the program the pipe is fed by.
_SHELL_C_RUNNERS: frozenset[str] = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_SHELL_C_FLAG_LETTER = "c"
# A leading `NAME=value` word sets a variable for the command after it.
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# A `bash -c` body can itself hold `bash -c`; nesting deeper than this is
# not unwrapped further (the raw segment is still matched).
_MAX_UNWRAP_DEPTH = 4
# Shell options whose next word is a value (`bash -o pipefail -c '...'`).
_SHELL_VALUE_FLAGS: frozenset[str] = frozenset({"-o", "+o", "-O", "+O"})
_SHELL_OPTION_PREFIXES: tuple[str, ...] = ("-", "+")


# A single `&` backgrounds the command before it and starts the next statement
# (Plan 00478 second review C-1). It is NOT a separator when it is part of a
# redirect or a pipe: `2>&1`, `>&2`, `<&3`, `&>f`, `&>>f`, `|&`.
_BACKGROUND = "&"
_REDIRECT_BEFORE_AMPERSAND = frozenset("<>|&")
_REDIRECT_AFTER_AMPERSAND = frozenset(">&")

# Whole-command blacklist scan (Plan 00478 second review). Characters that end a
# word for the scan: whitespace, shell operators, quotes, braces, `=` (so
# `--cmd=pytest` and `X=pytest` expose pytest) and backslash.
_SCAN_WORD_BREAK = re.compile(r"[\s;&|()<>`'\"{}=\\]+")
# Words after a candidate joined onto it, so a multi-word pattern
# (`^npm\s+test\b`, `^python\s+-m\s+pytest\b`) can match where it appears.
_SCAN_FOLLOWING_WORDS = 4
# `python3 -mpytest`: the module is glued to the flag.
_GLUED_MODULE_FLAG = "-m"
_PATH_SEPARATOR = "/"


def _last_background_statement(text: str) -> str:
    """The statement after the last unquoted background ``&`` in ``text``.

    ``sleep 1 & pytest`` runs pytest as its own statement, so the pipe after
    it is fed by pytest alone. An ``&`` that belongs to a redirect or to ``|&``
    is kept as part of the statement.
    """
    spans = split_unquoted_spans(text, (_BACKGROUND,))
    start = spans[0][0]
    for (_, separator_at), (next_start, _) in pairwise(spans):
        before = text[separator_at - 1 : separator_at]
        after = text[separator_at + 1 : separator_at + 2]
        if before in _REDIRECT_BEFORE_AMPERSAND or after in _REDIRECT_AFTER_AMPERSAND:
            continue
        start = next_start
    return text[start:]


def _scan_candidates(word: str) -> list[str]:
    """The names a raw word could run as: itself, its basename, a glued `-m` module."""
    candidates = [word]
    basename = word.rsplit(_PATH_SEPARATOR, 1)[-1]
    if basename and basename != word:
        candidates.append(basename)
    if word.startswith(_GLUED_MODULE_FLAG) and len(word) > len(_GLUED_MODULE_FLAG):
        candidates.append(word[len(_GLUED_MODULE_FLAG) :])
    return candidates


def _segment_words(segment: str) -> list[str]:
    """The segment's words after quote removal, up to the first one a substitution hides.

    A word bash would still expand (``$VAR``, a glob) is kept as written:
    these words are only ever matched against the blacklist, so keeping
    them can widen a deny but never grant an allow.
    """
    words: list[str] = []
    for raw in iter_shell_words(segment):
        if raw is None:
            break
        resolved = resolve_shell_word(raw)
        words.append(raw if resolved is None else resolved)
    return words


def _past_flags(words: Sequence[str], index: int, value_flags: frozenset[str]) -> int:
    """Index of the first word after the flags starting at ``index`` (and their values)."""
    while index < len(words) and words[index].startswith(FLAG_PREFIX) and words[index] != LONE_DASH:
        if words[index] == END_OF_OPTIONS:
            return index + 1
        index += 2 if words[index] in value_flags else 1
    return index


def _past_runner(words: Sequence[str], index: int) -> int:
    """Index of the command a runner at ``index`` runs, or ``index`` when it is no runner."""
    name = command_word(words[index])
    if _PYTHON_INTERPRETER.fullmatch(name):
        has_module = index + 1 < len(words) and words[index + 1] == _PYTHON_MODULE_FLAG
        return index + 2 if has_module else index
    runner = _RUNNERS.get(name)
    if runner is None:
        return index
    after = index + 1
    if runner.subcommand is not None:
        if after >= len(words) or words[after] != runner.subcommand:
            return index
        after += 1
    return _past_flags(words, after, runner.value_flags)


def _shell_c_body(words: Sequence[str], index: int) -> str | None:
    """The program of ``bash [options] -c '<body>'``; ``index`` is the word after the shell."""
    saw_c = False
    while index < len(words) and words[index].startswith(_SHELL_OPTION_PREFIXES):
        option = words[index]
        if not option.startswith(END_OF_OPTIONS) and _SHELL_C_FLAG_LETTER in option[1:]:
            saw_c = True
        index += 2 if option in _SHELL_VALUE_FLAGS else 1
    return words[index] if saw_c and index < len(words) else None


# Single generic teaching paragraph shared by both rules below (Plan 00116):
# get_rules()'s Rule.verbose is a STATIC per-rule fallback used for the
# always-on CLAUDE.md table; the actual deny messages this handler emits stay
# fully dynamic (source name, resolved echd-capture path, truncated command)
# and are built by the existing _blacklisted_reason/
# _prose_reason methods, which a static Rule.verbose cannot represent
# (Migration Pattern: "Rule.verbose has no access to the invocation's actual
# command text"). Declaring rules is still required for the disclosure ladder
# and the parity contract that every deny reason leads with a rule_id.
def _pipe_verbose_content(consumer: str) -> str:
    return (
        f"Piping a command to {consumer} truncates its output. If the data you "
        f"need is not in those truncated lines, the ENTIRE command must be "
        f"re-run — wasting time and resources.\n\n"
        f"Cheap filtering/output commands (grep, rg, awk, sed, jq, ls, cat, "
        f"git log/tag/branch, etc.) may still be piped to {consumer} — they "
        f"already produce bounded output. A known expensive command (pytest, "
        f"npm, cargo, ...) is blocked; a command on neither list is allowed "
        f"with an advisory. Either way, capture full output first (the "
        f"`echd-capture` helper, or a temp-file redirect) and read a bounded "
        f"slice from that capture, never from a truncating pipe."
    )


_RULE_DEFINITIONS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        RuleID.PIPE_TO_TAIL,
        "`| tail`",
        "Truncates output and causes information loss",
        "Capture full output with echd-capture (or a temp-file redirect), then read a bounded slice",
        _pipe_verbose_content("tail"),
    ),
    (
        RuleID.PIPE_TO_HEAD,
        "`| head`",
        "Truncates output and causes information loss",
        "Capture full output with echd-capture (or a temp-file redirect), then read a bounded slice",
        _pipe_verbose_content("head"),
    ),
)


class PipeBlockerHandler(
    LazyLanguageFilterMixin[PipeBlockerStrategyRegistry], PreToolUseHandlerBase
):
    """Block expensive commands piped to tail/head to prevent information loss.

    Three-tier decision system:
    1. Whitelist (universal + extra_whitelist): always ALLOW
    2. Blacklist (language strategies + extra_blacklist): always DENY with
       "expensive command" message
    3. Unknown: ALLOW with an advisory naming the capture helper and
       ``extra_whitelist`` (the guard cannot tell whether it is expensive)

    Language-specific blacklists are managed by PipeBlockerStrategy implementations
    in the pipe_blocker strategy domain. The handler has zero language awareness.

    Configuration options (set via YAML config ONLY -- the registry builds this
    handler with no arguments and then assigns each option to ``self._<key>``
    as the raw parsed value, so every option below is read at match time and
    must never be pre-processed in ``__init__``):
        extra_whitelist: list[str] - Additional regex patterns to always allow.
            Example: ["^my_fast_report\\\\b"]  — allows my_fast_report | tail
            (this example used ``^git\\\\s+log\\\\b`` while the guidance below
            simultaneously advertised ``git log`` as already whitelisted —
            pick an example that is genuinely NOT in the universal set)
        extra_blacklist: list[str] - Additional regex patterns to always block.
            Example: ["^my_test_runner\\\\b"]
        languages: list[str] — Restrict to specific language blacklists.
            Universal is always active. If unset, ALL language blacklists are used.
    """

    def __init__(self) -> None:
        """Initialize with an empty extra whitelist/blacklist.

        Takes NO arguments: the registry constructs every handler bare and then
        injects each configured option as ``self._<option_key>``, so a
        constructor parameter could only ever be populated by a test.
        """
        super().__init__(
            handler_id=HandlerID.PIPE_BLOCKER,
            priority=Priority.PIPE_BLOCKER,
            tags=[HandlerTag.SAFETY, HandlerTag.BASH, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )

        # Strategy registry for language-specific blacklists
        self._registry = PipeBlockerStrategyRegistry.create_default()

        # Project-level extra whitelist/blacklist. RAW pattern strings, because
        # that is the shape config injection puts here; compilation happens at
        # match time via _compiled_extra_pattern. Storing compiled patterns was
        # unrecoverable: the injection overwrote them with the YAML strings and
        # every piped command then raised out of matches(), which -- failing
        # open -- skipped every one of this handler's protections.
        self._extra_whitelist: list[str] = []
        self._extra_blacklist: list[str] = []

        # Language filtering (applied lazily on first use)
        self._languages: list[str] | None = None
        self._language_gate = ApplyOnce()

        # Pre-compiled universal whitelist patterns
        self._whitelist: list[re.Pattern[str]] = [
            re.compile(p, re.IGNORECASE) for p in UNIVERSAL_WHITELIST_PATTERNS
        ]

        # Pipe detection patterns
        # `|&` is bash's stdout+stderr pipe and is a real pipe in every sense
        # this handler cares about, so it must be recognised too. Matching
        # only `|` left `<expensive> |& head` allowed while the identical
        # `| head` was denied -- a silent bypass of the whole handler, not a
        # narrow gap: everything downstream keys off this pattern.
        # A bar that is half of `||` is the shell's OR, not a pipe: `cmd ||
        # tail -n 25 file` reads a FILE as a fallback and truncates nothing,
        # so neither bar of `||` may start a match.
        # Case-sensitive on purpose: a command word is case-sensitive on
        # Linux, so the `HEAD` of a git revision (`HEAD:path`) is not `head`.
        self._pipe_pattern: re.Pattern[str] = re.compile(r"(?<!\|)\|(?!\|)&?\s*(tail|head)\b")
        self._tail_follow_pattern: re.Pattern[str] = re.compile(r"\btail\s+-[a-z]*f", re.IGNORECASE)
        self._head_bytes_pattern: re.Pattern[str] = re.compile(r"\bhead\s+-[a-z]*c", re.IGNORECASE)

        # One Rule per consumer (Plan 00116, Decision B): tail vs head is the
        # granularity the pre-declared RuleID constants already commit to.
        self._rules: tuple[Rule, ...] = tuple(
            Rule(rule_id=rule_id, blocked=blocked, why=why, fix=fix, verbose=verbose)
            for rule_id, blocked, why, fix, verbose in _RULE_DEFINITIONS
        )
        self._rules_by_id: dict[str, Rule] = {rule.rule_id: rule for rule in self._rules}

    @classmethod
    def _strip_inert_spans(cls, command: str) -> str:
        """Blank every span bash will hand over as data rather than execute.

        Both halves now live in ``shell_segmentation``. The heredoc half moved
        there first (Plan 00234 finding H-3, after `enforce_llm_qa` re-derived
        the same false positive from scratch because the rule lived in this
        file); the message half followed for the identical reason when
        ``destructive_git`` needed it and could reach only the half that had
        been shared (Plan 00377 N7). One scanner, one set of rules — the reason
        that module exists at all.
        """
        return strip_inert_spans(blank_leading_cd_operand(command))

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if command pipes a non-whitelisted operation to tail/head.

        Returns True (block) if:
        - Bash tool with pipe to tail/head
        - NOT tail -f or head -c (these are allowed)
        - Source segment does NOT match whitelist (universal + extra_whitelist)

        Returns False (allow) if:
        - Not a Bash tool
        - No pipe to tail/head
        - tail -f or head -c
        - Source segment is whitelisted (cheap filtering/output commands)
        """
        self._apply_language_filter()

        command = get_bash_command(hook_input)
        if not command:
            return False

        # -m/-F message VALUES are data, not shell syntax — scan a copy with
        # them blanked out so prose inside a commit message can never be
        # mistaken for a real pipe. A real pipe elsewhere in the SAME
        # command is untouched and still detected.
        scan_target = self._strip_inert_spans(command)

        # EVERY pipe is classified, not just the first one (Plan 00221).
        return self._find_offending_producer(scan_target) is not None

    def _find_offending_producer(self, command: str) -> str | None:
        """Producer of the first pipe that is not allowed, or None if all are.

        Each `| tail` / `| head` occurrence is judged on its OWN producer and
        its OWN consumer. Asking these questions of the command as a whole was
        the shared root cause of three bypasses:

        - only the FIRST pipe was ever classified, so a cheap first pipe
          shadowed an expensive second one and prefixing any command with
          `git log | head -1 &&` laundered it
        - the `tail -f` / `head -c` exemptions were searched across the whole
          string, so an unrelated `&& tail -f /dev/null` anywhere in the
          command exempted a pipe that had nothing to do with following a file
        - the producer was read from the outer text, so a pipe inside `$( )`
          was attributed to the outer command (see
          ``_substitution_content_start``)

        An empty producer (extraction failed) is deliberately NOT whitelisted:
        it offends, so handle() judges it, and as it names nothing on the
        blacklist it lands in the unknown tier (allowed with the advisory,
        Plan 00478) unless another pipe in the command denies.
        """
        match = self._find_offending_match(command)
        if match is None:
            return None
        return self._extract_producer(command, match.start())

    def _find_offending_match(self, command: str) -> re.Match[str] | None:
        """The regex Match for the first offending pipe, or None if all are exempt.

        Factored out of :meth:`_find_offending_producer` (Plan 00116) so the
        winning pipe's CONSUMER (``tail`` vs ``head``, captured group 1) is
        available too, for resolving which Rule fired.
        """
        return next(self._offending_matches(command), None)

    def _offending_matches(self, command: str) -> Iterator[re.Match[str]]:
        """Every pipe that is not exempt, in order: none is skipped for an earlier one.

        handle() judges each of them (Plan 00478 review C1): once an unknown
        producer only warns, judging the first alone let `docker ps | tail &&
        pytest | tail` through on docker's advisory.
        """
        for match in self._pipe_matches(command):
            consumer_segment = self._extract_consumer_segment(command, match.start())

            # Following a stream (`tail -f`) and taking bytes (`head -c`) are
            # not truncation of a finished output, so nothing is lost.
            if self._tail_follow_pattern.search(consumer_segment):
                continue
            if self._head_bytes_pattern.search(consumer_segment):
                continue

            producer = self._extract_producer(command, match.start())
            if self._matches_whitelist(producer):
                continue
            yield match

    def _match_rule_id(self, command: str) -> str | None:
        """RuleID for the first offending pipe's CONSUMER, or None if none offend."""
        match = self._find_offending_match(command)
        if match is None:
            return None
        return self._consumer_rule_id(match)

    @staticmethod
    def _consumer_rule_id(match: re.Match[str]) -> str:
        """RuleID for one pipe's CONSUMER (``tail`` vs ``head``, captured group 1)."""
        return RuleID.PIPE_TO_HEAD if match.group(1).lower() == "head" else RuleID.PIPE_TO_TAIL

    @staticmethod
    def _extract_consumer_segment(command: str, pipe_start: int) -> str:
        """The consuming `tail`/`head` invocation belonging to THIS pipe.

        Bounded by the next chain separator and by any following pipe, so the
        flags of one consumer can never be read as another's.
        """
        from_pipe = command[pipe_start:]
        segment = split_unquoted(from_pipe, _CHAIN_SEPARATORS)[0]
        after_pipe = split_unquoted(segment, _PIPE_SEPARATORS)
        # split on the leading "|" yields ["", "<consumer>"]; a command that
        # somehow lacks the split falls back to the whole segment.
        return after_pipe[1] if len(after_pipe) > 1 else segment

    def _extract_source_segment(self, command: str) -> str:
        """Extract full segment before pipe to tail/head.

        Returns the FULL segment text (not just first word), enabling
        multi-word pattern matching like r'^npm\\s+test\\b'.

        Examples:
            "find . | tail -n 20"           -> "find ."
            "npm test | tail -5"            -> "npm test"
            "go test ./... | tail -20"      -> "go test ./..."
            "grep err log | awk '{p}' | tail" -> "awk '{p}'"
            "npm test && grep FAIL | tail"  -> "grep FAIL"
            'cmd | grep -E "a|b" | head'    -> 'grep -E "a|b"'

        Returns empty string if extraction fails (treated as unknown command).
        """
        try:
            match = next(self._pipe_matches(command), None)
        except Exception:
            return ""
        if not match:
            return ""
        return self._extract_producer(command, match.start())

    def _pipe_matches(self, command: str) -> Iterator[re.Match[str]]:
        """Every `| tail` / `| head` candidate whose bar is not backslash-escaped.

        An escaped bar is one literal character to bash, never the pipe
        operator: `grep "a\\|HEAD:b"` hands grep an alternation, and unquoted
        `cmd \\| head` passes `|` to cmd as an argument. A bar preceded by an
        EVEN run of backslashes (`\\\\|`) is a real pipe after an escaped
        backslash, so the run's parity decides.
        """
        for match in self._pipe_pattern.finditer(command):
            before = command[: match.start()]
            backslashes = len(before) - len(before.rstrip(_BACKSLASH))
            if backslashes % 2 == 0:
                yield match

    def _extract_producer(self, command: str, pipe_start: int) -> str:
        """Producer feeding the pipe that begins at ``pipe_start``.

        Split out from :meth:`_extract_source_segment` so each pipe in a
        command can be judged on its own producer rather than only the first.
        """
        try:
            # Narrow to the innermost command substitution containing the
            # pipe (Plan 00221). Without this the text to the left starts
            # with the OUTER command, so a whitelisted outer name shadowed
            # the real producer. Returns 0 for a top-level pipe, leaving the
            # original behaviour exactly as it was.
            region_start = self._substitution_content_start(command, pipe_start)

            # Get everything before the pipe to tail/head
            before_pipe = command[region_start:pipe_start]

            # Handle command chains (&&, ||, ;, newline) — take the last segment.
            # Quote-aware so a separator inside a quoted argument (grep -E "a;b")
            # is not mistaken for a chain.
            before_pipe = split_unquoted(before_pipe, _CHAIN_SEPARATORS)[-1]
            before_pipe = _last_background_statement(before_pipe)

            # Handle multiple actual pipes — take the last segment.
            # Quote-aware split prevents false splits on | inside grep patterns
            # like grep -E "15:56|15:57" where | is a regex alternation, not a pipe.
            before_pipe = split_unquoted(before_pipe, _PIPE_SEPARATORS)[-1]

            return self._command_inside(before_pipe)

        except Exception:
            return ""

    @staticmethod
    def _command_inside(segment: str) -> str:
        """The command a producer segment runs, past reserved words and subshells.

        `do grep x | head` is fed by grep: reading `do` as the producer denied a
        whitelisted command and suggested whitelisting `^do\\b` (Plan 00422
        N25). `(grep x f) | head` is fed by the subshell's last command, so the
        `(` openers in front are dropped with the `)` closers that match them,
        and `( (pytest) ) | head` is judged on pytest. Openers and reserved
        words can interleave (`( ! grep x )`), so both are stripped until
        neither is left. `(` stays out of the shared reserved-word primitive
        on purpose: other callers ask whether state survives, and a subshell's
        does not.
        """
        text = segment.strip()
        previous = None
        while text != previous:
            previous = text
            text = strip_reserved_word_prefix(text).lstrip(_SUBSHELL_OPENER).strip()
        while text.endswith(_SUBSTITUTION_CLOSER) and text.count(_SUBSTITUTION_CLOSER) > text.count(
            _SUBSHELL_OPENER
        ):
            text = text[: -len(_SUBSTITUTION_CLOSER)].rstrip()
        return text

    @classmethod
    def _is_shell_c_program(cls, before_quote: str) -> bool:
        """Does the text before a single quote end in a shell run with `-c`,
        with the shell at a command position (not an argument to `echo`)?"""
        last_command = split_unquoted(before_quote, _CHAIN_SEPARATORS)[-1]
        last_command = split_unquoted(last_command, _PIPE_SEPARATORS)[-1]
        # Keep the trailing blank the pattern requires; strip only the front.
        trailing = last_command[len(last_command.rstrip()) :]
        head = cls._command_inside(last_command.strip()) + trailing
        return _ends_in_shell_c(head)

    @staticmethod
    def _substitution_content_start(command: str, pipe_index: int) -> int:
        """Where the INNERMOST command substitution or quoted argument
        containing ``pipe_index`` begins its content, or 0 when the pipe is
        at the top level.

        Lexical, quote-aware, and deliberately not a shell parser — the same
        posture as the existing segmentation. It tracks only what changes the
        answer:

        - single quotes suppress substitution entirely, so ``$(`` and a
          backtick inside them are literal characters, not openers
        - double quotes do NOT suppress ``$( )``, which is exactly why
          ``FOO="$(pytest ... | head -1)"`` runs pytest
        - a backslash-escaped character can neither open nor close anything
        - backticks do not nest, so a frame records which spelling opened it
          and only that spelling closes it
        - a pipe sitting inside a plain quoted ARGUMENT (no substitution at
          all, e.g. ``[[ "pytest tests/ | tail -5" == 0 ]]``) still narrows to
          the quote's content start (Plan 00305 Task 2.6): without this, the
          text to the left of the pipe starts with the OUTER command (here
          the `[[` test-command head), so that gets reported as the producer
          and the printed remediation splices `2>&1 | ...` onto a string that
          starts mid-quote and cannot run. An open substitution frame always
          wins over a bare quote, since it is the narrower region.

        An unbalanced or exotic construct degrades to a shallower frame (or to
        top level), which is the pre-existing behaviour rather than a crash.
        """
        # (content_start, opener) for each substitution or shell string still open.
        open_frames: list[tuple[int, str]] = []
        in_single_quotes = False
        in_double_quotes = False
        quote_content_start: int | None = None
        index = 0

        while index < pipe_index:
            char = command[index]

            if char == _BACKSLASH and not in_single_quotes:
                index += 2
                continue

            if in_single_quotes:
                if char == _SINGLE_QUOTE:
                    in_single_quotes = False
                index += 1
                continue

            if char == _SINGLE_QUOTE and not in_double_quotes:
                if open_frames and open_frames[-1][1] == _SHELL_STRING_OPENER:
                    # The closing quote of a `bash -c '...'` body.
                    open_frames.pop()
                    index += 1
                    continue
                if PipeBlockerHandler._is_shell_c_program(command[:index]):
                    # `bash -c '...'`: the body is a shell program, so a pipe
                    # or `$(` inside it is real and belongs to the command
                    # inside the body, like a substitution (N363). The body
                    # holds no single quote of its own, so the next one closes it.
                    open_frames.append((index + 1, _SHELL_STRING_OPENER))
                    index += 1
                    continue
                # Deliberately does NOT set quote_content_start: a single
                # quote suppresses ALL shell interpretation, including the
                # pipe itself, so unlike a double-quoted argument there is no
                # narrower "inner command" to attribute here — the existing
                # (pre-Task-2.6) top-level attribution is left exactly as it
                # was for this case.
                in_single_quotes = True
                index += 1
                continue

            if char == _DOUBLE_QUOTE:
                in_double_quotes = not in_double_quotes
                quote_content_start = index + 1 if in_double_quotes else None
                index += 1
                continue

            if command[index : index + _SUBSTITUTION_OPENER_WIDTH] in _SUBSTITUTION_OPENERS:
                open_frames.append((index + _SUBSTITUTION_OPENER_WIDTH, _SUBSTITUTION_OPENERS[0]))
                index += _SUBSTITUTION_OPENER_WIDTH
                continue

            if char == _BACKTICK:
                if open_frames and open_frames[-1][1] == _BACKTICK:
                    open_frames.pop()
                else:
                    open_frames.append((index + 1, _BACKTICK))
                index += 1
                continue

            if (
                char == _SUBSTITUTION_CLOSER
                and open_frames
                and open_frames[-1][1] == _SUBSTITUTION_OPENERS[0]
            ):
                open_frames.pop()
                index += 1
                continue

            index += 1

        if open_frames:
            return open_frames[-1][0]
        if quote_content_start is not None:
            return quote_content_start
        return _TOP_LEVEL_CONTENT_START

    def _matches_whitelist(self, source_segment: str) -> bool:
        """Check if source segment matches the whitelist (never block)."""
        if not source_segment:
            return False
        for pattern in self._whitelist:
            if pattern.search(source_segment):
                return True
        return _matches_any_configured(self._extra_whitelist, source_segment)

    def _matches_blacklist(self, source_segment: str) -> bool:
        """Check if source segment, or a command it runs, is blacklisted (known expensive)."""
        return self._blacklisted_target(source_segment) is not None

    def _blacklisted_target(self, source_segment: str) -> str | None:
        """The blacklisted command ``source_segment`` runs, or None.

        Matched on the segment AND on every command it runs through a wrapper
        (:meth:`_run_targets`), so `timeout 60 pytest` is judged as pytest.
        """
        if not source_segment:
            return None
        for target in self._run_targets(source_segment):
            if self._matches_blacklist_text(target):
                return target
        return None

    def _matches_blacklist_text(self, text: str) -> bool:
        """Does ``text`` itself match a strategy or configured blacklist pattern?"""
        for pattern_str in self._registry.get_blacklist_patterns():
            if re.search(pattern_str, text, re.IGNORECASE):
                return True
        return _matches_any_configured(self._extra_blacklist, text)

    def _blacklisted_word_anywhere(self, command: str) -> str | None:
        """The first blacklisted producer named ANYWHERE in ``command``, or None.

        The safety net under the unknown tier (Plan 00478 second review). The
        parser places a pipe's producer through wrappers, runners, `-c` bodies
        and substitutions, but no list of such shapes is complete: `unbuffer
        pytest`, `script -c pytest`, `bash <<< '...'`. While an unknown producer
        denied, every shape it missed denied with it. Now that it warns, a
        pipe may only be allowed when no blacklisted command is named
        anywhere in the text at all: every segment, substitution, `-c` body
        and here-string. Each word is tried as written, as its basename
        (`scripts/qa/run_all.sh`, `.venv/bin/pytest`) and with a glued `-m`
        removed (`-mpytest`), joined to the words after it so multi-word
        patterns (`npm test`) match. Whole words only: `pytester` is not
        pytest.
        """
        words = [word for word in _SCAN_WORD_BREAK.split(command) if word]
        for index, word in enumerate(words):
            following = words[index + 1 : index + 1 + _SCAN_FOLLOWING_WORDS]
            for candidate in _scan_candidates(word):
                text = " ".join([candidate, *following])
                if self._matches_blacklist_text(text):
                    return text
        return None

    @classmethod
    def _run_targets(cls, segment: str, depth: int = 0) -> list[str]:
        """``segment``, then each command it runs once wrappers are seen through.

        Peels, repeatedly and in any order: leading ``NAME=value`` words, the
        shared :data:`COMMAND_WRAPPERS` (env, timeout, sudo, nice, ...), the
        runners in :data:`_RUNNERS` (``uv run``, ``xargs``, ``npx``, ...) and
        ``python -m``. The command word is then reduced to its basename, so
        ``.venv/bin/pytest`` is pytest. A ``bash -c '<body>'`` contributes the
        command of each statement's last pipeline stage, which is what feeds
        the outer pipe.
        """
        targets = [segment]
        words = _segment_words(segment)
        index = 0
        while index < len(words):
            start = index
            while index < len(words) and _ENV_ASSIGNMENT.match(words[index]):
                index += 1
            index += peel_command_wrappers(words[index:])[1]
            if index < len(words):
                index = _past_runner(words, index)
            if index == start:
                break
        if index >= len(words):
            return targets
        name = command_word(words[index])
        if name in _SHELL_C_RUNNERS:
            body = _shell_c_body(words, index + 1)
            if body is not None and depth < _MAX_UNWRAP_DEPTH:
                for statement in split_unquoted(body, _CHAIN_SEPARATORS):
                    stage = cls._command_inside(split_unquoted(statement, _PIPE_SEPARATORS)[-1])
                    targets.extend(cls._run_targets(stage, depth + 1))
            return targets
        targets.append(" ".join([name, *words[index + 1 :]]))
        return targets

    def _resolve_echd_capture_path(self) -> Path | None:
        """Resolve the deployed ``echd-capture`` helper to an absolute path.

        The helper is deployed beside the CLI wrapper (Plan 00362 Task 1.3),
        so :func:`cli_command.echd_capture_path` is the one place that knows
        where it lives in either install mode:
          - Self-install (dogfooding): {project_root}/bin/echd-capture
          - Normal client install: {project_root}/.claude/hooks-daemon/bin/echd-capture

        If the helper exists but lost its executable bit (e.g. a client
        checkout with ``git core.fileMode=false``), self-heal by chmod'ing it —
        this is the daemon's own deployed script, so fixing its permissions in
        place is safe and expected.

        Returns:
            Absolute path to a present AND executable helper, or ``None`` if
            it cannot be found/made executable anywhere plausible.
        """
        try:
            helper = echd_capture_path()
        except RuntimeError:
            # ProjectContext not initialised (default-config / standalone
            # entry point / unit tests). This is an expected branch, not an
            # error: the caller falls back to the temp-file guidance whenever
            # no helper path can be resolved.
            return None

        # eacces-safe-exempt: the daemon's own deployed helper script, under
        # its own install directory.
        if not helper.is_file():
            return None

        if not os.access(helper, os.X_OK):
            # Self-heal a lost exec bit (e.g. a client checkout with
            # git core.fileMode=false). A chmod failure is logged, never
            # swallowed, and degrades to the temp-file guidance below rather
            # than crashing a block message.
            try:
                helper.chmod(0o755)
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=f"an exec bit that cannot be restored on {helper} makes the os.access check just below fail, so the block message falls back to the temp-file guidance",
                )
            if not os.access(helper, os.X_OK):
                return None

        return helper

    def _capture_helper_invocation(self) -> str | None:
        """Return the recommended ``echd-capture`` invocation, or None if unresolved.

        Resolved to the deployed helper's ABSOLUTE path so the recommended
        command works from any cwd. Returns ``None`` (never the bare command
        name) when the helper cannot be found — a bare ``echd-capture`` is not
        on PATH in client installs and would fail if run as suggested.
        """
        helper = self._resolve_echd_capture_path()
        return str(helper) if helper is not None else None

    def _temp_file_block(self, source_segment: str) -> str:
        """Shell snippet: redirect to a capture file and report the exit code.

        The target is IN-REPO because ``project_containment`` denies a redirect
        to a path outside the repository. An out-of-repo suggestion here would
        be the daemon advising, in the one message an agent reads while already
        blocked and looking for a way forward, exactly what the next handler
        blocks.
        """
        source = source_segment or "command"
        return (
            f"  mkdir -p {ProjectPath.SCRATCH_DIR}/ttl-24h\n"
            f'  TEMP_FILE="{ProjectPath.SCRATCH_DIR}/ttl-24h/$(date +%s)-output-$$.txt"\n'
            f'  {source} > "$TEMP_FILE" 2>&1\n'
            f"  EXIT_CODE=$?\n"
            f'  if [ $EXIT_CODE -eq 0 ]; then echo "Completed OK"; '
            f'else echo "Completed with errors (exit code: $EXIT_CODE) - check $TEMP_FILE"; fi\n'
        )

    def _echd_capture_recommendation(self, source_segment: str) -> str:
        """Verbose recommendation block: ``echd-capture`` when resolvable,
        otherwise the always-works temp-file redirect (never a bare, possibly
        not-on-PATH ``echd-capture`` command).

        When resolvable, this is the PRIMARY alternative — it captures the
        FULL output and prints only a bounded preview + the capture path,
        replacing the pointless "redirect to a file then echo it all to
        stdout" theatre agents fall into.
        """
        helper = self._capture_helper_invocation()
        source = source_segment or "command"

        if helper is None:
            return (
                f"✅ RECOMMENDED ALTERNATIVE — redirect to a temp file and capture "
                f"the exit code:\n\n{self._temp_file_block(source_segment)}"
            )

        return (
            f"✅ RECOMMENDED ALTERNATIVE — capture full output, preview a slice "
            f"({_ECHD_CAPTURE_NAME}):\n\n"
            f"  set -o pipefail\n"
            f"  {source} 2>&1 | {helper} {_ECHD_CAPTURE_DEFAULT_LINES}\n\n"
            f"  → prints the last {_ECHD_CAPTURE_DEFAULT_LINES} lines AND the path to the "
            f"FULL capture for follow-up.\n"
            f"    Use `--head N` for the first N lines. `set -o pipefail` keeps "
            f"{source}'s own exit status visible.\n\n"
            f"  Or, without a pipe — redirect to a temp file and capture the exit code:\n\n"
            f"{self._temp_file_block(source_segment)}"
        )

    def _echd_capture_terse(self, source_segment: str) -> str:
        """One-line recommendation for terse (repeat) blocks.

        Falls back to the temp-file redirect (never a bare ``echd-capture``
        token) when the helper cannot be resolved.
        """
        helper = self._capture_helper_invocation()
        source = source_segment or "command"
        if helper is None:
            return (
                f"Redirect to a capture file: mkdir -p {ProjectPath.SCRATCH_DIR}/ttl-24h/; "
                f'TEMP_FILE="{ProjectPath.SCRATCH_DIR}/ttl-24h/$(date +%s)-output-$$.txt"; '
                f'{source} > "$TEMP_FILE" 2>&1\n'
            )
        return (
            f"Capture full + preview: set -o pipefail; "
            f"{source} 2>&1 | {helper} {_ECHD_CAPTURE_DEFAULT_LINES}\n"
        )

    @staticmethod
    def _truncate_command(command: str) -> str:
        """Cap the echoed COMMAND text (Task 1.3): the full text is rarely
        what makes a block actionable, and re-quoting a long command wastes
        context. Applied unconditionally, regardless of which message path
        is used below."""
        if len(command) <= _MAX_ECHOED_COMMAND_CHARS:
            return command
        return command[:_MAX_ECHOED_COMMAND_CHARS] + _TRUNCATION_SUFFIX

    @staticmethod
    def _is_shell_quoted(word: str) -> bool:
        """Does this token open a shell-quoted run?

        Either it begins with a quote (`"the`) or it assigns a quoted value
        (`note="this`). The second shape is not decoration: matching only
        the first classified a real `kubectl annotate ... note="..."` command
        as prose.
        """
        return word.startswith(_QUOTE_CHARACTERS) or any(
            marker in word for marker in _QUOTED_ASSIGNMENT_MARKERS
        )

    @staticmethod
    def _looks_like_prose(source_segment: str) -> bool:
        """Sanity-check before templating (Task 1.2): does the matched text
        look like a real shell command, or like prose that happens to
        contain the literal characters of a pipe-to-pager?

        Purely lexical — no shell parsing (Non-Goals: detection itself is
        unchanged). The evidence is English, never length:

        - its first token is a closed-class English function word — never a
          valid Unix command name (this is the exact field-report failure:
          "the" extracted as a binary name from a sentence)
        - failing that, closed-class words make up a large enough SHARE of
          the segment to be English rather than argv. Prose runs 30-50%;
          a command runs 0%.

        A token opening with a quote vetoes the ratio test: that is where
        English legitimately appears inside a real command, and
        `echo "this is a test"` would otherwise score 60%.
        """
        if not source_segment:
            return False
        words = source_segment.split()
        if not words:
            return False
        first_token = words[0].strip(_LEADING_TRAILING_PUNCTUATION).lower()
        if first_token in _COMMON_ENGLISH_FUNCTION_WORDS:
            return True
        if any(PipeBlockerHandler._is_shell_quoted(word) for word in words):
            return False
        if len(words) < _MIN_TOKENS_FOR_FUNCTION_WORD_RATIO:
            return False
        function_words = sum(
            1
            for word in words
            if word.strip(_LEADING_TRAILING_PUNCTUATION).lower() in _COMMON_ENGLISH_FUNCTION_WORDS
        )
        return function_words / len(words) >= _PROSE_FUNCTION_WORD_RATIO

    def _prose_reason(self, rule_id: str) -> str:
        """Short, accurate block reason for matched text that looks like
        prose, not a shell command (Task 1.1/1.2). Deliberately carries NO
        remediation template and does NOT echo the matched text back — the
        field-report defect was exactly a correct safety decision presented
        as broken by re-quoting a large amount of the agent's own prose
        wrapped in fabricated shell scaffolding.
        """
        return (
            f"BLOCKED [{rule_id}]: pipe-like pattern (`| tail` / `| head`) detected, but the "
            "matched text does not look like a real shell command\n\n"
            "WHY BLOCKED:\n"
            "  • This handler errs on the side of caution and cannot reliably tell "
            "heredoc/prose content apart from executable shell text\n"
            "  • The matched text is not shown here — it did not look like a "
            "command, so re-quoting it would not help\n\n"
            "IF THIS WAS A REAL COMMAND: rephrase so the piped segment starts "
            "with a recognisable program name (e.g. `grep ... | tail`)\n\n"
            "IF THIS WAS PROSE (e.g. a heredoc describing a pipe pattern): no "
            "action needed beyond retrying — the false trigger is now handled; "
            "for a permanent fix use the `Write` tool instead of a `cat <<EOF` "
            "heredoc for prose content"
        )

    @staticmethod
    def _producer_regex_anchor(source_segment: str) -> str:
        """First word of the producer -- the text an `extra_whitelist` regex

        must anchor `^` on to actually match this producer. Always the REAL
        first word (e.g. `python`), never the module-aware label below: a
        suggested pattern built from the module name (`^pytest\\b`) would
        never match a `python -m pytest ...` producer, whose text starts
        with `python`.
        """
        return source_segment.split()[0] if source_segment else "command"

    @staticmethod
    def _producer_label(source_segment: str) -> str:
        """Human-facing name for the command that fed the offending pipe.

        For `python -m <module>` / `python3 -m <module>`, the MODULE is what
        a human calls this invocation -- `-m` here means MODULE, not the
        interpreter (Plan 00222 established this for message-value
        blanking; Plan 00319 Task 4.3 extends it to the label a block
        message shows, which had drifted to name the interpreter instead:
        "Piping python to tail/head..." for a `pytest` run). Every other
        shape reports its own first word, unchanged.
        """
        words = source_segment.split()
        if not words:
            return "command"
        if words[0] in ("python", "python3") and len(words) >= 3 and words[1] == "-m":
            return words[2]
        return words[0]

    @staticmethod
    def _compound_closer(source_segment: str) -> str | None:
        """The shell word the producer starts with, when it is not a program.

        After reserved words are stripped from the front of a producer, the
        only way it can still start with one is that a compound command ends
        right before the pipe: `...; done | tail` leaves `done`.
        """
        words = source_segment.split()
        if words and words[0] in _SHELL_WORDS_THAT_ARE_NOT_PRODUCERS:
            return words[0]
        return None

    def _compound_reason(self, rule_id: str, closer: str, command: str, verbose: bool) -> str:
        """Block message for a pipe fed by a whole compound command."""
        helper = self._capture_helper_invocation()
        capture = (
            f"<the whole compound command> 2>&1 | {helper} {_ECHD_CAPTURE_DEFAULT_LINES}"
            if helper is not None
            else (
                f"<the whole compound command> > "
                f'"{ProjectPath.SCRATCH_DIR}/ttl-24h/$(date +%s)-output-$$.txt" 2>&1'
            )
        )
        if not verbose:
            return (
                f"BLOCKED [{rule_id}]: Pipe to tail/head — fed by a compound command "
                f"ending in `{closer}`\n\n"
                f"COMMAND: {self._truncate_command(command)}\n\n"
                f"Move the pipe inside the body, or capture: {capture}\n"
            )
        return (
            f"BLOCKED [{rule_id}]: Pipe to tail/head detected\n\n"
            f"COMMAND: {self._truncate_command(command)}\n\n"
            f"WHY BLOCKED:\n"
            f"  • The pipe is fed by a compound command (the loop, `if`, `case` or\n"
            f"    `{{ }}` group that `{closer}` closes). Its output is everything the\n"
            f"    body runs, so it cannot be judged as one program, and no\n"
            f"    configuration entry can name it as a cheap one\n\n"
            f"✅ DO INSTEAD (either):\n"
            f"  • Move the pipe inside the body, onto the command whose output you\n"
            f'    want to truncate: `for f in a b; do grep x "$f" | head; done` is\n'
            f"    judged on `grep`\n"
            f"  • Capture the compound's full output and read a slice of it:\n\n"
            f"      set -o pipefail\n"
            f"      {capture}"
        )

    def _blacklisted_reason(
        self, rule_id: str, source_segment: str, command: str, target: str | None = None
    ) -> str:
        """Return verbose block message for known-expensive commands (blacklisted).

        ``target`` is the blacklisted command the segment runs (pytest for
        `timeout 60 pytest`); the label names it, not the wrapper.
        """
        label = self._producer_label(target or source_segment)
        return (
            f"BLOCKED [{rule_id}]: Pipe to tail/head detected\n\n"
            f"COMMAND: {self._truncate_command(command)}\n\n"
            f"WHY BLOCKED:\n"
            f"  • Piping {label} to tail/head causes information loss\n"
            f"  • If needed data isn't in those N truncated lines, the ENTIRE\n"
            f"    expensive command must be re-run\n"
            f"  • This wastes time and resources\n\n"
            f"{self._echd_capture_recommendation(source_segment)}"
        )

    def _blacklisted_terse_reason(
        self, rule_id: str, source_segment: str, command: str, target: str | None = None
    ) -> str:
        """Return terse block message for known-expensive commands (subsequent blocks)."""
        label = self._producer_label(target or source_segment)
        return (
            f"BLOCKED [{rule_id}]: Pipe to tail/head — {label} is expensive\n\n"
            f"COMMAND: {self._truncate_command(command)}\n\n"
            f"{self._echd_capture_terse(source_segment)}"
        )

    def _unknown_producer_verdict(self, source_segments: Sequence[str]) -> GatingResult:
        """ALLOW pipes fed only by producers on neither list, with the shared advisory.

        Reached only when NO offending pipe in the command denies. The guard
        cannot tell whether these producers are expensive. The advisory names
        each of them, the capture helper (for an expensive one) and
        ``extra_whitelist`` (for a cheap one, to stop the advisory), and the
        shared helper writes the ``UNKNOWN-VERDICT`` log line.
        """
        labels = list(dict.fromkeys(self._producer_label(s) for s in source_segments))
        anchors = list(dict.fromkeys(self._producer_regex_anchor(s) for s in source_segments))
        named = ", ".join(f"`{label}`" for label in labels)
        entries = ", ".join(f"`^{anchor}\\b`" for anchor in anchors)
        helper = self._capture_helper_invocation() or _ECHD_CAPTURE_NAME
        return unknown_verdict_allow(
            "pipe_blocker",
            f"{named} piped to tail/head is on neither the cheap-command whitelist nor "
            "the expensive-command blacklist, so it is not known whether the pipe discards "
            "output that would be costly to regenerate",
            f"If it is expensive, capture the full output instead: "
            f"`set -o pipefail; {labels[0]} ... 2>&1 | {helper} "
            f"{_ECHD_CAPTURE_DEFAULT_LINES}`. "
            f"If it is cheap, add {entries} to {_CONFIG_HINT_EXTRA_WHITELIST} under "
            f"{_CONFIG_YAML_KEY} in .claude/hooks-daemon.yaml to stop this advisory",
        )

    @staticmethod
    def _first_fire(hook_input: dict[str, Any], rule_id: str) -> bool:
        """Is this the first deny of ``rule_id`` for this agent? Records it if so.

        Called only once a deny is certain: a warning must not use up the
        verbose message of the first real deny for this rule.
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        first_fire = not (transcript_path and tracker.was_disclosed(transcript_path, rule_id))
        if transcript_path and first_fire:
            tracker.mark_disclosed(transcript_path, rule_id)
        return first_fire

    def _unplaced_verdict(
        self,
        hook_input: dict[str, Any],
        rule_id: str,
        source_segment: str,
        command: str,
        unplaced: str,
    ) -> GatingResult:
        """DENY a pipe on a blacklisted command named in the text but not placed.

        ``unplaced`` comes from :meth:`_blacklisted_word_anywhere`. The reason is
        the blacklisted one, naming it, plus a note saying the guard could
        not tell which pipe it feeds.
        """
        if self._first_fire(hook_input, rule_id):
            reason = self._blacklisted_reason(rule_id, source_segment, command, unplaced)
        else:
            reason = self._blacklisted_terse_reason(rule_id, source_segment, command, unplaced)
        note = self._unplaced_note(self._producer_label(unplaced))
        return GatingResult(decision=Decision.DENY, reason=f"{reason}\n\n{note}", rule=rule_id)

    def _denying_verdict(
        self, hook_input: dict[str, Any], rule_id: str, source_segment: str, command: str
    ) -> GatingResult | None:
        """The DENY one offending pipe earns, or None when its producer is unknown.

        Prose-shaped matches, compound closers and blacklisted producers deny.
        An unknown producer returns None BEFORE the disclosure state is
        touched: a warning must not use up the verbose message of the first
        real deny for this rule.
        """
        prose = self._looks_like_prose(source_segment)
        closer = None if prose else self._compound_closer(source_segment)
        target = None if prose or closer is not None else self._blacklisted_target(source_segment)
        if not prose and closer is None and target is None:
            return None

        first_fire = self._first_fire(hook_input, rule_id)

        # Task 1.2: sanity-check BEFORE templating. Matched text that looks
        # like prose, not a shell command, gets a short accurate reason and
        # skips the extra_whitelist/echd-capture template entirely — that
        # template is what turned a defensible block into an embarrassing
        # one (Plan 00209 §1).
        if prose:
            return GatingResult(
                decision=Decision.DENY, reason=self._prose_reason(rule_id), rule=rule_id
            )

        # A pipe fed by a whole loop/if/case/group has no one producer, so no
        # whitelist line can name it (Plan 00422 N25).
        if closer is not None:
            return GatingResult(
                decision=Decision.DENY,
                reason=self._compound_reason(rule_id, closer, command, verbose=first_fire),
                rule=rule_id,
            )

        # Known expensive: verbose first, terse after.
        if first_fire:
            reason = self._blacklisted_reason(rule_id, source_segment, command, target)
        else:
            reason = self._blacklisted_terse_reason(rule_id, source_segment, command, target)
        return GatingResult(decision=Decision.DENY, reason=reason, rule=rule_id)

    @staticmethod
    def _unplaced_note(label: str) -> str:
        """Why a pipe was judged on an expensive command it may not be fed by."""
        return (
            f"NOTE: `{label}` is a known expensive command, and it appears in this "
            f"command where the pipe blocker could not tell which pipe it feeds, so "
            f"the pipe is treated as feeding it. If it does not, run `{label}` as a "
            f"separate command."
        )

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block with a verbose-first/terse-after blacklisted/prose message; warn when unknown.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G) rather than a running
        block count: the first fire of a rule for a given agent is verbose;
        subsequent fires of the SAME rule for the SAME agent are terse. An
        event with no transcript_path fails toward verbose every time
        (unknown disclosure state -> more info) since there is no key to
        track against. Which rule fires (tail vs head consumer) is resolved
        from the SAME offending-pipe match matches()/handle() both use, so
        the two can never disagree about which pipe triggered the block.
        """
        command = get_bash_command(hook_input) or "unknown command"
        # Extract the segment from a message-blanked copy so a fake pipe
        # inside a -m/-F value earlier in the string can never be mistaken
        # for the real one that triggered the block. The displayed COMMAND
        # below still shows the full, un-redacted original.
        scan_target = self._strip_inert_spans(command)

        # Every OFFENDING pipe is judged, each on its own producer and consumer
        # (Plan 00478 review C1). The first one that denies decides, and its
        # producer is the one reported: naming a whitelisted `git log`, or an
        # unknown `docker ps` beside a blacklisted pytest, would send the agent
        # to whitelist the wrong thing. Only when none denies is the command
        # allowed, with one advisory naming every unknown producer.
        judged = [
            (self._consumer_rule_id(match), self._extract_producer(scan_target, match.start()))
            for match in self._offending_matches(scan_target)
        ]
        if not judged:
            # Defensive only: handle() is normally invoked exclusively after
            # matches() returned True, so this path is unreachable via the
            # daemon's dispatch. Kept for callers that invoke handle()
            # directly with a scan_target none of the pipe patterns matches.
            judged = [(RuleID.PIPE_TO_TAIL, self._extract_source_segment(scan_target))]

        for rule_id, source_segment in judged:
            verdict = self._denying_verdict(hook_input, rule_id, source_segment, command)
            if verdict is not None:
                return verdict

        # Every pipe left is unknown. It may only be allowed if no blacklisted
        # command is named anywhere in the text: one that is, the parser
        # failed to place (Plan 00478 second review), and the pipe denies on it.
        # Heredoc bodies are scanned too: a script authored by `cat > t.sh
        # <<'EOF'` and run by the same command is blanked as data in
        # `scan_target` but still executes (Plan 00478 Task 2.2f). A body only
        # written to markdown or read as a git/gh message runs nowhere.
        unplaced = self._blacklisted_word_anywhere(scan_target) or self._blacklisted_word_anywhere(
            strip_message_bodies(strip_unrun_heredoc_bodies(blank_leading_cd_operand(command)))
        )
        if unplaced is not None:
            rule_id, source_segment = judged[0]
            return self._unplaced_verdict(hook_input, rule_id, source_segment, command, unplaced)

        return self._unknown_producer_verdict([segment for _, segment in judged])

    def get_rules(self) -> list[Rule]:
        """Return the 2 Rule objects backing this handler's blocking behaviour."""
        return list(self._rules)

    def _capture_guidance(self) -> str:
        """The "what to do instead" paragraphs of the CLAUDE.md guidance.

        Two branches, chosen at render time (Plan 00362 Task 1.3, client
        report §3). The helper is named ONLY when its deployed path exists on
        this install, and then by the project-root-relative path that is true
        in every clone — never an absolute path (Plan 00244: this text is
        written into a tracked file) and never a bare ``echd-capture`` (it is
        on nobody's ``PATH``, so a bare name is ``command not found``). When
        the helper does not resolve, the redirect recipe is the primary path
        and the helper is not mentioned at all.
        """
        redirect = (
            f"`pytest tests/ > {ProjectPath.SCRATCH_DIR}/ttl-24h/<your session directory>/out.txt "
            "2>&1` then read the file selectively. Keep the capture IN-REPO — `project_containment` "
            "denies a redirect to a path outside the repository, and a capture "
            "written outside it is gone on the next container restart. "
            f"{SCRATCH_LIFECYCLE_GUIDANCE}\n\n"
        )
        if self._resolve_echd_capture_path() is None:
            return f"**Redirect to a file, then read a bounded slice** (no pipe): {redirect}"

        helper = echd_capture_path_for_docs()
        return (
            f"**Preferred — the deployed `{helper}` helper**: capture the FULL output, "
            "see only a preview. Run it by the path below from the project root (the block "
            "message prints the absolute form); it is not on `PATH`, so never type the "
            "bare name.\n\n"
            "```bash\n"
            "# WRONG — blocked (and truncates):\n"
            "pytest tests/ 2>&1 | tail -20\n\n"
            "# RIGHT — full capture, bounded preview + path to the rest:\n"
            "set -o pipefail\n"
            f"pytest tests/ 2>&1 | {helper} {_ECHD_CAPTURE_DEFAULT_LINES}\n"
            f"# prints the last {_ECHD_CAPTURE_DEFAULT_LINES} lines + "
            "'(full output: /…/command-output-….txt)'.\n"
            "# Use --head N for the first N lines. pipefail keeps pytest's exit code visible.\n"
            "```\n\n"
            f"**Always-works alternative** (no helper, no pipe): {redirect}"
        )

    def get_claude_md(self) -> str | None:
        """Return CLAUDE.md guidance about the pipe blocker."""
        return (
            "### Pipe Blocker\n\n"
            "Known expensive commands (pytest, npm, cargo, ...) piped to `tail` or `head` "
            "are **blocked** — piping truncates output and causes information loss. That "
            "includes one run through a wrapper or runner (`VAR=x`, `env`, `timeout N`, "
            "`uv run`, `xargs`, `python3 -m`, a `bash -c` body, `.venv/bin/pytest`). A "
            "producer on neither the whitelist nor the blacklist is **allowed with an "
            "advisory** naming the capture helper and `extra_whitelist` — but ONLY when "
            "no blacklisted command is named anywhere in the command (any statement, "
            "substitution, `-c` body or here-string; as a word, a path's basename or "
            "`-mNAME`). If one is, the pipe is blocked on it whatever wrapper hides it "
            "(`unbuffer pytest | tail`); if it really feeds no pipe, run it as a separate "
            "command. Prose-shaped matches and pipes fed by a whole loop/`if`/`case`/group "
            "are still blocked, a single `&` ends a statement, and an unknown pipe never "
            "excuses a blocked one elsewhere in the same command.\n\n"
            "**Do NOT do the theatre** of capturing output to a file and then echoing the "
            "WHOLE file to stdout — that defeats the point and just bloats tokens.\n\n"
            f"{self._capture_guidance()}"
            "**Allowed** (whitelisted): `grep`, `rg`, `awk`, `sed`, `jq`, `ls`, `cat`, "
            "`git log`, `git tag`, `git branch`, and other cheap filtering commands.\n\n"
            "**EVERY pipe in the command is judged, on its own producer.** A cheap "
            "pipe does not buy cover for an expensive one, so "
            "`git log | head -2 && pytest | head -1` is blocked on the `pytest` half. "
            "The `tail -f` / `head -c` exemptions are also per-pipe — an unrelated "
            "`&& tail -f x` elsewhere in the command exempts nothing.\n\n"
            "**A pipe inside `$( )` or backticks belongs to the command INSIDE it.** "
            "`echo $(pytest tests/ | head -1)` is blocked on `pytest`, not allowed "
            "because `echo` is cheap — the output being thrown away is pytest's. "
            "Nesting and `<( )` behave the same. Whitelisted inner producers are "
            "still fine: `echo $(git log --format=%H | head -1)` is allowed. "
            "The single-quoted program of `bash -c '...'` (also `sh`, `zsh`, "
            "`dash`, `ksh`) is read the same way: its pipes are judged on the "
            "command inside, so `bash -c 'grep x f | sort | tail -n 2'` is allowed "
            "and `bash -c 'pytest | tail -3'` is blocked on `pytest`. "
            "A `$( )` or backtick inside SINGLE quotes is literal text, so it is "
            "not treated as a substitution. That exemption is about SUBSTITUTION "
            "only — an ordinary single-quoted ARGUMENT containing `| head` is "
            "still scanned and still blocked, because the shell can hand that "
            "string to something that runs it. The exemptions that do cover a "
            "whole value are a git `-m`/`-F` message and a quoted-delimiter "
            "heredoc.\n\n"
            "**Only PIPES are restricted — reading a file directly is not.** "
            "`tail -n 40 <file>`, `head -n 40 <file>` and `grep pattern <file>` take "
            "the path as an ARGUMENT, so no pipe exists and this handler never sees "
            "them. That is the supported way to sample a large append-only file such "
            "as a plan's `JOURNAL/` entry files or legacy day-file — which you "
            "should tail or grep rather than read whole.\n\n"
            "**Add to whitelist** (if safe to pipe, and to silence the unknown-producer "
            "advisory): set `extra_whitelist` in `.claude/hooks-daemon.yaml` under "
            "`pipe_blocker`.\n\n"
            "**A git message VALUE is exempt only while the shell cannot run "
            "it.** Prose in `git commit -m`/`git tag -m` is not scanned, so a "
            "literal `| tail` inside a message never counts as a pipe — but "
            "that exemption ends at a command substitution. Bash expands "
            "`$( )` and backticks inside DOUBLE quotes, so "
            '`git commit -m "$(pytest | tail -1)"` genuinely runs pytest and '
            "truncates it, and is blocked on the `pytest`. Single quotes "
            "substitute nothing and are exempt unconditionally, as is the "
            "`\"$(cat <<'EOF' ... EOF)\"` idiom, whose QUOTED delimiter makes "
            "the body literal. The exemption is also scoped to commands that "
            "actually take a message: `python -m pytest ... | tail` names "
            "`pytest` as its producer, because `-m` there means module.\n\n"
            "**A quoted-delimiter heredoc is exempt when NOTHING on its line can "
            "EXECUTE the body.** `cat >> notes.md <<'EOF' ... EOF` writes its body "
            "out verbatim — the shell expands nothing in it — so a `| tail` "
            "sitting in that body was never going to run, and blocking it would "
            "be wrong. Quote the delimiter (`<<'EOF'`) whenever the body is "
            "prose, a code snippet, or anything else you are writing rather than "
            "executing. Where the REDIRECT sits makes no difference: "
            "`cat > notes.md <<'EOF'` and `cat <<'EOF' > notes.md` are the same "
            "command to bash and the same command here, and a delimiter carrying "
            "punctuation (`<<'EOF-1'`) counts too.\n\n"
            "**But `bash <<'EOF'` IS scanned, because bash EXECUTES the body.** "
            "The quoted delimiter governs only what the OUTER shell expands on "
            "the way in; it never stops the receiving command running the bytes. "
            "So the exemption is granted from an allowlist of commands that "
            "consume their input as data (`cat`, `tee`, `git`, `jq`, `grep`, …), "
            "and THREE things must all pass it: the receiver, every stage the "
            "body is piped on to (`cat <<'EOF' | bash` runs it), and the command "
            "not sitting in a substitution (`$(cat <<'EOF' … )` puts the body's "
            "text in command position). Anything else — `bash`, `sh`, `python3`, "
            "`ssh host`, or simply a name the list does not carry — has its body "
            "scanned like any other command. Withholding the exemption is the "
            "cheap error here: it costs a false positive, where granting one "
            "wrongly costs the guard entirely.\n\n"
            "**An UNQUOTED `<<EOF` IS still scanned, and that boundary is "
            "deliberate.** Bash performs command substitution inside an unquoted "
            "heredoc, so `cat <<EOF` with `$(pytest | tail -1)` in the body really "
            "does run pytest and truncate it. A bare `| tail` in unquoted prose can "
            "therefore still false-trigger: when the matched text reads as ENGLISH "
            'rather than as a command — it starts with a function word like "the", '
            "or such words make up a large share of it — the block reason is short "
            "and does NOT echo your text back or suggest a fabricated "
            "`extra_whitelist` entry. Just quote the delimiter and retry, or write "
            "prose content with the `Write` tool instead of a heredoc.\n\n"
            "**Length is NOT part of that judgement.** A long command is still a "
            "command: a 100-character invocation with a worktree branch name and "
            "absolute paths gets the normal block reason, naming what matched and "
            "how to whitelist it. If you ever see the short prose reason for text "
            "that really was a command, that is a bug worth reporting — retrying "
            "it unchanged will block again."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return this handler's own tests plus every active strategy's.

        The strategy half covers the language blacklists (one probe per
        registered language); the handler half covers the parsing rules those
        blacklists are consulted from -- substitution, message-value
        exemptions, per-pipe classification. Aggregating is what every other
        strategy family does, and it is what makes the strategies' tests
        reachable at all: declared but never merged, they ran nowhere.
        """
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        # Safe no-op patterns for pipe blocker acceptance tests:
        #
        # Blacklisted commands (npm test, pytest): use "false && CMD | tail -N"
        #   - bash: | binds tighter than &&, so parsed as: false && (CMD | tail -N)
        #   - false exits 1 → && short-circuits → CMD never executes (safe if hook fails)
        #   - _extract_source_segment splits on && separator → source = "npm test" / "pytest"
        #   - source matches blacklist → DENY with "expensive" message ✓ (blacklist path exercised)
        #
        # Unknown commands (find): use [[ "CMD | tail -N" == 0 ]]
        #   - bash: evaluates false string comparison (exit 1), no side effects
        #   - source segment = '[[ "find ...' → not in blacklist → "unknown" path → extra_whitelist ✓
        #
        # Never use a real direct command (it executes if the hook fails), and
        # never make `echo` the PRODUCER — it is whitelisted, so the pipe would
        # be allowed and the test would assert nothing. The strategies' probes
        # below do start with `echo`, which is not the same thing: their pipe
        # sits inside a QUOTED ARGUMENT, so the producer classified is the
        # command named in that string, and a hook that failed open would
        # merely print the text.
        tests: list[Any] = [
            AcceptanceTest(
                title="npm test piped to tail (blacklisted — expensive path)",
                command="false && npm test | tail -5",
                dispatch_as_bash=True,
                description=(
                    "Blocks npm test | tail via blacklist path (expensive message). "
                    "'false &&' short-circuits so npm test never executes. "
                    "_extract_source_segment splits on && → source='npm test' → blacklist match."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"Pipe to tail/head detected",
                    r"expensive",
                ],
                safety_notes=(
                    "Safe no-op: 'false' exits 1, && short-circuits, npm test never runs. "
                    "bash precedence: | > && so parsed as: false && (npm test | tail -5)"
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="pytest piped to head (blacklisted — expensive path)",
                command="false && pytest | head -20",
                dispatch_as_bash=True,
                description=(
                    "Blocks pytest | head via blacklist path (expensive message). "
                    "'false &&' short-circuits so pytest never executes."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"Pipe to tail/head",
                    r"expensive",
                ],
                safety_notes=("Safe no-op: 'false' exits 1, && short-circuits, pytest never runs."),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="docker ps piped to tail (unknown producer — advisory)",
                command='[[ "docker ps -a | tail -20" == 0 ]]',
                dispatch_as_bash=True,
                description=(
                    "Allows docker ps | tail with an advisory. docker ps is on neither "
                    "list, so the handler cannot tell whether it is expensive and names "
                    "echd-capture and extra_whitelist."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[
                    r"pipe_blocker",
                    r"extra_whitelist",
                ],
                safety_notes="No-op: [[ ... ]] evaluates to false (exit 1), no side effects",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="commit message quoting a pipe example is not a real pipe",
                command=(
                    'git commit -m "docs: pytest tests/ 2>&1 | tail -20 is now blocked" '
                    "--dry-run --allow-empty"
                ),
                dispatch_as_bash=True,
                description=(
                    "A commit message that quotes a '| tail' example as prose (e.g. "
                    "documenting this very handler) must NOT be treated as a real "
                    "pipe. Regression test for a dogfooding false positive "
                    "(Plan 00200) where -m message VALUES were scanned as shell "
                    "syntax instead of data. --dry-run never creates a commit."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="--dry-run --allow-empty: no commit is created, no side effects",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="commit message running a substitution IS a real pipe",
                command='[[ "git commit -m \\"$(pytest tests/ | tail -1)\\"" == 0 ]]',
                dispatch_as_bash=True,
                description=(
                    "Plan 00222: the -m exemption above ends at a command "
                    "substitution. Bash expands $( ) inside DOUBLE quotes, so this "
                    "genuinely runs pytest and truncates it — the message flag is "
                    "not a shield. Blanking the whole value hid this. The block "
                    "must name pytest, not the redaction placeholder."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"Pipe to tail/head",
                    r"pytest",
                ],
                safety_notes="No-op: [[ ... ]] evaluates to false (exit 1), no commit, no pytest",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="python -m names the module as the producer, not a placeholder",
                command='[[ "python -m pytest tests/ | tail -5" == 0 ]]',
                dispatch_as_bash=True,
                description=(
                    "Plan 00222: -m means MODULE to python, not message. The block "
                    "was always correct, but the value was blanked, so the reason "
                    "named a redaction placeholder and the remediation it printed "
                    "was not runnable — on one of the most common invocations in "
                    "this repository."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"Pipe to tail/head",
                    r"pytest",
                ],
                safety_notes="No-op: [[ ... ]] evaluates to false (exit 1), pytest never runs",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="expensive producer laundered through a whitelisted outer command",
                command='[[ "echo $(pytest tests/ | head -1)" == 0 ]]',
                dispatch_as_bash=True,
                description=(
                    "Plan 00221: a pipe inside $( ) truncates the output of the "
                    "command INSIDE the substitution, so that is the producer to "
                    "classify. Reading the outer command instead meant `echo` — "
                    "whitelisted because echoing is cheap — allowed any expensive "
                    "producer wrapped this way. The block must name pytest."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"Pipe to tail/head",
                    r"pytest",
                ],
                safety_notes="No-op: [[ ... ]] evaluates to false (exit 1), no side effects",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="cheap first pipe does not shadow an expensive second pipe",
                command="false && git log | head -2 && pytest tests/ | head -1",
                dispatch_as_bash=True,
                description=(
                    "Plan 00221: only the FIRST pipe used to be classified, so "
                    "prefixing any command with a whitelisted `git log | head -1 &&` "
                    "laundered it. Every pipe is now judged on its own producer. "
                    "'false &&' short-circuits so nothing executes."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"Pipe to tail/head",
                    r"pytest",
                ],
                safety_notes=(
                    "Safe no-op: 'false' exits 1 and short-circuits the chain, so "
                    "neither git log nor pytest runs."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="whitelisted producer inside a substitution stays allowed",
                command="echo $(git log --format=%H -1 | head -1)",
                dispatch_as_bash=True,
                description=(
                    "Plan 00221 guard against over-correction: attributing the pipe "
                    "to the inner command must classify it by the SAME whitelist, "
                    "not deny every substitution. `git log` is cheap and streaming, "
                    "so taking one line from it is exactly what the pipe is for."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=("Read-only: prints one commit hash from the local repository."),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="unquoted heredoc prose gets a short reason, no fabricated remediation",
                command=(
                    "false && cat >> untracked/acceptance/never-created.md <<EOF\n"
                    "the guardrail described above blocks piping straight to a pager e.g. output | tail -20\n"
                    "EOF"
                ),
                dispatch_as_bash=True,
                description=(
                    "Plan 00209 §1: a heredoc body whose PROSE contains the literal "
                    "characters of a pipe-to-pager still gets blocked, but must NOT be "
                    "run through the extra_whitelist/echd-capture template (the "
                    "field-report defect: 'the' extracted as a binary name from a "
                    "sentence) and must NOT echo the prose back. The delimiter is "
                    "UNQUOTED deliberately: Plan 00228 made a QUOTED-delimiter body "
                    "inert, so re-quoting this would assert a premise the handler can "
                    "no longer reach and the test would fail. 'false &&' short-circuits "
                    "so the heredoc write never executes even if the hook fails to block."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"does not look like a real shell command",
                ],
                safety_notes=(
                    "Safe no-op: 'false' exits 1, && short-circuits, the heredoc write "
                    "never executes."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
        # One blacklist probe per ACTIVE language: a project that filtered the
        # registry down should not be handed a playbook block for a strategy
        # its config switched off.
        for strategy in self._registry.strategies():
            tests.extend(strategy.get_acceptance_tests())
        return tests
