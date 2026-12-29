"""Whether a command line only reads through ``gh api``, statement by statement.

:func:`only_reads_through_gh` reads a small part of the shell's grammar: a list of simple
commands, pipes, ``for`` loops over words, substitutions and redirects to files. Each ``gh``
statement must be a ``gh api`` call that is a GET for certain, and every other statement must
run a program of a fixed list that starts nothing itself. Whatever stands outside of that part
gives the answer no, so the caller judges the line as it does without this reading.

Harmless means that nothing on the forge is deleted or written, and nothing is removed here. What
the line writes, makes or unpacks here has to be named in it, below the folder where it starts or
below a new folder of ``mktemp -d``, with no part that begins with a dot. What an archive holds is
not read. The programs, and why none of them starts one that the line names:

- ``cat``, ``cut``, ``head``, ``tail``, ``tr``, ``wc``, ``ls``: only read and print.
- ``base64``: the same; no option that names a file to write, which some versions have.
- ``grep``: prints lines; no long option but ``--color``, as some versions run a pager or a filter.
- ``sort``, ``uniq``: print lines; no long option, no file to write, no folder to work in.
- ``jq``: filters its input; only options that shape it, and no program from a file.
- ``awk``: only a written-out program without a call, a pipe, a file to write or a second program.
- ``echo``, ``printf``, ``true``, ``test``, ``[``: built into the shell; none that sets a variable.
- ``cd``, ``set --``: built in; they change the folder and the numbered arguments.
- ``sleep``: waits.
- ``mktemp``: makes a new file or folder, in no place that the line names.
- ``mkdir``: only ``-p``, and named places.
- ``git``: only ``rev-parse`` of a plain name, which prints a commit.
- ``tar``: unpacks one named archive where the line stands, with the unpackers of its own. The
  name holds no colon, behind which ``tar`` would look for the archive on another host.
- ``timeout``: in front of one of these or of ``gh api``, which is judged as if it stood alone.

Programs that send a message:

- ``teamchat``
"""

from __future__ import annotations

import itertools
import posixpath
import re
from contextlib import suppress
from dataclasses import dataclass
from typing import Final, NamedTuple

_LONGEST_LINE: Final[int] = 20_000
_DEEPEST: Final[int] = 5

_TEXT: Final[str] = "text"
_NAME: Final[str] = "name"
_RUN: Final[str] = "run"

_END_OF_TEXT: Final[str] = ""
_CLOSED: Final[str] = ")"
_DONE: Final[str] = "done"
_BREAKS: Final[frozenset[str]] = frozenset({";", "\n"})
_AND: Final[str] = "&&"
_PIPE: Final[str] = "|"
_OPERATORS: Final[tuple[str, ...]] = (_AND, "||", ";", "\n", _PIPE)

_BLANKS: Final[re.Pattern[str]] = re.compile(r"[ \t]*")
_BLANKS_AND_BREAKS: Final[re.Pattern[str]] = re.compile(r"[ \t\n]*")
_BARE_TEXT: Final[re.Pattern[str]] = re.compile(r"[^ \t\n;|&()<>'\"$`\\]+")
_TEXT_IN_QUOTES: Final[re.Pattern[str]] = re.compile(r"[^\"$`\\]+")
_EXPANSION: Final[re.Pattern[str]] = re.compile(
    r"\$(?:(?P<name>[A-Za-z_][A-Za-z0-9_]*|[0-9?#$!-])"
    r"|\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*|[0-9]+)\})"
)
#: A ``$`` in double quotes that begins nothing, as at the end of a pattern.
_SIGN_ALONE: Final[re.Pattern[str]] = re.compile(r'\$(?=["\s|)])')
_ENDS_A_WORD: Final[frozenset[str]] = frozenset(" \t\n;|&()<>")
_REDIRECT: Final[re.Pattern[str]] = re.compile(r">&[0-9](?![^ \t\n;|&)])|&>>?|>>|>\||>(?!&)")
_TO_A_DESCRIPTOR: Final[str] = ">&"
_LOOP: Final[re.Pattern[str]] = re.compile(
    r"for[ \t]+(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]+in(?=[ \t])"
)
_BODY: Final[re.Pattern[str]] = re.compile(r"[ \t\n]*do(?=[ \t\n])")
_LOOP_END: Final[re.Pattern[str]] = re.compile(r"done(?=[ \t\n;|&)<>]|\Z)")
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)=")

