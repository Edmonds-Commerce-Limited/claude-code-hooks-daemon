"""Exact reading of a shell script's own location idiom, and of its comments.

A script that sources a file next to itself names it through a variable set
from its own path (``SCRIPT_DIR`` set by ``cd`` to the ``dirname`` of
``BASH_SOURCE[0]`` then ``pwd``). When the guard knows the path the script was
run by, that value is known, and :func:`model_script_paths` writes it in place
of each use it can prove sees it. Anything it cannot prove is left as written,
and stays uncertain to the caller.

The proof rests on :func:`scan_text`, a scan that labels every character with
the shell context it is read in (code, quoted, expansion, comment, heredoc
body), and gives up (None) wherever it cannot be sure.
"""

from __future__ import annotations

import contextvars
import logging
import os
import posixpath
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs

logger = logging.getLogger(__name__)
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir

#: Context labels, one per character of the scanned text.
CODE: Final[str] = "c"
SINGLE: Final[str] = "s"
DOUBLE: Final[str] = "d"
BRACE: Final[str] = "b"
ARITH: Final[str] = "a"
TICK: Final[str] = "k"
COMMENT: Final[str] = "m"
BODY: Final[str] = "h"

# Frame kinds. The code frames are read as commands.
_TOP: Final[str] = "top"
_SUB: Final[str] = "sub"
_PAREN: Final[str] = "paren"
_IF: Final[str] = "if"
_LOOP: Final[str] = "loop"
_CASE: Final[str] = "case"
_GROUP: Final[str] = "group"
_FUNCTION: Final[str] = "function"
_CODE_FRAMES: Final[frozenset[str]] = frozenset(
    {_TOP, _SUB, _PAREN, _IF, _LOOP, _CASE, _GROUP, _FUNCTION}
)
_QUOTE_SINGLE: Final[str] = "sq"
_QUOTE_ANSI: Final[str] = "ansi"
_QUOTE_DOUBLE: Final[str] = "dq"
_EXPANSION: Final[str] = "brace"
_ARITHMETIC: Final[str] = "arith"
_BACKTICK: Final[str] = "tick"

#: Characters that end a word, and after which a hash starts a comment.
_WORD_BREAKS: Final[str] = " \t\n;&|()<>"
#: Characters that end a statement in a code frame.
_STATEMENT_ENDS: Final[str] = "\n;&"
#: What may come between statements.
_SPACING: Final[str] = " \t\n;&|"
#: The quote characters, by code point (an apostrophe, a double quote, a backquote).
_APOSTROPHE: Final[str] = chr(39)
_QUOTE: Final[str] = chr(34)
_BACKQUOTE: Final[str] = chr(96)
_BACKSLASH: Final[str] = chr(92)
_QUOTE_OPENERS: Final[dict[str, str]] = {
    _APOSTROPHE: _QUOTE_SINGLE,
    _QUOTE: _QUOTE_DOUBLE,
    _BACKQUOTE: _BACKTICK,
}
_KEYWORD: Final[re.Pattern[str]] = re.compile(
    r"(if|then|else|elif|fi|while|until|for|select|do|done|case|esac|function|\{|\})"
    r"(?=[\s;&|()<>]|$)"
)
_FUNCTION_HEAD: Final[re.Pattern[str]] = re.compile(
    r"(?:function\s+[^\s(){}]+(?:\s*\(\s*\))?|[^\s(){}=$]+\s*\(\s*\))\s*$"
)
_CLOSERS: Final[dict[str, str]] = {"fi": _IF, "done": _LOOP, "esac": _CASE}
_OPENERS: Final[dict[str, str]] = {
    "if": _IF,
    "case": _CASE,
    "while": _LOOP,
    "until": _LOOP,
    "for": _LOOP,
    "select": _LOOP,
}
#: Openers whose next word is a command (a condition), not a name or subject.
_CONDITION_OPENERS: Final[frozenset[str]] = frozenset({"if", "while", "until"})
_BRANCH_WORDS: Final[dict[str, str]] = {"then": _IF, "else": _IF, "elif": _IF, "do": _LOOP}

Region = tuple[int, int]
#: How many texts' scans are kept.
_SCAN_CACHE_SIZE: Final[int] = 32
#: How many characters the scan reads between calls of its time check.
_CHECK_EVERY: Final[int] = 4096


@dataclass
class _Frame:
    kind: str
    statement_start: int
    branch: int = 0
    depth: int = 0  # arithmetic parenthesis depth
    in_double: bool = False  # an expansion opened inside double quotes


