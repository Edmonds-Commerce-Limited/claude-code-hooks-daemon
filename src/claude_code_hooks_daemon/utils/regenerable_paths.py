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
import posixpath
import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass

import yaml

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

COMPOSER_MANIFEST = "composer.json"
NPM_MANIFEST = "package.json"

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


def _parsed(text: str | None, parse: Callable[[str], object], name: str) -> dict[str, object]:
    """The mapping a committed settings file holds; empty when absent, malformed or no mapping."""
    if text is None:
        return {}
    try:
        document = parse(text)
    except (ValueError, yaml.YAMLError) as exc:
        log_and_continue(logger, exc, reason=f"a malformed {name} uses the manager's defaults")
        return {}
    return document if isinstance(document, dict) else {}


def _placed(value: object, default: str) -> str | None:
    """Where a setting puts the output: ``default`` when unset, None when not below the manifest.

    A manager that writes elsewhere does not write to its default place either, so a setting
    that leaves the directory names no output at all.
    """
    if not isinstance(value, str) or not value.strip():
        return default
    cleaned = posixpath.normpath(value.strip())
    if cleaned == "." or cleaned.startswith("/") or cleaned.split("/")[0] == "..":
        return None
    return cleaned


def _outputs(*places: str | None) -> tuple[str, ...]:
    """The named places as directories (``a/b/``)."""
    return tuple(f"{place}/" for place in places if place is not None)


def _composer_places(manifest_text: str | None) -> tuple[str | None, str | None]:
    """Composer's ``config.vendor-dir`` and ``config.bin-dir`` from ``composer.json``."""
    config = _parsed(manifest_text, json.loads, COMPOSER_MANIFEST).get("config")
    settings = config if isinstance(config, dict) else {}
    vendor = _placed(settings.get("vendor-dir"), "vendor")
    named = settings.get("bin-dir")
    if vendor is None and not named:
        return None, None
    return vendor, _placed(named, f"{vendor}/bin")


def composer_directories(manifest_text: str | None) -> tuple[str, str]:
    """The manifest-relative Composer ``(vendor-dir, bin-dir)``, no trailing slash.

    A place outside the manifest's directory is answered with the default one.
    """
    vendor, bin_dir = _composer_places(manifest_text)
    return vendor or "vendor", bin_dir or f"{vendor or 'vendor'}/bin"


def composer_bin_dir(manifest_text: str | None) -> str:
    """The manifest-relative Composer ``bin-dir`` (no trailing slash), default ``vendor/bin``."""
    return composer_directories(manifest_text)[1]


#: Where Bundler checks a ``git:`` gem out as a real clone, below ``vendor/bundle/``.
BUNDLER_CLONE_PROBE = "ruby/*/bundler/gems/*/.git"


@dataclass(frozen=True)
class ManifestPlace:
    """The directory of a manifest in the committed tree, for a rule that reads more there."""

    prefix: str
    tree: Collection[str]
    read_committed: Callable[[str], str | None]

    def text(self, name: str) -> str | None:
        """The text of the committed file ``name`` in this directory, or None."""
        path = f"{self.prefix}{name}"
        return self.read_committed(path) if path in self.tree else None


def _cargo_outputs(place: ManifestPlace) -> tuple[str, ...]:
    """Cargo's ``build.target-dir`` from ``.cargo/config.toml``, default ``target``."""
    # Python 3.11+ only, and `daemon/paths.py`, which must import on 3.10, loads this module.
    import tomllib

    settings = ".cargo/config.toml"
    build = _parsed(place.text(settings), tomllib.loads, settings).get("build")
    named = build.get("target-dir") if isinstance(build, dict) else None
    return _outputs(_placed(named, "target"))


def _bundler_outputs(place: ManifestPlace) -> tuple[str, ...]:
    """Bundler's ``BUNDLE_PATH`` from ``.bundle/config``, default ``vendor/bundle``."""
    settings = ".bundle/config"
    config = _parsed(place.text(settings), yaml.safe_load, settings)
    return _outputs(_placed(config.get("BUNDLE_PATH"), "vendor/bundle"))


def _segments_match(parts: Sequence[str], pattern: Sequence[str]) -> bool:
    """Whether path segments match a workspace glob; ``**`` stands for any number of them."""
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return any(_segments_match(parts[n:], pattern[1:]) for n in range(len(parts) + 1))
    return (
        bool(parts)
        and fnmatch.fnmatchcase(parts[0], pattern[0])
        and _segments_match(parts[1:], pattern[1:])
    )


