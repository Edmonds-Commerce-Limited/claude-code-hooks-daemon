"""A link walk that stops is unjudged, never a match on a pattern (GitHub #952).

A plain ``cp`` of one file is a link-following read rooted at that FILE. With the
link index cold, the walk checked its deadline before learning the root was a file,
so a slow evaluation answered ``patterns[0]`` and the copy was denied as "entry 1".
A file root holds no link below it, so it is never walked; and a caller that can
warn instead of deny is told the walk stopped (with why), not handed a pattern.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index, link_reach, protected_file_index
from claude_code_hooks_daemon.utils.link_reach import LinkFollow, reached_through_links
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex
from tests.indexed_project import index_project

_GLOB = "conf/vault.txt"


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()
    yield
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "conf").mkdir(parents=True)
    (root / _GLOB).write_bytes(b"not-a-real-secret\n")
    (root / "tree").mkdir()
    (root / "tree" / "data.txt").write_text("ordinary\n", encoding="utf-8")
    return root


@pytest.fixture()
def spent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every link walk starts with its deadline already passed (a slow evaluation)."""
    monkeypatch.setattr(link_reach, "DEADLINE_SECONDS", -1.0)


def _index(root: Path) -> ProtectedFileIndex:
    return index_project(root, (_GLOB,))


@pytest.mark.usefixtures("spent")
class TestAFileRootIsNeverWalked:
    def test_a_file_root_with_a_spent_deadline_reaches_nothing(self, project: Path) -> None:
        root = project / "tree" / "data.txt"
        assert reached_through_links(str(root), LinkFollow.ALL, _index(project)) is None

    def test_a_missing_root_with_a_spent_deadline_reaches_nothing(self, project: Path) -> None:
        root = project / "tree" / "absent.txt"
        assert reached_through_links(str(root), LinkFollow.ALL, _index(project)) is None


class TestAStoppedWalkIsReportedNotMatched:
    @pytest.mark.usefixtures("spent")
    def test_a_spent_deadline_is_reported_to_the_caller(self, project: Path) -> None:
        stopped: list[str] = []
        found = reached_through_links(
            str(project / "tree"), LinkFollow.ALL, _index(project), on_stopped=stopped.append
        )
        assert found is None
        assert stopped == ["the walk passed its deadline"]

    def test_a_walk_past_its_cap_is_reported_to_the_caller(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("a", "b", "c"):
            (project / "tree" / name).mkdir()
        monkeypatch.setattr(link_reach, "WALK_DIRECTORY_CAP", 2)
        stopped: list[str] = []
        found = reached_through_links(
            str(project / "tree"), LinkFollow.ALL, _index(project), on_stopped=stopped.append
        )
        assert found is None
        assert stopped == ["the walk passed its directory cap"]

    def test_a_stop_that_is_not_for_time_or_size_still_fails_closed(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (project / "tree" / "v").symlink_to(project / _GLOB)

        def unreadable(_link: str) -> link_reach._Kind:
            raise link_reach._Stopped("a link whose target cannot be stat-ed")

        monkeypatch.setattr(link_reach, "_kind", unreadable)
        stopped: list[str] = []
        found = reached_through_links(
            str(project / "tree"), LinkFollow.ALL, _index(project), on_stopped=stopped.append
        )
        assert found == _GLOB
        assert stopped == []

    def test_a_root_holding_a_nul_byte_raises(self, project: Path) -> None:
        with pytest.raises(ValueError):
            reached_through_links(str(project / "tr\0ee"), LinkFollow.ALL, _index(project))

    @pytest.mark.usefixtures("spent")
    def test_without_a_listener_a_stopped_walk_still_fails_closed(self, project: Path) -> None:
        found = reached_through_links(str(project / "tree"), LinkFollow.ALL, _index(project))
        assert found == _GLOB
