"""Which glob characters of an ``awk`` program in a command are its own operators.

Bash hands a program in single quotes on as written, so a ``?`` or ``*`` in its code chooses or
multiplies and names no file. A text the program holds may be printed and expanded later, so
what stands in a string stays judged. The answer relaxes a guard: a program with anything that
could hide where a string begins (a regular expression, a comment, an escape), or that can
print its own text, has no such character.
"""

import re
from collections.abc import Iterator
from typing import Final

_GLOB_CHARACTERS: Final = frozenset("*?[")
_AWK: Final = "awk"
#: An ``awk`` command where a command may stand, with its ``-F`` and ``-v`` options and the
#: program in single quotes. The number of options is bounded, so a long line costs its length.
_PROGRAM: Final = re.compile(
    r"(?:\A|[;|&(\n`]|\b(?:if|while|until|then|do|else)(?=[ \t])|[!{](?=[ \t]))[ \t]*"
    r"(?:/[\w./-]*/)?[gmn]?awk"
    r"(?:[ \t]+-[Fv][ \t]*(?:'[^']*'|\"[^\"]*\"|[^\s'\"])+){0,8}"
    r"[ \t]+'(?P<program>[^']*)'"
)
#: What a program is read by, from its start: a string, a word a regular expression may follow,
#: a division, whatever ends the reading, and an operator that looks like a glob.
_PIECE: Final = re.compile(
    r"(?P<string>\"(?:[^\"\\\n]|\\.)*\")"
    r"|(?P<unread>\b(?:print|printf|return|exit|in|else|do|case)[ \t]*/)"
    r"|(?P<division>[\w)\]][ \t]*/)"
    r"|(?P<unknown>[/#\\\"@])"
    r"|(?P<operator>[*?\[])"
)
#: What gives a program its own text.
_OWN_TEXT: Final = ("PROCINFO", "SYMTAB")
_SUBSTITUTIONS: Final = ("$(", "`")
#: One piece of a shell text: a text in single quotes, one in double quotes, an escape.
_QUOTED: Final = re.compile(r"\$?'(?P<single>[^']*)'|\"(?:[^\"\\]|\\.)*\"|\\.", re.DOTALL)
#: A rule of a plain program: a regular expression that chooses, an action, or both. An action
#: with a slash, a comment, an escape, a brace, a pipe or a redirect of its own is not plain,
#: and neither is an expression with a slash of its own.
_PLAIN_RULE: Final = re.compile(
    r"[\s;]*"
    r"(?P<choice>/(?:[^/\\\n\[]|\\[^/\n]|\[\^?[^\]\[/\\\n]+\])+/[ \t]*)?"
    r"(?P<action>\{(?:\"(?:[^\"\\\n]|\\.)*\"|[^{}\"/#\\|>])*\})?"
)
_RULE_END: Final = re.compile(r"[ \t]*(?:[;\n]|\Z)")
_NOTHING_MORE: Final = re.compile(r"[\s;]*\Z")
_PIPE_OR_REDIRECT: Final = str.maketrans("|>", "  ")


def awk_code_offsets(command: str) -> Iterator[int]:
    """The offset in ``command`` of each glob character that is an operator of ``awk``."""
    if _AWK not in command or _GLOB_CHARACTERS.isdisjoint(command):
        return
    for found in _PROGRAM.finditer(command):
        start, end = found.span("program")
        line = command[command.rfind("\n", 0, start) + 1 : start - 1]
        if _is_inside_double_quotes(line):
            continue
        for offset in _operators(command[start:end]):
            yield start + offset


def without_choosing_bars(text: str) -> str:
    """``text`` with each ``|`` and ``>`` blanked that is part of a rule's regular expression.

    Such a character separates alternatives or is matched, and never pipes or redirects. It is
    blanked only in a program in single quotes that is plain from its first rule to its last.
    """
    if "|" not in text and ">" not in text:
        return text
    parts: list[str] = []
    read_up_to = 0
    for quoted in _QUOTED.finditer(text):
        start, end = quoted.span("single")
        if start < 0 or text[quoted.start()] == "$":
            continue
        for first, last in _choices(text[start:end]):
            choice = text[start + first : start + last]
            parts += [text[read_up_to : start + first], choice.translate(_PIPE_OR_REDIRECT)]
            read_up_to = start + last
    return "".join([*parts, text[read_up_to:]])


def _choices(program: str) -> list[tuple[int, int]]:
    """Where the regular expressions that choose a rule of ``program`` stand, if it is plain."""
    choices: list[tuple[int, int]] = []
    at = 0
    while _NOTHING_MORE.match(program, at) is None:
        rule = _PLAIN_RULE.match(program, at)
        if rule is None or (rule["choice"] is None and rule["action"] is None):
            return []
        at = rule.end()
        if rule["choice"] is not None:
            if rule["action"] is None and _RULE_END.match(program, at) is None:
                return []
            choices.append(rule.span("choice"))
    return choices


def _operators(program: str) -> list[int]:
    """Where the operators of ``program`` that look like a glob stand, if it can be read."""
    if any(name in program for name in _OWN_TEXT):
        return []
    offsets: list[int] = []
    for piece in _PIECE.finditer(program):
        if piece.lastgroup in ("unread", "unknown"):
            return []
        if piece.lastgroup == "operator":
            offsets.append(piece.start())
    return offsets


def _is_inside_double_quotes(before: str) -> bool:
    """Whether the text ``before`` a program leaves a double quote open that holds plain text."""
    *_, last = before.rpartition('"')
    is_open = before.count('"') % 2 == 1
    return is_open and not any(opener in last for opener in _SUBSTITUTIONS)