@dataclass(frozen=True)
class Statement:
    """A statement's span and the region (frame number, branch) it runs in."""

    start: int
    end: int
    region: Region


@dataclass
class Scan:
    """What :func:`scan_text` read: contexts, statements and region nesting."""

    contexts: str
    statements: list[Statement]
    #: For each frame number: its kind and the region it was opened in.
    frames: list[tuple[str, Region | None]]
    #: The region each character is read in.
    regions: list[Region]
    #: The ``case`` frames with a ``*)`` arm, which every subject reaches.
    defaults: set[int] = field(default_factory=set)
    #: The span of each ``case`` arm's pattern list, its closing parenthesis included.
    patterns: list[tuple[int, int]] = field(default_factory=list)

    def chain(self, region: Region) -> list[Region]:
        """``region`` and every region enclosing it, innermost first."""
        found = [region]
        parent = self.frames[region[0]][1]
        while parent is not None:
            found.append(parent)
            parent = self.frames[parent[0]][1]
        return found


class _UnsureError(Exception):
    """The scan cannot be sure how bash reads the text."""


#: Called every few thousand characters of a scan; may raise to stop one out of time.
SCAN_CHECK: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    "script_paths_scan_check", default=None
)
_scans: dict[str, Scan | None] = {}
_scans_lock = threading.Lock()


def scan_text(text: str) -> Scan | None:
    """Scan ``text`` as bash reads it, or None when any part is in doubt.

    Kept for the last few texts: one script's text is scanned for its comments,
    its location idiom and what it runs. Callers do not change the result.
    """
    with _scans_lock:
        if text in _scans:
            return _scans[text]
    found: Scan | None = None
    try:
        found = _Scanner(text, SCAN_CHECK.get()).run()
    except _UnsureError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a script text the scan cannot read with certainty is read as written: "
            "no comment is removed and no variable is modelled",
            level=logging.DEBUG,
        )
    with _scans_lock:
        if len(_scans) >= _SCAN_CACHE_SIZE:
            del _scans[next(iter(_scans))]
        _scans[text] = found
    return found


def shell_contexts(text: str) -> str | None:
    """One context label per character of ``text``, or None when unsure."""
    scan = scan_text(text)
    return None if scan is None else scan.contexts


def without_case_patterns(text: str) -> str:
    """``text`` with each ``case`` arm's pattern list blanked, or unchanged when unsure.

    A pattern (``/*)``, ``a|b)``) is matched against, never run; a splitter that
    does not know ``case`` would read it as a command.
    """
    scan = scan_text(text) if ")" in text else None
    if scan is None or not scan.patterns:
        return text
    keep = [True] * len(text)
    for start, end in scan.patterns:
        if "$" in text[start:end] or _BACKQUOTE in text[start:end]:
            # A pattern is expanded when matched: a substitution in it runs.
            continue
        for position in range(start, end):
            keep[position] = False
    return _blanked(text, keep)


def without_comments(text: str) -> str:
    """``text`` with each shell comment removed, or unchanged when the scan is unsure."""
    if "#" not in text:
        return text
    contexts = shell_contexts(text)
    if contexts is None:
        return text
    return "".join(char for char, label in zip(text, contexts, strict=True) if label != COMMENT)


