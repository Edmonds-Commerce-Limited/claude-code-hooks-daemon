"""Every automatic worktree removal in ``src/`` goes through the shared O10 gate.

A scan of ``src/`` (a new route cannot slip past it) with two rules:

* Per call site: each removal of a worktree (a ``git worktree remove`` argv written
  anywhere, a call of a removal helper, a ``rmtree`` of a worktree path) must sit in a
  function that CALLS the gate (``removal_blockers`` / ``removal_regenerable``), or be
  listed in :data:`EXEMPT` as ``<module>::<function>`` with why. No whole-file exemption.
* No read of the wide ``cleanup_after_merge.regenerable`` list, or of the self-install
  runtime list, outside :data:`ADVICE_READS`: those lists describe what MAY be shown as
  advice, and gate nothing.

Synthetic sources prove the scanner catches a planted bypass.
"""

from __future__ import annotations

import ast
from itertools import pairwise
from pathlib import Path

import claude_code_hooks_daemon

_SRC = Path(claude_code_hooks_daemon.__file__).parent
#: The names whose CALL a gated route makes.
_GATE = frozenset({"removal_blockers", "removal_regenerable"})
#: Helpers that run the removal and leave the content check to their caller.
_HELPERS = frozenset({"_remove_worktree", "reap_worktree"})
#: The modules that define the gate and the helper that re-reads it before the removal.
_KNOWN_ROUTES = frozenset(
    {
        "core/branch_cleanup.py",
        "core/worktree_reaping.py",
        "handlers/worktree_remove/worktree_remove_handler.py",
    }
)
#: Removal sites in a function that does not call the gate, with why. Keyed per function.
EXEMPT: dict[str, str] = {
    "core/branch_cleanup.py::_remove_worktree": (
        "the removal helper itself; every caller must call the gate (checked by this scan)"
    ),
    "core/worktree_reaping.py::reap_worktree": (
        "the removal helper itself; every caller must call the gate (checked by this scan)"
    ),
    "handlers/worktree_create/worktree_create_handler.py::_undo_failed_add": (
        "undoes the add this very run made: only a registration it proved is its own "
        "(a token it wrote), and never a directory that existed before the add"
    ),
    "handlers/worktree_create/worktree_create_handler.py::_remove_unregistered_directory": (
        "deletes the debris of this run's own failed add, only when the path was absent "
        "before it (the caller passes nothing else) and git no longer lists it"
    ),
}
#: The only files that read the wide regenerable list or the runtime list, with why.
ADVICE_READS: dict[str, str] = {
    "core/worktree_judging.py": (
        "display: the hook-time worktree summary names what a verdict would keep; it removes nothing"
    ),
    "handlers/pre_tool_use/destructive_git.py": (
        "judges a worktree removal typed by the agent itself (a command the guard may refuse), "
        "never an automatic one"
    ),
}
_RUNTIME_LIST = "SELF_INSTALL_RUNTIME_STORES"


