"""GitHub #1001 slice 2 (design C1): a verify scoped to the read root.

Plan 00652, DESIGN-hotspot3-narrowing.md. ``LinkIndex.verify_under(scope)`` runs the
whole verify's per-directory proof, unchanged, from ``scope`` instead of the project
root, so a read of ``src/`` costs ``src/``'s directories. These tests hold it to the
whole verify and to a fresh walk (security review 3, tests 1, 4, 6 and 7).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils.link_index import LinkIndex, ProvenListings, build_link_index
from tests.unit.utils.link_lstat_counter import count_index_lstats
from tests.unit.utils.test_link_index_verify_cost_1001 import _SEEDS, _mutate, _project, _truth


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    link_index.reset_link_indexes()
    yield
    link_index.reset_link_indexes()


def _directories_under(scope: Path) -> set[str]:
    """Every real directory at or below ``scope``, by a fresh walk that follows no link."""
    found: set[str] = set()
    pending = [str(scope)]
    while pending:
        path = pending.pop()
        found.add(path)
        with os.scandir(path) as entries:
            pending.extend(
                entry.path
                for entry in entries
                if not entry.is_symlink() and entry.is_dir(follow_symlinks=False)
            )
    return found


def _keys_under(index: LinkIndex, scope: Path) -> set[str]:
    prefix = str(scope).rstrip("/") + "/"
    return {
        key
        for key in index.directory_keys_for_tests()
        if key == str(scope) or key.startswith(prefix)
    }


def _is_real_directory(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


class TestAScopedVerifyAnswersAsTheWholeVerifyDoes:
    """Security review 3, test 1: scoped == whole filtered to the scope, on every tree and change."""

    @pytest.mark.parametrize("warm", [True, False], ids=["settled", "racy"])
    @pytest.mark.parametrize("seed", _SEEDS)
    def test_every_scope_after_random_changes(self, tmp_path: Path, seed: int, warm: bool) -> None:
        root, outside, rng, directories = _project(tmp_path, seed)
        index = build_link_index(str(root))
        if warm:
            index.age_for_tests(seconds=3600)
        for _ in range(rng.randint(0, 4)):
            _mutate(root, directories, outside, rng)
        for _ in range(rng.randint(2, 8)):
            scope = rng.choice(directories)
            if rng.random() < 0.5:
                _mutate(root, directories, outside, rng)
            result = index.verify_under(str(scope))
            assert result.complete, result.reason
            if _is_real_directory(scope):
                holding, directory_links, links = _truth(scope)
                assert set(result.value.links) == links, scope
                assert set(result.value.holding) == holding, scope
                assert set(result.value.directory_links) == directory_links, scope
                assert _keys_under(index, scope) == _directories_under(scope), scope
            else:
                assert result.value.links == ()
        whole = index.verify()
        assert whole.complete, whole.reason
        assert set(whole.value.links) == _truth(root)[2]
        fresh = build_link_index(str(root))
        assert index.directory_keys_for_tests() == fresh.directory_keys_for_tests()
        assert set(fresh.verify().value.links) == set(whole.value.links)

    @pytest.mark.parametrize("seed", _SEEDS)
    def test_a_scoped_verify_before_each_whole_verify_leaves_it_exact(
        self, tmp_path: Path, seed: int
    ) -> None:
        root, outside, rng, directories = _project(tmp_path, seed)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        for _ in range(rng.randint(2, 5)):
            for _ in range(rng.randint(1, 3)):
                _mutate(root, directories, outside, rng)
            index.verify_under(str(rng.choice(directories)))
            whole = index.verify()
            assert whole.complete, whole.reason
            assert set(whole.value.links) == _truth(root)[2]
            assert index.directory_keys_for_tests() == _directories_under(root)

    def test_the_project_root_as_scope_is_the_whole_verify(self, tmp_path: Path) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 11)
        index = build_link_index(str(root))
        assert index.verify_under(str(root)) == index.verify()

    def test_a_subtree_read_lstats_only_its_own_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "proj"
        for number in range(40):
            for leaf in range(3):
                (root / f"b{number}" / f"c{leaf}").mkdir(parents=True)
        for number in range(7):
            (root / "src" / f"s{number}").mkdir(parents=True)
        index = build_link_index(str(root))
        calls = count_index_lstats(monkeypatch)
        assert index.verify_under(str(root / "src")).complete
        assert sorted(calls) == sorted(_directories_under(root / "src"))
        assert set(calls.values()) == {1}, "the scope itself is lstat-ed once, not twice"


class TestScopeShapes:
    """Security review 3, test 7: a scope that is not a plain directory under the root."""

    def test_a_file_scope_is_an_empty_finished_result_that_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        (root / "afile").write_bytes(b"x")
        index = build_link_index(str(root))
        before = index.directory_keys_for_tests()
        result = index.verify_under(str(root / "afile"))
        assert result.complete
        assert result.value.links == ()
        assert index.directory_keys_for_tests() == before

    def test_a_missing_scope_is_an_empty_finished_result_that_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        index = build_link_index(str(root))
        before = index.directory_keys_for_tests()
        result = index.verify_under(str(root / "absent" / "deeper"))
        assert result.complete
        assert result.value.links == ()
        assert index.directory_keys_for_tests() == before

    def test_a_scope_that_is_a_link_stops_and_is_never_listed(self, tmp_path: Path) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        (root / "real").mkdir()
        (root / "real" / "inner").symlink_to(root)
        (root / "alias").symlink_to(root / "real")
        index = build_link_index(str(root))
        before = index.directory_keys_for_tests()
        result = index.verify_under(str(root / "alias"))
        assert not result.complete
        assert result.reason == link_index.SCOPE_IS_LINK
        assert result.value.links == ()
        assert index.directory_keys_for_tests() == before, "no key spelled through a link"

    def test_a_scope_that_cannot_be_stat_ed_stops(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        (root / "locked").mkdir()
        index = build_link_index(str(root))
        real = os.lstat

        def refusing(path: str) -> os.stat_result:
            if path == str(root / "locked"):
                raise PermissionError(13, "refused")
            return real(path)

        monkeypatch.setattr(os, "lstat", refusing)
        result = index.verify_under(str(root / "locked"))
        assert not result.complete
        assert result.reason == link_index.SCOPE_UNREADABLE

    @pytest.mark.parametrize("sibling", ["proj2/a", "elsewhere", "proj/../x"])
    def test_a_scope_outside_the_root_is_refused(self, tmp_path: Path, sibling: str) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        index = build_link_index(str(root))
        with pytest.raises(ValueError, match="scope"):
            index.verify_under(str(tmp_path / sibling))


class TestWriteBack:
    """Security review 3, test 6: the write-back replaces the scope's subtree and nothing else."""

    def test_deleted_children_leave_no_key(self, tmp_path: Path) -> None:
        root = tmp_path / "proj"
        (root / "a" / "b" / "c").mkdir(parents=True)
        (root / "a" / "d").mkdir()
        (root / "other" / "keep").mkdir(parents=True)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        shutil.rmtree(root / "a" / "b")
        assert index.verify_under(str(root / "a")).complete
        assert _keys_under(index, root / "a") == {str(root / "a"), str(root / "a" / "d")}
        assert str(root / "other" / "keep") in index.directory_keys_for_tests()

    def test_a_scoped_verify_never_drops_a_key_outside_its_scope(self, tmp_path: Path) -> None:
        root = tmp_path / "proj"
        (root / "a").mkdir(parents=True)
        (root / "gone").mkdir()
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        shutil.rmtree(root / "gone")
        assert index.verify_under(str(root / "a")).complete
        assert str(root / "gone") in index.directory_keys_for_tests(), "only a whole verify prunes"

    def test_a_stopped_scoped_verify_writes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "proj"
        (root / "a").mkdir(parents=True)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        before = index.directory_keys_for_tests()
        for number in range(3):
            (root / "a" / f"new{number}").mkdir()
        monkeypatch.setattr(link_index, "VERIFY_RELIST_CAP", 1)
        result = index.verify_under(str(root / "a"))
        assert not result.complete
        assert index.directory_keys_for_tests() == before

    def test_the_whole_index_is_counted_against_the_directory_cap(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "proj"
        for name in ("a", "b", "c", "d", "e"):
            (root / name).mkdir(parents=True)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        cap = index.directory_count_for_tests() + 1
        monkeypatch.setattr(link_index, "BUILD_DIRECTORY_CAP", cap)
        for number in range(3):
            (root / "a" / f"new{number}").mkdir()
        result = index.verify_under(str(root / "a"))
        assert not result.complete
        assert "overflowed" in result.reason
        assert index.overflowed
        assert index.directory_count_for_tests() == 0, "cleared, never truncated to fit"

    def test_a_scope_inside_the_cap_is_stored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "proj"
        for name in ("a", "b"):
            (root / name).mkdir(parents=True)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        monkeypatch.setattr(
            link_index, "BUILD_DIRECTORY_CAP", index.directory_count_for_tests() + 1
        )
        (root / "a" / "new").mkdir()
        assert index.verify_under(str(root / "a")).complete
        assert str(root / "a" / "new") in index.directory_keys_for_tests()


class TestUnlistableDirectories:
    """Security review 3, test 4: an unlistable directory inside the scope stops it, outside does not."""

    @pytest.fixture()
    def locked(self, tmp_path: Path) -> Iterator[tuple[Path, Path]]:
        if os.geteuid() == 0:
            pytest.skip("root lists a mode 000 directory")
        root = tmp_path / "proj"
        (root / "inside" / "locked").mkdir(parents=True)
        (root / "outside" / "locked").mkdir(parents=True)
        (root / "clean").mkdir()
        (root / "inside" / "locked").chmod(0)
        (root / "outside" / "locked").chmod(0)
        try:
            yield root, root / "inside"
        finally:
            (root / "inside" / "locked").chmod(0o755)
            (root / "outside" / "locked").chmod(0o755)

    def test_inside_the_scope_it_stops(self, locked: tuple[Path, Path]) -> None:
        root, inside = locked
        index = build_link_index(str(root))
        result = index.verify_under(str(inside))
        assert not result.complete
        assert "cannot be listed" in result.reason

    def test_outside_the_scope_it_does_not_matter(self, locked: tuple[Path, Path]) -> None:
        root, _inside = locked
        index = build_link_index(str(root))
        assert index.verify_under(str(root / "clean")).complete


class TestTheJudgementBudget:
    """Review 4, E3: a scoped verify stopped by the judgement's budget is not the index's own miss."""

    def test_the_budget_stop_has_its_own_reason(self, tmp_path: Path) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        index = build_link_index(str(root))
        result = index.verify_under(str(root), budget_seconds=-1.0)
        assert not result.complete
        assert result.reason == link_index.JUDGEMENT_BUDGET
        assert result.reason != link_index._DEADLINE

    def test_a_budget_longer_than_the_index_deadline_stops_as_the_index_deadline(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        index = build_link_index(str(root))
        monkeypatch.setattr(link_index, "VERIFY_DEADLINE_SECONDS", -1.0)
        result = index.verify_under(str(root), budget_seconds=60.0)
        assert result.reason == link_index._DEADLINE

    def test_a_budget_stop_releases_nothing_and_starts_no_build(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        assert link_index.link_scan_for(str(root)) is None
        link_index.wait_for_link_index(timeout=link_index.BUILD_DEADLINE_SECONDS)
        held = link_index._indexes[os.path.normpath(str(root))]
        builds: list[str] = []
        monkeypatch.setattr(link_index, "_start_build", builds.append)
        for _ in range(3):
            result = link_index.link_scan_under(
                str(root), str(root), budget_seconds=-1.0, proven=None
            )
            assert result is not None
            assert result.reason == link_index.JUDGEMENT_BUDGET
        assert builds == []
        assert held.directory_count_for_tests() > 0
        assert held.verify().complete

    def test_the_index_s_own_deadline_still_starts_a_rebuild(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        assert link_index.link_scan_for(str(root)) is None
        link_index.wait_for_link_index(timeout=link_index.BUILD_DEADLINE_SECONDS)
        builds: list[str] = []
        monkeypatch.setattr(link_index, "_start_build", builds.append)
        monkeypatch.setattr(link_index, "VERIFY_DEADLINE_SECONDS", -1.0)
        result = link_index.link_scan_under(str(root), str(root), budget_seconds=60.0, proven=None)
        assert result is not None
        assert result.reason == link_index._DEADLINE
        assert builds == [os.path.normpath(str(root))]

    def test_no_index_yet_is_none_and_starts_a_build(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 5)
        builds: list[str] = []
        monkeypatch.setattr(link_index, "_start_build", builds.append)
        assert (
            link_index.link_scan_under(str(root), str(root), budget_seconds=1.0, proven=None)
            is None
        )
        assert builds == [os.path.normpath(str(root))]


class TestProvenListings:
    """Review 3 F1, R1: a directory proved in this judgement is not proved again, and is still reported."""

    def test_a_second_scoped_verify_reuses_the_proof_and_reports_the_same_links(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _outside, _rng, _directories = _project(tmp_path, 9)
        index = build_link_index(str(root))
        proven: ProvenListings = {}
        first = index.verify_under(str(root), proven=proven)
        assert first.complete
        assert set(proven) == _directories_under(root)
        calls = count_index_lstats(monkeypatch)
        second = index.verify_under(str(root), proven=proven)
        assert second == first
        assert sum(calls.values()) == 0

    def test_a_nested_scope_reports_every_link_below_it_from_the_proof(
        self, tmp_path: Path
    ) -> None:
        root, _outside, _rng, directories = _project(tmp_path, 21)
        index = build_link_index(str(root))
        proven: ProvenListings = {}
        assert index.verify_under(str(root), proven=proven).complete
        for scope in directories:
            if _is_real_directory(scope):
                nested = index.verify_under(str(scope), proven=proven)
                assert set(nested.value.links) == _truth(scope)[2]

    def test_a_stopped_result_proves_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "proj"
        (root / "a").mkdir(parents=True)
        index = build_link_index(str(root))
        index.age_for_tests(seconds=3600)
        for number in range(3):
            (root / "a" / f"new{number}").mkdir()
        monkeypatch.setattr(link_index, "VERIFY_RELIST_CAP", 1)
        proven: ProvenListings = {}
        assert not index.verify_under(str(root / "a"), proven=proven).complete
        assert proven == {}