class _Scanner:
    """One pass over the text, keeping a stack of frames."""

    def __init__(self, text: str, check: Callable[[], None] | None = None) -> None:
        self.text = text
        self.check = check
        self.labels: list[str] = [CODE] * len(text)
        self.regions: list[Region] = [(0, 0)] * len(text)
        self.stack: list[tuple[int, _Frame]] = []
        self.frames: list[tuple[str, Region | None]] = []
        self.statements: list[Statement] = []
        self.at_command = True
        self.bodies: dict[int, int] = {}
        self.defaults: set[int] = set()
        self.patterns: list[tuple[int, int]] = []

    def run(self) -> Scan:
        heredocs = scan_heredocs(self.text)
        # A backslash-newline is skipped as an escaped character in every context it ends.
        if heredocs.stopped_at is not None:
            raise _UnsureError
        if any(not heredoc.terminated for heredoc in heredocs.heredocs):
            raise _UnsureError
        self.bodies = {heredoc.body_start: heredoc.closer_end for heredoc in heredocs.heredocs}
        self._push(_TOP, 0)
        index = 0
        checked = 0
        while index < len(self.text):
            index = self._step(index)
            if self.check is not None and index - checked >= _CHECK_EVERY:
                checked = index
                self.check()
        self._end_statement(len(self.text))
        if len(self.stack) != 1:
            raise _UnsureError
        return Scan(
            "".join(self.labels),
            self.statements,
            self.frames,
            self.regions,
            self.defaults,
            self.patterns,
        )

    # Frames.

    def _top(self) -> _Frame:
        return self.stack[-1][1]

    def _region(self) -> Region:
        for number, frame in reversed(self.stack):
            if frame.kind in _CODE_FRAMES:
                return number, frame.branch
        raise _UnsureError

    def _push(self, kind: str, start: int, *, in_double: bool = False) -> None:
        parent = self._region() if self.stack else None
        self.frames.append((kind, parent))
        self.stack.append((len(self.frames) - 1, _Frame(kind, start, in_double=in_double)))

    def _pop(self, *kinds: str) -> None:
        if len(self.stack) == 1 or self._top().kind not in kinds:
            raise _UnsureError
        self.stack.pop()

    def _end_statement(self, end: int) -> None:
        frame = self._top()
        if frame.kind not in _CODE_FRAMES:
            return
        start = frame.statement_start
        while start < end and self.text[start] in _SPACING:
            start += 1
        if start < end:
            self.statements.append(Statement(start, end, self._region()))
        frame.statement_start = end + 1

    def _mark(self, start: int, end: int, label: str) -> None:
        region = self._region()
        for position in range(start, min(end, len(self.text))):
            self.labels[position] = label
            self.regions[position] = region

    # The scan.

    def _step(self, index: int) -> int:
        if index in self.bodies:
            if self._top().kind not in _CODE_FRAMES:
                raise _UnsureError
            end = self.bodies[index]
            self._mark(index, end, BODY)
            return end
        kind = self._top().kind
        if kind in _CODE_FRAMES:
            return self._code(index)
        return self._quoted(index, kind)

    def _code(self, index: int) -> int:
        text = self.text
        char = text[index]
        self._mark(index, index + 1, CODE)
        if char == _BACKSLASH:
            self._mark(index, index + 2, CODE)
            self.at_command = False
            return index + 2
        if char in " \t":
            return index + 1
        if char in _STATEMENT_ENDS or char == "|":
            redirect = char == "&" and index > 0 and text[index - 1] in "&>|<"
            joined = text.startswith("&&", index) or redirect
            if char in _STATEMENT_ENDS and not joined:
                self._end_statement(index)
            self.at_command = True
            return index + 1
        if char == "#" and (index == 0 or text[index - 1] in _WORD_BREAKS):
            end = text.find("\n", index)
            end = len(text) if end == -1 else end
            self._mark(index, end, COMMENT)
            return end
        if self.at_command:
            keyword = _KEYWORD.match(text, index)
            if keyword is not None:
                return self._keyword(keyword.group(1), index, keyword.end())
        return self._code_char(index, char)

    def _code_char(self, index: int, char: str) -> int:
        text = self.text
        opened = _QUOTE_OPENERS.get(char)
        if opened is not None:
            self._push(opened, index)
            self.at_command = False
            return index + 1
        if char == "$":
            return self._dollar(index, in_double=False)
        if char == "(":
            if text.startswith("((", index) and self.at_command:
                self._push(_ARITHMETIC, index)
                self._top().depth = 2
                return index + 2
            self._push(_SUB if index > 0 and text[index - 1] in "<>" else _PAREN, index + 1)
            self.at_command = True
            return index + 1
        if char == ")":
            frame = self._top()
            kind = frame.kind
            if kind == _CASE:
                # A pattern closes: the arm that follows is a branch of its own.
                pattern = text[frame.statement_start : index].strip().lstrip("(").strip()
                if pattern == "*":
                    self.defaults.add(self.stack[-1][0])
                self.patterns.append((frame.statement_start, index + 1))
                frame.branch += 1
                frame.statement_start = index + 1
                self.at_command = True
                return index + 1
            self._end_statement(index)
            self._pop(_SUB, _PAREN)
            self.at_command = kind == _PAREN
            return index + 1
        self.at_command = False
        return index + 1

    def _dollar(self, index: int, *, in_double: bool) -> int:
        text = self.text
        if text.startswith("$((", index):
            self._push(_ARITHMETIC, index)
            self._top().depth = 2
            return index + 3
        if text.startswith("$(", index):
            self._push(_SUB, index + 2)
            self.at_command = True
            return index + 2
        if text.startswith("${", index):
            self._push(_EXPANSION, index, in_double=in_double)
            return index + 2
        if text.startswith("$" + _APOSTROPHE, index) and not in_double:
            self._push(_QUOTE_ANSI, index)
            return index + 2
        if not in_double:
            self.at_command = False
        return index + 1

    def _keyword(self, word: str, index: int, end: int) -> int:
        self._mark(index, end, CODE)
        frame = self._top()
        if word in _OPENERS:
            self._push(_OPENERS[word], end)
            self.at_command = word in _CONDITION_OPENERS
            return end
        if word in _BRANCH_WORDS:
            if frame.kind != _BRANCH_WORDS[word]:
                raise _UnsureError
            self._end_statement(index)
            frame.branch += 1
            frame.statement_start = end
            self.at_command = True
            return end
        if word in _CLOSERS or word == "}":
            self._end_statement(index)
            if word == "}":
                self._pop(_GROUP, _FUNCTION)
            else:
                self._pop(_CLOSERS[word])
            self.at_command = False
            return end
        if word == "{":
            head = self.text[frame.statement_start : index]
            if (
                not head.strip()
                and self.statements
                and self.statements[-1].region == (self._region())
            ):
                # `f()` on its own line, its body's brace on the next.
                last = self.statements[-1]
                head = self.text[last.start : last.end]
            self._push(_FUNCTION if _FUNCTION_HEAD.search(head) else _GROUP, end)
            self.at_command = True
            return end
        # The word `function`: the body's brace follows.
        self.at_command = False
        return end

    def _quoted(self, index: int, kind: str) -> int:
        char = self.text[index]
        if kind == _QUOTE_SINGLE:
            self._mark(index, index + 1, SINGLE)
            if char == _APOSTROPHE:
                self.stack.pop()
            return index + 1
        if kind in (_QUOTE_ANSI, _BACKTICK):
            label = SINGLE if kind == _QUOTE_ANSI else TICK
            closer = _APOSTROPHE if kind == _QUOTE_ANSI else _BACKQUOTE
            width = 2 if char == _BACKSLASH else 1
            self._mark(index, index + width, label)
            if char == closer:
                self.stack.pop()
            return index + width
        if kind == _QUOTE_DOUBLE:
            return self._double(index, char)
        if kind == _EXPANSION:
            return self._expansion(index, char)
        return self._arithmetic(index, char)

    def _double(self, index: int, char: str) -> int:
        width = 2 if char == _BACKSLASH else 1
        self._mark(index, index + width, DOUBLE)
        if char == _QUOTE:
            self.stack.pop()
        elif char == _BACKQUOTE:
            self._push(_BACKTICK, index)
        elif char == "$":
            return self._dollar(index, in_double=True)
        return index + width

    def _expansion(self, index: int, char: str) -> int:
        width = 2 if char == _BACKSLASH else 1
        self._mark(index, index + width, BRACE)
        frame = self._top()
        if char == "}":
            self.stack.pop()
        elif char == _APOSTROPHE:
            if frame.in_double:
                raise _UnsureError
            self._push(_QUOTE_SINGLE, index)
        elif char == _QUOTE:
            self._push(_QUOTE_DOUBLE, index)
        elif char == _BACKQUOTE:
            self._push(_BACKTICK, index)
        elif char == "$":
            return self._dollar(index, in_double=frame.in_double)
        return index + width

    def _arithmetic(self, index: int, char: str) -> int:
        self._mark(index, index + 1, ARITH)
        frame = self._top()
        if char in _QUOTE_OPENERS or char == _BACKSLASH:
            raise _UnsureError
        if char == "$" and self.text.startswith(("$(", "${"), index):
            return self._dollar(index, in_double=False)
        if char == "(":
            frame.depth += 1
        elif char == ")":
            frame.depth -= 1
            if frame.depth == 0:
                self.stack.pop()
                self.at_command = False
        return index + 1


