"""What a Python program puts into its globs and its shell texts (GitHub #1248).

``W = "dem*"`` and then ``glob.glob(W)`` reads what ``glob.glob("dem*")`` reads. The calls of a
program that expand a pattern, or hand a text to a shell, are given back here with each constant
in them written out, so they are judged as if the text stood there. So is one whose pattern or
folder stands in a keyword, or in an argument a shell text reads.

A constant is a name that its scope binds by plain assignments alone, to a text, to a sum of
texts or to an f-string of them. With several assignments it may stand for each of the texts.
Any other value is not known, and a call that uses one is not given back.
"""

import ast
import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterator, Sequence
from contextlib import suppress
from itertools import product
from math import prod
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
#: A value that may be more texts than this is not known: they multiply in a sum.
_MOST_TEXTS: Final = 16
#: Sums and names deeper than this are not read.
_DEEPEST: Final = 40
_PYTHON: Final = re.compile(r"\bpython")
#: Where a shell text reads the arguments it is given, one of them or all.
_ARGUMENT_READ: Final = re.compile(r"\$(?:\{(?P<braced>[0-9]|[@*])\}|(?P<name>[0-9@*]))")
#: An option whose last letter is one of these takes the next word, as ``-euo pipefail`` does.
_TAKE_A_WORD: Final = ("o", "O")
_LONG_ONES_THAT_DO: Final = frozenset({"--init-file", "--rcfile"})
#: Programs that start the one behind them.
_START_ANOTHER: Final = frozenset(
    {"env", "ionice", "nice", "nohup", "setsid", "stdbuf", "sudo", "time", "timeout"}
)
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
    """The calls of all Python programs of a command, each once."""

    globs: tuple[GlobCall, ...]
    shell_texts: tuple[ShellText, ...]


@request_memoised()
def constant_uses(command: str) -> ConstantUses:
    """What the Python programs that ``command`` may run put into a glob or a shell."""
    if _PYTHON.search(command) is None or "(" not in command:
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
            # A program with a call holds a bracket, so it stands in quotes.
            inner = normalise_word(word) if word and "(" in word else ""
            if inner != word and "(" in inner:
                yield from _programs_in(inner, shells - 1)


def parsed(source: str) -> ast.Module | None:
    """``source`` as a Python program, or ``None`` where it is none."""
    # Most texts given here are shell commands: that they do not parse is the usual answer.
    with suppress(SyntaxError, ValueError, RecursionError, MemoryError):
        return ast.parse(source)
    return None


class _Scope:
    """What a module, a function, a class body or a comprehension binds."""

    def __init__(self, parent: "_Scope | None" = None, node: ast.AST | None = None) -> None:
        self.parent = parent
        self._is_class = isinstance(node, ast.ClassDef)
        self._is_comprehension = isinstance(node, _COMPREHENSIONS)
        #: How often each name is bound, in whatever way.
        self.bound: Counter[str] = Counter()
        #: The values that plain assignments give to a name.
        self.set_to: defaultdict[str, list[ast.expr]] = defaultdict(list)

    def add(self, node: ast.AST) -> None:
        """Note what ``node`` binds."""
        self.bound.update(names_bound_by(node))
        for target, value in _plain_assignments(node):
            self.set_to[target.id].append(value)
        if isinstance(node, ast.NamedExpr):
            # ``:=`` in a comprehension binds the name outside of it.
            scope = self
            while scope._is_comprehension and scope.parent:
                scope = scope.parent
            scope.bound[node.target.id] += 1

    def scope_of(self, name: str) -> "_Scope | None":
        """The scope ``name`` is read from here; a class body is not seen from inside of it."""
        scope: _Scope | None = self
        while scope and (name not in scope.bound or (scope._is_class and scope is not self)):
            scope = scope.parent
        return scope


