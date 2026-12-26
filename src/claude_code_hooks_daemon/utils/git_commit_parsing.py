"""Shared ``git commit`` command-line tokenising helpers.

ONE home for the tokeniser both ``docs_qa_commit_gate`` and
``plan_qa_commit_gate`` need to read a staged-commit-gate's Bash `command`
string into a commit message and pathspec list (Plan 00293). The two gates
previously carried byte-identical copies of this ~60-line helper table — DRY
forbids that, and the duplication is exactly how a bug shipped twice: neither
copy recognised a combined short-flag cluster (``git commit -am "msg"``) as
message-taking, so the tokeniser filed the commit MESSAGE as a pathspec, the
STAGED diff was built against a nonexistent path, and every STAGED check
silently passed on a commit it never actually examined.

git's own short-flag cluster rule (git-commit(1)): a cluster is read
letter-by-letter; a VALUE-taking letter (``m``, ``F``, ``c``, ``C``, ``u``)
ends the cluster — anything AFTER it in the same token is that flag's
attached value (``-mFOO`` means message "FOO"), and with nothing left in the
token the value is the FOLLOWING token instead (``-am "msg"`` means message
"msg"). Earlier letters in the cluster are read as independent boolean flags
(``-a`` in both examples above).
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.command_evasion import (
    SHELL_RESERVED_COMMAND_PREFIXES,
    git_subcommand_index,
    normalise_line_continuations,
)
from claude_code_hooks_daemon.utils.command_position import SHELL_NAMES
from claude_code_hooks_daemon.utils.heredoc_operators import substitution_end
from claude_code_hooks_daemon.utils.request_memo import copy_list, request_memoised
from claude_code_hooks_daemon.utils.shell_options import (
    shell_code_position,
    shell_runs_its_input,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    command_word,
    peel_command_wrappers,
)
from claude_code_hooks_daemon.utils.simple_commands import substitution_bodies

#: The commit message flags recognised as a WHOLE token (own token). The
#: `-m` attached-value spelling (`-mFOO`, `-am`) is not listed here -- it is
#: recognised by the short-flag cluster reader below, per git's own
#: cluster-parsing rule.
MESSAGE_FLAGS: Final[frozenset[str]] = frozenset({"-m", "--message"})
#: The `--message=` attached-value spelling's prefix (its own whole token,
#: unlike `-mFOO` which the cluster reader below handles).
MESSAGE_LONGFORM_PREFIX: Final[str] = "--message="
MESSAGE_JOINER: Final[str] = "\n\n"

#: git-commit flags that take a SEPARATE value token (not a pathspec) when
#: spelled as their own whole token. Kept narrow to the flags realistically
#: seen on a commit line — sufficient to stop e.g. the -m message text or an
#: --author value from being mistaken for a path, without attempting a full
#: git-commit(1) CLI parse.
VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "-m",
        "--message",
        "-F",
        "--file",
        "-c",
        "-C",
        "--reuse-message",
        "--reedit-message",
        "--fixup",
        "--squash",
        "--author",
        "--date",
        "-u",
        "--untracked-files",
    }
)

#: The short-flag LETTERS (no leading dash) that take a value, per git's own
#: cluster-parsing rule — the single-letter forms of a subset of VALUE_FLAGS.
_SHORT_VALUE_LETTERS: Final[frozenset[str]] = frozenset({"m", "F", "c", "C", "u"})

_MESSAGE_LETTER: Final[str] = "m"
_PATHSPEC_SEPARATOR: Final[str] = "--"
_GIT_TOKEN: Final[str] = "git"
_COMMIT_TOKEN: Final[str] = "commit"
ADD_TOKEN: Final[str] = "add"
UPDATE_INDEX_TOKEN: Final[str] = "update-index"
APPLY_TOKEN: Final[str] = "apply"
_PIPE: Final[str] = "|"
_INPUT_REDIRECT: Final[str] = "<"
#: Each subcommand that stages, and the name its reading goes by: git documents
#: ``stage`` as a synonym of ``add``.
_STAGING_SUBCOMMANDS: Final[dict[str, str]] = {
    ADD_TOKEN: ADD_TOKEN,
    "stage": ADD_TOKEN,
    UPDATE_INDEX_TOKEN: UPDATE_INDEX_TOKEN,
    APPLY_TOKEN: APPLY_TOKEN,
}

#: The ``-a``/``--all`` flag, which makes a commit record the WORKING TREE
#: rather than the index.
_ALL_LONG_FLAG: Final[str] = "--all"
_ALL_SHORT_LETTER: Final[str] = "a"

#: Short-flag letters taking a REQUIRED value: with nothing after them in the
#: token, the value is the FOLLOWING token. A superset of _SHORT_VALUE_LETTERS
#: above -- it also carries ``t`` (--template) -- and the two are deliberately
#: not merged: widening the set used by :func:`extract_commit_message` and
#: :func:`extract_commit_pathspecs` would change what two live commit gates
#: parse, which is not a side effect class 2a should have.
_REQUIRED_VALUE_LETTERS: Final[str] = "mcCFt"
#: Short-flag letters taking an OPTIONAL value (``-S``, ``-Skeyid``). They end
#: the cluster like any other value letter, but NEVER consume the following
#: token -- treating ``-S -a`` as "sign with key -a" would lose the ``-a``.
_OPTIONAL_VALUE_LETTERS: Final[str] = "Su"

#: Long options whose value is a SEPARATE token -- the only places a leading
#: dash can appear without being a flag of its own. Distinct from VALUE_FLAGS,
#: which mixes long and short forms and does not record whether the value is
#: required.
_LONG_FLAGS_WITH_VALUE: Final[frozenset[str]] = frozenset(
    {
        "--message",
        "--file",
        "--template",
        "--author",
        "--date",
        "--cleanup",
        "--reuse-message",
        "--reedit-message",
        "--fixup",
        "--squash",
        "--trailer",
        "--pathspec-from-file",
    }
)


def tokenise_command(command: str) -> list[str]:
    """Shell-tokenise ``command``; empty list when unparseable."""
    try:
        return linear_shlex.split(command)
    except ValueError:
        return []


def is_git_commit(tokens: list[str]) -> bool:
    """True when a ``commit`` token follows a ``git`` token.

    Tokenisation keeps quoted strings whole, so prose like
    ``echo 'git commit is fun'`` does not match.
    """
    for index, token in enumerate(tokens):
        if token == _GIT_TOKEN and _COMMIT_TOKEN in tokens[index + 1 :]:
            return True
    return False


def _short_cluster_value_letter(token: str) -> tuple[str, str | None] | None:
    """The value-taking letter in a short-flag CLUSTER, and its attached value.

    ``token`` must be a single-dash cluster of two or more alphabetic
    characters (``-am``, ``-ma``) — a lone ``-m``/other whole-token flag is
    handled by the callers before this is ever reached. Returns ``None`` when
    ``token`` isn't such a cluster, or none of its letters take a value (pure
    boolean cluster, e.g. ``-an``).

    When the value-taking letter is found, everything AFTER it in the same
    token is its attached value (``-mFOO`` -> ("m", "FOO")); with nothing
    left in the token the attached value is ``None`` and the caller must
    consume the FOLLOWING token instead (``-am`` -> ("m", None)).
    """
    if not token.startswith("-") or token.startswith("--") or len(token) < 3:
        return None
    letters = token[1:]
    if not letters.isalpha():
        return None
    for position, letter in enumerate(letters):
        if letter in _SHORT_VALUE_LETTERS:
            remainder = letters[position + 1 :]
            return letter, (remainder if remainder else None)
    return None


def extract_commit_message(tokens: list[str]) -> str | None:
    """The ``-m``/``--message`` payload(s), joined; None when absent.

    Recognises the whole-token forms (``-m x``, ``--message=x``), and a
    combined short-flag cluster ending or carrying ``m`` (``-am x`` -> "x";
    ``-mx``/``-amx`` -> "x" attached) per git's own cluster-parsing rule.
    """
    parts: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in MESSAGE_FLAGS and index + 1 < len(tokens):
            parts.append(tokens[index + 1])
            index += 2
            continue
        if token.startswith(MESSAGE_LONGFORM_PREFIX):
            parts.append(token[len(MESSAGE_LONGFORM_PREFIX) :])
            index += 1
            continue
        cluster = _short_cluster_value_letter(token)
        if cluster is not None:
            letter, attached = cluster
            if letter == _MESSAGE_LETTER:
                if attached is not None:
                    parts.append(attached)
                    index += 1
                    continue
                if index + 1 < len(tokens):
                    parts.append(tokens[index + 1])
                    index += 2
                    continue
            index += 1
            continue
        index += 1
    return MESSAGE_JOINER.join(parts) if parts else None


def commits_working_tree(options: list[str]) -> bool:
    """True when this ``git commit`` option run carries ``-a``/``--all``.

    ``options`` are the tokens AFTER the ``commit`` subcommand. Locating the
    subcommand is left to the caller so it can use the rigorous
    ``git_subcommand_index`` (which reads ``git -C path commit``); taking a
    whole command here would invite a weaker locator instead.

    Walks the options rather than testing each token independently, because
    whether a token IS an option depends on what came before it: an option's
    value, and anything after ``--``, are operands. ``git commit -m 'fix the
    -a flag handling'`` must not be read as committing the working tree.

    Why it matters to a caller: ``-a`` means the commit records the working
    tree, so a gate that inspects only the INDEX examines something the commit
    will not contain.
    """
    index = 0
    while index < len(options):
        option = options[index]
        index += 1
        if option == _PATHSPEC_SEPARATOR:
            return False
        if option == _ALL_LONG_FLAG:
            return True
        if not option.startswith("-") or len(option) < 2:
            continue
        if option.startswith("--"):
            # A value token is never scanned for flags: it is data, and the
            # `-a` inside a commit message is prose.
            if option in _LONG_FLAGS_WITH_VALUE:
                index += 1
            continue
        carries_all, consumes_next = _read_all_cluster(option[1:])
        if carries_all:
            return True
        if consumes_next:
            index += 1
    return False


def _read_all_cluster(letters: str) -> tuple[bool, bool]:
    """``(cluster carries -a, cluster consumes the next token)``.

    A short cluster ends at the first letter that takes a value: everything
    after it is that value. Reading straight through instead is how a
    ``-m``-attached message gets mined for flags -- and how ``-ta`` (template
    "a") and ``-Skeya`` (key id "keya") are misread as carrying ``-a``.
    """
    for position, letter in enumerate(letters):
        if letter == _ALL_SHORT_LETTER:
            return True, False
        if letter in _OPTIONAL_VALUE_LETTERS:
            return False, False
        if letter in _REQUIRED_VALUE_LETTERS:
            return False, position == len(letters) - 1
    return False, False


#: git-commit's long options, from git's own table (``git commit
#: --git-completion-helper-all``), mapped to whether each takes a REQUIRED
#: value that may be the following token. ``--gpg-sign`` and
#: ``--untracked-files`` take an OPTIONAL value, which git only ever reads
#: attached (``--gpg-sign=KEY``), so the following token stays an operand.
#: git accepts any unambiguous prefix of these names, so a caller must
#: resolve an abbreviation against the whole table, not only the value-takers.
_COMMIT_LONG_OPTIONS: Final[dict[str, bool]] = {
    "quiet": False,
    "verbose": False,
    "file": True,
    "author": True,
    "date": True,
    "message": True,
    "reedit-message": True,
    "reuse-message": True,
    "fixup": True,
    "squash": True,
    "reset-author": False,
    "trailer": True,
    "signoff": False,
    "template": True,
    "edit": False,
    "cleanup": True,
    "status": False,
    "gpg-sign": False,
    "all": False,
    "include": False,
    "interactive": False,
    "patch": False,
    "only": False,
    "no-verify": False,
    "dry-run": False,
    "short": False,
    "branch": False,
    "ahead-behind": False,
    "porcelain": False,
    "long": False,
    "null": False,
    "amend": False,
    "no-post-rewrite": False,
    "untracked-files": False,
    "pathspec-from-file": True,
    "pathspec-file-nul": False,
    "allow-empty": False,
    "allow-empty-message": False,
    "verify": False,
    "post-rewrite": False,
}
_LONG_PREFIX: Final[str] = "--"
_NEGATION_PREFIX: Final[str] = "no-"
_ASSIGNMENT_SIGN: Final[str] = "="

#: The shell's operator characters: ``shlex``'s ``punctuation_chars`` set.
#: A word made only of these is an operator, never an argument.
_OPERATOR_CHARS: Final[frozenset[str]] = frozenset("();<>|&")
#: An operator carrying one of these is a REDIRECTION, whose next word is its
#: target (or, for ``<<``, the heredoc delimiter); every other operator ends
#: the simple command.
_REDIRECT_CHARS: Final[frozenset[str]] = frozenset("<>")
#: The redirections whose next word is the input text itself, once bodies are kept.
_TEXT_REDIRECTS: Final[frozenset[str]] = frozenset({"<<", "<<<"})
_SUBSHELL_OPEN: Final[str] = "("
_SUBSHELL_CLOSE: Final[str] = ")"
_STATEMENT_SEPARATOR: Final[str] = " ; "

#: A heredoc operator and its delimiter, in any of the quoting forms bash
#: accepts. ``<<<`` (a here-string) is excluded by the lookbehind and lookahead.
_HEREDOC_OPERATOR: Final[re.Pattern[str]] = re.compile(
    r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([^\s;&|()<>'\"]+))"
)
_HEREDOC_STRIP_TABS: Final[str] = "-"
_EXIT: Final[str] = "exit"
#: A file-descriptor prefix on a redirection: ``2>``, ``10>&1``, ``{fd}>``.
#: Only at the start of a word, which the scanner guarantees.
_IO_NUMBER: Final[re.Pattern[str]] = re.compile(r"(?:\d+|\{[A-Za-z_]\w*\})(?=[<>])")
_WORD_BREAK_CHARS: Final[frozenset[str]] = frozenset(" \t;&|()<>")
_SINGLE_QUOTE: Final[str] = "'"
_DOUBLE_QUOTE: Final[str] = '"'
_BACKSLASH: Final[str] = "\\"
_NEWLINE: Final[str] = "\n"
_COMMENT_CHAR: Final[str] = "#"


def _heredoc_bodies(
    command: str, start: int, pending: list[tuple[str, bool]]
) -> tuple[int, list[str]]:
    """Index just past the bodies of ``pending`` heredocs, which begin at ``start``, and them."""
    position = start
    bodies: list[str] = []
    for delimiter, strip_tabs in pending:
        began = body_end = position
        while position < len(command):
            end = command.find(_NEWLINE, position)
            line = command[position:] if end < 0 else command[position:end]
            position = len(command) if end < 0 else end + 1
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
            body_end = position
        bodies.append(command[began:body_end])
    return position, bodies


def _lexable_text(command: str, *, keep_bodies: bool = False) -> str:
    """``command`` rewritten so a punctuation-aware ``shlex`` reads it as bash does.

    Three things bash knows that ``shlex`` does not are applied first, each
    outside quotes only: a heredoc BODY is data, so it is removed and the
    operator is left with its bare delimiter; a file-descriptor number before a
    redirection belongs to the operator, not the argument list (``2>&1``); and
    a newline ends a statement, so it becomes ``;``.

    With ``keep_bodies`` the word after a heredoc operator is its body, not its delimiter.
    """
    text = normalise_line_continuations(command)
    operators: list[int] = []  # where in `out` each pending heredoc's operator stands
    out: list[str] = []
    quote: str | None = None
    pending: list[tuple[str, bool]] = []
    word_start = True
    index = 0
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char == _BACKSLASH and quote == _DOUBLE_QUOTE and index + 1 < len(text):
                out.append(text[index : index + 2])
                index += 2
                continue
            out.append(char)
            index += 1
            if char == quote:
                quote = None
            continue
        if char == _NEWLINE:
            out.append(_STATEMENT_SEPARATOR)
            index, bodies = _heredoc_bodies(text, index + 1, pending)
            if keep_bodies:
                for place, body in zip(operators, bodies, strict=True):
                    out[place] = f" << {shlex.quote(body)} "
            pending, operators = [], []
            word_start = True
            continue
        if char == _BACKSLASH and index + 1 < len(text):
            out.append(text[index : index + 2])
            index += 2
            word_start = False
            continue
        if char == _COMMENT_CHAR and word_start:
            # An unquoted `#` opening a word is a comment to the end of ITS
            # line only; the newline stays so the next line is still read.
            end = text.find(_NEWLINE, index)
            index = len(text) if end < 0 else end
            continue
        if word_start:
            io_number = _IO_NUMBER.match(text, index)
            if io_number is not None:
                index = io_number.end()
                word_start = False
                continue
        heredoc = _HEREDOC_OPERATOR.match(text, index)
        if heredoc is not None:
            delimiter = next(group for group in heredoc.groups()[1:] if group is not None)
            pending.append((delimiter, heredoc.group(1) == _HEREDOC_STRIP_TABS))
            operators.append(len(out))
            out.append(f" << {shlex.quote(delimiter)} ")
            index = heredoc.end()
            word_start = True
            continue
        if char in (_SINGLE_QUOTE, _DOUBLE_QUOTE):
            quote = char
        out.append(char)
        word_start = char in _WORD_BREAK_CHARS
        index += 1
    return "".join(out)


@request_memoised(copy_list)
def command_words(command: str) -> list[str]:
    """``command`` as the words and operators bash reads, or ``[]`` when unparseable.

    The shared lexer for reading a commit line. Unlike :func:`tokenise_command`,
    an operator is its own word (``2>&1`` is ``>&``, ``1``; ``x;`` is ``x``,
    ``;``), a heredoc body is gone, and a newline is a ``;`` -- so a redirection
    or the next command can never be read as a commit's pathspec.
    """
    text = _lexable_text(command)
    try:
        return _split_words(text)
    except ValueError:
        # Unbalanced quoting: bash would not run it either, but a guard must
        # still see the words, so they are read on whitespace alone.
        return text.split()


def _split_words(text: str) -> list[str]:
    """The words of :func:`_lexable_text`'s ``text``; ValueError when a quote stays open."""
    lexer = linear_shlex.LinearShlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    # Comments were removed by _lexable_text, line by line; shlex's own
    # `#` handling would eat every later line and cut `issue#12` short.
    lexer.commenters = ""
    return list(lexer)


