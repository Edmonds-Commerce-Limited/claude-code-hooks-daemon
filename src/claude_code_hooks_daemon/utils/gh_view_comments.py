"""Shared reading of `gh issue view` / `gh pr view` for the comment guards (ledger N408).

`gh_issue_comments` and `gh_pr_comments` ask one question: does a command RUN
`gh <noun> view` without asking for the comments? Answering it over the raw
string denied a command that only mentioned the view (an echo, a grep pattern,
a message), cut the view at a `|` inside a quoted `--jq` value, and did not
read `--json=comments`.

The command is therefore read per COMMAND-POSITION segment
(:func:`command_position_segments`), which already blanks data heads, message
bodies and quoted heredoc bodies and reads a literal `bash -c` body, and the
segment's flags are read as shell words, so quotes decide where a value ends.
"""

from __future__ import annotations

import re

from claude_code_hooks_daemon.utils.command_position import command_position_code_segments
from claude_code_hooks_daemon.utils.shell_segmentation import (
    mask_quoted,
    peel_command_wrappers,
    resolve_shell_word,
    shell_word_spans,
)

_COMMENTS_FLAG = "--comments"
_COMMENTS_SHORT_FLAG = "-c"
#: Flags after which the view fetches no comments to miss: help text, or the browser.
_NO_FETCH_FLAGS = frozenset({"--help", "-h", "--web", "-w"})
#: `eval` runs its operand as shell code, so a quoted `gh ...` after it is a command.
_EVAL_WORD = "eval"
#: Shells whose `-c` option makes the first operand shell code.
_SHELL_NAMES = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish"})
#: A short shell option word whose last letter takes the next word as its value:
#: `-o pipefail`, and bundled as in the safety prelude `-euo pipefail`.
_SHELL_OPTION_WITH_VALUE = re.compile(r"[-+][A-Za-z]*[oO]")
#: Programs that run a string argument as a command (a remote shell, another user's
#: shell, a repeated or locked command, a terminal multiplexer) or whose code string can
#: (an interpreter). A quoted `gh ...` after one of them is code, as it was before
#: quoted mentions were read as text.
_STRING_RUNNERS = frozenset(
    {
        "ssh",
        "su",
        "sudo",
        "doas",
        "runuser",
        "watch",
        "flock",
        "script",
        "tmux",
        "screen",
        "parallel",
        "at",
        "python",
        "python3",
        "perl",
        "ruby",
        "node",
        "php",
        "awk",
        "gawk",
        "mawk",
    }
)
_HERE_STRING = "<<<"
_PIPE = "|"
#: Where a statement ends, so each `<<<` is read against its own receiving command.
_STATEMENT_BREAK = re.compile(r"[;&|\n(){}]")
#: A leading `NAME=value` word sets a variable for the command; it is not the command.
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
#: Programs that consume their stdin as DATA and never run it, whether it arrives by a
#: here-string (#1013) or a pipe (#974). Any other program counts as running it: the
#: programs that execute stdin cannot be listed (`source /dev/stdin`, `bash5.2`,
#: `setsid bash`, `busybox sh`, `time sh`, ...), so a wrong "code" costs only a false
#: positive, where a wrong "data" would cost the guard.
_DATA_RECEIVERS = frozenset(
    {
        "teamchat",
        "cat",
        "tee",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "jq",
        "yq",
        "wc",
        "uniq",
        "head",
        "tail",
        "cut",
        "tr",
        "column",
        "base64",
        "sha256sum",
        "md5sum",
        "read",
        "mapfile",
        "readarray",
    }
)
# Not data receivers, though they look it: `git` and `gh` run a shell alias (`git -c
# alias.r=!sh r`, `gh alias set --shell`) with stdin inherited, and `sort` spills
# through `--compress-program`. A wrong "code" here is only a false positive.
_PATH_SEPARATOR = "/"
#: After a `|`, these make it part of another operator rather than a pipe: `||` and the
#: clobbering redirect `>|`. `|&` is a pipe (stdout and stderr), so `&` starts its stage.
_REDIRECT_BEFORE_PIPE = ">"
_PIPE_STDERR_TOO = "&"
#: Openers of a command bash runs inside another command's words: a command or process
#: substitution. The substituted command inherits the stage's stdin, so a listed reader
#: carrying one runs its input after all. bash expands them inside double quotes too.
_SUBSTITUTION_OPENERS = ("$(", "`", "<(", ">(")
_JSON_FLAG = "--json"
_COMMENTS_FIELD = "comments"
#: What an extended `--json` list must end up carrying: the body and the comments.
_REQUIRED_FIELDS = ("body", _COMMENTS_FIELD)
#: Fields a suggested `--json` request carries, per noun. `--comments` alone prints ONLY
#: the comments when stdout is not a TTY (the body is dropped), so the suggestion asks
#: for the body and the comments together. `state` (and a PR's `author`) is cheap context
#: that the interactive view would have shown.
_SUGGESTED_JSON_FIELDS = {
    "issue": "title,body,state,comments",
    "pr": "title,body,state,author,comments",
}


