"""Which assignments of a name may hold where a program reads it (GitHub #1248)."""

import ast
from collections import defaultdict

import pytest

from claude_code_hooks_daemon.utils.reaching_assignments import (
    MOST_ASSIGNMENTS,
    ReachingAssignments,
)

#: Each program sets ``W`` to numbers and reads it in ``read(W)``: what may hold there.
_WAYS = {
    "one-behind-the-other": ("W = 1\nW = 2\nread(W)", {2}),
    "if-without-else": ("W = 1\nif x:\n    W = 2\nread(W)", {1, 2}),
    "if-with-else": ("W = 1\nif x:\n    W = 2\nelse:\n    W = 3\nread(W)", {2, 3}),
    "elif-without-else": (
        "W = 1\nif x:\n    W = 2\nelif y:\n    W = 3\nread(W)",
        {1, 2, 3},
    ),
    "in-the-test-of-an-elif": ("W = 1\nif x:\n    W = 2\nelif read(W):\n    W = 3", {1}),
    "other-branch": ("W = 1\nif x:\n    W = 2\nelse:\n    read(W)", {1}),
    "both-branches-leave": (
        "W = 1\nfor x in y:\n    if x:\n        W = 2\n        break\n    else:\n"
        "        W = 3\n        break\n    W = 4\nread(W)",
        {1, 2, 3},
    ),
    "loop-reads-its-own-end": ("W = 1\nfor x in y:\n    read(W)\n    W = 2", {1, 2}),
    "loop-reads-its-continue": (
        "W = 1\nfor x in y:\n    read(W)\n    W = 2\n    if x:\n        continue\n    W = 3",
        {1, 2, 3},
    ),
    "test-of-a-while": ("W = 1\nwhile read(W):\n    W = 2", {1, 2}),
    "else-of-a-loop": (
        "W = 1\nfor x in y:\n    W = 2\n    if x:\n        break\n    W = 3\nelse:\n    read(W)",
        {1, 3},
    ),
    "endless-loop": (
        "W = 1\nwhile True:\n    W = 2\n    if x:\n        break\n    W = 3\nread(W)",
        {2},
    ),
    "loops-in-loops": (
        "W = 1\nfor a in y:\n    for b in y:\n        for c in y:\n            read(W)\n"
        "        W = 2\n    W = 3",
        {1, 2, 3},
    ),
    "loop-in-a-loop-that-changes-nothing-itself": (
        "W = 1\nwhile x:\n    while y:\n        while z:\n            print(1)\n    read(W)",
        {1},
    ),
    "break-of-the-inner-loop": (
        "W = 1\nfor a in y:\n    for b in y:\n        W = 2\n        break\n    read(W)\n    W = 3",
        {1, 2, 3},
    ),
    "handler-sees-each-state": (
        "W = 1\ntry:\n    W = 2\n    W = 3\nexcept E:\n    read(W)",
        {1, 2, 3},
    ),
    "handler-sees-each-state-of-a-loop": (
        "W = 1\ntry:\n    for x in y:\n        W = 2\n        W = 3\n        W = 4\n"
        "    W = 5\nexcept E:\n    read(W)",
        {1, 2, 3, 4, 5},
    ),
    "handler-sees-what-a-leaving-branch-set": (
        "W = 1\ntry:\n    if x:\n        W = 2\n        raise E\n    W = 3\nexcept E:\n    read(W)",
        {1, 2, 3},
    ),
    "behind-a-try": (
        "W = 1\ntry:\n    W = 2\n    W = 3\nexcept E:\n    W = 4\nread(W)",
        {3, 4},
    ),
    "finally-sees-each-state": (
        "W = 1\ntry:\n    W = 2\n    W = 3\nfinally:\n    read(W)",
        {1, 2, 3},
    ),
    "behind-a-finally": ("W = 1\ntry:\n    W = 2\n    W = 3\nfinally:\n    print(1)\nread(W)", {3}),
    "break-through-a-finally": (
        "W = 1\nwhile True:\n    try:\n        W = 2\n        break\n    finally:\n"
        "        print(1)\nread(W)",
        {2},
    ),
    "suppress": ("W = 1\nwith suppress(E):\n    W = 2\n    W = 3\nread(W)", {1, 2, 3}),
    "with": ("W = 1\nwith x:\n    W = 2\n    W = 3\nread(W)", {3}),
    "match-without-the-rest": ("W = 1\nmatch x:\n    case 1:\n        W = 2\nread(W)", {1, 2}),
    "match-with-the-rest": (
        "W = 1\nmatch x:\n    case 1:\n        W = 2\n    case _:\n        W = 3\nread(W)",
        {2, 3},
    ),
    "match-with-a-guard": (
        "W = 1\nmatch x:\n    case _ if y:\n        W = 2\nread(W)",
        {1, 2},
    ),
    "never-reached": ("W = 1\nraise E\nread(W)", set()),
}


def _held(source: str, *, is_set_here: bool = False) -> set[int]:
    """The values of ``W`` that may hold in the statement that calls ``read``."""
    tree = ast.parse(source)
    sets: defaultdict[int, list[tuple[str, int]]] = defaultdict(list)
    values: list[int] = []
    readers: list[ast.stmt] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            sets[id(node)].append(("W", len(values)))
            values.append(int(str(node.value.value)))
        read = getattr(node, "value", getattr(node, "test", None))
        if (
            isinstance(node, ast.stmt)
            and isinstance(read, ast.Call)
            and isinstance(read.func, ast.Name)
            and read.func.id == "read"
        ):
            readers.append(node)
    [reader] = readers
    reaching = ReachingAssignments(tree.body, sets, {id(reader): ["W"]})
    return {values[number] for number in reaching.held_at(reader, "W", is_set_here=is_set_here)}


@pytest.mark.parametrize(("source", "expected"), _WAYS.values(), ids=_WAYS)
def test_what_may_hold(source: str, expected: set[int]) -> None:
    assert _held(source) == expected


def test_a_name_that_may_still_hold_what_was_set_outside() -> None:
    source = "if x:\n    W = 1\nread(W)"
    assert _held(source) == {1}
    assert _held(source, is_set_here=True) == set()
    assert _held("W = 1\nread(W)", is_set_here=True) == {1}


@pytest.mark.parametrize(("more", "is_known"), [(0, True), (1, False)])
def test_the_most_assignments_that_are_given(more: int, is_known: bool) -> None:
    number = MOST_ASSIGNMENTS + more
    source = "".join(f"if x:\n    W = {at}\n" for at in range(number)) + "read(W)"
    assert _held(source) == (set(range(number)) if is_known else set())
