"""Which assignments of a name may hold where a program reads it (GitHub #1248).

The blocks of one scope are walked once, in order, with the assignments that may hold for each
name. A state is never copied: a branch notes what it changes, and that is taken back at its end,
so the cost follows what the branches set and not all names there are.
"""

import ast
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from itertools import count
from typing import Final

#: Of a name that more assignments than this may have set, none is given.
MOST_ASSIGNMENTS: Final = 64
#: What holds for a name that this scope has not set yet.
_OUTSIDE: Final = -1
_TOO_MANY: Final = -2
_FIRST_STAND_IN: Final = -3
_NONE_YET: Final = frozenset({_OUTSIDE})
#: Calls behind which the program does not go on.
_END_THE_PROGRAM: Final = frozenset({"exit", "quit", "sys.exit", "os._exit"})
_SUPPRESS: Final = "suppress"
_LOOPS: Final = (ast.AsyncFor, ast.For, ast.While)
_TRIES: Final = (ast.Try, ast.TryStar)

#: The numbers of the assignments that may hold. One below zero stands for others.
_Held = frozenset[int]
#: What a branch leaves behind for the names it sets, or ``None`` if nothing goes on behind it.
_Left = Mapping[str, _Held] | None


class _Way:
    """What the names hold each time a program leaves a block in one way, such as ``break``."""

    def __init__(self, *, is_everywhere: bool = False) -> None:
        self.held: dict[str, _Held] = {}
        #: When this way was last taken; a statement of a ``try`` may take it at any time.
        self.last_taken = -1
        self._is_everywhere = is_everywhere

    @property
    def left(self) -> _Left:
        return self.held if self.last_taken >= 0 else None

    def note(self, name: str, held: _Held, since: int) -> None:
        """``name`` holds ``held`` from the time ``since`` until now."""
        if self._is_everywhere or since <= self.last_taken:
            self.held[name] = _joined(self.held.get(name, frozenset()), held)


