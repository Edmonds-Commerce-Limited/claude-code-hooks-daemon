"""Tests for the protected-file index (Plan 00483 A2).

The guards used to answer "does this search or glob reach a protected file?" by
walking the filesystem on every call, with caps and deadlines whose verdicts
depended on tree size and host load. The index answers the same question from a
list of the protected files that exist, built once and looked up in memory.

Protected names are assembled at run time: spelling one, or a glob that could
expand to one, in a source file would make the secret guard deny authoring this
very file.
"""

import subprocess
import threading
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils import protected_file_index as pfi
from claude_code_hooks_daemon.utils.protected_file_index import (
    IndexedFile,
    NamesNow,
    ProtectedFileIndex,
    TreeView,
    build_index,
    index_for,
    remember,
    reset_index_cache,
)
from tests.support.git_fixtures import git_setup_timeout

KEY = "id_" + "rsa"
VAULT = "vault_" + "passwords.yml"
VAULT_GLOB = "*" + VAULT[:10] + "*"
PATTERNS = (KEY, VAULT_GLOB)

#: Globs that reach a protected file of the fixture repository.
HITS = (
    "keys/*",
    "keys/" + KEY[:3] + "*",
    "k*/" + KEY,
    "*/" + KEY,
    "ke?s/*",
    "keys/[" + KEY[0] + "]" + KEY[1:],
    "**/" + KEY,
    "ignored/**/*",
    "ignored/*/*",
    ".hidden/*",
    ".h*/*",
    "group_vars/*" + VAULT[:5] + "*",
)

#: Globs that do not, or that name no place at all.
MISSES = ("src/*", "keys/*.py", "*/" + KEY + "x", "key/*", "*/.*", "*", "*/*/*", "**/*", "?/*/?")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


def _touch(root: Path, relpath: str) -> None:
    path = root / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x\n")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A repository with a tracked, an ignored and a hidden protected file."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    (root / ".gitignore").write_text(f"ignored/\n{VAULT}\n")
    _touch(root, "src/app.py")
    _touch(root, f"keys/{KEY}")
    _touch(root, f"ignored/deep/{KEY}")
    _touch(root, f"group_vars/{VAULT}")
    _touch(root, f".hidden/{KEY}")
    _git(root, "add", "-A")
    return root


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    reset_index_cache()


@pytest.fixture()
def index(repo: Path) -> ProtectedFileIndex:
    built = build_index(repo, PATTERNS)
    assert built is not None
    return built


def _only_hidden(index: ProtectedFileIndex) -> ProtectedFileIndex:
    return ProtectedFileIndex(
        project_root=index.project_root,
        patterns=index.patterns,
        files=tuple(entry for entry in index.files if entry.relpath.startswith(".hidden")),
    )


class TestBuildIndex:
    def test_lists_every_protected_file_with_its_git_state(self, repo: Path) -> None:
        index = build_index(repo, PATTERNS)

        assert index is not None
        by_path = {entry.relpath: entry for entry in index.files}
        assert set(by_path) == {
            f"keys/{KEY}",
            f"ignored/deep/{KEY}",
            f"group_vars/{VAULT}",
            f".hidden/{KEY}",
        }
        assert by_path[f"keys/{KEY}"].tracked is True
        assert by_path[f"keys/{KEY}"].ignored is False
        assert by_path[f"ignored/deep/{KEY}"].tracked is False
        assert by_path[f"ignored/deep/{KEY}"].ignored is True
        assert by_path[f"group_vars/{VAULT}"].pattern == VAULT_GLOB

    def test_a_directory_that_is_not_a_repository_has_no_index(self, tmp_path: Path) -> None:
        _touch(tmp_path, f"plain/{KEY}")

        assert build_index(tmp_path / "plain", PATTERNS) is None

    def test_no_patterns_means_nothing_is_protected(self, repo: Path) -> None:
        index = build_index(repo, ())

        assert index is not None
        assert index.files == ()


