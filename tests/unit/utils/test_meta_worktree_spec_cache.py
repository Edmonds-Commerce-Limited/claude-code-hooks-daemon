"""``load_meta_worktree_spec`` parses the project config once per file version (Plan 00652)."""

from __future__ import annotations

import errno
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from claude_code_hooks_daemon.config import yaml_loading
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.utils import git_repo
from claude_code_hooks_daemon.utils.git_repo import (
    MetaWorktreeSpec,
    load_meta_worktree_spec,
    reset_meta_worktree_spec_cache,
)


@pytest.fixture(autouse=True)
def fresh_cache() -> Iterator[None]:
    """Every test starts and ends with an empty cache."""
    reset_meta_worktree_spec_cache()
    yield
    reset_meta_worktree_spec_cache()


class Clock:
    """The cache's injected clock; ``settled`` puts every file far outside the racy window."""

    def __init__(self) -> None:
        self.now_ns = 0
        self.settled()

    def settled(self) -> None:
        """A time long after any file here was written."""
        self.now_ns = time.time_ns() + 86_400 * 1_000_000_000

    def at(self, now_ns: int) -> None:
        """Pin the clock to ``now_ns``."""
        self.now_ns = now_ns


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Replace the module's clock so racy-window behaviour is deterministic."""
    fake = Clock()
    monkeypatch.setattr(git_repo, "_now_ns", lambda: fake.now_ns)
    return fake


