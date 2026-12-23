"""The own-plain removal mechanics: an inventory removed node by node, never by recursion (#1050)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_own_plain import (
    Removal,
    inventory_digest,
    newest_change_seconds,
    plain_refusal,
    remove_inventory,
)
from claude_code_hooks_daemon.core.scratch_walk import Node, NodeKind, kind_of


def _node(base: Path, rel: str) -> Node:
    info = os.lstat(base / rel)
    return Node(
        rel,
        kind_of(info.st_mode),
        0 if (base / rel).is_dir() and not (base / rel).is_symlink() else info.st_size,
        dev=info.st_dev,
        ino=info.st_ino,
        mtime_ns=info.st_mtime_ns,
    )


def _inventory(base: Path, *rels: str) -> list[Node]:
    return [_node(base, rel) for rel in rels]


class TestRemoveInventory:
    def test_it_removes_exactly_the_judged_nodes_deepest_first(self, tmp_path: Path) -> None:
        (tmp_path / "e" / "d").mkdir(parents=True)
        (tmp_path / "e" / "d" / "a.txt").write_text("a")
        (tmp_path / "e" / "b.txt").write_text("bb")
        nodes = _inventory(tmp_path, "e", "e/d", "e/d/a.txt", "e/b.txt")
        assert remove_inventory(tmp_path, nodes) == Removal(removed=4, changed=0)
        assert not (tmp_path / "e").exists()

    def test_a_node_that_changed_stays_with_the_directories_above_it(self, tmp_path: Path) -> None:
        (tmp_path / "e").mkdir()
        (tmp_path / "e" / "a.txt").write_text("a")
        nodes = _inventory(tmp_path, "e", "e/a.txt")
        (tmp_path / "e" / "a.txt").write_text("rewritten")
        assert remove_inventory(tmp_path, nodes) == Removal(removed=0, changed=1)
        assert (tmp_path / "e" / "a.txt").read_text() == "rewritten"

    def test_every_directory_above_a_kept_node_stays_uncounted(self, tmp_path: Path) -> None:
        (tmp_path / "e" / "d" / "c").mkdir(parents=True)
        (tmp_path / "e" / "d" / "c" / "a.txt").write_text("a")
        nodes = _inventory(tmp_path, "e", "e/d", "e/d/c", "e/d/c/a.txt")
        (tmp_path / "e" / "d" / "c" / "a.txt").write_text("rewritten")
        assert remove_inventory(tmp_path, nodes) == Removal(removed=0, changed=1)
        assert (tmp_path / "e" / "d" / "c" / "a.txt").exists()

    def test_a_sibling_sharing_a_name_prefix_with_a_kept_directory_is_removed(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "e" / "d").mkdir(parents=True)
        (tmp_path / "e" / "dx").mkdir()
        (tmp_path / "e" / "dx" / "a.txt").write_text("a")
        nodes = _inventory(tmp_path, "e/d", "e/dx", "e/dx/a.txt")
        (tmp_path / "e" / "dx" / "a.txt").write_text("rewritten")
        assert remove_inventory(tmp_path, nodes) == Removal(removed=1, changed=1)
        assert not (tmp_path / "e" / "d").exists()
        assert (tmp_path / "e" / "dx" / "a.txt").exists()

    def test_a_directory_that_gained_a_child_stays_and_is_counted(self, tmp_path: Path) -> None:
        (tmp_path / "e").mkdir()
        nodes = _inventory(tmp_path, "e")
        (tmp_path / "e" / "late.txt").write_text("new")
        assert remove_inventory(tmp_path, nodes) == Removal(removed=0, changed=1)
        assert (tmp_path / "e" / "late.txt").exists()

    def test_a_link_is_unlinked_and_never_followed(self, tmp_path: Path) -> None:
        target = tmp_path / "outside"
        target.mkdir()
        (target / "keep.txt").write_text("k")
        (tmp_path / "e").mkdir()
        (tmp_path / "e" / "door").symlink_to(target)
        nodes = _inventory(tmp_path, "e", "e/door")
        assert remove_inventory(tmp_path, nodes).removed == 2
        assert (target / "keep.txt").read_text() == "k"

    def test_a_directory_replaced_by_a_link_is_not_entered(self, tmp_path: Path) -> None:
        target = tmp_path / "outside"
        target.mkdir()
        (target / "a.txt").write_text("a")
        (tmp_path / "e" / "d").mkdir(parents=True)
        (tmp_path / "e" / "d" / "a.txt").write_text("a")
        nodes = _inventory(tmp_path, "e", "e/d", "e/d/a.txt")
        (tmp_path / "e" / "d" / "a.txt").unlink()
        (tmp_path / "e" / "d").rmdir()
        (tmp_path / "e" / "d").symlink_to(target)
        result = remove_inventory(tmp_path, nodes)
        assert (target / "a.txt").exists()
        assert result.removed == 0
        assert result.changed >= 1

    def test_a_vanished_node_is_not_counted_as_changed(self, tmp_path: Path) -> None:
        (tmp_path / "e").mkdir()
        (tmp_path / "e" / "a.txt").write_text("a")
        nodes = _inventory(tmp_path, "e", "e/a.txt")
        (tmp_path / "e" / "a.txt").unlink()
        assert remove_inventory(tmp_path, nodes) == Removal(removed=1, changed=0)

    def test_a_session_directory_that_cannot_be_opened_raises(self, tmp_path: Path) -> None:
        with pytest.raises(OSError):
            remove_inventory(tmp_path / "missing", [])


class TestDigestAndAge:
    def test_the_digest_ignores_order_and_content(self) -> None:
        one = Node("e/a", NodeKind.FILE, 3)
        two = Node("e/b", NodeKind.FILE, 4)
        assert inventory_digest([one, two]) == inventory_digest([two, one])
        assert inventory_digest([one]) != inventory_digest([Node("e/a", NodeKind.FILE, 4)])

    def test_the_newest_change_is_the_largest_mtime_in_seconds(self) -> None:
        nodes = [Node("a", NodeKind.FILE, 1, mtime_ns=2_000_000_000), Node("b", NodeKind.FILE, 1)]
        assert newest_change_seconds(nodes) == 2.0
        assert newest_change_seconds([]) == 0.0


class TestPlainRefusal:
    def test_a_large_entry_is_refused_by_count(self) -> None:
        nodes = [Node(f"e/{i}", NodeKind.FILE, 1) for i in range(10_001)]
        assert "more than" in plain_refusal(nodes, ())

    def test_an_unread_node_is_a_special_file(self) -> None:
        assert "special file" in plain_refusal([Node("e", NodeKind.UNREAD, 0)], ())

    def test_a_git_file_names_the_worktree_route(self) -> None:
        nodes = [
            Node("e", NodeKind.DIRECTORY, 0),
            Node("e/.git", NodeKind.FILE, 20),
            Node("e/n.txt", NodeKind.FILE, 9),
        ]
        why = plain_refusal(nodes, ("e/.git",))
        assert "repository" in why
        assert "scratch retire --worktree" in why

    def test_a_git_directory_marker_is_a_repository(self) -> None:
        nodes = [Node("e", NodeKind.DIRECTORY, 0), Node("e/.git", NodeKind.DIRECTORY, 0)]
        assert "repository" in plain_refusal(nodes, ("e/.git",))