def _view_pattern(noun: str) -> re.Pattern[str]:
    return re.compile(rf"\bgh\s+{noun}\s+view\b", re.IGNORECASE)


def _asks_for_comments(view: str) -> bool:
    """Whether the words of one view segment carry `--comments` or a `comments` JSON field."""
    words = [resolve_shell_word(view[start:end]) for start, end in shell_word_spans(view)]
    for index, word in enumerate(words):
        if word is None:
            continue
        if word in _NO_FETCH_FLAGS or word in (_COMMENTS_FLAG, _COMMENTS_SHORT_FLAG):
            return True
        if word.startswith(_COMMENTS_FLAG + "="):
            # A boolean flag: `--comments=false` is the one spelling that declines.
            if word[len(_COMMENTS_FLAG) + 1 :].lower() != "false":
                return True
        fields: str | None = None
        if word == _JSON_FLAG:
            fields = words[index + 1] if index + 1 < len(words) else None
        elif word.startswith(_JSON_FLAG + "="):
            fields = word[len(_JSON_FLAG) + 1 :]
        if fields is not None and _COMMENTS_FIELD in fields.split(","):
            return True
    return False


def uncommented_view_segment(command: str, noun: str) -> str | None:
    """The first run `gh <noun> view` segment that does not ask for comments, or None.

    Returned from the `gh` word on, as it appears in the command-position view.
    """
    pattern = _view_pattern(noun)
    quoted_is_text = not feeds_a_shell(command)
    for segment in command_position_code_segments(command):
        for match in pattern.finditer(segment):
            if quoted_is_text and _inside_quoted_word(segment, match.start()):
                continue
            view = segment[match.start() :]
            if not _asks_for_comments(view):
                return view
    return None


def feeds_a_shell(command: str) -> bool:
    """Whether ``command`` feeds text to a shell on stdin (`... | bash`) or by a here-string.

    Such a command runs a quoted `gh ...` it carries, so no quoted mention in it is read
    as text. Each pipe stage is data only when the program it reaches, past its
    `NAME=value` words and command wrappers, is a known data reader
    (:func:`_runs_its_input`); any other stage counts as running its input (#974). Only
    an unquoted `|` starts a stage, and `||` and `>|` start none. One pass, linear.
    """
    if _HERE_STRING in command and _here_string_feeds_a_shell(command):
        return True
    masked = mask_quoted(command, keep_double=False)
    cuts = [at for at, char in enumerate(masked) if char == _PIPE]
    for index, cut in enumerate(cuts):
        before = masked[cut - 1] if cut > 0 else ""
        after = masked[cut + 1] if cut + 1 < len(masked) else ""
        if _PIPE in (before, after) or before == _REDIRECT_BEFORE_PIPE:
            continue
        end = cuts[index + 1] if index + 1 < len(cuts) else len(command)
        stage = command[cut + 1 : end].removeprefix(_PIPE_STDERR_TOO)
        if _runs_its_input(stage.split()) or _substitutes(stage):
            return True
    return False


def _substitutes(text: str) -> bool:
    """Whether ``text`` carries a command or process substitution bash will run.

    Only single quotes (and an escape) make an opener literal; inside double quotes bash
    still expands it, so the double-quoted text is kept when looking (#974).
    """
    masked = mask_quoted(text, keep_double=True)
    return any(opener in masked for opener in _SUBSTITUTION_OPENERS)


def _runs_its_input(words: list[str]) -> bool:
    """Whether a command given as ``words`` may run what it reads on stdin.

    The program is the first word past its assignments and wrappers
    (:func:`_wrapped_program_index`). It reads stdin as data only when, quotes removed
    and path dropped, it is on :data:`_DATA_RECEIVERS`; anything else, and a wrapper
    that wraps nothing, counts as running it.
    """
    at = _wrapped_program_index(words)
    if at >= len(words):
        return True
    program = resolve_shell_word(words[at])
    return program is None or program.rsplit(_PATH_SEPARATOR, 1)[-1] not in _DATA_RECEIVERS


def _wrapped_program_index(words: list[str]) -> int:
    """The index of the program a pipe stage runs, past assignments and wrappers.

    `env FOO=1 sh` puts an assignment between a wrapper and the program, and
    :func:`peel_command_wrappers` leaves assignments to its caller, so the two are
    skipped in turn until neither moves. Each round consumes at least one word, so
    the time is linear in the words.
    """
    at = 0
    while at < len(words):
        start = at
        while at < len(words) and _ASSIGNMENT.match(words[at]):
            at += 1
        _, peeled = peel_command_wrappers(words[at:])
        at += peeled
        if at == start:
            break
    return at


