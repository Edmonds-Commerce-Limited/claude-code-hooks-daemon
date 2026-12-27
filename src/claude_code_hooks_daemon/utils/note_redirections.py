"""Output redirections that write a note, which nothing in the command can run (GitHub #842).

What ``echo`` prints into a file may be run later, so its quoted text is judged like a command.
Text for a plain name with the ending of a text file is not, where every command of the text is
one that runs no file and hands none on. The answer relaxes a guard: a command, a sign or a
target that is not known here leaves every redirection as it is.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.message_sink import is_message_sink_stage
from claude_code_hooks_daemon.utils.request_memo import request_memoised
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

#: Endings of files people read and nothing runs.
_NOTE: Final = r"/?(?:[A-Za-z0-9_.+-]+/)*[A-Za-z0-9_-][A-Za-z0-9_.+-]*\.(?:txt|md|rst|log|csv)"
_TARGET: Final = re.compile(
    rf"(?:(?P<bare>{_NOTE})|'(?P<single>{_NOTE})'|\"(?P<double>{_NOTE})\")(?=[\s;&|)]|$)"
)
#: The one text file that is a program: ``cmake`` runs it.
_PROGRAM: Final = "cmakelists.txt"
_OPERATOR: Final = re.compile(r"(?<![<>&0-9])[12]?>>?(?![>&|(])[ \t]*")
#: One output joined to the other, or thrown away. ``>&1a.sh`` names a file.
_NO_FILE: Final = re.compile(
    r"(?:[12]>&[12]|(?<![<>&0-9])(?:[12]|&)?>>?[ \t]*/dev/null)(?=[\s;&|)]|\Z)"
)
#: Commands that run no file, whatever their words are.
_HARMLESS: Final = frozenset(
    {
        "[",
        "cat",
        "cd",
        "cut",
        "date",
        "echo",
        "false",
        "grep",
        "head",
        "ls",
        "mkdir",
        "printf",
        "pwd",
        "rm",
        "sleep",
        "stat",
        "tail",
        "test",
        "touch",
        "tr",
        "true",
        "wc",
    }
)
#: Subcommands of the same kind, where they stand right behind the command: an option between
#: them (``git -c``) may name a program.
_HARMLESS_BELOW: Final = {
    "git": frozenset({"add", "commit", "diff", "log", "rm", "show", "status"}),
    "gh": frozenset({"issue", "pr", "release"}),
}
#: ``git -C <folder>`` in front of a subcommand; a quoted folder may hold more words.
_GIT_FOLDER: Final = re.compile(r"(?<=\Agit)[ \t]+-C[ \t]+[A-Za-z0-9_./~-]+(?=[ \t])")
#: Whole git commands. ``push`` and ``fetch`` can be given a program by an option, which git
#: also takes shortened, or by an ``ext::`` address, so only these words may follow them.
#: ``set`` with option letters alone gives no words to a file read later.
_HARMLESS_WHOLE: Final = re.compile(
    r"set(?:[ \t]+(?:-[A-Za-z]+|pipefail))+"
    r"|git[ \t]+(?:branch[ \t]+--show-current|(?:push|fetch)(?:[ \t]+(?:"
    r"-[nquv]|--(?:all|dry-run|prune|quiet|set-upstream|tags|verbose)"
    r"|(?![^\s]*::)[A-Za-z0-9_./@][A-Za-z0-9_./@:-]*))*)"
)
#: A note given to a command as its input, at the end of it.
_FED_NOTE: Final = re.compile(rf"(?<![<0-9])<[ \t]*(?:{_NOTE}|'{_NOTE}'|\"{_NOTE}\")\s*\Z")
#: Between two commands. ``>|`` is a redirection.
_SEPARATOR: Final = re.compile(r"&&|\|\||(?<!>)\|&?|[;\n]")
_REDIRECTION: Final = ">"
#: Unquoted, each may start a command the split does not see: a background job, a group or
#: function, a read file, a comment whose quotes are none.
_OTHER_SIGN: Final = re.compile(r"[|&(){}<#]")
_COMPUTED: Final = re.compile(r"[$`]")
_PIPE: Final = re.compile(r"(?<![|>])\|(?!\|)")


def may_write_a_file(text: str) -> bool:
    """Whether ``text`` holds an unquoted ``>`` that may give a file what a command prints."""
    return _REDIRECTION in _signs(text)


def _signs(text: str) -> str:
    """``text``, offsets kept, without its quoted text and the redirections into no file."""
    return _NO_FILE.sub(lambda found: " " * len(found[0]), mask_quoted(text, keep_double=False))


def is_note(name: str) -> bool:
    """Whether ``name`` is a plain name of a file people read and nothing runs."""
    return re.fullmatch(_NOTE, name) is not None and name.rsplit("/", 1)[-1].lower() != _PROGRAM


def without_note_redirections(text: str) -> str:
    """``text``, the whole command, offsets kept, with each redirection into a note blanked.

    So is a note a teamchat message verb posts (GitHub #740). It comes back as it is unless
    every command in it is such a verb or runs no file (:func:`_is_harmless`).
    """
    if ">" not in text:
        return text
    out = list(text)
    for operator in _OPERATOR.finditer(mask_quoted(text, keep_double=False)):
        target = _TARGET.match(text, operator.end())
        if target is None:
            continue
        name = target.group(target.lastgroup or "bare").rsplit("/", 1)[-1]
        if name.lower() != _PROGRAM:
            out[operator.start() : target.end()] = " " * (target.end() - operator.start())
    left = _without_posted_notes("".join(out))
    return left if left != text and runs_no_file(left) else text


@request_memoised()
def note_body_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Where the bodies of ``text``, the whole command, stand that are only written to notes.

    None unless every here-document is quoted, so that no body expands, every file the command
    writes is a note, and no command in it can run one (:func:`runs_no_file`).
    """
    if "<<" not in text or _REDIRECTION not in text:
        return ()
    scan = scan_heredocs(text)
    if scan.stopped_at is not None or not all(
        heredoc.operator.quoted and heredoc.terminated for heredoc in scan.heredocs
    ):
        return ()
    others = list(text)
    spans = tuple((heredoc.body_start, heredoc.closer_end) for heredoc in scan.heredocs)
    for start, end in (
        *spans,
        *((heredoc.operator.start, heredoc.operator.end) for heredoc in scan.heredocs),
    ):
        others[start:end] = " " * (end - start)
    outside = "".join(others)
    left = without_note_redirections(outside)
    return () if left == outside or may_write_a_file(left) else spans


def _without_posted_notes(text: str) -> str:
    """``text``, offsets kept, with the note blanked that a message verb takes as its input."""
    signs = mask_quoted(text, keep_double=False)
    start = 0
    for end, following in [
        *(found.span() for found in _SEPARATOR.finditer(signs)),
        (len(text),) * 2,
    ]:
        fed = _FED_NOTE.search(text[start:end])
        if fed is not None and is_message_sink_stage(text[start : start + fed.start()]):
            text = text[: start + fed.start()] + " " * len(fed.group()) + text[end:]
        start = following
    return text


def _is_harmless(stage: str) -> bool:
    """Whether the command ``stage`` is known to run no file."""
    stage = _GIT_FOLDER.sub("", stage.strip(), count=1)
    first, second, *_ = [*stage.split(maxsplit=2), "", ""]
    if first in _HARMLESS or second in _HARMLESS_BELOW.get(first, frozenset()):
        return True
    return _HARMLESS_WHOLE.fullmatch(stage) is not None


def runs_no_file(text: str) -> bool:
    """Whether every command of ``text`` is known, by its first word as written, to run none."""
    if _COMPUTED.search(mask_quoted(text, keep_double=True)) is not None:
        return False
    signs = _signs(text)
    if _REDIRECTION in signs and _PIPE.search(signs) is not None:
        # What a reader hands on may end in a file that runs.
        return False
    start = 0
    for end, following in [
        *(found.span() for found in _SEPARATOR.finditer(signs)),
        (len(text),) * 2,
    ]:
        stage = text[start:end]
        if stage.strip() and not _is_harmless(stage) and not is_message_sink_stage(stage):
            return False
        if _OTHER_SIGN.search(signs, start, end) is not None:
            return False
        start = following
    return True