#: A line that names a shell before a heredoc: only then are the bodies worth reading.
_SHELL_BEFORE_HEREDOC: Final[re.Pattern[str]] = re.compile(r"sh\b[^\n]*<<")


def _words_with_shell_input(command: str) -> list[str]:
    """:func:`command_words` with the body of each heredoc in place of its delimiter,
    when a shell may read one."""
    if _SHELL_BEFORE_HEREDOC.search(command):
        try:
            return _split_words(_lexable_text(command, keep_bodies=True))
        except ValueError:
            return command_words(command)
    return command_words(command)


def _from_command_word(words: list[str]) -> list[str]:
    """``words`` less the assignments and reserved words that lead up to the command."""
    start = 0
    while start < len(words) and (
        words[start] in _BEFORE_COMMAND_WORDS or is_assignment_word(words[start])
    ):
        start += 1
    return words[start:]


def _shell_input(segment: list[str], redirected: Sequence[str]) -> str | None:
    """The text a shell run by ``segment`` reads as its commands, or None.

    ``redirected`` is the same simple command with its redirections; bash takes the last.
    """
    words = _from_command_word(segment)
    words = _from_command_word(words[peel_command_wrappers(words)[1] :])
    if not words or command_word(words[0]) not in SHELL_NAMES:
        return None
    if not shell_runs_its_input(words[1:]):
        return None
    texts = [
        redirected[index + 1]
        for index, word in enumerate(redirected[:-1])
        if word in _TEXT_REDIRECTS
    ]
    return texts[-1] if texts else None


