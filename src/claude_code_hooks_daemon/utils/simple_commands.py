"""A Bash command read as simple commands (Plan 00499 Phase 1b).

``write_protected_paths`` must know WHICH command names a protected file, not
only whether a known destructive verb does. This module reads a command line
into the simple commands it runs and answers the questions that need:

* :func:`simple_commands` -- each command's verb, past environment
  assignments, an absolute command path (``/bin/rm``) and wrappers
  (``sudo``, ``flock``, ``chronic``, ``ionice``), with its quote-removed
  operands;
* :func:`nested_command_strings` -- the code a shell is handed
  (``bash -c '...'``, ``eval ...``, ``flock FILE -c '...'``);
* :func:`brace_variants` -- the command with its brace groups spelled out;
* :func:`unroll_for_loops` -- a ``for`` loop body written out once per word.

It is a reader for a careless agent's ordinary commands, not a shell: what it
cannot read it hands back as text for the caller to judge, never as nothing.
All of it is linear in the length of the command; the only multiplication is
bounded by named constants.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.command_evasion import (
    GIT_GLOBAL_OPTIONS_TAKING_SEPARATE_VALUE,
    strip_reserved_word_prefix,
)
from claude_code_hooks_daemon.utils.heredoc_operators import substitution_end
from claude_code_hooks_daemon.utils.shell_expansion import (
    TooManyToEnumerateError,
    shell_word_spellings,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    iter_shell_words,
    known_variables,
    segment_command_chain,
    shell_word_spans,
    split_unquoted,
    strip_quoted_heredoc_bodies,
    substitute_known_variables,
)

#: Where, inside one part run after another, one simple command ends and the next
#: begins: the commands of a part form a pipeline or a group.
_PIPELINE_SEPARATORS: tuple[str, ...] = ("|", "&", "(", ")", "`")
#: The separators that run one part after another (a loop's ``do`` and ``done``
#: are parts of their own).
_SEQUENCE_SEPARATORS: tuple[str, ...] = ("&&", "||", ";", "\n")

#: ``NAME=value`` in front of a command.
_ASSIGNMENT_WORD: re.Pattern[str] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
#: A redirection operator standing alone (its target is the next word).
_REDIRECT_OPERATOR: re.Pattern[str] = re.compile(r"^[0-9]*(?:<<<|<<-?|>>|>\||&>>?|>|<)$")
#: A redirection with its target glued on (``2>/dev/null``, ``<file``).
_REDIRECT_GLUED: re.Pattern[str] = re.compile(r"^[0-9]*(?:<<<|<<-?|>>|>\||&>>?|>&?|<&?)\S")

#: Interpreters whose ``-c`` argument is shell code.
SHELL_INTERPRETERS: frozenset[str] = frozenset({"bash", "sh", "dash", "zsh", "ksh", "ash", "rbash"})
#: Commands that take shell code after ``-c`` (or ``--command``) without being a shell.
_COMMAND_STRING_VERBS: frozenset[str] = frozenset({"su", "flock", "script", "runuser"})
#: Commands that run the command named by their later operands. ``chronic rm x``
#: and ``flock l rm x`` run ``rm``; since their option grammar is not modelled
#: here, the first later word that names a command the caller knows stands for it.
TRANSPARENT_WRAPPERS: frozenset[str] = frozenset(
    {
        "flock",
        "chronic",
        "ionice",
        "doas",
        "setsid",
        "stdbuf",
        "nohup",
        "nice",
        "timeout",
        "time",
        "taskset",
        "unbuffer",
        "sudo",
        "env",
        "command",
        "exec",
        "builtin",
        "runuser",
        "su",
        "chrt",
        "strace",
    }
)

#: Shell long options that take the next word as their value (so it is not the code).
_SHELL_LONG_FLAGS_WITH_VALUE: Final[frozenset[str]] = frozenset({"--rcfile", "--init-file"})
#: Shell option letters that each take a further word, also in a cluster (``-euo pipefail``).
_SHELL_LETTERS_WITH_VALUE: Final[frozenset[str]] = frozenset("oO")
#: The words that end a shell's options.
_SHELL_OPTIONS_END: Final[frozenset[str]] = frozenset({"-", "--"})
#: ``watch`` runs its operands through ``sh -c`` every few seconds.
_WATCH: Final[str] = "watch"
#: ``watch`` options that take the next word as their value.
_WATCH_FLAGS_WITH_VALUE: Final[frozenset[str]] = frozenset({"-n", "--interval", "-w"})
_COMMAND_LONG_FLAG = "--command"
_COMMAND_LONG_FLAG_GLUED = "--command="

#: How many words a ``for`` loop is unrolled over; past it the variable stands
#: for a wildcard, which a protected-path check reads as "anything here".
MAX_LOOP_WORDS: int = 32
_WILDCARD_WORD = "*"
_GLOB_CHARS = frozenset("*?[")
_DOUBLE_QUOTE_SPECIALS = frozenset('\\"$`')
_LOOP_HEADER: re.Pattern[str] = re.compile(
    r"^\s*for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in(?:\s(.*))?$", re.DOTALL
)
_HEREDOC_OPERATOR = "<<"
_JOIN = " "


_ANSI_C_SIMPLE_ESCAPES: Final[dict[str, str]] = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
#: How many digits each numeric ANSI-C escape reads, and in which base.
_ANSI_C_NUMERIC: Final[dict[str, tuple[int, int]]] = {
    "x": (2, 16),
    "u": (4, 16),
    "U": (8, 16),
}
_OCTAL_DIGITS = "01234567"
_HEX_DIGITS = "0123456789abcdefABCDEF"
#: What stands for text the shell would decode to something that cannot be spelled
#: out (a NUL, which ends the word, or a code point past Unicode): any text.
_UNDECODABLE = "*"
_MAX_CODE_POINT = 0x10FFFF


def _ansi_c_escape(body: str, index: int) -> tuple[str, int]:
    """The text of the ANSI-C escape whose backslash is at ``index``, and where it ends.

    Text the shell would not decode to a spellable character comes back as
    :data:`_UNDECODABLE`; an escape bash does not know stays as written.
    """
    marker = body[index + 1 : index + 2]
    if marker in _ANSI_C_SIMPLE_ESCAPES:
        return _ANSI_C_SIMPLE_ESCAPES[marker], index + 2
    if marker in _OCTAL_DIGITS and marker:
        end = index + 1
        while end < len(body) and end < index + 4 and body[end] in _OCTAL_DIGITS:
            end += 1
        return _code_point(int(body[index + 1 : end], 8)), end
    if marker in _ANSI_C_NUMERIC:
        width, base = _ANSI_C_NUMERIC[marker]
        end = index + 2
        while end < len(body) and end < index + 2 + width and body[end] in _HEX_DIGITS:
            end += 1
        if end == index + 2:
            return body[index : index + 2], index + 2
        return _code_point(int(body[index + 2 : end], base)), end
    if marker == "c" and index + 2 < len(body):
        return _code_point(ord(body[index + 2]) & 0x1F), index + 3
    return body[index : index + 2], index + 2


def _code_point(value: int) -> str:
    """The character for ``value``, or :data:`_UNDECODABLE`."""
    if value == 0 or value > _MAX_CODE_POINT or 0xD800 <= value <= 0xDFFF:
        return _UNDECODABLE
    return chr(value)


def _ansi_c_span(word: str, index: int) -> tuple[str, int, bool]:
    """Decode the ``$'...'`` span whose ``$`` is at ``index``.

    Returns the text it spells, the index past its closing quote, and whether
    every escape in it was decodable.
    """
    out: list[str] = []
    cursor = index + 2
    resolved = True
    while cursor < len(word) and word[cursor] != "'":
        if word[cursor] == "\\":
            text, cursor = _ansi_c_escape(word, cursor)
            resolved = resolved and text != _UNDECODABLE
            out.append(text)
        else:
            out.append(word[cursor])
            cursor += 1
    return "".join(out), min(cursor + 1, len(word)), resolved


def _starts_ansi_c(word: str, index: int) -> bool:
    return word.startswith("$'", index)


def unquote(word: str) -> str:
    """``word`` after quote and backslash removal; an expansion stays as written.

    ``"$X/y"`` is ``$X/y``: the caller judges what an unexpanded name could be.
    An ANSI-C span (``$'.env\\x2elocal'``) is decoded to the name it spells; an
    escape that cannot be decoded reads as a wildcard, so it is judged as any name.
    """
    out: list[str] = []
    index = 0
    length = len(word)
    while index < length:
        char = word[index]
        if _starts_ansi_c(word, index):
            text, index, _resolved = _ansi_c_span(word, index)
            out.append(text)
        elif word.startswith('$"', index):
            index += 1
        elif char == "\\":
            out.append(word[index + 1 : index + 2])
            index += 2
        elif char == "'":
            end = word.find("'", index + 1)
            if end == -1:
                out.append(word[index + 1 :])
                break
            out.append(word[index + 1 : end])
            index = end + 1
        elif char == '"':
            index += 1
            while index < length and word[index] != '"':
                if word[index] == "\\" and word[index + 1 : index + 2] in {'"', "$", "`", "\\"}:
                    index += 1
                out.append(word[index])
                index += 1
            index += 1
        else:
            out.append(char)
            index += 1
    return "".join(out)


def has_unquoted_glob(word: str) -> bool:
    """Does the shell-spelled ``word`` hold a glob character outside quotes and
    backslash escapes, one the shell may expand? ``'.x*'`` does not; ``.x*`` does."""
    return any(char in _GLOB_CHARS for char in _unquoted_text(word))


def _unquoted_text(word: str) -> str:
    """``word`` with quoted spans and escaped characters removed."""
    out: list[str] = []
    quote = ""
    index = 0
    while index < len(word):
        char = word[index]
        if not quote and _starts_ansi_c(word, index):
            _text, index, resolved = _ansi_c_span(word, index)
            if not resolved:
                out.append(_UNDECODABLE)
            continue
        if char == "\\" and quote != "'":
            index += 2
            continue
        if quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _basename(word: str) -> str:
    return unquote(word).rsplit("/", 1)[-1]


@dataclass(frozen=True)
class SimpleCommand:
    """One simple command: the verb it runs and the words after it.

    Attributes:
        verb: Basename of the command that runs, past assignments, an absolute
            path and wrappers.
        words: The verb's own word and the operands after it, as written.
        operands: ``words`` after the verb, quote-removed, known variables substituted.
        reread: The verb was found behind a path or a wrapper, so a scan that
            read the line as written may not have seen it.
    """

    verb: str
    words: tuple[str, ...]
    operands: tuple[str, ...]
    reread: bool
    group: int = 0

    @property
    def text(self) -> str:
        """The command from its verb on, the verb reduced to its basename."""
        return text_from(self.words, 0)

    @property
    def file_operand_words(self) -> tuple[tuple[str, str], ...]:
        """``(operand, word as written)`` pairs, without redirections and their targets."""
        kept: list[tuple[str, str]] = []
        skip_next = False
        for operand, raw in zip(self.operands, self.words[1:], strict=True):
            if skip_next:
                skip_next = False
            elif _REDIRECT_OPERATOR.match(raw):
                skip_next = True
            elif not _REDIRECT_GLUED.match(raw):
                kept.append((operand, raw))
        return tuple(kept)

    @property
    def file_operands(self) -> tuple[str, ...]:
        """``operands`` without redirections and their targets."""
        return tuple(operand for operand, _raw in self.file_operand_words)


def text_from(words: tuple[str, ...], start: int) -> str:
    """``words[start:]`` as a command, its first word reduced to the basename."""
    if start >= len(words):
        return ""
    return _JOIN.join([_basename(words[start]), *words[start + 1 :]])


def _words_of(segment: str) -> list[str]:
    """The words of ``segment`` up to the first whose extent a substitution hides."""
    words: list[str] = []
    for word in iter_shell_words(segment):
        if word is None:
            break
        words.append(word)
    return words


def _verb_index(words: list[str], known: frozenset[str]) -> int:
    """Where, among ``words``, the command the leading wrappers run sits."""
    chain = segment_command_chain(_JOIN.join(words))
    index = 0
    if chain:
        final = chain[-1].rsplit("/", 1)[-1]
        index = next(
            (i for i in range(len(chain) - 1, len(words)) if _basename(words[i]) == final), 0
        )
    verb = _basename(words[index])
    if verb in TRANSPARENT_WRAPPERS and verb not in known:
        later = next(
            (i for i in range(index + 1, len(words)) if _basename(words[i]) in known), None
        )
        if later is not None:
            return later
    return index


def command_verb_index(words: list[str], known: frozenset[str]) -> int:
    """Where, among ``words``, the command behind any leading wrappers sits.

    The wrapper reading :func:`simple_commands` uses, for a caller that already holds the
    words of one command (``sudo rm -rf x`` is 1, ``timeout 5 rm x`` is 2).
    """
    return _verb_index(words, known)


def simple_commands(
    command: str, *, known_verbs: frozenset[str], lift: bool = False
) -> list[SimpleCommand]:
    """Every simple command ``command`` runs.

    Args:
        command: The Bash command line.
        known_verbs: Commands the caller has a rule for. Behind a wrapper this
            module does not know the grammar of, the first later word naming one
            of them is taken to be the command the wrapper runs.
        lift: Read each closed command substitution as one opaque word with its
            body as commands of their own. False (the default) splits at the
            substitution as written. The lifted view is an extra judgement: a
            caller asking for it judges the unlifted view too.

    Returns:
        The commands in order. A part that only sets variables runs nothing and
        is not returned. A quoted-delimiter heredoc body fed to a data sink is
        data, not commands; one fed to a shell is read as commands.
    """
    text = strip_quoted_heredoc_bodies(command)
    if lift:
        text = lift_substitutions(text)
    known = known_variables(command)
    found: list[SimpleCommand] = []
    segments = [
        (group, segment)
        for group, part in enumerate(split_unquoted(text, _SEQUENCE_SEPARATORS))
        for segment in split_unquoted(part, _PIPELINE_SEPARATORS)
    ]
    for group, segment in segments:
        words = _words_of(strip_reserved_word_prefix(segment))
        start = next((i for i, w in enumerate(words) if not _ASSIGNMENT_WORD.match(w)), len(words))
        if start == len(words):
            continue
        words = [_substituted(word, known) for word in words[start:]]
        index = _verb_index(words, known_verbs)
        verb = _basename(words[index])
        words = words[index:]
        found.append(
            SimpleCommand(
                verb=verb,
                words=tuple(words),
                operands=tuple(unquote(word) for word in words[1:]),
                reread=index > 0 or unquote(words[0]) != verb,
                group=group,
            )
        )
    return found


#: Stands for a closed command substitution once its body is lifted out: one
#: opaque word that names nothing.
_SUBSTITUTION_WORD: Final[str] = "__substitution__"
#: Bounds how many substitutions are lifted, so the work stays linear.
_MAX_LIFTED_SUBSTITUTIONS: Final[int] = 256


#: Deepest nesting of substitutions that is lifted; past it nothing is lifted.
_MAX_LIFT_DEPTH: Final[int] = 32


def lift_substitutions(text: str) -> str:
    """``text`` with each closed ``$(...)`` and backtick pair made one opaque word.

    Splitting at the parentheses would cut ``rm $(echo x) kit/file`` into
    ``rm $``, ``echo x`` and a command named ``kit/file``, so the operand after
    the substitution was never judged as one (#982). The outer command keeps its
    words, and each body follows on a line of its own, so it is read as commands
    too. A substitution whose end cannot be found is left as written, and so is
    everything after it. Past :data:`_MAX_LIFT_DEPTH` levels, or
    :data:`_MAX_LIFTED_SUBSTITUTIONS` substitutions, ``text`` comes back unchanged.

    This is an extra view: a caller judges it IN ADDITION to the unlifted split,
    never instead of it, because the placeholder hides what a body would print.
    """
    budget = [_MAX_LIFTED_SUBSTITUTIONS]
    lines: list[str] = []
    pending: list[tuple[str, int]] = [(text, 0)]
    while pending:
        current, depth = pending.pop(0)
        outer, bodies = _lift_one_level(current, budget)
        lines.append(outer)
        if bodies and depth >= _MAX_LIFT_DEPTH:
            return text
        pending.extend((body, depth + 1) for body in bodies)
    return "\n".join(lines) if len(lines) > 1 else text


def _lift_one_level(text: str, budget: list[int]) -> tuple[str, list[str]]:
    """``text`` with its outermost closed substitutions made words, and their bodies."""
    bodies: list[str] = []
    outer: list[str] = []
    index = copied = 0
    quote = ""
    length = len(text)
    while index < length and budget[0] > 0:
        char = text[index]
        if char == "\\" and quote != "'":
            index += 2
            continue
        if char in "'\"" and quote in ("", char):
            quote = "" if quote else char
        elif quote != "'" and char == "$" and text.startswith("(", index + 1):
            if text.startswith("(", index + 2):
                index += 1
                continue
            end = substitution_end(text, index + 1)
            if end is None:
                break
            outer.extend((text[copied:index], _SUBSTITUTION_WORD))
            bodies.append(text[index + 2 : end - 1])
            budget[0] -= 1
            index = copied = end
            continue
        elif quote != "'" and char == "`":
            end = _closing_backtick(text, index)
            if end is None:
                break
            outer.extend((text[copied:index], _SUBSTITUTION_WORD))
            bodies.append(text[index + 1 : end])
            budget[0] -= 1
            index = copied = end + 1
            continue
        index += 1
    outer.append(text[copied:])
    return "".join(outer), bodies


def _closing_backtick(text: str, start: int) -> int | None:
    """Where the backtick that closes the one at ``start`` is, else None."""
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] == "`":
            return index
        else:
            index += 1
    return None


def _substituted(word: str, known: dict[str, str]) -> str:
    """``word`` with the variables the command sets spelled out, else as written."""
    if not known or "$" not in word:
        return word
    replaced = substitute_known_variables(word, known)
    return word if replaced is None else replaced


def _is_command_flag(operand: str) -> bool:
    """``-c``, a cluster holding it (``-lc``) or ``--command``."""
    if operand == _COMMAND_LONG_FLAG:
        return True
    return operand.startswith("-") and not operand.startswith("--") and "c" in operand[1:]


def _code_after_command_flag(operands: tuple[str, ...]) -> list[str]:
    """The code word after the first ``-c`` / ``--command`` among ``operands``."""
    for position, operand in enumerate(operands):
        if operand.startswith(_COMMAND_LONG_FLAG_GLUED):
            return [operand[len(_COMMAND_LONG_FLAG_GLUED) :]]
        if _is_command_flag(operand):
            return [operands[position + 1]] if position + 1 < len(operands) else []
    return []


def _shell_code(operands: tuple[str, ...]) -> list[str]:
    """The code a shell is handed: with ``-c`` among its options, the first word after ALL of
    them (``bash -c -x CODE``, ``bash -euo pipefail -c CODE``); none when it runs a script."""
    position = 0
    command_flag = False
    while position < len(operands):
        operand = operands[position]
        if operand.startswith(_COMMAND_LONG_FLAG_GLUED):
            return _code_after_command_flag(operands[position:])
        if not operand.startswith(("-", "+")):
            break
        position += 1
        if operand in _SHELL_OPTIONS_END:
            break
        command_flag = command_flag or _is_command_flag(operand)
        if operand.startswith("--"):
            position += operand in _SHELL_LONG_FLAGS_WITH_VALUE
        else:
            position += sum(letter in _SHELL_LETTERS_WITH_VALUE for letter in operand[1:])
    return [operands[position]] if command_flag and position < len(operands) else []


def nested_command_strings(command: SimpleCommand) -> list[str]:
    """The shell code ``command`` hands to a shell to run, if any.

    ``bash -c CODE``, ``sh -lc CODE``, ``eval ARGS...`` (joined by spaces, as
    ``eval`` does), and ``-c CODE`` after ``su``, ``flock`` and the like.
    """
    if command.verb == "eval":
        return [_JOIN.join(command.operands)] if command.operands else []
    if command.verb in SHELL_INTERPRETERS:
        return _shell_code(command.operands)
    if command.verb in _COMMAND_STRING_VERBS:
        return _code_after_command_flag(command.operands)
    if command.verb == _WATCH:
        return _watch_code(command.operands)
    return []


def _watch_code(operands: tuple[str, ...]) -> list[str]:
    """The command ``watch`` runs, which it hands to ``sh -c`` as the joined operands."""
    position = 0
    while position < len(operands) and operands[position].startswith("-"):
        flag = operands[position]
        takes_value = flag in _WATCH_FLAGS_WITH_VALUE
        position += 2 if takes_value else 1
    rest = operands[position:]
    return [_JOIN.join(rest)] if rest else []


def substitution_bodies(text: str) -> list[str]:
    """The body of each outermost ``$(...)``, backtick pair, ``<(...)`` and ``>(...)`` in ``text``.

    Each body is code the shell runs, so a caller reads it as commands of its own, as it
    reads a ``bash -c`` body. A ``<(``/``>(`` inside quotes is text, as is anything in single
    quotes; ``$((...))`` is arithmetic, whose own substitutions are still found. A
    substitution whose end cannot be found ends the scan.
    """
    bodies: list[str] = []
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 2
            continue
        if char in "'\"" and quote in ("", char):
            quote = "" if quote else char
        elif quote != "'" and char == "$" and text.startswith("(", index + 1):
            if text.startswith("(", index + 2):
                index += 1
                continue
            end = substitution_end(text, index + 1)
            if end is None:
                break
            bodies.append(text[index + 2 : end - 1])
            index = end
            continue
        elif not quote and char in "<>" and text.startswith("(", index + 1):
            end = substitution_end(text, index + 1)
            if end is None:
                break
            bodies.append(text[index + 2 : end - 1])
            index = end
            continue
        elif quote != "'" and char == "`":
            end = _closing_backtick(text, index)
            if end is None:
                break
            bodies.append(text[index + 1 : end])
            index = end + 1
            continue
        index += 1
    return bodies


def git_subcommand(command: SimpleCommand) -> str | None:
    """The subcommand of a ``git`` command, past its global options."""
    operands = command.operands
    index = 0
    while index < len(operands):
        operand = operands[index]
        if operand in GIT_GLOBAL_OPTIONS_TAKING_SEPARATE_VALUE:
            index += 2
        elif operand.startswith("-"):
            index += 1
        else:
            return operand
    return None


# ----------------------------------------------------------------------
# Brace groups
# ----------------------------------------------------------------------

_Group = tuple[int, int, list[str]]
#: A brace holding a comma or a sequence: the shape that could be a group.
_MAYBE_GROUP: re.Pattern[str] = re.compile(r"\{[^{}]*(?:,|\.\.)")


def brace_variants(command: str) -> Iterator[str]:
    """``command`` with its brace groups spelled out.

    The first variant holds every spelling of every group as separate words, so
    a verb taking any number of operands (``rm a.{x,y}``) is seen with each.
    One more variant per spelling index puts the i-th spelling of every group in
    place, so a verb whose LAST operand is its destination (``cp s a.{x,y}``)
    is seen with each. A command with no group is its own only variant.

    Raises:
        TooManyToEnumerateError: A group has more spellings than the cap, nests
            deeper than it, or sits where the words cannot be told apart (after
            a substitution whose extent is hidden). The caller fails closed.
    """
    spans = shell_word_spans(command)
    covered = spans[-1][1] if spans else 0
    if _MAYBE_GROUP.search(command, covered):
        raise TooManyToEnumerateError("a brace group follows text whose words cannot be split")
    groups: list[_Group] = []
    for start, end in spans:
        word = command[start:end]
        if "{" not in word:
            continue
        spellings = list(dict.fromkeys(shell_word_spellings(word)))
        if spellings and spellings != [unquote(word)]:
            groups.append((start, end, spellings))
    if not groups:
        yield command
        return
    yield _respelled(command, groups, None)
    for index in range(max(len(spellings) for _start, _end, spellings in groups)):
        yield _respelled(command, groups, index)


def _respelled(command: str, groups: list[_Group], index: int | None) -> str:
    """``command`` with each group's word replaced by all its spellings
    (``index`` None) or by the one at ``index`` (the last, for a shorter group)."""
    pieces: list[str] = []
    copied_to = 0
    for start, end, spellings in groups:
        pieces.append(command[copied_to:start])
        pieces.append(
            _JOIN.join(spellings) if index is None else spellings[min(index, len(spellings) - 1)]
        )
        copied_to = end
    pieces.append(command[copied_to:])
    return "".join(pieces)


# ----------------------------------------------------------------------
# for loops
# ----------------------------------------------------------------------


def _loop_words(listing: str) -> list[str]:
    """The words a ``for`` loop runs over: at most :data:`MAX_LOOP_WORDS`, plus a
    wildcard when the list is longer or holds a substitution that cannot be read."""
    found = list(iter_shell_words(listing))
    unreadable = None in found
    words = [word for word in found if word is not None]
    if len(words) > MAX_LOOP_WORDS:
        words, unreadable = words[:MAX_LOOP_WORDS], True
    return [*words, _WILDCARD_WORD] if unreadable else words


def _in_double_quotes(word: str) -> str:
    """The value of the shell-spelled ``word`` written to sit inside a double-quoted
    string: the characters the shell would expand are escaped, and a glob character
    steps out of the quotes so it still stands for a pattern."""
    pieces: list[str] = []
    for char in unquote(word):
        if char in _DOUBLE_QUOTE_SPECIALS:
            pieces.append("\\" + char)
        elif char in _GLOB_CHARS:
            pieces.append(f'"{char}"')
        else:
            pieces.append(char)
    return "".join(pieces)


def _spelled(part: str, word: str, reference: re.Pattern[str]) -> str:
    """``part`` with each ``$VAR`` / ``${VAR}`` it expands replaced by ``word``
    (a word as the loop header spells it, quotes and all).

    Only the reference is replaced; the quote characters around it are kept so
    they stay balanced. A reference inside single quotes is literal text and is
    left alone. A double-quoted word that is only the reference (``"$f"``) loses
    its quotes, since the shell splits and globs the expansion's result.
    """
    out: list[str] = []
    copied_to = 0
    quote = ""
    quote_start = -1
    index = 0
    while index < len(part):
        char = part[index]
        if char == "\\" and quote != "'":
            index += 2
        elif quote == char:
            quote = ""
            index += 1
        elif not quote and char in "'\"":
            quote, quote_start = char, index
            index += 1
        elif char == "$" and quote != "'" and (match := reference.match(part, index)):
            end = match.end()
            if quote == '"' and quote_start == index - 1 and part[end : end + 1] == '"':
                out.extend((part[copied_to:quote_start], word))
                copied_to, quote, index = end + 1, "", end + 1
                continue
            replacement = _in_double_quotes(word) if quote else word
            out.extend((part[copied_to:index], replacement))
            copied_to = index = end
        else:
            index += 1
    out.append(part[copied_to:])
    return "".join(out)


def _unrolled(variable: str, words: list[str], body: list[str]) -> list[str]:
    reference = re.compile(rf"\$(?:\{{{variable}\}}|{variable}(?![A-Za-z0-9_]))")
    return [_spelled(part, word, reference) for word in words for part in body]


def unroll_for_loops(command: str) -> str:
    """``command`` with each ``for VAR in WORDS; do BODY; done`` written out per word.

    A command holding a heredoc is returned unchanged: its lines are not parts.
    A loop nested in a loop keeps its inner header as it is.
    """
    if "for" not in command or _HEREDOC_OPERATOR in command:
        return command
    parts = split_unquoted(command, _SEQUENCE_SEPARATORS)
    if not any(_LOOP_HEADER.match(part) for part in parts):
        return command
    out: list[str] = []
    variable = ""
    words: list[str] = []
    body: list[str] = []
    depth = 0
    in_loop = False
    for part in parts:
        stripped = part.strip()
        header = _LOOP_HEADER.match(stripped)
        if not in_loop:
            if header is None:
                out.append(part)
                continue
            variable, in_loop, body, depth = header.group(1), True, [], 0
            words = _loop_words(header.group(2) or "")
        elif header is not None:
            depth += 1
            body.append(part)
        elif stripped == "done" and depth > 0:
            depth -= 1
            body.append(part)
        elif stripped == "done":
            out.extend(_unrolled(variable, words, body))
            in_loop = False
        elif stripped != "do":
            body.append(strip_reserved_word_prefix(part))
    if in_loop:
        out.extend(_unrolled(variable, words, body))
    return "; ".join(part for part in out if part.strip())