class ProgramConstants:
    """The constants of one program, and the calls that use them."""

    def __init__(self, tree: ast.Module) -> None:
        self._calls: list[tuple[ast.Call, _Scope]] = []
        #: Names a function declares as another scope's: what sets them where is not followed.
        self._shared: set[str] = set()
        self._known: dict[tuple[int, str, int], tuple[str, ...]] = {}
        waiting: deque[tuple[ast.AST, _Scope]] = deque([(tree, _Scope())])
        while waiting:
            node, scope = waiting.popleft()
            scope.add(node)
            if isinstance(node, ast.Call):
                self._calls.append((node, scope))
            elif isinstance(node, ast.Global | ast.Nonlocal):
                self._shared.update(node.names)
            inner = _Scope(scope, node) if isinstance(node, _WITH_A_SCOPE) else scope
            waiting.extend((part, inner if own else scope) for part, own in _parts(node))

    def glob_calls(self) -> Iterator[GlobCall]:
        """Each call of a glob whose pattern the program shows."""
        for call, scope in self._calls:
            name = _called(call)
            pattern = _first(call, _PATTERN_KEYWORDS) if name in _GLOBS else None
            if pattern is None:
                continue
            folder = _folder_of(call)
            patterns = self._texts(pattern, scope)
            folders = (self._texts(folder, scope) if folder else ()) or ("",)
            if len(patterns) * len(folders) > _MOST_TEXTS:
                folders = ("",)
            for within, text in product(folders, patterns):
                yield GlobCall(name, within, text)

    def shell_texts(self) -> Iterator[ShellText]:
        """Each text that a shell runs, if the program shows it."""
        for call, scope in self._calls:
            name = _called(call)
            given = _first(call, frozenset({_ARGUMENTS_KEYWORD}))
            if given is None:
                continue
            if name in _READ_BY_A_SHELL or (name in _START_A_PROGRAM and _asks_for_a_shell(call)):
                words: Sequence[ast.expr] = [given]
            elif name in _START_A_PROGRAM and isinstance(given, ast.List | ast.Tuple):
                words = self._behind_the_command_option(given.elts, scope)
            else:
                continue
            texts = [self._texts(word, scope) or ("",) for word in words]
            if prod(map(len, texts)) > _MOST_TEXTS:
                texts[1:] = [("",)] * len(texts[1:])
            for text, *arguments in product(*texts) if texts else ():
                if text:
                    yield ShellText(text, tuple(arguments))

    def _behind_the_command_option(
        self, words: Sequence[ast.expr], scope: _Scope
    ) -> Sequence[ast.expr]:
        """The words behind ``sh -c``, or none if ``words`` start no shell with a text."""
        named = [{PurePosixPath(text).name for text in self._texts(word, scope)} for word in words]
        shell = next((at for at, names in enumerate(named) if names & _SHELLS), None)
        if shell is None or (shell and not named[0] & _START_ANOTHER):
            return ()
        reads_a_text = takes_a_word = False
        for position, word in enumerate(words[shell + 1 :], start=shell + 1):
            option = "".join(self._texts(word, scope)[:1])
            if takes_a_word:
                takes_a_word = False
            elif not option.startswith(("-", "+")):
                return words[position:] if reads_a_text else ()
            elif option.startswith(_LONG_OPTION):
                takes_a_word = option in _LONG_ONES_THAT_DO
            else:
                reads_a_text = reads_a_text or _COMMAND_LETTER in option
                takes_a_word = option.endswith(_TAKE_A_WORD)
        return ()

    def _texts(self, node: ast.expr, scope: _Scope, depth: int = 0) -> tuple[str, ...]:
        """The texts ``node`` may stand for, none if the program does not show them."""
        texts: tuple[str, ...] = ()
        if depth > _DEEPEST:
            return ()
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts = (node.value,)
        elif isinstance(node, ast.Name):
            texts = self._texts_of_a_name(node.id, scope, depth)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            texts = self._joined([node.left, node.right], scope, depth)
        elif isinstance(node, ast.JoinedStr):
            texts = self._joined(node.values, scope, depth)
        elif (
            isinstance(node, ast.FormattedValue)
            and node.conversion == -1
            and node.format_spec is None
        ):
            texts = self._texts(node.value, scope, depth + 1)
        return tuple(text for text in texts if len(text) <= _LONGEST_TEXT)

    def _texts_of_a_name(self, name: str, scope: _Scope, depth: int) -> tuple[str, ...]:
        home = scope.scope_of(name)
        if home is None or name in self._shared or home.bound[name] > len(home.set_to[name]):
            return ()
        # What a name stands for is cut at the deepest step, so it is kept for the step it is
        # read at. A name that is set to itself ends there as well.
        key = (id(home), name, depth)
        if key not in self._known:
            values = home.set_to[name]
            texts = dict.fromkeys(
                text for value in values for text in self._texts(value, home, depth + 1)
            )
            self._known[key] = tuple(texts) if len(texts) <= _MOST_TEXTS else ()
        return self._known[key]

    def _joined(self, parts: Sequence[ast.expr], scope: _Scope, depth: int) -> tuple[str, ...]:
        """Each text that ``parts`` give one behind the other."""
        whole: tuple[str, ...] = ("",)
        for part in parts:
            texts = self._texts(part, scope, depth + 1)
            if len(whole) * len(texts) > _MOST_TEXTS:
                return ()
            joined = (first + second for first, second in product(whole, texts))
            whole = tuple(dict.fromkeys(text for text in joined if len(text) <= _LONGEST_TEXT))
            if not whole:
                return ()
        return whole


_COMPREHENSIONS: Final = (ast.DictComp, ast.GeneratorExp, ast.ListComp, ast.SetComp)
_WITH_A_SCOPE: Final = (
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.FunctionDef,
    ast.Lambda,
    *_COMPREHENSIONS,
)


def _parts(node: ast.AST) -> Iterator[tuple[ast.AST, bool]]:
    """Each part of ``node``, and whether it stands in the scope that ``node`` opens.

    A default value, a decorator, a base class and what a comprehension goes through first are
    read outside of it.
    """
    is_comprehension = isinstance(node, _COMPREHENSIONS)
    first = node.generators[0].iter if isinstance(node, _COMPREHENSIONS) else None
    is_expression = is_comprehension or isinstance(node, ast.Lambda)
    has_a_scope = isinstance(node, _WITH_A_SCOPE)
    for child in ast.iter_child_nodes(node):
        if has_a_scope and isinstance(child, ast.arguments | ast.comprehension):
            for part in ast.iter_child_nodes(child):
                yield part, isinstance(part, ast.arg) or (is_comprehension and part is not first)
        else:
            yield child, has_a_scope and (is_expression or isinstance(child, ast.stmt))


def _plain_assignments(node: ast.AST) -> Iterator[tuple[ast.Name, ast.expr]]:
    """Each name ``node`` sets by a statement of the form ``name = value``."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name):
                yield target, node.value
    elif isinstance(node, ast.AnnAssign) and node.value and isinstance(node.target, ast.Name):
        yield node.target, node.value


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