_NAME: Final[str] = r"[A-Za-z_][A-Za-z0-9_]*"
_Q: Final[str] = _QUOTE
#: The script's own path word, and the run script's name word, each double-quoted.
_SOURCE_WORD: Final[str] = _Q + r"\$\{BASH_SOURCE\[0\]\}" + _Q
_ZERO_WORD: Final[str] = _Q + r"\$0" + _Q
_STEPS: Final[str] = r"((?:/\.\.)*)"


def _use(braced: str, bare: str) -> str:
    return r"(?:\$\{(?P<" + braced + ">" + _NAME + r")\}|\$(?P<" + bare + ">" + _NAME + r"))"


#: NAME="$(cd "$(dirname "${BASH_SOURCE[0]}")<steps>" && pwd)", or with "$0".
_DIR_OF: Final[re.Pattern[str]] = re.compile(
    _Q
    + r"\$\(cd "
    + _Q
    + r"\$\(dirname ("
    + _SOURCE_WORD
    + "|"
    + _ZERO_WORD
    + r")\)"
    + _STEPS
    + _Q
    + r" && pwd\)"
    + _Q
)
#: NAME="$(cd "${OTHER}<steps>" && pwd)".
_CD_FROM: Final[re.Pattern[str]] = re.compile(
    _Q + r"\$\(cd " + _Q + _use("cd_braced", "cd_bare") + _STEPS + _Q + r" && pwd\)" + _Q
)
#: NAME="$(dirname "${BASH_SOURCE[0]}")".
_DIRNAME: Final[re.Pattern[str]] = re.compile(_Q + r"\$\(dirname " + _SOURCE_WORD + r"\)" + _Q)
#: NAME="${BASH_SOURCE[0]%/*}".
_SOURCE_PARENT: Final[re.Pattern[str]] = re.compile(_Q + r"\$\{BASH_SOURCE\[0\]%/\*\}" + _Q)
#: NAME="${OTHER%/*}" or NAME="${OTHER%/*/*}".
_STRIP: Final[re.Pattern[str]] = re.compile(_Q + r"\$\{(" + _NAME + r")%(/\*(?:/\*)?)\}" + _Q)
_PLAIN_TEXT: Final[str] = "[^" + _Q + "$" + _BACKQUOTE + _BACKSLASH * 2 + "]*"
#: NAME="literal text with ${OTHER} uses".
_LITERAL: Final[re.Pattern[str]] = re.compile(
    _Q + "(" + _PLAIN_TEXT + "(?:" + _use("lit_braced", "lit_bare") + _PLAIN_TEXT + ")*)" + _Q
)
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"(?:local\s+)?(" + _NAME + r")=(\S.*)", re.DOTALL)
_ANY_USE: Final[re.Pattern[str]] = re.compile(
    r"\$\{(" + _NAME + r")\}|\$(" + _NAME + r")(?![\w\[])"
)
#: The idiom that makes a relative ``${BASH_SOURCE[0]%/*}`` absolute: dead for an absolute one.
_ABSOLUTE_CASE: Final[str] = (
    "case "
    + _Q
    + r"\$({0})"
    + _Q
    + r" in\s+/\*\) ;;\s+\*\) {0}="
    + _Q
    + r"\$PWD/\${0}"
    + _Q
    + r" ;;\s+esac"
)
_QUOTE_CLASS: Final[str] = "[$" + _Q + _APOSTROPHE + _BACKSLASH * 2 + _BACKQUOTE + "]"
#: Ways a script may set a variable whose name it computes, or change word splitting.
_DYNAMIC: Final[re.Pattern[str]] = re.compile(
    r"\beval\b|\bprintf\s+-v\b"
    r"|\b(?:declare|typeset|local|export|readonly)\s+"
    r"(?:-\w*n\w*\b|(?:-\w+\s+)*[^\s=;]*" + _QUOTE_CLASS + ")"
    r"|\b(?:read|mapfile|readarray|getopts)\b[^\n;&|<>]*[\s" + _Q + r"]\$"
)
_MOVES: Final[re.Pattern[str]] = re.compile(r"\b(?:cd|pushd|popd)\b")
_TERMINATES: Final[re.Pattern[str]] = re.compile(r"exit(?:\s+(?:\d+|\$\?))?")
_LEAVES_SOURCE: Final[re.Pattern[str]] = re.compile(
    r"return\s+\d+\s+2>\s*/dev/null\s*\|\|\s*exit\s+\d+"
)
#: Commands the idiom relies on, which a script may not redefine.
_REDEFINED: Final[re.Pattern[str]] = re.compile(
    r"\b(?:function\s+)?(?:cd|pwd|dirname)\s*\(\s*\)|\bfunction\s+(?:cd|pwd|dirname)\b|\balias\b"
)


