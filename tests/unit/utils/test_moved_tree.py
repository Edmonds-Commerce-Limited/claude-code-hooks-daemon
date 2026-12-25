"""What the guard can tell about a directory an ``mv`` relocates (GitHub #1072)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import moved_tree
from claude_code_hooks_daemon.utils.moved_tree import (
    climbs_after_a_name,
    links_unmoved,
    operands_written,
)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A directory with a file, a nested directory and no link."""
    root = tmp_path.resolve() / "tree"
    (root / "sub" / "deep").mkdir(parents=True)
    (root / "log.txt").write_text("x\n")
    (root / "sub" / "deep" / "a.txt").write_text("x\n")
    return root


class TestATreeWhoseLinksLeadWhereTheyDidBefore:
    def test_a_tree_without_a_link(self, tree: Path) -> None:
        assert links_unmoved(str(tree), absolute=False)

    @pytest.mark.parametrize(
        ("link", "target"),
        [
            ("l", "log.txt"),
            ("l", "./sub/deep"),
            ("sub/l", "../log.txt"),
            ("sub/deep/l", "../../log.txt"),
        ],
    )
    def test_a_relative_link_that_stays_inside(self, tree: Path, link: str, target: str) -> None:
        (tree / link).symlink_to(target)
        assert links_unmoved(str(tree), absolute=False)

    @pytest.mark.parametrize(
        ("link", "target"),
        [
            ("l", ".."),
            ("l", "../tree/log.txt"),
            ("sub/l", "../../other"),
            ("l", "sub/../../other"),
            ("l", "sub/../log.txt"),
        ],
    )
    def test_a_relative_link_that_may_leave(self, tree: Path, link: str, target: str) -> None:
        (tree / link).symlink_to(target)
        assert links_unmoved(str(tree), absolute=True) is False

    def test_an_absolute_link_only_where_the_caller_takes_one(self, tree: Path) -> None:
        (tree / "sub" / "l").symlink_to("/etc")
        assert links_unmoved(str(tree), absolute=True)
        assert not links_unmoved(str(tree), absolute=False)

    def test_a_link_itself(self, tree: Path) -> None:
        link = tree.parent / "link"
        link.symlink_to(tree)
        assert links_unmoved(str(link), absolute=True) is True
        assert links_unmoved(str(link), absolute=False) is False
        relative = tree.parent / "relative"
        relative.symlink_to("tree")
        assert links_unmoved(str(relative), absolute=True) is False

    def test_a_plain_file(self, tree: Path) -> None:
        assert links_unmoved(str(tree / "log.txt"), absolute=True) is None

    def test_a_missing_directory(self, tree: Path) -> None:
        assert links_unmoved(str(tree / "none"), absolute=True) is None

    def test_a_directory_that_cannot_be_listed(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = os.scandir

        def refusing(path: str) -> object:
            if path.endswith("deep"):
                raise PermissionError(path)
            return real(path)

        monkeypatch.setattr(moved_tree.os, "scandir", refusing)
        assert links_unmoved(str(tree), absolute=True) is None

    def test_more_entries_than_the_walk_takes(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(moved_tree, "MAX_ENTRIES", 2)
        assert links_unmoved(str(tree), absolute=True) is None

    def test_a_walk_out_of_time(self, tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(moved_tree, "WALK_SECONDS", -1.0)
        assert links_unmoved(str(tree), absolute=True) is None


@pytest.mark.parametrize(
    ("path", "expected"),
    [("../a", False), ("./../../a/b", False), ("a/b", False), ("a/../b", True), ("/a/..", True)],
)
def test_a_climb_after_a_name(path: str, expected: bool) -> None:
    assert climbs_after_a_name(path) is expected


class TestWhereAStatementWrites:
    @pytest.mark.parametrize(
        ("segment", "expected"),
        [
            ("mkdir -p a/b", []),
            ("echo done", []),
            ("cd sub", []),
            ("ln -s x y", []),
            ("mv x y", []),
            ("cp -a x y", ["x", "y"]),
            ("cp -a x y 2>err", ["x", "y", "2>err"]),
            ("git worktree add wt -b topic", ["wt", "topic"]),
            ("/bin/ls x", []),
            ("/usr/bin/cp x y", ["x", "y"]),
            ("rg x --sort path", []),
            ("sort -c a", []),
        ],
    )
    def test_a_known_statement(self, segment: str, expected: list[str]) -> None:
        assert operands_written(segment.split(), segment) == expected

    @pytest.mark.parametrize(
        "segment",
        [
            "tar xf a.tar",
            "./make-links.sh",
            "python3 build.py",
            "git checkout topic",
            "git worktree repair wt",
            "cp -t a x",
            "cp -atdir x",
            "cp --target-directory=a x",
            "mkdir $(ln -s / a/l)",
            "mkdir `ln -s / a/l`",
            "echo x > >(sh)",
            "cat <(sh x)",
            "while mv a b",
            "until mv a b",
            "for i in 1 2",
            "select i in 1 2",
            "mkdir() { sh x",
            "function mkdir { sh x",
            "sh x & mkdir y",
            "PATH=./bin mkdir y",
            # A project's own program that has the name of a known one.
            "./test",
            "scripts/date",
            "bin/diff a b",
            "/opt/bin/ls",
            "./cp a b",
            # An option that starts a program.
            "rg --pre ./x y",
            "rg --pre=./x y",
            "rg --hostname-bin ./x y",
            "sort --compress-program=./x a",
            "sort --comp ./x a",
        ],
    )
    def test_a_statement_that_may_write_anywhere(self, segment: str) -> None:
        assert operands_written(segment.split(), segment) is None
