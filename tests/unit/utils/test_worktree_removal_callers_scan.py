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
#: Calls that delete a path: a tree, a file, or an entry through a directory descriptor.
_DELETERS = frozenset({"rmtree", "unlink", "delete_unarchived"})
#: Helpers that run the removal and leave the content check to their caller.
_HELPERS = frozenset(
    {"_remove_worktree", "reap_worktree", "_delete_judged", "_drop_worktree", "delete_tree"}
)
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
    "core/whole_worktree_reap.py::_reap": (
        "the whole reap of a done worktree removes its ignored output by design, so the O10 "
        "gate would refuse every reap; it covers that gate's reason itself: WholeReap._walk "
        "reads the whole tree once, ignored directories included, never following a link, "
        "and refuses a .git directory or file, a bare repository, a second filesystem or an "
        "unfinished walk; untracked files not ignored keep it, and the tree is re-read after "
        "the scratch moves. Pinned by TestANestedRepositoryInIgnoredOutputKeepsIt in "
        "tests/unit/daemon/test_cli_worktree_reap_whole_review3.py, which "
        "test_the_whole_reap_exemption_rests_on_its_walk_pins requires"
    ),
    "core/whole_worktree_reap.py::_reap_gone": (
        "removes the registration of a worktree whose directory is already gone, so there is "
        "no content for the gate to read; its HEAD passed the landed check and its reflog "
        "was pinned first"
    ),
    "core/whole_worktree_reap.py::_delete_judged": (
        "the last step of _reap, its only caller: the walk and the re-read above cover it. A "
        "half-removed worktree's folder is deleted here, judged by the same walk"
    ),
    "core/whole_worktree_reap.py::_drop_worktree": (
        "the removal helper itself; its callers _delete_judged and _reap_gone are sites"
    ),
    "core/held_elsewhere.py::clear_loose": (
        "a step of _delete_judged, its only caller: it takes away the loose files proven to hold "
        "no work and the ignored files beside the daemon's ignore file, which the walk judged"
    ),
    "core/worktree_snapshot.py::_delete": (
        "a step of put_back, its only caller: it takes away one path of the change a vote let "
        "go, right after _refuse_changed found it still holds the voted bytes, which the "
        "snapshot commit keeps. Pinned by the late-change tests in "
        "tests/unit/core/test_worktree_snapshot.py"
    ),
    "core/scratch_clone_removal.py::remove_clone": (
        "removes a clone a person named, with its linked worktrees: judge_clone, its first step, "
        "asks the gate about the clone and about each worktree (_files), and one name the gate "
        "gives keeps them all. After the renames git answers in no worktree any more, so what "
        "arrived since is told by its time. Pinned by test_anything_of_value_in_one_keeps_everything "
        "in tests/unit/core/test_clone_worktrees.py"
    ),
    "core/half_removed_worktree.py::clear_removal_mark": (
        "unlinks its own note in the admin entry; no worktree content"
    ),
    "utils/git_repo.py::worktree_remove_argv": (
        "builds the argv of an automatic removal and runs nothing; each caller is a site"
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
#: Removal functions that may pass a force flag, with why. Empty for every automatic route.
FORCE_EXEMPT: dict[str, str] = {
    "utils/git_repo.py::worktree_remove_argv": (
        "builds an argv and runs nothing; only the WorktreeCreate undo asks it for --force"
    ),
    "handlers/worktree_create/worktree_create_handler.py::_undo_failed_add": (
        "not an automatic removal of finished work: it undoes the half-made worktree of this very "
        "add, forced only after a plain removal was refused and only for a registration that "
        "carries the token this run wrote; a killed add leaves seeded, untracked files a plain "
        "removal always refuses, so dropping the force would leave the debris registered"
    ),
}
EXEMPT.update(
    {
        "core/worktree_side.py::_place_lock": (
            "unlinks a stale spare-lock file of its own, not a worktree's content"
        ),
        "handlers/worktree_create/worktree_create_handler.py::_clear_token": (
            "unlinks the undo token file this run wrote; no worktree content"
        ),
        "plans_meta.py::_sync_links": (
            "unlinks stale plan-link symlinks of the plans meta tree; no worktree is removed"
        ),
    }
)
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


def _site_kind(node: ast.AST, scope: ast.AST, aliases: frozenset[str] = frozenset()) -> str | None:
    """What kind of worktree removal ``node`` is, or None; ``scope`` is its function or statement."""
    if isinstance(node, ast.Call | ast.Tuple | ast.List) and _is_remove_argv(node):
        return "argv"
    if not isinstance(node, ast.Call):
        return None
    name = _call_name(node)
    if name == "worktree_remove_argv":
        # The one builder of an automatic removal's argv: a call to it is a removal site.
        return "argv"
    if name in _HELPERS:
        return "helper"
    if name in _DELETERS or name in aliases:
        return "rmtree" if "worktree" in ast.unparse(scope).lower() else None
    return None


def _aliases(tree: ast.AST) -> frozenset[str]:
    """Local names an ``import`` gives to a deleter (``from shutil import rmtree as drop``)."""
    return frozenset(
        alias.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name in _DELETERS and alias.asname
    )


def _calls_gate(owner: ast.AST) -> bool:
    return any(isinstance(node, ast.Call) and _call_name(node) in _GATE for node in ast.walk(owner))


#: The flags that force a ``git worktree remove`` past git's own refusal.
_FORCE_FLAGS = frozenset({"--force", "-f", "-ff"})


def _methods(body: list[ast.stmt]) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """The methods of every class in ``body``, nested classes included."""
    found: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for statement in body:
        if not isinstance(statement, ast.ClassDef):
            continue
        for member in statement.body:
            if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                found.append(member)
        found.extend(_methods(statement.body))
    return found


def _units(tree: ast.Module) -> list[tuple[str, ast.AST | None, ast.AST]]:
    """``(name, function or None, root)`` for each function and each module-level statement."""
    units: list[tuple[str, ast.AST | None, ast.AST]] = [
        (node.name, node, node)
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    units.extend((method.name, method, method) for method in _methods(tree.body))
    units.extend(
        ("<module>", None, statement)
        for statement in tree.body
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )
    return units


def _forces(root: ast.AST) -> bool:
    """Whether ``root`` names a force flag as a string, or passes ``force=...`` to a call."""
    for node in ast.walk(root):
        if isinstance(node, ast.Constant) and node.value in _FORCE_FLAGS:
            return True
        if isinstance(node, ast.keyword) and node.arg == "force":
            return True
    return False


def forced_removals(source: str, module: str) -> list[str]:
    """``<module>::<function>`` of each function that removes a worktree and can force it."""
    tree = ast.parse(source)
    aliases = _aliases(tree)
    return sorted(
        f"{module}::{name}"
        for name, _owner, root in _units(tree)
        if _forces(root)
        and any(_site_kind(node, root, aliases) in ("argv", "helper") for node in ast.walk(root))
    )


def ungated_removals(source: str, module: str) -> list[str]:
    """``<module>::<function>`` of each removal site in a function that never calls the gate.

    The OUTERMOST enclosing function is the unit (a nested helper shares its owner's gate);
    a site outside any function is ``<module>::<module>``.
    """
    tree = ast.parse(source)
    aliases = _aliases(tree)
    found: set[str] = set()
    for name, owner, root in _units(tree):
        if owner is not None and _calls_gate(owner):
            continue
        if any(_site_kind(node, root, aliases) for node in ast.walk(root)):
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


class TestTheScannerClosesItsHoles:
    def test_a_method_of_a_nested_class(self) -> None:
        source = (
            "class Outer:\n"
            "    class Inner:\n"
            "        def drop(self, worktree_path):\n"
            "            shutil.rmtree(worktree_path)\n"
        )
        assert ungated_removals(source, "m.py") == ["m.py::drop"]

    def test_an_unlink_of_a_worktree_path(self) -> None:
        source = "def f(worktree_file):\n    worktree_file.unlink()\n"
        assert ungated_removals(source, "m.py") == ["m.py::f"]

    def test_a_delete_through_a_directory_descriptor(self) -> None:
        source = "def f(fd, worktree):\n    delete_unarchived(fd, worktree.name)\n"
        assert ungated_removals(source, "m.py") == ["m.py::f"]

    def test_an_aliased_rmtree(self) -> None:
        source = "from shutil import rmtree as drop\n" "def f(worktree):\n" "    drop(worktree)\n"
        assert ungated_removals(source, "m.py") == ["m.py::f"]

    def test_a_mention_of_the_gate_is_not_a_call_of_it(self) -> None:
        mention = "from m import removal_blockers\nx = removal_blockers\n"
        assert not _calls_gate(ast.parse(mention))
        assert _calls_gate(ast.parse("def f(p):\n    return removal_blockers(p)\n"))


class TestTheScannerSeesAForcedRemoval:
    def test_a_force_flag_appended_to_the_argv(self) -> None:
        source = (
            "def purge(repo, p):\n"
            "    args = ['worktree', 'remove']\n"
            "    args.append('--force')\n"
            "    run_git(repo, *args, str(p))\n"
        )
        assert forced_removals(source, "m.py") == ["m.py::purge"]

    def test_a_force_flag_inside_the_argv(self) -> None:
        for flag in ("--force", "-f", "-ff"):
            source = f"def f(r, p):\n    run_git(r, 'worktree', 'remove', '{flag}', str(p))\n"
            assert forced_removals(source, "m.py") == ["m.py::f"]

    def test_a_force_keyword_to_a_removal_helper(self) -> None:
        source = "def f(r, p):\n    _remove_worktree(r, p, force=True)\n"
        assert forced_removals(source, "m.py") == ["m.py::f"]

    def test_a_plain_removal_is_not_forced(self) -> None:
        source = "def f(r, p):\n    run_git(r, 'worktree', 'remove', str(p))\n"
        assert forced_removals(source, "m.py") == []

    def test_a_force_flag_outside_a_removal_function_is_out_of_scope(self) -> None:
        assert forced_removals("def f(r):\n    run_git(r, 'push', '--force')\n", "m.py") == []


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
            if ungated_removals(source, name) or _calls_gate(ast.parse(source))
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

    def test_no_automatic_removal_can_force_git(self) -> None:
        offenders = sorted(
            site
            for name, source in _modules().items()
            for site in forced_removals(source, name)
            if site not in FORCE_EXEMPT
        )
        assert not offenders, f"an automatic worktree removal that can pass --force: {offenders}"

    def test_the_force_exemptions_are_still_needed(self) -> None:
        live = {
            site for name, source in _modules().items() for site in forced_removals(source, name)
        }
        assert all(reason for reason in FORCE_EXEMPT.values())
        assert not sorted(set(FORCE_EXEMPT) - live)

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

    def test_the_whole_reap_exemption_rests_on_its_walk_pins(self) -> None:
        """The whole reap is exempt from the gate only while the tests of its walk exist.

        Its walk is what covers the gate's reason (a repository hidden in ignored output); if
        a pin is renamed or removed, the exemption goes with it until the pin is back.
        """
        pins = (
            Path(__file__).resolve().parents[2]
            / "unit"
            / "daemon"
            / "test_cli_worktree_reap_whole_review3.py"
        ).read_text(encoding="utf-8")
        required = (
            "class TestANestedRepositoryInIgnoredOutputKeepsIt",
            "def test_a_git_dir_inside_an_ignored_cache_keeps_the_worktree_and_is_named",
            "def test_a_git_file_inside_an_ignored_cache_keeps_the_worktree_and_is_named",
            "def test_a_bare_repository_inside_an_ignored_cache_keeps_the_worktree_and_is_named",
            "def test_an_ignored_symlink_is_never_descended_and_its_target_survives",
        )
        missing = [name for name in required if name not in pins]
        assert not missing, f"the whole reap's gate exemption has lost its walk pins: {missing}"
        assert "WholeReap._walk" in EXEMPT["core/whole_worktree_reap.py::_reap"]
