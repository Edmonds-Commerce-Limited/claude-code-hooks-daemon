"""The teamchat message-verb sink (Ledger 00474 N744 reopened, N760).

A teamchat message verb reads its text on stdin, so the text is posted, never
opened, expanded or run. :func:`message_sink_view` recognises the WHOLE command
as one plain message-verb statement fed by exactly one of:

* a quoted-delimiter heredoc (``<<'EOF'`` or ``<<"EOF"``) that is the last word
  of the first line, whose closing line is the last line of the command;
* a single-quoted here-string (``<<< '...'``) that ends the command;
* one ``printf`` or ``echo`` of literal quoted words only, piped in by a single
  ``|``.

It returns the command with the message removed, ``teamchat <verb> <words>``,
so the teamchat words (a member name, a ``--ref path:...``) are still judged by
the caller. Anything else returns None and relaxes nothing.

The grammar is closed by construction and does not reuse the general shell
readers: a teamchat word is a bare word of :data:`_BARE_WORD` or ONE whole
quoted word holding no expansion; words are separated by spaces only; any other
character, an unknown ``--flag``, a redirect, chain, extra pipe, substitution or
variable voids it. Residual risk (stated to the owner): a sink that echoes its
stdin to a file would not be covered; teamchat does not.

:func:`is_message_sink_stage` reads ONE pipeline stage with the same word
grammar (Plan 00651 P1), for a caller that has already split the pipeline: it
uses the shared word reader only to find the words, then applies the closed
grammar above to them.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.shell_segmentation import (
    peel_command_wrappers,
    shell_word_spans,
)

#: The only command name the sink accepts; a path, wrapper or assignment voids it.
MESSAGE_SINK_HEAD: Final[str] = "teamchat"
#: The verbs whose text arrives on stdin (``teamchat help``).
MESSAGE_SINK_VERBS: Final[frozenset[str]] = frozenset(
    {"say", "reply", "report", "thread", "ask-human", "close", "retitle"}
)
#: Every flag the message verbs take; none opens a file. Any other option voids.
MESSAGE_SINK_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--to",
        "--to-coordinator",
        "--wait-contact",
        "--team",
        "--verb",
        "--ref",
        "--for",
        "--re",
        "--remind-after",
        "--check",
        "--skeleton",
        "--note",
    }
)
_QUOTES: Final[str] = "'\""
_PRINTF: Final[str] = "printf"
_ECHO: Final[str] = "echo"
#: A word bash passes on unchanged: no glob, tilde, expansion, quote or operator.
_BARE_WORD: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_@%+=:,./-]+")
#: One whole single-quoted word on one line: bash expands nothing inside it.
_SINGLE_QUOTED_LINE: Final[re.Pattern[str]] = re.compile(r"'[^'\n]*'")
#: One whole double-quoted word with nothing bash would expand or escape inside.
_DOUBLE_QUOTED_LINE: Final[re.Pattern[str]] = re.compile(r'"[^"$`\\!\n]*"')
#: The literal words a producer prints: single quotes may span lines, and an apostrophe
#: may be spliced in (``'It'\''s'``).
_PRODUCER_WORD: Final[re.Pattern[str]] = re.compile(r"'[^']*'(?:\\''[^']*')*|\"[^\"$`\\!]*\"")
#: A quoted heredoc operator ending the first line, and its delimiter.
_HEREDOC_TAIL: Final[re.Pattern[str]] = re.compile(
    r" +<<(?:'(?P<single>[A-Za-z_][A-Za-z0-9_]*)'|\"(?P<double>[A-Za-z_][A-Za-z0-9_]*)\")$"
)
#: A single-quoted here-string ending the command.
_HERE_STRING_TAIL: Final[re.Pattern[str]] = re.compile(r" +<<< *'[^']*'[ \t\n]*\Z")
#: The first line of ``cat <<'EOF' | <verb>``: the delimiter, then the receiving stage.
_CAT_HEREDOC_PIPE: Final[re.Pattern[str]] = re.compile(
    r" *cat +<<(?P<quote>['\"])(?P<delimiter>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)"
    r" +\| +(?P<sink>.+)"
)
#: A reader that prints or counts its stdin, with letter options only: no file, no redirect.
_TEXT_SHOWER: Final[re.Pattern[str]] = re.compile(r"(?:cat|wc)(?: +-[A-Za-z]+)*")
#: What bash treats as blank around a statement; never Unicode whitespace.
_BASH_BLANKS: Final[str] = " \t\n"
#: The receipt of a verb cut to a width: it reads stdin, writes stdout and opens nothing.
_CUT_RECEIPT: Final[re.Pattern[str]] = re.compile(r"(?<! )(?: +2>&1)? +\| +cut +-c *[0-9,-]+\Z")
#: ``"$(cat <file>)"``, one quoted word: the file's text is one more word of the message.
_SHOWN_FILE: Final[re.Pattern[str]] = re.compile(r'"\$\(cat +[A-Za-z0-9_./][A-Za-z0-9_./-]*\)"')
_SHOWN_FILE_AS_TEXT: Final[str] = '"x"'
#: The daemon's own command, by the paths a project calls it with.
_DAEMON_COMMAND: Final[re.Pattern[str]] = re.compile(r"(?:[A-Za-z0-9_./-]*/)?bin/hooks-daemon")
#: The daemon verbs that take a reason in prose and delete nothing themselves.
_REASON_VERBS: Final[frozenset[str]] = frozenset({"branch-reject", "branch-park", "branch-keep"})
#: The one pipe a producer may use: a lone ``|`` between spaces.
_PIPE: Final[re.Pattern[str]] = re.compile(r" +\| +")
#: The only wrappers a sink STAGE may sit behind (Plan 00651 Decision 5): each
#: runs the command after it unchanged and takes no text from its stdin.
RECEIVER_WRAPPERS: Final[frozenset[str]] = frozenset({"timeout", "nice", "nohup"})
#: The same wrappers before the verb of a whole command, with plain numbers only.
_LIMITED: Final[re.Pattern[str]] = re.compile(
    r" *(?:(?:timeout(?: +-k +[0-9]+[smhd]?)? +[0-9]+[smhd]?|nice(?: +-n +[0-9]+)?|nohup) +)+"
)
#: An fd duplication, `2>&1`, `>&2`: no file is opened.
_FD_DUPLICATE: Final[re.Pattern[str]] = re.compile(r"[0-9]?>&[0-9]")
_DEV_NULL: Final[str] = "/dev/null"
#: An output redirect to `/dev/null` written as one word.
_NULL_REDIRECT: Final[re.Pattern[str]] = re.compile(r"(?:[0-9]?>>?|&>>?)/dev/null")
#: An output redirect operator whose target is the next word.
_REDIRECT_OPERATOR: Final[re.Pattern[str]] = re.compile(r"[0-9]?>>?|&>>?")


def _teamchat_words(line: str) -> list[str] | None:
    """The words of ``teamchat <verb> ...`` when every one is plain, else None."""
    words = line.strip(" ").split(" ")
    return _plain_teamchat_words([word for word in words if word])


def _plain_teamchat_words(words: list[str]) -> list[str] | None:
    """``words`` (as written) when they are ``teamchat <verb> ...`` and every one is plain."""
    if len(words) < 2 or words[0] != MESSAGE_SINK_HEAD or words[1] not in MESSAGE_SINK_VERBS:
        return None
    for word in words[2:]:
        if not (
            _BARE_WORD.fullmatch(word)
            or _SINGLE_QUOTED_LINE.fullmatch(word)
            or _DOUBLE_QUOTED_LINE.fullmatch(word)
        ):
            return None
        if word[0] in _QUOTES and word[1:].startswith("-"):
            # A quoted option reaches teamchat as an option the list never saw.
            return None
        if word.startswith("-") and word.split("=", 1)[0] not in MESSAGE_SINK_FLAGS:
            return None
    return words


def is_message_sink_stage(stage: str) -> bool:
    """Whether ONE pipeline stage is a teamchat message verb that only posts its stdin.

    The stage-level reading of the same closed grammar (Plan 00651 P1): the
    bare name ``teamchat``, a verb of :data:`MESSAGE_SINK_VERBS`, plain words
    and known flags only. It may sit behind :data:`RECEIVER_WRAPPERS` (whose
    words must be bare) and carry an fd duplication or a ``/dev/null``
    redirect. Anything else, including a path to the binary, ``env``,
    ``sudo``, an assignment, a substitution, a comment or a file redirect, is
    not a sink.

    Args:
        stage: The text of one pipeline stage, without the ``|`` before it.

    Returns:
        True only when the stage cannot run or open the text it is fed.
    """
    spans = shell_word_spans(stage)
    # The word reader stops at syntax it cannot place (`$(`, an open quote), so
    # any text no word covers means the stage was not read in full.
    uncovered = list(stage)
    for start, end in spans:
        uncovered[start:end] = [" "] * (end - start)
    if "".join(uncovered).strip(_BASH_BLANKS):
        return False
    words = _without_inert_redirects([stage[start:end] for start, end in spans])
    if words is None:
        return False
    names, start = peel_command_wrappers(words)
    if not set(names) <= RECEIVER_WRAPPERS:
        return False
    # A wrapper word must be bare and name no path: the wrapper peel reads
    # `/tmp/nice` as `nice`, but a binary named by path is not the wrapper.
    if not all(_BARE_WORD.fullmatch(word) and "/" not in word for word in words[:start]):
        return False
    return _plain_teamchat_words(words[start:]) is not None


#: The words a stage of a loop, an ``if`` or a group may start with.
_COMPOUND_WORDS: Final[re.Pattern[str]] = re.compile(r"\s*(?:(?:do|then|else|\{)\s+)+")
#: A whole word that is one variable in double quotes: it stays one word of the verb.
_QUOTED_VARIABLE: Final[re.Pattern[str]] = re.compile(
    r'(?<=\s)"\$(?P<brace>\{)?[A-Za-z_][A-Za-z0-9_]*(?(brace)\})"(?=\s|$)'
)
_HERE_STRING_VARIABLE: Final[re.Pattern[str]] = re.compile(r"\s<<<\s*x\s*$")
#: ``teamchat work add --what '...'``: the seat's own list; it runs and opens nothing.
_WORK_VERB: Final[re.Pattern[str]] = re.compile(
    r"(?P<head>\s*(?:timeout +[0-9]+ +)?teamchat) +work +(?:add|update|done|list)(?=\s|$)"
)
_WORK_FLAG: Final[re.Pattern[str]] = re.compile(
    r"(?<=\s)--(?:what|owner|waits-on|next-check|link|status)(?=[\s=])"
)


def is_posting_stage(stage: str) -> bool:
    """Whether ``stage`` only posts or notes its words and its stdin, wherever it stands.

    :func:`is_message_sink_stage`, also behind the words that open a branch or a loop's
    body, with whole words that are one quoted variable (``--to "$s"``, ``<<< "$m"``), and
    for ``teamchat work``. For a caller that asks only whether the text can RUN.
    """
    stage = _QUOTED_VARIABLE.sub("x", _COMPOUND_WORDS.sub("", stage, count=1))
    stage = _HERE_STRING_VARIABLE.sub("", stage)
    worked = _WORK_VERB.match(stage)
    if worked is not None:
        stage = f"{worked['head']} say{_WORK_FLAG.sub('--note', stage[worked.end() :])}"
    return is_message_sink_stage(stage)


def _without_inert_redirects(words: list[str]) -> list[str] | None:
    """``words`` without fd duplications and ``/dev/null`` redirects; None when
    another redirect (a file, stdin) is present, so the stage is not a sink."""
    kept: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        if _FD_DUPLICATE.fullmatch(word) or _NULL_REDIRECT.fullmatch(word):
            index += 1
            continue
        if _REDIRECT_OPERATOR.fullmatch(word):
            if index + 1 < len(words) and words[index + 1] == _DEV_NULL:
                index += 2
                continue
            return None
        kept.append(word)
        index += 1
    return kept


def _view(line: str) -> str | None:
    limited = _LIMITED.match(line)
    words = _teamchat_words(line if limited is None else line[limited.end() :])
    return None if words is None else " ".join(words)


def _heredoc_ends_command(rest: str, delimiter: str) -> bool:
    """Whether the first ``delimiter`` line of ``rest`` closes the heredoc and the command."""
    lines = rest.split("\n")
    if delimiter not in lines:
        return False
    after = lines[lines.index(delimiter) + 1 :]
    return not any(line.strip(_BASH_BLANKS) for line in after)


def _heredoc_view(command: str) -> str | None:
    first, newline, rest = command.partition("\n")
    tail = _HEREDOC_TAIL.search(first)
    if tail is None or not newline:
        return None
    delimiter = tail.group("single") or tail.group("double")
    return _view(first[: tail.start()]) if _heredoc_ends_command(rest, delimiter) else None


def _here_string_view(command: str) -> str | None:
    tail = _HERE_STRING_TAIL.search(command)
    if tail is None or "\n" in command[: tail.start()]:
        return None
    return _view(command[: tail.start()])


def _is_literal_producer(text: str) -> bool:
    """``printf``/``echo`` followed only by literal quoted words, none an option."""
    head, _, rest = text.strip(" ").partition(" ")
    if head not in (_PRINTF, _ECHO):
        return False
    remaining = rest.strip(" ")
    count = 0
    while remaining:
        word = _PRODUCER_WORD.match(remaining)
        if word is None:
            return False
        if word.group(0)[1:].startswith("-"):
            return False
        count += 1
        remaining = remaining[word.end() :]
        if remaining and not remaining.startswith(" "):
            return False
        remaining = remaining.lstrip(" ")
    return count > 0 or head == _ECHO


def _pipe_view(command: str) -> str | None:
    body = command.rstrip(_BASH_BLANKS)
    pipes = list(_PIPE.finditer(body))
    if not pipes:
        return None
    pipe = pipes[-1]
    sink = body[pipe.end() :]
    if "\n" in sink or not _is_literal_producer(body[: pipe.start()]):
        return None
    return _view(sink)


def _heredoc_stage(command: str) -> str | None:
    """The one stage fed by a quoted heredoc that is the WHOLE command, else None."""
    first, newline, rest = command.partition("\n")
    tail = _HEREDOC_TAIL.search(first)
    if tail is None or not newline:
        return None
    delimiter = tail.group("single") or tail.group("double")
    return first[: tail.start()] if _heredoc_ends_command(rest, delimiter) else None


def only_shows_literal_text(command: str) -> bool:
    """Whether the WHOLE command is ``cat`` or ``wc`` of one quoted heredoc.

    Nothing may stand beside it: a group, an earlier function, alias, ``PATH`` or ``exec``
    decides what reads the text or where it goes.

    Args:
        command: The whole Bash tool command.

    Returns:
        True only when the text is printed or counted and nothing else happens.
    """
    stage = _heredoc_stage(command)
    return stage is not None and _TEXT_SHOWER.fullmatch(stage.strip(" ")) is not None


def only_posts_literal_text(command: str) -> bool:
    """Whether the WHOLE command posts literal text through a teamchat message verb.

    :func:`message_sink_view`, and also a quoted heredoc fed to, or one literal
    ``printf``/``echo`` or a ``cat`` of a quoted heredoc piped into, a verb that may sit
    behind :data:`RECEIVER_WRAPPERS` (:func:`is_message_sink_stage`), or that verb with
    its text as an argument. The verb's receipt may be cut to a width (``| cut -c 1-90``)
    and a printed word may be ``"$(cat <file>)"``. The command can define nothing beside
    those stages, so the name is the verb.

    Args:
        command: The whole Bash tool command.

    Returns:
        True only when nothing in the command can run or open the text.
    """
    if message_sink_view(command) is not None:
        return True
    command = _without_cut_receipt(command)
    if _is_one_line(command) and is_message_sink_stage(command.strip(_BASH_BLANKS)):
        return True
    fed = _heredoc_stage(command)
    if fed is not None and is_message_sink_stage(fed):
        return True
    first, _, rest = command.partition("\n")
    printed = _CAT_HEREDOC_PIPE.fullmatch(first)
    if printed is not None:
        return _heredoc_ends_command(rest, printed["delimiter"]) and (
            is_message_sink_stage(printed["sink"])
        )
    body = command.rstrip(_BASH_BLANKS)
    pipes = list(_PIPE.finditer(body))
    if not pipes:
        return False
    sink = body[pipes[-1].end() :]
    return (
        "\n" not in sink
        and is_message_sink_stage(sink)
        and _is_literal_producer(_SHOWN_FILE.sub(_SHOWN_FILE_AS_TEXT, body[: pipes[-1].start()]))
    )


def _is_one_line(command: str) -> bool:
    """Whether no second statement can stand on a later line."""
    return "\n" not in command.strip(_BASH_BLANKS)


def _without_cut_receipt(command: str) -> str:
    """``command`` without the ``| cut -c N-M`` its first or its last line ends with."""
    first, newline, rest = command.partition("\n")
    if newline:
        command = _CUT_RECEIPT.sub("", first) + newline + rest
    return _CUT_RECEIPT.sub("", command.rstrip(_BASH_BLANKS))


def only_gives_a_reason(command: str) -> bool:
    """Whether the WHOLE command is one daemon verb that is given a reason in prose.

    ``bin/hooks-daemon branch-reject request x --reasons '...'`` hands the text to the
    daemon, which records it (GitHub #830). Every word is plain, so nothing in it can run.

    Args:
        command: The whole Bash tool command.

    Returns:
        True only when the verb is one of :data:`_REASON_VERBS` and stands alone.
    """
    command = _without_cut_receipt(command).strip(_BASH_BLANKS)
    if not _is_one_line(command):
        return False
    spans = shell_word_spans(command)
    uncovered = list(command)
    for start, end in spans:
        uncovered[start:end] = [" "] * (end - start)
    if "".join(uncovered).strip(_BASH_BLANKS):
        return False
    words = [command[start:end] for start, end in spans]
    if len(words) < 2 or not _DAEMON_COMMAND.fullmatch(words[0]) or words[1] not in _REASON_VERBS:
        return False
    return all(
        _BARE_WORD.fullmatch(word)
        or _SINGLE_QUOTED_LINE.fullmatch(word)
        or _DOUBLE_QUOTED_LINE.fullmatch(word)
        for word in words[2:]
    )


def message_sink_view(command: str) -> str | None:
    """``teamchat <verb> <words>`` when ``command`` is exactly one sink statement, else None.

    Args:
        command: The whole Bash tool command.

    Returns:
        The command with its stdin message removed, a time limit before the verb and
        the cut of its receipt too, or None when it is any other shape (then nothing
        is relaxed and the caller judges it whole).
    """
    if MESSAGE_SINK_HEAD not in command:
        return None
    first, newline, rest = command.partition("\n")
    # The lines behind a heredoc are its body: a blank there tells the closer from a text.
    command = (
        _CUT_RECEIPT.sub("", first) + newline + rest
        if "<<" in first
        else _without_cut_receipt(command)
    )
    if "<<<" in command:
        found = _here_string_view(command)
        if found is not None:
            return found
    if "<<" in command.partition("\n")[0]:
        return _heredoc_view(command)
    return _pipe_view(command)