def _here_string_feeds_a_shell(command: str) -> bool:
    """Whether a `<<<` in ``command`` hands its text to a shell or another code runner.

    A here-string is data for the command that receives it (#1013): `teamchat reply x
    <<< '...'` runs nothing it carries, while `bash <<< '...'` runs all of it. The
    receiver is the statement before the `<<<`, read as a pipe stage is
    (:func:`_runs_its_input`): past assignments and wrappers, only a listed data reader
    reads it as data; any other receiver, or no word before the `<<<`, counts as
    feeding a shell, since reading too much as code only costs a false positive.
    The statement split cuts a substitution at its parenthesis, so a substitution
    anywhere in the command counts against every here-string in it.
    """
    if _substitutes(command):
        return True
    for statement in _STATEMENT_BREAK.split(command):
        at = statement.find(_HERE_STRING)
        if at >= 0 and _runs_its_input(statement[:at].split()):
            return True
    return False


def _inside_quoted_word(segment: str, position: int) -> bool:
    """Whether ``position`` sits inside a quoted argument rather than in code.

    A `gh` that runs starts its word, follows a path or a substitution opener; one buried in a
    quoted argument (`--search 'gh issue view x'`) is text, not a command. The one
    quoted word that IS code is the operand of `eval` (or of a `-c` flag).
    """
    spans = shell_word_spans(segment)
    for index, (start, end) in enumerate(spans):
        if start < position < end:
            prefix = segment[start:position]
            if "$(" in prefix or "`" in prefix or not any(q in prefix for q in "'\""):
                return False
            words = [resolve_shell_word(segment[s:e]) for s, e in spans[:index]]
            return not _is_code_operand(words)
    return False


def _is_code_operand(words: list[str | None]) -> bool:
    """Whether a quoted word following ``words`` is run as shell code.

    That is the operand of `eval`, any argument of a program that runs a string as a
    command (`ssh host '...'`, `su -c '...'`, `watch '...'`), or the first operand of a
    shell invoked with a `-c` option anywhere among its options (`-c`, `-ec`, `-c -e`,
    `-euo pipefail -c`). Options end at `--` or at the first non-option word (a script
    path, or the code itself).
    """
    if words and words[-1] == _EVAL_WORD:
        return True
    if any(word is not None and word.rsplit("/", 1)[-1] in _STRING_RUNNERS for word in words):
        return True
    for shell_at in range(len(words) - 1, -1, -1):
        word = words[shell_at]
        if word is not None and word.rsplit("/", 1)[-1] in _SHELL_NAMES:
            break
    else:
        return False
    has_c = False
    skip_next = False
    for word in words[shell_at + 1 :]:
        if skip_next:
            skip_next = False
        elif word is None or word == "--" or not word.startswith(("-", "+")):
            return has_c and word == "--"
        else:
            if word.startswith("-") and not word.startswith("--") and "c" in word:
                has_c = True
            skip_next = _SHELL_OPTION_WITH_VALUE.fullmatch(word) is not None
    return has_c and not skip_next


def suggest_with_comments(command: str, view: str, noun: str) -> str:
    """``command`` with the comment request added to the view segment ``view``.

    A `--json` field list gains `,comments`; any other view gains a `--json` request
    for the title, body and comments of ``noun`` (inserted before the whitespace that
    separates it from a chained command). `--comments` is never suggested: without a
    TTY it prints only the comments and omits the body.

    ``view`` is spliced where it appears in the command; a view read out of a
    `bash -c` body or otherwise not found verbatim is returned fixed on its own.

    Raises:
        ValueError: If ``noun`` is not one of the nouns the guards cover.
    """
    if noun not in _SUGGESTED_JSON_FIELDS:
        raise ValueError(f"Unknown gh noun: {noun!r}")
    trimmed = view.rstrip()
    trailing_ws = view[len(trimmed) :]
    fixed = _with_comments(trimmed, noun) + trailing_ws
    if view in command:
        return command.replace(view, fixed, 1)
    return fixed.strip()


def _missing_fields(fields: str) -> str:
    """The `,body,comments` suffix a `--json` list lacks: the guard asks for both (#1013)."""
    present = set(fields.split(","))
    return "".join(f",{field}" for field in _REQUIRED_FIELDS if field not in present)


def _with_comments(view: str, noun: str) -> str:
    spans = shell_word_spans(view)
    for index, (start, end) in enumerate(spans):
        word = resolve_shell_word(view[start:end])
        if word is None:
            continue
        if word.startswith(_JSON_FLAG + "="):
            added = _missing_fields(word[len(_JSON_FLAG) + 1 :])
            return view[:end] + added + view[end:]
        if word == _JSON_FLAG:
            if index + 1 < len(spans):
                value_start, value_end = spans[index + 1]
                value = resolve_shell_word(view[value_start:value_end]) or ""
                return view[:value_end] + _missing_fields(value) + view[value_end:]
            return f"{view} {_SUGGESTED_JSON_FIELDS[noun]}"
    return f"{view} {_JSON_FLAG} {_SUGGESTED_JSON_FIELDS[noun]}"