def shell_input_texts(command: str) -> list[str]:
    """The text each shell in ``command`` reads as commands from a heredoc or here-string."""
    words = _words_with_shell_input(command)
    found: list[str] = []
    index = 0
    while index < len(words):
        end = _simple_command_end(words, index)
        text = _shell_input(commit_option_words(words, index), words[index:end])
        if text is not None:
            found.append(text)
        index = end + 1
    return found


def _simple_command_end(words: list[str], start: int) -> int:
    """The index of the operator that ends the simple command at ``start``."""
    end = start
    while end < len(words) and not (is_operator(words[end]) and not is_redirection(words[end])):
        end += 2 if is_redirection(words[end]) else 1
    return end


def is_operator(word: str) -> bool:
    """True when ``word`` is a shell operator rather than an argument."""
    return bool(word) and all(char in _OPERATOR_CHARS for char in word)


def is_redirection(word: str) -> bool:
    """True for a redirection operator, whose next word is its target."""
    return is_operator(word) and not _REDIRECT_CHARS.isdisjoint(word)


def _long_option_takes_value(option: str) -> bool:
    """Whether the long ``option`` (no ``=``) consumes the following word.

    git resolves an unambiguous prefix (``--mess``) to its option; an
    ambiguous one is an error and the commit never runs, so it consumes
    nothing here.
    """
    name = option[len(_LONG_PREFIX) :]
    if name in _COMMIT_LONG_OPTIONS:
        return _COMMIT_LONG_OPTIONS[name]
    candidates = [known for known in _COMMIT_LONG_OPTIONS if known.startswith(name)]
    if not candidates and name.startswith(_NEGATION_PREFIX):
        return False
    return len(candidates) == 1 and _COMMIT_LONG_OPTIONS[candidates[0]]


def _short_cluster_consumes_next(letters: str) -> bool:
    """Whether a short-option cluster's value is the following word.

    git reads a cluster letter by letter and the first value-taking letter
    ends it: a REQUIRED one with nothing after it takes the next word, an
    OPTIONAL one (``-S``, ``-u``) never does.
    """
    for position, letter in enumerate(letters):
        if letter in _OPTIONAL_VALUE_LETTERS:
            return False
        if letter in _REQUIRED_VALUE_LETTERS:
            return position == len(letters) - 1
    return False


def commit_option_words(words: list[str], start: int) -> list[str]:
    """The arguments of one git subcommand, from ``words[start]`` to its end.

    Stops at the operator that ends the simple command and drops every
    redirection with its target, so ``git commit -m x 2>&1 | tee log`` has the
    arguments ``-m x`` and nothing else.
    """
    arguments: list[str] = []
    index = start
    while index < len(words):
        word = words[index]
        if is_redirection(word):
            index += 2
            continue
        if is_operator(word):
            break
        arguments.append(word)
        index += 1
    return arguments


def extract_commit_pathspecs(command: str) -> list[str]:
    """The pathspecs of the first ``git commit`` in ``command``.

    A ``git commit <pathspec>...`` form commits the CURRENT WORKING TREE
    content of exactly those paths, regardless of what is (or isn't)
    staged for them — different semantics from a bare ``git commit``, which
    commits the index. Empty when the invocation has no trailing paths (a
    bare commit, or ``-a``).

    Read with :func:`command_words`, so a redirection, a heredoc, a trailing
    ``&`` or the next command is never a pathspec, and with git's own option
    table, so the value of ``-t``, ``--cleanup`` or ``--author`` is never one
    either.
    """
    words = command_words(command)
    subcommand = commit_subcommand_index(words)
    if subcommand is None:
        return []
    return commit_pathspecs(commit_option_words(words, subcommand + 1))


def commit_pathspecs(options: list[str]) -> list[str]:
    """The pathspecs among ``options``, the arguments after ``commit``."""
    pathspecs: list[str] = []
    index = 0
    while index < len(options):
        option = options[index]
        index += 1
        if option == _PATHSPEC_SEPARATOR:
            pathspecs.extend(options[index:])
            break
        if not option.startswith("-") or len(option) < 2:
            pathspecs.append(option)
            continue
        if _ASSIGNMENT_SIGN in option:
            continue
        if option.startswith(_LONG_PREFIX):
            if _long_option_takes_value(option):
                index += 1
            continue
        if _short_cluster_consumes_next(option[1:]):
            index += 1
    return pathspecs


#: ``--include`` and ``--pathspec-from-file`` as git accepts them: any
#: unambiguous prefix. ``--in`` is also ``--interactive`` and ``--pathspec-f``
#: is also ``--pathspec-file-nul``, so each has a shortest accepted spelling.
_INCLUDE_LONG_NAME: Final[str] = "include"
_INCLUDE_MIN_PREFIX: Final[int] = len("inc")
_INCLUDE_SHORT_LETTER: Final[str] = "i"
_PATHSPEC_FILE_LONG_NAME: Final[str] = "pathspec-from-file"
_PATHSPEC_FILE_MIN_PREFIX: Final[int] = len("pathspec-fr")
_AMEND_LONG_NAME: Final[str] = "amend"
_AMEND_MIN_PREFIX: Final[int] = len("am")


@dataclass(frozen=True)
class CommitForm:
    """The part of a ``git commit`` command line that decides which tree it records.

    * no ``pathspecs``: the index (``-a`` is read separately, by
      :func:`commits_working_tree`);
    * ``pathspecs``: HEAD's tree with those paths' WORKING-TREE content (the
      default ``--only``), the index ignored for them and every other staged
      change left out of the commit;
    * ``pathspecs`` with ``include``: the index, with those paths' working-tree
      content laid over it.

    ``pathspec_from_file`` means the named paths are in a file the command line
    does not carry, so the recorded tree cannot be stated from it.

    ``amend`` means the commit replaces HEAD, so its parent is HEAD's (#1089).
    """

    pathspecs: tuple[str, ...] = ()
    include: bool = False
    pathspec_from_file: bool = False
    amend: bool = False