class ReachingAssignments:
    """The assignments that reach each statement of one scope.

    ``sets`` gives the names a statement assigns, each with the number of that assignment, and
    ``wanted`` the names to look up at a statement. Both go by the ``id`` of the statement.
    """

    def __init__(
        self,
        body: Sequence[ast.stmt],
        sets: Mapping[int, Sequence[tuple[str, int]]],
        wanted: Mapping[int, Iterable[str]],
    ) -> None:
        self._sets = sets
        self._wanted = wanted
        self._set_inside = _names_set_inside(body, sets)
        self._now: dict[str, _Held] = {}
        self._since: dict[str, int] = {}
        self._clock = 0
        self._goes_on = True
        #: For each open branch, what the names it changes held before it.
        self._before: list[dict[str, _Held]] = [{}]
        self._open_ways: list[_Way] = []
        #: Where ``break`` and ``continue`` go to.
        self._leaves: list[tuple[_Way, _Way]] = []
        #: A number for what is only known at the end of a loop or of a ``try``.
        self._stand_ins = count(_FIRST_STAND_IN, -1)
        self._stands_for: dict[int, _Held] = {}
        self._read: dict[tuple[int, str], _Held] = {}
        self._run(body)

    def held_at(self, statement: ast.stmt, name: str, *, is_set_here: bool) -> tuple[int, ...]:
        """The numbers of the assignments of ``name`` that may hold when ``statement`` reads it.

        None if there are too many, if the statement is never reached, or, for ``is_set_here``, if
        the name may still hold what was set outside of this scope.
        """
        waiting = list(self._read.get((id(statement), name), ()))
        seen = set(waiting)
        while waiting:
            for held in self._stands_for.get(waiting.pop(), ()):
                if held not in seen:
                    seen.add(held)
                    waiting.append(held)
        if _TOO_MANY in seen or (is_set_here and _OUTSIDE in seen):
            return ()
        found = sorted(number for number in seen if number >= 0)
        return tuple(found) if len(found) <= MOST_ASSIGNMENTS else ()

    def _run(self, body: Sequence[ast.stmt]) -> None:
        for statement in body:
            if not self._goes_on:
                return
            if isinstance(statement, _LOOPS):
                self._loop(statement)
                continue
            self._note_reads(statement)
            if isinstance(statement, ast.If):
                self._branches(statement)
            elif isinstance(statement, _TRIES):
                if statement.finalbody:
                    self._try_with_an_end(statement)
                else:
                    self._try(statement)
            elif isinstance(statement, ast.AsyncWith | ast.With):
                self._with(statement)
            elif isinstance(statement, ast.Match):
                arms = [self._arm({}, case.body) for case in statement.cases]
                self._join(arms if _takes_the_rest(statement.cases[-1]) else [*arms, {}])
            elif isinstance(statement, ast.Break | ast.Continue):
                self._leave(is_break=isinstance(statement, ast.Break))
            elif _ends_here(statement):
                self._goes_on = False
            else:
                for name, number in self._sets.get(id(statement), ()):
                    self._put(name, frozenset({number}))

    def _note_reads(self, statement: ast.stmt) -> None:
        for name in self._wanted.get(id(statement), ()):
            self._read[id(statement), name] = self._held(name)

    def _held(self, name: str) -> _Held:
        return self._now.get(name, _NONE_YET)

    def _put(self, name: str, held: _Held) -> None:
        self._before[-1].setdefault(name, self._held(name))
        self._change(name, held)

    def _change(self, name: str, held: _Held) -> None:
        """What held until now went out by each way that was taken while it did."""
        for way in self._open_ways:
            way.note(name, self._held(name), self._since.get(name, 0))
        self._clock += 1
        self._now[name] = held
        self._since[name] = self._clock

    def _leave(self, *, is_break: bool) -> None:
        self._goes_on = False
        if self._leaves:
            self._clock += 1
            leaves, again = self._leaves[-1]
            (leaves if is_break else again).last_taken = self._clock

    def _arm(
        self,
        start: Mapping[str, _Held],
        body: Sequence[ast.stmt],
        ways: Sequence[_Way] = (),
        test_of: ast.While | None = None,
    ) -> _Left:
        """What ``body`` leaves behind if it begins with ``start``; the state stays as it is."""
        self._before.append({})
        for name, held in start.items():
            self._put(name, held)
        self._open_ways += ways
        if test_of is not None:
            self._note_reads(test_of)
        self._run(body)
        before = self._before.pop()
        left = {name: self._held(name) for name in before}
        for way in ways:
            self._open_ways.pop()
            for name, held in left.items():
                way.note(name, held, self._since[name])
        for name, held in before.items():
            self._change(name, held)
        goes_on, self._goes_on = self._goes_on, True
        return left if goes_on else None

    def _join(self, arms: Sequence[_Left]) -> None:
        """Go on behind ``arms``, one of which was taken."""
        taken = [arm for arm in arms if arm is not None]
        if not taken:
            self._goes_on = False
            return
        held_in: defaultdict[str, list[_Held]] = defaultdict(list)
        for arm in taken:
            for name, held in arm.items():
                held_in[name].append(held)
        for name, held_there in held_in.items():
            if len(held_there) < len(taken):
                held_there.append(self._held(name))
            self._put(name, _joined(*held_there))

    def _branches(self, statement: ast.If) -> None:
        arms = [self._arm({}, statement.body)]
        # Each ``elif`` stands inside the one before it; all are taken as one row of arms.
        while len(statement.orelse) == 1 and isinstance(statement.orelse[0], ast.If):
            statement = statement.orelse[0]
            self._note_reads(statement)
            arms.append(self._arm({}, statement.body))
        self._join([*arms, self._arm({}, statement.orelse)])

    def _with(self, statement: ast.AsyncWith | ast.With) -> None:
        if not any(_name_of_the_call(item.context_expr) == _SUPPRESS for item in statement.items):
            self._run(statement.body)
            return
        everywhere = _Way(is_everywhere=True)
        left = self._arm({}, statement.body, [everywhere])
        self._join([left, everywhere.held])

    def _loop(self, statement: ast.AsyncFor | ast.For | ast.While) -> None:
        """A loop begins with what holds in front of it, at its own end and at a ``continue``."""
        is_while = isinstance(statement, ast.While)
        if not is_while:
            self._note_reads(statement)
        stand_ins = self._new_stand_ins(self._set_inside.get(id(statement), {}))
        leaves, again = _Way(), _Way()
        self._leaves.append((leaves, again))
        end = self._arm(
            {name: frozenset({number}) for name, number in stand_ins.items()},
            statement.body,
            [leaves, again],
            test_of=statement if isinstance(statement, ast.While) else None,
        )
        self._leaves.pop()
        start: dict[str, _Held] = {}
        for name, number in stand_ins.items():
            held = [arm[name] for arm in (end, again.left) if arm is not None and name in arm]
            start[name] = _joined(self._held(name), *held) - {number}
            self._stands_for[number] = start[name]
        is_endless = isinstance(statement, ast.While) and _is_always_true(statement.test)
        behind = None if is_endless else self._arm(start, statement.orelse)
        self._join([behind, _put_in(leaves.left, stand_ins, start)])

    def _try(self, statement: ast.Try | ast.TryStar) -> None:
        """Each statement of the body may be the last one before a handler."""
        everywhere = _Way(is_everywhere=True)
        end = self._arm({}, statement.body, [everywhere])
        arms = [self._arm(everywhere.held, handler.body) for handler in statement.handlers]
        self._join([end if end is None else self._arm(end, statement.orelse), *arms])

    def _try_with_an_end(self, statement: ast.Try | ast.TryStar) -> None:
        """``finally`` runs behind all of it, and then goes on the way that led there."""
        everywhere, leaves, again = _Way(is_everywhere=True), _Way(), _Way()
        without_it = ast.Try(statement.body, statement.handlers, statement.orelse, [])
        self._leaves.append((leaves, again))
        end = self._arm({}, [without_it], [everywhere, leaves, again])
        self._leaves.pop()
        names = dict.fromkeys(everywhere.held) | self._set_inside.get(id(statement), {})
        stand_ins = self._new_stand_ins(names)
        for name, number in stand_ins.items():
            self._stands_for[number] = everywhere.held.get(name, self._held(name))
        start = {name: frozenset({number}) for name, number in stand_ins.items()}
        last = self._arm(start, statement.finalbody)
        held = {name: self._held(name) for name in stand_ins}
        for way, leave in ((leaves, ast.Break()), (again, ast.Continue())):
            state = None if way.left is None else _put_in(last, stand_ins, {**held, **way.left})
            if state is not None:
                self._arm(state, [leave])
        self._join([None if end is None else _put_in(last, stand_ins, {**held, **end})])

    def _new_stand_ins(self, names: Iterable[str]) -> dict[str, int]:
        return {name: next(self._stand_ins) for name in names}


