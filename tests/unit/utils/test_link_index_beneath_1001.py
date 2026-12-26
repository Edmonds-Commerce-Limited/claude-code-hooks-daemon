"""A read of one folder checks the link index of that folder only (GitHub #1001).

``cp -r docs to/`` asks for the links below ``docs``. The whole project was read for
the answer, which cost seconds in a project with very many directories.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils.link_reach import _Links
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope
from tests.unit.utils.test_link_index_verify_cost_1001 import _mutate, _project

_FAR = 1e12


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    link_index.reset_link_indexes()
    yield
    link_index.reset_link_indexes()


def _built(root: Path) -> link_index.LinkIndex:
    link_index.prewarm(str(root))
    link_index.wait_for_link_index(30.0)
    held = link_index._indexes[str(root)]
    held.age_for_tests(seconds=3600)
    return held


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for name in ("one", "two"):
        (root / name / "deep").mkdir(parents=True)
        (root / name / "deep" / "link").symlink_to(tmp_path)
    (root / "way").symlink_to(root / "one")
    _built(root)
    return root


@pytest.fixture()
def stats(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every path the index reads the state of."""
    seen: list[str] = []
    real = os.lstat

    def counted(path: str) -> os.stat_result:
        seen.append(str(path))
        return real(path)

    monkeypatch.setattr(link_index.os, "lstat", counted)
    return seen


def _beneath(root: Path, folder: Path) -> list[str]:
    return sorted(_Links(str(root), _FAR).beneath(str(folder)))


def test_only_the_folder_asked_for_is_read(project: Path, stats: list[str]) -> None:
    assert _beneath(project, project / "one") == [str(project / "one" / "deep" / "link")]
    assert not [path for path in stats if path.startswith(str(project / "two"))]


def test_the_whole_project_is_still_read_for_its_root(project: Path) -> None:
    assert len(_beneath(project, project)) == 3


def test_a_folder_reached_through_a_link_is_read_where_it_is(project: Path) -> None:
    assert _beneath(project, project / "way") == [str(project / "one" / "deep" / "link")]


def test_a_new_link_below_it_is_seen(project: Path) -> None:
    (project / "one" / "fresh").mkdir()
    (project / "one" / "fresh" / "late").symlink_to(project)
    assert str(project / "one" / "fresh" / "late") in _beneath(project, project / "one")


def test_a_folder_made_since_is_listed(project: Path) -> None:
    (project / "new").mkdir()
    (project / "new" / "link").symlink_to(project)
    assert _beneath(project, project / "new") == [str(project / "new" / "link")]


def test_one_request_reads_a_folder_once(project: Path, stats: list[str]) -> None:
    with request_memo_scope():
        _beneath(project, project / "one")
        _beneath(project, project / "one")
    assert stats.count(str(project / "one" / "deep")) == 1


def test_a_later_read_of_the_whole_project_is_right_after_a_part_was_read(project: Path) -> None:
    (project / "two" / "deep" / "link").unlink()
    (project / "one" / "deep" / "more").symlink_to(project)
    assert len(_beneath(project, project / "one")) == 2
    assert _beneath(project, project) == sorted(
        str(project / name) for name in ("one/deep/link", "one/deep/more", "way")
    )


@pytest.mark.parametrize("seed", range(40))
def test_each_folder_answers_as_the_whole_does(tmp_path: Path, seed: int) -> None:
    root, outside, rng, directories = _project(tmp_path, seed)
    _built(root)
    for _ in range(4):
        _mutate(root, directories, outside, rng)
    live = [one for one in directories if one.is_dir() and not one.is_symlink()]
    parts = {folder: _beneath(root, folder) for folder in rng.sample(live, min(6, len(live)))}
    whole = link_index.build_link_index(str(root)).verify()
    assert whole.complete
    for folder, found in parts.items():
        real = str(folder)
        assert found == sorted(
            link for link in whole.value.links if link.startswith(real + os.sep)
        ), folder