@dataclass(frozen=True)
class _Assigned:
    name: str
    value: str
    statement: Statement


@dataclass(frozen=True)
class ScriptPaths:
    """A script's text with each provable use of a modelled variable written out."""

    text: str
    #: The value of each variable whose uses were written out.
    values: dict[str, str] = field(default_factory=dict)
    #: Variables set in the script's top region by a modelled assignment.
    top_values: dict[str, str] = field(default_factory=dict)
    #: How often each variable is named where it may be set.
    settings: dict[str, int] = field(default_factory=dict)
    #: The script may set variables whose names it computes.
    dynamic: bool = False


def _dirname(word: str) -> str:
    """``dirname word``."""
    stripped = word.rstrip("/")
    if not stripped:
        return "/"
    if "/" not in stripped:
        return "."
    return stripped[: stripped.rindex("/")].rstrip("/") or "/"


def _strip_suffix(value: str, pattern: str) -> str:
    """``${value%pattern}`` for ``/*`` and ``/*/*``: the shortest matching suffix removed."""
    slashes = [index for index, char in enumerate(value) if char == "/"]
    count = pattern.count("/")
    return value if len(slashes) < count else value[: slashes[-count]]


def _absolute(value: str) -> str | None:
    return value if posixpath.isabs(value) else None


