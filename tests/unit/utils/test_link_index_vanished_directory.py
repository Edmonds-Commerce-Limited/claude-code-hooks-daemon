"""A directory removed while it is being listed holds nothing; it is not unlistable (GitHub #994).

The link index and the per-call link walk list a project's directories one at a time. In
a working copy where agents create and remove scratch and temporary directories all the
time, a directory can exist when it is queued or stat-ed and be gone by the time it is
listed. Such a directory holds no link and no ``cd`` can land in it, so it adds nothing
to the scan. Classing it as "cannot be listed" stopped the scan for an unknown, which
the secret guard denies, refusing ordinary commands with no protected path in them. A
directory refused for any other reason (permissions) is still unknown and still stops it.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.link_index import build_link_index


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    link_index.reset_link_indexes()
    yield
    link_index.reset_link_indexes()


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    """A project with a directory holding a link and a plain directory beside it."""
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "proj"
    (root / "a").mkdir(parents=True)
    (root / "a" / "dlink").symlink_to(outside)
    (root / "plain" / "deeper").mkdir(parents=True)
    return root


def _refusing(
    monkeypatch: pytest.MonkeyPatch, target: Path, error: Callable[[str], OSError]
) -> None:
    """``os.scandir`` of ``target`` raises ``error``; every other directory lists as usual."""
    real = os.scandir

    def scandir(path: str) -> Any:
        if os.path.normpath(str(path)) == str(target):
            raise error(str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)


def _gone(path: str) -> OSError:
    return FileNotFoundError(errno.ENOENT, "No such file or directory", path)


def _replaced_by_a_file(path: str) -> OSError:
    return NotADirectoryError(errno.ENOTDIR, "Not a directory", path)


def _refused(path: str) -> OSError:
    return PermissionError(errno.EACCES, "Permission denied", path)


class TestTheLinkIndex:
    @pytest.mark.parametrize("error", [_gone, _replaced_by_a_file], ids=["gone", "now-a-file"])
    def test_a_directory_removed_before_it_is_relisted_does_not_stop_the_scan(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch, error: Callable[[str], OSError]
    ) -> None:
        index = build_link_index(str(tree))
        _refusing(monkeypatch, tree / "plain", error)
        result = index.verify()
        assert result.complete, result.reason
        assert str(tree / "a") in result.value.holding

    @pytest.mark.parametrize("error", [_gone, _replaced_by_a_file], ids=["gone", "now-a-file"])
    def test_a_directory_removed_during_the_build_does_not_stop_the_scan(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch, error: Callable[[str], OSError]
    ) -> None:
        _refusing(monkeypatch, tree / "plain", error)
        result = build_link_index(str(tree)).verify()
        assert result.complete, result.reason

    def test_a_directory_refused_by_permissions_still_stops_the_scan(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = build_link_index(str(tree))
        _refusing(monkeypatch, tree / "plain", _refused)
        result = index.verify()
        assert not result.complete
        assert result.reason == f"{link_index._UNLISTED}: `{tree / 'plain'}`"


class TestThePerCallWalk:
    @pytest.mark.parametrize("error", [_gone, _replaced_by_a_file], ids=["gone", "now-a-file"])
    def test_a_directory_removed_before_it_is_listed_does_not_stop_the_walk(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch, error: Callable[[str], OSError]
    ) -> None:
        _refusing(monkeypatch, tree / "plain", error)
        result = sfm._walk_project_links(str(tree))
        assert result.complete, result.reason

    def test_a_directory_refused_by_permissions_still_stops_the_walk(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _refusing(monkeypatch, tree / "plain", _refused)
        result = sfm._walk_project_links(str(tree))
        assert not result.complete
        assert result.reason == f"{sfm._SCAN_UNLISTED}: `{tree / 'plain'}`"
