"""Plan 00291 canary finding — init.sh must follow the PID file into the runtime dir.

When a project's default socket path exceeds the AF_UNIX limit the daemon
(``paths.get_socket_path`` / ``paths.get_pid_path``) puts BOTH its socket and
its PID file in a short runtime directory under one stem
(``hooks-daemon-<hash>.sock`` / ``.pid``) and leaves a ``.socket-path``
discovery file behind. ``init.sh`` read that discovery file for the socket
but kept ``PID_PATH`` at the long default, so ``is_daemon_running`` said
"no", ``daemon.cli start`` saw a live socket with no PID of ours and refused
to steal it, and every hook forwarder reported ``daemon_startup_failed``
while ``status`` showed the daemon RUNNING. The php-qa-ci canary, cloned
under a long enough path, hit exactly this on its first hook.

Behavioural: sources the real ``init.sh`` in a bare fixture project whose
discovery file points at a genuinely bound socket, and reads the exported
paths back.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_SH = REPO_ROOT / "init.sh"
BASH = shutil.which("bash") or "/bin/bash"
_HOSTNAME = "discovery-fixture"


@pytest.fixture
def bound_socket() -> Iterator[Path]:
    """A real, bound AF_UNIX socket at a path short enough to bind."""
    short_dir = Path(tempfile.mkdtemp(prefix="hd-", dir="/tmp"))
    sock_path = short_dir / "hooks-daemon-cafef00d.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(sock_path))
    sock.listen(1)
    try:
        yield sock_path
    finally:
        sock.close()
        shutil.rmtree(short_dir, ignore_errors=True)


_AF_UNIX_LIMIT = 104  # daemon/paths.py:_UNIX_SOCKET_PATH_LIMIT
_PID_TAIL = f"/.claude/hooks-daemon/untracked/daemon-{_HOSTNAME}.pid"


@pytest.fixture
def short_base() -> Iterator[Path]:
    """A short directory, so a project path can be padded to an exact length under it."""
    base = Path(tempfile.mkdtemp(prefix="pp-", dir="/tmp")).resolve()
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _project_with_pid_path_length(short_base: Path, pid_path_length: int) -> Path:
    """A project whose natural PID path is exactly ``pid_path_length`` characters."""
    base = short_base / "p"
    pad = pid_path_length - len(str(base)) - len(_PID_TAIL)
    assert pad >= 0, "short base too long for the requested PID path length"
    root = Path(f"{base}{'x' * pad}")
    return _make_project(root)


@pytest.fixture
def project(short_base: Path) -> Path:
    """A project whose PID path overflows the AF_UNIX limit, as a long checkout path does."""
    return _project_with_pid_path_length(short_base, _AF_UNIX_LIMIT + 1)


def _make_project(root: Path) -> Path:
    (root / ".claude" / "hooks-daemon" / "untracked").mkdir(parents=True)
    shutil.copy(INIT_SH, root / ".claude" / "init.sh")
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
    (root / ".claude" / "hooks-daemon.env").write_text(
        'HOOKS_DAEMON_ROOT_DIR="$PROJECT_PATH/.claude/hooks-daemon"\n'
    )
    return root


# The uid init.sh runs as when a test asks for an unprivileged run: a root test
# process drops to nobody through setpriv, any other process already is
# unprivileged and runs as itself. Both identities are exercised, never skipped.
_NOBODY_UID = 65534
_UNPRIVILEGED_UID = os.getuid() or _NOBODY_UID
_OTHER_UID = 65533 if _UNPRIVILEGED_UID != 65533 else 65532
SETPRIV = shutil.which("setpriv") or "setpriv"
# Dropping privileges is a prefix that is empty for a process that has none to drop.
_DROP_PRIVILEGES: list[str] = (
    []
    if os.getuid()
    else [
        SETPRIV,
        f"--reuid={_NOBODY_UID}",
        f"--regid={_NOBODY_UID}",
        "--clear-groups",
    ]
)


def _unprivileged(cmd: list[str]) -> list[str]:
    """``cmd`` run as an unprivileged uid (root is exempt from override validation)."""
    return [*_DROP_PRIVILEGES, *cmd]


def _run_init(
    project: Path,
    script: str,
    extra_env: dict[str, str] | None = None,
    unprivileged: bool = False,
) -> subprocess.CompletedProcess[str]:
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_HOOKS_", "HOOKS_DAEMON_"))
    }
    env["HOSTNAME"] = _HOSTNAME
    if extra_env:
        env.update(extra_env)
    cmd = [BASH, "-c", script]
    if unprivileged:
        # The fixture tree is created by the test's own uid; open it for reading.
        subprocess.run(["chmod", "-R", "a+rX", str(project.parent)], check=True)
        # init.sh keeps its own bookkeeping files in the untracked dir.
        (project / ".claude" / "hooks-daemon" / "untracked").chmod(0o777)
        cmd = _unprivileged(cmd)
    return subprocess.run(
        cmd,
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_LONG,
        check=False,
    )


def _resolved_paths(
    project: Path, extra_env: dict[str, str] | None = None, unprivileged: bool = False
) -> dict[str, str]:
    result = _run_init(
        project,
        'source .claude/init.sh; printf "SOCKET=%s\\nPID=%s\\n" "$SOCKET_PATH" "$PID_PATH"',
        extra_env,
        unprivileged,
    )
    assert result.returncode == 0, result.stderr
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return lines


def test_pid_path_follows_the_discovered_socket(project: Path, bound_socket: Path) -> None:
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")

    paths = _resolved_paths(project)

    assert paths["SOCKET"] == str(bound_socket)
    assert paths["PID"] == str(bound_socket.with_suffix(".pid")), (
        "init.sh followed the discovery file for the socket but left PID_PATH at the "
        "long default, so the daemon that wrote the discovery file is invisible to "
        "is_daemon_running and every forwarder refuses to talk to it"
    )


def test_pid_path_stays_natural_when_only_the_socket_overflows(
    short_base: Path, bound_socket: Path
) -> None:
    """A PID path of exactly the limit fits while its one-character-longer socket does not.

    The daemon then binds its socket in the runtime dir but leaves the PID file
    in the untracked dir (paths.pid_path_for decides on the PID path's own
    length). init.sh must look where the daemon wrote it: a CI checkout sat at
    exactly this boundary, every forwarder judged the live daemon dead, and the
    hooks silently passed everything through.
    """
    root = _project_with_pid_path_length(short_base, _AF_UNIX_LIMIT)
    untracked = root / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")

    paths = _resolved_paths(root)

    assert paths["SOCKET"] == str(bound_socket)
    assert paths["PID"] == str(untracked / f"daemon-{_HOSTNAME}.pid")


def test_pid_path_stays_default_without_a_discovery_file(project: Path) -> None:
    paths = _resolved_paths(project)
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    assert paths["PID"] == str(untracked / f"daemon-{_HOSTNAME}.pid")


def test_explicit_pid_override_wins_over_discovery(project: Path, bound_socket: Path) -> None:
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")

    paths = _resolved_paths(project, {"CLAUDE_HOOKS_PID_PATH": "/tmp/explicit.pid"})

    assert paths["PID"] == "/tmp/explicit.pid"


def test_other_uid_runtime_dir_override_is_ignored_with_a_warning(project: Path) -> None:
    """Plan 00647: an override under another uid's /run/user is a stale copy; ignore it."""
    paths = _resolved_paths(
        project,
        {
            "CLAUDE_HOOKS_SOCKET_PATH": f"/run/user/{_OTHER_UID}/hd/daemon.sock",
            "CLAUDE_HOOKS_PID_PATH": f"/run/user/{_OTHER_UID}/hd/daemon.pid",
        },
        unprivileged=True,
    )
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    assert paths["SOCKET"] == str(untracked / f"daemon-{_HOSTNAME}.sock")
    assert paths["PID"] == str(untracked / f"daemon-{_HOSTNAME}.pid")


