"""Single daemon process enforcement.

Provides enforcement logic to prevent multiple daemon instances from running
simultaneously, particularly useful in container environments.
"""

import logging
import os
from pathlib import Path

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.daemon.paths import (
    is_draining,
    read_pid_file,
    read_pid_file_text,
    read_socket_discovery_file,
)
from claude_code_hooks_daemon.daemon.process_verification import (
    bound_socket_paths,
    find_all_daemon_processes,
)
from claude_code_hooks_daemon.daemon.server import _socket_is_live, remove_stale_pid_file
from claude_code_hooks_daemon.utils.container_detection import is_container_environment
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.safe_signal import (
    DaemonStop,
    RefusedSignalTarget,
    stop_verified_daemon,
)

logger = logging.getLogger(__name__)


def _stop_peer_daemon(pid: int, project_root: Path, logical_root: str | None) -> str | None:
    """SIGTERM, then SIGKILL, one peer daemon once it is proven to be ours.

    Returns:
        None when the peer is gone, otherwise why it could not be stopped.
    """
    try:
        outcome = stop_verified_daemon(
            pid,
            project_root=project_root,
            grace_seconds=Timeout.PROCESS_KILL_WAIT,
            logical_root=logical_root,
        )
    except (RefusedSignalTarget, PermissionError) as failure:
        return str(failure)
    return "it survived SIGKILL" if outcome is DaemonStop.SURVIVED else None


def _serves_a_socket(pid: int) -> bool:
    """True when ``pid`` has bound a unix socket to a path: it serves.

    A launcher never binds one, and connects only as a client, whose socket
    has no path of its own; a daemon binds its socket once it has started.
    A process whose sockets cannot be read, which includes one in another
    network namespace whose table this process cannot read, is not proven
    to serve.
    """
    try:
        return bool(bound_socket_paths(pid))
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"Cannot read the sockets of PID {pid}; a process whose sockets cannot be "
                "read is not proven to serve, which is the safe answer for enforcement"
            ),
            level=logging.INFO,
        )
        return False


def _serving_only(pids: list[int]) -> list[int]:
    """``pids`` less every process that serves no socket.

    Such a process is a launcher, which can be waiting on this start's
    launch lock, or a daemon still starting: a start under way, never a
    daemon to stop (ledger 00466 N232, lifecycle round 9). Its command line
    alone cannot tell it from a daemon, as the daemon is its fork.
    """
    serving = [pid for pid in pids if _serves_a_socket(pid)]
    for pid in pids:
        if pid not in serving:
            logger.info(f"Sparing PID {pid}: it serves no socket, so it is a start under way")
    return serving


def _not_draining(pids: list[int], pid_path: Path) -> list[int]:
    """``pids`` less every daemon that has begun shutting down.

    A stopping daemon unlinks its socket and PID file, then answers the calls
    it already accepted. Its listener stays bound to the unlinked path, so it
    still looks like a serving peer; signalling it would drop those calls. It
    marks itself at shutdown start (``mark_draining``) and exits once drained,
    so sparing it is bounded and leaves no second serving daemon.
    """
    kept = [
        pid
        for pid in pids
        if not is_draining(pid_path, pid, Timeout.DAEMON_DRAINING_MARKER_MAX_AGE)
    ]
    for pid in pids:
        if pid not in kept:
            logger.info(f"Sparing PID {pid}: it is draining in-flight calls before it exits")
    return kept


def live_discovered_daemon(project_root: Path, socket_path: Path | None) -> tuple[Path, int] | None:
    """The healthy daemon this project published, when it is not at ``socket_path``.

    Healthy means the discovery file names a socket that answers AND the
    sibling PID file names a verified live daemon (Plan 00647). The single
    definition shared by ``cmd_start``'s reuse check and enforcement's spare,
    so the two can never disagree about whether a start may fork a second
    daemon or signal the first.

    Returns:
        ``(published_socket, pid)``, or None when there is no such daemon.
    """
    published = read_socket_discovery_file(project_root)
    if published is None or published == socket_path:
        return None
    pid = read_pid_file(str(published.with_suffix(".pid")), verify_daemon=True)
    if pid is None or not _socket_is_live(published):
        return None
    # A pid file is only a claim: a reused pid can be some other hooks-daemon
    # server, so the pid must hold THIS socket bound. Unreadable sockets are
    # not proof, which is the safe answer (the daemon is then not reused).
    try:
        bound = bound_socket_paths(pid)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"Cannot read the sockets of PID {pid}; it is not proven to own {published}",
            level=logging.INFO,
        )
        return None
    if str(published) not in bound:
        return None
    return published, pid