def _call_name(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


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


def _site_kind(node: ast.AST, scope: ast.AST) -> str | None:
    """What kind of worktree removal ``node`` is, or None; ``scope`` is its function or statement."""
    if isinstance(node, ast.Call | ast.Tuple | ast.List) and _is_remove_argv(node):
        return "argv"
    if not isinstance(node, ast.Call):
        return None
    name = _call_name(node)
    if name in _HELPERS:
        return "helper"
    if name == "rmtree":
        return "rmtree" if "worktree" in ast.unparse(scope).lower() else None
    return None


def _calls_gate(owner: ast.AST) -> bool:
    return any(isinstance(node, ast.Call) and _call_name(node) in _GATE for node in ast.walk(owner))


def ungated_removals(source: str, module: str) -> list[str]:
    """``<module>::<function>`` of each removal site in a function that never calls the gate.

    The OUTERMOST enclosing function is the unit (a nested helper shares its owner's gate);
    a site outside any function is ``<module>::<module>``.
    """
    tree = ast.parse(source)
    units: list[tuple[str, ast.AST | None, ast.AST]] = [
        (node.name, node, node)
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        units.extend(
            (method.name, method, method)
            for method in cls.body
            if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        )
    units.extend(
        ("<module>", None, statement)
        for statement in tree.body
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )
    found: set[str] = set()
    for name, owner, root in units:
        if owner is not None and _calls_gate(owner):
            continue
        if any(_site_kind(node, root) for node in ast.walk(root)):
            found.add(f"{module}::{name}")
    return sorted(found)


def advice_reads(source: str) -> list[int]:
    """Line numbers that read the wide regenerable list or the self-install runtime list."""
    lines: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr == "regenerable":
            lines.add(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == _RUNTIME_LIST:
            lines.add(node.lineno)
        elif isinstance(node, ast.Name) and node.id == _RUNTIME_LIST:
            if isinstance(node.ctx, ast.Load):
                lines.add(node.lineno)
        elif isinstance(node, ast.ImportFrom) and any(a.name == _RUNTIME_LIST for a in node.names):
            lines.add(node.lineno)
    return sorted(lines)


def _modules() -> dict[str, str]:
    return {
        str(path.relative_to(_SRC)): path.read_text(encoding="utf-8")
        for path in sorted(_SRC.rglob("*.py"))
    }


class TestTheScannerSeesAPlantedBypass:
    def test_an_argv_passed_as_call_arguments(self) -> None:
        source = "def purge(repo, p):\n    run_git(repo, 'worktree', 'remove', str(p))\n"
        assert ungated_removals(source, "m.py") == ["m.py::purge"]

    def test_an_argv_held_in_a_tuple_or_list(self) -> None:
        assert ungated_removals("def f(p):\n    s = [('worktree', 'remove', p)]\n", "m.py")
        assert ungated_removals("def f():\n    a = ('worktree', 'remove')\n", "m.py")

    def test_a_removal_helper_call(self) -> None:
        source = "def sweep(repo, p):\n    _remove_worktree(repo, p)\n    m.reap_worktree(p)\n"
        assert ungated_removals(source, "m.py") == ["m.py::sweep"]

    def test_an_rmtree_of_a_worktree_path_in_a_method(self) -> None:
        source = (
            "import shutil\n"
            "class Janitor:\n"
            "    def drop(self, worktree_path):\n"
            "        shutil.rmtree(worktree_path)\n"
        )
        assert ungated_removals(source, "m.py") == ["m.py::drop"]

    def test_an_rmtree_called_as_a_bare_name_at_module_level(self) -> None:
        assert ungated_removals("rmtree(WORKTREE_DIR)\n", "m.py") == ["m.py::<module>"]

    def test_an_rmtree_that_names_no_worktree_is_out_of_scope(self) -> None:
        assert ungated_removals("def f(cache):\n    shutil.rmtree(cache)\n", "m.py") == []

    def test_other_worktree_commands_are_ignored(self) -> None:
        assert ungated_removals("def f(r):\n    run_git(r, 'worktree', 'list')\n", "m.py") == []

    def test_a_call_of_the_gate_in_the_same_function_clears_it(self) -> None:
        source = (
            "def purge(repo, p):\n"
            "    if removal_blockers(p):\n"
            "        return\n"
            "    run_git(repo, 'worktree', 'remove', str(p))\n"
        )
        assert ungated_removals(source, "m.py") == []

    def test_a_gate_in_a_nested_function_clears_its_owner(self) -> None:
        source = (
            "def purge(repo, p):\n"
            "    def check():\n"
            "        return branch_cleanup.removal_regenerable()\n"
            "    _remove_worktree(repo, p, regenerable=check())\n"
        )
        assert ungated_removals(source, "m.py") == []

    def test_naming_the_gate_without_calling_it_clears_nothing(self) -> None:
        source = (
            "from m import removal_blockers\n"
            "def purge(repo, p):\n"
            "    unused = removal_blockers\n"
            "    run_git(repo, 'worktree', 'remove', str(p))\n"
        )
        assert ungated_removals(source, "m.py") == ["m.py::purge"]

    def test_a_gate_in_another_function_clears_nothing(self) -> None:
        source = (
            "def check(p):\n"
            "    return removal_blockers(p)\n"
            "def purge(repo, p):\n"
            "    run_git(repo, 'worktree', 'remove', str(p))\n"
        )
        assert ungated_removals(source, "m.py") == ["m.py::purge"]


class TestTheScannerSeesAnAdviceListUsedAsAGate:
    def test_the_wide_list_read_through_the_config(self) -> None:
        source = "def f(config):\n    return config.cleanup_after_merge.regenerable\n"
        assert advice_reads(source) == [2]

    def test_the_wide_list_read_through_an_alias(self) -> None:
        source = "def f(config):\n    c = config.cleanup_after_merge\n    return c.regenerable\n"
        assert advice_reads(source) == [3]

    def test_the_runtime_list_imported_used_or_qualified(self) -> None:
        assert advice_reads("from m import SELF_INSTALL_RUNTIME_STORES\n") == [1]
        assert advice_reads("x = SELF_INSTALL_RUNTIME_STORES\n") == [1]
        assert advice_reads("x = regenerable_paths.SELF_INSTALL_RUNTIME_STORES\n") == [1]

    def test_defining_the_runtime_list_is_not_reading_it(self) -> None:
        assert advice_reads("SELF_INSTALL_RUNTIME_STORES = ('a/',)\n") == []


class TestEveryRemovalRouteIsGated:
    def test_the_scan_finds_the_known_routes(self) -> None:
        sites = {
            name
            for name, source in _modules().items()
            if ungated_removals(source, name) or "removal_blockers" in source
        }
        assert _KNOWN_ROUTES <= sites

    def test_each_removal_site_sits_in_a_function_that_calls_the_gate(self) -> None:
        offenders = sorted(
            site
            for name, source in _modules().items()
            for site in ungated_removals(source, name)
            if site not in EXEMPT
        )
        assert not offenders, (
            "an automatic worktree removal in a function that never calls the O10 gate "
            f"(removal_blockers / removal_regenerable): {offenders}"
        )

    def test_the_exemptions_are_per_function_and_still_needed(self) -> None:
        live = {
            site for name, source in _modules().items() for site in ungated_removals(source, name)
        }
        assert all("::" in key and reason for key, reason in EXEMPT.items())
        stale = sorted(set(EXEMPT) - live)
        assert not stale, f"exempt sites that no longer remove a worktree ungated: {stale}"

    def test_only_advice_files_read_the_wide_or_runtime_list(self) -> None:
        offenders = sorted(
            f"{name}:{line}"
            for name, source in _modules().items()
            if name not in ADVICE_READS
            for line in advice_reads(source)
        )
        assert not offenders, f"a removal gate may not read an advice-only list: {offenders}"

    def test_the_advice_allow_list_is_still_needed(self) -> None:
        modules = _modules()
        stale = [name for name in ADVICE_READS if not advice_reads(modules.get(name, ""))]
        assert not stale, f"allow-listed files that no longer read the lists: {stale}"
