"""Who created and who touched a branch, kept in the repository's own git config.

The creator record is three keys under ``branch.<name>``: ``hooksDaemonCreator``
(``<session_id>:<agent_id>``, the agent empty for the main thread),
``hooksDaemonCreated`` (unix time) and ``hooksDaemonRoute`` (how it was made:
``switch``, ``checkout``, ``branch``, ``worktree`` or ``worktree_create``). It is
written once, and never over an existing creator, so resetting a branch does not
claim it.

The touch record is the multi-valued ``hooksDaemonTouchedBy``: one identity per
session and agent that changed the branch. Each identity is added once per branch
per session, remembered in the session's spend-ledger state so later calls cost
no git at all. ``touched_branches`` reads it back for the stop guard (Plan 00558
Task 4.4).

Config is the store because it travels with the repository's branches across
every worktree and needs no file of ours to be in sync with ``refs/heads``.
"""

from __future__ import annotations

import logging
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.core.worktree_naming import is_worktree_create_name
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_branch_creation import (
    ROUTE_BRANCH,
    ROUTE_CHECKOUT,
    ROUTE_SETUP_WORKTREE,
    ROUTE_SWITCH,
    ROUTE_WORKTREE,
)
from claude_code_hooks_daemon.utils.git_config_write import GitConfigLockError, run_git_config_write
from claude_code_hooks_daemon.utils.git_repo import AGENT_BRANCH_PREFIX, branch_ref, run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout
from claude_code_hooks_daemon.utils.spend_ledger import read_state, state_path, write_state

logger = logging.getLogger(__name__)

CREATOR_KEY = "hooksDaemonCreator"
CREATED_KEY = "hooksDaemonCreated"
ROUTE_KEY = "hooksDaemonRoute"
TOUCHED_KEY = "hooksDaemonTouchedBy"

#: The route WorktreeCreate records; WorktreeRemove deletes only these branches.
WORKTREE_CREATE_ROUTE = "worktree_create"

#: The route of a branch an agent made through Claude Code's own isolation worktree: no
#: WorktreeCreate or git command of ours saw it made, so its first agent touch records it.
AGENT_WORKTREE_ROUTE = "agent_worktree"

#: Routes on which a creator record means the recording identity ran the creating command
#: (or owns Claude Code's isolation worktree); ``worktree_create`` is deliberately absent.
AGENT_MADE_ROUTES = frozenset(
    {
        AGENT_WORKTREE_ROUTE,
        ROUTE_SWITCH,
        ROUTE_CHECKOUT,
        ROUTE_BRANCH,
        ROUTE_WORKTREE,
        ROUTE_SETUP_WORKTREE,
    }
)

_REMOTE_REFS = "refs/remotes/"

#: The names Claude Code gives its isolation worktree branches (``agent-<id>[-<suffix>]``).
_AGENT_BRANCH_NAME = re.compile(r"agent-(?P<agent>[0-9a-f]+)(?:-[0-9a-z]+)?")

#: Spend-ledger state kind holding the branches already recorded this session.
_STATE_KIND = "branch-touch"
_SEEN = "seen"


@dataclass(frozen=True)
class _LockWait:
    """How long a config write waits out ``config.lock``: a base and a ceiling, in seconds."""

    base: float
    ceiling: float


#: The touch record runs on the guard path, so its lock wait is fixed and short.
_TOUCH_LOCK = _LockWait(base=Timeout.GIT_TOUCH_LOCK_WAIT, ceiling=Timeout.GIT_TOUCH_LOCK_WAIT)

#: Creator keys are written by WorktreeCreate, whose event budget is sized for this wait.
_CREATOR_LOCK = _LockWait(
    base=Timeout.GIT_CONFIG_LOCK_WAIT, ceiling=Timeout.GIT_CREATOR_LOCK_WAIT_MAX
)

#: ``git config`` exit status for "no such key" (any other non-zero is a failure).
_CONFIG_KEY_ABSENT = 1


def identity(session_id: str, agent_id: str | None) -> str:
    """The ``<session>:<agent>`` identity; the agent is empty on the main thread."""
    return f"{session_id}:{agent_id or ''}"


def _key(name: str, key: str) -> str:
    return f"branch.{name}.{key}"


def _get_all(repo: Path, name: str, key: str, timeout: float) -> list[str]:
    """Every value of ``branch.<name>.<key>``; raises RuntimeError when git fails."""
    result = run_git(repo, "config", "--get-all", _key(name, key), timeout=timeout)
    if result.returncode == _CONFIG_KEY_ABSENT:
        return []
    if result.returncode != 0:
        raise RuntimeError(
            f"git config --get-all {_key(name, key)} failed: {result.stderr.strip()}"
        )
    return [line for line in result.stdout.splitlines() if line]


