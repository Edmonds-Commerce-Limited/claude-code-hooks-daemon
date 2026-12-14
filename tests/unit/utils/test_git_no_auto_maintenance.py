"""No daemon git call may start git's own maintenance (Plan 00665).

Git runs ``gc --auto`` or ``maintenance run --auto`` after some commands, and that
runs ``git worktree prune --expire 3.months.ago`` with none of the daemon's loss
checks. Every git the daemon spawns therefore carries ``-c gc.auto=0 -c
maintenance.auto=false``, and a fetch also carries ``--no-auto-maintenance``.
"""

from __future__ import annotations

import ast
import os
import subprocess
import time
from pathlib import Path
from unittest import mock

import claude_code_hooks_daemon
from claude_code_hooks_daemon.utils import scan_scope
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_NO_AUTO_MAINTENANCE_ARGS,
    NO_AUTO_MAINTENANCE_FETCH_FLAG,
    read_blobs,
    run_git,
    run_git_records,
)
from claude_code_hooks_daemon.utils.git_sync import fetch_all

_SETTINGS = ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]
_SPAWNERS = frozenset({"run", "Popen", "check_output", "check_call", "call"})
_SRC = Path(claude_code_hooks_daemon.__file__).parent


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _completed(argv: list[str], code: int = 0, err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, code, "", err)


def test_settings_constant_is_the_two_c_options() -> None:
    assert list(GIT_NO_AUTO_MAINTENANCE_ARGS) == _SETTINGS


def test_run_git_argv_carries_the_settings(tmp_path: Path) -> None:
    with mock.patch("subprocess.run", return_value=_completed(["git"])) as runner:
        run_git(tmp_path, "status")
    argv = runner.call_args.args[0]
    assert argv == ["git", *_SETTINGS, "-C", str(tmp_path), "status"]


def test_run_git_fetch_passes_the_fetch_flag(tmp_path: Path) -> None:
    with mock.patch("subprocess.run", return_value=_completed(["git"])) as runner:
        run_git(tmp_path, "fetch", "--quiet", "origin")
    argv = runner.call_args.args[0]
    assert argv[1:5] == _SETTINGS
    assert argv[argv.index("fetch") + 1] == NO_AUTO_MAINTENANCE_FETCH_FLAG
    assert argv[-2:] == ["--quiet", "origin"][-2:]


def test_other_subcommands_get_no_fetch_flag(tmp_path: Path) -> None:
    with mock.patch("subprocess.run", return_value=_completed(["git"])) as runner:
        run_git(tmp_path, "commit", "-m", "x")
    assert NO_AUTO_MAINTENANCE_FETCH_FLAG not in runner.call_args.args[0]


def test_fetch_retries_without_the_flag_on_a_git_that_does_not_know_it(tmp_path: Path) -> None:
    refused = _completed(["git"], 129, "error: unknown option `no-auto-maintenance'")
    with mock.patch("subprocess.run", side_effect=[refused, _completed(["git"])]) as runner:
        result = run_git(tmp_path, "fetch", "origin")
    assert result.returncode == 0
    retry = runner.call_args_list[1].args[0]
    assert NO_AUTO_MAINTENANCE_FETCH_FLAG not in retry
    assert retry[1:5] == _SETTINGS


def test_a_fetch_failure_that_is_not_the_flag_is_not_retried(tmp_path: Path) -> None:
    failed = _completed(["git"], 128, "fatal: could not read from remote")
    with mock.patch("subprocess.run", return_value=failed) as runner:
        assert run_git(tmp_path, "fetch", "origin").returncode == 128
    assert runner.call_count == 1


def test_the_daemons_fetch_call_includes_the_fetch_flag(tmp_path: Path) -> None:
    with mock.patch("subprocess.run", return_value=_completed(["git"])) as runner:
        fetch_all(tmp_path)
    argv = runner.call_args.args[0]
    assert argv[1:5] == _SETTINGS
    assert NO_AUTO_MAINTENANCE_FETCH_FLAG in argv


def test_streaming_and_batch_spawners_carry_the_settings(tmp_path: Path) -> None:
    with (
        mock.patch("subprocess.Popen", side_effect=OSError("no git")) as popen,
        mock.patch(
            "subprocess.run", return_value=subprocess.CompletedProcess([], 1, b"", b"")
        ) as r,
    ):
        run_git_records(tmp_path, "ls-files", "-z", on_record=lambda _record: None)
        read_blobs(tmp_path, ["a" * 40])
    assert popen.call_args.args[0][1:5] == _SETTINGS
    assert r.call_args.args[0][1:5] == _SETTINGS


def test_scan_scope_constant_equals_the_central_one() -> None:
    assert scan_scope.GIT_NO_AUTO_MAINTENANCE_ARGS == GIT_NO_AUTO_MAINTENANCE_ARGS


def _spawns_git(function: ast.AST) -> tuple[bool, bool]:
    """``(spawns a process, names git)`` for the calls and strings directly in ``function``."""
    spawns = names_git = False
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr in _SPAWNERS
                and isinstance(func.value, ast.Name)
                and func.value.id == "subprocess"
            ):
                spawns = True
        if isinstance(node, ast.Constant) and node.value == "git":
            names_git = True
    return spawns, names_git


def test_every_subprocess_git_spawn_in_src_carries_the_settings() -> None:
    """A function that spawns a process and names ``git`` must use the settings constant."""
    offenders: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            spawns, names_git = _spawns_git(node)
            if not (spawns and names_git):
                continue
            used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            used |= {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
            if not used & {"GIT_NO_AUTO_MAINTENANCE_ARGS", "_git_argv"}:
                offenders.append(f"{path.relative_to(_SRC)}:{node.name}")
    assert offenders == [], f"git spawned without the no-auto-maintenance settings: {offenders}"


def test_a_daemon_fetch_does_not_prune_a_gone_worktree(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(repo))
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "checkout", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    _git(repo, "push", "-q", "-u", "origin", "main")
    tree = tmp_path / "gone-tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    admin = repo / ".git" / "worktrees" / "gone-tree"
    # Its directory is gone and its record is older than git's prune expiry.
    for entry in tree.iterdir():
        if entry.is_file():
            entry.unlink()
        else:
            subprocess.run(["rm", "-r", str(entry)], check=True)
    tree.rmdir()
    old = time.time() - 365 * 86400
    for record_file in ("gitdir", "index"):
        if (admin / record_file).exists():
            os.utime(admin / record_file, (old, old))
    # Enough loose objects that git's own automatic gc has work to do.
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    for number in range(1500):
        (blobs / f"b{number}").write_text(f"blob {number}\n", encoding="utf-8")
    listing = "\n".join(str(p) for p in blobs.iterdir()) + "\n"
    subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin-paths"],
        input=listing,
        text=True,
        check=True,
        capture_output=True,
    )
    _git(repo, "config", "gc.auto", "1")
    _git(repo, "config", "gc.autoDetach", "false")
    _git(repo, "config", "maintenance.auto", "true")

    assert run_git(repo, "fetch", "--quiet", "origin").returncode == 0
    assert admin.is_dir()

    # The premise: git's own automatic gc, run bare, does prune it.
    subprocess.run(["git", "-C", str(repo), "gc", "--auto", "--quiet"], check=True)
    assert not admin.exists()
