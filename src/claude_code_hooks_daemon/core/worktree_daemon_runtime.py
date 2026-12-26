"""The regenerable files a self-install worktree may lose on removal (GitHub #1006).

Owner rule Q44: the daemon's runtime files in a worktree are regenerable and should never
exist; #1020 stops a worktree from making new ones. The coordinator names which entries
count, in a linked worktree of the daemon's own repository, one named entry at a time and
only on evidence: an unnamed store (a spend ledger, a repair note, an agent report) may be
the only copy of something.

Ruling B, directly under ``untracked/``: venvs (``venv-*``), locks, sockets, pid files, the
interpreter and exec-bit caches, ``bin/`` and ``docs-qa/``.

The N3 ruling, from three stuck release worktrees:

- lint and test caches: ``.mypy_cache/``, ``.pytest_cache/``, ``.ruff_cache/`` at the
  root, and any ``__pycache__/`` outside ``untracked/`` holding only compiled files;
- ``src/*.egg-info/``;
- ``.claude/hooks-daemon/`` holding only ``bin/hooks-daemon``, a link that resolves to
  the worktree's own tracked ``bin/hooks-daemon`` (removing the link never touches it);
- under ``untracked/``: ``lsp-venv``, ``relay-build``, ``qa``, ``logs``, the caches
  ``branch-inventory`` and ``sweep-cache``, the generated ``truth-changes``, the
  ``.venv-bootstrap-*`` log and result, ``events-*.location``, and the named cache and
  log files in :data:`_UNTRACKED_FILES`;
- ``untracked/tools/`` holding only downloaded ``shellcheck-*`` tools;
- ``untracked/lsp-venv`` as a link whose realpath is a direct ``untracked/venv-*`` child
  of the same worktree (R1; only the link goes);
- ``untracked/release-artifacts/`` holding ``github-release-body.md``, once the release
  its first line names is published on GitHub with that same body (trailing blanks
  aside), and otherwise only that release's assets
  with an equal GitHub sha256 digest (R2). This needs the network, and an answer it
  cannot get keeps the entry;
- ``untracked/agent-reports/`` whose every file is byte-identical to a blob already in
  ``origin/main`` or an ``origin/release/*`` line, so a saved copy exists;
- ``untracked/relay-repair/`` holding only ``<key>.log``, ``<key>.state``,
  ``repair.lock`` and ``state.lock``, while no process holds either lock (a non-blocking
  ``flock`` attempt on each, released at once, is how that is checked).

Named later, as the daemon makes each again by itself: ``branch-open-prs.json``,
``scratch-migration.json``, ``scratch-sessions.json`` and ``spend-offsets/``, directly under
``untracked/``. A record it cannot make again stays unnamed: ``cache-sidecar/`` (rows of the
spend ledger) and ``scratch-disposal-events.jsonl`` (what the cleanup deleted).

An entry is still kept, whatever its name, when it is a symlink, when it is a directory
holding a git repository anywhere beneath it (its commits may exist nowhere else), when
it is a socket a process still listens on, or when anything about it cannot be read.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.daemon.install_layout import is_self_install_mode
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, make_gh_runner

logger = logging.getLogger(__name__)

#: Judges one named entry: ``(worktree, target) -> regenerable``.
_Judge = Callable[[Path, Path], bool]

_UNTRACKED: Final[str] = "untracked"
#: An entry directly under ``untracked/`` splits into exactly these many path parts.
_DIRECT_CHILD_PARTS: Final[int] = 2
#: An entry one level below a store under ``untracked/``.
_GRANDCHILD_PARTS: Final[int] = 3
#: Directory names directly under ``untracked/`` (ruling B, then N3).
_UNTRACKED_DIRS: Final[tuple[str, ...]] = (
    "venv-*",
    "bin",
    "docs-qa",
    "lsp-venv",
    "relay-build",
    "qa",
    "logs",
    "branch-inventory",
    "sweep-cache",
    "spend-offsets",
    "truth-changes",
)
#: File names directly under ``untracked/`` (ruling B, then N3).
_UNTRACKED_FILES: Final[tuple[str, ...]] = (
    "*.lock",
    "*.pid",
    "*.sock",
    ".python-cmd-cache",
    ".exec-bit-checked",
    ".venv-bootstrap-*.log",
    ".venv-bootstrap-*.result",
    "events-*.location",
    "cleanup_status.json",
    ".protected-paths.snapshot",
    "stop-events.jsonl",
    "contract_staleness_cache.json",
    "gitignore_safety_cache.json",
    "version_check_cache.json",
    "reference-repos.json",
    "forge-settings.json",
    "secret_file_absence_told.sha256",
    "branch-open-prs.json",
    "scratch-migration.json",
    "scratch-sessions.json",
)
_SOCKET_GLOB: Final[str] = "*.sock"
#: Lint and test caches at the worktree root (N3).
_ROOT_CACHE_DIRS: Final[tuple[str, ...]] = (".mypy_cache", ".pytest_cache", ".ruff_cache")
_PYCACHE: Final[str] = "__pycache__"
_COMPILED_GLOB: Final[str] = "*.pyc"
_SRC: Final[str] = "src"
_EGG_INFO_GLOB: Final[str] = "*.egg-info"
_TOOLS: Final[str] = "tools"
_TOOL_GLOB: Final[str] = "shellcheck-*"
_RELEASE_ARTIFACTS: Final[str] = "release-artifacts"
_RELEASE_BODY: Final[str] = "github-release-body.md"
#: The first line of a release body names its release: ``# Release v3.80.11 - Title``.
_RELEASE_HEADING: Final[re.Pattern[str]] = re.compile(r"^# Release (v\d+\.\d+\.\d+)(?:\s|$)")
#: The longest release body compared; a longer file is kept unread past this.
_BODY_BYTES: Final[int] = 1 << 20
#: GitHub's asset digest form, and the read size when hashing a file to compare.
_SHA256_PREFIX: Final[str] = "sha256:"
_HASH_BLOCK: Final[int] = 1 << 16
#: ``untracked/lsp-venv`` may be a link, but only to a sibling ``venv-*`` (R1 ruling).
_LSP_VENV_ENTRY: Final[str] = "untracked/lsp-venv"
_VENV_GLOB: Final[str] = "venv-*"
#: Agent reports count once saved in a merged line: these refs' trees.
_AGENT_REPORTS: Final[str] = "agent-reports"
_MERGED_LINES: Final[tuple[str, ...]] = ("refs/remotes/origin/main", "refs/remotes/origin/release/")
#: ``ls-tree`` rows read ``<mode> <type> <object>\t<path>``.
_LS_TREE_OBJECT: Final[int] = 2
_RELAY_REPAIR: Final[str] = "relay-repair"
_RELAY_LOCKS: Final[frozenset[str]] = frozenset({"repair.lock", "state.lock"})
_RELAY_KEYED: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{16}\.(?:log|state)$")
#: The self-install shim directory, and the one link it may hold.
_SHIM_ENTRY: Final[str] = ".claude/hooks-daemon/"
_SHIM_BIN: Final[str] = "bin"
_SHIM_NAME: Final[str] = "hooks-daemon"
_SHIM_TARGET: Final[str] = "bin/hooks-daemon"
#: The kernel's table of bound Unix sockets, one per line, the path last (Linux).
_UNIX_SOCKET_TABLE: Path = Path("/proc/net/unix")
#: Its columns before the path: Num RefCount Protocol Flags Type St Inode.
_TABLE_PATH_COLUMN: Final[int] = 7
#: How long a listening daemon the table cannot see has to accept the fallback probe.
_SOCKET_PROBE_SECONDS: Final[float] = 0.5
_GIT_NAME: Final[str] = ".git"


def is_daemon_runtime(worktree: Path, entry: str) -> bool:
    """Whether ``entry`` (as ``git ls-files --directory`` lists it) is a named regenerable.

    ``entry`` is relative to ``worktree``; a directory ends in ``/``.
    """
    judge = _judge_for(entry)
    if judge is None or not is_self_install_mode(worktree):
        return False
    target = worktree / entry.rstrip("/")
    if target.is_symlink():
        return entry.rstrip("/") == _LSP_VENV_ENTRY and _venv_link(worktree, target)
    return judge(worktree, target)


def _judge_for(entry: str) -> _Judge | None:
    """The check a named entry must pass, or None when the entry is not named."""
    is_dir = entry.endswith("/")
    parts = entry.rstrip("/").split("/")
    if parts[0] == _UNTRACKED:
        return _judge_under_untracked(parts[1:], is_dir=is_dir)
    if not is_dir:
        return None
    if len(parts) == 1 and parts[0] in _ROOT_CACHE_DIRS:
        return _plain_dir
    if (
        len(parts) == _DIRECT_CHILD_PARTS
        and parts[0] == _SRC
        and fnmatchcase(parts[1], _EGG_INFO_GLOB)
    ):
        return _plain_dir
    if parts[-1] == _PYCACHE:
        return _compiled_only
    if entry == _SHIM_ENTRY:
        return _shim_only
    return None


def _judge_under_untracked(parts: list[str], *, is_dir: bool) -> _Judge | None:
    if len(parts) == _DIRECT_CHILD_PARTS and parts[0] == _TOOLS:
        return _plain_dir if is_dir and fnmatchcase(parts[1], _TOOL_GLOB) else None
    if len(parts) == _DIRECT_CHILD_PARTS and parts[0] == _RELEASE_ARTIFACTS:
        return _published_body if not is_dir and parts[1] == _RELEASE_BODY else None
    if len(parts) != 1:
        return None
    name = parts[0]
    if is_dir:
        if any(fnmatchcase(name, p) for p in _UNTRACKED_DIRS):
            return _plain_dir
        return {
            _TOOLS: _tools_only,
            _RELEASE_ARTIFACTS: _published_artifacts,
            _RELAY_REPAIR: _idle_relay_repair,
            _AGENT_REPORTS: _saved_reports,
        }.get(name)
    if not any(fnmatchcase(name, p) for p in _UNTRACKED_FILES):
        return None
    return _stale_socket if fnmatchcase(name, _SOCKET_GLOB) else _plain_file


def _plain_dir(_worktree: Path, target: Path) -> bool:
    return target.is_dir() and not _holds_repository(target)


def _plain_file(_worktree: Path, target: Path) -> bool:
    return target.is_file()


def _stale_socket(_worktree: Path, target: Path) -> bool:
    return not _listened_on(target)


def _children(directory: Path) -> list[os.DirEntry[str]] | None:
    """The entries of ``directory``, or None when it cannot be read."""
    try:
        with os.scandir(directory) as listing:
            return list(listing)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {directory} could not be read, so it is kept",
        )
        return None


def _is_real_file(child: os.DirEntry[str]) -> bool:
    return child.is_file(follow_symlinks=False)


def _compiled_only(_worktree: Path, target: Path) -> bool:
    """A ``__pycache__`` holding only compiled files, none of them a link."""
    children = _children(target)
    return children is not None and all(
        _is_real_file(c) and fnmatchcase(c.name, _COMPILED_GLOB) for c in children
    )


def _tools_only(_worktree: Path, target: Path) -> bool:
    """``untracked/tools/`` holding only downloaded ``shellcheck-*`` tools."""
    children = _children(target)
    if not children:
        return False
    return all(
        fnmatchcase(c.name, _TOOL_GLOB)
        and not c.is_symlink()
        and (_is_real_file(c) or _plain_dir(_worktree, Path(c.path)))
        for c in children
    )


def _published_artifacts(worktree: Path, target: Path) -> bool:
    """``untracked/release-artifacts/`` holding a published body and that release's assets.

    Every other file must be an asset of the release the body's heading names, with the
    same name and a GitHub sha256 digest equal to the file's own (R2 ruling).
    """
    children = _children(target)
    if children is None or not all(_is_real_file(c) for c in children):
        return False
    if _RELEASE_BODY not in {c.name for c in children}:
        return False
    assets = _body_release_assets(worktree, target / _RELEASE_BODY)
    if assets is None:
        return False
    return all(
        c.name == _RELEASE_BODY or assets.get(c.name) == _sha256_of(Path(c.path)) for c in children
    )


def _published_body(worktree: Path, body: Path) -> bool:
    """A release body that IS the body of the release its first line names."""
    return body.is_file() and _body_release_assets(worktree, body) is not None


def _body_release_assets(worktree: Path, body: Path) -> dict[str, str] | None:
    """The asset digests of the published release the body is, else None.

    The local body must equal the published one (trailing blanks aside): a body edited
    after publishing, waiting for ``gh release edit``, is the only copy of that edit.
    """
    try:
        with body.open("r", encoding="utf-8", errors="replace") as handle:
            local = handle.read(_BODY_BYTES + 1)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {body} could not be read, so it is kept",
        )
        return None
    named = _RELEASE_HEADING.match(local)
    if named is None or len(local) > _BODY_BYTES:
        return None
    release = _published_release(worktree, named.group(1))
    if release is None or _normalised(release.body) != _normalised(local):
        return None
    return release.assets


def _normalised(text: str) -> str:
    """``text`` with line endings unified and trailing blanks dropped, per line and at the end."""
    lines = text.replace("\r\n", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).rstrip()


def _sha256_of(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(_HASH_BLOCK), b""):
                digest.update(block)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {path} could not be hashed, so it is kept",
        )
        return None
    return f"{_SHA256_PREFIX}{digest.hexdigest()}"


@dataclass(frozen=True)
class _Release:
    """A published release: its body, and ``{asset name: "sha256:<hex>"}``."""

    body: str
    assets: dict[str, str]


def _published_release(worktree: Path, tag: str) -> _Release | None:
    """The published release ``tag``, else None.

    This needs the network (``gh release view``). A release that is missing, still a
    draft, or cannot be checked at all gives None, so the entry stays (fails closed).
    """
    run_gh = make_gh_runner(timeout=Timeout.GIT_CONTEXT, cwd=worktree)
    try:
        shown = run_gh(["release", "view", tag, "--json", "tagName,isDraft,body,assets"])
    except GhError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: release {tag} could not be checked, so it is kept",
        )
        return None
    try:
        release = json.loads(shown)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: release {tag} gave no JSON, so it is kept",
        )
        return None
    if not isinstance(release, dict) or release.get("tagName") != tag:
        return None
    if release.get("isDraft") is not False:
        return None
    assets = release.get("assets")
    body = release.get("body")
    if not isinstance(assets, list) or not isinstance(body, str):
        return None
    digests = {
        str(a.get("name")): str(a.get("digest"))
        for a in assets
        if isinstance(a, dict) and a.get("name") and a.get("digest")
    }
    return _Release(body=body, assets=digests)


def _venv_link(worktree: Path, link: Path) -> bool:
    """``untracked/lsp-venv`` as a link to a direct ``untracked/venv-*`` child (R1 ruling).

    Only the link is removed; a link anywhere else keeps the worktree.
    """
    resolved = Path(os.path.realpath(link))
    home = Path(os.path.realpath(worktree / _UNTRACKED))
    return (
        resolved.parent == home
        and fnmatchcase(resolved.name, _VENV_GLOB)
        and resolved.is_dir()
        and not resolved.is_symlink()
    )


def _saved_reports(worktree: Path, target: Path) -> bool:
    """``untracked/agent-reports/`` whose every file is saved in a merged line.

    A file counts as saved when a byte-identical blob (``git hash-object``) is in the
    tree of ``origin/main`` or an ``origin/release/*`` line. A directory or a link
    inside keeps it, as does anything git cannot answer.
    """
    children = _children(target)
    if not children or not all(_is_real_file(c) for c in children):
        return False
    merged = _merged_blobs(worktree)
    if merged is None:
        return False
    for child in children:
        hashed = run_git(worktree, "hash-object", "--", child.path, timeout=Timeout.GIT_CONTEXT)
        if hashed.returncode != 0 or hashed.stdout.strip() not in merged:
            return False
    return True


def _merged_blobs(worktree: Path) -> frozenset[str] | None:
    """Every blob in the trees of the merged lines, or None when git cannot list them."""
    lines = run_git(
        worktree, "for-each-ref", "--format=%(refname)", *_MERGED_LINES, timeout=Timeout.GIT_CONTEXT
    )
    if lines.returncode != 0:
        return None
    blobs: set[str] = set()
    for ref in lines.stdout.split():
        tree = run_git(worktree, "ls-tree", "-r", ref, timeout=Timeout.GIT_CONTEXT)
        if tree.returncode != 0:
            return None
        blobs.update(
            row.split("\t", 1)[0].split()[_LS_TREE_OBJECT]
            for row in tree.stdout.splitlines()
            if row
        )
    return frozenset(blobs)


def _idle_relay_repair(_worktree: Path, target: Path) -> bool:
    """``relay-repair/`` holding only its own files, with neither lock held."""
    children = _children(target)
    if children is None:
        return False
    for child in children:
        if not _is_real_file(child):
            return False
        if child.name not in _RELAY_LOCKS and not _RELAY_KEYED.match(child.name):
            return False
    return not any(_lock_held(Path(c.path)) for c in children if c.name in _RELAY_LOCKS)


def _lock_held(lock: Path) -> bool:
    """Whether a process holds ``lock`` (``flock``); a lock that cannot be tried is held.

    A non-blocking exclusive attempt on a read-only handle, released at once.
    """
    try:
        with lock.open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(handle, fcntl.LOCK_UN)
    except BlockingIOError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {lock} is held, so relay-repair is kept",
            level=logging.DEBUG,
        )
        return True
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {lock} could not be tried, so it is kept",
        )
        return True
    return False


def _shim_only(worktree: Path, target: Path) -> bool:
    """``.claude/hooks-daemon/`` holding only the link to the worktree's own wrapper.

    The link must resolve to the worktree's tracked ``bin/hooks-daemon``; a link out of
    the worktree, or anything else in the directory, keeps it.
    """
    top = _children(target)
    if top is None or [c.name for c in top] != [_SHIM_BIN] or top[0].is_symlink():
        return False
    if not top[0].is_dir(follow_symlinks=False):
        return False
    inner = _children(Path(top[0].path))
    if inner is None or [c.name for c in inner] != [_SHIM_NAME] or not inner[0].is_symlink():
        return False
    wrapper = worktree / _SHIM_TARGET
    if wrapper.is_symlink() or not wrapper.is_file():
        return False
    if os.path.realpath(inner[0].path) != os.path.realpath(wrapper):
        return False
    tracked = run_git(
        worktree, "ls-files", "--error-unmatch", "--", _SHIM_TARGET, timeout=Timeout.GIT_CONTEXT
    )
    return tracked.returncode == 0


def _holds_repository(root: Path) -> bool:
    """Whether a ``.git`` file or directory lies anywhere beneath ``root``.

    Links are not followed. A tree that cannot be fully read counts as holding one.
    """
    unreadable: list[OSError] = []
    for _dir, dirs, files in os.walk(root, onerror=unreadable.append):
        if _GIT_NAME in dirs or _GIT_NAME in files:
            return True
    if unreadable:
        log_and_continue(
            logger,
            unreadable[0],
            reason=f"worktree_daemon_runtime: {root} could not be fully read, so it is kept",
        )
        return True
    return False


def _listened_on(path: Path) -> bool:
    """Whether a process still holds the socket at ``path``.

    The kernel's table of bound Unix sockets answers first, with no connection: a
    connection reaches a live daemon as an empty request it logs a warning about. A
    miss there proves nothing (the table shows only this network namespace, and only
    the spelling the path was bound by), so a miss falls back to connecting, where
    only a refused connection proves nobody listens and every other answer is live.
    """
    if _in_socket_table(path):
        return True
    return _accepts_connection(path)


def _in_socket_table(path: Path) -> bool:
    try:
        table = _UNIX_SOCKET_TABLE.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: no socket table, so {path} is probed",
            level=logging.DEBUG,
        )
        return False
    spellings = {str(path), os.path.realpath(path)}
    rows = (line.split(maxsplit=_TABLE_PATH_COLUMN) for line in table.splitlines()[1:])
    return any(len(row) > _TABLE_PATH_COLUMN and row[-1] in spellings for row in rows)


def _accepts_connection(path: Path) -> bool:
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(_SOCKET_PROBE_SECONDS)
    try:
        probe.connect(str(path))
    except ConnectionRefusedError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: nothing listens on {path}, so it is stale",
            level=logging.DEBUG,
        )
        return False
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_daemon_runtime: {path} could not be probed, so it is kept",
        )
        return True
    finally:
        probe.close()
    return True
