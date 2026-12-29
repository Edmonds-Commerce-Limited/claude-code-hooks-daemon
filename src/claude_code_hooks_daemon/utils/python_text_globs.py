"""Which glob characters of a Python program in a command can never expand (GitHub #842).

Bash hands the program of ``python3 -c '...'`` or ``python3 - <<'E'`` on as written, so a ``*``
or ``[`` in it is Python's own. In code it is an operator or a bracket. In a string it is text,
unless the program expands, runs or writes that string. The answer relaxes a guard, so it is
closed by construction: a string counts as text only when everything the program imports, calls
or reads an attribute of is known to do none of these. Which programs no shell can read is
:func:`~claude_code_hooks_daemon.utils.shell_expansion.python_programs`' answer.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from bisect import bisect
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from itertools import pairwise
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.note_redirections import is_note, may_write_a_file, runs_no_file
from claude_code_hooks_daemon.utils.shell_expansion import python_programs
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

_GLOB_CHARACTERS: Final = frozenset("*?[")
_PYTHON: Final = "python"
#: What opens one of bash's extended groups, as in ``*(a|b)``.
GROUP_OPENING: Final = re.compile(r"[?*+@!](?=\()")

#: What a program may take from a module. ``None``: anything, as the module holds no other module
#: and nothing that opens, runs or expands a name.
_MODULES: Final[Mapping[str, frozenset[str] | None]] = {
    "collections": frozenset({"Counter", "OrderedDict", "defaultdict", "deque", "namedtuple"}),
    "itertools": None,
    "json": frozenset({"JSONDecodeError", "dumps", "load", "loads"}),
    "math": None,
    "pathlib": frozenset({"Path", "PurePath", "PurePosixPath"}),
    "re": frozenset(
        {
            "DOTALL",
            "I",
            "IGNORECASE",
            "M",
            "MULTILINE",
            "S",
            "VERBOSE",
            "X",
            "compile",
            "escape",
            "findall",
            "finditer",
            "fullmatch",
            "match",
            "search",
            "split",
            "sub",
            "subn",
        }
    ),
    "sys": frozenset({"argv", "exit", "stderr", "stdin", "stdout", "version_info"}),
    "textwrap": frozenset({"dedent", "fill", "indent", "shorten", "wrap"}),
    "time": None,
}
#: Builtins that run text, or reach a name the program does not show.
_ACTIVE_BUILTINS: Final = frozenset(
    {
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "help",
        "locals",
        "setattr",
        "vars",
    }
)
#: Methods that expand a pattern, or put text where another program can read it.
_ACTIVE_METHODS: Final = frozenset(
    {"glob", "hardlink_to", "open", "rglob", "symlink_to", "write", "write_bytes", "write_text"}
    | {"writelines"}
)
_OPEN: Final = "open"
_READ_MODES: Final = frozenset({"r", "rb", "rt"})
_WRITE_MODES: Final = frozenset({"a", "at", "w", "wt", "x", "xt"})
#: Methods that put text into a file ``open`` or ``Path`` has named.
_WRITING_METHODS: Final = frozenset({"write", "write_text", "writelines"})
_PATH: Final = "Path"
_STREAMS: Final = frozenset({"stderr", "stdout"})
#: What makes another path of a path, gives a file another name, or is no file of its own.
_LEADS_ELSEWHERE: Final = frozenset(
    {
        "copy",
        "copy_into",
        "hardlink_to",
        "iterdir",
        "joinpath",
        "move",
        "move_into",
        "parent",
        "parents",
        "relative_to",
        "rename",
        "symlink_to",
        "with_name",
        "with_stem",
        "with_suffix",
    }
    | _STREAMS
)
_TEXT_KEYWORDS: Final = frozenset({"encoding", "errors", "newline"})
#: How a program that is a command of its own begins and ends: what the shell reads before
#: it and behind it is ``others``, and ``beside`` is what follows on the line that opens a
#: here-document. The options before the program only narrow or quieten Python.
_PROGRAM_BEGINS: Final = re.compile(
    r"""(?P<others>(?:[\s\S]*(?:&&|[;\n]))?\s*)"""
    r"""(?:/usr/(?:local/)?bin/)?python[0-9.]*(?:[ ]+-[BEIOPSbqsu]+)*[ ]+"""
    r"""(?:-c[ ]+['"]|-?[ ]*<<[ ]*(['"]?)\w+\2(?P<beside>(?:[ \t;&|][^\n]*(?<!\\))?)\n)"""
)
#: A variable set to one plain word, as a command of its own. The names that a program looks
#: at are in capitals (``PATH``, ``GIT_PAGER``), so of those only a few are taken.
_SETS_A_WORD: Final = re.compile(
    r"""(?:(?<=[;\n])|(?<=&&)|\A)[ \t]*(?P<name>[a-z][a-z0-9_]*|[A-Z]|DOC|FILE|NOTE|PLAN)="""
    r"""(?P<quote>['"]?)(?P<word>[\w./-]+)(?P=quote)(?=[ \t]*(?:[;\n]|&&|\Z))"""
)
_VARIABLE: Final = re.compile(r"\$(?:(\w+)|\{(\w+)\})")
#: Stands for the program where the rest of its line is judged: runs no file, takes any word.
_PROGRAM_ITSELF: Final = "true"
_PROGRAM_ENDS: Final = re.compile(
    r"""(?:['"]|\n?\w+(?=\s*\n|\s*\Z))?(?P<others>\s*(?:(?:&&|\|\||[;\n])[\s\S]*)?)"""
)
#: ``print(..., file=f)`` writes.
_FILE_KEYWORD: Final = "file"

_RE: Final = "re"
#: What of ``re`` takes a regular expression first and never hands it back.
_TAKES_A_REGEX: Final = frozenset(
    {"compile", "findall", "finditer", "fullmatch", "match", "search", "split", "sub", "subn"}
)
#: What may give the output of a command to another one, and ``2>&1``, which does not.
_HANDS_ON: Final = re.compile(r"[|<>`]|\$\(")
_JOINED_OUTPUTS: Final = re.compile(r"2>&1(?=\s|\Z)")
#: What moves the place of a quote: a comment, a text that may hold an escaped quote, and a
#: value in braces with more than its name, which may hold quotes of its own.
_MOVES_A_QUOTE: Final = re.compile(r"(?:\A|[\s;&|()])#|\$'|\$\{\w*[^\w}]")
#: A quoted text or an escaped character. An ``awk`` program that only compares line numbers
#: holds comparison signs, and neither reads nor writes a file. A double quote that never
#: closes takes the rest, so that no quote in the rest is tried again.
_QUOTED: Final = re.compile(
    r"""(?P<lines>'(?:NR|==|!=|[<>]=?|&&|\|\||[0-9 \t])+"""
    r"""(?:\{[ \t]*print[ \t]*\}[ \t]*)?'(?![^\s;&]))"""
    r"""|'[^']*'|"(?:[^"\\]|\\.)*+(?:"|\\?\Z)|\\.""",
    re.DOTALL,
)
_BEGINS_AWK: Final = re.compile(r"(?:\A|[\n;]|&&)[ \t]*awk[ \t]+\Z")
#: What a compiled expression hands its own text back as.
_REGEX_TEXT: Final = "pattern"
#: The line that writes a here-document, taken as written, into a Python program.
_WRITES_PYTHON: Final = re.compile(
    r"""^[ \t]*cat[ \t]*(?:>[ \t]*[\w./-]+\.py[ \t]*<<[ \t]*(['"])\w+\1"""
    r"""|<<[ \t]*(['"])\w+\2[ \t]*>[ \t]*[\w./-]+\.py)[ \t]*\n""",
    re.MULTILINE,
)

_LINE_END: Final = re.compile("\n")
_QUOTES: Final = (re.compile("'"), re.compile(r'(?<!\\)"'))
#: What opens a here-document, whatever reads it, and a line that may end one.
_HERE_OPENER: Final = re.compile(r"""<<-?[ \t]*(['"]?)(?P<end>\w+)\1[^\n]*\n""")
_HERE_END: Final = re.compile(r"""^[ \t]*(\w+)(?=\s|\Z|[)"'])""", re.MULTILINE)
#: A variable the shell puts into a text it expands, and a quote escaped in one.
_PUT_IN_BY_SHELL: Final = re.compile(r'\$\w+|\$\{\w+\}|\\"')
#: What a statement that is one expression is, when Python code has a use for it.
_USED_EXPRESSIONS: Final = (ast.Call, ast.Constant, ast.Yield, ast.YieldFrom, ast.Await)


def evident_code_offsets(command: str) -> Iterator[int]:
    """The offset of each glob character that is an operator of evident Python code (#1194).

    Asked of each text between two quotes and of each here-document, whatever receives it:
    a shell given ``total = count * size`` runs no command that opens a file. A statement
    that is a bare expression (``cat * x``) may be a shell's own, so it stays judged, as does
    a text with a command substitution, which is no Python.
    """
    if _GLOB_CHARACTERS.isdisjoint(command):
        return
    texts: list[tuple[int, int]] = []
    for quote in _QUOTES:
        found = [match.start() for match in quote.finditer(command)]
        texts.extend((start + 1, end) for start, end in pairwise(found))
    texts.extend(_here_documents(command))
    for start, end in texts:
        source = command[start:end]
        if _GLOB_CHARACTERS.isdisjoint(source):
            continue
        source = _PUT_IN_BY_SHELL.sub(_as_python, source)
        offsets = _code_offsets(source)
        if offsets is None:
            continue
        bare = {
            line for first, last in _bare_expressions(source) for line in range(first, last + 1)
        }
        line_ends = [match.start() for match in _LINE_END.finditer(source)]
        for offset in offsets:
            if source[offset] in _GLOB_CHARACTERS and bisect(line_ends, offset) + 1 not in bare:
                yield start + offset


def _here_documents(command: str) -> Iterator[tuple[int, int]]:
    """Where the text of each here-document of ``command`` starts and ends."""
    ends: dict[str, list[int]] = {}
    for line in _HERE_END.finditer(command):
        ends.setdefault(line[1], []).append(line.start())
    at = 0
    while (opener := _HERE_OPENER.search(command, at)) is not None:
        found = ends.get(opener["end"], [])
        nearest = bisect(found, opener.end())
        if nearest < len(found):
            at = found[nearest]
            yield opener.end(), at
        else:
            at = opener.end("end")


def _as_python(put_in: re.Match[str]) -> str:
    """Python of the same length for what the shell puts into a text."""
    return ' "' if put_in[0].endswith('"') else re.sub(r"\W", "_", put_in[0])


def _bare_expressions(source: str) -> Iterator[tuple[int, int]]:
    """The lines of each statement of ``source`` that only names or computes a value, or that
    assigns or returns a starred one (``cat = * notes``, ``* text=auto``): neither is evident."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Expr):
            bare = not isinstance(node.value, _USED_EXPRESSIONS)
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.Return):
            sides = [*(node.targets if isinstance(node, ast.Assign) else ()), node.value]
            bare = any(
                isinstance(item, ast.Starred)
                for side in sides
                for item in (side.elts if isinstance(side, ast.Tuple) else (side,))
            )
        else:
            continue
        if bare:
            yield node.lineno, node.end_lineno or node.lineno


def literal_glob_offsets(command: str, *, whole_command: bool = False) -> Iterator[int]:
    """The offset in ``command`` of each glob character that only Python reads, as no glob."""
    if _PYTHON not in command or _GLOB_CHARACTERS.isdisjoint(command):
        return
    for start, end, writes_a_file in python_programs(command):
        source = command[start:end]
        found = _code_offsets(source)
        if found is None:
            continue
        unread = whole_command and _nothing_runs_a_note_beside(command, start, end)
        if not writes_a_file and _keeps_its_text(source, may_write_notes=unread):
            found = range(len(source))
        for offset in found:
            if source[offset] in _GLOB_CHARACTERS:
                yield start + offset


def without_regular_expressions(command: str) -> str:
    """``command`` with each literal that only Python's ``re`` reads blanked (GitHub #1195).

    A regular expression names no file. It may still choose one, so a program counts only
    when it names each file it opens itself, and does nothing else with its text.
    Length and lines stay as they are.
    """
    if _RE not in command or "(" not in command:
        return command
    programs = [(start, end) for start, end, _writes in python_programs(command)]
    programs.extend(_written_programs(command))
    out = command
    for start, end in programs:
        for first, last in _regex_literals(command[start:end]):
            text = command[start + first : start + last]
            blank = "0" + "".join("\n" if char == "\n" else " " for char in text[1:])
            out = out[: start + first] + blank + out[start + last :]
    return out


def _written_programs(command: str) -> list[tuple[int, int]]:
    """Where each Python program ``command`` writes with ``cat`` starts and ends.

    None if anything beside them may hand on what a command prints: the program may be run
    there, and its match then chooses a file.
    """
    openers = {match.end(): match.start() for match in _WRITES_PYTHON.finditer(command)}
    if not openers:
        return []
    written = [span for span in _here_documents(command) if span[0] in openers]
    beside = ""
    at = 0
    for start, end in written:
        beside += command[at : openers[start]]
        at = end
    beside += command[at:]
    beside = _without_line_numbers(_JOINED_OUTPUTS.sub("", beside))
    return [] if _HANDS_ON.search(beside) else written


def _without_line_numbers(text: str) -> str:
    """``text`` without each quoted ``awk`` program that only picks lines by their number."""
    if _MOVES_A_QUOTE.search(text) is not None:
        return text
    kept: list[str] = []
    at = 0
    for quoted in _QUOTED.finditer(text):
        kept.append(text[at : quoted.start()])
        if quoted["lines"] is None or not _BEGINS_AWK.search(text, at, quoted.start()):
            kept.append(quoted[0])
        at = quoted.end()
    return "".join([*kept, text[at:]])


def _regex_literals(source: str) -> list[tuple[int, int]]:
    """Where each literal expression given to ``re`` starts and ends in ``source``."""
    if _code_offsets(source) is None or not _keeps_its_text(source):
        return []
    tree = ast.parse(source)
    if not _names_each_file_itself(tree):
        return []
    nodes = list(ast.walk(tree))
    modules = {
        alias.asname or alias.name
        for node in nodes
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == _RE
    }
    lines = source.split("\n")
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line) + 1)

    def offset(line: int, column: int) -> int:
        # ``ast`` counts a column in bytes.
        return line_starts[line - 1] + len(lines[line - 1].encode()[:column].decode())

    spans: list[tuple[int, int]] = []
    for node in nodes:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _TAKES_A_REGEX
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in modules
            and node.args
        ):
            regex = node.args[0]
            if _is_text(regex) and regex.end_lineno and regex.end_col_offset:
                spans.append(
                    (
                        offset(regex.lineno, regex.col_offset),
                        offset(regex.end_lineno, regex.end_col_offset),
                    )
                )
    return spans


def _names_each_file_itself(tree: ast.Module) -> bool:
    """Whether each file the program opens is written out in it, none chosen by a match."""
    names = _names_of(tree, _is_text)
    opening = (_OPEN, _PATH)
    opened: set[int] = set()
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.Call) and _named(node.func) in opening:
            if not node.args or not _is_text(node.args[0], names):
                return False
            if _named(node.func) == _PATH and len(node.args) != 1:
                return False
            opened.add(id(node.func))
        elif (
            _leads_elsewhere(node)
            or (isinstance(node, ast.Attribute) and node.attr == _REGEX_TEXT)
            or (isinstance(node, ast.alias) and node.name == _PATH and node.asname is not None)
        ):
            return False
    return all(
        id(node) in opened
        for node in nodes
        if isinstance(node, (ast.Name, ast.Attribute)) and _named(node) in opening
    )


def _is_text(node: ast.expr, names: frozenset[str] = frozenset()) -> bool:
    """Whether ``node`` is a text written out, or a variable of ``names``."""
    if isinstance(node, ast.Name):
        return node.id in names
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _nothing_runs_a_note_beside(command: str, start: int, end: int) -> bool:
    """Whether every other command beside the program at ``start`` to ``end`` runs no file."""
    for first, last in scan_heredocs(command).comments:
        command = command[:first] + " " * (last - first) + command[last:]
    before = _PROGRAM_BEGINS.fullmatch(command, 0, start)
    behind = _PROGRAM_ENDS.fullmatch(command, end)
    if before is None or behind is None:
        return False
    leading, words = _with_words_set(before["others"])

    def as_run(others: str) -> str:
        return _VARIABLE.sub(lambda name: words.get(name[1] or name[2], name[0]), others)

    return all(
        # A redirection may put the note into a file that is run.
        not may_write_a_file(others) and runs_no_file(others)
        for others in (
            as_run(leading),
            as_run(_PROGRAM_ITSELF + (before["beside"] or "")),
            as_run(behind["others"]),
        )
    )


def _with_words_set(others: str) -> tuple[str, dict[str, str]]:
    """``others`` with each command that only sets a variable to a plain word taken out, and
    the words. One set twice holds a word nobody can tell, so its commands stay."""
    unquoted = mask_quoted(others, keep_double=False)
    found = [
        match
        for match in _SETS_A_WORD.finditer(others)
        if unquoted.startswith(f"{match['name']}=", match.start("name"))
    ]
    times = Counter(match["name"] for match in found)
    words = {match["name"]: match["word"] for match in found if times[match["name"]] == 1}
    for match in reversed(found):
        if match["name"] in words:
            others = others[: match.start()] + _PROGRAM_ITSELF + others[match.end() :]
    return others, words


def literal_group_offsets(command: str, *, whole_command: bool = False) -> Iterator[int]:
    """The offset in ``command`` of each group opener only Python reads, as no glob (#1107).

    ``^[^#]*(?:a|b)`` given to ``re`` is text for the same reason a ``*`` in it is, and so is
    ``**(b)`` written into a note.
    """
    if _PYTHON not in command or GROUP_OPENING.search(command) is None:
        return
    for start, end in _kept_programs(command, whole_command=whole_command):
        for opening in GROUP_OPENING.finditer(command, start, end):
            yield opening.start()


def without_kept_programs(command: str, *, whole_command: bool = False) -> str:
    """``command``, offsets kept, without the text of each program that keeps it (#1107).

    A word such as ``at`` in a note is no command there. What the program prints is given on
    by the command around it, which stays.
    """
    if _PYTHON not in command:
        return command
    for start, end in _kept_programs(command, whole_command=whole_command):
        command = command[:start] + " " * (end - start) + command[end:]
    return command


def _kept_programs(command: str, *, whole_command: bool) -> Iterator[tuple[int, int]]:
    """Where each program that expands, runs and writes none of its text starts and ends."""
    for start, end, writes_a_file in python_programs(command):
        source = command[start:end]
        if writes_a_file or _code_offsets(source) is None:
            continue
        unread = whole_command and _nothing_runs_a_note_beside(command, start, end)
        if _keeps_its_text(source, may_write_notes=unread):
            yield start, end


def groups_are_code(source: str) -> bool:
    """Whether each ``*(`` of ``source`` is Python's own: it parses, and no text in it holds one.

    A string or a comment is text another program may still expand, so one with a group
    opener leaves the whole program judged. So does one with any glob character, unless the
    program expands, runs and writes none of its text: ``glob.glob("d*")`` beside a product.
    """
    if _code_offsets(source) is None:
        return False
    texts = [
        token.string
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT
    ]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            value = node.value
            texts.append(value if isinstance(value, str) else value.decode("latin-1"))
    if any(GROUP_OPENING.search(text) for text in texts):
        return False
    return all(_GLOB_CHARACTERS.isdisjoint(text) for text in texts) or _keeps_its_text(source)


def _code_offsets(source: str) -> list[int] | range | None:
    """Every offset of an operator or a bracket in ``source``, or ``None`` if it is no Python."""
    if "\r" in source or "\f" in source:
        return None
    line_starts = [0]
    for line in source.split("\n"):
        line_starts.append(line_starts[-1] + len(line) + 1)
    offsets: list[int] = []
    try:
        ast.parse(source)
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.OP:
                begin = line_starts[token.start[0] - 1] + token.start[1]
                offsets.extend(range(begin, begin + len(token.string)))
    except (SyntaxError, ValueError, RecursionError, MemoryError, tokenize.TokenError):
        offsets.clear()
        readable = False
    else:
        readable = True
    return offsets if readable else None


def _keeps_its_text(source: str, *, may_write_notes: bool = False) -> bool:
    """Whether the program expands, runs and writes none of the text it holds.

    With ``may_write_notes`` it may write to files that are notes by their literal names, or
    by a variable that holds one (GitHub #1107): Markdown holds many a ``*``, and nothing
    runs it.
    """
    tree = ast.parse(source)
    notes = _names_of_notes(tree) if may_write_notes else frozenset()
    writing = (
        _WRITING_METHODS if may_write_notes and _writes_only_notes(tree, notes) else frozenset()
    )
    modules: dict[str, str] = {}
    streams = _streams_printed_to(tree) if may_write_notes else frozenset()
    #: The names read as the base of an attribute, and ``open`` where it is called to read.
    placed: set[int] = set()
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _MODULES:
                    return False
                modules[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module
            if node.level or module is None or module not in _MODULES:
                return False
            if not all(_may_take(module, alias.name) for alias in node.names):
                return False
    for node in nodes:
        if isinstance(node, ast.Attribute):
            if (node.attr in _ACTIVE_METHODS and node.attr not in writing) or node.attr.startswith(
                "_"
            ):
                return False
            if isinstance(node.value, ast.Name) and node.value.id in modules:
                if not _may_take(modules[node.value.id], node.attr):
                    return False
                placed.add(id(node.value))
        elif isinstance(node, ast.Call) and (
            _opens_to_read(node) or (writing and _opens_a_note(node, notes))
        ):
            placed.add(id(node.func))
        elif (
            isinstance(node, ast.keyword)
            and node.arg in (None, _FILE_KEYWORD)
            and id(node.value) not in streams
        ):
            return False
    return not any(
        isinstance(node, ast.Name)
        and id(node) not in placed
        and (
            node.id in modules
            or node.id == _OPEN
            or node.id in _ACTIVE_BUILTINS
            or node.id.startswith("__")
        )
        for node in nodes
    )


def _streams_printed_to(tree: ast.Module) -> frozenset[int]:
    """Each ``sys.stderr`` or ``sys.stdout`` that is only the ``file`` of a ``print``."""
    return frozenset(
        id(keyword.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _named(node.func) == "print"
        for keyword in node.keywords
        if keyword.arg == _FILE_KEYWORD
        and isinstance(keyword.value, ast.Attribute)
        and keyword.value.attr in _STREAMS
        and isinstance(keyword.value.value, ast.Name)
        and keyword.value.value.id == "sys"
    )


def _names_of_notes(tree: ast.Module) -> frozenset[str]:
    """The variables that hold the name of a note wherever they are read."""
    return _names_of(tree, _is_note_name)


def _names_of(tree: ast.Module, holds: Callable[[ast.expr], bool]) -> frozenset[str]:
    """The variables set once in the whole program, by a statement of its own, to a literal
    text that ``holds`` accepts."""
    bound = Counter(name for node in ast.walk(tree) for name in names_bound_by(node))
    return frozenset(
        target.id
        for statement in tree.body
        if isinstance(statement, ast.Assign) and holds(statement.value)
        for target in statement.targets
        if isinstance(target, ast.Name) and bound[target.id] == 1
    )


def names_bound_by(node: ast.AST) -> Iterator[str]:
    """The names ``node`` itself sets or deletes, or declares as another scope's."""
    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            yield node.id
    elif isinstance(node, ast.arg):
        yield node.arg
    elif isinstance(node, ast.alias):
        yield node.asname or node.name.split(".")[0]
    elif isinstance(node, ast.Global | ast.Nonlocal):
        yield from node.names
    elif isinstance(node, ast.MatchMapping):
        yield node.rest or ""
    elif isinstance(
        node,
        ast.FunctionDef
        | ast.AsyncFunctionDef
        | ast.ClassDef
        | ast.ExceptHandler
        | ast.MatchAs
        | ast.MatchStar,
    ):
        yield node.name or ""


def _writes_only_notes(tree: ast.Module, notes: frozenset[str]) -> bool:
    """Whether each file the program can write to is named, and by its name is a note.

    ``open`` is looked at where it is called. A ``Path`` can be written to wherever it goes,
    so each one must be a note, and the class itself may not be handed on.
    """
    made: set[int] = set()
    streams = _streams_printed_to(tree)
    for node in ast.walk(tree):
        if id(node) in streams:
            continue
        if isinstance(node, ast.Call) and _named(node.func) == _PATH:
            if len(node.args) != 1 or node.keywords or not _is_note_name(node.args[0], notes):
                return False
            made.add(id(node.func))
        elif _leads_elsewhere(node):
            return False
    return all(
        id(node) in made
        for node in ast.walk(tree)
        if isinstance(node, (ast.Name, ast.Attribute)) and _named(node) == _PATH
    ) and not any(
        isinstance(node, ast.alias) and node.asname is not None for node in ast.walk(tree)
    )


def _leads_elsewhere(node: ast.AST) -> bool:
    """Whether ``node`` may make another path, rename a file, or write to a stream."""
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.Div)
    if isinstance(node, ast.Attribute):
        return node.attr in _LEADS_ELSEWHERE
    if not isinstance(node, ast.Call):
        return False
    # What a call returns may be a class (``type(path)("n.sh")``), and ``replace`` with one
    # argument is not the method of a string but of a path.
    return isinstance(node.func, ast.Call) or (
        _named(node.func) == "replace" and len(node.args) < 2
    )


def _named(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else None


def _is_note_name(node: ast.expr, notes: frozenset[str] = frozenset()) -> bool:
    """Whether ``node`` is a note's name written out, or a variable of ``notes``."""
    if isinstance(node, ast.Name):
        return node.id in notes
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and is_note(node.value)


def _opens_a_note(call: ast.Call, notes: frozenset[str]) -> bool:
    """Whether ``call`` is ``open(name, mode)`` of a note, the mode written out."""
    return (
        isinstance(call.func, ast.Name)
        and call.func.id == _OPEN
        and len(call.args) == 2
        and _is_note_name(call.args[0], notes)
        and isinstance(call.args[1], ast.Constant)
        and call.args[1].value in _WRITE_MODES
        and all(keyword.arg in _TEXT_KEYWORDS for keyword in call.keywords)
    )


def _may_take(module: str, name: str) -> bool:
    allowed = _MODULES[module]
    if allowed is None:
        return name != "*" and not name.startswith("_")
    return name in allowed


def _opens_to_read(call: ast.Call) -> bool:
    """Whether ``call`` is ``open(name)``, with a mode that only reads if it gives one."""
    if not (isinstance(call.func, ast.Name) and call.func.id == _OPEN):
        return False
    if any(isinstance(argument, ast.Starred) for argument in call.args):
        return False
    modes = [*call.args[1:2], *(word.value for word in call.keywords if word.arg == "mode")]
    return all(isinstance(mode, ast.Constant) and mode.value in _READ_MODES for mode in modes)