def test_other_uid_override_warning_names_the_variable(project: Path) -> None:
    result = _run_init(
        project,
        "source .claude/init.sh",
        {"CLAUDE_HOOKS_SOCKET_PATH": f"/run/user/{_OTHER_UID}/hd/daemon.sock"},
        unprivileged=True,
    )
    assert "CLAUDE_HOOKS_SOCKET_PATH" in result.stderr
    assert f"/run/user/{_OTHER_UID}" in result.stderr


def test_own_runtime_dir_override_is_honoured(project: Path) -> None:
    own = f"/run/user/{_UNPRIVILEGED_UID}/hd/daemon.sock"
    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": own}, unprivileged=True)
    assert paths["SOCKET"] == own


def test_unwritable_directory_override_is_ignored_with_a_warning(project: Path) -> None:
    """The directory branch: an existing directory this uid cannot write is a stale override."""
    foreign_dir = project / "foreign"
    foreign_dir.mkdir()
    # No write bit for anyone: unwritable to the owner (a non-root test process
    # runs init.sh as itself) and to the other uid root drops to.
    foreign_dir.chmod(0o555)
    override = foreign_dir / "daemon.sock"
    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(override)}, unprivileged=True)
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    assert paths["SOCKET"] == str(untracked / f"daemon-{_HOSTNAME}.sock")
    result = _run_init(
        project,
        "source .claude/init.sh",
        {"CLAUDE_HOOKS_SOCKET_PATH": str(override)},
        unprivileged=True,
    )
    assert "CLAUDE_HOOKS_SOCKET_PATH" in result.stderr