def _physical_directory(directory: str) -> str | None:
    """``directory`` when ``cd`` to it then ``pwd`` prints exactly it: it exists, no link on it."""
    # An unreadable directory cannot be shown to be what `pwd` prints: unresolved.
    if not posixpath.isabs(directory) or not path_is_dir(directory, unreadable_means=False):
        return None
    return directory if os.path.realpath(directory) == directory else None


@dataclass
class _Modeller:
    text: str
    invoked: str
    cwd: str | None
    sourced: bool
    cd_search: bool
    values: dict[str, str] = field(default_factory=dict)

    def _cd_directory(self, target: str, start: int) -> str | None:
        """What ``cd target && pwd`` prints, run at ``start``, when certain."""
        if not posixpath.isabs(target):
            dotted = target in (".", "..") or target.startswith(("./", "../"))
            if (
                self.cwd is None
                or _MOVES.search(self.text, 0, start) is not None
                or (self.cd_search and not dotted)
            ):
                return None
            target = posixpath.join(self.cwd, target)
        return _physical_directory(posixpath.normpath(target))

    def value_of(self, expression: str, start: int) -> str | None:
        """The value ``expression`` assigns, when it is one of the modelled shapes."""
        match = _DIR_OF.fullmatch(expression)
        if match is not None:
            if "BASH_SOURCE" not in match.group(1) and self.sourced:
                # `$0` names the script only when it is run, not sourced.
                return None
            return self._cd_directory(_dirname(self.invoked) + match.group(2), start)
        match = _CD_FROM.fullmatch(expression)
        if match is not None:
            base = self.values.get(match.group("cd_braced") or match.group("cd_bare"))
            return None if base is None else self._cd_directory(base + match.group(3), start)
        if _DIRNAME.fullmatch(expression):
            return _absolute(_dirname(self.invoked))
        if _SOURCE_PARENT.fullmatch(expression):
            word = self.invoked
            return _absolute(word[: word.rindex("/")] if "/" in word else word)
        match = _STRIP.fullmatch(expression)
        if match is not None:
            base = self.values.get(match.group(1))
            return None if base is None else _absolute(_strip_suffix(base, match.group(2)))
        if _LITERAL.fullmatch(expression):
            return self._literal(expression[1:-1])
        return None

    def _literal(self, inner: str) -> str | None:
        pieces: list[str] = []
        position = 0
        for use in _ANY_USE.finditer(inner):
            value = self.values.get(use.group(1) or use.group(2))
            if value is None:
                return None
            pieces.extend((inner[position : use.start()], value))
            position = use.end()
        pieces.append(inner[position:])
        return _absolute("".join(pieces))


def _settings(text: str, contexts: str) -> dict[int, str]:
    """Each place a name appears where it may be set: not after a dollar sign, not in a comment."""
    found: dict[int, str] = {}
    for match in re.finditer(r"(?<![\w$])" + _NAME, text):
        start = match.start()
        if contexts[start] == COMMENT or text[max(0, start - 2) : start] == "${":
            continue
        found[start] = match.group(0)
    return found


def _function_frame(scan: Scan, position: int) -> int | None:
    """The innermost function body the character at ``position`` is in, or None."""
    for frame, _branch in scan.chain(scan.regions[position]):
        if scan.frames[frame][0] == _FUNCTION:
            return frame
    return None


def _outside_locals(text: str, scan: Scan, settings: dict[int, str]) -> dict[int, str]:
    """``settings`` without those in a function body that first declares the name ``local``.

    Such a function sets only its own copy, gone when it returns, so a caller's
    variable of that name is unchanged by it.
    """
    first: dict[tuple[int, str], int] = {}
    for place, name in settings.items():
        frame = _function_frame(scan, place)
        if frame is not None and (frame, name) not in first:
            first[(frame, name)] = place
    scoped: set[tuple[int, str]] = set()
    for (frame, name), place in first.items():
        statement = next((s for s in scan.statements if s.start <= place < s.end), None)
        declared = statement is not None and re.fullmatch(
            r"local\s+(?:-\w+\s+)*(?:" + _NAME + r"(?:=\S*)?\s+)*" + name + r"(?:=.*)?",
            text[statement.start : statement.end].strip(),
            re.DOTALL,
        )
        if declared:
            scoped.add((frame, name))
    return {
        place: name
        for place, name in settings.items()
        if (_function_frame(scan, place), name) not in scoped
    }