def _long_option_is(option: str, name: str, minimum_prefix: int) -> bool:
    """Whether the long ``option`` (``--name`` or ``--name=value``) spells ``name``."""
    spelled = option[len(_LONG_PREFIX) :].partition(_ASSIGNMENT_SIGN)[0]
    return len(spelled) >= minimum_prefix and name.startswith(spelled)


def commit_includes_index(options: list[str]) -> bool:
    """True when this ``git commit`` option run carries ``-i``/``--include``.

    Walked like :func:`commits_working_tree`: an option's value, and anything
    after ``--``, is an operand, so ``-m 'about -i'`` and a file called ``-i``
    after the separator are not the flag.
    """
    index = 0
    while index < len(options):
        option = options[index]
        index += 1
        if option == _PATHSPEC_SEPARATOR:
            return False
        if not option.startswith("-") or len(option) < 2:
            continue
        if option.startswith(_LONG_PREFIX):
            if _long_option_is(option, _INCLUDE_LONG_NAME, _INCLUDE_MIN_PREFIX):
                return True
            if _ASSIGNMENT_SIGN not in option and _long_option_takes_value(option):
                index += 1
            continue
        letters = option[1:]
        for position, letter in enumerate(letters):
            if letter == _INCLUDE_SHORT_LETTER:
                return True
            if letter in _OPTIONAL_VALUE_LETTERS or letter in _REQUIRED_VALUE_LETTERS:
                if letter in _REQUIRED_VALUE_LETTERS and position == len(letters) - 1:
                    index += 1
                break
    return False


def _names_a_pathspec_file(options: list[str]) -> bool:
    """Whether an option before ``--`` is ``--pathspec-from-file``."""
    return _has_long_option(options, _PATHSPEC_FILE_LONG_NAME, _PATHSPEC_FILE_MIN_PREFIX)


def _amends(options: list[str]) -> bool:
    """Whether an option before ``--`` is ``--amend``."""
    return _has_long_option(options, _AMEND_LONG_NAME, _AMEND_MIN_PREFIX)


def _has_long_option(options: list[str], name: str, minimum_prefix: int) -> bool:
    """Whether a word before ``--`` spells the long option ``name``."""
    for option in options:
        if option == _PATHSPEC_SEPARATOR:
            return False
        if option.startswith(_LONG_PREFIX) and _long_option_is(option, name, minimum_prefix):
            return True
    return False


def extract_commit_form(command: str) -> CommitForm:
    """The :class:`CommitForm` of the first ``git commit`` in ``command``.

    The bare form (what a commit with no path named records) when the command
    holds no commit or cannot be read.
    """
    words = command_words(command)
    subcommand = commit_subcommand_index(words)
    if subcommand is None:
        return CommitForm()
    options = commit_option_words(words, subcommand + 1)
    return CommitForm(
        pathspecs=tuple(commit_pathspecs(options)),
        include=commit_includes_index(options),
        pathspec_from_file=_names_a_pathspec_file(options),
        amend=_amends(options),
    )


#: Characters that make a pathspec word something the shell, not git, resolves.
#: ``$`` covers a variable and ``$( )``; the rest are a backtick substitution,
#: a brace expansion and a home directory. A word carrying any of them names a
#: path this reading cannot state.
_SHELL_RESOLVED_CHARS: Final[str] = "$`{~"


def is_shell_resolved(word: str) -> bool:
    """Whether ``word`` is one the shell, not git, turns into a path."""
    return any(char in _SHELL_RESOLVED_CHARS for char in word)


#: Global options that point git at a different repository or work tree.
_REPOSITORY_MOVING_OPTIONS: Final[tuple[str, ...]] = ("-C", "--git-dir", "--work-tree")
_GIT_ENVIRONMENT_PREFIX: Final[str] = "GIT_"
_CHANGE_DIRECTORY_OPTION: Final[str] = "-C"
#: The repository-moving options a directory cannot stand for.
_UNSTATABLE_REPOSITORY_OPTIONS: Final[tuple[str, ...]] = ("--git-dir", "--work-tree")


@dataclass(frozen=True)
class CommitReading:
    """A command's :class:`CommitForm` and whether it can be taken at its word.

    ``certain`` is True only for the plain shape a careless agent types: ONE
    ``git commit``, run where the hook runs, in the repository the hook is in,
    naming literal paths. Only then may a gate narrow what the commit records to
    the named paths; any other shape is judged as the index with the named paths'
    working tree laid over it, which is never less than the index alone.
    """

    form: CommitForm
    certain: bool
    moves: tuple[str | None, ...] = ()
    #: False when a ``cd`` among ``moves`` may not have taken effect (``cd x;
    #: git commit``, ``cd x & git commit``, ``a || cd x``), so the commit may
    #: run where the hook does. ``-C`` moves are git's own argv and always do.
    moves_certain: bool = True
    #: Every ``git commit`` the command runs, each with its own form and moves
    #: (ledger 00474 N307). ``form`` and ``moves`` above describe the first of
    #: them, or all of them combined when there are several.
    runs: tuple[CommitRun, ...] = ()
    #: The staging runs (``git add``, ``update-index``, ``apply``) that come before
    #: the last commit (ledger 00474 N246): what they stage is part of what that
    #: commit records.
    stagings: tuple[StagingRun, ...] = ()

    @property
    def commits_all(self) -> bool:
        """Whether any of the commits carries ``-a``/``--all``."""
        return any(run.commits_all for run in self.runs)


@dataclass(frozen=True)
class CommitRun:
    """One ``git commit`` of a command: its form, and where it runs.

    ``optional_moves`` is how many LEADING entries of ``moves`` (the ``cd`` chain,
    before the ``-C`` operands) may not have taken effect.
    """

    form: CommitForm
    moves: tuple[str | None, ...]
    optional_moves: int
    commits_all: bool = False


@dataclass(frozen=True)
class StagingRun:
    """One staging run (``git add``, ``update-index`` or ``apply``) of a command, and where it runs.

    ``optional_moves`` is as in :class:`CommitRun`.
    """

    arguments: tuple[str, ...]
    moves: tuple[str | None, ...]
    optional_moves: int
    #: The :attr:`SimpleCommand.position` of the staging run.
    position: int = 0
    #: ``add``, ``update-index`` or ``apply``: the three commands that put a
    #: path into the index, each followed with its own reading.
    subcommand: str = ADD_TOKEN
    #: True when the run's stdin is fed by a pipe, a redirect or a heredoc, so
    #: input the reading cannot see (``update-index --index-info``) shapes it.
    stdin_fed: bool = False
    #: Base names of the files the command writes (``> p.patch``, ``tee``), kept
    #: for ``apply`` runs: a patch file the command writes is read at the content
    #: it has NOW, not the content the run will see.
    written_names: frozenset[str] = frozenset()


def _commit_moves(run: GitInvocation) -> tuple[str | None, ...]:
    """Where ``run`` goes from its starting directory, oldest move first.

    The ``cd``/``pushd`` chain, then the ``-C`` operands. An entry of None is a
    move this reading cannot state: an unreadable ``cd``, a word the shell
    resolves, or an option (``--git-dir``, ``--work-tree``, ``GIT_*``) that
    points git somewhere a directory cannot express.
    """
    moves: list[str | None] = [
        None if move is None or is_shell_resolved(move) else move for move in run.directory
    ]
    options = run.global_options
    for position, option in enumerate(options):
        if option == _CHANGE_DIRECTORY_OPTION:
            operand = options[position + 1] if position + 1 < len(options) else None
        elif option.startswith(_CHANGE_DIRECTORY_OPTION):
            operand = option[len(_CHANGE_DIRECTORY_OPTION) :]
        elif option.startswith(_UNSTATABLE_REPOSITORY_OPTIONS):
            operand = None
        else:
            continue
        if operand is not None and is_shell_resolved(operand):
            operand = None
        moves.append(operand)
    if any(assignment.startswith(_GIT_ENVIRONMENT_PREFIX) for assignment in run.assignments):
        moves.append(None)
    return tuple(moves)


