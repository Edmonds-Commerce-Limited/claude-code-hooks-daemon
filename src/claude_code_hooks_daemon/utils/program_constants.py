"""What a Python program puts into its globs and its shell texts (GitHub #1248).

``W = "dem*"`` and then ``glob.glob(W)`` reads what ``glob.glob("dem*")`` reads. The calls of a
program that expand a pattern, or hand a text to a shell, are given back here with each constant
in them written out, so they are judged as if the text stood there. So is one whose pattern or
folder stands in a keyword, or in an argument a shell text reads.

A constant is a name to which its scope gives one text, by plain assignments alone: a text, a
sum of texts or an f-string of them. A name that is given more than one value is not known, and
a call that uses one is not given back.
"""

import ast
import re
from collections import Counter, defaultdict, deque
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
_GLOB_MODULE: Final = "glob"
_PATTERN_KEYWORDS: Final = frozenset({"pathname", "pattern"})
_PATH: Final = "Path"
_CURRENT_FOLDER: Final = "cwd"
_FOLDER_KEYWORD: Final = "root_dir"
#: Calls whose first argument a shell always reads.
_READ_BY_A_SHELL: Final = frozenset(
    {"create_subprocess_shell", "getoutput", "getstatusoutput", "popen", "system"}
)
#: Calls that start a program, or a shell if they are told to.
_START_A_PROGRAM: Final = frozenset({"Popen", "call", "check_call", "check_output", "run"})
#: What the first argument of these calls is called.
_TEXT_KEYWORDS: Final = frozenset({"args", "cmd", "command"})
_SHELL_KEYWORD: Final = "shell"
_SHELLS: Final = frozenset({"ash", "bash", "dash", "ksh", "sh", "zsh"})
_LONG_OPTION: Final = "--"
_COMMAND_LETTER: Final = "c"
#: A text longer than this is not put together: a sum that doubles itself grows without end.
_LONGEST_TEXT: Final = 4000
#: Sums and names deeper than this are not read.
_DEEPEST: Final = 40
_PYTHON: Final = re.compile(r"\bpython")
#: A program without one of these holds no text, so none for a glob or a shell.
_QUOTE: Final = re.compile("['\"]")
#: Where a shell text reads the arguments it is given, one of them or all.
_ARGUMENT_READ: Final = re.compile(r"\$(?:\{(?P<braced>[0-9]|[@*])\}|(?P<name>[0-9@*]))")
#: Each of these letters takes a word behind the options, as in ``-euo pipefail``.
_TAKE_A_WORD: Final = re.compile("[oO]")
_LONG_ONES_THAT_DO: Final = frozenset({"--init-file", "--rcfile"})
#: Programs that start the one behind them.
_START_ANOTHER: Final = frozenset(
    {"busybox", "chrt", "doas", "env", "flock", "ionice", "nice", "nohup", "setsid", "stdbuf"}
    | {"sudo", "taskset", "time", "timeout", "unshare", "xargs"}
)
#: How many shells deep a program is looked for (``bash -c "python3 -c '...'"``).
_SHELLS_DEEP: Final = 3


class GlobCall(NamedTuple):
    """A call that expands ``pattern`` in ``folder``.

    The folder is empty for the current one, and ``None`` where the program does not show it.
    """

    name: str
    folder: str | None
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


def _may_use(command: str) -> bool:
    return "(" in command and _PYTHON.search(command) is not None


def constant_uses(command: str) -> ConstantUses:
    """What the Python programs that ``command`` may run put into a glob or a shell."""
    texts = program_texts(command) if _may_use(command) else []
    return constant_uses_in(command, tuple(texts))


@request_memoised()
def constant_uses_in(command: str, texts: tuple[str, ...]) -> ConstantUses:
    """The same for a caller that has the ``texts`` of ``command`` already."""
    if not _may_use(command):
        return ConstantUses((), ())
    programs = [
        ProgramConstants(tree) for text in texts for tree in _programs_in(text, _SHELLS_DEEP)
    ]
    return ConstantUses(
        tuple(dict.fromkeys(call for program in programs for call in program.glob_calls())),
        tuple(dict.fromkeys(text for program in programs for text in program.shell_texts())),
    )