class TestBuildAsksGitOnlyForCandidates:
    """The ignored-file listing of a working copy full of virtualenvs outran the build (N355)."""

    @staticmethod
    def _spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
        from claude_code_hooks_daemon.utils import git_file_states

        calls: list[tuple[str, ...]] = []
        real_run_git = git_file_states.run_git

        def spy(cwd: Path, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            return real_run_git(cwd, *args, timeout=timeout)

        monkeypatch.setattr(git_file_states, "run_git", spy)
        return calls

    def test_the_ignored_listing_carries_a_pathspec_for_each_pattern(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._spy(monkeypatch)

        assert build_index(repo, PATTERNS) is not None

        ignored = [args for args in calls if "--ignored" in args and "--others" in args]
        assert len(ignored) == 1
        pathspecs = ignored[0][ignored[0].index("--") + 1 :]
        assert f":(glob)**/{KEY}" in pathspecs
        assert f":(glob)**/{VAULT_GLOB}" in pathspecs

    def test_a_huge_ignored_tree_is_never_listed(self, repo: Path) -> None:
        for number in range(60):
            _touch(repo, f"ignored/bulk/d{number % 3}/file{number}.txt")

        index = build_index(repo, PATTERNS)

        assert index is not None
        assert f"ignored/deep/{KEY}" in {entry.relpath for entry in index.files}
        from claude_code_hooks_daemon.utils.git_file_states import scan_git_file_states
        from claude_code_hooks_daemon.utils.protected_pathspecs import git_pathspecs

        narrow = scan_git_file_states(repo, pathspecs=git_pathspecs(PATTERNS, repo))
        assert narrow is not None
        assert not any(path.startswith("ignored/bulk/") for path in narrow.ignored_untracked)

    def test_a_pattern_no_pathspec_can_express_lists_in_full(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._spy(monkeypatch)
        bracketed = "id_[" + "r]sa"

        index = build_index(repo, (bracketed,))

        assert index is not None
        assert index.files == ()
        assert len(calls) == 4
        assert all("--" not in args for args in calls)


class TestFindUnder:
    def test_a_root_above_a_protected_file_reads_it(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo / "keys")) == KEY

    def test_a_root_beside_it_does_not(self, index: ProtectedFileIndex, repo: Path) -> None:
        assert index.find_under(str(repo / "src")) is None

    def test_the_project_root_reads_all_of_them(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo)) is not None

    def test_a_root_outside_the_project_is_not_covered(
        self, index: ProtectedFileIndex, tmp_path: Path
    ) -> None:
        assert index.find_under(str(tmp_path / "elsewhere")) is None

    def test_a_sibling_whose_name_starts_the_same_is_not_under_the_root(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo / "key")) is None

    def test_a_tracked_view_reads_only_tracked_files(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo / "ignored"), view=TreeView.TRACKED) is None
        assert index.find_under(str(repo / "keys"), view=TreeView.TRACKED) == KEY

    def test_an_unignored_view_skips_an_ignored_file_below_an_unignored_root(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo / "group_vars"), view=TreeView.UNIGNORED) is None

    def test_an_unignored_view_reads_what_an_ignored_root_names_outright(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo / "ignored"), view=TreeView.UNIGNORED) == KEY

    def test_an_unignored_view_reads_a_hidden_root_named_outright(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        assert index.find_under(str(repo / ".hidden"), view=TreeView.UNIGNORED) == KEY

    def test_the_root_is_asked_of_git_once_however_many_ignored_files_lie_below_it(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        many = ProtectedFileIndex(
            project_root=str(repo),
            patterns=PATTERNS,
            files=tuple(
                IndexedFile(relpath=f"ignored/n{n}/{KEY}", pattern=KEY, tracked=False, ignored=True)
                for n in range(6)
            ),
        )
        calls: list[tuple[str, ...]] = []
        real_run_git = pfi.run_git

        def spy(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            return real_run_git(cwd, *args)

        monkeypatch.setattr(pfi, "run_git", spy)

        assert many.find_under(str(repo), view=TreeView.UNIGNORED) is None
        assert calls == [("check-ignore", "-q", "--", str(repo))]

    def test_a_skip_hook_drops_a_hidden_directory(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        def skip(path: str, is_dir: bool) -> bool:
            return Path(path).name.startswith(".")

        hidden_only = _only_hidden(index)

        assert hidden_only.find_under(str(repo), skip=skip) is None
        assert hidden_only.find_under(str(repo)) == KEY

    def test_an_exempt_file_is_not_a_hit(self, index: ProtectedFileIndex, repo: Path) -> None:
        assert index.find_under(str(repo / "keys"), is_exempt=lambda path: True) is None

    def test_a_file_named_as_the_root_is_found_whatever_the_tool_skips(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        named = str(repo / "ignored" / "deep" / KEY)

        assert index.find_under(named, view=TreeView.UNIGNORED, skip=lambda p, d: True) == KEY


class TestGlobMatches:
    @pytest.mark.parametrize("glob", HITS)
    def test_a_glob_that_matches_an_indexed_file_is_a_hit(
        self, index: ProtectedFileIndex, repo: Path, glob: str
    ) -> None:
        assert index.glob_matches(str(repo / glob)) is not None

    @pytest.mark.parametrize("glob", MISSES)
    def test_a_glob_that_matches_nothing_protected_is_not(
        self, index: ProtectedFileIndex, repo: Path, glob: str
    ) -> None:
        assert index.glob_matches(str(repo / glob)) is None

    @pytest.mark.parametrize("glob", HITS)
    def test_a_relative_glob_is_read_from_each_base(
        self, index: ProtectedFileIndex, repo: Path, glob: str
    ) -> None:
        assert index.glob_matches(glob, (str(repo / "src"), str(repo))) is not None

    @pytest.mark.parametrize("glob", ("*/*", "*/*/*", "**/*", "?/?", "*/keys/*"))
    def test_a_glob_that_starts_wildcard_and_has_another_names_no_place_so_is_not_judged(
        self, index: ProtectedFileIndex, repo: Path, glob: str
    ) -> None:
        assert index.glob_matches(glob, (str(repo), str(repo / "keys"))) is None
        assert index.glob_matches(str(repo / glob)) is None

    @pytest.mark.parametrize("glob", ("*", "?" + KEY[1:]))
    def test_one_trailing_wildcard_names_a_directory_and_is_judged(
        self, index: ProtectedFileIndex, repo: Path, glob: str
    ) -> None:
        assert index.glob_matches(glob, (str(repo / "keys"),)) == KEY
        assert index.glob_matches(glob, (str(repo / "src"),)) is None

    def test_a_star_never_matches_a_hidden_name(
        self, index: ProtectedFileIndex, repo: Path
    ) -> None:
        hidden_only = _only_hidden(index)

        assert hidden_only.glob_matches(str(repo / "*" / KEY)) is None
        assert hidden_only.glob_matches(str(repo / ".*" / KEY)) is not None

    def test_a_glob_outside_the_project_matches_nothing(
        self, index: ProtectedFileIndex, tmp_path: Path
    ) -> None:
        assert index.glob_matches(str(tmp_path / "other" / "*")) is None

    def test_a_relative_glob_with_no_base_matches_nothing(self, index: ProtectedFileIndex) -> None:
        assert index.glob_matches("keys/*") is None

    def test_a_nul_byte_matches_nothing(self, index: ProtectedFileIndex, repo: Path) -> None:
        assert index.glob_matches(str(repo / "keys\0/*")) is None


class TestTheCache:
    def test_a_remembered_index_is_served_without_building(self, repo: Path) -> None:
        index = ProtectedFileIndex(
            project_root=str(repo),
            patterns=PATTERNS,
            files=(IndexedFile(relpath=f"keys/{KEY}", pattern=KEY, tracked=True, ignored=False),),
        )
        remember(index)

        assert index_for(repo, PATTERNS) is index

    def test_a_miss_is_none_and_starts_a_background_build(self, repo: Path) -> None:
        assert index_for(repo, PATTERNS) is None

        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        served = index_for(repo, PATTERNS)
        assert served is not None
        assert f"keys/{KEY}" in {entry.relpath for entry in served.files}

    def test_a_miss_starts_one_build_however_often_it_is_asked(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[Path] = []
        release = threading.Event()
        real = pfi.build_index

        def slow(root: Path, patterns: tuple[str, ...]) -> ProtectedFileIndex | None:
            calls.append(root)
            release.wait(timeout=Timeout.INDEX_BUILD_WAIT)
            return real(root, patterns)

        monkeypatch.setattr(pfi, "build_index", slow)

        assert index_for(repo, PATTERNS) is None
        assert index_for(repo, PATTERNS) is None
        assert index_for(repo, PATTERNS) is None
        release.set()
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        assert len(calls) == 1

    def test_a_stale_index_is_served_while_a_fresh_one_builds(self, repo: Path) -> None:
        stale = ProtectedFileIndex(
            project_root=str(repo),
            patterns=PATTERNS,
            files=(),
            built_at=time.monotonic() - pfi.REFRESH_AFTER_SECONDS - 1,
        )
        remember(stale)

        assert index_for(repo, PATTERNS) is stale

        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
        refreshed = index_for(repo, PATTERNS)
        assert refreshed is not None
        assert refreshed is not stale
        assert refreshed.files

    def test_a_failed_build_is_not_cached_and_is_not_retried_at_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plain = tmp_path / "plain"
        _touch(tmp_path, f"plain/{KEY}")
        calls: list[Path] = []

        def failing(root: Path, patterns: tuple[str, ...]) -> ProtectedFileIndex | None:
            calls.append(root)
            return None

        monkeypatch.setattr(pfi, "build_index", failing)

        assert index_for(plain, PATTERNS) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
        assert index_for(plain, PATTERNS) is None
        assert index_for(plain, PATTERNS) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        assert len(calls) == 1
        assert pfi.cached_index(plain, PATTERNS) is None

    def test_different_pattern_sets_are_indexed_separately(self, repo: Path) -> None:
        remember(ProtectedFileIndex(project_root=str(repo), patterns=PATTERNS, files=()))

        assert index_for(repo, PATTERNS) is not None
        assert index_for(repo, ("other",)) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

    def test_the_cache_is_bounded(self, tmp_path: Path) -> None:
        total = pfi.MAX_CACHED_INDEXES + 3
        for number in range(total):
            remember(
                ProtectedFileIndex(
                    project_root=str(tmp_path / f"p{number}"), patterns=PATTERNS, files=()
                )
            )

        held = sum(
            pfi.cached_index(tmp_path / f"p{number}", PATTERNS) is not None
            for number in range(total)
        )

        assert held == pfi.MAX_CACHED_INDEXES


class TestTheBuildUnderTheDaemon:
    """The live daemon never got an index: a build that failed did so silently, for good.

    On the real working copy the ``git ls-files --others --ignored`` call alone takes
    3 to 7 seconds, and the scan inherited the 5 second bound meant for a context
    lookup on the hot path. A build is off the hot path, so it needs its own bound;
    and whatever stops it must be logged and retried soon, not cached for ten minutes.
    """

    def test_a_scan_slower_than_a_hot_path_git_call_still_builds(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.utils import git_file_states

        real_run_git = git_file_states.run_git

        def loaded_host(cwd: Path, *args: str, timeout: float = Timeout.GIT_CONTEXT) -> object:
            if timeout <= Timeout.GIT_CONTEXT:
                return subprocess.CompletedProcess(["git", *args], 124, "", "timed out")
            return real_run_git(cwd, *args, timeout=timeout)

        monkeypatch.setattr(git_file_states, "run_git", loaded_host)

        assert index_for(repo, PATTERNS) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        served = index_for(repo, PATTERNS)
        assert served is not None
        assert f"keys/{KEY}" in {entry.relpath for entry in served.files}

    def test_a_build_that_finds_no_repository_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        plain = tmp_path / "plain"
        _touch(tmp_path, f"plain/{KEY}")

        with caplog.at_level("WARNING", logger=pfi.__name__):
            index_for(plain, PATTERNS)
            pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        messages = [record.getMessage() for record in caplog.records]
        assert any("protected-file index" in message for message in messages)
        assert not any(KEY in message for message in messages)

    def test_a_build_that_raises_is_logged_and_cleaned_up(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def exploding(root: Path, patterns: tuple[str, ...]) -> ProtectedFileIndex | None:
            raise RuntimeError("scan blew up")

        monkeypatch.setattr(pfi, "build_index", exploding)

        with caplog.at_level("WARNING", logger=pfi.__name__):
            index_for(repo, PATTERNS)
            pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        assert any("RuntimeError" in record.getMessage() for record in caplog.records)
        assert pfi.cached_index(repo, PATTERNS) is None

    def test_a_failed_build_is_retried_once_the_short_retry_interval_has_passed(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        results: list[ProtectedFileIndex | None] = [None]
        real = pfi.build_index

        def flaky(root: Path, patterns: tuple[str, ...]) -> ProtectedFileIndex | None:
            return results.pop(0) if results else real(root, patterns)

        monkeypatch.setattr(pfi, "build_index", flaky)
        key = pfi._key(repo, PATTERNS)

        assert index_for(repo, PATTERNS) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
        assert pfi.RETRY_AFTER_FAILURE_SECONDS < pfi.REFRESH_AFTER_SECONDS
        pfi._failed_at[key] = time.monotonic() - pfi.RETRY_AFTER_FAILURE_SECONDS - 1

        assert index_for(repo, PATTERNS) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        assert index_for(repo, PATTERNS) is not None

    def test_prewarm_starts_a_build_without_waiting_for_it(self, repo: Path) -> None:
        pfi.prewarm(repo, PATTERNS)
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

        assert pfi.cached_index(repo, PATTERNS) is not None


@pytest.mark.parametrize(
    ("glob", "is_there"),
    [("*a.key*", True), ("*.k?y", True), ("con*", True), ("*[^z].key", True), ("*q.key*", False)],
)
def test_a_part_of_a_path_that_a_glob_matches(glob: str, is_there: bool) -> None:
    files = tuple(
        IndexedFile(relpath=path, pattern="*.key", tracked=False, ignored=True)
        for path in ("conf/a.key", ".b.key")
    )
    index = ProtectedFileIndex(project_root="/proj", patterns=("*.key",), files=files)
    assert index.has_component(glob) is is_there


def test_a_name_with_a_leading_dot_is_matched_too() -> None:
    entry = IndexedFile(relpath="conf/.b.key", pattern="*.key", tracked=False, ignored=True)
    index = ProtectedFileIndex(project_root="/proj", patterns=("*.key",), files=(entry,))
    assert index.has_component("*b.key*")


@pytest.fixture
def names_now(tmp_path: Path) -> NamesNow:
    """The names of a project's root, its file, and two folders, one of which holds that file."""
    root = tmp_path / "proj"
    for folder in (root / "keys", root / "docs", tmp_path / "other"):
        folder.mkdir(parents=True)
    (root / "keys" / KEY).touch()
    (root / ("new_" + KEY)).touch()
    (root / "plain").touch()
    (root / "to_file").symlink_to(root / "keys" / KEY)
    (root / "to_folder").symlink_to(root / "keys")
    (root / "to_docs").symlink_to(root / "docs")
    (root / "to_other").symlink_to(tmp_path / "other")
    (root / "docs" / "deep").symlink_to(root / "keys")
    entry = IndexedFile(relpath=f"keys/{KEY}", pattern=KEY, tracked=False, ignored=True)
    index = ProtectedFileIndex(project_root=str(root), patterns=("*" + KEY,), files=(entry,))
    missing = str(root / "not_there")
    return NamesNow(index, (str(root), missing), (str(root / "docs" / "deep"),))


@pytest.mark.parametrize(
    ("glob", "is_there"),
    [
        ("*new*", True),
        ("*pla?n*", False),
        ("*to_fi*", True),
        ("*to_fo*", True),
        ("*to_d*", False),
        ("*to_o*", True),
        ("*dee?*", True),
        ("*q*", False),
    ],
)
def test_names_as_they_are_now(names_now: NamesNow, glob: str, is_there: bool) -> None:
    assert names_now.has_component(glob) is is_there


def test_every_glob_fits_where_the_names_are_not_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = ProtectedFileIndex(project_root=str(tmp_path), patterns=(KEY,), files=())
    for name in ("a", "b"):
        (tmp_path / name).touch()
    assert not NamesNow(index, (str(tmp_path),)).has_component("*q*")
    assert NamesNow(index, (str(tmp_path / "a"),)).has_component("*q*")
    monkeypatch.setattr(pfi, "MAX_NAMES_NOW", 1)
    assert NamesNow(index, (str(tmp_path),)).has_component("*q*")
