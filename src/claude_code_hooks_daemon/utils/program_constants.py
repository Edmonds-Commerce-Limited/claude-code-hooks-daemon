"""What the constants of a Python program put into its calls (GitHub #1248).

``W = "dem*"`` and then ``glob.glob(W)`` reads what ``glob.glob("dem*")`` reads. The calls of a
program that expand a pattern, or hand a text to a shell, are given back here with each constant
in them written out, so they are judged as if the text stood there.

A constant is a name the whole program binds once, by a plain assignment, to a text, to a sum of
texts or to an f-string of them. Any other value is not known, and a call that uses one is not
given back. Nor is a call without a constant: its text stands in it and is judged there.
"""

import ast
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import suppress
from pathlib import PurePosixPath
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.program_texts import program_texts
from claude_code_hooks_daemon.utils.python_text_globs import names_bound_by
from claude_code_hooks_daemon.utils.request_memo import request_memoised
from claude_code_hooks_daemon.utils.shell_expansion import normalise_word
from claude_code_hooks_daemon.utils.shell_segmentation import iter_shell_words

_GLOBS: Final = frozenset({"glob", "iglob", "rglob"})
_PATTERN_KEYWORDS: Final = frozenset({"pathname", "pattern"})
_PATH: Final = "Path"
_FOLDER_KEYWORD: Final = "root_dir"
#: Calls whose first argument a shell always reads.
_READ_BY_A_SHELL: Final = frozenset(
    {"create_subprocess_shell", "getoutput", "getstatusoutput", "popen", "system"}
)
#: Calls that start a program, or a shell if they are told to.
_START_A_PROGRAM: Final = frozenset({"Popen", "call", "check_call", "check_output", "run"})
_ARGUMENTS_KEYWORD: Final = "args"
_SHELL_KEYWORD: Final = "shell"
_SHELLS: Final = frozenset({"ash", "bash", "dash", "ksh", "sh", "zsh"})
_LONG_OPTION: Final = "--"
_COMMAND_LETTER: Final = "c"
#: A text longer than this is not put together: a sum that doubles itself grows without end.
_LONGEST_TEXT: Final = 4000
#: Sums and names deeper than this are not read.
_DEEPEST: Final = 40
_PYTHON: Final = re.compile(r"\bpython")
#: Where a shell text reads the arguments it is given, one of them or all.
_ARGUMENT_READ: Final = re.compile(r"\$(?:\{(?P<braced>[0-9]|[@*])\}|(?P<name>[0-9@*]))")
#: How many shells deep a program is looked for (``bash -c "python3 -c '...'"``).
_SHELLS_DEEP: Final = 3


class GlobCall(NamedTuple):
    """A call that expands ``pattern`` in ``folder``, which is empty where none is known."""

    name: str
    folder: str
    pattern: str


class ShellText(NamedTuple):
    """A text a shell runs, and the arguments it is given (``$0`` first)."""

    text: str
    arguments: tuple[str, ...] = ()

    def with_arguments(self) -> str:
        """The text with the arguments it is given in the places it reads them."""

        def value(read: re.Match[str]) -> str:
            name = read["braced"] or read["name"]
            if not name.isdigit():
                return " ".join(self.arguments[1:])
            number = int(name)
            return self.arguments[number] if number < len(self.arguments) else read[0]

        return _ARGUMENT_READ.sub(value, self.text)


class ConstantUses(NamedTuple):
    """The calls of all Python programs of a command that use a constant, each once."""

    globs: tuple[GlobCall, ...]
    shell_texts: tuple[ShellText, ...]


@request_memoised()
def constant_uses(command: str) -> ConstantUses:
    """What the Python programs that ``command`` may run put into a glob or a shell by constants."""
    if _PYTHON.search(command) is None or "=" not in command:
        return ConstantUses((), ())
    programs = [
        ProgramConstants(tree)
        for text in program_texts(command)
        for tree in _programs_in(text, _SHELLS_DEEP)
    ]
    return ConstantUses(
        tuple(dict.fromkeys(call for program in programs for call in program.glob_calls())),
        tuple(dict.fromkeys(text for program in programs for text in program.shell_texts())),
    )


def uses_added(before: str, edited: str) -> str:
    """The uses of constants that ``edited`` has and ``before`` has not, as one written program.

    An edit may bring the constant or the call alone, so its own text shows no use.
    """
    stood, now = constant_uses(before), constant_uses(edited)
    globs, shell_texts = frozenset(stood.globs), frozenset(stood.shell_texts)
    lines = [
        (
            f"Path({call.folder!r}).{call.name}({call.pattern!r})"
            if call.folder
            else f"glob.{call.name}({call.pattern!r})"
        )
        for call in now.globs
        if call not in globs
    ]
    for number, shell_text in enumerate(now.shell_texts):
        if shell_text not in shell_texts:
            # An argument beside the text would be judged by itself, read or not.
            text = shell_text.with_arguments()
            lines += [f"C{number} = {text!r}", f'run(["sh", "-c", C{number}])']
    return "\n".join(["python3 - <<'PY'", *lines, "PY\n"]) if lines else ""


def _programs_in(text: str, shells: int) -> Iterator[ast.Module]:
    """``text`` as a program, or else the programs that are single words of it."""
    tree = parsed(text)
    if tree is not None:
        yield tree
    elif shells:
        for word in iter_shell_words(text):
            # A program that sets a constant holds more than a word, so it stands in quotes.
            inner = normalise_word(word) if word and "=" in word else ""
            if inner != word and "=" in inner:
                yield from _programs_in(inner, shells - 1)


