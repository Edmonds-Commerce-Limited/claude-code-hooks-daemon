"""What a Python program puts into its globs and its shell texts (GitHub #1248).

``W = "dem*"`` and then ``glob.glob(W)`` reads what ``glob.glob("dem*")`` reads. The calls of a
program that expand a pattern, or hand a text to a shell, are given back here with each constant
in them written out, so they are judged as if the text stood there. So is one whose pattern or
folder stands in a keyword, or in an argument a shell text reads.

A constant is a name that its scope binds by plain assignments alone, to a text, to a sum of
texts or to an f-string of them. Of several assignments, those count that may still hold where
the name is read. Any other value is not known, and a call that uses one is not given back.
"""

import ast
import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from itertools import product
from math import prod
from operator import attrgetter
from pathlib import PurePosixPath
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.program_texts import program_texts
from claude_code_hooks_daemon.utils.python_text_globs import names_bound_by
from claude_code_hooks_daemon.utils.reaching_assignments import ReachingAssignments
from claude_code_hooks_daemon.utils.request_memo import request_memoised
from claude_code_hooks_daemon.utils.shell_expansion import normalise_word
from claude_code_hooks_daemon.utils.shell_segmentation import iter_shell_words

_GLOBS: Final = frozenset({"glob", "iglob", "rglob"})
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
#: A value that may be more texts than this is not known: they multiply in a sum.
_MOST_TEXTS: Final = 16
#: A shell text is written out with each of its arguments; past this many in all, without.
_MOST_USES: Final = 256
#: Sums and names deeper than this are not read.
_DEEPEST: Final = 40
_PYTHON: Final = re.compile(r"\bpython")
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


@dataclass(frozen=True)
class _Place:
    """A statement, and where it begins, or the outermost loop around it."""

    statement: ast.stmt
    begins: tuple[int, int]
    is_in_a_loop: bool


class _Assignment(NamedTuple):
    """One plain assignment of a name."""

    place: _Place
    value: ast.expr


_START: Final = attrgetter("place.statement.lineno", "place.statement.col_offset")


class _Scope:
    """What a module, a function, a class body or a comprehension binds."""

    def __init__(
        self,
        parent: "_Scope | None" = None,
        node: ast.AST | None = None,
        stands_in: _Place | None = None,
    ) -> None:
        self.parent = parent
        self._is_class = isinstance(node, ast.ClassDef)
        self._is_comprehension = isinstance(node, _COMPREHENSIONS)
        #: The statement of the parent this stands in; a function runs there or later.
        self._stands_in = stands_in
        self._runs_later = isinstance(node, _RUN_LATER)
        #: How often each name is bound, in whatever way.
        self.bound: Counter[str] = Counter()
        self.set_to: defaultdict[str, list[_Assignment]] = defaultdict(list)
        #: The names declared here as another scope's: global or not, and that scope.
        self._declared: dict[str, bool] = {}
        self._belongs_to: dict[str, _Scope] = {}
        #: The names to look up at a statement, by its ``id``.
        self._wanted: defaultdict[int, set[str]] = defaultdict(set)
        self._body = node.body if isinstance(node, _WITH_STATEMENTS) else []
        self._reaching: ReachingAssignments | None = None

    def add(self, node: ast.AST, place: _Place | None) -> None:
        """Note what ``node`` binds, a part of the statement ``place``."""
        if isinstance(node, ast.Global | ast.Nonlocal):
            self._declared |= dict.fromkeys(node.names, isinstance(node, ast.Global))
            return
        self.bound.update(names_bound_by(node))
        if place:
            for target, value in _plain_assignments(node):
                self.set_to[target.id].append(_Assignment(place, value))
        if isinstance(node, ast.NamedExpr):
            # ``:=`` in a comprehension binds the name outside of it.
            scope = self
            while scope._is_comprehension and scope.parent:
                scope = scope.parent
            scope.bound[node.target.id] += 1

    def settle(self) -> None:
        """Put the assignments in their order, and find the scopes of the declared names."""
        for assignments in self.set_to.values():
            assignments.sort(key=_START)
        for name, is_global in self._declared.items():
            home = self._home_of_a_declared(name, is_global)
            if home is self:
                continue
            if home:
                self._belongs_to[name] = home
            if home is None or self.bound[name]:
                # When this runs is not seen, so what the name holds elsewhere is not known.
                (home or self).bound[name] += 1

    def _home_of_a_declared(self, name: str, is_global: bool) -> "_Scope | None":
        scope = self if is_global else self.parent
        while scope and scope.parent:
            if not is_global and not scope._is_class and name in scope.bound:
                return scope._belongs_to.get(name, scope)
            scope = scope.parent
        return scope if is_global else None

    def home_of(
        self, name: str, place: _Place | None
    ) -> "tuple[_Scope | None, _Place | None, bool]":
        """The scope ``name`` is read from in the statement ``place``, and the statement there.

        The last value says whether that is read there or, by a function, at some time later. A
        class body is not seen from inside of it.
        """
        scope: _Scope | None = self
        wanted: _Scope | None = None
        is_later = False
        while scope:
            if wanted is None and name in scope._belongs_to:
                if scope is self and name in scope.set_to:
                    return scope, place, False
                wanted = scope._belongs_to[name]
            elif (
                wanted in (None, scope)
                and name in scope.bound
                and (scope is self or not scope._is_class)
            ):
                return scope, place, is_later
            is_later = is_later or scope._runs_later
            place, scope = scope._stands_in, scope.parent
        return None, None, is_later

    def want(self, name: str, place: _Place | None) -> None:
        """Note that ``name`` is read in ``place``, here or in a scope that stands there."""
        home, place, _ = self.home_of(name, place)
        if home and place and not home._is_the_only_one(name) and home.shows(name):
            home._wanted[id(place.statement)].add(name)

    def follow(self) -> None:
        """Go through the statements for the names that are wanted."""
        if not self._wanted:
            return
        sets: defaultdict[int, list[tuple[str, int]]] = defaultdict(list)
        for name, assignments in self.set_to.items():
            for number, one in enumerate(assignments):
                sets[id(one.place.statement)].append((name, number))
        # Blocks deeper than Python goes down are not followed.
        with suppress(RecursionError):
            self._reaching = ReachingAssignments(self._body, sets, self._wanted)

    def shows(self, name: str) -> bool:
        """Whether plain assignments are all that binds ``name``."""
        return 0 < self.bound[name] <= len(self.set_to.get(name, ()))

    def _is_the_only_one(self, name: str) -> bool:
        return name not in self._belongs_to and len(self.set_to.get(name, ())) == 1

    def assignments_at(self, name: str, place: _Place, is_later: bool) -> tuple[int, ...]:
        """The numbers of the assignments of ``name`` that may hold in ``place``.

        A function that stands in ``place`` may run after any assignment behind it, or after one
        that a loop around both brings back: with one it is not known which holds.
        """
        if self._is_the_only_one(name):
            return (0,)
        if self._reaching is None or (is_later and _START(self.set_to[name][-1]) > place.begins):
            return ()
        return self._reaching.held_at(place.statement, name, is_set_here=name in self._belongs_to)