def enforce_single_daemon(
    config: Config,
    pid_path: Path,
    project_root: Path | None = None,
    socket_path: Path | None = None,
    logical_root: str | None = None,
) -> None:
    """Enforce single daemon process constraint.

    In containers: Kills other daemon processes serving THIS project root
    (SIGTERM then SIGKILL). Daemons serving a different project root are never
    touched — critical when PID namespaces are shared between a container and
    its host (or between containers), where a system-wide kill would terminate
    an unrelated project's daemon.

    Outside containers: Only cleans up stale PID files (conservative).

    Defence-in-depth (Plan 00127, Decision 1 — REUSE): the daemon that owns a
    LIVE ``socket_path`` is a healthy shared incumbent we intend to reuse, never
    a process to kill. When ``socket_path`` is live and its PID-file PID is
    among the other daemons, that PID is excluded from the kill list. (In the
    common case ``cmd_start`` short-circuits to reuse BEFORE this runs, so this
    is a backstop.)

    Args:
        config: Daemon configuration
        pid_path: Path to PID file
        project_root: This daemon's project root, used to scope the search so a
            daemon serving a different project is never terminated. When
            ``None`` the search is system-wide (legacy behaviour).
        socket_path: This start's socket path. When the socket is live, its
            PID-file owner is spared from termination. ``None`` disables the
            spare (legacy behaviour).
        logical_root: The caller's unresolved spelling of ``project_root``,
            which a daemon an older version started through a link names
            (review 10, R10-2). It finds that daemon, which is proven before
            it is signalled as any other is.
    """
    # Check if enforcement is enabled
    if not config.daemon.enforce_single_daemon_process:
        logger.debug("Single daemon enforcement disabled, skipping check")
        return

    logger.info("Enforcing single daemon process constraint")

    # Detect if we're in a container
    in_container = is_container_environment()
    logger.debug(f"Container environment: {in_container}")

    # Find daemon processes scoped to our own project root (when known) so we
    # never terminate a daemon belonging to a different project.
    daemon_pids = find_all_daemon_processes(project_root=project_root, logical_root=logical_root)
    current_pid = os.getpid()

    # Remove current process from list
    other_daemons = [pid for pid in daemon_pids if pid != current_pid]

    # Spare the live incumbent that owns our socket (Plan 00127). If the socket
    # is live and its PID-file owner is among the peers, exclude it — it is the
    # healthy shared daemon we will reuse, not an orphan to reap.
    if socket_path is not None and _socket_is_live(socket_path):
        incumbent_pid = read_pid_file(str(pid_path))
        if incumbent_pid is not None and incumbent_pid in other_daemons:
            logger.info(f"Sparing live socket owner (PID {incumbent_pid}) from enforcement")
            other_daemons = [pid for pid in other_daemons if pid != incumbent_pid]

    # Plan 00647: also spare the daemon whose OWN published socket (discovery
    # file) is live, whatever socket this start computed: a stale override must
    # never make a healthy daemon look like an orphan.
    if project_root is not None:
        discovered = live_discovered_daemon(project_root, socket_path)
        if discovered is not None and discovered[1] in other_daemons:
            published_pid = discovered[1]
            logger.info(f"Sparing owner of published socket (PID {published_pid})")
            other_daemons = [pid for pid in other_daemons if pid != published_pid]

    other_daemons = _serving_only(other_daemons)
    other_daemons = _not_draining(other_daemons, pid_path)

    logger.debug(f"Found {len(other_daemons)} other daemon process(es)")

    # In container: stop every other daemon of THIS project root. Each pid is
    # re-proven by stop_verified_daemon, so without a project root nothing can
    # be proven ours and nothing is signalled (Plan 00466 N59).
    if in_container and other_daemons and project_root is None:
        logger.error(
            f"Container environment: {len(other_daemons)} other daemon process(es) found, "
            "but no project root to prove they are this project's; signalling none"
        )
    elif in_container and other_daemons and project_root is not None:
        logger.warning(
            f"Container environment: Killing {len(other_daemons)} other daemon process(es)"
        )
        for pid in other_daemons:
            logger.info(f"Killing daemon process {pid}")
            failure = _stop_peer_daemon(pid, project_root, logical_root)
            if failure is None:
                logger.info(f"Successfully killed daemon process {pid}")
            else:
                logger.error(f"Failed to kill daemon process {pid}: {failure}")

    # Outside container: Only clean up stale PID file (conservative)
    elif not in_container:
        logger.debug("Non-container environment: Using conservative cleanup")
        _remove_stale_pid_file(pid_path, socket_path)


def _remove_stale_pid_file(pid_path: Path, socket_path: Path | None) -> None:
    """Remove ``pid_path`` if it names no live process, under the start lock.

    A start writes its pid under that lock, so outside it a successor's file
    could go (Plan 00466 N204). Without a socket there is no lock to hold,
    and the file stays; a starting daemon overwrites it.
    """
    if socket_path is None:
        logger.debug("No socket path, so no start lock to hold; leaving %s", pid_path)
        return
    read = read_pid_file_text(pid_path)
    if read.unreadable is not None:
        logger.warning("Cannot read PID file %s: %s", pid_path, read.unreadable)
        return
    if read.text is None:
        return
    seen = read.text.rstrip("\n")
    if remove_stale_pid_file(pid_path, socket_path, seen):
        logger.info(f"Cleaned up stale PID file: {pid_path} ({seen!r})")