#: Text that stays one word without quotes and is no pattern of file names.
_PLAIN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_./:,@%+=-]+")
#: The same with the sign that begins a query. Behind plain text it can only match names that
#: begin with that text, so it adds no option.
_PLAIN_ADDRESS: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_./:,@%+=?-]+")
#: The names a line may give a value: one letter, digits behind it, and a closed list. A name that a
#: shell or a program may read changes what a later statement does, so any other one is not taken.
_MAY_BE_SET: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z][0-9]*"
    r"|REPO|OWNER|BRANCH|HEAD|BASE|COMMIT|NAME|FILE|SHA|RUN"
    r"|repo|owner|branch|head|base|commit|name|file|sha|run|run_id|job|tag"
)

#: Where a value without quotes may stand in an address: what is written directly in front of
#: it, and what it may hold there. The list is closed, and a value in any other place is
#: judged as before.
_ADDRESS_PART: Final[str] = r"[A-Za-z0-9_-][A-Za-z0-9_.-]*"
#: The repository in front of a place, written out or a value itself (:data:`_ANY_VALUE`).
_REPOSITORY: Final[str] = rf"(?:\$|repos/{_ADDRESS_PART}/(?:{_ADDRESS_PART}|\$))"
_PLACES: Final[tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]] = (
    (re.compile(r""), re.compile(rf"repos(?:/{_ADDRESS_PART}/{_ADDRESS_PART})?")),
    (re.compile(rf"repos/{_ADDRESS_PART}/"), re.compile(_ADDRESS_PART)),
    (re.compile(rf"{_REPOSITORY}/commits/"), re.compile(_ADDRESS_PART)),
    (re.compile(rf"{_REPOSITORY}/actions/jobs/"), re.compile(_ADDRESS_PART)),
    (
        re.compile(rf"{_REPOSITORY}/git/matching-refs/"),
        re.compile(rf"{_ADDRESS_PART}(?:/{_ADDRESS_PART})*"),
    ),
)
#: Stands for a value in what is written in front of another one. No plain text holds it.
_ANY_VALUE: Final[str] = "$"

#: How many texts a word or a name may stand for, and how long each may be, where its text
#: matters.
_MOST_TEXTS: Final[int] = 20
_LONGEST_TEXT: Final[int] = 500
#: Stands for the name of a new folder. No plain text holds its signs.
_NEW: Final[str] = "<new>"
_IN_A_NEW_FOLDER: Final[re.Pattern[str]] = re.compile(r"\A<new>(?=/|\Z)")
#: A place below the folder where the line stands. No part of it begins with a dot, so it is not
#: above that folder, and no folder or file of git or of a program's settings.
_PART: Final[str] = r"[A-Za-z0-9_,@%+=-][A-Za-z0-9_.,@%+=-]*"
_NAMED: Final[re.Pattern[str]] = re.compile(rf"(?!-)(?:\./)?{_PART}(?:/{_PART})*/?")
_NOWHERE: Final[str] = "/dev/null"

_GH: Final[str] = "gh"
_API: Final[str] = "api"
_GET: Final[str] = "GET"
_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--allow-escape-sequences",
        "--paginate",
        "--slurp",
        "--include",
        "-i",
        "--silent",
        "--verbose",
        "-XGET",
        "--method=GET",
    }
)
#: The options whose value only shapes what is printed.
_PRINTING_OPTIONS: Final[frozenset[str]] = frozenset({"--jq", "-q", "--template", "-t"})
_PRINTING_FORMS: Final[tuple[str, ...]] = ("--jq=", "--template=")
_METHOD_OPTIONS: Final[frozenset[str]] = frozenset({"-X", "--method"})