class ProgramConstants:
    """The constants of one program, and the calls that use them."""

    def __init__(self, tree: ast.Module) -> None:
        #: Each call, its scope, and the statement it stands in.
        self._calls: list[tuple[ast.Call, _Scope, _Place | None]] = []
        self._known: dict[tuple[int, str, tuple[int, ...], int], tuple[str, ...]] = {}
        scopes = [_Scope(node=tree)]
        read: list[tuple[str, _Scope, _Place | None]] = []
        waiting: deque[tuple[ast.AST, _Scope, _Place | None]] = deque([(tree, scopes[0], None)])
        while waiting:
            node, scope, place = waiting.popleft()
            scope.add(node, place)
            if isinstance(node, ast.Call):
                self._calls.append((node, scope, place))
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                read.append((node.id, scope, place))
            inner = scope
            if isinstance(node, _WITH_A_SCOPE):
                inner = _Scope(scope, node, place)
                scopes.append(inner)
            for part, own in _parts(node):
                around = None if own else place
                if isinstance(part, ast.stmt):
                    around = _place_of(part, around)
                waiting.append((part, inner if own else scope, around))
        for scope in scopes:
            scope.settle()
        for name, scope, place in read:
            scope.want(name, place)
        for scope in scopes:
            scope.follow()

    def glob_calls(self) -> Iterator[GlobCall]:
        """Each call of a glob whose pattern the program shows."""
        # Many calls may use the same names, so their texts are written out once.
        uses: dict[tuple[str, tuple[str | None, ...], tuple[str, ...]], None] = {}
        for call, scope, place in self._calls:
            name = _called(call)
            pattern = _first(call, _PATTERN_KEYWORDS) if name in _GLOBS else None
            if pattern is None:
                continue
            patterns = self._texts(pattern, scope, place)
            folder = _folder_of(call)
            folders: tuple[str | None, ...] = self._texts(folder, scope, place) if folder else ()
            if not folders:
                folders = ("",) if folder is None and _is_in_the_current_folder(call) else (None,)
            uses[name, folders, patterns] = None
        for name, folders, patterns in uses:
            for within, text in product(folders, patterns):
                yield GlobCall(name, within, text)

    def shell_texts(self) -> Iterator[ShellText]:
        """Each text that a shell runs, if the program shows it."""
        uses: dict[tuple[tuple[str, ...], ...], None] = {}
        for call, scope, place in self._calls:
            name = _called(call)
            given = _first(call, _TEXT_KEYWORDS)
            if given is None:
                continue
            if name in _READ_BY_A_SHELL or (name in _START_A_PROGRAM and _asks_for_a_shell(call)):
                words: Sequence[ast.expr] = [given]
            elif name in _START_A_PROGRAM and isinstance(given, ast.List | ast.Tuple):
                words = self._behind_the_command_option(given.elts, scope, place)
            else:
                continue
            texts = [self._texts(word, scope, place) or ("",) for word in words]
            if prod(map(len, texts)) > _MOST_USES:
                texts[1:] = [("",)] * len(texts[1:])
            if texts:
                uses[tuple(texts)] = None
        for use in uses:
            for text, *arguments in product(*use):
                if text:
                    yield ShellText(text, tuple(arguments))

    def _behind_the_command_option(
        self, words: Sequence[ast.expr], scope: _Scope, place: _Place | None
    ) -> Sequence[ast.expr]:
        """The words behind ``sh -c``, or none if ``words`` start no shell with a text."""
        # ``env`` may be given a setting whose value is the path of a shell.
        named = [
            {
                PurePosixPath(text).name
                for text in self._texts(word, scope, place)
                if "=" not in text
            }
            for word in words
        ]
        shell = next((at for at, names in enumerate(named) if names & _SHELLS), None)
        if shell is None or (shell and not named[0] & _START_ANOTHER):
            return ()
        reads_a_text = False
        taken = 0
        for position, word in enumerate(words[shell + 1 :], start=shell + 1):
            option = "".join(self._texts(word, scope, place)[:1])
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

    def _texts(
        self, node: ast.expr, scope: _Scope, place: _Place | None, depth: int = 0
    ) -> tuple[str, ...]:
        """The texts ``node`` may stand for in the statement ``place``, none if not shown."""
        texts: tuple[str, ...] = ()
        if depth > _DEEPEST:
            return ()
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts = (node.value,)
        elif isinstance(node, ast.Name):
            texts = self._texts_of_a_name(node.id, scope, place, depth)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            texts = self._joined([node.left, node.right], scope, place, depth)
        elif isinstance(node, ast.JoinedStr):
            texts = self._joined(node.values, scope, place, depth)
        elif (
            isinstance(node, ast.FormattedValue)
            and node.conversion == -1
            and node.format_spec is None
        ):
            texts = self._texts(node.value, scope, place, depth + 1)
        return tuple(text for text in texts if len(text) <= _LONGEST_TEXT)

    def _texts_of_a_name(
        self, name: str, scope: _Scope, place: _Place | None, depth: int
    ) -> tuple[str, ...]:
        home, place, is_later = scope.home_of(name, place)
        if home is None or place is None or not home.shows(name):
            return ()
        numbers = home.assignments_at(name, place, is_later)
        # What a name stands for is cut at the deepest step, so it is kept for the step it is
        # read at. A name that is set to itself ends there as well.
        key = (id(home), name, numbers, depth)
        if key not in self._known:
            texts: dict[str, None] = {}
            for one in (home.set_to[name][number] for number in numbers):
                texts |= dict.fromkeys(self._texts(one.value, home, one.place, depth + 1))
                if len(texts) > _MOST_TEXTS:
                    texts.clear()
                    break
            self._known[key] = tuple(texts)
        return self._known[key]

    def _joined(
        self, parts: Sequence[ast.expr], scope: _Scope, place: _Place | None, depth: int
    ) -> tuple[str, ...]:
        """Each text that ``parts`` give one behind the other."""
        whole: tuple[str, ...] = ("",)
        for part in parts:
            texts = self._texts(part, scope, place, depth + 1)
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
_WITH_STATEMENTS: Final = (ast.AsyncFunctionDef, ast.ClassDef, ast.FunctionDef, ast.Module)
_RUN_LATER: Final = (ast.AsyncFunctionDef, ast.FunctionDef, ast.GeneratorExp, ast.Lambda)


def _place_of(node: ast.stmt, around: _Place | None) -> _Place:
    """The place of ``node``, which stands in the statement ``around``."""
    if around and around.is_in_a_loop:
        return _Place(node, around.begins, is_in_a_loop=True)
    is_a_loop = isinstance(node, ast.AsyncFor | ast.For | ast.While)
    return _Place(node, (node.lineno, node.col_offset), is_a_loop)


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


def _is_in_the_current_folder(call: ast.Call) -> bool:
    """Whether ``call`` is ``glob(...)`` or one of ``glob``, ``Path()`` or ``Path.cwd()``."""
    if not isinstance(call.func, ast.Attribute):
        return True
    of = call.func.value
    if isinstance(of, ast.Call) and not of.args:
        is_cwd = isinstance(of.func, ast.Attribute) and of.func.attr == _CURRENT_FOLDER
        return is_cwd or _called(of) == _PATH
    return isinstance(of, ast.Name) and of.id in _GLOBS


def _asks_for_a_shell(call: ast.Call) -> bool:
    return any(
        word.arg == _SHELL_KEYWORD
        and not (isinstance(word.value, ast.Constant) and not word.value.value)
        for word in call.keywords
    )