def _set(
    repo: Path,
    name: str,
    key: str,
    value: str,
    timeout: float,
    *,
    lock: _LockWait,
    add: bool = False,
) -> bool:
    """Write one key, waiting out ``config.lock``; a failure is logged and reported as False."""
    args = ["--add"] if add else []
    try:
        result = run_git_config_write(
            repo,
            *args,
            _key(name, key),
            value,
            base_wait=lock.base,
            ceiling=lock.ceiling,
            timeout=timeout,
        )
    except GitConfigLockError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_records: {_key(name, key)} is left unwritten; a recorder "
            "never blocks the call it observes",
        )
        return False
    if result.returncode != 0:
        logger.warning(
            "branch_records: could not write %s in %s: %s",
            _key(name, key),
            repo,
            result.stderr.strip(),
        )
        return False
    return True


def write_creator(
    repo: Path,
    name: str,
    creator: str,
    route: str,
    *,
    now: float | None = None,
    timeout: float | None = None,
) -> bool:
    """Write the three creator keys unconditionally (three git config writes).

    For a caller that has just created ``name`` itself, such as WorktreeCreate;
    ``record_creation`` is the checked form. Each write waits for ``config.lock``
    for a load-scaled wait bounded by ``GIT_CREATOR_LOCK_WAIT_MAX`` and runs git
    on ``timeout`` (default: the load-scaled branch-metadata budget); the event
    budget is sized for both. Returns False when any write failed.
    """
    created = str(int(time.time() if now is None else now))
    git_timeout = branch_metadata_timeout() if timeout is None else timeout
    results = [
        _set(
            repo,
            name,
            key,
            value,
            git_timeout,
            lock=_CREATOR_LOCK,
        )
        for key, value in ((CREATOR_KEY, creator), (CREATED_KEY, created), (ROUTE_KEY, route))
    ]
    return all(results)


def _copies_remote_branch(repo: Path, name: str, start_point: str | None) -> bool:
    """Whether ``name`` was made from a remote-tracking ref, or shares a name the remote holds.

    The second case is the DWIM forms (``git switch foo``, ``git worktree add ../foo``),
    which pick up ``<remote>/foo`` with no start point named. A remote ref this clone's
    own push created (its oldest reflog entry is a push) is not a teammate's: a branch
    made and pushed in one command is still recorded. A remote ref with any other or no
    reflog origin, or an unreadable one, counts as a copy: it fails safe. Only a start
    point that names a remote-tracking ref directly is recognised (``origin/foo~0`` or
    ``@{u}`` is not); ``--remote-only`` judges only ``<remote>/<name>``, so a record on
    such a copy never reaches the teammate's remote branch.
    """
    if start_point is not None:
        full = run_git(repo, "rev-parse", "--symbolic-full-name", start_point)
        if full.returncode == 0 and full.stdout.strip().startswith(_REMOTE_REFS):
            return True
    remotes = run_git(repo, "for-each-ref", "--format=%(refname)", _REMOTE_REFS)
    if remotes.returncode != 0:
        return True
    matching = [ref for ref in remotes.stdout.splitlines() if ref.split("/", 3)[3:] == [name]]
    if not matching:
        return False
    created = _oldest_entry(repo, branch_ref(name))
    return created is None or any(not _pushed_since(repo, ref, created[0]) for ref in matching)


def clear_creator_on_remote_name(repo: Path, name: str) -> bool:
    """Drop the creator keys of ``name`` when a rename or copy put it on a remote's name.

    ``git branch -m/-c`` moves ``branch.<old>.*`` onto the new name, so a record
    would otherwise reach a teammate's remote branch of that name. Unlike
    ``record_creation``, no push-time exemption applies: worktrees share one clone's
    remote-tracking reflog, so a teammate's push cannot be told from this branch's own,
    and a worker cannot have made a branch under another name and pushed it as ``name``
    by the normal route. Any remote ref of that name, or an unreadable fact, clears.
    Returns True when keys were removed.
    """
    if run_git(repo, "show-ref", "--verify", "--quiet", branch_ref(name)).returncode != 0:
        return False
    if not _remote_holds(repo, name):
        return False
    cleared = [_unset(repo, name, key) for key in (CREATOR_KEY, CREATED_KEY, ROUTE_KEY)]
    return all(cleared)