_TIMEOUT: Final[str] = "timeout"
_DURATION: Final[re.Pattern[str]] = re.compile(r"[0-9]+(?:\.[0-9]+)?[smhd]?")
#: Programs that start no other one, whatever their arguments are.
_STARTS_NOTHING: Final[frozenset[str]] = frozenset(
    {
        "cat",
        "cut",
        "echo",
        "head",
        "ls",
        "sleep",
        "tail",
        "tr",
        "true",
        "wc",
    }
)
_GREP: Final[str] = "grep"
#: A long option of ``grep`` that starts nothing.
_GREP_OPTION: Final[re.Pattern[str]] = re.compile(r"--(?:colou?r(?:=.*)?)?")
_ANY: Final[str] = r"(?s:.*)"
_FILE: Final[str] = r"[A-Za-z0-9_./][A-Za-z0-9_./-]*"
#: Any argument but the ones that make ``test`` read the index of an array, which bash evaluates.
_TESTED: Final[str] = rf"(?!-[vR]\Z){_ANY}"
_JQ_OPTION: Final[str] = r"-[cejnrsaSCM]+|--(?:raw-output|compact-output|exit-status|slurp)"
_JQ_ARGUMENT: Final[str] = rf"(?!-){_ANY}|{_JQ_OPTION}|--arg|--argjson"
#: A short option of ``sort`` other than those that name a file or a folder to write in.
_SORTED: Final[str] = rf"-[A-SU-Za-np-z0-9,.]+|{_FILE}"
_DECODED: Final[str] = rf"-[dD]|--decode|-w[0-9]*|{_FILE}"


class _Arguments(NamedTuple):
    """What a program may be given so that it starts nothing."""

    first: str
    later: str
    #: How many there may be, or None for any number.
    most: int | None = None
    #: Whether each has to be written out, or be the name of a plain word.
    known: bool = True


_HARMLESS_ARGUMENTS: Final[dict[str, _Arguments]] = {
    "[": _Arguments(_TESTED, _TESTED, known=False),
    "base64": _Arguments(_DECODED, _DECODED),
    "cd": _Arguments(_ANY, _ANY, most=1, known=False),
    "git": _Arguments(r"rev-parse", rf"--short|(?!.*\.\.){_FILE}"),
    "jq": _Arguments(_JQ_ARGUMENT, _JQ_ARGUMENT),
    "mktemp": _Arguments(r"-d", r"-d", most=1),
    "sort": _Arguments(_SORTED, _SORTED),
    "teamchat": _Arguments(r"say|reply|report|verify|status", _ANY, known=False),
    "test": _Arguments(_TESTED, _TESTED, known=False),
    # A second file is one that it writes.
    "uniq": _Arguments(r"-[cdiu]+", _FILE, most=2),
}
_CD: Final[str] = "cd"
_TAR: Final[str] = "tar"
#: The options of ``tar`` in front of the archive: to unpack it, and nothing else.
_UNPACKS: Final[re.Pattern[str]] = re.compile(r"(?=.*x)(?:-[xzjJv]+ )*-[xzjJv]*f")
_MKDIR: Final[str] = "mkdir"
#: The one option it may have.
_WITH_PARENTS: Final[str] = "-p"
_AWK: Final[str] = "awk"
_AWK_SEPARATOR: Final[re.Pattern[str]] = re.compile(r"-F.+", re.DOTALL)
#: What an awk program needs to start another one or to read one from a file.
_AWK_STARTS: Final[re.Pattern[str]] = re.compile(r"system|getline|@|(?<!\|)\|(?!\|)")
#: Behind the first of these a ``>`` may name a file to write.
_AWK_PRINTS: Final[str] = "print"
_BRACKET: Final[str] = "["
_BRACKET_END: Final[str] = "]"
_PRINTF: Final[str] = "printf"
_SET: Final[str] = "set"
_ONLY_ARGUMENTS: Final[str] = "--"
#: What may stand in front of an assignment and ``&&``: where it fails, the line reads nothing.
_SETS_UP: Final[frozenset[str]] = frozenset({_CD, "sleep"})
#: The one program whose output is taken for a plain word: a new folder's name.
_NEW_FOLDER: Final[str] = "mktemp -d"


class _NotReadError(Exception):
    """The line holds something that this module does not read."""


class _Part(NamedTuple):
    """A piece of a word: a text, a variable's name or what a substitution runs."""

    kind: str
    value: str
    quoted: bool


_Word = tuple[_Part, ...]