def test_writable_directory_owned_by_another_uid_is_honoured(project: Path) -> None:
    """Writability, not ownership: a bind mount owned by another uid stays usable."""
    shared_dir = project / "shared"
    shared_dir.mkdir()
    shared_dir.chmod(0o777)
    override = shared_dir / "daemon.sock"
    result = _run_init(
        project,
        'source .claude/init.sh; printf "SOCKET=%s\\n" "$SOCKET_PATH"',
        {"CLAUDE_HOOKS_SOCKET_PATH": str(override)},
        unprivileged=True,
    )
    assert f"SOCKET={override}" in result.stdout
    assert "WARNING" not in result.stderr


def test_root_keeps_any_override_without_a_warning(project: Path) -> None:
    """Root can bind anywhere; any other uid is held to its own runtime directory."""
    override = f"/run/user/{_OTHER_UID}/hd/daemon.sock"
    result = _run_init(
        project,
        'source .claude/init.sh; printf "SOCKET=%s\\n" "$SOCKET_PATH"',
        {"CLAUDE_HOOKS_SOCKET_PATH": override},
    )
    kept = os.getuid() == 0
    assert (f"SOCKET={override}" in result.stdout) is kept
    assert ("WARNING" not in result.stderr) is kept


def test_fitting_override_without_a_socket_follows_the_live_discovered_socket(
    project: Path, bound_socket: Path, short_base: Path
) -> None:
    """Plan 00647 success criterion 1: a stale-but-own override must not hide a live daemon."""
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")
    stale = short_base / "stale.sock"

    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(stale)})

    assert paths["SOCKET"] == str(bound_socket)
    assert paths["PID"] == str(bound_socket.with_suffix(".pid"))


def test_a_live_socket_override_alone_takes_the_relocated_pid_path(
    project: Path, bound_socket: Path
) -> None:
    """GitHub #1022: only the socket is pinned, at the live fallback socket.

    The daemon of a long-path checkout keeps its socket AND its PID file in the runtime
    dir, and a caller (the acceptance helper ``wrapper_subprocess_env``) pins only the
    socket. The PID path must still follow to the runtime dir, as it does with no
    override; left at the in-tree default, ``is_daemon_running`` finds no PID and the
    hook reports the daemon as not running.
    """
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")

    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(bound_socket)})

    assert paths["SOCKET"] == str(bound_socket)
    assert paths["PID"] == str(bound_socket.with_suffix(".pid"))


def test_a_live_socket_override_keeps_a_pid_path_that_fits(
    short_base: Path, bound_socket: Path
) -> None:
    """At the boundary the PID file stays in the untracked dir, as pid_path_for decides."""
    root = _project_with_pid_path_length(short_base, _AF_UNIX_LIMIT)
    untracked = root / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")

    paths = _resolved_paths(root, {"CLAUDE_HOOKS_SOCKET_PATH": str(bound_socket)})

    assert paths["PID"] == str(untracked / f"daemon-{_HOSTNAME}.pid")


def test_a_live_socket_override_keeps_an_explicit_pid_override(
    project: Path, bound_socket: Path
) -> None:
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")

    paths = _resolved_paths(
        project,
        {"CLAUDE_HOOKS_SOCKET_PATH": str(bound_socket), "CLAUDE_HOOKS_PID_PATH": "/tmp/e.pid"},
    )

    assert paths["PID"] == "/tmp/e.pid"


def test_a_live_socket_override_never_takes_another_live_sockets_pid_path(
    project: Path, bound_socket: Path, short_base: Path
) -> None:
    """#1022 review F1: pinned socket A is live, and the discovery file names live socket B.

    B's PID file belongs to another daemon. Pairing it with A would judge A's liveness by
    B's process, so the PID path stays at the default, as it did before #1022.
    """
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")
    pinned = short_base / "pinned-live.sock"
    pinned_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    pinned_sock.bind(str(pinned))
    pinned_sock.listen(1)
    try:
        paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(pinned)})
    finally:
        pinned_sock.close()
    assert paths["SOCKET"] == str(pinned)
    assert paths["PID"] == str(untracked / f"daemon-{_HOSTNAME}.pid")