def _remote_holds(repo: Path, name: str) -> bool:
    """Whether any remote-tracking ref is named ``name``; an unreadable listing says yes."""
    remotes = run_git(repo, "for-each-ref", "--format=%(refname)", _REMOTE_REFS)
    if remotes.returncode != 0:
        return True
    return any(ref.split("/", 3)[3:] == [name] for ref in remotes.stdout.splitlines())


def _unset(repo: Path, name: str, key: str) -> bool:
    """Remove one key; an absent key counts as removed, a failure is logged as False."""
    try:
        result = run_git_config_write(
            repo,
            "--unset-all",
            _key(name, key),
            base_wait=_CREATOR_LOCK.base,
            ceiling=_CREATOR_LOCK.ceiling,
            timeout=branch_metadata_timeout(),
        )
    except GitConfigLockError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_records: {_key(name, key)} is left in place; a recorder "
            "never blocks the call it observes",
        )
        return False
    if result.returncode not in (0, _CONFIG_KEY_ABSENT):
        logger.warning("branch_records: could not unset %s: %s", _key(name, key), result.stderr)
        return False
    return True


def _oldest_entry(repo: Path, ref: str) -> tuple[int, str] | None:
    """The oldest reflog entry of ``ref`` as (unix time, subject); None when unreadable."""
    log = run_git(repo, "reflog", "show", "--date=unix", "--format=%gd%x09%gs", ref, "--")
    lines = log.stdout.strip().splitlines() if log.returncode == 0 else []
    if not lines:
        return None
    selector, _, subject = lines[-1].partition("\t")
    stamp = selector.rpartition("@{")[2].rstrip("}")
    return (int(stamp), subject) if stamp.isdigit() else None


def _pushed_since(repo: Path, ref: str, created: int) -> bool:
    """Whether remote-tracking ``ref`` began with a push made no earlier than ``created``.

    Worktrees share one clone's remote-tracking reflog, so a push alone may be a
    teammate's from another worktree. Only a push at or after this branch's own creation
    (create, then push) makes the remote copy this branch's; a ref that existed first is
    a copy.
    """
    oldest = _oldest_entry(repo, ref)
    return oldest is not None and oldest[1].startswith("update by push") and oldest[0] >= created


def record_creation(
    repo: Path,
    name: str,
    *,
    session_id: str,
    agent_id: str | None,
    route: str,
    start_point: str | None = None,
    now: float | None = None,
) -> bool:
    """Record the creator of ``name`` once the ref is confirmed and nobody claims it.

    Returns True when the record was written. A missing ref, an existing creator, a
    git failure, or a local copy of a remote branch writes nothing (failures are logged):
    a copy of a teammate's work is not work this identity made (Plan 00665 A7).
    """
    exists = run_git(repo, "show-ref", "--verify", "--quiet", branch_ref(name))
    if exists.returncode != 0:
        return False
    if _copies_remote_branch(repo, name, start_point):
        return False
    try:
        if _get_all(repo, name, CREATOR_KEY, Timeout.GIT_CONTEXT):
            return False
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_records: the creator of {name} is left unrecorded; a recorder "
            "never blocks the call it observes",
        )
        return False
    return write_creator(repo, name, identity(session_id, agent_id), route, now=now)


def creator_route(repo: Path, name: str, *, timeout: float = Timeout.GIT_CONTEXT) -> str | None:
    """The recorded creation route of ``name``; None when no record exists.

    Raises:
        RuntimeError: git could not read the config.
    """
    values = _get_all(repo, name, ROUTE_KEY, timeout)
    return values[-1] if values else None


def branch_identities(
    repo: Path, name: str, *, timeout: float = Timeout.GIT_CONTEXT
) -> frozenset[str]:
    """Every identity on ``name``'s creator and touch records (Plan 00620 independence check).

    Raises:
        RuntimeError: git could not read the config; never read as "no identities".
    """
    creators = _get_all(repo, name, CREATOR_KEY, timeout)
    touched = _get_all(repo, name, TOUCHED_KEY, timeout)
    return frozenset((*creators, *touched))


def _isolation_branch_of(branch: str, agent_id: str) -> bool:
    """Whether ``branch`` is the isolation branch Claude Code made for this agent.

    Touching is not making: an agent that touches another agent's branch must not become
    its creator, or the record would name a session that never made the work and give that
    seat a removal request the real maker's record should decide (Plan 00665 A7).
    """
    match = _AGENT_BRANCH_NAME.fullmatch(branch)
    return match is not None and match.group("agent") == agent_id


def has_creator_record(repo: Path, name: str, *, timeout: float = Timeout.GIT_CONTEXT) -> bool:
    """Whether ``name`` has a creator record.

    Raises:
        RuntimeError: git could not read the config; never read as "no record".
    """
    return bool(_get_all(repo, name, CREATOR_KEY, timeout))