def parsed(source: str) -> ast.Module | None:
    """``source`` as a Python program, or ``None`` where it is none."""
    # Most texts given here are shell commands: that they do not parse is the usual answer.
    with suppress(SyntaxError, ValueError, RecursionError, MemoryError):
        return ast.parse(source)
    return None


class ProgramConstants:
    """The constants of one program, and the calls that use them."""

    def __init__(self, tree: ast.Module) -> None:
        self._nodes = list(ast.walk(tree))
        bound = Counter(name for node in self._nodes for name in names_bound_by(node))
        self._set_to: dict[str, ast.expr] = {
            target.id: value
            for node in self._nodes
            for target, value in _plain_assignments(node)
            if bound[target.id] == 1
        }
        self._texts: dict[str, str | None] = {}

    def glob_calls(self) -> Iterator[GlobCall]:
        """Each call of a glob with a constant in its pattern or its folder."""
        for call in self._calls():
            name = _called(call)
            if name not in _GLOBS:
                continue
            pattern = _first(call, _PATTERN_KEYWORDS)
            folder = _folder_of(call)
            if pattern is None or not _names_one([pattern, *([folder] if folder else [])]):
                continue
            text = self._text(pattern)
            if text is not None:
                yield GlobCall(name, (self._text(folder) if folder else None) or "", text)

    def shell_texts(self) -> Iterator[ShellText]:
        """Each text with a constant in it, or beside it as an argument, that a shell runs."""
        for call in self._calls():
            name = _called(call)
            given = _first(call, frozenset({_ARGUMENTS_KEYWORD}))
            if given is None or not _names_one([given]):
                continue
            if name in _READ_BY_A_SHELL or (name in _START_A_PROGRAM and _asks_for_a_shell(call)):
                words: Sequence[ast.expr] = [given]
            elif name in _START_A_PROGRAM and isinstance(given, ast.List | ast.Tuple):
                words = self._behind_the_command_option(given.elts)
            else:
                continue
            text = self._text(words[0]) if words else None
            if text is not None:
                yield ShellText(text, tuple(self._text(word) or "" for word in words[1:]))

    def _calls(self) -> Iterator[ast.Call]:
        return (node for node in self._nodes if isinstance(node, ast.Call))

    def _behind_the_command_option(self, words: Sequence[ast.expr]) -> Sequence[ast.expr]:
        """The words behind ``sh -c``, or none if ``words`` start no shell with a text."""
        program = self._text(words[0]) if words else None
        if program is None or PurePosixPath(program).name not in _SHELLS:
            return ()
        for position, word in enumerate(words[1:], start=2):
            option = self._text(word) or ""
            if not option.startswith("-"):
                return ()
            if not option.startswith(_LONG_OPTION) and option.endswith(_COMMAND_LETTER):
                return words[position:]
        return ()

    def _text(self, node: ast.expr, depth: int = 0) -> str | None:
        """The text ``node`` stands for, if the program shows it."""
        text: str | None = None
        if depth > _DEEPEST:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        elif isinstance(node, ast.Name):
            text = self._text_of_a_name(node.id, depth)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            text = self._joined([node.left, node.right], depth)
        elif isinstance(node, ast.JoinedStr):
            text = self._joined(node.values, depth)
        elif (
            isinstance(node, ast.FormattedValue)
            and node.conversion == -1
            and node.format_spec is None
        ):
            text = self._text(node.value, depth + 1)
        return text if text is None or len(text) <= _LONGEST_TEXT else None

    def _text_of_a_name(self, name: str, depth: int) -> str | None:
        if name not in self._texts:
            # Not known while it is being read: a name may be set to itself.
            self._texts[name] = None
            if name in self._set_to:
                self._texts[name] = self._text(self._set_to[name], depth + 1)
        return self._texts[name]

    def _joined(self, parts: Sequence[ast.expr], depth: int) -> str | None:
        texts = [self._text(part, depth + 1) for part in parts]
        known = [text for text in texts if text is not None]
        return "".join(known) if len(known) == len(texts) else None


def _plain_assignments(node: ast.AST) -> Iterator[tuple[ast.Name, ast.expr]]:
    """Each name ``node`` sets by a statement of the form ``name = value``."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name):
                yield target, node.value
    elif isinstance(node, ast.AnnAssign) and node.value and isinstance(node.target, ast.Name):
        yield node.target, node.value


def _names_one(nodes: Sequence[ast.expr]) -> bool:
    """Whether a name stands anywhere in ``nodes``."""
    return any(isinstance(inner, ast.Name) for node in nodes for inner in ast.walk(node))


def _called(call: ast.Call) -> str:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _first(call: ast.Call, keywords: frozenset[str]) -> ast.expr | None:
    """The first argument of ``call``, given by its place or by one of ``keywords``."""
    if call.args:
        return call.args[0]
    return next((word.value for word in call.keywords if word.arg in keywords), None)


def _folder_of(call: ast.Call) -> ast.expr | None:
    """``"lib"`` of ``Path("lib").glob(...)`` and of ``glob.glob(..., root_dir="lib")``."""
    for word in call.keywords:
        if word.arg == _FOLDER_KEYWORD:
            return word.value
    path = call.func.value if isinstance(call.func, ast.Attribute) else None
    if isinstance(path, ast.Call) and _called(path) == _PATH and len(path.args) == 1:
        return path.args[0]
    return None


def _asks_for_a_shell(call: ast.Call) -> bool:
    return any(
        word.arg == _SHELL_KEYWORD
        and not (isinstance(word.value, ast.Constant) and not word.value.value)
        for word in call.keywords
    )