def test_a_live_socket_override_named_by_another_spelling_takes_its_pid_path(
    project: Path, bound_socket: Path
) -> None:
    """The pinned and discovered sockets are compared resolved: one socket, two spellings."""
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")
    spelled = bound_socket.parent / "." / bound_socket.name

    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(spelled)})

    assert paths["PID"] == str(bound_socket.with_suffix(".pid"))


def test_a_live_socket_override_without_a_discovery_file_keeps_the_default(
    project: Path, bound_socket: Path
) -> None:
    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(bound_socket)})
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    assert paths["PID"] == str(untracked / f"daemon-{_HOSTNAME}.pid")


def test_fitting_override_with_its_own_live_socket_is_kept(
    project: Path, bound_socket: Path, short_base: Path
) -> None:
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{bound_socket}\n")
    pinned = short_base / "pinned.sock"
    pinned_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    pinned_sock.bind(str(pinned))
    try:
        paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": str(pinned)})
    finally:
        pinned_sock.close()
    assert paths["SOCKET"] == str(pinned)


@pytest.fixture
def stale_socket_file(short_base: Path) -> Iterator[Path]:
    """A socket FILE nobody listens on: what a crashed daemon leaves behind."""
    path = short_base / "crashed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    sock.close()
    assert path.exists()
    yield path


def test_start_passes_the_original_override_not_the_followed_stale_path(
    project: Path, stale_socket_file: Path, short_base: Path
) -> None:
    """Round 2: a crashed daemon's socket file at the discovered path must not pin the restart.

    The forwarder follows the discovery file whenever a socket file exists
    there, so after a crash it steers at the dead path. `cli start` must still
    get the override the caller chose, or a deliberately changed override
    never takes effect.
    """
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(f"{stale_socket_file}\n")
    override = short_base / "wanted.sock"
    recorder = short_base / "fake-python"
    seen = short_base / "seen.txt"
    recorder.write_text(
        '#!/bin/bash\nprintf "%s\\n%s\\n" "$CLAUDE_HOOKS_SOCKET_PATH" "$CLAUDE_HOOKS_PID_PATH" '
        f"> {seen}\n"
    )
    recorder.chmod(0o755)

    _run_init(
        project,
        "source .claude/init.sh; validate_venv() { return 0; }; "
        f"PYTHON_CMD={recorder}; _HOOKS_DAEMON_START_DEADLINE=$((SECONDS+3)); "
        "start_daemon",
        {"CLAUDE_HOOKS_SOCKET_PATH": str(override)},
    )

    assert seen.read_text().splitlines()[0] == str(override)


def test_discovery_file_without_trailing_newline_is_followed(
    project: Path, bound_socket: Path
) -> None:
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    (untracked / f"daemon-{_HOSTNAME}.socket-path").write_text(str(bound_socket))

    assert _resolved_paths(project)["SOCKET"] == str(bound_socket)


def test_root_parent_override_is_ignored_like_the_python_side(project: Path) -> None:
    """A path directly under / (unwritable for this uid) is foreign on both sides."""
    paths = _resolved_paths(project, {"CLAUDE_HOOKS_SOCKET_PATH": "/x.sock"}, unprivileged=True)
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    assert paths["SOCKET"] == str(untracked / f"daemon-{_HOSTNAME}.sock")


def test_unsearchable_ancestor_override_is_ignored_like_the_python_side(project: Path) -> None:
    """A parent that cannot be inspected is foreign (paths: 'cannot be inspected')."""
    # Outside project.parent: running unprivileged opens that whole tree for reading.
    locked = Path(tempfile.mkdtemp(prefix="lk-", dir="/tmp"))
    try:
        (locked / "sub").mkdir()
        # No bits for anyone, so the owner (a non-root test process runs init.sh
        # as itself) cannot search it either.
        locked.chmod(0o000)
        override = locked / "sub" / "x.sock"
        paths = _resolved_paths(
            project, {"CLAUDE_HOOKS_SOCKET_PATH": str(override)}, unprivileged=True
        )
    finally:
        locked.chmod(0o700)
        shutil.rmtree(locked, ignore_errors=True)
    untracked = project / ".claude" / "hooks-daemon" / "untracked"
    assert paths["SOCKET"] == str(untracked / f"daemon-{_HOSTNAME}.sock")