def uses_added(before: str, edited: str) -> str:
    """The uses of constants that ``edited`` has and ``before`` has not, as one written program.

    An edit may bring the constant or the call alone, so its own text shows no use. One after
    which only the folder of a pattern is not known any more adds none.
    """
    stood, now = constant_uses(before), constant_uses(edited)
    globs, shell_texts = frozenset(stood.globs), frozenset(stood.shell_texts)
    patterns = {(call.name, call.pattern) for call in stood.globs}
    lines = [
        (
            f"Path({call.folder!r}).{call.name}({call.pattern!r})"
            if call.folder
            else f"glob.{call.name}({call.pattern!r})"
        )
        for call in now.globs
        if call not in globs and not (call.folder is None and (call.name, call.pattern) in patterns)
    ]
    for number, shell_text in enumerate(now.shell_texts):
        if shell_text not in shell_texts:
            # An argument beside the text would be judged by itself, read or not.
            text = shell_text.with_arguments()
            lines += [f"C{number} = {text!r}", f'run(["sh", "-c", C{number}])']
    return "\n".join(["python3 - <<'PY'", *lines, "PY\n"]) if lines else ""


def _programs_in(text: str, shells: int) -> Iterator[ast.Module]:
    """``text`` as a program, or else the programs that are single words of it."""
    if _QUOTE.search(text) is None:
        return
    tree = parsed(text)
    if tree is not None:
        yield tree
    elif shells:
        for word in dict.fromkeys(iter_shell_words(text)):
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
        self._bound: Counter[str] = Counter()
        #: What the plain assignments set each name to.
        self._set_to: defaultdict[str, list[ast.expr]] = defaultdict(list)
        #: The names declared here as another scope's: global or not, and that scope.
        self._declared: dict[str, bool] = {}
        self._belongs_to: dict[str, _Scope] = {}

    def add(self, node: ast.AST) -> None:
        """Note what ``node`` binds."""
        if isinstance(node, ast.Global | ast.Nonlocal):
            self._declared |= dict.fromkeys(node.names, isinstance(node, ast.Global))
            return
        self._bound.update(names_bound_by(node))
        for target, value in _plain_assignments(node):
            self._set_to[target.id].append(value)
        if isinstance(node, ast.NamedExpr):
            # ``:=`` in a comprehension binds the name outside of it.
            scope = self
            while scope._is_comprehension and scope.parent:
                scope = scope.parent
            scope._bound[node.target.id] += 1

    def settle(self) -> None:
        """Find the scopes of the declared names."""
        for name, is_global in self._declared.items():
            home = self._home_of_a_declared(name, is_global)
            if home is self:
                continue
            if home:
                self._belongs_to[name] = home
            if home is None or self._bound[name]:
                # What this sets it to is one more value in the scope the name belongs to.
                (home or self)._bound[name] += 1

    def _home_of_a_declared(self, name: str, is_global: bool) -> "_Scope | None":
        scope = self if is_global else self.parent
        while scope and scope.parent:
            if not is_global and not scope._is_class and name in scope._bound:
                return scope._belongs_to.get(name, scope)
            scope = scope.parent
        return scope if is_global else None

    def home_of(self, name: str) -> "_Scope | None":
        """The scope ``name`` is read from here, or ``None`` where that is not known.

        A class body is not seen from inside of it. It may read a name from around it before it
        sets its own.
        """
        scope: _Scope | None = self
        while scope:
            if name in scope._belongs_to:
                return scope._belongs_to[name]
            if name in scope._bound and (scope is self or not scope._is_class):
                around = scope.parent if scope._is_class else None
                return None if around and around.home_of(name) else scope
            scope = scope.parent
        return None

    def values_of(self, name: str) -> Sequence[ast.expr]:
        """What ``name`` is set to here, none if it is bound in another way as well."""
        values = self._set_to.get(name, ())
        return values if len(values) == self._bound[name] else ()


