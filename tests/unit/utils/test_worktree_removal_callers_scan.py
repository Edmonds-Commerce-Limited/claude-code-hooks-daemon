"""Every automatic ``git worktree remove`` in ``src/`` goes through the shared O10 gate.

A scan of ``src/`` (a new route cannot slip past it) plus synthetic sources proving the
scanner sees an argv written as call arguments, as a tuple or list, and a helper call.
A route either judges the worktree's content with ``removal_blockers`` /
``removal_regenerable`` (the narrow disposal list), or removes through a helper whose
every caller does. A route outside the gate must be listed in :data:`EXEMPT` with why.
"""

from __future__ import annotations

import ast
from itertools import pairwise
from pathlib import Path

import claude_code_hooks_daemon

_SRC = Path(claude_code_hooks_daemon.__file__).parent
#: The names a gated route references.
_GATE = frozenset({"removal_blockers", "removal_regenerable"})
#: Helpers that run the removal and leave the content check to their caller.
_HELPERS = frozenset({"_remove_worktree", "reap_worktree"})
#: The module that defines the gate and the helper that re-reads it before the removal.
_GATE_HOME = "core/branch_cleanup.py"
#: Removal sites that are not an automatic removal of a worktree holding work, with why.
EXEMPT: dict[str, str] = {
    "handlers/worktree_create/worktree_create_handler.py": (
        "undoes the add this very run made, of a checkout nothing has written to yet"
    ),
}


def _strings(node: ast.AST) -> list[str]:
    return [
        each.value
        for each in ast.walk(node)
        if isinstance(each, ast.Constant) and isinstance(each.value, str)
    ]


def _is_remove_argv(node: ast.AST) -> bool:
    """A call, tuple or list whose direct string items hold ``worktree`` then ``remove``."""
    if isinstance(node, ast.Call):
        items = node.args
    elif isinstance(node, ast.Tuple | ast.List):
        items = node.elts
    else:
        return False
    words = [
        item.value
        for item in items
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    ]
    return any(first == "worktree" and second == "remove" for first, second in pairwise(words))


def removal_sites(source: str) -> list[int]:
    """Line numbers of an argv that removes a worktree."""
    return sorted(
        {
            node.lineno
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call | ast.Tuple | ast.List) and _is_remove_argv(node)
        }
    )


def references_gate(source: str) -> bool:
    """Whether the source names the O10 gate (a definition, an import or a use)."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name | ast.Attribute):
            name = node.id if isinstance(node, ast.Name) else node.attr
            if name in _GATE:
                return True
        elif isinstance(node, ast.ImportFrom | ast.Import):
            if any(alias.name in _GATE for alias in node.names):
                return True
        elif isinstance(node, ast.FunctionDef) and node.name in _GATE:
            return True
    return False


def helper_calls(source: str) -> list[ast.Call]:
    """Every call of a removal helper."""
    found: list[ast.Call] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name in _HELPERS:
                found.append(node)
    return found


def _modules() -> dict[str, str]:
    return {
        str(path.relative_to(_SRC)): path.read_text(encoding="utf-8")
        for path in sorted(_SRC.rglob("*.py"))
    }


class TestTheScannerItself:
    def test_it_sees_an_argv_passed_as_call_arguments(self) -> None:
        assert removal_sites("run_git(repo, 'worktree', 'remove', str(p))") == [1]

    def test_it_sees_an_argv_held_in_a_tuple_or_list(self) -> None:
        assert removal_sites("steps = [('worktree', 'remove', p)]") == [1]
        assert removal_sites("a = ('worktree', 'remove')") == [1]

    def test_it_ignores_other_worktree_commands(self) -> None:
        assert removal_sites("run_git(repo, 'worktree', 'list')") == []

    def test_it_sees_the_gate_by_any_spelling(self) -> None:
        assert references_gate("from m import removal_blockers")
        assert references_gate("x = branch_cleanup.removal_regenerable()")
        assert references_gate("def removal_blockers(path): ...")
        assert not references_gate("worktree_blockers(path, wide)")

    def test_it_sees_a_helper_call(self) -> None:
        assert len(helper_calls("_remove_worktree(repo, path)\nm.reap_worktree(a)")) == 2


class TestEveryRemovalRouteIsGated:
    def test_the_scan_finds_the_known_routes(self) -> None:
        sites = {name for name, source in _modules().items() if removal_sites(source)}
        assert {
            _GATE_HOME,
            "core/worktree_reaping.py",
            "handlers/worktree_remove/worktree_remove_handler.py",
        } <= sites

    def test_each_route_judges_content_by_the_narrow_gate(self) -> None:
        offenders: list[str] = []
        for name, source in _modules().items():
            if name in EXEMPT or not removal_sites(source):
                continue
            if name == "core/worktree_reaping.py":
                continue  # a helper: its callers are judged below
            if not references_gate(source):
                offenders.append(name)
        assert not offenders, (
            "an automatic worktree removal outside the O10 gate "
            f"(removal_blockers / removal_regenerable): {offenders}"
        )

    def test_each_caller_of_a_removal_helper_gates_it(self) -> None:
        offenders: list[str] = []
        for name, source in _modules().items():
            calls = helper_calls(source)
            if calls and not references_gate(source):
                offenders.append(name)
        assert not offenders, f"calls a worktree removal helper without the O10 gate: {offenders}"

    def test_the_exempt_routes_exist_and_remove(self) -> None:
        modules = _modules()
        stale = [name for name in EXEMPT if not removal_sites(modules.get(name, ""))]
        assert not stale, f"exempt routes that no longer remove a worktree: {stale}"