def _kind(scan: Scan, region: Region) -> str:
    return scan.frames[region[0]][0]


def _region_leaves(scan: Scan, text: str, region: Region) -> bool:
    """Does every run of ``region`` end the script (an ``exit``, or a sourced file's return)?"""
    members = [statement for statement in scan.statements if statement.region == region]
    if not members or (region[1] == 0 and _kind(scan, region) == _IF):
        return False
    last = text[members[-1].start : members[-1].end].strip()
    if _TERMINATES.fullmatch(last):
        return True
    in_function = any(_kind(scan, enclosing) == _FUNCTION for enclosing in scan.chain(region))
    return not in_function and _LEAVES_SOURCE.fullmatch(last) is not None


def _repeats(scan: Scan, chain: list[Region], stop: Region) -> bool:
    """Is there a loop or a function body between the use's region and ``stop``?"""
    for region in chain:
        if region == stop:
            return False
        if _kind(scan, region) in (_LOOP, _FUNCTION):
            return True
    return True


def _harmless(
    scan: Scan, text: str, place: int, assigned: _Assigned, use: int, chain: list[Region]
) -> bool:
    """Can a setting of the name at ``place`` not change the value the use at ``use`` sees?"""
    if place > use:
        # After the use, it can only reach the use again through a loop or a later call.
        return not _repeats(scan, chain, assigned.statement.region)
    region = scan.regions[place]
    if place < assigned.statement.start:
        # Before the assignment, in straight-line code: overwritten by it.
        return all(_kind(scan, enclosing) == _TOP for enclosing in scan.chain(region))
    return region not in chain and _region_leaves(scan, text, region)


def model_script_paths(
    text: str,
    invoked: str,
    cwd: str | None,
    *,
    sourced: bool,
    cd_search: bool = False,
    settings_needed: bool = False,
) -> ScriptPaths:
    """``text`` with each use of a variable the location idiom sets written out.

    ``invoked`` is the script's path as the shell was given it (``${BASH_SOURCE[0]}``,
    and ``$0`` for a script run rather than sourced), ``cwd`` the directory it was
    run from. Only the shapes in this module are modelled; every other use is
    left as written. ``settings_needed`` asks for the settings record (for
    :func:`disturbed_name`) even when nothing is modelled; a text the scan cannot
    read is then recorded as one that may set any name.
    """
    if not settings_needed and "BASH_SOURCE" not in text and "$0" not in text:
        return ScriptPaths(text)
    scan = scan_text(text)
    if scan is None:
        return ScriptPaths(text, dynamic=settings_needed)
    if _REDEFINED.search(text):
        return ScriptPaths(text, dynamic=True)
    settings = _settings(text, scan.contexts)
    counts: dict[str, int] = {}
    for name in _outside_locals(text, scan, settings).values():
        counts[name] = counts.get(name, 0) + 1
    if any(scan.contexts[match.start()] == CODE for match in _DYNAMIC.finditer(text)):
        return ScriptPaths(text, settings=counts, dynamic=True)
    modeller = _Modeller(text, invoked, cwd, sourced, cd_search or bool(os.environ.get("CDPATH")))
    assignments: dict[str, list[_Assigned]] = {}
    top_values: dict[str, str] = {}
    for statement in scan.statements:
        match = _ASSIGNMENT.fullmatch(text[statement.start : statement.end].strip())
        if match is None or scan.contexts[statement.start] != CODE:
            continue
        name = match.group(1)
        value = modeller.value_of(match.group(2).strip(), statement.start)
        if value is None:
            continue
        modeller.values[name] = value
        assignments.setdefault(name, []).append(_Assigned(name, value, statement))
        if _kind(scan, statement.region) == _TOP:
            top_values[name] = value
    excused: set[int] = set()
    for name, found in assignments.items():
        if len(found) == 1 and posixpath.isabs(found[0].value):
            for case in re.finditer(_ABSOLUTE_CASE.format(re.escape(name)), text):
                if scan.contexts[case.start()] == CODE:
                    excused.update(range(case.start(), case.end()))
    written, values = _written_out(text, scan, assignments, settings, excused)
    return ScriptPaths(written, values, top_values, counts)