class ProgramConstants:
    """The constants of one program, and the calls that use them."""

    def __init__(self, tree: ast.Module) -> None:
        #: Each call and its scope.
        self._calls: list[tuple[ast.Call, _Scope]] = []
        #: The names of the ``glob`` module and its functions.
        self._globs = set(_GLOBS)
        self._known: dict[tuple[int, str, int], str | None] = {}
        scopes = [_Scope()]
        waiting: deque[tuple[ast.AST, _Scope]] = deque([(tree, scopes[0])])
        while waiting:
            node, scope = waiting.popleft()
            scope.add(node)
            if isinstance(node, ast.Call):
                self._calls.append((node, scope))
            elif isinstance(node, ast.Import):
                self._globs |= {
                    name.asname for name in node.names if name.asname and name.name == _GLOB_MODULE
                }
            inner = scope
            if isinstance(node, _WITH_A_SCOPE):
                inner = _Scope(scope, node)
                scopes.append(inner)
            waiting.extend((part, inner if own else scope) for part, own in _parts(node))
        for scope in scopes:
            scope.settle()

    def glob_calls(self) -> Iterator[GlobCall]:
        """Each call of a glob whose pattern the program shows."""
        for call, scope in self._calls:
            name = _called(call)
            pattern = _first(call, _PATTERN_KEYWORDS) if name in _GLOBS else None
            text = self._text(pattern, scope) if pattern else None
            if pattern is None or text is None:
                continue
            folder = _folder_of(call)
            within = self._text(folder, scope) if folder else self._folder_without_a_name(call)
            # In a folder that is not known, only a pattern written in the call is looked at.
            if within is not None or isinstance(pattern, ast.Constant):
                yield GlobCall(name, within, text)

    def _folder_without_a_name(self, call: ast.Call) -> str | None:
        """The current folder for ``glob(...)``, ``glob.glob(...)`` and ``Path().glob(...)``."""
        of = call.func.value if isinstance(call.func, ast.Attribute) else None
        if isinstance(of, ast.Call) and not of.args:
            is_cwd = isinstance(of.func, ast.Attribute) and of.func.attr == _CURRENT_FOLDER
            return "" if is_cwd or _called(of) == _PATH else None
        is_a_glob = isinstance(of, ast.Name) and of.id in self._globs
        return "" if of is None or is_a_glob else None

    def shell_texts(self) -> Iterator[ShellText]:
        """Each text that a shell runs, if the program shows it."""
        for call, scope in self._calls:
            name = _called(call)
            given = _first(call, _TEXT_KEYWORDS)
            if given is None:
                continue
            if name in _READ_BY_A_SHELL or (name in _START_A_PROGRAM and _asks_for_a_shell(call)):
                words: Sequence[ast.expr] = [given]
            elif name in _START_A_PROGRAM and isinstance(given, ast.List | ast.Tuple):
                words = self._behind_the_command_option(given.elts, scope)
            else:
                continue
            text, *arguments = [self._text(word, scope) or "" for word in words] or [""]
            if text:
                yield ShellText(text, tuple(arguments))

    def _behind_the_command_option(
        self, words: Sequence[ast.expr], scope: _Scope
    ) -> Sequence[ast.expr]:
        """The words behind ``sh -c``, or none if ``words`` start no shell with a text."""
        texts = [self._text(word, scope) or "" for word in words]
        # ``env`` may be given a setting whose value is the path of a shell.
        named = ["" if "=" in text else PurePosixPath(text).name for text in texts]
        shell = next((at for at, name in enumerate(named) if name in _SHELLS), None)
        if shell is None or (shell and named[0] not in _START_ANOTHER):
            return ()
        reads_a_text = False
        taken = 0
        for position, option in enumerate(texts[shell + 1 :], start=shell + 1):
            if taken:
                taken -= 1
            elif not option.startswith(("-", "+")):
                return words[position:] if reads_a_text else ()
            elif option.startswith(_LONG_OPTION):
                taken = int(option in _LONG_ONES_THAT_DO)
            else:
                reads_a_text = reads_a_text or _COMMAND_LETTER in option
                taken = len(_TAKE_A_WORD.findall(option))
        return ()

    def _text(self, node: ast.expr, scope: _Scope, depth: int = 0) -> str | None:
        """The text ``node`` stands for in ``scope``, or ``None`` if the program shows none."""
        text: str | None = None
        if depth > _DEEPEST:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        elif isinstance(node, ast.Name):
            text = self._text_of_a_name(node.id, scope, depth)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            text = self._joined([node.left, node.right], scope, depth)
        elif isinstance(node, ast.JoinedStr):
            text = self._joined(node.values, scope, depth)
        elif (
            isinstance(node, ast.FormattedValue)
            and node.conversion == -1
            and node.format_spec is None
        ):
            text = self._text(node.value, scope, depth + 1)
        return text if text is not None and len(text) <= _LONGEST_TEXT else None

    def _text_of_a_name(self, name: str, scope: _Scope, depth: int) -> str | None:
        home = scope.home_of(name)
        if home is None:
            return None
        # What a name stands for is cut at the deepest step, so it is kept for the step it is
        # read at. A name that is set to itself ends there as well.
        key = (id(home), name, depth)
        if key not in self._known:
            texts: set[str | None] = set()
            for value in home.values_of(name):
                texts.add(self._text(value, home, depth + 1))
                if len(texts) > 1:
                    break
            self._known[key] = texts.pop() if len(texts) == 1 else None
        return self._known[key]

    def _joined(self, parts: Sequence[ast.expr], scope: _Scope, depth: int) -> str | None:
        whole = ""
        for part in parts:
            text = self._text(part, scope, depth + 1)
            if text is None or len(whole) + len(text) > _LONGEST_TEXT:
                return None
            whole += text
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
