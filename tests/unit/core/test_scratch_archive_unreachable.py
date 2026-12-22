"""Only the ``scratch-sweep`` CLI and the disposal modules reach the archive modules (Plan 00627 Task 3.8).

The archive store, claim, pack, removal and expiry modules can delete from a
scratch root. Their entry point is ``daemon/cli.py`` (``restore``, ``keep``,
``status``, ``purge-archives``) and the two disposal modules; no handler, hook or
other module may import or name them, so the deleting path cannot be reached
without the explicit command.
"""

from __future__ import annotations

import ast
from pathlib import Path

import claude_code_hooks_daemon

_PACKAGE = Path(claude_code_hooks_daemon.__file__).parent

#: Every module outside ``core/scratch_archive*`` allowed to import or name them.
ALLOWED = [
    # Imports only the read-only liveness check ``scratch_archive_facts.entry_in_use``
    # before detaching a voted branch's worktree (#816); it reaches nothing that deletes.
    "core/branch_delete_decision.py",
    "core/merged_worktree_disposal.py",
    "core/scratch_apply.py",
    "core/scratch_deletion.py",
    # The hold store (#1060) imports only ``check_name`` and the no-replace rename
    # ``rename_noreplace_between`` from the claim module; its three verbs hold, restore and
    # list, so it has no delete path and no archive is written or read.
    "core/scratch_hold_store.py",
    # ``scratch retire`` re-reads an entry's liveness (``entry_in_use``) just before its
    # deletion, and deletes only through ``scratch_deletion``; no archive is touched (#858).
    "core/scratch_retire.py",
    # ``scratch retire --worktree`` re-reads liveness (``entry_in_use``) and opens a session
    # directory (``open_dir``) before a deletion made only through ``scratch_deletion``;
    # no archive is written or read (#596).
    "core/scratch_worktree_dispose.py",
    "daemon/cli.py",
]


def _is_archive_module(path: Path) -> bool:
    return path.parent.name == "core" and path.name.startswith("scratch_archive")


def _imported(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def _naming_modules() -> list[str]:
    found = []
    for path in sorted(_PACKAGE.rglob("*.py")):
        if _is_archive_module(path):
            continue
        text = path.read_text(encoding="utf-8")
        names = _imported(ast.parse(text))
        if any("scratch_archive" in name for name in names) or "scratch_archive" in text:
            found.append(path.relative_to(_PACKAGE).as_posix())
    return found


def test_only_the_cli_imports_or_names_archive_modules() -> None:
    assert _naming_modules() == ALLOWED