def _written_out(
    text: str,
    scan: Scan,
    assignments: dict[str, list[_Assigned]],
    settings: dict[int, str],
    excused: set[int],
) -> tuple[str, dict[str, str]]:
    pieces: list[str] = []
    position = 0
    values: dict[str, str] = {}
    for use in _ANY_USE.finditer(text):
        start = use.start()
        label = scan.contexts[start]
        found = assignments.get(use.group(1) or use.group(2), [])
        # Only a double-quoted use: unquoted, a value is split and globbed by settings
        # (IFS, globbing options) that a script sourced in the same shell may change.
        if len(found) != 1 or label != DOUBLE:
            continue
        assigned = found[0]
        chain = scan.chain(scan.regions[start])
        if start < assigned.statement.end or assigned.statement.region not in chain:
            continue
        others = [
            place
            for place, name in settings.items()
            if name == assigned.name
            and not assigned.statement.start <= place < assigned.statement.end
            and place not in excused
        ]
        if not all(_harmless(scan, text, place, assigned, start, chain) for place in others):
            continue
        pieces.extend((text[position:start], assigned.value))
        position = use.end()
        values[assigned.name] = assigned.value
    pieces.append(text[position:])
    return "".join(pieces), values


def disturbed_name(child: ScriptPaths, pinned: Mapping[str, str]) -> str | None:
    """A pinned variable a sourced script may change, or None.

    A script sourced after a parent wrote out a variable's uses runs in the
    parent's shell. It may set that variable only once, by a modelled top-level
    assignment to the same value; a script that may set names it computes may
    change any of them.
    """
    if not pinned:
        return None
    if child.dynamic:
        return next(iter(pinned))
    for name, value in pinned.items():
        count = child.settings.get(name, 0)
        if count and not (count == 1 and child.top_values.get(name) == value):
            return name
    return None


def _case_frame(scan: Scan, statement: Statement) -> int | None:
    """The ``case`` frame ``statement`` is, when it is a ``case`` compound."""
    for position in range(statement.start, statement.end):
        frame = scan.regions[position][0]
        if scan.frames[frame] == (_CASE, statement.region):
            return frame
    return None


def _always_exits(
    scan: Scan, text: str, region: Region, members: dict[Region, list[Statement]]
) -> bool:
    """Does every run of ``region`` end with an ``exit``, its own or in each ``case`` arm?"""
    found = members.get(region)
    if not found:
        return False
    last = found[-1]
    if _TERMINATES.fullmatch(text[last.start : last.end].strip()):
        return True
    frame = _case_frame(scan, last)
    if frame is None or frame not in scan.defaults:
        return False
    arms = {arm for number, arm in members if number == frame and arm > 0}
    patterns = max(
        (
            scan.regions[position][1]
            for position in range(last.start, last.end)
            if scan.regions[position][0] == frame
        ),
        default=0,
    )
    return len(arms) == patterns > 0 and all(
        _always_exits(scan, text, (frame, arm), members) for arm in arms
    )


def _blanked(text: str, keep: list[bool]) -> str:
    return "".join(
        char if kept or char == "\n" else " " for char, kept in zip(text, keep, strict=True)
    )


def executed_text(text: str, *, sourced: bool) -> tuple[str, str] | None:
    """What running ``text`` runs before going on, and its function bodies, or None.

    The first is ``text`` with function bodies blanked (they run only when called)
    and, for a sourced script, each branch that always ends in ``exit`` (it ends
    the sourcing shell, so nothing after it runs); the second holds only the
    function bodies. None when the scan is unsure.
    """
    scan = scan_text(text)
    if scan is None:
        return None
    members: dict[Region, list[Statement]] = {}
    for statement in scan.statements:
        members.setdefault(statement.region, []).append(statement)
    leaving: dict[Region, bool] = {}
    verdicts: dict[Region, tuple[bool, bool]] = {}
    for region in set(scan.regions):
        chain = scan.chain(region)
        function = any(_kind(scan, enclosing) == _FUNCTION for enclosing in chain)
        exits = False
        if sourced and not function:
            for enclosing in chain:
                if enclosing not in leaving:
                    leaving[enclosing] = _kind(scan, enclosing) != _TOP and _always_exits(
                        scan, text, enclosing, members
                    )
                exits = exits or leaving[enclosing]
        verdicts[region] = (function, function or exits)
    run = [not verdicts[region][1] for region in scan.regions]
    bodies = [verdicts[region][0] for region in scan.regions]
    return _blanked(text, run), _blanked(text, bodies)
