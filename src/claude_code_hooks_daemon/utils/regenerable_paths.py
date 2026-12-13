"""Which ignored paths a worktree removal may destroy, because each is rebuilt on demand.

The list is ``branches.cleanup_after_merge.regenerable`` (Plan 00558 Task 3.1).
Entries are the ``git ls-files --others --ignored --directory`` form: relative to
the worktree root, a directory ending in ``/``.

Pattern dialect, a gitignore-style subset:

- A trailing ``/`` matches directories only (and so everything inside one).
- A pattern with no other ``/`` is a NAME: it matches a path segment at any depth.
- A pattern with a ``/`` (a leading one included) is anchored to the root, and
  each ``/``-separated segment is matched against one path segment.
- ``*`` and ``?`` never cross a ``/``.

:data:`NEVER_REGENERABLE` holds an agent's working notes, so no list may cover
it; the config load rejects one that does.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: The model default for ``branches.cleanup_after_merge.regenerable``.
DEFAULT_REGENERABLE_STORES: tuple[str, ...] = (
    "untracked/venv-*/",
    "untracked/qa/",
    "untracked/docs-qa/",
    "untracked/branch-inventory/",
    "untracked/daemon-*",
    "untracked/events-*",
    "untracked/.venv-bootstrap*",
    "untracked/lsp-venv/",
    "untracked/repair.log",
    "untracked/repair.txt",
    "untracked/.python-cmd-cache",
    "untracked/context-sidecar/",
    "untracked/logs/",
    "untracked/acceptance/",
    "untracked/spend-ledger/",
    # Reports the daemon's upgrade checks write into <project>/untracked/ in every mode (N776).
    "untracked/config-changes/",
    "untracked/truth-changes/",
    "/.coverage",
    "/.CLAUDE.md.pre-inject",
    ".claude/hooks-daemon/",
    "*.egg-info/",
    "__pycache__/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
)

#: The daemon's runtime state, rebuilt on its next start (N776). It lives in
#: ``<project>/untracked/`` only in self-install mode; a client's daemon keeps it
#: under ``.claude/hooks-daemon/untracked/``, so in a client these names are the
#: project's own files and are never treated as regenerable.
SELF_INSTALL_RUNTIME_STORES: tuple[str, ...] = (
    # init.sh's per-session daemon-down stop counters and their log.
    "untracked/.daemon-down-stops.*",
    # init.sh's hourly throttle for its exec-bit repair, under the daemon root.
    "untracked/.exec-bit-checked",
    "untracked/.protected-paths.snapshot",
    "untracked/bin/",
    "untracked/cleanup_status.json",
    # screen/build.sh rebuilds it from the committed screen/ source. A client's build lives
    # under .claude/hooks-daemon/untracked/, so there this name is the project's own.
    "untracked/screen-build/",
    # The contract-staleness SessionStart check recomputes a missing or unreadable cache.
    "untracked/contract_staleness_cache.json",
    "untracked/daemon.launch.lock",
    "untracked/relay-build/",
    "untracked/relay-repair/",
    # The Stop handler's event log (auto_continue_stop) and the per-session heartbeats
    # (thread_registry) are rebuilt on the daemon's next start. Like the per-agent cache
    # rows below they are written under ProjectContext.daemon_untracked_dir(), so a
    # worktree whose own hooks ran holds them (N880).
    # cache-sidecar/ is NOT rebuilt: its rows are spend-lever evidence (kept 90 days,
    # see daemon/paths.py). It is listed, as spend-ledger/ is in the default list, because
    # a merged worktree's copy is discardable, not because it can be regenerated.
    "untracked/cache-sidecar/",
    "untracked/stop-events.jsonl",
    "untracked/thread-registry/",
)

#: The scratch notes directory: always a blocker, whatever a project lists.
NEVER_REGENERABLE = "untracked/scratch/"

#: A plain file directly in ``untracked/``: a brief or a capture left beside the scratch
#: directory. One safe path segment (the archive's own entry-name rule), not hidden.
_LOOSE_UNTRACKED = re.compile(r"untracked/(?P<name>[A-Za-z0-9_+@~][A-Za-z0-9._+@~-]{0,99})")

#: ``untracked/`` names the sweep never judges, so never a loose file to archive.
_NEVER_LOOSE = frozenset({"scratch", "repos", "scratch-archive"})


def is_loose_untracked_file(entry: str) -> bool:
    """True for an ignored ``git ls-files --directory`` entry that is a plain top-level file.

    A directory (trailing ``/``), a path below ``untracked/`` and anything outside
    ``untracked/`` are not (:func:`is_loose_untracked_dir` takes the directory).
    """
    found = _LOOSE_UNTRACKED.fullmatch(entry)
    return found is not None and found.group("name") not in _NEVER_LOOSE


def is_loose_untracked_dir(entry: str) -> bool:
    """True for an ignored ``git ls-files --directory`` entry that is a top-level directory.

    One safe segment directly in ``untracked/``, ending ``/``, never one of the
    names the sweep leaves alone (``scratch``). Regenerable stores (venvs, build
    output) never reach this: they are filtered out of the ignored entries before
    it is asked, and an unlisted one stays a blocker as before (N851).
    """
    if not entry.endswith("/"):
        return False
    found = _LOOSE_UNTRACKED.fullmatch(entry.removesuffix("/"))
    return found is not None and found.group("name") not in _NEVER_LOOSE


def is_loose_untracked_entry(entry: str) -> bool:
    """True for a top-level plain file or directory of ``untracked/`` a merged worktree may archive."""
    return is_loose_untracked_file(entry) or is_loose_untracked_dir(entry)


#: Entries checked to prove a pattern list leaves the scratch directory alone.
_NEVER_REGENERABLE_PROBES = (NEVER_REGENERABLE, f"{NEVER_REGENERABLE}notes.md")


def _matches(entry_parts: Sequence[str], entry_is_dir: bool, pattern: str) -> bool:
    """Whether ``pattern`` matches the entry or any directory above it."""
    dir_only = pattern.endswith("/")
    body = pattern.strip("/")
    anchored = pattern.startswith("/") or "/" in body
    segments = body.split("/")
    for depth in range(1, len(entry_parts) + 1):
        is_dir = depth < len(entry_parts) or entry_is_dir
        if dir_only and not is_dir:
            continue
        if anchored:
            if depth == len(segments) and all(
                fnmatch.fnmatchcase(part, segment)
                for part, segment in zip(entry_parts[:depth], segments, strict=True)
            ):
                return True
        elif fnmatch.fnmatchcase(entry_parts[depth - 1], body):
            return True
    return False


def _composer_outputs(manifest_text: str | None) -> tuple[str, ...]:
    """Composer's install directories: ``config.vendor-dir`` and ``config.bin-dir``.

    Read from the committed ``composer.json``; anything absent, malformed or
    pointing outside the manifest's directory falls back to ``vendor`` and
    ``vendor/bin``.
    """
    config: object = {}
    if manifest_text is not None:
        try:
            document = json.loads(manifest_text)
        except ValueError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a malformed composer.json uses the default vendor and bin directories",
            )
            document = None
        if isinstance(document, dict):
            config = document.get("config", {})
    settings = config if isinstance(config, dict) else {}

    def setting(key: str, default: str) -> str:
        value = settings.get(key)
        if not isinstance(value, str):
            return default
        cleaned = value.strip().strip("/")
        if not cleaned or value.startswith("/") or ".." in cleaned.split("/"):
            return default
        return cleaned

    vendor = setting("vendor-dir", "vendor")
    return (f"{vendor}/", f"{setting('bin-dir', f'{vendor}/bin')}/")


def composer_bin_dir(manifest_text: str | None) -> str:
    """The manifest-relative Composer ``bin-dir`` (no trailing slash), default ``vendor/bin``."""
    return _composer_outputs(manifest_text)[1].rstrip("/")


#: Where Bundler checks a ``git:`` gem out as a real clone, below ``vendor/bundle/``.
BUNDLER_CLONE_PROBE = "ruby/*/bundler/gems/*/.git"


@dataclass(frozen=True)
class LockRegeneratedRule:
    """A package manager that rebuilds ``outputs`` from a manifest and its lock file."""

    manifest: str
    locks: tuple[str, ...]
    outputs: tuple[str, ...]
    #: Derives ``outputs`` from the committed manifest text, when it can move them.
    resolve_outputs: Callable[[str | None], tuple[str, ...]] | None = None
    #: Globs, relative to an output directory, of a git clone the manager can leave
    #: deeper than the generic two-level probe reaches (Bundler's ``git:`` gems).
    clone_probes: tuple[str, ...] = ()


#: One row per package manager; the single source for what a lock file regenerates.
LOCK_REGENERATED_RULES: tuple[LockRegeneratedRule, ...] = (
    LockRegeneratedRule(
        "composer.json", ("composer.lock",), ("vendor/", "vendor/bin/"), _composer_outputs
    ),
    LockRegeneratedRule(
        "package.json",
        ("package-lock.json", "yarn.lock", "pnpm-lock.yaml"),
        ("node_modules/",),
    ),
    LockRegeneratedRule(
        "Gemfile", ("Gemfile.lock",), ("vendor/bundle/",), clone_probes=(BUNDLER_CLONE_PROBE,)
    ),
    LockRegeneratedRule("Cargo.toml", ("Cargo.lock",), ("target/",)),
    LockRegeneratedRule("pyproject.toml", ("uv.lock", "poetry.lock"), (".venv/",)),
)


def lock_regenerated_dirs(
    committed: Collection[str], read_committed: Callable[[str], str | None]
) -> tuple[str, ...]:
    """Directories a committed manifest + lock pair lets its package manager rebuild.

    ``committed`` is every path in the branch's tree. A directory qualifies when
    its manifest and one lock sit together in the tree, it is not under
    :data:`NEVER_REGENERABLE`, and no committed file lies inside it (a tracked
    file is work, whatever the manager does). ``read_committed`` returns a
    committed file's text, or None.
    """
    tree = set(committed)
    occupied = _occupied_directories(tree)
    found: list[str] = []
    for path in sorted(tree):
        base, _, filename = path.rpartition("/")
        prefix = f"{base}/" if base else ""
        for rule in LOCK_REGENERATED_RULES:
            if filename != rule.manifest or not any(
                f"{prefix}{lock}" in tree for lock in rule.locks
            ):
                continue
            outputs = (
                rule.resolve_outputs(read_committed(path)) if rule.resolve_outputs else rule.outputs
            )
            for output in outputs:
                directory = f"{prefix}{output}"
                if (
                    directory not in found
                    and not under_any(directory, [NEVER_REGENERABLE])
                    and not NEVER_REGENERABLE.startswith(directory)
                    and directory not in occupied
                ):
                    found.append(directory)
    return tuple(found)


def clone_probe_globs(directory: str) -> tuple[str, ...]:
    """Extra clone-probe globs for a lock-regenerated ``directory`` (``sub/vendor/bundle/``).

    Taken from the rule whose output the directory ends with, so a manager whose
    clones sit deeper than the generic probe reaches is still checked.
    """
    return tuple(
        probe
        for rule in LOCK_REGENERATED_RULES
        if any(directory.endswith(output) for output in rule.outputs)
        for probe in rule.clone_probes
    )


def _occupied_directories(tree: Collection[str]) -> frozenset[str]:
    """Every directory (``a/``, ``a/b/``) that has a committed file somewhere inside it."""
    occupied: set[str] = set()
    for path in tree:
        parts = path.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            occupied.add("/".join(parts[:depth]) + "/")
    return frozenset(occupied)


def under_any(entry: str, directories: Iterable[str]) -> bool:
    """Whether ``entry`` is one of ``directories`` (each ending ``/``) or lies inside one."""
    return any(entry.startswith(directory) for directory in directories)


def is_regenerable(entry: str, patterns: Sequence[str]) -> bool:
    """Whether an ignored ``ls-files --directory`` entry lies under one of ``patterns``."""
    parts = entry.strip("/").split("/")
    return any(_matches(parts, entry.endswith("/"), pattern) for pattern in patterns)


def never_regenerable_violations(patterns: Sequence[str]) -> list[str]:
    """The patterns that would class :data:`NEVER_REGENERABLE` as regenerable."""
    return [
        pattern
        for pattern in patterns
        if any(is_regenerable(probe, [pattern]) for probe in _NEVER_REGENERABLE_PROBES)
    ]


__all__ = [
    "DEFAULT_REGENERABLE_STORES",
    "LOCK_REGENERATED_RULES",
    "NEVER_REGENERABLE",
    "SELF_INSTALL_RUNTIME_STORES",
    "LockRegeneratedRule",
    "clone_probe_globs",
    "is_loose_untracked_dir",
    "is_loose_untracked_entry",
    "is_loose_untracked_file",
    "is_regenerable",
    "lock_regenerated_dirs",
    "never_regenerable_violations",
    "under_any",
]