@dataclass(frozen=True)
class _Statement:
    """What a statement leaves behind."""

    #: The variable it sets to one plain word.
    sets: str | None = None
    #: Whether an assignment behind it and ``&&`` counts.
    sets_up: bool = False


def only_reads_through_gh(command: str) -> bool:
    """Whether every ``gh`` of ``command`` only reads, and nothing beside it does more.

    More is to start a program that is not listed, or to change a place that is not named.
    """
    if len(command) > _LONGEST_LINE:
        return False
    with suppress(_NotReadError):
        _Reader(command).read()
        return True
    return False


def _written_text(word: _Word) -> str | None:
    """The text of a word that is written out, its quotes removed."""
    if any(part.kind != _TEXT for part in word):
        return None
    return "".join(part.value for part in word)


def _beginning(word: _Word) -> str:
    """The text a word begins with, up to its first expansion."""
    texts = itertools.takewhile(lambda part: part.kind == _TEXT, word)
    return "".join(part.value for part in texts)


def _require(holds: bool) -> None:
    """Give the reading up unless ``holds``."""
    if not holds:
        raise _NotReadError


class _Reader:
    """Reads one command line from its start to its end and judges each statement on the way."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._at = 0
        #: How many loops and substitutions stand around this place, and how many of these
        #: are substitutions.
        self._levels = 0
        self._substitutions = 0
        #: Every name the line gives a value, and those that hold one plain word here.
        self._set: set[str] = set()
        self._plain: set[str] = set()
        #: Every text such a name may hold, where these are few and short.
        self._held: dict[str, tuple[str, ...]] = {}
        #: The same, kept where the chain that set it ends.
        self._given: dict[str, tuple[str, ...]] = {}
        #: The names set behind ``&&``. Where that chain ends, they may hold nothing, so they
        #: name no place from there on. In an address that only spoils the read.
        self._set_in_a_chain: list[str] = []
        #: Whether it changes files, and whether it goes to a folder it does not name.
        self._changes_files = False
        self._leaves = False

    def read(self) -> None:
        """Read the whole line.

        Raises:
            _NotReadError: When a part of it is not read or does more than reading.
        """
        self._list(_END_OF_TEXT, sure=True)
        _require(not (self._changes_files and self._leaves))

    def _list(self, end: str, *, sure: bool) -> None:
        """The statements up to ``end``. Unless ``sure``, an assignment may run never or often."""
        in_front = ";"
        counts = sure
        while True:
            self._skip(_BLANKS_AND_BREAKS)
            if self._closes(end):
                _require(in_front in _BREAKS)
                return
            loop = _LOOP.match(self._text, self._at)
            statement = self._statement() if loop is None else self._loop(loop)
            self._skip(_BLANKS)
            if end != _DONE and self._closes(end):
                self._keep(statement, in_front, counts and in_front != _PIPE)
                return
            operator = self._operator()
            self._keep(statement, in_front, counts and _PIPE not in (in_front, operator))
            if sure and operator not in (_AND, _PIPE):
                self._end_the_chain()
            if operator in _BREAKS:
                counts = sure
            else:
                counts = counts and operator == _AND and statement.sets_up
            in_front = operator

    def _inner_list(self, end: str) -> None:
        """The statements of a loop or a substitution."""
        self._levels += 1
        _require(self._levels <= _DEEPEST)
        self._list(end, sure=False)
        self._levels -= 1

    def _keep(self, statement: _Statement, in_front: str, counts: bool) -> None:
        if statement.sets is not None and counts:
            self._plain.add(statement.sets)
            if in_front == _AND:
                self._set_in_a_chain.append(statement.sets)

    def _end_the_chain(self) -> None:
        self._held.update((name, ()) for name in self._set_in_a_chain)
        self._set_in_a_chain.clear()

    def _skip(self, pattern: re.Pattern[str]) -> None:
        found = pattern.match(self._text, self._at)
        _require(found is not None)
        if found is not None:
            self._at = found.end()

    def _next(self) -> str:
        return self._text[self._at : self._at + 1]

    def _closes(self, end: str) -> bool:
        """Whether ``end`` stands here; it is read then."""
        if end == _DONE:
            found = _LOOP_END.match(self._text, self._at)
            if found is None:
                return False
            self._at = found.end()
            return True
        if self._next() != end:
            return False
        self._at += len(end)
        return True

    def _operator(self) -> str:
        for operator in _OPERATORS:
            if self._text.startswith(operator, self._at):
                self._at += len(operator)
                return operator
        raise _NotReadError

    def _loop(self, found: re.Match[str]) -> _Statement:
        """A ``for`` loop. Its variable is known in the body, and only there."""
        name = found["name"]
        self._take_name(name)
        self._at = found.end()
        items: list[_Word] = []
        self._skip(_BLANKS)
        while self._next() not in _BREAKS:
            items.append(self._word())
            self._skip(_BLANKS)
        self._at += 1
        self._skip(_BODY)
        _require(bool(items))
        if all(self._is_plain(item) for item in items):
            self._plain.add(name)
            self._remember(name, items)
        self._inner_list(_DONE)
        self._plain.discard(name)
        self._skip(_BLANKS)
        while self._redirect():
            self._skip(_BLANKS)
        return _Statement()

    def _take_name(self, name: str) -> None:
        """Give ``name`` its only value of the line."""
        _require(name not in self._set and _MAY_BE_SET.fullmatch(name) is not None)
        self._set.add(name)

    def _statement(self) -> _Statement:
        """One simple command with its redirects."""
        words: list[_Word] = []
        while True:
            self._skip(_BLANKS)
            if self._redirect():
                continue
            if self._next() in _ENDS_A_WORD or self._next() == _END_OF_TEXT:
                break
            word = self._word()
            is_descriptor = self._next() == ">" and (_written_text(word) or "").isdigit()
            if not is_descriptor:
                words.append(word)
        return self._judge(words) if words else _Statement()

    def _redirect(self) -> bool:
        """Read a redirect of the output to a file or a descriptor, if one stands here."""
        found = _REDIRECT.match(self._text, self._at)
        if found is None:
            return False
        self._at = found.end()
        if not found.group().startswith(_TO_A_DESCRIPTOR):
            self._skip(_BLANKS)
            target = self._word()
            if _written_text(target) != _NOWHERE:
                self._require_named_places([target])
        return True

    def _word(self) -> _Word:
        """The word that begins here."""
        parts: list[_Part] = []
        _require(self._next() != "#")
        while (char := self._next()) and char not in _ENDS_A_WORD:
            if char == "'":
                end = self._text.find("'", self._at + 1)
                _require(end > 0)
                parts.append(_Part(_TEXT, self._text[self._at + 1 : end], True))
                self._at = end + 1
            elif char == '"':
                self._at += 1
                parts += self._quoted()
            elif char == "$":
                parts.append(self._expansion(quoted=False))
            else:
                found = _BARE_TEXT.match(self._text, self._at)
                if found is None:
                    raise _NotReadError
                parts.append(_Part(_TEXT, found.group(), False))
                self._at = found.end()
        _require(bool(parts))
        return tuple(parts)

    def _quoted(self) -> list[_Part]:
        """The parts of a double-quoted text, whose first quote is read already."""
        parts = [_Part(_TEXT, "", True)]
        while (char := self._next()) != '"':
            if char == "$":
                parts.append(self._expansion(quoted=True))
            elif char == "\\":
                escaped = self._text[self._at + 1 : self._at + 2]
                _require(escaped not in ("", "\n"))
                kept = escaped if escaped in '"$`\\' else f"\\{escaped}"
                parts.append(_Part(_TEXT, kept, True))
                self._at += 2
            else:
                found = _TEXT_IN_QUOTES.match(self._text, self._at)
                if found is None:
                    raise _NotReadError
                parts.append(_Part(_TEXT, found.group(), True))
                self._at = found.end()
        self._at += 1
        return parts

    def _expansion(self, *, quoted: bool) -> _Part:
        """What a ``$`` begins: a variable, or a substitution, whose statements are judged."""
        if self._text.startswith("$(", self._at):
            self._at += 2
            begins = self._at
            self._substitutions += 1
            self._inner_list(_CLOSED)
            self._substitutions -= 1
            return _Part(_RUN, self._text[begins : self._at - 1].strip(), quoted)
        if quoted and _SIGN_ALONE.match(self._text, self._at):
            self._at += 1
            return _Part(_TEXT, "$", quoted)
        found = _EXPANSION.match(self._text, self._at)
        if found is None:
            raise _NotReadError
        self._at = found.end()
        return _Part(_NAME, found["name"] or found["braced"], quoted)

    def _is_one_word(self, word: _Word) -> bool:
        """Whether the shell makes exactly one word of it, which no value in it can change."""
        for place, part in enumerate(word):
            if part.quoted:
                continue
            if part.kind == _TEXT:
                begins_plainly = place or _PLAIN.match(part.value)
                allowed = _PLAIN_ADDRESS if begins_plainly else _PLAIN
                if allowed.fullmatch(part.value) is None:
                    return False
            elif part.kind == _RUN or part.value not in self._plain:
                return False
        return True

    def _is_plain(self, word: _Word) -> bool:
        """Whether the value is written out, one plain word also without quotes, and no option."""
        texts = [part.value for part in word if part.kind == _TEXT]
        return (
            all(part.kind != _NAME or part.value in self._plain for part in word)
            and all(part.kind != _RUN or part.value == _NEW_FOLDER for part in word)
            and all(not text or _PLAIN.fullmatch(text) for text in texts)
            and any(part.value for part in word)
            and not next(part.value for part in word if part.value).startswith("-")
        )

    def _remember(self, name: str, words: list[_Word]) -> None:
        """Keep every text that ``name`` may hold, one of ``words``, unless these are too many."""
        for known in (self._held, self._given):
            each = [self._texts(word, known) for word in words[: _MOST_TEXTS + 1]]
            texts = tuple(itertools.chain(*each)) if all(each) else ()
            known[name] = texts if len(texts) <= _MOST_TEXTS else ()

    def _texts(self, word: _Word, known: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
        """Every text the word may stand for, or none where one of them is not ``known``."""
        texts: tuple[str, ...] = ("",)
        for part in word:
            values: tuple[str, ...] = (part.value,)
            if part.kind == _NAME:
                values = known[part.value] if part.value in self._plain else ()
            elif part.kind == _RUN:
                values = (_NEW,) if part.value == _NEW_FOLDER else ()
            if len(texts) * len(values) > _MOST_TEXTS:
                return ()
            texts = tuple(text + value for text in texts for value in values)
            if any(len(text) > _LONGEST_TEXT for text in texts):
                return ()
        return texts

    def _are_named(self, words: list[_Word]) -> bool:
        """Whether there are words, and each names a place below this folder or a new one."""
        texts = [self._texts(word, self._held) for word in words]
        return all([texts, *texts]) and all(
            _NAMED.fullmatch(_IN_A_NEW_FOLDER.sub("x", text)) for text in itertools.chain(*texts)
        )

    def _require_named_places(self, words: list[_Word]) -> None:
        """Give up unless each of ``words``, which the line changes, is a named place."""
        _require(self._are_named(words))
        self._changes_files = True

    def _judge(self, words: list[_Word]) -> _Statement:
        """What one command leaves behind, if it only reads or starts nothing.

        Raises:
            _NotReadError: When it may do more.
        """
        first = words[0][0]
        assigned = None if first.quoted or first.kind != _TEXT else _ASSIGNMENT.match(first.value)
        if assigned is not None:
            _require(len(words) == 1 and not self._substitutions)
            self._take_name(assigned["name"])
            value = (_Part(_TEXT, first.value[assigned.end() :], False), *words[0][1:])
            name = assigned["name"] if self._is_plain(value) else None
            if name is not None:
                self._remember(name, [value])
            return _Statement(sets=name, sets_up=True)
        if _written_text(words[0]) == _TIMEOUT:
            _require(len(words) > 2)
            _require(_DURATION.fullmatch(_written_text(words[1]) or "") is not None)
            words = words[2:]
        program = _written_text(words[0])
        arguments = words[1:]
        if program == _GH:
            self._require_a_read(arguments)
            return _Statement()
        if program == _BRACKET:
            _require(bool(arguments) and _written_text(arguments[-1]) == _BRACKET_END)
            arguments = arguments[:-1]
        written = [_written_text(argument) for argument in arguments]
        allowed = _HARMLESS_ARGUMENTS.get(program or "")
        _require(all(posixpath.basename(text or "") != _GH for text in written))
        if program == _PRINTF:
            _require(bool(written) and not (written[0] or "-").startswith("-"))
        elif program == _SET:
            _require(written[:1] == [_ONLY_ARGUMENTS])
        elif program == _GREP:
            options = [text for text in map(_beginning, arguments) if text[:2] == "--"]
            _require(all(map(_GREP_OPTION.fullmatch, options)))
        elif program == _AWK:
            self._require_an_awk_that_starts_nothing(written)
        elif program == _TAR:
            _require(_UNPACKS.fullmatch(" ".join(text or "?" for text in written[:-1])) is not None)
            self._require_named_places(arguments[-1:])
        elif program == _MKDIR:
            has_option = written[:1] == [_WITH_PARENTS]
            self._require_named_places(arguments[1:] if has_option else arguments)
        elif allowed is not None:
            self._require_harmless_arguments(arguments, allowed)
            if program == _CD and not self._are_named(arguments):
                self._leaves = True
        else:
            _require(program in _STARTS_NOTHING)
        return _Statement(sets_up=program in _SETS_UP)

    def _require_an_awk_that_starts_nothing(self, arguments: list[str | None]) -> None:
        """Give up unless the program is written out, stands first and starts no other one."""
        if arguments and _AWK_SEPARATOR.fullmatch(arguments[0] or ""):
            arguments = arguments[1:]
        program = arguments[0] if arguments else None
        _require(program is not None and not program.startswith("-"))
        _require(_AWK_STARTS.search(program or "") is None)
        _require(">" not in (program or "").partition(_AWK_PRINTS)[2])

    def _require_harmless_arguments(self, words: list[_Word], allowed: _Arguments) -> None:
        """Give up unless each of ``words`` is an argument the program starts nothing for."""
        _require(allowed.most is None or len(words) <= allowed.most)
        for place, word in enumerate(words):
            text = "".join(part.value if part.kind == _TEXT else "x" for part in word)
            pattern = allowed.later if place else allowed.first
            _require(re.fullmatch(pattern, text) is not None)
            if allowed.known:
                _require(_written_text(word) is not None or self._is_plain(word))
            else:
                _require(self._is_one_word(word))

    def _require_a_read(self, words: list[_Word]) -> None:
        """Give up unless the words after ``gh`` are an ``api`` GET of exactly one address."""
        _require(bool(words) and _written_text(words[0]) == _API)
        rest = iter(words[1:])
        addresses = 0
        for word in rest:
            text = _written_text(word)
            if text in _FLAGS:
                continue
            if text in _PRINTING_OPTIONS | _METHOD_OPTIONS:
                self._require_a_harmless_value(text or "", next(rest, ()))
            elif _beginning(word).startswith(_PRINTING_FORMS):
                _require(text is not None and self._is_one_word(word))
            else:
                _require(self._is_one_word(word) and not (text or "").startswith("-"))
                _require(not _beginning(word).startswith("-"))
                _require(self._holds_its_values_in_places(word))
                addresses += 1
        _require(addresses == 1)

    def _holds_its_values_in_places(self, address: _Word) -> bool:
        """Whether each value without quotes stands in one of :data:`_PLACES`."""
        parts = [part.value if part.kind == _TEXT else _ANY_VALUE for part in address]
        for place, part in enumerate(address):
            if part.kind == _TEXT or part.quoted:
                continue
            front = "".join(parts[:place])
            texts = self._given.get(part.value, ())
            behind = "".join(parts[place + 1 :])
            if not texts or behind[:1] not in ("", "/"):
                return False
            if not any(
                before.fullmatch(front) and all(map(value.fullmatch, texts))
                for before, value in _PLACES
            ):
                return False
        return True

    def _require_a_harmless_value(self, option: str, value: _Word) -> None:
        """Give up unless ``value`` is written out and leaves the call with ``option`` a GET."""
        _require(bool(value) and _written_text(value) is not None)
        if option in _PRINTING_OPTIONS:
            _require(self._is_one_word(value))
        else:
            _require(_written_text(value) == _GET)