def invocation_moves(run: GitInvocation) -> tuple[tuple[str | None, ...], int]:
    """Where ``run`` goes from its starting directory, and how many moves are optional.

    The pair ``git_facts.landing_directories`` takes, for a caller judging any git
    run rather than a commit.
    """
    return _commit_moves(run), _optional_moves(run)


def _form_of(run: GitInvocation) -> CommitForm:
    """The :class:`CommitForm` of the ``git commit`` invocation ``run``."""
    options = list(run.arguments)
    return CommitForm(
        pathspecs=tuple(commit_pathspecs(options)),
        include=commit_includes_index(options),
        pathspec_from_file=_names_a_pathspec_file(options),
        amend=_amends(options),
    )


def _optional_moves(run: GitInvocation) -> int:
    """How many leading entries of ``_commit_moves(run)`` may not have taken effect."""
    return 0 if run.moves_certain else len(run.directory)


def _commit_run(run: GitInvocation, form: CommitForm) -> CommitRun:
    """``run``, a ``git commit`` invocation, as a :class:`CommitRun` of ``form``."""
    return CommitRun(
        form=form,
        moves=_commit_moves(run),
        optional_moves=_optional_moves(run),
        commits_all=commits_working_tree(list(run.arguments)),
    )


def _combined_form(runs: Sequence[CommitRun]) -> CommitForm:
    """One form that names every pathspec of ``runs``.

    The commits record different trees, so no ``include`` can be stated for the
    whole; the reading is judged as the index plus the named paths.
    """
    pathspecs: dict[str, None] = {}
    for run in runs:
        pathspecs.update(dict.fromkeys(run.form.pathspecs))
    return CommitForm(
        pathspecs=tuple(pathspecs),
        pathspec_from_file=any(run.form.pathspec_from_file for run in runs),
        amend=any(run.form.amend for run in runs),
    )


def _staging_runs(invocations: Sequence[GitInvocation], command: str) -> tuple[StagingRun, ...]:
    """The staging runs (add, update-index, apply) that come before the last ``git commit``."""
    last_commit = max(
        (position for position, run in enumerate(invocations) if run.subcommand == _COMMIT_TOKEN),
        default=-1,
    )
    staging = [run for run in invocations[:last_commit] if run.subcommand in _STAGING_SUBCOMMANDS]
    if not staging:
        return ()
    piped = {step.position for step in simple_commands(command) if step.operator == _PIPE}
    written = _written_names(command) if any(r.subcommand == APPLY_TOKEN for r in staging) else ()
    fed = {step.position for step in simple_commands(command) if step.reads_input}
    return tuple(
        StagingRun(
            arguments=run.arguments,
            moves=_commit_moves(run),
            optional_moves=_optional_moves(run),
            position=run.position,
            subcommand=_STAGING_SUBCOMMANDS[run.subcommand],
            stdin_fed=run.position in fed or run.position in piped,
            written_names=frozenset(written),
        )
        for run in staging
    )


def _written_names(command: str) -> list[str]:
    """Base names of the files ``command`` plainly writes (redirects, ``tee``, a diff's ``--output``).

    Not only authored content: a patch is stale whoever wrote it, so a copy, a
    move or a diff's output counts too.
    """
    # Imported here: core.utils imports this package's lexers at load time.
    from claude_code_hooks_daemon.core.utils import get_bash_write_targets

    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/"}
    return [Path(path).name for path in get_bash_write_targets(hook_input)]


def read_commit_form(command: str) -> CommitReading:
    """The :class:`CommitReading` of ``command``."""
    invocations = git_invocations(command)
    commits = [run for run in invocations if run.subcommand == _COMMIT_TOKEN]
    first = extract_commit_form(command)
    runs = tuple(_commit_run(run, first if len(commits) == 1 else _form_of(run)) for run in commits)
    stagings = _staging_runs(invocations, command)
    form = first if len(runs) <= 1 else _combined_form(runs)
    moves = _commit_moves(commits[0]) if len(commits) == 1 else ()
    moves_certain = commits[0].moves_certain if len(commits) == 1 else True
    if not form.pathspecs:
        return CommitReading(
            form=form,
            certain=True,
            moves=moves,
            moves_certain=moves_certain,
            runs=runs,
            stagings=stagings,
        )
    if len(commits) != 1:
        return CommitReading(form=form, certain=False, runs=runs, stagings=stagings)
    run = commits[0]
    moves_repository = any(
        option.startswith(_REPOSITORY_MOVING_OPTIONS) for option in run.global_options
    ) or any(assignment.startswith(_GIT_ENVIRONMENT_PREFIX) for assignment in run.assignments)
    shell_resolved = any(is_shell_resolved(pathspec) for pathspec in form.pathspecs)
    return CommitReading(
        form=form,
        certain=not (run.directory or moves_repository or shell_resolved),
        moves=moves,
        moves_certain=moves_certain,
        runs=runs,
        stagings=stagings,
    )


def commit_subcommand_index(words: list[str]) -> int | None:
    """Index of the first ``commit`` subcommand of a ``git`` word, else None."""
    for position, word in enumerate(words):
        if command_word(word) != _GIT_TOKEN:
            continue
        index = git_subcommand_index(words, position)
        if index is not None and words[index] == _COMMIT_TOKEN:
            return index
    return None


#: Commands that run a string argument as shell: ``eval STRING`` and
#: ``sh -c STRING`` (any option cluster carrying ``c``).
_EVAL: Final[str] = "eval"
_DIRECTORY_CHANGERS: Final[frozenset[str]] = frozenset({"cd", "pushd"})
_DIRECTORY_POPPER: Final[str] = "popd"
_CD_OPTIONS: Final[frozenset[str]] = frozenset({"-P", "-L", "-e", "-@"})
_HOME: Final[str] = "~"
_BUILTIN: Final[str] = "builtin"
_COMMAND_PREFIX: Final[str] = "command"
#: Words that run the command after them unchanged, so a `cd` behind them moves.
_TRANSPARENT_PREFIXES: Final[frozenset[str]] = frozenset({_BUILTIN, _COMMAND_PREFIX})
_ASSIGNMENT_WORD: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def is_assignment_word(word: str) -> bool:
    """True for a ``NAME=value`` word, which sets a variable rather than naming a command."""
    return _ASSIGNMENT_WORD.match(word) is not None


@dataclass(frozen=True)
class GitInvocation:
    """One ``git`` run found in a command, and where it runs.

    ``directory`` is the chain of ``cd``/``pushd`` targets in effect, oldest
    first, relative to the command's starting directory. An entry of None is
    a change this reading cannot state (``cd -``, ``popd``, ``cd a b``).
    ``assignments`` are the ``NAME=value`` words the simple command carries.
    ``moves_certain`` is False when a ``cd`` in ``directory`` may not have taken
    effect by the time git runs (see :func:`_invocations`).
    """

    subcommand: str
    global_options: tuple[str, ...]
    arguments: tuple[str, ...]
    assignments: tuple[str, ...]
    directory: tuple[str | None, ...]
    moves_certain: bool = True
    #: Index of the simple command in :func:`simple_commands` order.
    position: int = 0


@dataclass(frozen=True)
class SimpleCommand:
    """One simple command of a command line, in the order the shell reads them.

    ``operator`` is the list operator just before it (``&&``, ``;``, ``||``...;
    empty for the first). ``directory`` and ``moves_certain`` are as on
    :class:`GitInvocation`. ``git`` is the git run it is, if any.
    """

    words: tuple[str, ...]
    directory: tuple[str | None, ...]
    moves_certain: bool
    operator: str
    position: int
    git: GitInvocation | None = None
    #: The redirections that write a file, as ``(operator, target)``. ``words``
    #: carries no redirection, so this is the only place a command's ``> file``
    #: is kept with the ``directory`` it runs in.
    redirects: tuple[tuple[str, str], ...] = ()
    #: True when the command's own words carry an input redirect, heredoc or
    #: here-string (``< f``, ``<<EOF``, ``<<< s``); a ``<`` inside a quoted
    #: argument is no redirect. A pipe into the command is not counted here.
    reads_input: bool = False


@request_memoised(copy_list)
def simple_commands(command: str, *, bodies_follow_cd: bool = False) -> list[SimpleCommand]:
    """The simple commands of ``command``.

    A string run by ``eval``/``sh -c``, and a heredoc or here-string a shell reads as its
    commands, is inlined.

    ``bodies_follow_cd`` reads a compound body (``for``/``while``/``if``/``( )``)
    that no ``cd`` of its own has moved as certainly in the directory the ``&&``
    chain before it reached; the default keeps the doubt, which the git gates rely on.
    """
    return [
        SimpleCommand(
            words=tuple(segment),
            directory=directory,
            moves_certain=not uncertain,
            operator=operator,
            position=position,
            git=_git_run(segment, directory, uncertain, position),
            redirects=redirects,
            reads_input=reads_input,
        )
        for position, (
            segment,
            directory,
            uncertain,
            operator,
            redirects,
            reads_input,
        ) in enumerate(
            _walk(_words_with_shell_input(command), (), bodies_follow_cd=bodies_follow_cd)
        )
    ]


