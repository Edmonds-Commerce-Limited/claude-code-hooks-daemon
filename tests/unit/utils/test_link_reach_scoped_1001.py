"""GitHub #1001 slice 2 (designs C1 and C2): link-following reads judged from a scoped verify.

Plan 00652, DESIGN-hotspot3-narrowing.md and its security reviews 3 and 4. A read
verifies only the directories it can reach, and the reads of one judgement share
the directories already proved in it. Every verdict must be today's verdict: the
requirements R1 to R4 and edits E1 to E5 are named in the class docstrings.
"""

from __future__ import annotations

import os
import random
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import (
    link_index,
    link_reach,
    protected_file_index,
    secret_file_matching,
)
from claude_code_hooks_daemon.utils.link_reach import LinkFollow, reached_through_links
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex
from tests.indexed_project import index_project
from tests.unit.utils.link_lstat_counter import count_index_lstats
from tests.unit.utils.test_link_reach import _GLOB, _PATTERNS, _with_link_index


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
    (root / "docs").mkdir()
    (root / "docs" / "readme.txt").write_text("ordinary\n", encoding="utf-8")
    (root / "tree").mkdir()
    return root


def _settled(root: Path) -> ProtectedFileIndex:
    """The protected-file index, with the link index built and settled so it is the source."""
    index = index_project(root, _PATTERNS)
    _with_link_index(root)
    return index


def _reach(path: Path, follow: LinkFollow, index: ProtectedFileIndex) -> str | None:
    return reached_through_links(str(path), follow, index)


