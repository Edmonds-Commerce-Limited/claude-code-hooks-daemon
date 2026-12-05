"""Size caps on the caches keyed by an open-ended value (Plan 00648 Task 2.2a).

A real session meets more distinct glob patterns, snapshot directories and
repository paths than a replay does, so each cache stops growing at a named
cap and still answers correctly for a key it has evicted.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from claude_code_hooks_daemon.daemon import validation
from claude_code_hooks_daemon.daemon.validation import (
    _clear_repo_detection_cache,
    is_hooks_daemon_repo,
)
from claude_code_hooks_daemon.utils import path_exclusion, shell_snapshot
from claude_code_hooks_daemon.utils.path_exclusion import path_matches_globs
from claude_code_hooks_daemon.utils.shell_snapshot import (
    default_glob_semantics,
    reset_snapshot_cache,
)

_SNAPSHOT_OFF = (
    "shopt -u dotglob\nshopt -u globstar\nshopt -u nocaseglob\nshopt -s globasciiranges\n"
)


class TestTokenCache:
    def test_stops_growing_at_the_cap(self) -> None:
        path_exclusion._TOKEN_CACHE.clear()
        cap = path_exclusion.TOKEN_CACHE_MAX_ENTRIES

        for index in range(cap + 50):
            path_matches_globs(f"dir/file{index}.txt", [f"pattern-{index}/*.py"])

        assert len(path_exclusion._TOKEN_CACHE) == cap

    def test_evicted_pattern_still_matches_correctly(self) -> None:
        path_exclusion._TOKEN_CACHE.clear()
        cap = path_exclusion.TOKEN_CACHE_MAX_ENTRIES
        assert path_matches_globs("a/first/x.py", ["first/*.py"]) is True

        for index in range(cap + 5):
            path_matches_globs("a/b.txt", [f"other-{index}/*.py"])

        assert "first/*.py" not in path_exclusion._TOKEN_CACHE
        assert path_matches_globs("a/first/x.py", ["first/*.py"]) is True
        assert path_matches_globs("a/second/x.py", ["first/*.py"]) is False


class TestShellSnapshotCache:
    @pytest.fixture(autouse=True)
    def _clean(self) -> None:
        reset_snapshot_cache()

    @staticmethod
    def _config(root: Path, name: str, body: str) -> Path:
        config = root / name
        (config / "shell-snapshots").mkdir(parents=True)
        (config / "shell-snapshots" / "snapshot-bash-1.sh").write_text(body)
        return config

    def test_stops_growing_at_the_cap(self, tmp_path: Path) -> None:
        cap = shell_snapshot.SNAPSHOT_CACHE_MAX_ENTRIES

        for index in range(cap + 10):
            config = self._config(tmp_path, f"c{index}", _SNAPSHOT_OFF)
            default_glob_semantics("ls **", config_dir=config)

        assert len(shell_snapshot._cache) == cap

    def test_evicted_directory_is_recomputed_correctly(self, tmp_path: Path) -> None:
        cap = shell_snapshot.SNAPSHOT_CACHE_MAX_ENTRIES
        first = self._config(tmp_path, "first", _SNAPSHOT_OFF)
        on = self._config(tmp_path, "on", "shopt -s globstar\n" + _SNAPSHOT_OFF)
        assert default_glob_semantics("ls **", config_dir=first) is True
        assert default_glob_semantics("ls **", config_dir=on) is False

        for index in range(cap + 5):
            other = self._config(tmp_path, f"c{index}", _SNAPSHOT_OFF)
            default_glob_semantics("ls **", config_dir=other)

        assert str(first / "shell-snapshots") not in shell_snapshot._cache
        assert default_glob_semantics("ls **", config_dir=first) is True
        assert default_glob_semantics("ls **", config_dir=on) is False


class TestRepoDetectionCache:
    @pytest.fixture(autouse=True)
    def _clean(self) -> None:
        _clear_repo_detection_cache()

    def test_stops_growing_at_the_cap_and_recomputes_after_eviction(self, tmp_path: Path) -> None:
        cap = validation.REPO_DETECTION_CACHE_MAX_ENTRIES
        with patch("subprocess.run") as run:
            run.return_value = MagicMock(
                returncode=0,
                stdout="https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon.git\n",
            )
            assert is_hooks_daemon_repo(tmp_path / "first") is True
            for index in range(cap + 5):
                is_hooks_daemon_repo(tmp_path / f"d{index}")
            assert len(validation._REPO_DETECTION_CACHE) == cap
            assert tmp_path / "first" not in validation._REPO_DETECTION_CACHE

            run.return_value = MagicMock(returncode=1, stdout="")
            assert is_hooks_daemon_repo(tmp_path / "first") is False
