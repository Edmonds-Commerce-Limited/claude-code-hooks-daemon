"""secret_file_guard: a moved directory is judged by the links it holds (GitHub #1072).

A directory that changes its parent leads where it did before when it holds no link
that a move changes, and nothing earlier in the command may have put one there. It is
then judged on its own content. Otherwise a later read of it is allowed with a warning that names
the move, and a protected path the command spells out is still refused.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import (
    link_index,
    moved_tree,
    path_exclusion,
    protected_file_index,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Plain folders to move, one holding links, and a protected file under ``keys``."""
    root = tmp_path.resolve() / "proj"
    for folder in (
        "new/pkg",
        "wt",
        "other",
        "deep/er",
        "keys",
        "holds",
        "inner/sub",
        "leaves",
        "absolute",
    ):
        (root / folder).mkdir(parents=True)
    for folder in ("new", "new/pkg", "wt", "other", "holds", "inner/sub", "leaves", "absolute"):
        (root / folder / "log.txt").write_text("x\n")
    (root / "keys" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "holds" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "inner" / "l").symlink_to("sub/log.txt")
    (root / "leaves" / "l").symlink_to("../keys")
    (root / "absolute" / "l").symlink_to(root / "keys")
    (root / "wt" / "l").symlink_to(root / "keys")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _said(command: str, root: Path) -> tuple[Decision, str]:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command.replace("{K}", _PROTECTED)},
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, "\n".join([result.reason or "", *(result.context or [])])


class TestAMovedDirectoryWithoutSuchALink:
    @pytest.mark.parametrize(
        "command",
        [
            "mv new other/ && cat other/new/log.txt",
            "mv new deep/er/ && cat deep/er/new/log.txt",
            "mv new deep/er/ && grep -R x deep",
            "mv inner deep/er/ && cat deep/er/inner/l",
            "./build.sh && mv new other/ && cat other/new/log.txt",
            "mv new other/moved && grep -r x other/moved",
            "mv new other/ && cd other && go test ./new/pkg/ 2>&1 | grep -v ok",
            "mv new other/ && gofmt -l other/new",
            "mv new other/ && git add other/new",
            "mkdir -p other/a && mv new other/a/ && du other/a",
            "git worktree add tree topic && mv new tree/ && cat tree/new/log.txt",
            "cp -a other copy && mv new copy/ && cat copy/new/log.txt",
            "D=other; mv new $D/ && cat $D/new/log.txt",
            "mv inner other/ && cat other/inner/l",
            "bash -c 'mv new other/ && cat other/new/log.txt'",
        ],
    )
    def test_allowed(self, project: Path, command: str) -> None:
        decision, said = _said(command, project)
        assert decision == Decision.ALLOW, said
        assert said == "", said


class TestAMovedDirectoryThatLeadsToAProtectedFile:
    @pytest.mark.parametrize(
        "command",
        [
            "mv holds deep/er/ && grep -r x deep/er/holds",
            "mv holds other/ && grep -r x other/holds",
            "mv absolute deep/er/ && cat deep/er/absolute/l/*",
            "mv absolute deep/er/ && grep -R x deep/er/absolute",
            "mv absolute/l deep/er/ && grep -R x deep/er/l",
            # The command itself links to, moves or copies what leads to the file.
            "ln -s @ROOT/keys new/l && mv new deep/er/ && grep -R x deep/er/new",
            "mv absolute new/ && mv new deep/er/ && grep -R x deep/er/new",
            "cp -a wt/l new/ && mv new deep/er/ && cat deep/er/new/l/x",
            "cp -at new wt/l && mv new deep/er/ && cat deep/er/new/l/x",
            # A link already in the destination is judged as without the move.
            "mv new wt/ && cat wt/l/*",
            "mv new wt/ && grep -R x wt",
            "mv new wt/ && cat wt/l/{K}",
        ],
    )
    def test_denied(self, project: Path, command: str) -> None:
        decision, said = _said(command.replace("@ROOT", str(project)), project)
        assert decision == Decision.DENY, said