class TestOneProofPerJudgement:
    """R1 and the design's C2 count: reads of one call share proofs, two calls do not."""

    def test_two_reads_in_one_call_prove_each_directory_once(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (project / "tree" / "deep").mkdir()
        (project / "tree" / "docs").symlink_to(project / "docs")
        index = _settled(project)
        calls = count_index_lstats(monkeypatch)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.ALL, index) is None
            assert _reach(project / "tree", LinkFollow.ALL, index) is None
        assert calls[str(project / "tree")] == 1
        assert max(calls.values()) == 1

    def test_two_calls_prove_it_twice(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (project / "tree" / "docs").symlink_to(project / "docs")
        index = _settled(project)
        calls = count_index_lstats(monkeypatch)
        assert _reach(project / "tree", LinkFollow.ALL, index) is None
        assert _reach(project / "tree", LinkFollow.ALL, index) is None
        assert calls[str(project / "tree")] == 2

    def test_a_judgement_proves_at_most_the_whole_index_however_the_scopes_overlap(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R2: nested directories, each also the target of a link from the read root."""
        big = project / "big"
        chain = big
        for name in "abcdef":
            chain = chain / name
            chain.mkdir(parents=True)
            (big / f"to-{name}").symlink_to(chain)
        index = _settled(project)
        held = link_index._indexes[os.path.normpath(str(project))]
        calls = count_index_lstats(monkeypatch)
        assert _reach(big, LinkFollow.ALL, index) is None
        assert max(calls.values()) == 1
        assert sum(calls.values()) <= held.directory_count_for_tests()


class TestTheShareIsKeyedByScope:
    """R1 and review 4 E1: a proof is reused, never a result, so no scope loses a link."""

    def test_a_followed_directory_links_target_is_judged_after_the_roots_proof(
        self, project: Path
    ) -> None:
        (project / "hop").mkdir()
        (project / "hop" / "next").symlink_to(project / "conf")
        (project / "tree" / "first").symlink_to(project / "hop")
        index = _settled(project)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.ALL, index) == _GLOB

    def test_a_chain_and_a_loop_of_directory_links(self, project: Path) -> None:
        (project / "a").mkdir()
        (project / "b").mkdir()
        (project / "a" / "to-b").symlink_to(project / "b")
        (project / "b" / "to-a").symlink_to(project / "a")
        (project / "b" / "vault").symlink_to(project / _GLOB)
        (project / "tree" / "start").symlink_to(project / "a")
        index = _settled(project)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.ALL, index) == _GLOB

    def test_two_read_roots_in_one_call_each_see_their_own_links(self, project: Path) -> None:
        (project / "other").mkdir()
        (project / "other" / "vault").symlink_to(project / _GLOB)
        index = _settled(project)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.ALL, index) is None
            assert _reach(project / "other", LinkFollow.ALL, index) == _GLOB

    def test_siblings_whose_names_share_a_prefix_do_not_contain_each_other(
        self, project: Path
    ) -> None:
        (project / "tree2").mkdir()
        (project / "tree2" / "vault").symlink_to(project / _GLOB)
        index = _settled(project)
        with link_reach.judgement_share():
            assert _reach(project / "tree2", LinkFollow.ALL, index) == _GLOB
            assert _reach(project / "tree", LinkFollow.ALL, index) is None

    def test_a_nested_second_read_that_follows_a_link_only_it_follows(self, project: Path) -> None:
        (project / "tree" / "sub").mkdir()
        (project / "tree" / "sub" / "dir").symlink_to(project / "conf")
        index = _settled(project)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.FILES, index) is None
            assert _reach(project / "tree" / "sub", LinkFollow.ALL, index) == _GLOB

    def test_the_fallback_walk_never_enters_the_share(self, project: Path) -> None:
        (project / "tree" / "vault").symlink_to(project / _GLOB)
        index = index_project(project, _PATTERNS)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.ALL, index) == _GLOB
            held = link_reach._judgement_share.get()
            assert held is not None
            assert all(listings == {} for listings in held.values())

    def test_a_stopped_scope_is_not_reused_for_a_nested_one(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (project / "tree" / "sub").mkdir()
        index = _settled(project)
        for number in range(3):
            (project / "tree" / f"new{number}").mkdir()
        (project / "tree" / "sub" / "vault").symlink_to(project / _GLOB)
        monkeypatch.setattr(link_index, "VERIFY_RELIST_CAP", 1)
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.FILES, index) == _GLOB
            assert _reach(project / "tree" / "sub", LinkFollow.FILES, index) == _GLOB


class TestTheShareDiesWithTheCall:
    """R1: the share is not the computed-cd scan, and it outlives nothing."""

    def test_no_scoped_result_reaches_the_computed_cd_scan(self, project: Path) -> None:
        (project / "docs" / "ln").symlink_to(project / "docs" / "readme.txt")
        (project / "tree" / "ln").symlink_to(project / "docs" / "readme.txt")
        index = _settled(project)
        with secret_file_matching.link_scan_scope():
            assert _reach(project / "tree", LinkFollow.ALL, index) is None
            assert secret_file_matching._link_scan_scope.get() == {}
            scan = secret_file_matching.scan_project_links(str(project))
            assert scan.complete
            assert str(project / "docs") in scan.value.directories
            assert str(project / "tree") in scan.value.directories

    def test_the_share_is_gone_after_the_call_and_unseen_by_another_thread(
        self, project: Path
    ) -> None:
        index = _settled(project)
        seen_elsewhere: list[object] = []
        with link_reach.judgement_share():
            assert _reach(project / "tree", LinkFollow.ALL, index) is None
            assert link_reach._judgement_share.get() is not None
            thread = threading.Thread(
                target=lambda: seen_elsewhere.append(link_reach._judgement_share.get())
            )
            thread.start()
            thread.join()
        assert seen_elsewhere == [None]
        assert link_reach._judgement_share.get() is None

    def test_a_lone_call_leaves_no_share_behind(self, project: Path) -> None:
        index = _settled(project)
        assert _reach(project / "tree", LinkFollow.ALL, index) is None
        assert link_reach._judgement_share.get() is None


class TestUnlistableDirectories:
    """Review 3 test 4: an unlistable directory inside the read denies, one outside does not."""

    @pytest.fixture()
    def locked(self, project: Path) -> Iterator[Path]:
        if os.geteuid() == 0:
            pytest.skip("root lists a mode 000 directory")
        (project / "tree" / "locked").mkdir()
        (project / "docs" / "locked").mkdir()
        (project / "tree" / "locked").chmod(0)
        (project / "docs" / "locked").chmod(0)
        try:
            yield project
        finally:
            (project / "tree" / "locked").chmod(0o755)
            (project / "docs" / "locked").chmod(0o755)

    @pytest.mark.parametrize("settled", [True, False], ids=["link-index", "walk"])
    def test_inside_the_read_it_denies(self, locked: Path, settled: bool) -> None:
        index = _settled(locked) if settled else index_project(locked, _PATTERNS)
        assert _reach(locked / "tree", LinkFollow.ALL, index) == _GLOB

    @pytest.mark.parametrize("settled", [True, False], ids=["link-index", "walk"])
    def test_outside_the_read_it_does_not_matter(self, locked: Path, settled: bool) -> None:
        index = _settled(locked) if settled else index_project(locked, _PATTERNS)
        assert _reach(locked / "conf", LinkFollow.ALL, index) is None


class TestTheJudgementDeadline:
    """R2 and review 4 E3: a spent budget denies, never an answer from the links so far."""

    def test_a_deadline_already_passed_denies(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (project / "tree" / "docs").symlink_to(project / "docs" / "readme.txt")
        index = _settled(project)
        monkeypatch.setattr(link_reach, "deadline_within", lambda _seconds: time.monotonic() - 1.0)
        assert _reach(project / "tree", LinkFollow.ALL, index) == _GLOB

    def test_a_deadline_already_passed_is_reported_to_the_listener_not_answered(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (project / "tree" / "docs").symlink_to(project / "docs" / "readme.txt")
        index = _settled(project)
        monkeypatch.setattr(link_reach, "deadline_within", lambda _seconds: time.monotonic() - 1.0)
        told: list[str] = []
        found = reached_through_links(
            str(project / "tree"), LinkFollow.ALL, index, on_stopped=told.append
        )
        assert found is None
        assert len(told) == 1

    def test_repeated_budget_stops_start_no_index_build(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = _settled(project)
        builds: list[str] = []
        monkeypatch.setattr(link_index, "_start_build", builds.append)
        monkeypatch.setattr(link_reach, "deadline_within", lambda _seconds: time.monotonic() - 1.0)
        for _ in range(5):
            assert _reach(project / "tree", LinkFollow.ALL, index) == _GLOB
        assert builds == []
        held = link_index._indexes[os.path.normpath(str(project))]
        assert held.directory_count_for_tests() > 0


class TestScopeShapes:
    """R4 and review 4 E5: every spelling of a read root gives today's verdict."""

    @pytest.fixture()
    def linked(self, project: Path) -> Path:
        (project / "tree" / "deep").mkdir()
        (project / "tree" / "deep" / "conf").symlink_to(project / "conf")
        return project

    @pytest.mark.parametrize("source", ["walk", "link-index"])
    def test_a_symlinked_ancestor_inside_the_project(self, linked: Path, source: str) -> None:
        (linked / "alias").symlink_to(linked / "tree")
        index = _settled(linked) if source == "link-index" else index_project(linked, _PATTERNS)
        assert _reach(linked / "alias", LinkFollow.ALL, index) == _GLOB
        assert _reach(linked / "alias" / "deep", LinkFollow.ALL, index) == _GLOB
        assert _reach(linked / "tree" / ".." / "tree" / "deep", LinkFollow.ALL, index) == _GLOB
        assert _reach(Path(f"{linked}/tree//deep/"), LinkFollow.ALL, index) == _GLOB

    def test_the_project_reached_through_a_symlink_is_scoped_in_the_index_spelling(
        self, linked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        alias = tmp_path / "alias-of-project"
        alias.symlink_to(linked)
        index = index_project(alias, _PATTERNS)
        _with_link_index(alias)
        scoped = [_reach(root / "tree", LinkFollow.ALL, index) for root in (alias, linked)]
        monkeypatch.setattr(
            link_reach._Links, "beneath", _whole_verify_beneath(link_reach._Links.beneath)
        )
        whole = [_reach(root / "tree", LinkFollow.ALL, index) for root in (alias, linked)]
        assert scoped == whole
        held = link_index._indexes[os.path.normpath(str(alias))]
        prefix = str(alias) + "/"
        assert all(
            key == str(alias) or key.startswith(prefix) for key in held.directory_keys_for_tests()
        )

    def test_a_scope_that_is_not_its_own_real_path_stops_and_denies(
        self, linked: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (linked / "alias").symlink_to(linked / "tree")
        index = _settled(linked)
        real_realpath = os.path.realpath
        tree = str(linked / "tree")

        def lying(path: str) -> str:
            # The root's real path is reported as the alias, whose own real path is the tree.
            return str(linked / "alias") if path == tree else real_realpath(path)

        monkeypatch.setattr(os.path, "realpath", lying)
        assert _reach(linked / "tree", LinkFollow.ALL, index) == _GLOB

    def test_a_root_swapped_for_a_link_after_the_realpath_stops_and_is_never_empty(
        self, linked: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (linked / "swap").symlink_to(linked / "tree")
        index = _settled(linked)
        real_realpath = os.path.realpath
        tree, swap = str(linked / "tree"), str(linked / "swap")

        def swapped(path: str) -> str:
            return swap if path in (tree, swap) else real_realpath(path)

        monkeypatch.setattr(os.path, "realpath", swapped)
        held = link_index._indexes[os.path.normpath(str(linked))]
        before = held.directory_keys_for_tests()
        assert _reach(linked / "tree", LinkFollow.ALL, index) == _GLOB
        assert held.directory_keys_for_tests() == before

    def test_a_scope_that_is_a_link_re_resolves_at_most_once(
        self, linked: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (linked / "swap").symlink_to(linked / "tree")
        index = _settled(linked)
        resolved: list[str] = []
        real_realpath = os.path.realpath
        tree, swap = str(linked / "tree"), str(linked / "swap")

        def swapped(path: str) -> str:
            if path in (tree, swap):
                resolved.append(path)
                return swap
            return real_realpath(path)

        monkeypatch.setattr(os.path, "realpath", swapped)
        assert _reach(linked / "tree", LinkFollow.ALL, index) == _GLOB
        # _judge resolves the root once, beneath resolves it, checks the scope and
        # re-resolves once: a bounded number of calls, never a loop.
        assert len(resolved) <= 6

    @pytest.mark.parametrize("source", ["walk", "link-index"])
    def test_a_file_root_and_a_missing_root_hold_no_link(self, linked: Path, source: str) -> None:
        index = _settled(linked) if source == "link-index" else index_project(linked, _PATTERNS)
        assert _reach(linked / "docs" / "readme.txt", LinkFollow.ALL, index) is None
        assert _reach(linked / "absent" / "deeper", LinkFollow.ALL, index) is None

    @pytest.mark.parametrize("source", ["walk", "link-index"])
    def test_a_root_above_the_project_judges_the_projects_links(
        self, linked: Path, tmp_path: Path, source: str
    ) -> None:
        index = _settled(linked) if source == "link-index" else index_project(linked, _PATTERNS)
        assert _reach(tmp_path, LinkFollow.ALL, index) == _GLOB

    @pytest.mark.parametrize("source", ["walk", "link-index"])
    def test_a_root_outside_the_project_is_walked(
        self, linked: Path, tmp_path: Path, source: str
    ) -> None:
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (outside / "conf").symlink_to(linked / "conf")
        quiet = tmp_path / "quiet"
        quiet.mkdir()
        index = _settled(linked) if source == "link-index" else index_project(linked, _PATTERNS)
        assert _reach(outside, LinkFollow.ALL, index) == _GLOB
        assert _reach(quiet, LinkFollow.ALL, index) is None

    def test_a_root_below_a_link_out_of_the_project_with_no_link_in_it_holds_none(
        self, linked: Path, tmp_path: Path
    ) -> None:
        quiet = tmp_path / "quiet"
        (quiet / "sub").mkdir(parents=True)
        (linked / "out").symlink_to(quiet)
        index = _settled(linked)
        assert _reach(linked / "out" / "sub", LinkFollow.ALL, index) is None


def _write_random_project(root: Path, outside: Path, rng: random.Random) -> list[Path]:
    """Directories under ``tree`` and ``docs`` holding links of every kind, protected ones among them."""
    directories = [root / "tree", root / "docs"]
    for number in range(rng.randint(4, 25)):
        parent = rng.choice(directories)
        child = parent / f"d{number}"
        child.mkdir()
        directories.append(child)
    kinds = [
        "protected-file",
        "protected-dir",
        "plain-file",
        "inner-dir",
        "outer",
        "dangling",
        "loop",
    ]
    for number in range(rng.randint(1, 14)):
        link = rng.choice(directories) / f"l{number}"
        kind = rng.choice(kinds)
        if kind == "protected-file":
            link.symlink_to(root / _GLOB)
        elif kind == "protected-dir":
            link.symlink_to(root / "conf")
        elif kind == "plain-file":
            link.symlink_to(root / "docs" / "readme.txt")
        elif kind == "inner-dir":
            link.symlink_to(rng.choice(directories))
        elif kind == "outer":
            link.symlink_to(outside)
        elif kind == "dangling":
            link.symlink_to(root / "missing")
        else:
            link.symlink_to(link)
    return directories


_Beneath = Callable[[link_reach._Links, str], list[str]]


def _whole_verify_beneath(original: _Beneath) -> _Beneath:
    """Today's ``_Links.beneath``: verify the whole project, then keep the links under the root."""

    def beneath(self: link_reach._Links, directory: str) -> list[str]:
        lexical = os.path.normpath(directory)
        real = os.path.realpath(directory)
        placed = [
            p
            for p in (self._in_project(s) for s in dict.fromkeys((lexical, real)) if s)
            if p is not None
        ]
        if not placed:
            return original(self, directory)
        scan = link_index.link_scan_for(self._root)
        assert scan is not None
        assert scan.complete, scan
        return [
            link
            for link in scan.value.links
            if any(link_reach._strictly_under(link, p) for p in placed)
        ]

    return beneath


class TestTheScopedVerdictIsTheWholeVerifyVerdict:
    """The differential: random trees, every read root, both follow modes, settled and racy."""

    @pytest.mark.parametrize("settled", [True, False], ids=["settled", "racy"])
    @pytest.mark.parametrize("seed", range(30))
    def test_random_trees(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int, settled: bool
    ) -> None:
        rng = random.Random(seed)
        root = tmp_path / "project"
        (root / "conf").mkdir(parents=True)
        (root / _GLOB).write_bytes(b"not-a-real-secret\n")
        (root / "docs").mkdir()
        (root / "docs" / "readme.txt").write_text("ordinary\n", encoding="utf-8")
        (root / "tree").mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        directories = _write_random_project(root, outside, rng)
        index = index_project(root, _PATTERNS)
        if settled:
            _with_link_index(root)
        else:
            assert link_index.link_scan_for(str(root)) is None
            link_index.wait_for_link_index(timeout=link_index.BUILD_DEADLINE_SECONDS)
        original = link_reach._Links.beneath
        for read_root in [root, *rng.sample(directories, min(6, len(directories)))]:
            for follow in (LinkFollow.FILES, LinkFollow.ALL):
                scoped = reached_through_links(str(read_root), follow, index)
                with monkeypatch.context() as patched:
                    patched.setattr(link_reach._Links, "beneath", _whole_verify_beneath(original))
                    whole = reached_through_links(str(read_root), follow, index)
                assert scoped == whole, (seed, read_root, follow)