@request_memoised(copy_list)
def git_invocations(command: str) -> list[GitInvocation]:
    """Every ``git <subcommand>`` ``command`` runs, with its directory.

    ``git`` counts wherever it is a word (``sudo git``, ``command git``,
    ``xargs git``, ``env -i git``, ``(git``), located with the same
    :func:`~claude_code_hooks_daemon.utils.command_evasion.git_subcommand_index`
    the sibling commit gates use. A string run by ``eval`` or ``sh -c`` is
    read as a command of its own, in the directory in effect. A subshell's
    ``cd`` ends with the subshell.
    """
    return [step.git for step in simple_commands(command) if step.git is not None]


def runs_git_commit(command: str) -> bool:
    """True when ``command`` runs a ``git commit``, for a gate to decide whether to look.

    The words of the command line, or a run in a string another shell is given
    (``bash -c 'git commit …'``), which is one word there, or in the input it reads.
    """
    if _COMMIT_TOKEN not in command:
        return False
    return is_git_commit(tokenise_command(command)) or any(
        run.subcommand == _COMMIT_TOKEN for run in git_invocations(command)
    )


COMMIT_TREE: Final[str] = "commit-tree"
_WRITE_TREE: Final[str] = "write-tree"


def commit_tree_runs(command: str) -> list[GitInvocation]:
    """Every ``git commit-tree`` ``command`` runs: a commit made with plumbing.

    It mostly stands in a quoted substitution (``git reset --soft "$(git commit-tree …)"``),
    which the walker takes for one word, so each substitution's body is read as well. A
    run outside quotes is then listed twice, which costs a caller nothing.
    """
    runs: list[GitInvocation] = []
    pending = [command]
    while pending:
        text = pending.pop()
        if COMMIT_TREE in text:
            runs.extend(run for run in git_invocations(text) if run.subcommand == COMMIT_TREE)
            pending.extend(substitution_bodies(text))
    return runs


def with_plumbing_commit(command: str) -> str:
    """``command``, with a ``git commit`` where its plumbing records the index.

    ``git write-tree`` and ``git commit-tree`` in one command record what a bare
    ``git commit`` in their place would (GitHub #1087). A commit gate therefore reads one
    right after the simple command that runs ``commit-tree``, with the same git options, so
    the index it judges is the one of the repository the plumbing runs in. Heredoc bodies
    and comments are gone from the answer. Any other command comes back as it is.
    """
    # The word alone decides: at worst a commit of another tree has the index judged too.
    if _WRITE_TREE not in command or not commit_tree_runs(command):
        return command
    return _with_commits_in_place(command)


def _with_commits_in_place(command: str) -> str:
    """``command`` with a ``git commit`` beside each simple command that runs ``commit-tree``."""
    out: list[str] = []
    for segment, separator in _raw_simple_commands(_lexable_text(command)):
        out.append(segment)
        if COMMIT_TREE in segment:
            out.extend(f" && {commit} " for commit in _commits_beside(segment))
        out.append(separator)
    return "".join(out)


def _commits_beside(segment: str) -> list[str]:
    """The ``git commit`` of each place where the simple command ``segment`` runs ``commit-tree``.

    A run inside a substitution is read there, with the moves made there. A run outside
    quotes is seen by the walker as well, with a doubt the substitution does not have, so
    the walker's own reading counts only when no substitution holds one.
    """
    nested = [
        run
        for body in substitution_bodies(segment)
        if COMMIT_TREE in body
        for run in git_invocations(_with_commits_in_place(body))
        if run.subcommand == _COMMIT_TOKEN
    ]
    own = [run for run in git_invocations(segment) if run.subcommand == COMMIT_TREE]
    return list(dict.fromkeys(_commit_in_the_place_of(run) for run in nested or own))


def _commit_in_the_place_of(run: GitInvocation) -> str:
    """The text of a bare ``git commit`` that runs where ``run`` does, with its git options."""
    certain = run.moves_certain and None not in run.directory
    moves = [word for move in run.directory for word in (_CHANGE_DIRECTORY_OPTION, move or "")]
    words = [_GIT_TOKEN, *(moves if certain else ()), *run.global_options, _COMMIT_TOKEN]
    commit = shlex.join([*run.assignments, *words])
    if certain:
        return commit
    # A `;` after a `cd` keeps the doubt, and the subshell ends the move.
    changes = "".join(f"cd {shlex.quote(move or '-')}; " for move in run.directory)
    return f"({changes}{commit})"


_SEPARATOR_CHARS: Final[frozenset[str]] = _OPERATOR_CHARS - _REDIRECT_CHARS
_BACKTICK: Final[str] = "`"


def _raw_simple_commands(text: str) -> list[tuple[str, str]]:
    """``text`` cut after each simple command: ``(its text, the operator character after it)``.

    ``text`` is :func:`_lexable_text`'s, so it has no comment, heredoc body or newline
    outside quotes. A quoted string, a substitution and a backtick pair are never cut.
    """
    found: list[tuple[str, str]] = []
    start = index = 0
    quote = ""
    while index < len(text):
        char = text[index]
        if char == _BACKSLASH and quote != _SINGLE_QUOTE:
            index += 2
            continue
        if quote != _SINGLE_QUOTE and (
            text.startswith("$(", index) or (not quote and text.startswith(("<(", ">("), index))
        ):
            index = substitution_end(text, index + 1) or len(text)
            continue
        if quote != _SINGLE_QUOTE and char == _BACKTICK:
            closing = text.find(_BACKTICK, index + 1)
            index = len(text) if closing < 0 else closing + 1
            continue
        if char in (_SINGLE_QUOTE, _DOUBLE_QUOTE) and quote in ("", char):
            quote = "" if quote else char
        elif not quote and char in _SEPARATOR_CHARS and not _belongs_to_redirect(text, index):
            found.append((text[start:index], char))
            start = index + 1
        index += 1
    return [*found, (text[start:], "")]


def _belongs_to_redirect(text: str, index: int) -> bool:
    """Whether the ``&`` or ``|`` at ``index`` is part of ``>&``, ``<&``, ``&>`` or ``>|``."""
    before = text[index - 1] if index else ""
    return (text[index] in "&|" and before in _REDIRECT_CHARS) or text.startswith("&>", index)


#: Operators a ``cd`` may not follow: the left side of ``||`` decides whether it
#: runs, and a pipeline stage runs it in a subshell of its own.
_MOVE_DOUBTING_PRECEDING_OPERATORS: Final[frozenset[str]] = frozenset({"||", "|", "|&"})
_AND_OPERATOR: Final[str] = "&&"
_SUBSHELL_CHARS: Final[str] = "()"


#: Words that open a compound command whose redirect follows its closer.
_GROUP_OPENERS: Final[frozenset[str]] = frozenset(
    {"{", "if", "while", "until", "for", "select", "case"}
)
_GROUP_CLOSERS: Final[frozenset[str]] = frozenset({"}", "fi", "done", "esac"})
_CASE: Final[str] = "case"
_ESAC: Final[str] = "esac"
_FUNCTION: Final[str] = "function"
_BRACE_OPEN: Final[str] = "{"
_EMPTY_PARENS: Final[str] = "()"
#: Pipeline operators: each stage runs in a subshell, so a ``cd`` in it ends there.
_PIPE_OPERATORS: Final[frozenset[str]] = frozenset({"|", "|&"})
#: Operators that end a ``case`` clause; the next pattern's ``)`` follows.
_CASE_CLAUSE_ENDS: Final[tuple[str, ...]] = (";;", ";&")


def _opens_case(segment: list[str]) -> bool:
    """Whether ``segment`` starts a ``case`` (``then case …`` does too)."""
    for word in segment:
        if word == _CASE:
            return True
        if word not in SHELL_RESERVED_COMMAND_PREFIXES:
            return False
    return False


def _group_openers(segment: list[str]) -> int:
    """How many compound commands ``segment`` opens (``then { …`` opens one)."""
    opened = 0
    for word in segment:
        if word in _GROUP_OPENERS:
            opened += 1
        elif word not in SHELL_RESERVED_COMMAND_PREFIXES:
            break
    return opened