#: A move after which the guard cannot tell where a read of the moved directory leads.
_NOT_TOLD = [
    # A link the move changes.
    ("mv leaves deep/er/", "cat deep/er/leaves/l/x"),
    ("mv leaves other/", "cat other/leaves/l/x"),
    ("mv leaves other", "grep -R x other"),
    # A link an earlier part of the command puts there.
    ("ln -s ../keys new/l && mv new deep/er/", "cat deep/er/new/l/x"),
    ("ln -s ../keys new/l && mv new other/", "cat other/new/l/x"),
    ("ln -s @ROOT/keys new/l && mv new moved", "cat moved/l/x"),
    ("tar xf links.tar -C new && mv new deep/er/", "cat deep/er/new/l/x"),
    ("./links.sh; mv new deep/er/", "cat deep/er/new/l/x"),
    ("f() { ./links.sh; }; f; mv new deep/er/", "cat deep/er/new/l/x"),
    ("git worktree add new/tree topic && mv new deep/er/", "cat deep/er/new/tree/x"),
    # A `..` after a link leaves the place the spelling shows.
    ("mv wt/l/../new deep/er/", "cat deep/er/new/l/x"),
]


class TestAMovedDirectoryThatMayLeadElsewhere:
    @pytest.mark.parametrize(("moves", "read"), _NOT_TOLD)
    def test_a_later_read_warns_and_names_the_move(
        self, project: Path, moves: str, read: str
    ) -> None:
        moves = moves.replace("@ROOT", str(project))
        decision, said = _said(f"{moves} && {read}", project)
        assert decision == Decision.ALLOW, said
        assert "could NOT fully judge" in said, said
        assert f"`{moves[moves.rindex('mv '):]}`" in said, said
        assert "Matched protected-path class" not in said, said

    @pytest.mark.parametrize(("moves", "read"), _NOT_TOLD)
    def test_a_protected_path_beside_it_is_denied(
        self, project: Path, moves: str, read: str
    ) -> None:
        moves = moves.replace("@ROOT", str(project))
        for command in (f"{moves} && {read} && cat keys/{{K}}", f"cat keys/{{K}}; {moves}; {read}"):
            decision, said = _said(command, project)
            assert decision == Decision.DENY, said

    def test_a_loop_may_put_a_link_there(self, project: Path) -> None:
        command = "for i in 1 2; do mv new deep/er/; ./links.sh; done; cat deep/er/new/l/x"
        decision, said = _said(command, project)
        assert decision == Decision.ALLOW, said
        assert "`mv new deep/er/`" in said, said

    def test_a_real_match_after_it_is_found(self, project: Path) -> None:
        command = "mv leaves other/ && cat other/leaves/log.txt && grep -r x keys"
        decision, said = _said(command, project)
        assert decision == Decision.DENY, said
        assert "Matched protected-path class" in said, said


class TestAMovedDirectoryThatHoldsTheProtectedFile:
    @pytest.mark.parametrize(
        "command",
        [
            "mv keys new/ && cat new/keys/{K}",
            "mv keys new && cat new/{K}",
            "mv keys gone && cat gone/{K}",
            "mv keys gone/ && cat gone/keys/{K}",
            "mv -t new/ keys && cat new/keys/{K}",
            "mv -T keys gone && cat gone/{K}",
            "git mv keys gone && cat gone/{K}",
            "mv keys new/ && grep -r x new",
            "mv keys gone && grep -r x gone",
            "mv keys gone && cat gone/*",
            "mv -T keys gone && grep -r x gone",
            "mv absolute gone && mv gone other/ && cat other/gone/l/*",
            "mv absolute gone && mv gone last && grep -R x last",
        ],
    )
    def test_denied(self, project: Path, command: str) -> None:
        decision, said = _said(command, project)
        assert decision == Decision.DENY, said


class TestAMoveIsNeverSilentWhereItMayLeadElsewhere:
    def test_a_link_that_leads_there_only_from_the_new_place(self, project: Path) -> None:
        (project / "late").mkdir()
        (project / "late" / "l").symlink_to("../../keys")
        decision, said = _said("mv late other/ && cat other/late/l/*", project)
        assert decision == Decision.DENY or "`mv late other/`" in said, said

    def test_a_destination_that_is_a_link_to_a_folder_elsewhere(self, project: Path) -> None:
        (project / "late").mkdir()
        (project / "late" / "l").symlink_to("../../keys")
        (project / "away").symlink_to(project / "deep")
        decision, said = _said("mv late away/ && cat away/late/l/*", project)
        assert decision == Decision.DENY or "`mv late away/`" in said, said

    @pytest.mark.parametrize("bound", ["MAX_ENTRIES", "WALK_SECONDS"])
    def test_a_walk_cut_short_warns(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, bound: str
    ) -> None:
        monkeypatch.setattr(moved_tree, bound, 0)
        decision, said = _said("mv new deep/er/ && cat deep/er/new/log.txt", project)
        assert decision == Decision.ALLOW, said
        assert "`mv new deep/er/`" in said, said
