"""A self-install worktree's named daemon runtime files do not keep it (GitHub #1006).

Owner rule Q44: the daemon's runtime files in a worktree are regenerable and should never
exist (#1020 stops new ones). The coordinator's ruling B names which: venvs (``venv-*``),
locks, sockets, pid files, the interpreter and exec-bit caches, ``bin/`` and ``docs-qa/``,
each directly under ``untracked/`` of a linked worktree of the daemon's own repository.

What still keeps the worktree: an entry holding a git repository, an entry that is a
symlink, a socket a daemon still listens on, any name not on the list (a spend ledger or
a repair note may be the only copy), anything outside ``untracked/``, and any client
project.
"""

from __future__ import annotations

import socket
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

_SELF_INSTALL = {"src/claude_code_hooks_daemon/__init__.py": "\n"}


def _self_install_worktree(tmp_path: Path) -> Path:
    return _worktree(tmp_path, tracked=_SELF_INSTALL)


def _put(worktree: Path, relative: str) -> Path:
    """Create ``relative`` under the worktree: a directory with one file when it ends in /."""
    target = worktree / relative.rstrip("/")
    if relative.endswith("/"):
        target.mkdir(parents=True)
        (target / "content.txt").write_text("runtime\n", encoding="utf-8")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("runtime\n", encoding="utf-8")
    return target


def _stale_socket(path: Path) -> None:
    """A socket file no process listens on, as a stopped daemon leaves it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.close()


_NAMED = [
    "untracked/venv-workspace_x-py313-ee75a947/",
    "untracked/bin/",
    "untracked/docs-qa/",
    "untracked/daemon.launch.lock",
    "untracked/.venv-bootstrap.lock",
    "untracked/daemon-aa05b13129ba.sock.start.lock",
    "untracked/daemon-aa05b13129ba.pid",
    "untracked/.python-cmd-cache",
    "untracked/.exec-bit-checked",
]


class TestNamedRuntimeEntriesAreRegenerable:
    @pytest.mark.parametrize("relative", _NAMED)
    def test_a_named_entry_alone_does_not_keep_the_worktree(
        self, tmp_path: Path, relative: str
    ) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, relative)
        assert removal_blockers(worktree) == ()

    def test_all_of_them_together_do_not_keep_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        for relative in _NAMED:
            _put(worktree, relative)
        _stale_socket(worktree / "untracked" / "daemon-aa05b13129ba.sock")
        assert removal_blockers(worktree) == ()

    def test_a_venv_with_its_interpreter_link_is_regenerable(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        venv = _put(worktree, "untracked/venv-workspace_x-py313-ee75a947/")
        (venv / "bin").mkdir()
        (venv / "bin" / "python").symlink_to("/usr/bin/python3")
        assert removal_blockers(worktree) == ()

    def test_a_stale_socket_is_regenerable(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _stale_socket(worktree / "untracked" / "daemon-aa05b13129ba.sock")
        assert removal_blockers(worktree) == ()


class TestWhatStillKeepsTheWorktree:
    @pytest.mark.parametrize(
        "relative",
        [
            "untracked/cache-sidecar/",
            "untracked/spend-ledger/",
            # relay-repair/ holding a file it never writes stays a blocker (N3 ruling).
            "untracked/relay-repair/",
            # cleanup_status.json and lsp-venv/ were named by the N3 ruling; these
            # unnamed stores take their place.
            "untracked/agent-reports/",
            "untracked/notes.json",
            "untracked/notes.md",
        ],
    )
    def test_an_unnamed_entry_keeps_it(self, tmp_path: Path, relative: str) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, relative)
        assert removal_blockers(worktree)

    def test_a_named_entry_in_a_client_project_keeps_it(self, tmp_path: Path) -> None:
        worktree = _worktree(tmp_path)
        _put(worktree, "untracked/daemon.launch.lock")
        assert removal_blockers(worktree)

    def test_a_named_name_below_untracked_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _put(worktree, "untracked/other/daemon.launch.lock")
        assert removal_blockers(worktree)

    def test_a_repository_inside_a_venv_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _nested_repository(
            worktree / "untracked" / "venv-workspace_x-py313-ee75a947" / "src" / "lib"
        )
        assert removal_blockers(worktree)

    def test_a_repository_with_a_git_file_inside_bin_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        _nested_repository(worktree / "untracked" / "bin" / "deep" / "lib", git_file=True)
        assert removal_blockers(worktree)

    def test_a_named_entry_that_is_a_symlink_keeps_it(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "tool.sh").write_text("x\n", encoding="utf-8")
        worktree = _self_install_worktree(tmp_path)
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "bin").symlink_to(outside, target_is_directory=True)
        assert removal_blockers(worktree)

    def test_a_socket_a_daemon_listens_on_keeps_it(self, tmp_path: Path) -> None:
        worktree = _self_install_worktree(tmp_path)
        path = worktree / "untracked" / "daemon-aa05b13129ba.sock"
        path.parent.mkdir(parents=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(path))
            server.listen(1)
            assert removal_blockers(worktree)
        finally:
            server.close()

    def test_judging_a_live_socket_never_connects_to_it(self, tmp_path: Path) -> None:
        """A connection would reach a live daemon as an empty request it warns about."""
        worktree = _self_install_worktree(tmp_path)
        path = worktree / "untracked" / "daemon-aa05b13129ba.sock"
        path.parent.mkdir(parents=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(path))
            server.listen(1)
            server.setblocking(False)
            removal_blockers(worktree)
            with pytest.raises(BlockingIOError):
                server.accept()
        finally:
            server.close()

    def test_a_daemon_the_table_cannot_see_still_keeps_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Another network namespace's daemon is missing from this table; a connect finds it."""
        empty = tmp_path / "unix-table"
        empty.write_text("Num RefCount Protocol Flags Type St Inode Path\n", encoding="utf-8")
        monkeypatch.setattr(worktree_daemon_runtime, "_UNIX_SOCKET_TABLE", empty)
        worktree = _self_install_worktree(tmp_path)
        path = worktree / "untracked" / "daemon-aa05b13129ba.sock"
        path.parent.mkdir(parents=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(path))
            server.listen(1)
            assert removal_blockers(worktree)
        finally:
            server.close()

    def test_a_socket_bound_through_another_spelling_keeps_it(self, tmp_path: Path) -> None:
        """The table lists only the bind-time spelling, so the fallback probe finds it.

        That probe reaches the daemon as one empty request: the price of never deleting
        a live daemon's socket.
        """
        worktree = _self_install_worktree(tmp_path)
        (worktree / "untracked").mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(worktree, target_is_directory=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(alias / "untracked" / "daemon-aa05b13129ba.sock"))
            server.listen(1)
            assert removal_blockers(worktree)
        finally:
            server.close()

    def test_an_unreadable_table_falls_back_to_the_probe(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worktree_daemon_runtime, "_UNIX_SOCKET_TABLE", tmp_path / "absent")
        worktree = _self_install_worktree(tmp_path)
        _stale_socket(worktree / "untracked" / "daemon-aa05b13129ba.sock")
        assert removal_blockers(worktree) == ()