def _leading_closers(segment: list[str]) -> int:
    """How many compound commands ``segment`` closes before any other word."""
    closed = 0
    for word in segment:
        if word not in _GROUP_CLOSERS:
            break
        closed += 1
    return closed


_Step = tuple[list[str], tuple[str | None, ...], bool, str, tuple[tuple[str, str], ...], bool]
#: The directory chain and whether it is uncertain, at one point of a walk.
_State = tuple[tuple[str | None, ...], bool]
#: A group's opening state, and the function name when the group is its body.
_Group = tuple[tuple[str | None, ...], bool, str | None]


#: A plain function name. ``arr=`` (an array assignment), ``$f`` and quoted words
#: are not names, so ``arr=()`` never makes the next ``{ … }`` a definition.
_FUNCTION_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")


def _defined_function(segment: list[str]) -> str | None:
    """The name a ``()`` that follows ``segment`` defines (``f ()``, ``function f ()``)."""
    if len(segment) == 1 or (len(segment) == 2 and segment[0] == _FUNCTION):
        return segment[-1] if _FUNCTION_NAME.fullmatch(segment[-1]) else None
    return None


def _opened_group_names(segment: list[str], defining: str | None) -> list[str | None]:
    """One entry per compound command ``segment`` opens: the function it is the body of."""
    names: list[str | None] = [None] * _group_openers(segment)
    if names and defining is not None and segment[0] == _BRACE_OPEN:
        names[0] = defining
    elif len(segment) > 2 and segment[0] == _FUNCTION and segment[2] == _BRACE_OPEN:
        # `function f { …`: the segment carries the `{`, and may open more groups.
        names = [segment[1], *([None] * _group_openers(segment[3:]))]
    return names


def _body_of_function_keyword(segment: list[str]) -> list[str]:
    """``segment`` less a leading ``function name {``, which is a definition, not a command."""
    if len(segment) > 2 and segment[0] == _FUNCTION and segment[2] == _BRACE_OPEN:
        return segment[3:]
    return segment


#: A redirection operator that names a file it writes. ``>&`` is not one of
#: them unless its target is a name rather than a descriptor (``2>&1``, ``>&-``).
_FILE_WRITING_REDIRECTIONS: Final[frozenset[str]] = frozenset({">", ">>", ">|", "&>", "&>>", ">&"})
_DESCRIPTOR_TARGET: Final[re.Pattern[str]] = re.compile(r"\d+-?|-")


def _write_redirects(words: list[str], start: int, end: int) -> tuple[tuple[str, str], ...]:
    """The file-writing redirections among ``words[start:end]``, as ``(operator, target)``."""
    found: list[tuple[str, str]] = []
    index = start
    while index < min(end, len(words)):
        if not is_redirection(words[index]):
            index += 1
            continue
        operator = words[index]
        target = words[index + 1] if index + 1 < len(words) else ""
        index += 2
        if operator not in _FILE_WRITING_REDIRECTIONS or not target:
            continue
        if operator == ">&" and _DESCRIPTOR_TARGET.fullmatch(target):
            continue
        if target.startswith((">(", "<(")):
            continue  # a process substitution, not a file
        found.append((operator, target))
    return tuple(found)


#: A process substitution used as an argument (``<(cmd)``) feeds no stdin.
_PROCESS_SUBSTITUTION_IN: Final[str] = "<("


def _reads_input(words: list[str], start: int, end: int) -> bool:
    """Whether ``words[start:end]`` carries an input redirect, heredoc or here-string.

    A redirection is an operator WORD, so ``a < b`` inside a quoted argument is
    one word and is not read as one.
    """
    return any(
        is_redirection(word) and _INPUT_REDIRECT in word and word != _PROCESS_SUBSTITUTION_IN
        for word in words[start:end]
    )


#: A command word that is one parameter expansion (`$g`, `${g}`, `$@`, `$1`; the
#: lexer has already removed the quotes of `"$@"`).
_EXPANSION_WORD: Final[re.Pattern[str]] = re.compile(
    r"\$(\{[^}]+\}|[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?!$-])"
)
#: Words that may stand before a command word without being it.
_BEFORE_COMMAND_WORDS: Final[frozenset[str]] = frozenset(
    {*SHELL_RESERVED_COMMAND_PREFIXES, "{", "!"}
)


def _calls_through_expansion(words: list[str]) -> bool:
    """Whether a command in ``words`` is named by an expansion (`$g`, `"$@"`), so it may call anything."""
    at_command = True
    index = 0
    while index < len(words):
        word = words[index]
        if is_redirection(word):
            index += 2
            continue
        index += 1
        if is_operator(word):
            at_command = True
        elif at_command and word not in _BEFORE_COMMAND_WORDS and not _ASSIGNMENT_WORD.match(word):
            if _EXPANSION_WORD.fullmatch(word):
                return True
            at_command = False
    return False


#: A pipeline's last stage: the nesting depth at its `|`, and the state it began in.
_PipelineMark = tuple[int, _State]


def _pipeline_ended_by_operator(marks: list[_PipelineMark], depth: int) -> _State | None:
    """Where a pipeline began, when a non-pipe operator at ``depth`` ends its last stage."""
    if marks and marks[-1][0] == depth:
        return marks.pop()[1]
    return None


def _pipeline_ended_by_closer(marks: list[_PipelineMark], depth: int) -> _State | None:
    """Where a pipeline began, when a closer returns the nesting to ``depth``.

    Only a mark at exactly ``depth`` counts: the group or subshell just closed
    was that pipeline's last stage. Marks deeper than that belong to pipelines
    inside the closed group; they are dropped without restoring anything, so
    they cannot replace the directory the closer itself restores.
    """
    while marks and marks[-1][0] > depth:
        marks.pop()  # a pipeline inside the closed group: it ended with the group
    if marks and marks[-1][0] == depth:
        return marks.pop()[1]  # the closed group or subshell was itself the last stage
    return None


#: How many levels of ``eval``/``sh -c`` strings are inlined. Each level re-lexes
#: the whole remaining text, so unbounded nesting costs quadratic time; past the
#: cap the command is kept as one ordinary step and its body goes unjudged.
MAX_EVAL_NESTING: Final[int] = 4


