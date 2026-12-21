"""The widened list of regenerable entries in a self-install worktree (GitHub #1006, N3).

The coordinator's N3 ruling adds, on evidence from three stuck release worktrees, named
entries only: lint and test caches anywhere in the worktree (``__pycache__`` holding only
compiled files, ``.claude/`` included, and nothing else under ``.claude/``), the
package's ``egg-info``, an EMPTY ``.claude/hooks-daemon/``, a list of caches and logs
directly under ``untracked/``, downloaded ``shellcheck-*`` tools, a release body only
once its release is published, and ``relay-repair/`` holding only its own state, log and
lock files while no process holds either lock.

Still kept: ``cache-sidecar``, ``spend-ledger``, ``agent-reports``, anything holding a
git repository, a symlink, client projects, and ``scratch/``.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_daemon_runtime
from claude_code_hooks_daemon.core.branch_cleanup import removal_blockers
from tests.unit.core.test_removal_gate_keeps_all_but_expired_scratch import (
    _git_identity,
    _nested_repository,
    _worktree,
)

__all__ = ["_git_identity"]

#: The daemon repository's own ignores for these entries.
_IGNORES = "untracked/\n__pycache__/\n*.egg-info/\n.pytest_cache/\n.mypy_cache/\n.ruff_cache/\n"
_TRACKED = {
    ".gitignore": _IGNORES,
    ".claude/.gitignore": "/hooks-daemon/\n",
    "bin/hooks-daemon": "#!/bin/sh\n",
    "src/claude_code_hooks_daemon/__init__.py": "\n",
    "tests/test_x.py": "\n",
    "scripts/tool.py": "\n",
    ".claude/project-handlers/stop/handler.py": "\n",
    ".claude/settings.json": "{}\n",
}
_REPAIR_KEY = "5d3a1635f7ae144b"


def _self_install_worktree(tmp_path: Path) -> Path:
    return _worktree(tmp_path, tracked=_TRACKED)


def _put(worktree: Path, relative: str) -> Path:
    """Create ``relative``: a directory with one file when it ends in ``/``."""
    target = worktree / relative.rstrip("/")
    if relative.endswith("/"):
        target.mkdir(parents=True)
        (target / "content.txt").write_text("runtime\n", encoding="utf-8")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("runtime\n", encoding="utf-8")
    return target


def _pycache(worktree: Path, relative: str, *names: str) -> Path:
    cache = worktree / relative
    cache.mkdir(parents=True)
    for name in names or ("mod.cpython-313.pyc",):
        (cache / name).write_bytes(b"\x00compiled")
    return cache


def _relay_repair(worktree: Path, *extra: str) -> Path:
    repair = worktree / "untracked" / "relay-repair"
    repair.mkdir(parents=True)
    for name in (f"{_REPAIR_KEY}.log", f"{_REPAIR_KEY}.state", "repair.lock", "state.lock"):
        (repair / name).write_text("x\n", encoding="utf-8")
    for name in extra:
        (repair / name).write_text("x\n", encoding="utf-8")
    return repair


def _shim(worktree: Path, target: str) -> None:
    """``.claude/hooks-daemon/bin/hooks-daemon`` as a link to ``target``."""
    link = worktree / ".claude" / "hooks-daemon" / "bin" / "hooks-daemon"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)


def _fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str) -> None:
    """A ``gh`` on PATH that prints ``output`` for any release view."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    script = bin_dir / "gh"
    script.write_text(f"#!/bin/sh\nprintf '{output}'\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


class TestTheReleaseCheck:
    def test_a_published_release_counts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_gh(tmp_path, monkeypatch, "v3.80.11\\nfalse\\n")
        assert worktree_daemon_runtime._release_published(tmp_path, "v3.80.11")

    def test_a_draft_does_not_count(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _fake_gh(tmp_path, monkeypatch, "v3.80.11\\ntrue\\n")
        assert not worktree_daemon_runtime._release_published(tmp_path, "v3.80.11")

    def test_no_gh_does_not_count(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
        assert not worktree_daemon_runtime._release_published(tmp_path, "v3.80.11")


_NAMED = [
    ".mypy_cache/",
    ".pytest_cache/",
    ".ruff_cache/",
    "src/claude_code_hooks_daemon.egg-info/",
    "untracked/lsp-venv/",
    "untracked/relay-build/",
    "untracked/qa/",
    "untracked/logs/",
    "untracked/branch-inventory/",
    "untracked/sweep-cache/",
    "untracked/truth-changes/",
    "untracked/tools/shellcheck-0.11/",
    "untracked/.venv-bootstrap-workspace_x-fb80-py313-ee75a947.log",
    "untracked/.venv-bootstrap-workspace_x-fb80-py313-ee75a947.result",
    "untracked/events-aa05b13129ba.location",
    "untracked/cleanup_status.json",
    "untracked/.protected-paths.snapshot",
    "untracked/stop-events.jsonl",
    "untracked/contract_staleness_cache.json",
    "untracked/gitignore_safety_cache.json",
    "untracked/version_check_cache.json",
    "untracked/reference-repos.json",
    "untracked/forge-settings.json",
    "untracked/secret_file_absence_told.sha256",
]


class TestTheWidenedNamesAreRegenerable:
    @pytest.mark.parametrize("relative", _NAMED)
    def test_a_named_entry_alone_does_not_keep_the_worktree(
        self, tmp_path: Path, relative: str
    ) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, relative)
        assert removal_blockers(worktree) == ()

    @pytest.mark.parametrize(
        "relative",
        [
            "src/claude_code_hooks_daemon/__pycache__",
            "tests/__pycache__",
            "scripts/__pycache__",
            ".claude/project-handlers/stop/__pycache__",
        ],
    )
    def test_a_compiled_cache_does_not_keep_it(self, tmp_path: Path, relative: str) -> None:
        worktree = _self_install_worktree(tmp_path)
        _pycache(worktree, relative)
        assert removal_blockers(worktree) == ()

    def test_an_empty_hooks_daemon_dir_does_not_keep_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        (worktree / ".claude" / "hooks-daemon").mkdir()
        assert removal_blockers(worktree) == ()

    def test_the_shim_link_to_the_worktrees_own_wrapper_does_not_keep_it(
        self, tmp_path: Path
    ) -> None:
        worktree = _self_install_worktree(tmp_path)
        _shim(worktree, "../../../bin/hooks-daemon")
        assert removal_blockers(worktree) == ()
        assert (worktree / "bin" / "hooks-daemon").read_text(encoding="utf-8") == "#!/bin/sh\n"

    def test_relay_repair_with_only_its_own_files_does_not_keep_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _relay_repair(worktree)
        assert removal_blockers(worktree) == ()

    def test_a_published_release_body_does_not_keep_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[str] = []

        def published(_worktree: Path, tag: str) -> bool:
            asked.append(tag)
            return True

        monkeypatch.setattr(worktree_daemon_runtime, "_release_published", published)
        worktree = _self_install_worktree(tmp_path)
        body = worktree / "untracked" / "release-artifacts" / "github-release-body.md"
        body.parent.mkdir(parents=True)
        body.write_text("# Release v3.80.11 - A Title\n\nBody\n", encoding="utf-8")
        assert removal_blockers(worktree) == ()
        assert asked == ["v3.80.11"]


class TestWhatTheWideningStillKeeps:
    @pytest.mark.parametrize(
        "relative",
        [
            "untracked/cache-sidecar/",
            "untracked/spend-ledger/",
            "untracked/agent-reports/",
            "untracked/tools/other-tool/",
            ".claude/notes.txt",
            ".claude/project-handlers/stop/local.yaml",
            "src/notes.txt",
        ],
    )
    def test_an_unnamed_entry_keeps_it(self, tmp_path: Path, relative: str) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, relative)
        assert removal_blockers(worktree)

    def test_a_pycache_holding_anything_but_compiled_files_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _pycache(worktree, "src/claude_code_hooks_daemon/__pycache__", "a.pyc", "notes.txt")
        assert removal_blockers(worktree)

    def test_a_pycache_under_untracked_is_not_judged_by_this_rule(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _pycache(worktree, "untracked/keepme/__pycache__")
        assert removal_blockers(worktree)

    def test_a_hooks_daemon_dir_holding_a_real_file_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, ".claude/hooks-daemon/bin/hooks-daemon")
        assert removal_blockers(worktree)

    def test_a_shim_link_out_of_the_worktree_keeps_it(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside" / "bin"
        outside.mkdir(parents=True)
        (outside / "hooks-daemon").write_text("#!/bin/sh\n", encoding="utf-8")
        worktree = _self_install_worktree(tmp_path)
        _shim(worktree, str(outside / "hooks-daemon"))
        assert removal_blockers(worktree)

    def test_a_shim_beside_a_second_entry_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _shim(worktree, "../../../bin/hooks-daemon")
        _put(worktree, ".claude/hooks-daemon/config.yaml")
        assert removal_blockers(worktree)

    def test_a_shim_to_an_untracked_wrapper_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, "untracked/wrapper")
        _shim(worktree, "../../../untracked/wrapper")
        assert removal_blockers(worktree)

    def test_a_cache_holding_a_repository_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _nested_repository(worktree / ".mypy_cache" / "lib")
        assert removal_blockers(worktree)

    def test_a_named_cache_that_is_a_symlink_keeps_it(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        worktree = _self_install_worktree(tmp_path)
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "qa").symlink_to(outside, target_is_directory=True)
        assert removal_blockers(worktree)

    def test_relay_repair_with_another_name_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _relay_repair(worktree, "notes.txt")
        assert removal_blockers(worktree)

    def test_relay_repair_with_a_malformed_key_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _relay_repair(worktree, "abc.state")
        assert removal_blockers(worktree)

    @pytest.mark.parametrize("lock", ["repair.lock", "state.lock"])
    def test_relay_repair_whose_lock_is_held_keeps_it(self, tmp_path: Path, lock: str) -> None:
        worktree = _self_install_worktree(tmp_path)
        repair = _relay_repair(worktree)
        with (repair / lock).open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                assert removal_blockers(worktree)
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def test_an_unpublished_release_body_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_release_published", lambda _w, _t: False)
        worktree = _self_install_worktree(tmp_path)
        body = worktree / "untracked" / "release-artifacts" / "github-release-body.md"
        body.parent.mkdir(parents=True)
        body.write_text("# Release v3.80.11 - A Title\n", encoding="utf-8")
        assert removal_blockers(worktree)

    def test_a_release_body_naming_no_version_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_release_published", lambda _w, _t: True)
        worktree = _self_install_worktree(tmp_path)
        body = worktree / "untracked" / "release-artifacts" / "github-release-body.md"
        body.parent.mkdir(parents=True)
        body.write_text("Draft notes\n", encoding="utf-8")
        assert removal_blockers(worktree)

    def test_release_artifacts_holding_more_than_the_body_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_release_published", lambda _w, _t: True)
        worktree = _self_install_worktree(tmp_path)
        body = worktree / "untracked" / "release-artifacts" / "github-release-body.md"
        body.parent.mkdir(parents=True)
        body.write_text("# Release v3.80.11 - A Title\n", encoding="utf-8")
        (body.parent / "draft.md").write_text("x\n", encoding="utf-8")
        assert removal_blockers(worktree)

    def test_a_widened_name_in_a_client_project_keeps_it(self, tmp_path: Path) -> None:
        worktree = _worktree(tmp_path)
        _put(worktree, ".mypy_cache/")
        assert removal_blockers(worktree)
