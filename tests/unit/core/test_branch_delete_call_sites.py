"""Every place in ``src/`` that runs a branch delete is the one executor, or is listed here.

``core/branch_delete_exec.py`` is the one executor: a local branch goes by a conditional
``update-ref -d`` on the proven oid, a remote one by a leased push. This scan reads the
syntax tree of every source file and finds each git argument list that would delete a
branch: ``branch`` with ``-d``, ``-D`` or ``--delete``, ``update-ref`` with ``-d``, and
``push`` with ``--delete`` or a ``:refs/heads/...`` refspec. A site outside the executor
fails the test unless ``ALLOWED`` names it with the reason it is not a second delete route.
Text that only names a command (guard messages, advice strings) is never an argument list,
so it is not a site.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "claude_code_hooks_daemon"
EXECUTOR = "core/branch_delete_exec.py"

#: Path (relative to the package) -> why this site is not a second delete route.
ALLOWED: dict[str, str] = {
    "handlers/worktree_create/worktree_create_handler.py": (
        "undoes the one branch this handler created a moment earlier, conditional on the "
        "tip it created it at and after the checked-out check; it never deletes a branch "
        "it did not create"
    ),
    "core/whole_worktree_reap.py": (
        "expires only its own refs/reaped/<name>/<n> pins, 14 days after the reap; a ledger "
        "entry outside refs/reaped is refused, so it never deletes a branch (the reap's branch "
        "delete goes through delete_local_branch)"
    ),
    "core/tag_retire.py": (
        "removes a tag, only below refs/tags/ and only while it still names the object that "
        "was proven to be held elsewhere; it never deletes a branch"
    ),
}

_BRANCH_DELETE_FLAGS = frozenset({"-d", "-D", "--delete"})
_REFSPEC_DELETE = re.compile(r"^f?['\"]:(refs/heads/|\{HEADS_PREFIX\})")


def _words(node: ast.AST) -> list[str]:
    """The literal string elements directly inside a call, tuple or list."""
    if isinstance(node, ast.Call):
        elements: list[ast.expr] = list(node.args)
    elif isinstance(node, ast.Tuple | ast.List):
        elements = list(node.elts)
    else:
        return []
    return [e.value for e in elements if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def _deletes_a_branch(node: ast.AST) -> bool:
    words = set(_words(node))
    if "update-ref" in words and "-d" in words:
        return True
    if "branch" in words and words & _BRANCH_DELETE_FLAGS:
        return True
    if "push" in words and "--delete" in words:
        return True
    # A refspec with an empty source (`:refs/heads/x`) deletes the remote ref, wherever the
    # list holding it is built.
    return isinstance(node, ast.JoinedStr | ast.Constant) and bool(
        _REFSPEC_DELETE.match(ast.unparse(node))
    )


def delete_sites(source: str) -> list[int]:
    """Line numbers of each branch-deleting argument list in ``source``."""
    tree = ast.parse(source)
    return sorted(
        {n.lineno for n in ast.walk(tree) if isinstance(n, ast.expr) and _deletes_a_branch(n)}
    )


def _sources() -> list[Path]:
    return sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)


class TestTheScanSeesADelete:
    @pytest.mark.parametrize(
        "code",
        [
            'run_git(repo, "branch", "-d", name)',
            'run_git(repo, "branch", "-D", name)',
            'run_git(repo, "branch", "--delete", name)',
            'run_git(repo, "update-ref", "-d", ref, oid)',
            'steps = [("update-ref", "-d", ref, oid)]',
            'run_git(repo, "push", remote, "--delete", name)',
            'run_git(repo, "push", remote, f":{HEADS_PREFIX}{name}")',
            'run_git(repo, "push", remote, ":refs/heads/topic")',
        ],
    )
    def test_each_delete_shape_is_found(self, code: str) -> None:
        assert delete_sites(code) != []

    @pytest.mark.parametrize(
        "code",
        [
            'message = "git branch -d topic"',
            'run_git(repo, "branch", "--list")',
            'run_git(repo, "update-ref", ref, new, old)',
            'run_git(repo, "push", remote, "topic")',
            'run_git(repo, "worktree", "remove", path)',
        ],
    )
    def test_text_and_other_commands_are_not_a_site(self, code: str) -> None:
        assert delete_sites(code) == []


class TestEveryDeleteIsTheExecutorOrListed:
    def test_the_executor_still_deletes(self) -> None:
        source = (SRC / EXECUTOR).read_text(encoding="utf-8")

        assert len(delete_sites(source)) >= 2

    def test_no_other_site_runs_a_branch_delete(self) -> None:
        strays = {
            path.relative_to(SRC).as_posix(): delete_sites(path.read_text(encoding="utf-8"))
            for path in _sources()
        }
        strays = {
            name: lines
            for name, lines in strays.items()
            if lines and name != EXECUTOR and name not in ALLOWED
        }

        assert strays == {}, (
            "a branch delete outside core/branch_delete_exec.py: route it through "
            "delete_local_branch or push_leased_deletes, or list it in ALLOWED with a reason"
        )

    def test_every_allowed_entry_has_a_reason_and_still_deletes(self) -> None:
        for name, reason in ALLOWED.items():
            assert len(reason.split()) >= 8, f"{name}: the reason is too short"
            source = (SRC / name).read_text(encoding="utf-8")
            assert delete_sites(source) != [], f"{name} no longer deletes a branch: drop it"