def _names_an_agent(value: str) -> bool:
    """Whether a creator identity names a sub-agent; only ``<session>:`` is the main thread.

    Fails closed: a value of any other shape (no ``:``, a hand-set or corrupted record) is
    an unrecognised identity and counts as an agent, as every record once did.
    """
    session, separator, agent = value.rpartition(":")
    return not (separator and session and not agent)


def agent_creator(repo: Path, name: str, *, timeout: float = Timeout.GIT_CONTEXT) -> str | None:
    """The sub-agent identity on ``name``'s creator record; None for none or a main-thread one.

    The touch recorder writes a main-thread creator (``<session>:``) for every branch the
    main thread makes, so a creator record alone never makes an agent branch (GitHub #1005).

    Raises:
        RuntimeError: git could not read the config; never read as "no agent".
    """
    return next(
        (value for value in _get_all(repo, name, CREATOR_KEY, timeout) if _names_an_agent(value)),
        None,
    )


def is_agent_branch(repo: Path, name: str, *, timeout: float = Timeout.GIT_CONTEXT) -> bool:
    """Whether ``name`` is an agent branch: a sub-agent creator, or the harness's ``agent-*`` name.

    Raises:
        RuntimeError: git could not read the config.
    """
    return (
        name.startswith(AGENT_BRANCH_PREFIX)
        or agent_creator(repo, name, timeout=timeout) is not None
    )


def is_agent_branch_fail_closed(repo: Path, name: str) -> bool:
    """Whether ``name`` is an agent branch; an unreadable creator record counts as one.

    An agent branch is removed by the no-value vote, so treating an unreadable record
    as an agent only ever sends a branch to the vote, never to a delete.
    """
    try:
        return is_agent_branch(repo, name)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_records: the creator record of {name} is unreadable, so it is "
            "treated as an agent branch (an unproven branch is never deleted)",
        )
        return True


def agent_remote_copy_refusal(repo: Path, name: str) -> str | None:
    """Why a LOCAL delete of the UNMERGED branch ``name`` is refused, or None when it may go.

    The caller has already found ``name`` not merged into a protected line. An agent
    branch with a remote copy ends in no state once its local copy goes: the creator and
    touch records are deleted with it and the remote copy is an unrecorded orphan (Plan
    00665 A3). The no-value vote is the route. Fails closed: an unreadable record or
    remote listing refuses.
    """
    if not is_agent_branch_fail_closed(repo, name) or not _remote_holds(repo, name):
        return None
    request = daemon_cli_command_for_docs(
        "branch-reject", "request", shlex.quote(name), REASONS_ARGUMENT
    )
    return (
        f"{name} is an agent branch that is not merged into a protected line and has a "
        "remote copy (or the remote copy could not be ruled out); deleting only the local "
        "branch would leave that copy with no record. Send it for the no-value vote: "
        f"`{request}`"
    )


def creator_names_session(
    repo: Path, name: str, session_id: str, *, timeout: float = Timeout.GIT_CONTEXT
) -> bool:
    """Whether a creator record of ``name`` names this seat or one of its sub-agents.

    The seat is the session; its sub-agents carry the same session in their identity
    (``<session>:<agent>``). An empty ``session_id`` names nobody.

    Raises:
        RuntimeError: git could not read the config.
    """
    if not session_id:
        return False
    prefix = f"{session_id}:"
    return any(value.startswith(prefix) for value in _get_all(repo, name, CREATOR_KEY, timeout))


def creator_is_agent(
    repo: Path,
    name: str,
    session_id: str,
    agent_id: str,
    *,
    timeout: float = Timeout.GIT_CONTEXT,
) -> bool:
    """Whether this exact agent made ``name`` itself, by the creator and route records.

    The creator must equal ``<session>:<agent>`` and the route must be one this agent
    runs itself. A main-thread creator (``<session>:``), a sibling's, and a WorktreeCreate
    branch (route ``worktree_create``, whose creator touch-rebinding may have moved to
    the agent) do not qualify.

    Raises:
        RuntimeError: git could not read the config.
    """
    if not session_id or not agent_id:
        return False
    if identity(session_id, agent_id) not in _get_all(repo, name, CREATOR_KEY, timeout):
        return False
    return creator_route(repo, name, timeout=timeout) in AGENT_MADE_ROUTES