@pytest.fixture
def parse_count(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """A one-element list counting parses through the project's YAML helper."""
    calls = [0]
    real = yaml_loading.safe_load_yaml

    def counting(stream: str) -> object:
        calls[0] += 1
        return real(stream)

    monkeypatch.setattr(yaml_loading, "safe_load_yaml", counting)
    return calls


def write_config(main: Path, body: str) -> Path:
    """Write ``body`` as the project config under ``main`` and return its path."""
    path = main / ".claude" / "hooks-daemon.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


HYBRID = "version: '2.0'\nplan_workflow:\n  storage: hybrid\n"


def branch_config(name: str) -> str:
    """A hybrid config naming ``name`` as the meta branch."""
    return f"plan_workflow:\n  storage: hybrid\n  meta_branch: {name}\n"


class TestCaching:
    """An unchanged file is parsed once."""

    def test_second_call_does_not_reparse(self, tmp_path: Path, parse_count: list[int]) -> None:
        write_config(tmp_path, HYBRID)
        first = load_meta_worktree_spec(tmp_path)
        second = load_meta_worktree_spec(tmp_path)
        assert first == second
        assert parse_count[0] == 1

    def test_tree_storage_result_is_cached_too(
        self, tmp_path: Path, parse_count: list[int]
    ) -> None:
        write_config(tmp_path, "version: '2.0'\nplan_workflow:\n  storage: tree\n")
        assert load_meta_worktree_spec(tmp_path) is None
        assert load_meta_worktree_spec(tmp_path) is None
        assert parse_count[0] == 1

    def test_invalid_block_still_raises_every_call(self, tmp_path: Path) -> None:
        write_config(tmp_path, "plan_workflow:\n  storage: nonsense\n")
        with pytest.raises(ValueError):
            load_meta_worktree_spec(tmp_path)
        with pytest.raises(ValueError):
            load_meta_worktree_spec(tmp_path)

    def test_returned_spec_is_immutable(self, tmp_path: Path) -> None:
        write_config(tmp_path, HYBRID)
        spec = load_meta_worktree_spec(tmp_path)
        assert spec is not None
        # Only a frozen dataclass is hashable, so a caller cannot mutate the shared spec.
        assert isinstance(hash(spec), int)
        assert load_meta_worktree_spec(tmp_path) == MetaWorktreeSpec(
            branch="plans", worktree=tmp_path / "untracked/plan-meta"
        )


class TestParserChoice:
    """The parse uses the libyaml-backed helper, not the pure-Python ``yaml.safe_load``."""

    def test_parse_goes_through_the_yaml_loading_helper(
        self, tmp_path: Path, parse_count: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def forbidden(stream: str) -> object:
            raise AssertionError("yaml.safe_load is the slow pure-Python parser")

        monkeypatch.setattr(yaml, "safe_load", forbidden)
        write_config(tmp_path, HYBRID)
        assert load_meta_worktree_spec(tmp_path) is not None
        assert parse_count[0] == 1

    def test_broken_yaml_is_still_a_value_error(self, tmp_path: Path) -> None:
        write_config(tmp_path, "plan_workflow: [unclosed\n")
        with pytest.raises(ValueError, match="Invalid YAML"):
            load_meta_worktree_spec(tmp_path)


class TestRacyWindow:
    """A file changed within the window of the stat is never reused (git's racy-clean rule)."""

    def test_a_file_stamped_now_is_reparsed_every_call(
        self, tmp_path: Path, clock: Clock, parse_count: list[int]
    ) -> None:
        path = write_config(tmp_path, HYBRID)
        clock.at(path.stat().st_mtime_ns)
        load_meta_worktree_spec(tmp_path)
        load_meta_worktree_spec(tmp_path)
        assert parse_count[0] == 2
        assert git_repo.meta_worktree_spec_cache_size() == 0

    def test_a_file_just_inside_the_window_is_reparsed(
        self, tmp_path: Path, clock: Clock, parse_count: list[int]
    ) -> None:
        stat = write_config(tmp_path, HYBRID).stat()
        newest = max(stat.st_mtime_ns, stat.st_ctime_ns)
        clock.at(newest + git_repo.META_SPEC_RACY_WINDOW_NS - 1)
        load_meta_worktree_spec(tmp_path)
        load_meta_worktree_spec(tmp_path)
        assert parse_count[0] == 2

    def test_a_file_older_than_the_window_is_cached(
        self, tmp_path: Path, clock: Clock, parse_count: list[int]
    ) -> None:
        stat = write_config(tmp_path, HYBRID).stat()
        newest = max(stat.st_mtime_ns, stat.st_ctime_ns)
        clock.at(newest + git_repo.META_SPEC_RACY_WINDOW_NS + 1)
        load_meta_worktree_spec(tmp_path)
        load_meta_worktree_spec(tmp_path)
        assert parse_count[0] == 1


class TestInvalidation:
    """Any change to the file is seen on the next call."""

    def test_edit_with_new_mtime_and_size_is_seen(self, tmp_path: Path) -> None:
        path = write_config(tmp_path, HYBRID)
        assert load_meta_worktree_spec(tmp_path) is not None
        path.write_text("version: '2.0'\nplan_workflow:\n  storage: tree\n  # longer\n")
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        assert load_meta_worktree_spec(tmp_path) is None

    def test_replaced_file_with_new_inode_is_seen(self, tmp_path: Path) -> None:
        path = write_config(tmp_path, branch_config("aaaa"))
        before = path.stat()
        assert load_meta_worktree_spec(tmp_path) is not None
        replacement = path.with_name("replacement.yaml")
        replacement.write_text(branch_config("bbbb"))
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(path)
        spec = load_meta_worktree_spec(tmp_path)
        assert spec is not None and spec.branch == "bbbb"

    def test_deleted_config_gives_none_like_the_uncached_path(self, tmp_path: Path) -> None:
        path = write_config(tmp_path, HYBRID)
        assert load_meta_worktree_spec(tmp_path) is not None
        path.unlink()
        assert load_meta_worktree_spec(tmp_path) is None

    def test_a_directory_at_the_config_path_is_no_config(self, tmp_path: Path) -> None:
        (tmp_path / ".claude" / "hooks-daemon.yaml").mkdir(parents=True)
        assert load_meta_worktree_spec(tmp_path) is None

    def test_config_appearing_later_is_seen(self, tmp_path: Path) -> None:
        assert load_meta_worktree_spec(tmp_path) is None
        write_config(tmp_path, HYBRID)
        assert load_meta_worktree_spec(tmp_path) is not None


class TestStatFailures:
    """Only a path that is absent means "no config"; any other stat failure fails closed."""

    @staticmethod
    def _fail_stat(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
        real = Path.stat
        # The real resolver stats the path itself (and already re-raises EACCES), which
        # would hide the cache's own stat, so it is replaced by a pure path join.
        monkeypatch.setattr(
            Config,
            "project_config_path",
            staticmethod(lambda root: Path(root) / ".claude" / "hooks-daemon.yaml"),
        )

        def failing(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if self.name == "hooks-daemon.yaml":
                raise error
            return real(self, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "stat", failing)

    def test_permission_error_propagates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_config(tmp_path, HYBRID)
        self._fail_stat(monkeypatch, PermissionError(errno.EACCES, "denied"))
        with pytest.raises(PermissionError):
            load_meta_worktree_spec(tmp_path)

    def test_io_error_propagates(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_config(tmp_path, HYBRID)
        self._fail_stat(monkeypatch, OSError(errno.EIO, "io"))
        with pytest.raises(OSError, match="io"):
            load_meta_worktree_spec(tmp_path)

    @pytest.mark.parametrize(
        "error",
        [
            FileNotFoundError(errno.ENOENT, "gone"),
            NotADirectoryError(errno.ENOTDIR, "not a dir"),
            OSError(errno.EBADF, "bad fd"),
            OSError(errno.ELOOP, "loop"),
        ],
    )
    def test_absent_errors_mean_no_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError
    ) -> None:
        write_config(tmp_path, HYBRID)
        self._fail_stat(monkeypatch, error)
        assert load_meta_worktree_spec(tmp_path) is None


class TestCoarseFilesystem:
    """On a filesystem with 1 s timestamps and no usable ctime only the racy window saves us."""

    @staticmethod
    def _coarse(monkeypatch: pytest.MonkeyPatch) -> None:
        real = git_repo._stat_config

        def coarse(path: Path) -> SimpleNamespace:
            stat = real(path)
            tick = stat.st_mtime_ns // 1_000_000_000 * 1_000_000_000
            return SimpleNamespace(
                st_mode=stat.st_mode,
                st_size=stat.st_size,
                st_ino=stat.st_ino,
                st_mtime_ns=tick,
                st_ctime_ns=tick,
            )

        monkeypatch.setattr(git_repo, "_stat_config", coarse)

    def _edit_in_the_same_tick(
        self, tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
    ) -> str:
        """Cache branch ``aaaa``, edit it to ``bbbb`` inside the tick, return the branch read."""
        self._coarse(monkeypatch)
        path = write_config(tmp_path, branch_config("aaaa"))
        tick = path.stat().st_mtime_ns // 1_000_000_000 * 1_000_000_000
        clock.at(tick + 500_000_000)
        first = load_meta_worktree_spec(tmp_path)
        assert first is not None and first.branch == "aaaa"
        path.write_text(branch_config("bbbb"))
        assert path.stat().st_mtime_ns // 1_000_000_000 == tick // 1_000_000_000
        second = load_meta_worktree_spec(tmp_path)
        assert second is not None
        return second.branch

    def test_same_size_edit_in_the_same_tick_is_seen_with_the_window(
        self, tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert self._edit_in_the_same_tick(tmp_path, clock, monkeypatch) == "bbbb"

    def test_the_same_edit_is_served_stale_without_the_window(
        self, tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(git_repo, "META_SPEC_RACY_WINDOW_NS", 0)
        assert self._edit_in_the_same_tick(tmp_path, clock, monkeypatch) == "aaaa"

    def test_a_racy_parse_leaves_no_stale_entry_behind(
        self, tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert self._edit_in_the_same_tick(tmp_path, clock, monkeypatch) == "bbbb"
        clock.settled()
        spec = load_meta_worktree_spec(tmp_path)
        assert spec is not None and spec.branch == "bbbb"


class TestKeying:
    """Entries are per path and the cache is bounded and thread-safe."""

    def test_different_main_checkouts_do_not_share_an_entry(self, tmp_path: Path) -> None:
        one = tmp_path / "one"
        two = tmp_path / "two"
        write_config(one, branch_config("aaaa"))
        write_config(two, branch_config("bbbb"))
        first = load_meta_worktree_spec(one)
        second = load_meta_worktree_spec(two)
        assert first is not None and first.branch == "aaaa"
        assert second is not None and second.branch == "bbbb"
        assert first.worktree.is_relative_to(one)

    def test_cache_is_bounded(self, tmp_path: Path) -> None:
        limit = git_repo.META_SPEC_CACHE_LIMIT
        for index in range(limit + 5):
            main = tmp_path / f"p{index}"
            write_config(main, HYBRID)
            load_meta_worktree_spec(main)
        assert git_repo.meta_worktree_spec_cache_size() <= limit

    def test_concurrent_first_calls_parse_once(
        self, tmp_path: Path, parse_count: list[int]
    ) -> None:
        write_config(tmp_path, HYBRID)
        results: list[MetaWorktreeSpec | None] = []

        def worker() -> None:
            results.append(load_meta_worktree_spec(tmp_path))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(results) == 8 and len(set(results)) == 1
        assert parse_count[0] == 1
