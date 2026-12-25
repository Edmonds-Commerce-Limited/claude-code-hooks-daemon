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
from collections.abc import Iterator, Mapping
from typing import Final

from claude_code_hooks_daemon.utils.shell_expansion import python_programs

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
#: ``print(..., file=f)`` writes.
_FILE_KEYWORD: Final = "file"


def literal_glob_offsets(command: str) -> Iterator[int]:
    """The offset in ``command`` of each glob character that only Python reads, as no glob."""
    if _PYTHON not in command or _GLOB_CHARACTERS.isdisjoint(command):
        return
    for start, end, writes_a_file in python_programs(command):
        source = command[start:end]
        found = _code_offsets(source)
        if found is None:
            continue
        if not writes_a_file and _keeps_its_text(source):
            found = range(len(source))
        for offset in found:
            if source[offset] in _GLOB_CHARACTERS:
                yield start + offset


def literal_group_offsets(command: str) -> Iterator[int]:
    """The offset in ``command`` of each group opener only Python reads, as no glob (#1107).

    ``^[^#]*(?:a|b)`` given to ``re`` is text for the same reason a ``*`` in it is.
    """
    if _PYTHON not in command or GROUP_OPENING.search(command) is None:
        return
    for start, end, writes_a_file in python_programs(command):
        source = command[start:end]
        if writes_a_file or _code_offsets(source) is None or not _keeps_its_text(source):
            continue
        for opening in GROUP_OPENING.finditer(source):
            yield start + opening.start()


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
    except (SyntaxError, ValueError, RecursionError, tokenize.TokenError):
        offsets.clear()
        readable = False
    else:
        readable = True
    return offsets if readable else None


def _keeps_its_text(source: str) -> bool:
    """Whether the program expands, runs and writes none of the text it holds."""
    tree = ast.parse(source)
    modules: dict[str, str] = {}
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
            if node.attr in _ACTIVE_METHODS or node.attr.startswith("_"):
                return False
            if isinstance(node.value, ast.Name) and node.value.id in modules:
                if not _may_take(modules[node.value.id], node.attr):
                    return False
                placed.add(id(node.value))
        elif isinstance(node, ast.Call) and _opens_to_read(node):
            placed.add(id(node.func))
        elif isinstance(node, ast.keyword) and node.arg in (None, _FILE_KEYWORD):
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