def _joined(*held: _Held) -> _Held:
    whole = frozenset[int]().union(*held)
    # One more than the limit, since what holds outside may be among them.
    if _TOO_MANY in whole or len(whole) > MOST_ASSIGNMENTS + 1:
        return frozenset({_TOO_MANY})
    return whole


def _put_in(left: _Left, stand_ins: Mapping[str, int], values: Mapping[str, _Held]) -> _Left:
    """``left`` with the value of each stand-in put in its place."""
    if left is None:
        return None
    return {
        name: (
            _joined(held - {stand_ins[name]}, values[name])
            if name in stand_ins and stand_ins[name] in held
            else held
        )
        for name, held in left.items()
    }


def _names_set_inside(
    body: Sequence[ast.stmt], sets: Mapping[int, Sequence[tuple[str, int]]]
) -> dict[int, dict[str, None]]:
    """The names set inside each loop and each ``try``, by the ``id`` of that statement."""
    inside: defaultdict[int, dict[str, None]] = defaultdict(dict)
    waiting: list[tuple[ast.AST, tuple[int, ...]]] = [(statement, ()) for statement in body]
    while waiting:
        node, around = waiting.pop()
        for name, _ in sets.get(id(node), ()):
            for outer in around:
                inside[outer][name] = None
        if isinstance(node, (*_LOOPS, *_TRIES)):
            around = (*around, id(node))
        waiting += [
            (child, around)
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.ExceptHandler | ast.match_case | ast.stmt)
            and not isinstance(node, ast.AsyncFunctionDef | ast.ClassDef | ast.FunctionDef)
        ]
    return inside


def _is_always_true(test: ast.expr) -> bool:
    return isinstance(test, ast.Constant) and bool(test.value)


def _takes_the_rest(case: ast.match_case) -> bool:
    """Whether ``case`` is ``case _:`` or ``case name:``."""
    is_a_name = isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None
    return is_a_name and case.guard is None


def _name_of_the_call(node: ast.expr) -> str:
    """``suppress`` of ``suppress(...)`` and of ``contextlib.suppress(...)``."""
    called = node.func if isinstance(node, ast.Call) else None
    if isinstance(called, ast.Attribute):
        return called.attr
    return called.id if isinstance(called, ast.Name) else ""


def _ends_here(statement: ast.stmt) -> bool:
    """Whether nothing goes on behind ``statement``."""
    if isinstance(statement, ast.Assert):
        return isinstance(statement.test, ast.Constant) and not statement.test.value
    call = statement.value if isinstance(statement, ast.Expr) else None
    if not isinstance(call, ast.Call):
        return isinstance(statement, ast.Raise | ast.Return)
    called = call.func
    if isinstance(called, ast.Attribute) and isinstance(called.value, ast.Name):
        return f"{called.value.id}.{called.attr}" in _END_THE_PROGRAM
    return isinstance(called, ast.Name) and called.id in _END_THE_PROGRAM
