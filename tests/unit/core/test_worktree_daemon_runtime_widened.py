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
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import worktree_daemon_runtime
from claude_code_hooks_daemon.core.branch_cleanup import removal_blockers
from tests.unit.core.test_removal_gate_keeps_leftovers import (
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


def _fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release: object) -> None:
    """A ``gh`` on PATH that prints ``release`` as JSON for any release view."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    (bin_dir / "release.json").write_text(json.dumps(release), encoding="utf-8")
    script = bin_dir / "gh"
    script.write_text(f"#!/bin/sh\ncat '{bin_dir / 'release.json'}'\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=Timeout.GIT_WORKTREE,
    ).stdout


def _merge_saved_copy(tmp_path: Path, data: bytes) -> None:
    """The main checkout files ``data`` on main, and origin/main holds it."""
    repo = tmp_path / "repo"
    (repo / "saved.md").write_bytes(data)
    _git(repo, "add", "saved.md")
    _git(repo, "commit", "-q", "-m", "file the report")
    _git(repo, "update-ref", "refs/remotes/origin/main", "main")


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


_BODY = "# Release v3.80.9 - A\n\nNotes\n"


def _assets(found: dict[str, str] | None, body: str = _BODY) -> object:
    """A stand-in for ``_published_release``: ``found`` as its assets, or no release."""
    release = None if found is None else worktree_daemon_runtime._Release(body=body, assets=found)
    return lambda _worktree, _tag: release


def _artifacts(worktree: Path, *extra: tuple[str, bytes], body: str = _BODY) -> Path:
    folder = worktree / "untracked" / "release-artifacts"
    folder.mkdir(parents=True)
    (folder / "github-release-body.md").write_text(body, encoding="utf-8")
    for name, data in extra:
        (folder / name).write_bytes(data)
    return folder


class TestTheReleaseCheck:
    def test_a_published_release_gives_its_body_and_asset_digests(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asset = {"name": "upgrade.sh", "digest": _digest(b"x")}
        shown = {"tagName": "v3.80.9", "isDraft": False, "body": _BODY, "assets": [asset]}
        _fake_gh(tmp_path, monkeypatch, shown)
        found = worktree_daemon_runtime._published_release(tmp_path, "v3.80.9")
        assert found == worktree_daemon_runtime._Release(
            body=_BODY, assets={"upgrade.sh": _digest(b"x")}
        )

    def test_a_draft_does_not_count(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        shown = {"tagName": "v3.80.9", "isDraft": True, "body": _BODY, "assets": []}
        _fake_gh(tmp_path, monkeypatch, shown)
        assert worktree_daemon_runtime._published_release(tmp_path, "v3.80.9") is None

    def test_another_tag_does_not_count(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shown = {"tagName": "v3.80.8", "isDraft": False, "body": _BODY, "assets": []}
        _fake_gh(tmp_path, monkeypatch, shown)
        assert worktree_daemon_runtime._published_release(tmp_path, "v3.80.9") is None

    def test_no_gh_does_not_count(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
        assert worktree_daemon_runtime._published_release(tmp_path, "v3.80.9") is None


class TestTheLocalBodyMustBeThePublishedOne:
    """Review F1 on 92a380ab6: an edit awaiting ``gh release edit`` is the only copy."""

    def test_a_body_edited_after_publishing_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets({}))
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree, body=_BODY + "\nA corrected note not yet published.\n")
        assert removal_blockers(worktree)

    def test_trailing_blanks_and_line_endings_do_not_count_as_an_edit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets({}))
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree, body=_BODY.replace("\n", "  \r\n") + "\n\n")
        assert removal_blockers(worktree) == ()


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
    "untracked/branch-open-prs.json",
    "untracked/scratch-migration.json",
    "untracked/scratch-sessions.json",
    "untracked/spend-offsets/",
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

        def published(_worktree: Path, tag: str) -> worktree_daemon_runtime._Release:
            asked.append(tag)
            return worktree_daemon_runtime._Release(body=_BODY, assets={})

        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", published)
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree)
        assert removal_blockers(worktree) == ()
        assert asked == ["v3.80.9"]

    def test_published_assets_beside_the_body_do_not_keep_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        found = {"upgrade.sh": _digest(b"#!/bin/sh\n"), "SHA256SUMS": _digest(b"sums")}
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets(found))
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree, ("upgrade.sh", b"#!/bin/sh\n"))
        assert removal_blockers(worktree) == ()

    def test_lsp_venv_linked_to_its_sibling_venv_does_not_keep_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        venv = _put(worktree, "untracked/venv-workspace_x-py313-ee75a947/")
        (worktree / "untracked" / "lsp-venv").symlink_to(venv.name)
        assert removal_blockers(worktree) == ()
        assert venv.is_dir()

    def test_a_report_saved_in_a_merged_line_does_not_keep_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _merge_saved_copy(tmp_path, b"# review\nfindings\n")
        report = worktree / "untracked" / "agent-reports" / "review.md"
        report.parent.mkdir(parents=True)
        report.write_bytes(b"# review\nfindings\n")
        assert removal_blockers(worktree) == ()


class TestWhatTheWideningStillKeeps:
    @pytest.mark.parametrize(
        "relative",
        [
            "untracked/cache-sidecar/",
            "untracked/spend-ledger/",
            "untracked/scratch-disposal-events.jsonl",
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
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets(None))
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree)
        assert removal_blockers(worktree)

    def test_a_release_body_naming_no_version_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets({}))
        worktree = _self_install_worktree(tmp_path)
        folder = _artifacts(worktree)
        (folder / "github-release-body.md").write_text("Draft notes\n", encoding="utf-8")
        assert removal_blockers(worktree)

    def test_a_file_that_is_no_asset_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets({}))
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree, ("draft.md", b"x\n"))
        assert removal_blockers(worktree)

    def test_an_asset_whose_digest_differs_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        found = {"upgrade.sh": _digest(b"published\n")}
        monkeypatch.setattr(worktree_daemon_runtime, "_published_release", _assets(found))
        worktree = _self_install_worktree(tmp_path)
        _artifacts(worktree, ("upgrade.sh", b"edited locally\n"))
        assert removal_blockers(worktree)

    def test_lsp_venv_linked_out_of_the_worktree_keeps_it(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside" / "venv-elsewhere-py313"
        outside.mkdir(parents=True)
        worktree = _self_install_worktree(tmp_path)
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "lsp-venv").symlink_to(outside)
        assert removal_blockers(worktree)

    def test_lsp_venv_linked_to_a_sibling_that_is_no_venv_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, "untracked/notes/")
        (worktree / "untracked" / "lsp-venv").symlink_to("notes")
        assert removal_blockers(worktree)

    def test_another_named_store_as_a_link_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        venv = _put(worktree, "untracked/venv-workspace_x-py313-ee75a947/")
        (worktree / "untracked" / "qa").symlink_to(venv.name)
        assert removal_blockers(worktree)

    def test_a_report_with_no_merged_copy_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _merge_saved_copy(tmp_path, b"# review\nfindings\n")
        report = worktree / "untracked" / "agent-reports" / "review.md"
        report.parent.mkdir(parents=True)
        report.write_bytes(b"# review\nfindings, edited after filing\n")
        assert removal_blockers(worktree)

    def test_a_report_only_on_an_unmerged_branch_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _git(tmp_path / "repo", "update-ref", "refs/remotes/origin/main", "main")
        report = worktree / "untracked" / "agent-reports" / "review.md"
        report.parent.mkdir(parents=True)
        report.write_bytes(b"# only here\n")
        (worktree / "filed.md").write_bytes(b"# only here\n")
        _git(worktree, "add", "filed.md")
        _git(worktree, "commit", "-q", "-m", "filed on the topic only")
        _git(worktree, "update-ref", "refs/remotes/origin/topic", "HEAD")
        assert removal_blockers(worktree)

    def test_a_widened_name_in_a_client_project_keeps_it(self, tmp_path: Path) -> None:
        worktree = _worktree(tmp_path)
        _put(worktree, ".mypy_cache/")
        assert removal_blockers(worktree)