def _node_outputs(place: ManifestPlace) -> tuple[str, ...]:
    """``node_modules`` of the lock's own package and of each workspace member it names.

    Members come from ``workspaces`` in ``package.json`` and ``packages`` in
    ``pnpm-workspace.yaml``; the root's lock pins them, so they have none themselves.
    """
    own = "node_modules/"
    named = _parsed(place.text(NPM_MANIFEST), json.loads, NPM_MANIFEST).get("workspaces")
    if isinstance(named, dict):
        named = named.get("packages")
    pnpm = "pnpm-workspace.yaml"
    more = _parsed(place.text(pnpm), yaml.safe_load, pnpm).get("packages")
    globs = [
        entry
        for listed in (named, more)
        if isinstance(listed, list)
        for entry in listed
        if isinstance(entry, str)
    ]
    if not globs:
        return (own,)
    wanted = [_glob_segments(entry) for entry in globs if not entry.startswith("!")]
    left_out = [_glob_segments(entry[1:]) for entry in globs if entry.startswith("!")]
    found = [own]
    for path in sorted(place.tree):
        if not path.startswith(place.prefix) or not path.endswith(f"/{NPM_MANIFEST}"):
            continue
        member = path[len(place.prefix) :].removesuffix(NPM_MANIFEST)
        parts = member.split("/")[:-1]
        if (
            parts
            and any(_segments_match(parts, glob) for glob in wanted)
            and not any(_segments_match(parts, glob) for glob in left_out)
        ):
            found.append(f"{member}{own}")
    return tuple(found)


def _glob_segments(entry: str) -> list[str]:
    return posixpath.normpath(entry).split("/")


@dataclass(frozen=True)
class LockRegeneratedRule:
    """A package manager that rebuilds ``outputs`` from a manifest and its lock file."""

    manifest: str
    locks: tuple[str, ...]
    outputs: tuple[str, ...]
    #: Derives the outputs from the manager's committed settings, when those can move them.
    resolve_outputs: Callable[[ManifestPlace], tuple[str, ...]] | None = None
    #: Globs, relative to an output directory, of a git clone the manager can leave
    #: deeper than the generic two-level probe reaches (Bundler's ``git:`` gems).
    clone_probes: tuple[str, ...] = ()


#: One row per package manager; the single source for what a lock file regenerates.
LOCK_REGENERATED_RULES: tuple[LockRegeneratedRule, ...] = (
    LockRegeneratedRule(
        COMPOSER_MANIFEST,
        ("composer.lock",),
        ("vendor/", "vendor/bin/"),
        lambda place: _outputs(*_composer_places(place.text(COMPOSER_MANIFEST))),
    ),
    LockRegeneratedRule(
        NPM_MANIFEST,
        ("package-lock.json", "yarn.lock", "pnpm-lock.yaml"),
        ("node_modules/",),
        _node_outputs,
    ),
    LockRegeneratedRule(
        "Gemfile",
        ("Gemfile.lock",),
        ("vendor/bundle/",),
        _bundler_outputs,
        clone_probes=(BUNDLER_CLONE_PROBE,),
    ),
    LockRegeneratedRule("Cargo.toml", ("Cargo.lock",), ("target/",), _cargo_outputs),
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
                rule.resolve_outputs(ManifestPlace(prefix, tree, read_committed))
                if rule.resolve_outputs
                else rule.outputs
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


def clone_probe_globs() -> tuple[str, ...]:
    """Every manager's extra globs for a clone deeper than the generic probe reaches.

    All of them for each directory: a manager's settings can put its output anywhere.
    """
    return tuple(probe for rule in LOCK_REGENERATED_RULES for probe in rule.clone_probes)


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
    "BUNDLER_CLONE_PROBE",
    "DEFAULT_REGENERABLE_STORES",
    "LOCK_REGENERATED_RULES",
    "NEVER_REGENERABLE",
    "LockRegeneratedRule",
    "ManifestPlace",
    "clone_probe_globs",
    "composer_bin_dir",
    "composer_directories",
    "is_loose_untracked_dir",
    "is_loose_untracked_entry",
    "is_loose_untracked_file",
    "is_regenerable",
    "lock_regenerated_dirs",
    "never_regenerable_violations",
    "under_any",
]
