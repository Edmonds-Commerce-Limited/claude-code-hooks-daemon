"""Which quoted parts of a shell script are only compared with text, so name no file (GitHub #737).

``grep -q 'err.*token' "$out"`` searches for its pattern and ``[[ $out == *"token"* ]]`` matches a
string: neither opens a file called that. :func:`text_blanked` takes such text out of a script
before the script is judged. The answer relaxes a guard, so each form is one the reader places in
full:

* the pattern of a ``grep``, ``egrep``, ``fgrep`` or ``git grep`` command, quoted as one word in
  which bash expands nothing, where every option is known. Either the ``grep`` prints no text of
  a file (``-q``, ``-c``), or the script reads no command's output again: it holds no
  substitution, no redirection to a file, and no pipe but into a ``head``, ``tail``, ``wc`` or
  ``awk`` that prints lines by their number. A script that gives ``grep`` another meaning, a
  ``grep`` outside the system's directories and the words of an array are not looked at;
* a word after ``==`` or ``!=`` inside ``[[ ]]`` that begins or ends with an unquoted ``*``. A
  whole name (``[[ $file == name ]]``) picks a file out, so it stays judged;
* a word inside ``[[ ]]`` or of a ``case`` arm that begins with ``.*``, and such a text in a
  variable that is used in these places only (GitHub #1202).

:func:`unrunnable_text_spans` answers a smaller question: which quoted texts cannot be a command
some program runs, so that a ``*`` in one is no glob. The text is a whole word, its command neither
joins its words nor runs them, and what the command prints is not read again.

Known limits: a loop that tests each file's name with such a pattern and then reads the file
through its variable is not refused for the pattern; an unknown helper is taken to use its words
as text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import pairwise
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.grep_option_grammar import grammar_for, parse_arguments
from claude_code_hooks_daemon.utils.operand_rereads import names_earlier_text
from claude_code_hooks_daemon.utils.shell_segmentation import (
    mask_quoted,
    resolve_shell_word,
    segment_command_word,
    shell_word_spans,
    split_unquoted_spans,
)
from claude_code_hooks_daemon.utils.simple_commands import SHELL_INTERPRETERS
from claude_code_hooks_daemon.utils.string_pattern_spans import string_pattern_spans

_GREP: Final = "grep"
_SEARCHES: Final = frozenset({_GREP, "egrep", "fgrep"})
#: Where a command named by its path is the system's own.
_SYSTEM_DIRECTORIES: Final = frozenset({"", "/bin", "/usr/bin"})
#: What gives the name ``grep`` another meaning.
_RENAMES_GREP: Final = re.compile(
    r"\b[ef]?grep\s*\(\s*\)|\bfunction\s+[ef]?grep\b|\balias\b|\bhash\s+-"
)
_RENAMES_GIT: Final = re.compile(r"\bgit\s*\(\s*\)|\bfunction\s+git\b")
_GIT: Final = "git"
_GIT_FLAGS: Final = frozenset({"--no-pager", "-P"})
_GIT_FOLDER: Final = "-C"
_GIT_SETTING: Final = "-c"
#: A setting that names no program.
_HARMLESS_SETTING: Final = re.compile(
    r"(?:color\.\w+|core\.quotepath|grep\.(?:linenumber|column|fullname|patterntype))=[\w.-]*",
    re.IGNORECASE,
)
#: One variable in double quotes: one word, whatever it holds.
_ONE_VALUE: Final = re.compile(r'"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\}|\d)"')
#: Options with which ``git grep`` starts a program.
_GIT_STARTS_A_PROGRAM: Final = frozenset({"-O", "--open-files-in-pager", "--textconv"})
_LINE_NUMBER: Final = r"NR[ ]*(?:[<>]=?|==)[ ]*\d+"
#: A stage of a pipe that prints lines of its input and reads nothing else.
_PRINTING_STAGE: Final = re.compile(
    r"\s*(?:"
    r"(?:head|tail)(?:[ \t]+-(?:\d+|[nc][ \t]*[+-]?\d+))*"
    r"|wc(?:[ \t]+-[clmwL]+)*"
    rf"|[gmn]?awk[ \t]+'[ ]*{_LINE_NUMBER}(?:[ ]*&&[ ]*{_LINE_NUMBER})*"
    r"[ ]*(?:\{[ ]*print(?:[ ]+\$0)?[ ]*;?[ ]*\}[ ]*)?'"
    r")\s*"
)
_RENAMES_A_STAGE: Final = re.compile(
    r"\b(?:head|tail|wc|[gmn]?awk)\s*\(\s*\)|\bfunction\s+(?:head|tail|wc|[gmn]?awk)\b"
)
_SEPARATORS: Final = ("&&", "||", ";", "|", "&", "\n")
_PIPE: Final = "|"
_EITHER: Final = "||"
_PATTERN_OPTIONS: Final = frozenset({"-e", "--regexp"})
#: Options with which ``grep`` prints no text of a file.
_PRINTS_NO_TEXT: Final = frozenset({"-q", "-c", "--quiet", "--silent", "--count"})
#: One quoted word bash passes on as it is written.
_LITERAL_WORD: Final = re.compile(r"'[^']*'|\"(?:[^\"$`\\]|\\[^\n])*\"")
#: What blanked text is replaced with; offsets and line numbers are kept.
_BLANK: Final = "_"
_COMPARISONS: Final = ("==", "!=")
_STAR: Final = "*"
#: How a regular expression for "anything, then" begins. As a glob it reaches any hidden file.
_ANYTHING: Final = ".*"
_QUOTES: Final = "'\""
#: A command that keeps such a text in a variable of this shell and does nothing else.
_KEEPS_EXPRESSION: Final = re.compile(
    r"(?:^|(?<=[\s;{]))(?:(?:local|readonly|declare|typeset)[ \t]+)?(?P<name>[A-Za-z_]\w*)="
    r"(?P<text>'\.\*[^'\n]*'|\"\.\*[^\"$`\\\n]*\")(?=[ \t]*(?:[;\n]|\Z))",
    re.MULTILINE,
)
#: What hands a variable on without writing ``$name``: to another program, by its name in
#: another variable, or to a file that runs in this shell.
_HANDS_ON_UNNAMED: Final = re.compile(
    r"\$\{!|\bexport\b|\ballexport\b|\bset[ \t]+-\w*a|\b(?:local|declare|typeset)[ \t]+-"
    r"|(?:^|(?<=[\s;&|({]))\.[ \t]",
    re.MULTILINE,
)
_FUNCTION_OPENS: Final = re.compile(
    r"\s*(?:function\s+[\w-]+\s*(?:\(\s*\))?|[\w-]+\s*\(\s*\))\s*\{\s"
)
#: What bash still computes inside double quotes.
_COMPUTED: Final = re.compile(r"[$`]")

#: A ``#`` that may begin no comment, and a here-document: the quotes there are not certain.
_UNCERTAIN_QUOTES: Final = re.compile(r"\$\{[^}\n]{0,200}\s#|\\\s#|(?<!<)<<(?!<)")
_COMMENT: Final = re.compile(r"(?:(?<=[\s;&|()])|\A)#[^\n]*")
#: What must not be read as the shell's own inside a comment.
_QUOTING: Final = re.compile(r"['\"\\()]")
_ARRAY_OPENS: Final = re.compile(r"\w\+?=\(")
_BRACKETS: Final = {"(": 1, ")": -1}
_BACKTICK: Final = "`"
_REDIRECTS: Final = ">"
#: A redirection that keeps no text: to another descriptor, or to the null device.
_KEEPS_NOTHING: Final = re.compile(r"\d*>&\d(?![\w./-])|(?:\d*|&)>>?[ \t]*/dev/null(?![\w./-])")
#: What puts a command's output where something can read it again.
_SUBSTITUTES: Final = re.compile(r"\$\(|`")
_PASSES_ON: Final = re.compile(r"(?<!\|)\|(?!\|)|[<>]\(|>|\bcoproc\b")
#: A pipe that takes what a whole group of commands prints.
_GROUP_PASSES_ON: Final = re.compile(r"(?:[})]|\b(?:done|fi|esac)\b)[^;\n|]{0,200}\|(?!\|)")
_ALL_OUTPUT_MOVES: Final = re.compile(r"\bexec\b[^;\n]{0,200}>|\bcoproc\b")

#: A word that is one quoted text and nothing beside it.
_ONE_QUOTED_TEXT: Final = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.DOTALL)
_ASSIGNS: Final = re.compile(r"[A-Za-z_]\w*\+?=")
_RUNS_TEXT: Final = "|".join(
    [*sorted(SHELL_INTERPRETERS), "eval", "ssh", "watch", "xargs", "parallel", "source", "trap"]
)
#: Commands that join their words, or run them as a command or a program.
_RUNS_ITS_WORDS: Final = re.compile(
    rf"{_RUNS_TEXT}|exec|su|\.|g?make|find|env|script|flock|node|deno|bun|php|[gmn]?awk"
    r"|(?:python|pypy|perl|ruby|lua)[\d.]*"
)
#: A command through which an assigned text may still be run.
_MAY_RUN_A_VALUE: Final = re.compile(rf"(?<![\w-])(?:{_RUNS_TEXT})(?![\w-])")
_PRINTS_ITS_WORDS: Final = frozenset({"printf", "echo", "print"})
#: Its first word names no command: the text begins with a pipe, or the word ends with a colon.
_NO_COMMAND: Final = re.compile(r"[ \t]*(?:\|(?!\|)|[A-Za-z_][\w.-]*:[ \t])")
#: What could begin another command further on.
_NEXT_COMMAND: Final = re.compile(r"[;&\n`]|\$\(|\|[ \t|&]|[<>]\(")


class _Code(NamedTuple):
    """A script without its quoted text, offsets kept."""

    text: str
    #: The same with what bash expands inside double quotes.
    expanded: str
    #: Whether every quote was placed; where not, both texts are the script as written.
    certain: bool


def text_blanked(script: str) -> str:
    """``script`` with the text it only compares replaced, each character by one stand-in."""
    if names_earlier_text(script):
        return script
    out = list(script)
    for start, end in (*_searched_for(script), *_matched(script), *_kept_to_match(script)):
        out[start:end] = [char if char == "\n" else _BLANK for char in script[start:end]]
    return "".join(out)


def _code_of(script: str) -> _Code:
    if _UNCERTAIN_QUOTES.search(script) is not None:
        return _Code(script, script, certain=False)
    # Only the quoting of a comment goes: what else stands in one still counts, so a ``#`` that
    # begins no comment hides nothing.
    plain = "".join(_without_quoting_in_comment(script[start:end]) for start, end in _lines(script))
    return _Code(
        mask_quoted(plain, keep_double=False), mask_quoted(plain, keep_double=True), certain=True
    )


def _lines(script: str) -> list[tuple[int, int]]:
    """Each line of ``script`` with its newline; a quoted newline ends none."""
    ends = [end for _, end in split_unquoted_spans(script, ("\n",), comments_end_at_newline=True)]
    bounds = [0, *(min(end + 1, len(script)) for end in ends), len(script)]
    return list(pairwise(bounds))


def _without_quoting_in_comment(line: str) -> str:
    comment = _COMMENT.search(mask_quoted(line, keep_double=False))
    if comment is None:
        return line
    return line[: comment.start()] + _QUOTING.sub(" ", line[comment.start() :])


def _output_is_read_again(code: _Code) -> bool:
    """Whether something in the script may read what one of its commands prints."""
    if _SUBSTITUTES.search(code.expanded) is not None:
        return True
    return _PASSES_ON.search(_KEEPS_NOTHING.sub("", code.text)) is not None


def _without_printing_stages(script: str, code: _Code) -> _Code:
    """``code`` without each pipe into a stage that only prints what it is given."""
    if not code.certain or _RENAMES_A_STAGE.search(script) is not None:
        return code
    text = list(code.text)
    for start, end in split_unquoted_spans(script, _SEPARATORS):
        piped = script.endswith(_PIPE, 0, start) and not script.endswith(_EITHER, 0, start)
        if piped and _PRINTING_STAGE.fullmatch(_KEEPS_NOTHING.sub("", script[start:end])):
            text[start - 1] = " "
    return code._replace(text="".join(text))


def _array_spans(code: _Code) -> list[tuple[int, int]]:
    """Each ``name=( ... )``, up to the end of the script where its end is not certain."""
    spans: list[tuple[int, int]] = []
    opened = _ARRAY_OPENS.search(code.text)
    while opened is not None:
        at = opened.end() if code.certain else len(code.text)
        depth = 1
        while at < len(code.text) and depth:
            depth += _BRACKETS.get(code.text[at], 0)
            at += 1
        spans.append((opened.start(), at))
        opened = _ARRAY_OPENS.search(code.text, at)
    return spans


def _is_inside(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(opened < end and start < closed for opened, closed in spans)


def searched_text_spans(program: str) -> list[tuple[int, int]]:
    """The quoted pattern of each plain ``grep`` in ``program``: no shell reading it expands one.

    Wherever the output goes, so this says only that a ``*`` in it is no glob.
    """
    return _searched_for(program, only_a_glob=True)


def _searched_for(script: str, *, only_a_glob: bool = False) -> list[tuple[int, int]]:
    """The pattern of each plain ``grep`` command."""
    if _GREP not in script or _RENAMES_GREP.search(script) is not None:
        return []
    code = _code_of(script)
    read_again = not only_a_glob and _output_is_read_again(_without_printing_stages(script, code))
    is_git = not only_a_glob and _RENAMES_GIT.search(script) is None
    commands = _SEARCHES | {_GIT} if is_git else _SEARCHES
    arrays = _array_spans(code)
    found: list[tuple[int, int]] = []
    for start, end in split_unquoted_spans(script, _SEPARATORS):
        function = _FUNCTION_OPENS.match(script, start, end)
        if function is not None:
            start = function.end()
        segment = script[start:end]
        if _GREP not in segment or segment_command_word(segment) not in commands:
            continue
        if _is_inside(arrays, start, end):
            continue
        found += [
            (start + first, start + last)
            for first, last in _patterns(segment, only_silent=read_again)
            if _LITERAL_WORD.fullmatch(segment, first, last)
        ]
    return found


def _patterns(segment: str, *, only_silent: bool) -> list[tuple[int, int]]:
    """The words of ``segment`` its ``grep`` takes as a pattern; none when an option is unknown.

    With ``only_silent``, none either unless the ``grep`` prints no text of a file.
    """
    words = shell_word_spans(segment)
    texts = [resolve_shell_word(segment[first:last]) for first, last in words]
    git = segment_command_word(segment) == _GIT
    names = {_GIT} if git else _SEARCHES
    after, directory = next(
        (
            (at, text.rpartition("/")[0])
            for at, text in enumerate(texts, 1)
            if text and text.rsplit("/", 1)[-1] in names
        ),
        (len(texts), ""),
    )
    if directory not in _SYSTEM_DIRECTORIES:
        return []
    unread = 0
    if git:
        if any(_ASSIGNS.match(segment, first) for first, _ in words[: after - 1]):
            return []
        unread = after = _after_git_grep(segment, words, texts, after)
    # A word bash computes may be any option, so nothing after one is a pattern for certain.
    known = next((at for at, text in enumerate(texts) if text is None and at >= unread), len(texts))
    arguments = [text or _BLANK for text in texts[after:]]
    parsed = parse_arguments(grammar_for(_GREP, git_grep=git), arguments)
    if parsed.uncertain or (only_silent and _PRINTS_NO_TEXT.isdisjoint(parsed.flags)):
        return []
    if git and not _GIT_STARTS_A_PROGRAM.isdisjoint(parsed.flags):
        return []
    if parsed.pattern_supplied:
        chosen = [
            at
            for at in range(1, len(arguments))
            if arguments[at - 1] in _PATTERN_OPTIONS and at not in parsed.operands
        ]
    else:
        chosen = parsed.operands[:1]
    return [words[after + at] for at in chosen if after + at < known]


def _after_git_grep(
    segment: str, words: list[tuple[int, int]], texts: list[str | None], at: int
) -> int:
    """Where the arguments of ``git grep`` begin; the end when another option or verb comes first.

    ``at`` is the word after ``git``.
    """
    while at < len(texts):
        text, value = texts[at], texts[at + 1] if at + 1 < len(texts) else None
        if text == _GREP:
            return at + 1
        if text in _GIT_FLAGS:
            at += 1
        elif (
            text == _GIT_FOLDER
            and at + 1 < len(texts)
            and (value is not None or _ONE_VALUE.fullmatch(segment, *words[at + 1]))
        ) or (text == _GIT_SETTING and value is not None and _HARMLESS_SETTING.fullmatch(value)):
            at += 2
        else:
            break
    return len(texts)


def _matched(script: str) -> list[tuple[int, int]]:
    """Each word a ``[[ ]]`` looks for somewhere inside a string."""
    return [
        (start, end)
        for start, end in string_pattern_spans(script)
        if script[start:end].lstrip(_QUOTES).startswith(_ANYTHING)
        or (
            (
                script.startswith(_STAR, start)
                or script[start:end].endswith((f'"{_STAR}', f"'{_STAR}"))
            )
            and script[max(0, start - _LONGEST_GAP) : start].rstrip(" \t").endswith(_COMPARISONS)
        )
    ]


def _kept_to_match(script: str) -> list[tuple[int, int]]:
    """Each ``name='.*…'`` whose variable is named nowhere but where bash matches a string."""
    kept = list(_KEEPS_EXPRESSION.finditer(script))
    if (
        not kept
        or _HANDS_ON_UNNAMED.search(script) is not None
        or _MAY_RUN_A_VALUE.search(_COMMENT.sub("", script)) is not None
    ):
        return []
    matching = [*string_pattern_spans(script), *(found.span("name") for found in kept)]
    clear = {
        name
        for name in {found["name"] for found in kept}
        if all(
            _is_inside(matching, use.start(), use.end())
            for use in re.finditer(rf"(?<!\w){name}(?!\w)", script)
        )
    }
    return [found.span("text") for found in kept if found["name"] in clear]


#: How far before a word its operator is looked for.
_LONGEST_GAP: Final = 20


def unrunnable_text_spans(command: str, quoted: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """The inside of each quoted text of ``command`` that no shell could run as a command.

    ``quoted`` are the offsets of the opening and closing quote of each.
    """
    found = [
        (opened + 1, closed)
        for opened, closed in quoted
        if _is_unrunnable(command[opened + 1 : closed], double=command[opened] == '"')
    ]
    if not found:
        return []
    whole = _words_nothing_runs(command)
    return [(start, end) for start, end in found if start - 1 in whole]


def _is_unrunnable(text: str, *, double: bool) -> bool:
    opening = _NO_COMMAND.match(text)
    if opening is None or (double and _COMPUTED.search(text) is not None):
        return False
    return _NEXT_COMMAND.search(text, opening.end()) is None


def _words_nothing_runs(command: str) -> set[int]:
    """Where each word begins that is one quoted text, of a command that will not run it."""
    code = _code_of(command)
    if _ALL_OUTPUT_MOVES.search(code.text) or _GROUP_PASSES_ON.search(code.text):
        return set()
    read_again = _output_is_read_again(code)
    values_may_run = _MAY_RUN_A_VALUE.search(_COMMENT.sub("", command)) is not None
    arrays = _array_spans(code)
    # Before the split, which cuts ``2>&1`` in two.
    kept = _KEEPS_NOTHING.sub(lambda match: " " * len(match[0]), code.text)
    found: set[int] = set()
    depth = 0
    seen = 0
    for start, end in split_unquoted_spans(command, _SEPARATORS):
        for char in code.text[seen:start]:
            depth = max(0, depth + _BRACKETS.get(char, 0))
        seen = start
        shell = kept[start:end]
        if depth or "(" in shell or _BACKTICK in shell or _is_inside(arrays, start, end):
            continue
        segment = command[start:end]
        words = shell_word_spans(segment)
        texts = [segment[first:last] for first, last in words]
        names = [_ASSIGNS.match(text) for text in texts]
        if all(names):
            skipped = [name.end() for name in names if name is not None]
            keeps = not values_may_run
        else:
            skipped = [0] * len(texts)
            piped_on = command.startswith(_PIPE, end) and not command.startswith(_EITHER, end)
            keeps = not piped_on and _keeps_its_words(segment, shell, texts, read_again=read_again)
        if keeps:
            found.update(
                start + first + skip
                for (first, _), text, skip in zip(words, texts, skipped, strict=True)
                if _ONE_QUOTED_TEXT.fullmatch(text, skip)
            )
    return found


def _keeps_its_words(segment: str, shell: str, texts: list[str], *, read_again: bool) -> bool:
    """Whether a command neither joins nor runs its words, nor prints them for another to read."""
    if segment_command_word(segment) is None:
        return False
    names = [(resolve_shell_word(text) or "").rsplit("/", 1)[-1] for text in texts]
    if any(_RUNS_ITS_WORDS.fullmatch(name) for name in names):
        return False
    if not _PRINTS_ITS_WORDS.isdisjoint(names):
        return not read_again
    return _REDIRECTS not in shell