def worktree_branch_deletable(
    repo: Path, name: str, *, timeout: float = Timeout.GIT_CONTEXT
) -> bool:
    """Whether WorktreeRemove may delete ``name`` (when merged) as its own branch.

    The creator record decides: route ``worktree_create`` is eligible, any other
    route is not. Only a branch with no record at all falls back to the
    ``<slug>-<8 hex>`` name shape. An unreadable record is not eligible.
    """
    try:
        route = creator_route(repo, name, timeout=timeout)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_records: {name} is kept because its creator record is "
            "unreadable; an unproven branch is never deleted",
        )
        return False
    if route is None:
        return is_worktree_create_name(name)
    return route == WORKTREE_CREATE_ROUTE


def record_touch(
    repo: Path,
    branch: str,
    *,
    session_id: str,
    agent_id: str | None,
    untracked: Path,
) -> bool:
    """Add this identity to ``branch``'s touch record, once per session state.

    A call with an agent touching a WorktreeCreate branch (route ``worktree_create``)
    whose creator is this session's main thread (``<session>:``) rebinds the creator to
    the agent: that worktree was made in the main context for the agent. A main-thread
    branch made any other way keeps its creator, so a sub-agent's touch never turns it
    into an agent branch (GitHub #1005). An agent touching an ``agent-<id>`` branch that has no creator record
    at all (Claude Code made its isolation worktree itself) becomes its creator, route
    ``agent_worktree``. Returns whether the identity is on the record; every git failure
    is logged and reported as False.
    """
    who = identity(session_id, agent_id)
    path = state_path(untracked, session_id, _STATE_KIND, who)
    state = read_state(path)
    seen = state.get(_SEEN)
    seen_list: list[str] = [str(item) for item in seen] if isinstance(seen, list) else []
    marker = f"{repo.resolve()}\0{branch}"
    if marker in seen_list:
        return True
    try:
        touched = _get_all(repo, branch, TOUCHED_KEY, Timeout.GIT_CONTEXT)
        creators = _get_all(repo, branch, CREATOR_KEY, Timeout.GIT_CONTEXT) if agent_id else []
        main_made = creators == [identity(session_id, None)]
        rebind = main_made and creator_route(repo, branch) == WORKTREE_CREATE_ROUTE
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_records: the touch of {branch} is left unrecorded; a recorder "
            "never blocks the call it observes",
        )
        return False
    if who not in touched and not _set(
        repo, branch, TOUCHED_KEY, who, Timeout.GIT_CONTEXT, lock=_TOUCH_LOCK, add=True
    ):
        return False
    if rebind:
        _set(repo, branch, CREATOR_KEY, who, Timeout.GIT_CONTEXT, lock=_TOUCH_LOCK)
    elif agent_id and not creators and _isolation_branch_of(branch, agent_id):
        write_creator(repo, branch, who, AGENT_WORKTREE_ROUTE)
    write_state(path, {**state, _SEEN: [*seen_list, marker]})
    return True


def _touch_values(repo: Path, timeout: float) -> list[tuple[str, str]]:
    """Every ``(branch, identity)`` pair on a touch record; RuntimeError when git fails."""
    pattern = rf"^branch\..*\.{TOUCHED_KEY.lower()}$"
    result = run_git(repo, "config", "--get-regexp", pattern, timeout=timeout)
    if result.returncode == _CONFIG_KEY_ABSENT:
        return []
    if result.returncode != 0:
        raise RuntimeError(f"git config --get-regexp failed: {result.stderr.strip()}")
    prefix, suffix = "branch.", f".{TOUCHED_KEY.lower()}"
    pairs: list[tuple[str, str]] = []
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key.startswith(prefix) and key.endswith(suffix):
            pairs.append((key[len(prefix) : -len(suffix)], value))
    return pairs


def touched_branches(repo: Path, session_id: str, agent_id: str | None) -> list[str]:
    """The branches of ``repo`` whose touch record holds this identity, sorted.

    Raises:
        RuntimeError: git could not read the config.
    """
    who = identity(session_id, agent_id)
    return sorted(
        {name for name, value in _touch_values(repo, Timeout.GIT_CONTEXT) if value == who}
    )


def touched_by_session(
    repo: Path, session_id: str, *, timeout: float = Timeout.GIT_CONTEXT
) -> dict[str, set[str]]:
    """Each branch this session touched, with the agent ids that touched it.

    The main thread is the empty agent id.

    Raises:
        RuntimeError: git could not read the config.
    """
    prefix = f"{session_id}:"
    touched: dict[str, set[str]] = {}
    for name, value in _touch_values(repo, timeout):
        if value.startswith(prefix):
            touched.setdefault(name, set()).add(value[len(prefix) :])
    return touched