def _walk(
    words: list[str],
    directory: tuple[str | None, ...],
    uncertain: bool = False,
    depth: int = 0,
    *,
    bodies_follow_cd: bool = False,
) -> list[_Step]:
    """The simple commands of ``words``: ``(segment, directory, uncertain, operator)``.

    A move is CERTAIN only when git cannot run unless it took effect: every
    operator from the ``cd`` on is ``&&`` (or a ``|`` of a pipeline behind one),
    and the operator before it neither makes it optional (``||``) nor private (a pipeline stage). Anything else
    (``cd nosuch; git commit``, ``cd sub & git commit``, ``a || cd sub``) may
    leave git running where it started, which ``uncertain`` records. ``cd sub || exit 1;``
    leaves no doubt either: nothing after it runs unless the move took effect.
    """
    found: list[_Step] = []
    stack: list[_State] = []
    groups: list[_Group] = []
    previous_operator = ""
    # Where the current pipeline stage began: a stage runs in a subshell, so a
    # `cd` in it is gone when the next stage starts.
    stage_start: _State = (directory, uncertain)
    last_segment: list[str] = []
    defining: str | None = None
    expecting_pattern = False
    # The last stage of each pipeline still open: the nesting depth at its `|`
    # and where the pipeline began. Bash runs that stage in a subshell, so its
    # `cd` ends with it: at the next non-pipe operator at the SAME depth, or
    # when a closer returns the nesting to it. An operator deeper than that is
    # inside a compound last stage (`ls | { cd /tmp; cat > y; }`) and ends nothing.
    pipelines: list[_PipelineMark] = []
    # Between the `||` and the end of a `cd … || exit;`, and the directory one has proven.
    ends_without_move = False
    proven: tuple[str | None, ...] | None = None
    index = 0
    while index < len(words):
        if is_operator(words[index]) and not is_redirection(words[index]):
            if words[index] == _EMPTY_PARENS:
                defining = _defined_function(last_segment)
            operator_depth: int | None = None
            in_case_pattern = expecting_pattern  # its `|` separates patterns, it pipes nothing
            # A `)` that closes a subshell or substitution brings back the state at its `(`,
            # so on its own it casts no doubt on the chain, as in `cd sub && t=$(x) && git …`.
            only_closes = bool(stack) and not expecting_pattern and set(words[index]) == {")"}
            # The lexer joins adjacent operators (`);`), so each is read in turn.
            for char in words[index]:
                if operator_depth is None and char not in _SUBSHELL_CHARS:
                    operator_depth = len(stack) + len(groups)
                if expecting_pattern and char in _SUBSHELL_CHARS:
                    # A `case` pattern's `)` (and an optional leading `(`) is
                    # not a subshell boundary.
                    expecting_pattern = char == _SUBSHELL_OPEN
                elif char == _SUBSHELL_OPEN:
                    stack.append((directory, uncertain))
                elif char == _SUBSHELL_CLOSE:
                    proven = None
                    directory, uncertain = stack.pop() if stack else (directory, uncertain)
                    stage_start = (directory, uncertain)
                    began = _pipeline_ended_by_closer(pipelines, len(stack) + len(groups))
                    if began is not None:
                        directory, uncertain = stage_start = began
            previous_operator = "".join(
                char for char in words[index] if char not in _SUBSHELL_CHARS
            )
            if operator_depth is not None and previous_operator not in _PIPE_OPERATORS:
                began = _pipeline_ended_by_operator(pipelines, operator_depth)
                if began is not None:
                    directory, uncertain = stage_start = began
            # A stage that is followed by another ends with its subshell.
            if previous_operator in _PIPE_OPERATORS:
                if (
                    operator_depth is not None
                    and not in_case_pattern
                    and not (pipelines and pipelines[-1][0] == operator_depth)
                ):
                    pipelines.append((operator_depth, stage_start))
                directory, uncertain = stage_start
            # An operator inside a compound body (`for … ; do`, `( … )`) that
            # follows no `cd` of the body's own casts no doubt on the chain: the
            # body runs only if the `&&` chain leading to it did, so it starts
            # in the directory that chain reached (GitHub #195).
            in_unmoved_body = bodies_follow_cd and any(
                frames and frames[-1][0] == directory for frames in (stack, groups)
            )
            # The next stage of a pipeline runs exactly when the pipeline does, so in
            # `cd sub && make | tee x` it has the certainty the pipeline began with.
            next_stage = previous_operator in _PIPE_OPERATORS and not in_case_pattern
            if ends_without_move and not uncertain:
                proven = directory
            ends_without_move = not groups and _exits_without_move(last_segment, words, index)
            if (
                directory
                and directory != proven
                and not ends_without_move
                and previous_operator != _AND_OPERATOR
                and not next_stage
                and not in_unmoved_body
                and not only_closes
            ):
                uncertain = True
            if previous_operator not in _PIPE_OPERATORS:
                stage_start = (directory, uncertain)
            if previous_operator.startswith(_CASE_CLAUSE_ENDS):
                expecting_pattern = True
            index += 1
            continue
        end = _simple_command_end(words, index)
        segment = [word for word in commit_option_words(words, index) if word]
        # A redirect on a group (`{ …; } > x`, `if … fi > x`) is opened by the
        # shell BEFORE the group runs, so it is read where the group began.
        # The directory the group's own `cd` reached still carries on after it.
        closers = _leading_closers(segment)
        opened_in: _State | None = None
        forgotten: _State | None = None
        pipeline_began: _State | None = None
        possibly_called = False
        if closers and groups:
            # `} done` closes two groups on one segment: the redirect belongs
            # to the outermost, so each closer word pops its own frame.
            for _ in range(min(closers, len(groups))):
                frame = groups.pop()
                opened_in = frame[:2]
                if frame[2] is not None and frame[2] not in words[end:]:
                    # A body nothing calls by name never ran, unless a later
                    # command word is an expansion (`$g`, `"$@"`) that may name it.
                    if _calls_through_expansion(words[end:]):
                        possibly_called = True
                    else:
                        forgotten = opened_in
            stage_start = opened_in if opened_in is not None else stage_start
            pipeline_began = _pipeline_ended_by_closer(pipelines, len(stack) + len(groups))
        else:
            groups.extend(
                (directory, uncertain, name) for name in _opened_group_names(segment, defining)
            )
        if segment[:1] == [_ESAC]:
            expecting_pattern = False
        elif _opens_case(segment):
            expecting_pattern = True
        defining = None
        last_segment = segment
        moved = _after_directory_change(_body_of_function_keyword(segment), directory)
        if moved != directory:
            proven = None
            uncertain = uncertain or previous_operator in _MOVE_DOUBTING_PRECEDING_OPERATORS
        directory = moved
        if forgotten is not None:
            directory, uncertain = forgotten
        if possibly_called:
            uncertain = True
        if pipeline_began is not None:
            directory, uncertain = stage_start = pipeline_began
        body = None
        if depth < MAX_EVAL_NESTING:
            body = evaluated_string(segment)
            if body is None:
                body = _shell_input(segment, words[index:end])
        if body is not None:
            # The commands of ``body`` take the shell's place; what the shell itself is
            # redirected to stays, as a step with no words, where the shell starts.
            writes = _write_redirects(words, index, end)
            if writes:
                found.append(([], directory, uncertain, previous_operator, writes, False))
            found.extend(
                _walk(
                    _words_with_shell_input(body),
                    directory,
                    uncertain,
                    depth + 1,
                    bodies_follow_cd=bodies_follow_cd,
                )
            )
        else:
            found.append(
                (
                    segment,
                    directory if opened_in is None else opened_in[0],
                    uncertain if opened_in is None else opened_in[1],
                    previous_operator,
                    _write_redirects(words, index, end),
                    _reads_input(words, index, end),
                )
            )
        index = end
    return found


def _exits_without_move(segment: list[str], words: list[str], index: int) -> bool:
    """Whether ``words[index]`` is the ``||`` of ``cd <directory> || exit [n];``.

    ``segment`` is the simple command before it. Only a ``;`` (or a line break) may follow:
    behind ``&`` or in a pipeline the ``exit`` ends a subshell, not the shell that goes on.
    """
    if segment[:1] not in (["cd"], ["pushd"]) or words[index : index + 2] != ["||", _EXIT]:
        return False
    end = index + 2
    if end < len(words) and words[end].isdecimal():
        end += 1
    return words[end : end + 1] == [_STATEMENT_SEPARATOR.strip()]


def _git_run(
    segment: list[str], directory: tuple[str | None, ...], uncertain: bool, position: int
) -> GitInvocation | None:
    """The git run ``segment`` is, or None."""
    for offset, word in enumerate(segment):
        if command_word(word) != _GIT_TOKEN:
            continue
        subcommand = git_subcommand_index(segment, offset)
        if subcommand is None:
            return None
        return GitInvocation(
            subcommand=segment[subcommand],
            global_options=tuple(segment[offset + 1 : subcommand]),
            arguments=tuple(segment[subcommand + 1 :]),
            assignments=tuple(word for word in segment[:offset] if _ASSIGNMENT_WORD.match(word)),
            directory=directory,
            moves_certain=not uncertain,
            position=position,
        )
    return None


def evaluated_string(segment: list[str]) -> str | None:
    """The string ``eval``/``sh -c`` runs as shell, or None when there is none."""
    for position, word in enumerate(segment):
        name = command_word(word)
        if name == _EVAL:
            return " ".join(segment[position + 1 :])
        if name in SHELL_NAMES:
            code = shell_code_position(segment[position + 1 :])
            return None if code is None else segment[position + 1 + code]
    return None


def _after_directory_change(
    segment: list[str], directory: tuple[str | None, ...]
) -> tuple[str | None, ...]:
    """``directory`` after ``segment`` when it is a ``cd``/``pushd``/``popd``."""
    words = segment
    while words and (
        words[0] in SHELL_RESERVED_COMMAND_PREFIXES or words[0] in _TRANSPARENT_PREFIXES
    ):
        if words[0] == _COMMAND_PREFIX:
            words = words[1:]
            if words[:1] == ["-p"]:
                words = words[1:]
            if words[:1] and words[0].startswith("-"):
                return directory  # `command -v cd` looks `cd` up, it does not run it
            continue
        words = words[1:]
    if not words:
        return directory
    name = command_word(words[0])
    if name == _DIRECTORY_POPPER:
        return (*directory, None)
    if name not in _DIRECTORY_CHANGERS:
        return directory
    operands = list(words[1:])
    while operands and operands[0] in _CD_OPTIONS:
        operands = operands[1:]
    if operands and operands[0] == _PATHSPEC_SEPARATOR:
        operands = operands[1:]
    if not operands:
        return (*directory, _HOME)
    if len(operands) > 1 or operands[0].startswith("-") or operands[0].startswith("+"):
        return (*directory, None)
    return (*directory, operands[0])
