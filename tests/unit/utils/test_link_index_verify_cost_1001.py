"""GitHub #1001: a cheaper whole-index verify that gives exactly the same answers.

Plan 00652's narrowing design, candidate C9: the per-listing invariant check
(``_well_formed``) runs once when a listing is made instead of on every verify,
and the loop does less per directory. Nothing is skipped: every directory is
still lstat-ed and compared, so the answers cannot change. The differential
tests below hold that to account against an independent fresh walk.
"""

from __future__ import annotations

import errno
import os
import random
import shutil
from collections import deque
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils.link_index import LinkIndex, build_link_index

_SEEDS = range(40)


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    link_index.reset_link_indexes()
    yield
    link_index.reset_link_indexes()


def _truth(root: Path) -> tuple[set[str], set[str], set[str]]:
    """Holding directories, directory links and all links, by a fresh walk that follows no link."""
    holding: set[str] = set()
    directory_links: set[str] = set()
    links: set[str] = set()
    queue: deque[str] = deque([str(root)])
    while queue:
        path = queue.popleft()
        with os.scandir(path) as entries:
            found = list(entries)
        here = [entry.path for entry in found if entry.is_symlink()]
        if here:
            holding.add(path)
        links.update(here)
        for link in here:
            try:
                if Path(link).is_dir():
                    directory_links.add(link)
            except OSError as exc:
                assert exc.errno in (errno.ELOOP, errno.ENOENT, errno.ENOTDIR)
        queue.extend(
            entry.path
            for entry in found
            if not entry.is_symlink() and entry.is_dir(follow_symlinks=False)
        )
    return holding, directory_links, links


def _answer(index: LinkIndex) -> tuple[set[str], set[str], set[str]]:
    result = index.verify()
    assert result.complete, result.reason
    return set(result.value.holding), set(result.value.directory_links), set(result.value.links)


def _random_tree(root: Path, outside: Path, rng: random.Random) -> list[Path]:
    """Nested directories with file, directory, dangling, looping and escaping links."""
    directories = [root]
    for number in range(rng.randint(5, 40)):
        parent = rng.choice(directories)
        child = parent / f"d{number}"
        child.mkdir()
        directories.append(child)
    for number in range(rng.randint(1, 12)):
        _add_link(rng.choice(directories), f"l{number}", directories, outside, rng)
    return directories


def _add_link(
    where: Path, name: str, directories: list[Path], outside: Path, rng: random.Random
) -> None:
    kind = rng.choice(["file", "inner-dir", "outer-dir", "dangling", "loop", "parent"])
    link = where / name
    if kind == "file":
        link.symlink_to(outside / "dummy")
    elif kind == "inner-dir":
        link.symlink_to(rng.choice(directories))
    elif kind == "outer-dir":
        link.symlink_to(outside)
    elif kind == "dangling":
        link.symlink_to(outside / "missing")
    elif kind == "loop":
        link.symlink_to(link)
    else:
        link.symlink_to("..")


def _mutate(root: Path, directories: list[Path], outside: Path, rng: random.Random) -> None:
    """One change a verify must see: a new link, a new directory, a removal, a swap."""
    live = [
        directory for directory in directories if directory.is_dir() and not directory.is_symlink()
    ]
    action = rng.choice(["link", "directory", "remove", "unlink", "file-swap", "rename"])
    target = rng.choice(live)
    if action == "link":
        _add_link(target, f"m{rng.randrange(10**6)}", live, outside, rng)
    elif action == "directory":
        fresh = target / f"n{rng.randrange(10**6)}"
        fresh.mkdir()
        _add_link(fresh, "inside", live, outside, rng)
        directories.append(fresh)
    elif action == "remove" and target != root:
        shutil.rmtree(target)
    elif action == "unlink":
        existing = [entry for entry in target.iterdir() if entry.is_symlink()]
        if existing:
            rng.choice(existing).unlink()
    elif action == "file-swap" and target != root:
        shutil.rmtree(target)
        target.write_bytes(b"now a file")
    elif action == "rename" and target != root:
        target.rename(target.with_name(f"r{rng.randrange(10**6)}"))


def _project(tmp_path: Path, seed: int) -> tuple[Path, Path, random.Random, list[Path]]:
    rng = random.Random(seed)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "dummy").write_bytes(b"x")
    root = tmp_path / "proj"
    root.mkdir()
    return root, outside, rng, _random_tree(root, outside, rng)


class TestTheVerifyAnswersAsAFreshWalkDoes:
    """The differential the change is held to: same answers on every tree and change."""

    @pytest.mark.parametrize("seed", _SEEDS)
    def test_a_settled_index_after_changes(self, tmp_path: Path, seed: int) -> None:
        root, outside, rng, directories = _project(tmp_path, seed)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        assert _answer(index) == _truth(root)
        for _ in range(rng.randint(1, 6)):
            _mutate(root, directories, outside, rng)
        assert _answer(index) == _truth(root)
        assert _answer(index) == _truth(root), "a second verify, on what the first stored"

    @pytest.mark.parametrize("seed", _SEEDS)
    def test_an_index_inside_its_racy_window(self, tmp_path: Path, seed: int) -> None:
        root, outside, rng, directories = _project(tmp_path, seed)
        index = build_link_index(str(root))
        for _ in range(rng.randint(1, 6)):
            _mutate(root, directories, outside, rng)
        assert _answer(index) == _truth(root)


class TestTheInvariantIsCheckedWhenAListingIsMade:
    """C9: a settled verify re-checks no stored listing's shape; a corrupt one still stops it."""

    def test_a_settled_verify_does_not_re_check_every_stored_listing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 7)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        calls: list[str] = []
        real = link_index._well_formed

        def counting(path: str, entries: tuple[str, ...]) -> bool:
            calls.append(path)
            return real(path, entries)

        monkeypatch.setattr(link_index, "_well_formed", counting)
        assert index.verify().complete
        assert calls == [], "nothing was re-listed, so no listing needs its shape checked again"

    def test_a_listing_stored_under_another_directory_is_corrupt(self, tmp_path: Path) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 3)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        index.misfile_for_tests()
        result = index.verify()
        assert not result.complete
        assert "corrupt" in result.reason
