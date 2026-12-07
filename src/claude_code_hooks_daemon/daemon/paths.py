"""
Path management for daemon Unix socket and PID files.

Generates unique socket and PID file paths based on project directory,
enabling multi-project daemon isolation.

SECURITY: All runtime files stored in daemon's untracked directory,
not /tmp, to prevent security vulnerabilities.
"""

import argparse
import contextlib
import datetime
import functools
import hashlib
import importlib.util
import json
import logging
import os
import platform
import re
import shutil
import socket
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

if __name__ == "__main__":
    # Run as a script, the first 3.10+ construct below (`functools.cache`, `str | Path`)
    # fails at import with a traceback on an older interpreter; refuse first, in one line.
    # A deployed tree always carries the sibling; a lone copy of this file (a
    # relocated resolver, a test fixture) has nothing to check against and runs as before.
    import runpy

    _floor = Path(__file__).resolve().parent.parent / "python_floor.py"
    if _floor.is_file():
        runpy.run_path(str(_floor))["require_min_python"]("daemon/paths.py")

logger = logging.getLogger(__name__)

# AF_UNIX socket path limit (108 bytes on Linux, 104 bytes on macOS)
# Use conservative limit for cross-platform compatibility
_UNIX_SOCKET_PATH_LIMIT = 104


def _over_socket_limit(path: Path | str) -> bool:
    """``path`` cannot be bound: the kernel limit counts BYTES, not characters."""
    return len(os.fsencode(str(path))) > _UNIX_SOCKET_PATH_LIMIT


# Stable last-resort hostname used when neither $HOSTNAME nor the OS hostname
# is available. "localhost" degrades runtime-file isolation to the same
# behaviour as a single unsuffixed daemon — which is correct for a host that
# cannot identify itself — while remaining DETERMINISTIC across calls/processes.
_HOSTNAME_FALLBACK = "localhost"


@functools.cache
def _resolve_hostname_from_env(env_hostname: str) -> str:
    """Resolve a STABLE hostname, trying sources in series.

    Order:
      1. ``env_hostname`` — the caller-provided ``$HOSTNAME`` value, stripped.
      2. ``socket.gethostname()`` — the OS hostname. ``$HOSTNAME`` is a
         bash-on-Linux convenience variable that is unset on macOS (zsh) and
         many minimal containers / CI images; the OS hostname is available
         there and is what the bash forwarder's ``hostname`` command also
         returns, so the two agree.
      3. ``_HOSTNAME_FALLBACK`` — a stable constant, only if both above are
         empty.

    Memoised on ``env_hostname`` so every runtime-file path (socket, PID, log,
    discovery) computed within one process agrees. This is the fix for the
    macOS bug where a ``time.time()`` fallback produced a DIFFERENT suffix on
    every call, so ``start``/``status``/``stop`` each looked for a different
    socket. Pure function of its argument (plus the process-stable OS
    hostname), so caching is safe; tests clear it via ``cache_clear()``.
    """
    candidate = env_hostname.strip()
    if candidate:
        return candidate
    with contextlib.suppress(OSError):
        os_hostname = socket.gethostname().strip()
        if os_hostname:
            return os_hostname
    return _HOSTNAME_FALLBACK


def resolve_hostname() -> str:
    """Return the stable hostname for this environment (single DRY entry point).

    Every site that needs "what host am I" — runtime-file suffix, bug-report
    diagnostics, etc. — MUST call this so the Python daemon and the bash
    forwarders (``init.sh``) compute the SAME value. See
    :func:`_resolve_hostname_from_env` for the resolution order.

    NOTE: the multi-host NFS fail-fast in :func:`_cli_resolve_venv` deliberately
    does NOT use this helper — it asks the different question "did the operator
    EXPLICITLY pin ``$HOSTNAME``" and must see the raw env var, not a resolved
    fallback.
    """
    return _resolve_hostname_from_env(os.environ.get("HOSTNAME", ""))


def _get_hostname_suffix() -> str:
    """
    Get hostname-based suffix for runtime files.

    Resolves a STABLE hostname via :func:`resolve_hostname` (``$HOSTNAME`` →
    OS hostname → constant) and returns it as a filesystem-safe suffix. Never
    uses a time-based hash — see :func:`_resolve_hostname_from_env`.

    Returns:
        "-{sanitized-hostname}"

    Example:
        HOSTNAME="laptop" -> "-laptop"
        HOSTNAME="506355bfbc76" -> "-506355bfbc76"
        HOSTNAME="My-Server" -> "-my-server"
        No HOSTNAME -> "-{os-hostname}" (e.g. "-work.local"), or "-localhost"
    """
    # Sanitize hostname for filesystem safety: lowercase, no spaces
    sanitized = resolve_hostname().lower().replace(" ", "-")
    return f"-{sanitized}"


# Plan 00100 Task 3.0.5: filesystem-safe chars for the project path slug.
# Anything outside this alphabet is stripped after path-separator substitution.
_SLUG_SAFE_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
# Slug is truncated to this total length; longer paths get ``36 + "-" + 4-hex`` = 41.
_SLUG_MAX_LEN = 40
_SLUG_TRUNCATED_PREFIX_LEN = 36
_SLUG_TRUNCATED_HASH_LEN = 4

# Plan 00104 Phase 7 Task 7.1: detect hostname-suffixed venvs of the form
# ``venv-[<slug>-]py{MM}-{hex}-<hostname>``. Used by the multi-host NFS
# fail-fast check in ``_cli_resolve_venv`` — when ``HOSTNAME`` is unset and
# two or more such siblings share a fingerprint, the resolver cannot
# disambiguate without operator input.
_HOSTNAME_SUFFIX_VENV_PATTERN = re.compile(r"^venv-(?:.+-)?py\d+-[a-f0-9]+-(.+)$")

# Plan 00313: parses a venv-* directory NAME (not path) into its embedded
# project-root slug, matching the ``venv-<slug>-py{MM}-{hex}[-<hostname>]``
# convention produced by :func:`python_venv_fingerprint`/:func:`get_venv_path`.
# The slug group is greedy so backtracking finds the RIGHTMOST occurrence of
# the ``-py\d+-[hex]`` tail — required because the slug itself may contain
# hyphens (see :func:`project_path_slug`). A legacy un-slugged name
# (``venv-py311-<hex>``) matches with an empty/absent slug group.
_VENV_NAME_SLUG_PATTERN = re.compile(r"^venv-(?:(?P<slug>.+)-)?py\d+-[a-f0-9]+(?:-(?P<host>.+))?$")


def project_path_slug(root: str | Path) -> str:
    """Return a filesystem-safe slug derived from the project root path.

    Purpose: distinguish venvs for the same Python interpreter viewed from
    different project roots. The same image may be opened as both a host
    (``/home/dev/proj``) and a container (``/workspace``); the Python
    fingerprint alone matches but each view needs its own venv.

    Algorithm:
        1. Resolve to absolute path, coerce to string.
        2. Strip leading ``/``; replace remaining ``/`` with ``_``.
        3. Remove any character not in ``[A-Za-z0-9_-]``.
        4. If length > 40: keep first 36 chars + ``-`` + 4-hex md5 suffix
           computed on the full original absolute path (deterministic
           disambiguator for pathological paths sharing a long common prefix).

    Examples::

        project_path_slug("/workspace")         -> "workspace"
        project_path_slug("/home/user/proj")    -> "home_user_proj"
        project_path_slug("/a/b/c/.../very/long") -> 36 chars + "-" + 4 hex

    MD5 is used for a short path-identifier only (``usedforsecurity=False``).
    """
    abs_path = str(Path(root).resolve())
    stripped = abs_path.lstrip("/")
    if not stripped:
        stripped = "root"
    replaced = stripped.replace("/", "_")
    safe = "".join(ch for ch in replaced if ch in _SLUG_SAFE_CHARS)
    if not safe:
        safe = "root"
    if len(safe) > _SLUG_MAX_LEN:
        suffix = hashlib.md5(abs_path.encode("utf-8"), usedforsecurity=False).hexdigest()[
            :_SLUG_TRUNCATED_HASH_LEN
        ]
        safe = safe[:_SLUG_TRUNCATED_PREFIX_LEN] + "-" + suffix
    return safe


def python_venv_fingerprint(root: str | Path | None = None) -> str:
    """Return a stable per-Python-environment fingerprint for venv keying.

    Components hashed (separator ``|``):
    - ``sys.version`` (catches patch version + build-tag differences)
    - ``sys.base_prefix`` (distinguishes pyenv vs distro vs other installs)
    - ``platform.machine()`` (distinguishes architectures cross-mounted)

    ``sys.base_prefix`` is deliberately used in place of ``sys.executable``
    so that the fingerprint is stable whether computed from the system
    Python (during fresh install, before a venv exists) or from the venv
    Python (once the daemon is running). Both share the same base prefix
    (``/usr``, ``/home/user/.pyenv/versions/3.11.5``, etc.).

    Concurrent containers from the same image produce the same fingerprint
    and share one venv. Distinct Pythons (pyenv vs distro, different minor
    versions, different arches) produce distinct fingerprints and get
    distinct venvs.

    When ``root`` is provided, the project path slug (see
    :func:`project_path_slug`) is prepended to disambiguate host-vs-container
    views of the same Python interpreter on the same filesystem.

    Format (no root):   ``py{MM}-{8-hex}``           e.g. ``py311-2fa8b3c1``
    Format (with root): ``{slug}-py{MM}-{8-hex}``    e.g. ``workspace-py311-2fa8b3c1``

    MD5 is used for short path-identifier purposes only (``usedforsecurity=False``).
    """
    parts = f"{sys.version}|{sys.base_prefix}|{platform.machine()}"
    digest = hashlib.md5(parts.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    py_fp = f"py{sys.version_info.major}{sys.version_info.minor}-{digest}"
    if root is None:
        return py_fp
    return f"{project_path_slug(root)}-{py_fp}"


_FINGERPRINT_TAG_RE = re.compile(r"(?:^|-)py(\d)(\d+)-[0-9a-f]{8}$")


def fingerprint_major_minor(fingerprint: str) -> tuple[int, int] | None:
    """The ``major.minor`` encoded in a venv fingerprint's ``py{MM}`` tag, or ``None``.

    ``py313-956ed987`` and ``workspace-py313-956ed987`` both give ``(3, 13)``.
    """
    match = _FINGERPRINT_TAG_RE.search(fingerprint)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def _parse_venv_dir_slug(venv_dir_name: str) -> str | None:
    """Return the project-root slug embedded in a ``venv-*`` directory name.

    Returns:
        - The slug string for a slug-carrying name
          (``venv-<slug>-py{MM}-{hex}``, with an optional trailing
          ``-<hostname>`` suffix).
        - ``None`` when the name carries no slug — either a legacy
          un-slugged name (``venv-py311-<hex>``) or a name that does not
          match the ``venv-*`` fingerprint convention at all.

    Parses from the RIGHT via :data:`_VENV_NAME_SLUG_PATTERN`: the
    interpreter-fingerprint tail (``-py\\d+-[0-9a-f]+``) anchors the match,
    because the slug itself may legitimately contain hyphens (see
    :func:`project_path_slug`).
    """
    match = _VENV_NAME_SLUG_PATTERN.match(venv_dir_name)
    if match is None:
        return None
    return match.group("slug")


def _venv_slug_eligible(venv_dir: Path, current_slug: str) -> tuple[bool, str | None]:
    """Return ``(eligible, skip_reason)`` for a scanned/metadata ``venv-*`` candidate.

    Plan 00313: a slug-carrying venv (``venv-<slug>-py{MM}-{hex}[-<host>]``)
    is eligible for reuse ONLY when its embedded slug equals
    ``project_path_slug`` of the root currently resolving it — otherwise a
    host-level invocation can reuse a container-built venv (or vice versa)
    whose Python fingerprint tail happens to still resolve on this view, but
    whose editable-install ``.pth`` points at a path that does not exist
    here. A legacy un-slugged name has no slug to check and is always
    eligible on this axis.

    ``skip_reason`` is ``None`` when eligible, otherwise a diagnostic line
    naming the mismatch for the caller to log.
    """
    slug = _parse_venv_dir_slug(venv_dir.name)
    if slug is None or slug == current_slug:
        return True, None
    return (
        False,
        f"skipped {venv_dir.name}: slug '{slug}' does not match current root slug '{current_slug}'",
    )


# ----------------------------------------------------------------------
# Plan 00100 Phase 3: atomic metadata persistence lives in a sibling module
# (``metadata.py``) because ``paths.py`` is invoked as a bare script at
# install time with the host's stdlib-only ``python3``. Pulling Pydantic
# in here would break that guarantee — so the schema, persistence and
# lock-hash helpers all live in ``metadata.py`` and are imported only by
# callers that run under the daemon venv.
#
# The two ``_stdlib`` helpers below (``_read_venv_metadata_stdlib`` and
# ``_compute_project_lock_hash_stdlib``) exist solely so that
# ``resolve_existing_venv_python_with_diagnostics`` — which runs under
# bare-stdlib ``python3`` at install time — can perform metadata-driven
# resolution without touching Pydantic. They mirror the schema-field
# names and hash algorithm from ``metadata.py`` byte-for-byte; any change
# to ``metadata.DaemonVenvMetadata`` or ``metadata.compute_project_lock_hash``
# MUST be reflected here.
# ----------------------------------------------------------------------

_DAEMON_METADATA_FILENAME = ".daemon-metadata.json"
_PYPROJECT_FILENAME = "pyproject.toml"
_UV_LOCK_FILENAME = "uv.lock"
_UV_LOCK_ABSENT_MARKER = b"\x00no-uv-lock\x00"
_REQUIRED_METADATA_KEYS = ("python_path", "lock_hash")

# Plan 00099 v3.1.1 wrote ``.daemon-version`` into every provisioned venv as
# a simple upgrade marker. Plan 00100 Phase 3 supersedes that stamp with the
# richer ``.daemon-metadata.json`` (Pydantic-validated, lock-hash-indexed).
# A venv that still carries the legacy stamp but lacks the new metadata file
# is a pre-Phase-3 leftover — returning it from the resolver would hand the
# daemon a venv whose dependency state is unknown relative to the current
# pyproject.toml/uv.lock. Task 3.5 refuses those venvs so the next
# ``ensure_venv`` cycle rebuilds cleanly; Task 3.9 adds eager removal.
_LEGACY_DAEMON_VERSION_STAMP = ".daemon-version"


def _read_venv_metadata_stdlib(venv_dir: Path) -> dict[str, str] | None:
    """Stdlib-only reader for ``.daemon-metadata.json``.

    Returns the parsed dict if the file exists, parses as valid JSON, is a
    dict, and contains both ``python_path`` and ``lock_hash`` keys with
    string values. Any deviation collapses to ``None`` — callers treat
    ``None`` as "no usable metadata, skip this venv".

    Never raises. Mirrors the permissive contract of
    :func:`metadata.read_daemon_metadata` but without Pydantic.
    """
    candidate = venv_dir / _DAEMON_METADATA_FILENAME
    if not candidate.is_file():
        return None
    try:
        raw = candidate.read_text()
    except OSError:
        return None
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    for key in _REQUIRED_METADATA_KEYS:
        value = data.get(key)
        if not isinstance(value, str) or not value:
            return None
    return data


# Plan 00100 Task 3.6 / Plan 00110 Task 4.6: hard minimum interpreter floor
# the daemon supports. The bash counterpart lives in
# ``scripts/lib/python_discovery.sh`` (passed as the first arg to
# ``find_latest_python``). The legacy hardcoded candidate enumeration
# (``_COMPATIBLE_PYTHON_CANDIDATES`` / ``_find_compatible_python_on_path``)
# was removed when Task 4.6 collapsed the two callers onto
# ``find_latest_python_or_explain`` — the glob-and-sort discovery handles
# arbitrary minors (3.14, 3.15, ...) without code changes.
_MIN_COMPATIBLE_PYTHON = (3, 11)


# Plan 00110 Phase 3: canonical glob-and-sort Python discovery.
#
# Replaces the hardcoded enumeration in ``_find_compatible_python_on_path``
# (and its bash counterparts) with a version-agnostic glob → probe → sort
# pipeline. New CPython releases (3.14, 3.15, ...) become discoverable the
# day they ship — no daemon update required.
#
# Companion bash implementation lives in ``scripts/lib/python_discovery.sh``;
# Plan 00110 Decision 3 documents why parity is enforced by shared tests
# rather than by having bash shell out to python (the skill bootstrap runs
# before any python is guaranteed to exist).
_PYTHON_INTERPRETER_GLOBS = ("python3.[0-9]", "python3.[1-9][0-9]")
_PYTHON_VERSION_PROBE_TIMEOUT_SECS = 3.0
_PYTHON_VERSION_OUTPUT_PREFIX = "Python "


@dataclass(frozen=True)
class ProbeResult:
    """Record of one ``python --version`` probe during discovery.

    Carries the absolute path of the probed binary plus the version it
    reported. Callers use these to build diagnostic messages that name
    *real interpreters present on the host* — the host-a trap closer.

    Attributes:
        path: Absolute path of the probed interpreter.
        version_full: ``"X.Y.Z"`` string as reported by ``--version``.
        major_minor: ``(X, Y)`` tuple parsed from ``version_full`` for
            comparison against the floor.
    """

    path: Path
    version_full: str
    major_minor: tuple[int, int]


def _probe_python_version(candidate: Path) -> ProbeResult | None:
    """Run ``candidate --version`` and parse ``Python X.Y.Z`` from output.

    Returns ``None`` if the candidate isn't a usable Python interpreter
    (missing exec bit, crash on startup, unparseable output). Probes are
    bounded by ``_PYTHON_VERSION_PROBE_TIMEOUT_SECS`` so a hung binary
    can't stall discovery.

    CPython 3.4+ writes ``Python X.Y.Z`` to stdout; older interpreters
    used stderr. The probe merges both streams so parsing works uniformly.
    """
    import subprocess  # nosec B404 — trusted: probing a PATH-resolved python

    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        return None
    # A venv interpreter on PATH whose version drifted from its pyvenv.cfg is not
    # a sound base: its own site-packages is invisible to it.
    if (candidate.parent.parent / _PYVENV_CFG_NAME).exists() and not venv_interpreter_usable(
        candidate
    ):
        return None
    try:
        result = subprocess.run(  # nosec B603 — fixed argv, no shell
            [str(candidate), "--version"],
            capture_output=True,
            text=True,
            timeout=_PYTHON_VERSION_PROBE_TIMEOUT_SECS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    combined = (result.stdout or "") + (result.stderr or "")
    for line in combined.splitlines():
        line = line.strip()
        if not line.startswith(_PYTHON_VERSION_OUTPUT_PREFIX):
            continue
        version_full = line[len(_PYTHON_VERSION_OUTPUT_PREFIX) :].strip()
        parts = version_full.split(".")
        if len(parts) < 2:
            return None
        try:
            major = int(parts[0])
            minor = int(parts[1])
        except ValueError:
            return None
        return ProbeResult(path=candidate, version_full=version_full, major_minor=(major, minor))
    return None


def _glob_python_interpreter_candidates() -> list[Path]:
    """Walk ``$PATH`` and return absolute paths to every executable matching
    the interpreter form ``python3.<digits>`` (single- or double-digit minor).

    Deduplicated by resolved absolute path so the same binary reached via
    different PATH entries appears once. Two globs are required to cover
    BOTH ``python3.9`` (single-digit) and ``python3.13`` (double-digit)
    WITHOUT also matching ``python3.13-config`` or ``python3.14-x86_64-config``
    (anchored char class rejects anything after the digits).
    """
    candidates: list[Path] = []
    seen: set[Path] = set()
    raw_path = os.environ.get("PATH", "")
    if not raw_path:
        return candidates
    for entry in raw_path.split(os.pathsep):
        if not entry:
            continue
        dir_path = Path(entry)
        if not dir_path.is_dir():
            continue
        for pattern in _PYTHON_INTERPRETER_GLOBS:
            for hit in dir_path.glob(pattern):
                # Resolve symlinks/relatives so /usr/local/bin/python3.13
                # and a duplicate path entry pointing at the same place
                # are not double-probed.
                resolved = hit if hit.is_absolute() else hit.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                candidates.append(hit)
    return candidates


def _read_requires_python_floor(pyproject: Path) -> tuple[int, int] | None:
    """Best-effort regex extraction of ``requires-python = ">=X.Y"`` from a
    pyproject.toml.

    Returns ``None`` when the file is unreadable, has no ``requires-python``
    key, or the value isn't a parseable lower bound. Avoids ``tomllib``
    (Python 3.11+ stdlib) so the helper works under any host interpreter
    during bootstrap.
    """
    try:
        text = pyproject.read_text(encoding="utf-8")
    except OSError:
        return None
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped.startswith("requires-python"):
            continue
        if "=" not in stripped:
            continue
        _, value = stripped.split("=", 1)
        value = value.strip().strip("\"'")
        parsed = _parse_requires_python_min(value)
        if parsed is not None:
            return parsed
    return None


def find_latest_python_or_explain(
    min_version: tuple[int, int],
    *,
    require_pyproject: Path | None = None,
) -> tuple[Path | None, list[ProbeResult]]:
    """Find the highest-minor CPython on ``$PATH`` meeting ``min_version``.

    Returns ``(chosen, probes)`` — ``chosen`` is the selected interpreter
    (or ``None`` when none qualifies), ``probes`` enumerates EVERY
    interpreter observed during discovery (whether selected or rejected)
    so callers can build diagnostics that name real binaries instead of
    suggesting hardcoded versions that may not exist (the host-a trap).

    Precedence ladder:

      1. ``HOOKS_DAEMON_PYTHON`` env var. Validated against the floor;
         FAIL FAST (return ``(None, [probe])``) when set but invalid —
         never silently falls back to PATH discovery (that would mask a
         broken operator configuration).
      2. Glob ``$PATH`` for ``python3.<digits>``, probe each, filter to
         those meeting the floor, return the highest minor.

    When ``require_pyproject`` is set and that file contains a parseable
    ``requires-python = ">=X.Y"``, the floor is RAISED to that bound
    (never lowered). The caller's ``min_version`` is always honoured as
    the minimum.
    """
    floor = min_version
    if require_pyproject is not None:
        pyproject_floor = _read_requires_python_floor(require_pyproject)
        if pyproject_floor is not None and pyproject_floor > floor:
            floor = pyproject_floor

    override = os.environ.get("HOOKS_DAEMON_PYTHON", "").strip()
    if override:
        override_path = Path(override)
        if not override_path.is_absolute():
            resolved = shutil.which(override)
            if resolved is not None:
                override_path = Path(resolved)
        probe = _probe_python_version(override_path)
        if probe is None:
            return None, []
        if probe.major_minor < floor:
            return None, [probe]
        return probe.path, [probe]

    probes: list[ProbeResult] = []
    for candidate in _glob_python_interpreter_candidates():
        probe = _probe_python_version(candidate)
        if probe is None:
            continue
        probes.append(probe)

    qualifying = [p for p in probes if p.major_minor >= floor]
    if not qualifying:
        return None, probes
    best = max(qualifying, key=lambda p: p.major_minor)
    return best.path, probes


def find_latest_python(
    min_version: tuple[int, int],
    *,
    require_pyproject: Path | None = None,
) -> Path | None:
    """Thin wrapper around :func:`find_latest_python_or_explain` for callers
    that only need the chosen interpreter and don't want to construct
    diagnostics from the probe list.
    """
    chosen, _probes = find_latest_python_or_explain(
        min_version, require_pyproject=require_pyproject
    )
    return chosen


def _is_legacy_stamp_only(venv_dir: Path) -> bool:
    """Return True iff ``venv_dir`` is a Plan-00099-era legacy leftover.

    A legacy leftover is a venv directory that carries the old
    ``.daemon-version`` stamp but NOT the new ``.daemon-metadata.json``.
    The resolver refuses those venvs so ``ensure_venv`` rebuilds them with
    the current lock_hash on the next install/upgrade.

    A venv with neither marker is NOT legacy — it may be a pristine
    pre-v3.1.1 install or a test double. Task 3.9 handles those via eager
    upgrade-time cleanup; until then the resolver accepts them.
    """
    has_stamp = (venv_dir / _LEGACY_DAEMON_VERSION_STAMP).is_file()
    has_metadata = (venv_dir / _DAEMON_METADATA_FILENAME).is_file()
    return has_stamp and not has_metadata


def _compute_project_lock_hash_stdlib(project_root: Path) -> str | None:
    """Stdlib-only mirror of :func:`metadata.compute_project_lock_hash`.

    Returns ``sha256:<64-hex>`` when ``pyproject.toml`` exists under
    ``project_root``; returns ``None`` when it does not (so the resolver
    can report "cannot compute current lock_hash" rather than raise).

    Must match the algorithm in ``metadata.compute_project_lock_hash``
    byte-for-byte, including the ``uv.lock`` absence sentinel, or
    installer-written hashes will fail to match.
    """
    pyproject = project_root / _PYPROJECT_FILENAME
    if not pyproject.is_file():
        return None
    hasher = hashlib.sha256()
    hasher.update(pyproject.read_bytes())
    uv_lock = project_root / _UV_LOCK_FILENAME
    if uv_lock.is_file():
        hasher.update(uv_lock.read_bytes())
    else:
        hasher.update(_UV_LOCK_ABSENT_MARKER)
    return f"sha256:{hasher.hexdigest()}"


# Plan 00100 Phase 3.5: inline-safe bootstrap precondition predicate.
#
# Before the daemon attempts to self-bootstrap a missing venv (Task 3.5.2),
# it consults `can_inline_bootstrap`. Every one of the five preconditions
# must hold — any failure routes to the LLM-guided fallback (Task 3.5.3)
# so the user sees actionable remediation rather than an opaque crash.
_BOOTSTRAP_MISSING_UV = "uv"
_BOOTSTRAP_MISSING_PYPROJECT = _PYPROJECT_FILENAME
_BOOTSTRAP_MISSING_UV_LOCK = _UV_LOCK_FILENAME
_BOOTSTRAP_MISSING_PYTHON = "compatible-python"
_BOOTSTRAP_MISSING_UNTRACKED_WRITABLE = "untracked-writable"
_UNTRACKED_SUBDIR_NAME = "untracked"
_REQUIRES_PYTHON_MIN_PATTERN = re.compile(r">=\s*(\d+)\.(\d+)")
_PROBE_VERSION_TUPLE = "import sys;print(f'{sys.version_info.major}.{sys.version_info.minor}')"


@dataclass(frozen=True)
class BootstrapDecision:
    """Outcome of :func:`can_inline_bootstrap`.

    Attributes:
        allowed: True only when all preconditions hold.
        missing: Stable identifiers for each failed precondition (one of
            ``uv``, ``pyproject.toml``, ``uv.lock``, ``compatible-python``,
            ``untracked-writable``). Empty when ``allowed`` is True.
        reason: Human-readable enumeration of every failure, joined by ``; ``.
            When ``allowed`` is True, a single confirmation line.
    """

    allowed: bool
    missing: list[str] = field(default_factory=list)
    reason: str = ""


def _parse_requires_python_min(spec: str) -> tuple[int, int] | None:
    """Extract the ``(major, minor)`` lower bound from a PEP 621 spec.

    Supports the ``>=X.Y`` / ``>=X.Y.Z`` forms this project uses. Returns
    None for specs the parser doesn't cover — callers fall back to the
    ``_find_compatible_python_on_path`` hardcoded 3.11 gate rather than
    rejecting unfamiliar specs outright.
    """
    match = _REQUIRES_PYTHON_MIN_PATTERN.search(spec)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)))


def _probe_python_major_minor(python: Path) -> tuple[int, int]:
    """Return ``(major, minor)`` of ``python`` by subprocess probe.

    Used only during precondition checking — the hot path never runs this.
    Raises ``subprocess.SubprocessError`` (incl. ``CalledProcessError`` on a
    non-zero exit and ``TimeoutExpired`` on hang), ``OSError`` if the binary
    is unreachable, or ``ValueError`` if stdout is not the expected
    ``MAJOR.MINOR`` shape. Callers that want failure to mean "version
    incompatible" must catch these explicitly.
    """
    import subprocess  # nosec B404 — trusted: probing a PATH-resolved python

    result = subprocess.run(  # nosec B603 — fixed argv, no shell
        [str(python), "-c", _PROBE_VERSION_TUPLE],
        check=True,
        capture_output=True,
        text=True,
        timeout=_PYTHON_VERSION_PROBE_TIMEOUT_SECS,
    )
    major_str, minor_str = result.stdout.strip().split(".", 1)
    return (int(major_str), int(minor_str))


class _TomlParseError(Exception):
    """Wraps tomllib.TOMLDecodeError so callers don't need tomllib in scope.

    Plan 00103 Decision 1: keeping ``tomllib`` deferred lets ``paths.py`` import
    cleanly on Python <3.11 hosts where the stdlib module is unavailable.
    """


def _load_toml_or_raise(path: Path) -> dict[str, Any]:
    # ``tomllib`` is Python 3.11+ stdlib; deferred so ``paths.py`` imports cleanly
    # on 3.9/3.10 hosts. Only ``can_inline_bootstrap`` calls this helper, and the
    # bootstrap precondition is itself gated on a 3.11+ interpreter being found.
    import tomllib

    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise _TomlParseError(str(exc)) from exc


_UV_BINARY_NAME = "uv"
# Where uv's own installer puts it; relative to $HOME.
_UV_DEFAULT_HOME = Path(".local") / "bin"


def find_uv() -> str | None:
    """Return the ``uv`` every venv builder uses, or ``None`` when there is none.

    ``scripts/install/venv.sh`` puts ``$HOME/.local/bin`` at the FRONT of PATH
    before any build, because uv's installer puts uv there and only edits shell
    rc files, so a non-login shell (a container's tool shell, GitHub issue #53)
    has it off PATH. Every Python-side check and spawn goes through here, so it
    sees the uv the bash build does (Plan 00456 review B2).
    """
    home = os.environ.get("HOME")
    if home:
        candidate = Path(home) / _UV_DEFAULT_HOME / _UV_BINARY_NAME
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(_UV_BINARY_NAME)


def can_inline_bootstrap(daemon_dir: Path) -> BootstrapDecision:
    """Decide whether the daemon may bootstrap its own venv in-place.

    All five preconditions must hold; see module-level comment above the
    ``_BOOTSTRAP_MISSING_*`` constants. When any fails, the returned
    :class:`BootstrapDecision` carries stable missing-ids plus a concatenated
    ``reason`` so the Task 3.5.3 SessionStart advisor can translate each
    missing-id into precise remediation text.
    """
    import subprocess  # nosec B404 — only the exception type is needed here

    missing: list[str] = []
    reasons: list[str] = []

    if find_uv() is None:
        missing.append(_BOOTSTRAP_MISSING_UV)
        reasons.append("uv not resolvable on PATH or in ~/.local/bin")

    pyproject_path = daemon_dir / _PYPROJECT_FILENAME
    pyproject_data: dict[str, Any] | None = None
    if not pyproject_path.is_file():
        missing.append(_BOOTSTRAP_MISSING_PYPROJECT)
        reasons.append(f"{_PYPROJECT_FILENAME} missing at {daemon_dir}")
    else:
        try:
            pyproject_data = _load_toml_or_raise(pyproject_path)
        except (_TomlParseError, OSError, UnicodeDecodeError) as exc:
            missing.append(_BOOTSTRAP_MISSING_PYPROJECT)
            reasons.append(f"{_PYPROJECT_FILENAME} failed to parse: {exc}")

    if not (daemon_dir / _UV_LOCK_FILENAME).is_file():
        missing.append(_BOOTSTRAP_MISSING_UV_LOCK)
        reasons.append(f"{_UV_LOCK_FILENAME} missing at {daemon_dir}")

    # Plan 00110 Task 4.4 / 4.6: delegate discovery to the canonical
    # glob-and-sort helper. ``_MIN_COMPATIBLE_PYTHON`` is the daemon's hard
    # minimum; the post-check below enforces project-specific
    # ``requires-python`` on top so the existing detailed failure message
    # (which test_bootstrap_decision asserts against by string) is preserved.
    candidate = find_latest_python(_MIN_COMPATIBLE_PYTHON)
    if candidate is None:
        missing.append(_BOOTSTRAP_MISSING_PYTHON)
        reasons.append(
            "no compatible python on PATH (glob-and-sort discovery found nothing >=3.11)"
        )
    elif pyproject_data is not None:
        requires = pyproject_data.get("project", {}).get("requires-python")
        if isinstance(requires, str):
            min_version = _parse_requires_python_min(requires)
            if min_version is not None:
                try:
                    candidate_version = _probe_python_major_minor(candidate)
                except (OSError, subprocess.SubprocessError, ValueError):
                    missing.append(_BOOTSTRAP_MISSING_PYTHON)
                    reasons.append(f"{candidate} probe failed (cannot verify version)")
                else:
                    if candidate_version < min_version:
                        missing.append(_BOOTSTRAP_MISSING_PYTHON)
                        reasons.append(f"{candidate} does not satisfy requires-python={requires!r}")

    untracked = daemon_dir / _UNTRACKED_SUBDIR_NAME
    if untracked.is_dir():
        if not os.access(untracked, os.W_OK):
            missing.append(_BOOTSTRAP_MISSING_UNTRACKED_WRITABLE)
            reasons.append(f"{untracked} exists but is not writable")
    elif not os.access(daemon_dir, os.W_OK):
        missing.append(_BOOTSTRAP_MISSING_UNTRACKED_WRITABLE)
        reasons.append(f"{daemon_dir} not writable — cannot create {_UNTRACKED_SUBDIR_NAME}/")

    if not missing:
        return BootstrapDecision(
            allowed=True,
            missing=[],
            reason="all inline-bootstrap preconditions satisfied",
        )
    return BootstrapDecision(
        allowed=False,
        missing=missing,
        reason="; ".join(reasons),
    )


# Plan 00456 Task 1.3: one fix per failed precondition, rendered into init.sh's
# venv-missing message. None of them may point at install or --force: this
# state has a real clone in it, and a forced reinstall deletes it.
_BOOTSTRAP_REMEDIATION_TEMPLATES: dict[str, str] = {
    _BOOTSTRAP_MISSING_UV: (
        "install uv (https://docs.astral.sh/uv/getting-started/installation/) so that "
        "`uv` is on PATH; ~/.local/bin, uv's default home, is searched as well"
    ),
    _BOOTSTRAP_MISSING_PYPROJECT: (
        "{daemon_dir}/pyproject.toml is missing or does not parse, so the clone's "
        "tracked files are incomplete; a same-version upgrade restores them"
    ),
    _BOOTSTRAP_MISSING_UV_LOCK: (
        "{daemon_dir}/uv.lock is missing, so the clone's tracked files are "
        "incomplete; a same-version upgrade restores them"
    ),
    _BOOTSTRAP_MISSING_PYTHON: (
        "put a Python {floor}+ interpreter on PATH (as python3.NN), or set "
        "HOOKS_DAEMON_PYTHON to the absolute path of one"
    ),
    _BOOTSTRAP_MISSING_UNTRACKED_WRITABLE: (
        "make {daemon_dir}/{untracked} writable by this user (check its owner "
        "with `ls -ld`); the venv is built inside it"
    ),
}


def bootstrap_remediation(missing_id: str, daemon_dir: Path) -> str:
    """Return the one-line fix for a :class:`BootstrapDecision` missing-id.

    Raises:
        ValueError: ``missing_id`` is not one :func:`can_inline_bootstrap` emits.
    """
    template = _BOOTSTRAP_REMEDIATION_TEMPLATES.get(missing_id)
    if template is None:
        raise ValueError(f"unknown bootstrap precondition id: {missing_id}")
    floor = _read_requires_python_floor(daemon_dir / _PYPROJECT_FILENAME) or _MIN_COMPATIBLE_PYTHON
    return template.format(
        daemon_dir=daemon_dir,
        untracked=_UNTRACKED_SUBDIR_NAME,
        floor=f"{floor[0]}.{floor[1]}",
    )


def bootstrap_inputs_signature(daemon_dir: Path) -> str:
    """Fingerprint of everything an automatic venv build depends on.

    A failed build records this beside its log, and the hook path retries only
    once it differs (Plan 00456): the dependency pins (``pyproject.toml`` +
    ``uv.lock``, via the resolver's own lock hash), the interpreter running
    this check, and the ``uv`` that would do the build: its path, and its size
    and mtime, so an in-place ``uv self update`` counts too (review S1). An
    environmental failure that changes none of them waits for an explicit
    ``repair``.
    """
    lock_hash = _compute_project_lock_hash_stdlib(daemon_dir) or "no-pyproject"
    material = f"{lock_hash}|{Path(sys.executable).resolve()}|{_uv_identity()}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _uv_identity() -> str:
    """``find_uv``'s path plus its size and mtime, for the inputs signature."""
    uv_path = find_uv()
    if uv_path is None:
        return "no-uv"
    try:
        stat = Path(uv_path).resolve().stat()
    except OSError as exc:
        # Present but unreadable: the path alone still identifies it, and the
        # errno is part of the identity so a later fix changes the signature.
        return f"{uv_path}:unreadable:{exc.errno}"
    return f"{uv_path}:{stat.st_size}:{stat.st_mtime_ns}"


def _one_line(text: str) -> str:
    """Collapse ``text`` onto one line for the ``key=value`` protocol."""
    return " ".join(text.split())


def _cli_bootstrap_decision(args: argparse.Namespace) -> int:
    """CLI handler for the ``bootstrap-decision`` subcommand (Plan 00456).

    Run BY FILE PATH under a stdlib interpreter by ``scripts/venv_bootstrap.sh``
    when no venv resolves, so it must never import the package. Prints
    ``key=value`` lines: ``allowed``, one ``missing`` and one ``fix`` per failed
    precondition, ``reason``, and the ``python``/``fingerprint``/``inputs``
    that key the build this gate would allow. Exit 0 either way; the decision
    is data. Exit 2 when the daemon dir does not exist.
    """
    daemon_dir = Path(args.daemon_dir)
    if not daemon_dir.is_dir():
        print(f"bootstrap-decision: daemon dir does not exist: {daemon_dir}", file=sys.stderr)
        return 2

    decision = can_inline_bootstrap(daemon_dir)
    print(f"allowed={'true' if decision.allowed else 'false'}")
    for missing_id in decision.missing:
        print(f"missing={missing_id}")
    for missing_id in decision.missing:
        print(f"fix={missing_id}: {_one_line(bootstrap_remediation(missing_id, daemon_dir))}")
    print(f"reason={_one_line(decision.reason)}")
    print(f"python={sys.executable}")
    print(f"fingerprint={python_venv_fingerprint(daemon_dir)}")
    print(f"inputs={bootstrap_inputs_signature(daemon_dir)}")
    return 0


def get_venv_path(project_dir: Path | str) -> Path:
    """Return the current Python env's isolated venv directory.

    The venv directory name embeds the Python-env fingerprint so that
    two different Pythons on the same filesystem (e.g. container Python
    and desktop-host pyenv Python) never stomp on each other's venv.

    Args:
        project_dir: Path to the project directory.

    Returns:
        ``{project}/untracked/venv-{fingerprint}/`` in self-install mode or
        ``{project}/.claude/hooks-daemon/untracked/venv-{fingerprint}/`` otherwise.
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    return untracked_dir / f"venv-{python_venv_fingerprint(project_path)}"


# Plan 00466 N1: bound on the run probe below. Deliberately separate from
# _PYTHON_VERSION_PROBE_TIMEOUT_SECS (PATH discovery) -- that probe parses
# "Python X.Y.Z" from `--version` output, which the bash-script fakes this
# resolver's own test suite uses do not print. This probe only needs the
# candidate to launch and exit cleanly, so it is reusable by real venvs and
# test fakes alike. 5s mirrors Timeout.VALIDATION_CHECK
# (client_validator.py's own venv-runs probe) for one shared expectation of
# "how long a venv interpreter may reasonably take to start".
_VENV_RUN_PROBE_TIMEOUT_SECS = 5.0


def venv_interpreter_usable(python_path: Path) -> bool:
    """THE gate: return True iff the venv interpreter ``python_path`` is usable.

    The single place a venv interpreter is judged usable (Plan 00555); every
    caller that runs, reuses or selects one goes through here instead of
    testing the executable bit. Bash twin: ``venv_python_usable`` in
    ``scripts/lib/resolve_venv.sh``. Both are named in the detector's GATES
    (``scripts/qa/check_venv_interpreter_trust.py``).

    Usable means two things. It can execute on this host: the exec bit alone
    does not prove that (wrong architecture/libc from a container build, a
    symlink into a container-only path -- Plan 00466 N1, first observed in
    #55), so it is launched on a tiny stdlib-only probe and must exit cleanly
    within :data:`_VENV_RUN_PROBE_TIMEOUT_SECS`; a missing or unloadable binary
    raises ``OSError``, treated like a non-zero exit. And it runs the
    ``major.minor`` the venv's ``pyvenv.cfg`` records (Plan 00555): after a
    system Python upgrade a symlinked ``bin/python`` starts fine, but the
    venv's ``lib/pythonX.Y/site-packages`` is invisible to it.

    "Cannot tell" (no ``pyvenv.cfg``, no recorded version, a probe that printed
    no version) passes. An interpreter that is not there (or a dangling
    symlink) fails without a probe: ``cmd_start`` enumerates candidate venvs on
    every start, and absence is proof enough of unusability. Never raises.
    """
    import subprocess  # nosec B404 — trusted: probing a resolved venv path, no user input

    if not python_path.exists():
        return False
    venv_dir = python_path.parent.parent
    pyvenv_cfg = venv_dir / _PYVENV_CFG_NAME
    try:
        result = subprocess.run(  # nosec B603 — fixed argv, no shell, no user input
            [str(python_path), "-c", _VENV_VERSION_PROBE_CODE],
            capture_output=True,
            text=True,
            timeout=_VENV_RUN_PROBE_TIMEOUT_SECS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0:
        return False
    recorded_version = venv_cfg_major_minor(venv_dir) if pyvenv_cfg.is_file() else None
    running_version = _parse_running_major_minor(result.stdout)
    if recorded_version is None or running_version is None:
        return True
    return running_version == recorded_version


# Prints "<major>.<minor>" on stdout's last line; the bash twin
# (scripts/lib/resolve_venv.sh ``_rv_candidate_runs``) runs the same code.
_VENV_VERSION_PROBE_CODE = 'import sys; print("%d.%d" % sys.version_info[:2])'

_PYVENV_CFG_NAME = "pyvenv.cfg"
_PYVENV_CFG_VERSION_RE = re.compile(r"^(?:version_info|version)\s*=\s*(\d+)\.(\d+)", re.MULTILINE)
_MAJOR_MINOR_RE = re.compile(r"^(\d+)\.(\d+)$")


def venv_cfg_major_minor(venv_dir: Path) -> tuple[int, int] | None:
    """The ``major.minor`` ``pyvenv.cfg`` records, or ``None`` when it records none.

    uv writes ``version_info``, the stdlib ``venv`` writes ``version``; the
    first such line in the file wins (the bash twin reads it the same way).
    """
    cfg = venv_dir / _PYVENV_CFG_NAME
    # Precondition checks, not a swallowed exception: this file runs standalone
    # during bootstrap, where the sanctioned log_and_continue helper's package
    # source is not on disk, and a missing cfg is the ordinary "no record" case.
    if not cfg.is_file() or not os.access(cfg, os.R_OK):
        return None
    match = _PYVENV_CFG_VERSION_RE.search(cfg.read_text())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def _parse_running_major_minor(probe_stdout: str) -> tuple[int, int] | None:
    """The ``major.minor`` on the last line of a version probe's stdout, or ``None``."""
    lines = probe_stdout.strip().splitlines()
    match = _MAJOR_MINOR_RE.match(lines[-1].strip()) if lines else None
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def _drift_reason(venv_dir: Path, probe_stdout: str) -> str | None:
    """Why the probed interpreter drifted from ``venv_dir``'s recorded version, or ``None``."""
    recorded = venv_cfg_major_minor(venv_dir)
    running = _parse_running_major_minor(probe_stdout)
    if recorded is None or running is None or running == recorded:
        return None
    return (
        f"interpreter drift: {venv_dir / _PYVENV_CFG_NAME} records Python "
        f"{recorded[0]}.{recorded[1]} but {venv_dir / 'bin' / 'python'} now runs "
        f"{running[0]}.{running[1]}, so the venv's site-packages is invisible"
    )


def venv_interpreter_drift(venv_dir: Path) -> str | None:
    """Return why ``venv_dir``'s interpreter drifted from its recorded version, else ``None``.

    ``None`` also covers "cannot tell": no ``pyvenv.cfg`` version, or no
    interpreter that runs. An interpreter that does not run at all is a
    different defect, reported by :func:`venv_interpreter_usable`.
    """
    if venv_cfg_major_minor(venv_dir) is None:
        return None
    for name in ("python", "python3"):
        stdout = _probe_version_stdout(venv_dir / "bin" / name)
        if stdout:
            return _drift_reason(venv_dir, stdout)
    return None


def _probe_version_stdout(candidate: Path) -> str:
    """Stdout of the version probe run by ``candidate``; ``""`` when it does not run.

    An empty answer means "this interpreter could not be asked", which the
    caller treats as "try the next name". An interpreter that does not run at
    all is reported by :func:`venv_interpreter_usable`, not here.
    """
    import subprocess  # nosec B404 — trusted: probing a resolved venv path, no user input

    try:
        result = subprocess.run(  # nosec B603 — fixed argv, no shell, no user input
            [str(candidate), "-c", _VENV_VERSION_PROBE_CODE],
            capture_output=True,
            text=True,
            timeout=_VENV_RUN_PROBE_TIMEOUT_SECS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


_SCAN_RANK_LOCK_HASH_MATCH = 0
_SCAN_RANK_SLUGGED = 1
_SCAN_RANK_LEGACY = 2


def _scan_rank(candidate_dir: Path, current_hash: str | None) -> int:
    """Rank one ``venv-*`` directory for the scan step, lower is better.

    1. metadata ``lock_hash`` equal to the current source's lock hash
       (:func:`_compute_project_lock_hash_stdlib`) -- the venv built for THIS source;
    2. other slugged candidates;
    3. legacy un-slugged candidates (``venv-py{MM}-{hex}``).

    Costs one JSON read; the caller sorts stably, so ties keep sorted-name order.
    """
    metadata = _read_venv_metadata_stdlib(candidate_dir)
    if current_hash is not None and metadata is not None and metadata["lock_hash"] == current_hash:
        return _SCAN_RANK_LOCK_HASH_MATCH
    if _parse_venv_dir_slug(candidate_dir.name) is not None:
        return _SCAN_RANK_SLUGGED
    return _SCAN_RANK_LEGACY


def _scan_sort_key(
    candidate_dir: Path, current_hash: str | None, current_slug: str
) -> tuple[int, bool]:
    """Sort key for the scan step: :func:`_scan_rank`, then own-slug before the rest.

    Among candidates of equal rank, the venv slugged for THIS project path sorts
    first (GitHub #199), so a sibling view's venv is not probed ahead of it.
    """
    return (
        _scan_rank(candidate_dir, current_hash),
        _parse_venv_dir_slug(candidate_dir.name) != current_slug,
    )


def _is_beneath(path: Path, root: Path) -> bool:
    """Whether ``path`` is ``root`` or lies under it, compared lexically on ``parts``.

    Stdlib-only on purpose: this module runs standalone under a bare
    interpreter (``paths.py resolve-venv``), so it cannot import the package's
    ``utils.path_containment``. ``Path.is_relative_to`` is O(depth^2) from 3.12.
    """
    root_parts = root.parts
    return path.parts[: len(root_parts)] == root_parts


def resolve_existing_venv_python(daemon_dir: Path | str) -> Path:
    """Resolve the bin/python of an already-installed venv under ``daemon_dir``.

    A thin, never-raising wrapper over
    :func:`resolve_existing_venv_python_with_diagnostics`, the single
    precedence implementation (override, metadata, fingerprint, scan, legacy;
    Plan 00555 Task 2.1). It exists for callers that want a best-effort path
    even when nothing is provisioned, so they can print a useful "venv
    missing" message:

    - ``$HOOKS_DAEMON_VENV_PATH`` set but unusable: that override's
      ``bin/python`` as given, so the caller's message names the path the
      operator chose (the diagnostics resolver falls through instead);
    - nothing usable and no override: the legacy
      ``{daemon_dir}/untracked/venv/bin/python`` (a brand-new install).

    Args:
        daemon_dir: Daemon installation directory (holds ``untracked/``).
          In client installs: ``{project}/.claude/hooks-daemon``.
          In self-install mode: the project root itself.

    Returns:
        Path to the resolved ``bin/python`` (or ``bin/python3``), or the
        best-effort fallback described above.
    """
    override = os.environ.get("HOOKS_DAEMON_VENV_PATH")
    resolved, _steps = resolve_existing_venv_python_with_diagnostics(daemon_dir)
    if override and (resolved is None or not _is_beneath(resolved, Path(override))):
        # An explicit override always wins, usable or not (see docstring).
        return Path(override) / "bin" / "python"
    if resolved is not None:
        return resolved
    return Path(daemon_dir) / "untracked" / "venv" / "bin" / "python"


def resolve_existing_venv_python_with_diagnostics(
    daemon_dir: Path | str,
) -> tuple[Path | None, list[str]]:
    """Resolve the venv python path, returning diagnostics for every step tried.

    Unlike :func:`resolve_existing_venv_python` (which wraps this and adds a
    best-effort fallback), this function never returns a
    path that does not exist. It returns ``(resolved_path, steps)`` where
    ``resolved_path`` is ``None`` on failure and ``steps`` is the full
    per-precedence-step diagnostic log (always populated, for both success
    and failure).

    Precedence (Plan 00100 Task 3.5 — 5 steps, with legacy-stamp migration):

    1. ``$HOOKS_DAEMON_VENV_PATH/bin/python(3)`` — explicit override
    2. **Metadata-authoritative**: any ``{daemon_dir}/untracked/venv-*/`` whose
       ``.daemon-metadata.json`` has ``lock_hash`` matching the current
       project's ``sha256(pyproject.toml + uv.lock)``. Returns
       ``metadata.python_path`` directly — fingerprint is NOT recomputed
       for lookup.
    3. ``{daemon_dir}/untracked/venv-{current-fingerprint}/bin/python(3)`` —
       fingerprint-keyed (legacy naming convenience)
    4. Best-ranked executable ``{daemon_dir}/untracked/venv-*/bin/python(3)``
       (lock-hash-matching metadata, then slugged, then legacy un-slugged;
       see :func:`_scan_rank`) —
       scan fallback (legacy)
    5. ``{daemon_dir}/untracked/venv/bin/python(3)`` — legacy (pre-v3.7.0)

    Steps 2 and 4 — the two that glob ``venv-*`` candidates rather than
    naming one path — additionally refuse any candidate whose embedded
    project-path slug does not match :func:`project_path_slug` of the
    current root, via :func:`_venv_slug_eligible` (Plan 00313). That is what
    keeps a host view and a container view of one bind-mounted project on
    separate venvs. Steps 1, 3 and 5 do not check it: step 1 is an explicit
    override, step 3 names an exact fingerprint-keyed path, and step 5 is
    the legacy un-slugged ``venv`` directory, which has no slug to compare.

    Omitting this from the list was not harmless: a reader who took the five
    steps above as complete concluded the scan fallback ignores the slug, and
    reported that as a finding (Plan 00422 N17).

    Steps 3, 4 and 5 refuse any venv that carries the Plan-00099-era
    ``.daemon-version`` stamp without the new ``.daemon-metadata.json``
    (see :func:`_is_legacy_stamp_only`). Those venvs are pre-Phase-3
    leftovers whose dependency state is unknown relative to the current
    lock_hash — the resolver skips them so ``ensure_venv`` rebuilds on
    the next install/upgrade.

    **Task 3.6 recovery**: when step 2 finds a lock-hash-matching metadata
    file but ``metadata.python_path`` no longer exists (base interpreter
    uninstalled, relocated, broken symlink), the resolver calls
    :func:`_find_compatible_python_on_path` and appends a recovery
    diagnostic — either "rebuild possible with X" so the caller knows an
    ``ensure_venv`` rebuild will succeed, or "install Python 3.11+" so
    upgrades fail loudly rather than silently. The resolver still returns
    ``None`` for this entry and falls through; rebuilding is
    ``ensure_venv``'s job, not the resolver's.

    This is the Python SSOT entry point referenced by bash wrappers.
    """
    daemon_path = Path(daemon_dir)
    steps: list[str] = []

    def _pick_interpreter(venv_dir: Path, *, unrunnable: list[str] | None = None) -> Path | None:
        """Return the first executable, RUNNABLE interpreter in ``venv_dir/bin``.

        Real venvs have both ``bin/python`` and ``bin/python3``. Some bash
        callers (notably ``scripts/venv-include.bash`` and its test fakes)
        create only one of the two. The SSOT must accept either so every
        caller agrees on whether a venv is usable.

        Plan 00466 N1: the executable bit alone does not prove a candidate
        can run on this host (see :func:`venv_interpreter_usable`). A
        candidate that is present and ``+x`` but fails the run probe is
        appended to ``unrunnable`` (when given) so the caller can name it
        in its own diagnostic, instead of silently looking identical to
        "nothing here at all".
        """
        for name in ("python", "python3"):
            candidate = venv_dir / "bin" / name
            if not candidate.is_file() or not os.access(candidate, os.X_OK):
                continue
            if venv_interpreter_usable(candidate):
                return candidate
            if unrunnable is not None:
                unrunnable.append(str(candidate))
        return None

    override = os.environ.get("HOOKS_DAEMON_VENV_PATH")
    if override:
        override_py = _pick_interpreter(Path(override))
        if override_py is not None:
            steps.append(f"step 1: HOOKS_DAEMON_VENV_PATH={override} OK — using {override_py}")
            return override_py, steps
        steps.append(
            f"step 1: HOOKS_DAEMON_VENV_PATH={override} set but "
            f"{Path(override) / 'bin' / 'python'} is missing or not executable"
        )
    else:
        steps.append("step 1: HOOKS_DAEMON_VENV_PATH unset")

    untracked = daemon_path / "untracked"

    # Step 2: metadata-authoritative resolution.
    current_lock_hash = _compute_project_lock_hash_stdlib(daemon_path)
    if current_lock_hash is None:
        steps.append(
            f"step 2: no pyproject.toml at {daemon_path / _PYPROJECT_FILENAME} "
            "— cannot compute current lock_hash, skipping metadata-driven resolution"
        )
    elif not untracked.is_dir():
        steps.append(f"step 2: untracked dir {untracked} does not exist — no metadata to read")
    else:
        metadata_candidates: list[Path] = sorted(untracked.glob("venv-*"))
        stale_reports: list[str] = []
        slug_skipped: list[str] = []
        no_metadata_count = 0
        matched = False
        current_slug = project_path_slug(daemon_path)
        for candidate_dir in metadata_candidates:
            eligible, slug_skip_reason = _venv_slug_eligible(candidate_dir, current_slug)
            if not eligible:
                assert slug_skip_reason is not None
                slug_skipped.append(slug_skip_reason)
                continue
            metadata = _read_venv_metadata_stdlib(candidate_dir)
            if metadata is None:
                no_metadata_count += 1
                continue
            if metadata["lock_hash"] != current_lock_hash:
                stale_reports.append(
                    f"{candidate_dir.name} (lock_hash={metadata['lock_hash'][:15]}...)"
                )
                continue
            python_path = Path(metadata["python_path"])
            # Plan 00466 N1: is_file()+X_OK proves the file exists and is
            # marked executable, not that it RUNS -- a container-built venv
            # reused via a shared/NFS-mounted untracked/ can pass both and
            # still fail at exec time on this host.
            usable = (
                python_path.is_file()
                and os.access(python_path, os.X_OK)
                and venv_interpreter_usable(python_path)
            )
            if usable:
                steps.append(
                    f"step 2: metadata match OK — using {python_path} "
                    f"(from {candidate_dir / _DAEMON_METADATA_FILENAME})"
                )
                return python_path, steps
            steps.append(
                f"step 2: metadata at {candidate_dir / _DAEMON_METADATA_FILENAME} "
                f"matches current lock_hash but python_path={python_path} "
                "is missing, not executable, or cannot run on this host"
            )
            # Plan 00110 Task 4.6: glob-and-sort discovery (returns observed
            # probes alongside the chosen candidate so the no-alternative
            # branch can name interpreters ACTUALLY observed on the host
            # instead of a hardcoded enumeration that may not exist —
            # the host-a trap closer).
            alternative, probes = find_latest_python_or_explain(_MIN_COMPATIBLE_PYTHON)
            if alternative is not None:
                steps.append(
                    f"step 2 recovery: compatible alternative found — {alternative} "
                    f"(rebuild of {candidate_dir} with this interpreter will unblock the daemon)"
                )
            else:
                floor_str = ".".join(str(n) for n in _MIN_COMPATIBLE_PYTHON)
                if probes:
                    observed = ", ".join(f"{p.path.name} ({p.version_full})" for p in probes)
                    steps.append(
                        f"step 2 recovery: no compatible alternative — "
                        f"observed on PATH: {observed} — all below floor {floor_str}. "
                        f"Install Python {floor_str}+ before retrying the upgrade."
                    )
                else:
                    steps.append(
                        f"step 2 recovery: no compatible alternative — "
                        f"no python3.NN interpreter found on PATH at all. "
                        f"Install Python {floor_str}+ before retrying the upgrade."
                    )
            matched = True
            break
        if not matched:
            if slug_skipped:
                steps.append(f"step 2: {'; '.join(slug_skipped)}")
            if stale_reports:
                steps.append(
                    f"step 2: metadata stale — lock_hash mismatch in: {', '.join(stale_reports)}"
                )
            elif metadata_candidates and no_metadata_count == len(metadata_candidates):
                steps.append(
                    f"step 2: no venv-*/ under {untracked} has a readable .daemon-metadata.json"
                )
            else:
                steps.append(f"step 2: no venv-*/ found under {untracked}")

    # Plan 00466 N1: the fingerprint-keyed venv is the "slug-exact" match --
    # its directory name is derived from THIS running interpreter's own
    # fingerprint, so in the common case it was built by (or is compatible
    # with) something that demonstrably works here. It is still probed:
    # #55 showed an exact-fingerprint venv can be container-built and
    # unrunnable too (a shared/NFS-mounted untracked/, or an image whose
    # version+base_prefix+machine happen to collide with the host's). This
    # function is only reached on a resolver-cache MISS (see the bash
    # hot-path cache in scripts/lib/resolve_venv.sh), so the extra spawn
    # never lands on the steady-state per-hook path.
    fingerprint = python_venv_fingerprint(daemon_path)
    keyed_dir = untracked / f"venv-{fingerprint}"
    keyed_unrunnable: list[str] = []
    keyed_py = _pick_interpreter(keyed_dir, unrunnable=keyed_unrunnable)
    if keyed_py is not None:
        if _is_legacy_stamp_only(keyed_dir):
            steps.append(
                f"step 3: skipping legacy-stamped venv {keyed_dir} "
                f"(has {_LEGACY_DAEMON_VERSION_STAMP}, lacks {_DAEMON_METADATA_FILENAME}) "
                "— needs rebuild via ensure_venv"
            )
        else:
            steps.append(f"step 3: fingerprint-keyed venv OK — using {keyed_py}")
            return keyed_py, steps
    elif keyed_unrunnable:
        steps.append(
            f"step 3: fingerprint-keyed candidate(s) executable but cannot run on this "
            f"host: {keyed_unrunnable} — rebuild the venv for this project path: "
            f"{daemon_path}/bin/hooks-daemon repair"
        )
    else:
        steps.append(
            f"step 3: fingerprint-keyed path {keyed_dir / 'bin' / 'python'} "
            "missing or not executable"
        )

    scanned: list[str] = []
    legacy_skipped: list[str] = []
    slug_skipped_scan: list[str] = []
    unrunnable_scan: list[str] = []
    if untracked.is_dir():
        scan_current_slug = project_path_slug(daemon_path)
        scan_hash = _compute_project_lock_hash_stdlib(daemon_path)
        for candidate_dir in sorted(
            sorted(untracked.glob("venv-*")),
            key=lambda d: _scan_sort_key(d, scan_hash, scan_current_slug),
        ):
            scanned.append(str(candidate_dir / "bin" / "python"))
            eligible, slug_skip_reason = _venv_slug_eligible(candidate_dir, scan_current_slug)
            if not eligible:
                assert slug_skip_reason is not None
                slug_skipped_scan.append(slug_skip_reason)
                continue
            candidate_py = _pick_interpreter(candidate_dir, unrunnable=unrunnable_scan)
            if candidate_py is None:
                continue
            if _is_legacy_stamp_only(candidate_dir):
                legacy_skipped.append(str(candidate_dir))
                continue
            steps.append(f"step 4: scan-fallback hit — using {candidate_py}")
            return candidate_py, steps
        if slug_skipped_scan:
            steps.append(f"step 4: {'; '.join(slug_skipped_scan)}")
        if legacy_skipped:
            steps.append(
                f"step 4: skipping legacy-stamped venv(s) {legacy_skipped} "
                f"(have {_LEGACY_DAEMON_VERSION_STAMP}, lack {_DAEMON_METADATA_FILENAME}) "
                "— need rebuild via ensure_venv"
            )
        elif unrunnable_scan:
            steps.append(
                f"step 4: scan fallback found candidate(s) executable but cannot run on "
                f"this host: {unrunnable_scan} — rebuild the venv for this project path: "
                f"{daemon_path}/bin/hooks-daemon repair"
            )
        elif scanned:
            steps.append(f"step 4: scan fallback found no executable bin/python among {scanned}")
        else:
            steps.append(f"step 4: scan fallback found no venv-* under {untracked}")
    else:
        steps.append(f"step 4: scan fallback — {untracked} does not exist")

    legacy_dir = untracked / "venv"
    legacy_unrunnable: list[str] = []
    legacy_py = _pick_interpreter(legacy_dir, unrunnable=legacy_unrunnable)
    if legacy_py is not None:
        if _is_legacy_stamp_only(legacy_dir):
            steps.append(
                f"step 5: skipping legacy-stamped venv {legacy_dir} "
                f"(has {_LEGACY_DAEMON_VERSION_STAMP}, lacks {_DAEMON_METADATA_FILENAME}) "
                "— needs rebuild via ensure_venv"
            )
        else:
            steps.append(f"step 5: legacy fallback OK — using {legacy_py}")
            return legacy_py, steps
    elif legacy_unrunnable:
        steps.append(
            f"step 5: legacy candidate(s) executable but cannot run on this host: "
            f"{legacy_unrunnable} — rebuild the venv for this project path: "
            f"{daemon_path}/bin/hooks-daemon repair"
        )
    else:
        steps.append(
            f"step 5: legacy path {legacy_dir / 'bin' / 'python'} missing or not executable"
        )

    return None, steps


def get_project_hash(project_path: Path | str) -> str:
    """
    Generate a short hash from the absolute project path.

    Args:
        project_path: Absolute path to project directory

    Returns:
        First 8 characters of MD5 hash of absolute path
    """
    abs_path = str(Path(project_path).resolve())
    # MD5 used only for generating short path identifier, not for security
    hash_obj = hashlib.md5(abs_path.encode("utf-8"), usedforsecurity=False)
    return hash_obj.hexdigest()[:8]


def get_project_name(project_path: Path | str) -> str:
    """
    Extract sanitized project name from path, truncated to 20 characters.

    Args:
        project_path: Path to project directory

    Returns:
        Last component of path (directory name), truncated to 20 chars for readability
    """
    name = Path(project_path).resolve().name
    # Truncate to 20 characters for readability in /tmp/
    return name[:20]


class UnsafeRuntimeDirError(RuntimeError):
    """No private short directory exists for an over-limit socket path."""


# Module-level so tests can point them at a fixture tree.
_RUN_USER_ROOT = Path("/run/user")
_SHARED_TMP = Path("/tmp")  # nosec B108 - only ever used through a verified private subdir


def _is_private_dir(path: Path) -> bool:
    """``path`` is a real directory (not a link) owned by us and closed to others.

    The same protection the untracked directory gives a socket placed in it:
    nobody else can reach, replace or pre-plant anything inside.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) & 0o077 == 0
    )


def _private_tmp_subdir(warn_message: str) -> Path:
    """This user's own 0700 directory under the shared ``/tmp``, or fail closed."""
    private = _SHARED_TMP / f"hooks-daemon-{os.geteuid()}"
    try:
        private.mkdir(mode=0o700)
    except FileExistsError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"the short-path directory {private} already exists, which is the ordinary "
                "case on every start after the first; the check just below refuses it "
                "unless it is a real directory owned by this user with mode 0700"
            ),
            level=logging.DEBUG,
        )
    if not _is_private_dir(private):
        raise UnsafeRuntimeDirError(
            f"The project path is too long for an AF_UNIX socket, no private runtime "
            f"directory ($XDG_RUNTIME_DIR or /run/user/<uid>) is available, and {private} "
            f"is not a directory owned by this user with mode 0700 (a link, another "
            f"user's, or open to others). Refusing to place the daemon socket there. "
            f"Remove {private}, set XDG_RUNTIME_DIR to a private directory, or set "
            f"CLAUDE_HOOKS_SOCKET_PATH to a short path."
        )
    logger.warning(warn_message)
    return private


def _pick_short_path_root_dir(*, warn_message: str) -> Path:
    """Return the preferred short-path root for an AF_UNIX overflow fallback.

    Shared by every "project path is too long" fallback in this module (the
    legacy socket/PID/log fallback and the Plan 00290 per-event socket dir
    fallback): both need a directory GUARANTEED to be short, tried in the
    same order of preference. Each candidate must pass :func:`_is_private_dir`.

    Tries, in order:
    1. ``$XDG_RUNTIME_DIR`` (standard on modern Linux)
    2. ``/run/user/{uid}`` (common on Linux)
    3. ``/tmp/hooks-daemon-{uid}``, created 0700 (last resort; logs ``warn_message``)

    Raises:
        UnsafeRuntimeDirError: when the last resort exists but is not private.
    """
    # A relative value (invalid per the XDG spec) would tie the socket to each
    # caller's working directory, so callers would disagree on it.
    xdg_dir = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_dir and Path(xdg_dir).is_absolute() and _is_private_dir(Path(xdg_dir)):
        return Path(xdg_dir)

    run_user = _RUN_USER_ROOT / str(os.geteuid())
    if _is_private_dir(run_user):
        return run_user

    return _private_tmp_subdir(warn_message)


def _host_tag() -> str:
    """Short, bounded tag for this host, so fallback names differ per hostname (N98).

    The fallbacks live in a directory every host on a shared filesystem may
    see, and unlike the natural paths they carry no ``-{hostname}`` suffix.
    """
    return hashlib.md5(_get_hostname_suffix().encode("utf-8"), usedforsecurity=False).hexdigest()[
        :6
    ]


def _get_fallback_runtime_dir(project_dir: Path, filename: str) -> Path:
    """
    Get fallback path when project path exceeds Unix socket length limit.

    Tries directories in order of preference:
    1. $XDG_RUNTIME_DIR (standard on modern Linux)
    2. /run/user/{uid} (common on Linux)
    3. /tmp (last resort, with warning logged)

    Args:
        project_dir: Resolved project directory path
        filename: File extension without dot (e.g. "sock", "pid", "log")

    Returns:
        Path in a shorter directory using project hash for uniqueness
    """
    project_hash = get_project_hash(project_dir)
    base_name = f"hooks-daemon-{project_hash}-{_host_tag()}"
    root = _pick_short_path_root_dir(
        warn_message=(
            "Socket path too long and no private XDG_RUNTIME_DIR or /run/user/<uid> "
            "(owned by this user, mode 0700). Using this user's private directory under "
            "/tmp for runtime files. Set CLAUDE_HOOKS_SOCKET_PATH to override."
        )
    )
    return root / f"{base_name}.{filename}"


def get_untracked_dir(project_dir: Path | str) -> Path:
    """Return the daemon's untracked directory for ``project_dir`` directly.

    Public entry point for callers that need the untracked dir itself and
    must NOT derive it from another runtime path's ``.parent`` — that
    derivation silently breaks whenever the other path is itself using an
    AF_UNIX-overflow fallback (:func:`get_socket_path`,
    :func:`get_event_socket_dir_from_untracked` both can resolve outside the
    project entirely, e.g. under ``$XDG_RUNTIME_DIR`` or ``/tmp``). Plan
    00290 F3 fix: ``install/forwarder_generator.py`` needs the real
    untracked dir (for the relay binary's default path and the guard's
    ``_rl_dir`` literal) independently of where the events socket dir ends
    up.

    Args:
        project_dir: Path to project directory.

    Returns:
        - Self-install mode: ``{project}/untracked``
        - Normal mode: ``{project}/.claude/hooks-daemon/untracked``
    """
    return _get_untracked_dir(Path(project_dir).resolve())


def prospective_socket_path(project_path: Path, *, self_install: bool) -> Path:
    """The socket path a daemon WOULD use, for a directory that may not exist.

    `get_socket_path` sniffs self-install mode off disk and creates the
    directory as a side effect, so it cannot answer for a worktree that has not
    been created yet. The caller states the mode instead — a worktree is a
    checkout of the same repository, so it inherits the main checkout's layout.

    Returns the NATURAL path, deliberately without `get_socket_path`'s
    over-limit fallback: the point is to see the path that would overflow, not
    the /tmp one that replaces it.
    """
    if self_install:
        untracked_dir = project_path / "untracked"
    else:
        untracked_dir = project_path / ".claude" / "hooks-daemon" / "untracked"
    return untracked_dir / f"daemon{_get_hostname_suffix()}.sock"


def socket_path_overflow(path: Path) -> int:
    """Bytes by which ``path`` exceeds the AF_UNIX limit; 0 when it fits."""
    return max(0, len(str(path)) - _UNIX_SOCKET_PATH_LIMIT)


def socket_path_diagnosis(project_path: Path, *, self_install: bool) -> str | None:
    """Why no socket can appear at the natural path, or ``None`` when one can.

    A caller that has failed to FIND a socket under ``untracked/`` has two very
    different situations to tell apart, and they want opposite advice. Usually
    the daemon is simply not running, and starting it is right. But when the
    natural path is over the AF_UNIX limit, the daemon may be running perfectly
    well with its socket in ``/tmp`` — and "restart it" then reproduces the
    same absence, which is the most expensive kind of wrong answer.

    ``None`` rather than an empty string, so the caller branches on presence
    instead of on truthiness of a message it did not build.
    """
    path = prospective_socket_path(project_path, self_install=self_install)
    overflow = socket_path_overflow(path)
    if overflow == 0:
        return None
    return (
        f"The natural socket path is {len(str(path))} bytes, {overflow} over the "
        f"{_UNIX_SOCKET_PATH_LIMIT}-byte AF_UNIX limit, so a running daemon places its "
        f"socket in a short private runtime directory instead and nothing appears here. A restart will NOT change "
        f"this. Shorten the path by at least {overflow} characters — in a worktree the "
        f"branch name is the usual cause. Path: {path}"
    )


_PACKAGE_DOTTED_ROOT = "claude_code_hooks_daemon"
_PACKAGE_DIR = Path(__file__).resolve().parent.parent


def _load_package_module_by_path(relative_path: str) -> ModuleType:
    """Load ``<package>/<relative_path>`` by file path, without importing the package.

    The dotted name is derived from the path. Returns the module already in
    ``sys.modules`` under that name when there is one (so a package that IS
    importable shares one module object), otherwise executes the file and
    registers it under its real dotted name so a later normal import of the
    same module gets this object instead of a second copy. A module loaded
    this way must itself import only the standard library or modules already
    loaded the same way.
    """
    dotted_name = ".".join((_PACKAGE_DOTTED_ROOT, *relative_path.removesuffix(".py").split("/")))
    cached = sys.modules.get(dotted_name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(dotted_name, _PACKAGE_DIR / relative_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {dotted_name!r} from {_PACKAGE_DIR / relative_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules.setdefault(dotted_name, module)
    return module


def log_and_continue(
    log: logging.Logger,
    exc: BaseException,
    *,
    reason: str,
    level: int = logging.WARNING,
) -> None:
    """Sanctioned log-and-continue (``utils/deliberate_swallow.py``), loaded lazily.

    Deliberately NOT ``from claude_code_hooks_daemon.utils.deliberate_swallow
    import log_and_continue``: THIS file is run standalone by file path
    (``resolve_venv.sh`` / ``venv_bootstrap.sh`` run ``python3 paths.py ...``
    during fresh-clone bootstrap) with no venv and no package on ``sys.path``,
    so a dotted import at module level would crash it at load. The helper's
    only dependency, ``escape_hatch``, is stdlib-only and is loaded first so
    its own dotted import resolves from ``sys.modules``. The error-hiding
    audit recognises the sanctioned form by this name.
    """
    _load_package_module_by_path("utils/escape_hatch.py")
    swallow = _load_package_module_by_path("utils/deliberate_swallow.py")
    swallow.log_and_continue(log, exc, reason=reason, level=level)


_install_layout_module: ModuleType | None = None


def _install_layout() -> ModuleType:
    """Load ``install_layout.py`` (this file's sibling) by file path.

    Deliberately NOT a ``from claude_code_hooks_daemon.daemon.install_layout
    import ...`` statement: THIS file is itself run standalone by
    ``resolve_venv.sh`` (``python3 paths.py resolve-venv ...``) during
    fresh-clone bootstrap, when no venv exists yet and nothing puts ``src/``
    on ``sys.path`` -- a dotted import would fail there exactly as it would
    in the venv-free ``signal`` entry point this rule was extracted for
    (Plan 00457, ``daemon/signal_standalone.py``, which loads this same
    sibling file the same way). Cached after the first call; registers
    under the module's real dotted name in ``sys.modules`` if nothing else
    got there first, so a normal import of
    ``claude_code_hooks_daemon.daemon.install_layout`` elsewhere in the same
    process shares one module object instead of two.
    """
    global _install_layout_module
    if _install_layout_module is not None:
        return _install_layout_module
    _install_layout_module = _load_package_module_by_path("daemon/install_layout.py")
    return _install_layout_module


def is_self_install_mode(project_path: Path) -> bool:
    """Whether ``project_path`` is a self-install (dogfood) checkout.

    True iff the daemon SOURCE tree is present at the project root
    (``{project_path}/src/claude_code_hooks_daemon``). The ONE definition of
    this test lives in ``install_layout.py`` (Plan 00457); this is a thin
    wrapper so existing callers of ``paths.is_self_install_mode`` keep
    working unchanged.
    """
    result = _install_layout().is_self_install_mode(project_path)
    assert isinstance(result, bool)  # loaded dynamically -- see _install_layout
    return result


def _get_untracked_dir(project_path: Path) -> Path:
    """
    Get the untracked directory for daemon runtime files.

    Detects self-install mode (daemon source at project root) to use the
    shorter path, avoiding unnecessary `.claude/hooks-daemon/` nesting.

    Args:
        project_path: Resolved absolute project directory path

    Returns:
        - Self-install mode: {project}/untracked
        - Normal mode: {project}/.claude/hooks-daemon/untracked
    """
    result = _install_layout().get_untracked_dir(project_path)
    assert isinstance(result, Path)  # loaded dynamically -- see _install_layout
    return result


_RUN_USER_DIR = re.compile(r"^/run/user/(\d+)(?:/|$)")
_WARNED_FOREIGN_OVERRIDES: set[tuple[str, str]] = set()


def foreign_override_reason(path: Path | str) -> str | None:
    """Why ``path`` cannot belong to the current user, or None when it can (Plan 00647).

    A path under another uid's ``/run/user/<N>``, or in an existing directory
    the current uid cannot write to, is a stale override copied from another
    seat: this user can never bind or write there. Root is exempt (it can bind
    anywhere), and writability, not ownership, is the test, so a bind-mounted
    directory another uid owns but this one can write stays usable. ``init.sh``
    applies the same rule, so the forwarder and the CLI agree.
    """
    text = str(path)
    uid = os.getuid()
    if uid == 0:
        return None
    match = _RUN_USER_DIR.match(text)
    if match is not None and int(match.group(1)) != uid:
        return f"it is under /run/user/{match.group(1)}, another user's runtime directory"
    parent = Path(text).parent
    try:
        if not parent.exists():
            return None
    except OSError as exc:
        return f"its directory {parent} cannot be inspected ({exc})"
    if not os.access(parent, os.W_OK):
        return f"its directory {parent} is not writable by uid {uid}"
    return None


def usable_env_override(var: str) -> str | None:
    """The value of override variable ``var``, or None when unset or foreign.

    A foreign override (see :func:`foreign_override_reason`) is ignored with a
    loud stderr warning, once per process per value, so the computed default
    is used and the session keeps working.
    """
    value = os.environ.get(var)
    if not value:
        return None
    reason = foreign_override_reason(value)
    if reason is None:
        return value
    if (var, value) not in _WARNED_FOREIGN_OVERRIDES:
        _WARNED_FOREIGN_OVERRIDES.add((var, value))
        print(
            f"WARNING: ignoring {var}={value}: {reason}. Using the computed default "
            "path instead. A stale override in .claude/hooks-daemon.env is the likely "
            "cause; remove it.",
            file=sys.stderr,
        )
    return None


def get_socket_path(project_dir: Path | str) -> Path:
    """
    Generate Unix socket path for project-specific daemon.

    SECURITY: Stored in daemon's untracked directory, not /tmp.
    Pattern: {project}/.claude/hooks-daemon/untracked/daemon.sock
    Container: {project}/.claude/hooks-daemon/untracked/daemon-{hash}.sock

    Can be overridden via CLAUDE_HOOKS_SOCKET_PATH environment variable
    (useful for testing to avoid collision with production daemon).

    Args:
        project_dir: Path to project directory (Path object or string)

    Returns:
        Path object for Unix socket file

    Example:
        >>> get_socket_path(Path('/home/dev/alpha'))
        Path('/home/dev/alpha/.claude/hooks-daemon/untracked/daemon.sock')
    """
    # An override (init.sh passes its own computation) is fitted like the default.
    if env_path := usable_env_override("CLAUDE_HOOKS_SOCKET_PATH"):
        return fit_socket_path(project_dir, Path(env_path))
    _get_untracked_dir(Path(project_dir).resolve()).mkdir(parents=True, exist_ok=True)
    return fit_socket_path(project_dir)


def fit_socket_path(project_dir: Path | str, requested: Path | str | None = None) -> Path:
    """THE socket path for ``project_dir``'s daemon, whoever asks (Plan 00628).

    ``requested`` is a path a caller names (``CLAUDE_HOOKS_SOCKET_PATH``, the
    ``--socket`` flag, ``daemon.socket_path``); ``None`` means the natural one
    in the untracked directory. A path over the AF_UNIX limit can never be
    bound, so it is replaced by this project's short fallback, which is
    exactly what every caller that did not name a path computes, so a daemon
    started with a forced path and a CLI that names none agree on one socket.
    """
    if requested is None:
        project_path = Path(project_dir).resolve()
        path = _get_untracked_dir(project_path) / f"daemon{_get_hostname_suffix()}.sock"
    else:
        path = Path(requested)
    if _over_socket_limit(path):
        return _get_fallback_runtime_dir(Path(project_dir).resolve(), "sock")
    return path


def fit_pid_path(project_dir: Path | str, requested: Path | str | None = None) -> Path:
    """The PID file path paired with :func:`fit_socket_path`, by the same rule.

    Decided on the PID path's OWN length: at exactly the limit the PID file
    stays put while its one-character-longer socket falls back (``init.sh``
    mirrors this boundary).
    """
    if requested is None:
        path = _get_untracked_dir(Path(project_dir).resolve()) / pid_file_name()
    else:
        path = Path(requested)
    if _over_socket_limit(path):
        return _get_fallback_runtime_dir(Path(project_dir).resolve(), "pid")
    return path


def _fitted_socket_path(project_path: Path, path: Path) -> Path:
    """``path``, or the fallback socket when it exceeds the AF_UNIX length limit."""
    return fit_socket_path(project_path, path)


def socket_path_paired_with(project_dir: Path | str, pid_file: Path) -> Path:
    """The socket of the daemon whose PID file is ``pid_file``, found as it binds it.

    The start lock guarding both files sits beside the socket, so this is
    also where that lock is. This host's PID file pairs with
    :func:`get_socket_path`; another host's (``daemon-{host}.pid``) with the
    ``.sock`` beside it, through the same length fallback. The socket name
    is one character longer than the PID file's, so a PID file path of
    exactly the limit stays put while its socket falls back (review 8, R8-3).
    """
    project_path = Path(project_dir).resolve()
    if pid_file == get_pid_path(project_path):
        return get_socket_path(project_path)
    return _fitted_socket_path(project_path, pid_file.with_suffix(".sock"))


# Worst-case length of "<event-file-name>.sock" across every wired event
# (Plan 00290 F3 fix, canary run 2). Kept as a literal constant here — NOT
# imported from constants/events.py — because this module must stay
# importable as a bare stdlib-only script (see the module-level bootstrap
# comment above ``_DAEMON_METADATA_FILENAME``); pulling in ANY submodule of
# the ``claude_code_hooks_daemon`` package triggers the package's own
# ``__init__.py``, which is pydantic-dependent. The invariant that this
# constant stays >= the real worst case is enforced by
# ``tests/unit/daemon/test_event_socket_paths.py``.
_EVENT_SOCKET_FILENAME_BUDGET = 30  # e.g. "post-tool-use-failure.sock" = 27 chars


def _event_socket_dir_fits(events_dir: Path) -> bool:
    """True iff EVERY wired event's socket path under ``events_dir`` fits
    the AF_UNIX length limit, using the worst-case filename length as a
    single conservative bound (the events dir is a single directory shared
    by every forwarder, so the fit/fallback decision is made once, not
    per-event — see :func:`get_event_socket_dir_from_untracked`)."""
    worst_case_len = len(str(events_dir)) + len("/") + _EVENT_SOCKET_FILENAME_BUDGET
    return worst_case_len <= _UNIX_SOCKET_PATH_LIMIT


def _get_event_socket_fallback_dir(untracked_dir: Path) -> Path:
    """Short fallback directory for per-event sockets (Plan 00290 F3 fix).

    Mirrors :func:`_get_fallback_runtime_dir`'s precedence
    (``$XDG_RUNTIME_DIR`` -> ``/run/user/{uid}`` -> ``/tmp``), keyed by a
    short hash of ``untracked_dir`` (deterministic and unique per project —
    the same value ``get_event_socket_dir_from_untracked`` would derive from
    either the project root or the untracked dir, since the two are related
    by a pure function). MD5 is used for a short path-identifier only
    (``usedforsecurity=False``).
    """
    dir_hash = hashlib.md5(str(untracked_dir).encode("utf-8"), usedforsecurity=False).hexdigest()[
        :8
    ]
    base_name = f"hooks-daemon-{dir_hash}-{_host_tag()}-events"
    root = _pick_short_path_root_dir(
        warn_message=(
            "Event socket dir too long and no private XDG_RUNTIME_DIR or /run/user/<uid> "
            "(owned by this user, mode 0700). Using this user's private directory under "
            "/tmp for per-event sockets. Set HOOKS_DAEMON_EVENTS_DIR to override."
        )
    )
    return root / base_name


# Plan 00290: per-event Unix sockets live in a sibling directory of the
# legacy daemon socket, one file per wired hook event. See
# CLAUDE/Plan/00290-rust-socket-relay-forwarder/DESIGN-socket-relay.md §1.1.
def get_event_socket_dir_from_untracked(untracked_dir: Path) -> Path:
    """Return the per-event socket directory given an already-resolved untracked dir.

    Internal DRY helper: :func:`get_event_socket_dir` calls this after
    resolving ``project_dir`` to its untracked directory. The daemon server
    calls this directly, since it only ever holds the untracked dir (via
    ``socket_path.parent``), never the project root.

    Returns:
        ``{untracked_dir}/events{suffix}`` where ``{suffix}`` is the same
        hostname suffix used by the legacy socket/PID/log files — UNLESS
        that natural path would push at least one wired event's socket past
        the AF_UNIX length limit, in which case a short fallback directory
        is returned instead (Plan 00290 F3 fix: on a standard, deeply-nested
        client layout the natural path routinely overflows well before the
        legacy socket does, silently leaving most events unbound with no
        fallback — the canary-observed bug this closes). See
        :func:`event_socket_dir_is_fallback` for the same decision exposed
        as a boolean, and DESIGN-socket-relay.md §1.1 for the caveat this
        fallback carries for a project shared across multiple hosts.
    """
    suffix = _get_hostname_suffix()
    natural = untracked_dir / f"events{suffix}"
    if _event_socket_dir_fits(natural):
        return natural
    return _get_event_socket_fallback_dir(untracked_dir)


def event_socket_dir_is_fallback(untracked_dir: Path) -> bool:
    """True iff :func:`get_event_socket_dir_from_untracked` resolves to the
    short fallback root rather than the natural ``events{suffix}`` sibling
    of the legacy socket (Plan 00290 F3 fix).

    Used by :mod:`install.forwarder_generator` to decide whether the
    generated relay guard can compute its events directory dynamically in
    bash (the natural-path case — correct on every host sharing an NFS-mounted
    project) or must bake the Python-resolved fallback literal instead (see
    that module's ``build_relay_guard_block`` for the three-way-agreement
    contract this maintains between this module, the generated bash guard,
    and the daemon's own bind decision).
    """
    suffix = _get_hostname_suffix()
    natural = untracked_dir / f"events{suffix}"
    return not _event_socket_dir_fits(natural)


#: Suffix of the file naming where the per-event sockets really are, written
#: beside the natural ``events{suffix}`` directory (Plan 00609). Twin of the
#: bash in ``install/forwarder_generator.py`` and ``.claude/init.sh``.
EVENTS_DIR_LOCATION_SUFFIX = ".location"


def events_dir_location_file(untracked_dir: Path) -> Path:
    """The file publishing the real per-event socket directory for ``untracked_dir``."""
    return untracked_dir / f"events{_get_hostname_suffix()}{EVENTS_DIR_LOCATION_SUFFIX}"


def publish_events_dir_location(untracked_dir: Path, events_dir: Path) -> None:
    """Record where this checkout's per-event sockets are bound, when not the natural place.

    Generated forwarders are machine independent (Plan 00609): they cannot carry
    the short fallback path used when the natural events directory overflows the
    AF_UNIX limit (it holds a runtime dir, a uid and hashes, none computable in
    bash without a spawn). They read this file instead: two lines, the untracked
    dir it was written for (so a copied checkout never trusts it) and the events
    directory. Written atomically. A natural events directory needs no file, so a
    stale one is removed.

    Raises:
        OSError: if the file cannot be written; the caller decides how loud that is.
    """
    location = events_dir_location_file(untracked_dir)
    if not event_socket_dir_is_fallback(untracked_dir):
        location.unlink(missing_ok=True)
        return
    # Imported here, not at module level: this file is also loaded by path with
    # no package on sys.path (the bootstrap decision, the standalone resolver),
    # and only the daemon itself ever publishes this file.
    from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

    scratch = unique_temp_path(location)
    try:
        scratch.write_text(f"{untracked_dir}\n{events_dir}\n")
        scratch.replace(location)
    except OSError:
        scratch.unlink(missing_ok=True)
        raise


def get_event_socket_dir(project_dir: Path | str) -> Path:
    """Return the sibling directory holding per-event Unix sockets (Plan 00290).

    Pattern: ``{untracked}/events{suffix}/`` — a sibling of the legacy
    ``daemon{suffix}.sock``, one socket file per wired hook event
    (``constants/events.py::wired_event_metas()``).

    Args:
        project_dir: Path to project directory.

    Returns:
        Path to the per-event socket directory (may not exist on disk).
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    return get_event_socket_dir_from_untracked(untracked_dir)


def get_event_socket_path_in_dir(events_dir: Path, event_file_name: str) -> Path | None:
    """Return the per-event socket path for ``event_file_name`` inside ``events_dir``.

    Applies the same AF_UNIX path-length fallback as :func:`get_socket_path`:
    when the natural path exceeds ``_UNIX_SOCKET_PATH_LIMIT``, returns
    ``None`` — per-event listeners are skipped entirely rather than
    relocated, so the legacy socket remains the only transport for that event
    (DESIGN-socket-relay.md §1.1).

    Args:
        events_dir: The per-event socket directory (see
            :func:`get_event_socket_dir`).
        event_file_name: The kebab-case forwarder name (e.g.
            ``"pre-tool-use"``) — identical to the ``.claude/hooks/`` filename
            for that event.

    Returns:
        Path to the per-event socket file, or ``None`` if it would exceed the
        AF_UNIX socket path length limit.
    """
    path = events_dir / f"{event_file_name}.sock"
    if len(str(path)) > _UNIX_SOCKET_PATH_LIMIT:
        return None
    return path


def get_event_socket_path(project_dir: Path | str, event_file_name: str) -> Path | None:
    """Return the per-event socket path for ``event_file_name`` (Plan 00290).

    Args:
        project_dir: Path to project directory.
        event_file_name: The kebab-case forwarder name (e.g.
            ``"pre-tool-use"``).

    Returns:
        Path to the per-event socket file, or ``None`` if it would exceed the
        AF_UNIX socket path length limit (see :func:`get_event_socket_path_in_dir`).
    """
    events_dir = get_event_socket_dir(project_dir)
    return get_event_socket_path_in_dir(events_dir, event_file_name)


def pid_file_name() -> str:
    """File name of THIS host's daemon pid file (``daemon-<host>.pid``).

    The one place the name is built, so a reader that must find the file
    without ``get_pid_path``'s ``mkdir`` side effect cannot drift from the
    daemon that writes it.
    """
    return f"daemon{_get_hostname_suffix()}.pid"


def get_pid_path(project_dir: Path | str) -> Path:
    """
    Generate PID file path for project-specific daemon.

    SECURITY: Stored in daemon's untracked directory, not /tmp.
    Pattern: {project}/.claude/hooks-daemon/untracked/daemon.pid
    Self-install: {project}/untracked/daemon.pid
    Container: daemon-{hostname}.pid

    Can be overridden via CLAUDE_HOOKS_PID_PATH environment variable
    (useful for testing to avoid collision with production daemon).

    Args:
        project_dir: Path to project directory (Path object or string)

    Returns:
        Path object for PID file

    Example:
        >>> get_pid_path(Path('/home/dev/alpha'))
        Path('/home/dev/alpha/.claude/hooks-daemon/untracked/daemon.pid')
    """
    # An override (init.sh passes its own computation) is fitted like the default.
    if env_path := usable_env_override("CLAUDE_HOOKS_PID_PATH"):
        return fit_pid_path(project_dir, Path(env_path))

    # Use daemon's untracked directory (secure, project-specific)
    # Self-install mode uses shorter path: {project}/untracked/
    # Normal mode uses: {project}/.claude/hooks-daemon/untracked/
    project_path = Path(project_dir).resolve()
    _get_untracked_dir(project_path).mkdir(parents=True, exist_ok=True)
    return pid_path_for(project_path)


def pid_path_for(project_dir: Path | str) -> Path:
    """Where ``project_dir``'s daemon records its pid, creating nothing.

    The single computation behind :func:`get_pid_path`, minus its ``mkdir`` and
    its ``CLAUDE_HOOKS_PID_PATH`` override (that variable names THIS process's
    daemon, not another checkout's). Includes the AF_UNIX-overflow relocation,
    so a read-only scan finds the file a daemon with a long project path really
    wrote rather than the one in its untracked directory.
    """
    return fit_pid_path(project_dir)


def get_log_path(project_dir: Path | str) -> Path:
    """
    Generate log file path for project-specific daemon.

    SECURITY: Stored in daemon's untracked directory, not /tmp.
    Pattern: {project}/.claude/hooks-daemon/untracked/daemon.log
    Self-install: {project}/untracked/daemon.log
    Container: daemon-{hostname}.log

    Can be overridden via CLAUDE_HOOKS_LOG_PATH environment variable
    (useful for testing to avoid collision with production daemon).

    Args:
        project_dir: Path to project directory (Path object or string)

    Returns:
        Path object for log file

    Example:
        >>> get_log_path(Path('/home/dev/alpha'))
        Path('/home/dev/alpha/.claude/hooks-daemon/untracked/daemon.log')
    """
    # Allow environment variable override for testing
    if env_path := os.environ.get("CLAUDE_HOOKS_LOG_PATH"):
        return Path(env_path)

    # Use daemon's untracked directory (secure, project-specific)
    # Self-install mode uses shorter path: {project}/untracked/
    # Normal mode uses: {project}/.claude/hooks-daemon/untracked/
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    untracked_dir.mkdir(parents=True, exist_ok=True)

    # Add hostname-based suffix for isolation
    suffix = _get_hostname_suffix()
    path = untracked_dir / f"daemon{suffix}.log"

    # Fallback if path exceeds AF_UNIX socket length limit (consistency with socket)
    if len(str(path)) > _UNIX_SOCKET_PATH_LIMIT:
        return _get_fallback_runtime_dir(project_path, "log")

    return path


def write_socket_discovery_file(project_dir: Path | str, socket_path: Path | str) -> None:
    """Write the actual socket path to a discovery file.

    When the daemon uses a fallback socket path (e.g., XDG_RUNTIME_DIR)
    because the default path exceeds the AF_UNIX length limit, bash hook
    forwarders (init.sh) need to discover the actual socket location.

    The discovery file is written to the default untracked directory
    (which init.sh can always compute) and contains the actual socket path.

    Args:
        project_dir: Path to project directory
        socket_path: Actual socket path the daemon is listening on
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    untracked_dir.mkdir(parents=True, exist_ok=True)

    suffix = _get_hostname_suffix()
    discovery_file = untracked_dir / f"daemon{suffix}.socket-path"

    try:
        discovery_file.write_text(str(socket_path))
        logger.debug("Wrote socket discovery file: %s -> %s", discovery_file, socket_path)
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"without the socket discovery file {discovery_file} clients fall back to the computed socket path; the daemon itself is unaffected",
        )


def read_socket_discovery_file(project_dir: Path | str) -> Path | None:
    """Read the socket path a running daemon published to its discovery file.

    The daemon writes its ACTUAL bound socket path here at every startup (see
    :func:`write_socket_discovery_file` / ``cli.cmd_start``). The discovery file
    lives at a deterministic location (untracked dir + hostname suffix) that does
    NOT depend on ``CLAUDE_HOOKS_SOCKET_PATH``, so a management CLI invoked
    WITHOUT the env override that ``init.sh`` sources can still find the socket a
    daemon is actually serving on. This is the Python-side counterpart to
    ``init.sh``'s discovery-file fallback — both consult the SAME file, keeping
    the hook forwarders and the management CLI in agreement when a stale
    ``hooks-daemon.env`` override pins a non-canonical socket name.

    Args:
        project_dir: Path to project directory

    Returns:
        The discovered socket path, or None when the discovery file is absent or
        empty (nothing published).
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    suffix = _get_hostname_suffix()
    discovery_file = untracked_dir / f"daemon{suffix}.socket-path"

    if not discovery_file.exists():
        return None
    try:
        content = discovery_file.read_text().strip()
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason="an unreadable socket discovery file means no discovered socket (None); the caller falls back to the computed default socket path",
        )
        return None
    return Path(content) if content else None


def cleanup_socket_discovery_file(project_dir: Path | str) -> None:
    """Remove the socket discovery file on daemon shutdown.

    Args:
        project_dir: Path to project directory
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    suffix = _get_hostname_suffix()
    discovery_file = untracked_dir / f"daemon{suffix}.socket-path"

    try:
        if discovery_file.exists():
            discovery_file.unlink()
            logger.debug("Removed socket discovery file: %s", discovery_file)
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"a socket discovery file {discovery_file} left behind is stale but harmless; the next daemon start overwrites it and shutdown must finish",
        )


def draining_marker_path(pid_path: Path, pid: int) -> Path:
    """The marker a daemon of ``pid`` writes beside ``pid_path`` once it begins shutting down."""
    return pid_path.with_name(f"{pid_path.name}.draining.{pid}")


_STAT_START_TIME_INDEX = 19  # field 22 of /proc/<pid>/stat, counted after the ')' of comm


def process_start_ticks(pid: int) -> str:
    """The start time of ``pid`` (field 22 of ``/proc/<pid>/stat``), or "" when unreadable.

    With the pid it identifies one process: a reused pid has another start time.
    """
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return ""
    fields = raw.rpartition(")")[2].split()
    if len(fields) <= _STAT_START_TIME_INDEX:
        return ""
    return fields[_STAT_START_TIME_INDEX]


def _marker_names_live_process(marker: Path, pid: int) -> bool:
    """True when ``marker`` was written by the process now holding ``pid``.

    A marker with no recorded start time (one a platform without ``/proc``
    wrote), or one that is empty or unparsable (no ``pid:`` form at all), is
    taken as the pid's own: only its age then bounds it. The conservative
    reading, as the marker is atomically written and so never half-seen.
    """
    try:
        text = marker.read_text()
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unreadable draining marker {marker} names no process, so it is not proof of a drain",
        )
        return False
    _head, separator, recorded = text.partition(":")
    if not separator:
        return True
    return recorded == process_start_ticks(pid)


def _marker_is_unparsable(marker: Path) -> bool:
    """True when ``marker`` is readable but holds no ``pid:starttime`` form (empty, say)."""
    try:
        return ":" not in marker.read_text()
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unreadable draining marker {marker} is not parsable, so the stale-marker check judges it by its process",
        )
        return False


def mark_draining(pid_path: Path, pid: int) -> None:
    """Record that daemon ``pid`` has begun shutting down and is draining in-flight calls.

    Written BEFORE the socket and PID file are unlinked, so no successor can
    see the daemon unlisted but unmarked. A daemon that goes on to be stopped
    while draining loses nothing it has not already lost. The marker holds
    ``pid:starttime`` so a later process reusing the pid is not mistaken for it.
    """
    marker = draining_marker_path(pid_path, pid)
    # Imported here, not at module level: this file is also loaded by path with
    # no package on sys.path.
    from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

    # Written beside the marker then renamed onto it: `write_text` truncates
    # first, and a reader in that window would see an empty marker.
    scratch = unique_temp_path(marker)
    try:
        scratch.write_text(f"{pid}:{process_start_ticks(pid)}")
        scratch.replace(marker)
    except OSError as e:
        scratch.unlink(missing_ok=True)
        log_and_continue(
            logger,
            e,
            reason=f"without the draining marker {marker} a successor's enforcement may stop this daemon before its drain ends; shutdown must finish",
        )


def clear_draining(pid_path: Path, pid: int) -> None:
    """Remove daemon ``pid``'s draining marker; a missing one is fine."""
    marker = draining_marker_path(pid_path, pid)
    try:
        marker.unlink(missing_ok=True)
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"a draining marker {marker} left behind expires on its own after the drain bound, and shutdown must finish",
        )


def is_draining(pid_path: Path, pid: int, max_age_seconds: float) -> bool:
    """True when daemon ``pid`` marked itself draining within ``max_age_seconds``.

    The caller passes a bound above the drain plus its margin
    (``Timeout.DAEMON_SHUTDOWN``): it keeps the spare finite, as a marker left
    by a daemon killed mid-drain, or outliving it under a reused pid, stops
    sparing once it is older. (A parameter, as this module is also run
    standalone and cannot import the package's constants.)
    """
    marker = draining_marker_path(pid_path, pid)
    try:
        age = time.time() - marker.stat().st_mtime
    except FileNotFoundError:
        return False
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unreadable draining marker {marker} is not proof of a drain, so the peer is not spared",
        )
        return False
    return age <= max_age_seconds and _marker_names_live_process(marker, pid)


def _marker_age(marker: Path) -> float:
    """Seconds since ``marker`` was modified; infinite when it cannot be statted (so: old)."""
    try:
        return time.time() - marker.stat().st_mtime
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"a draining marker {marker} that cannot be statted has no age, so it is taken as old",
        )
        return float("inf")


def remove_stale_draining_markers(pid_path: Path, max_age_seconds: float) -> None:
    """Remove every draining marker beside ``pid_path`` whose process is gone or was replaced.

    Run at daemon start: a daemon killed mid-drain leaves its marker, and the
    pid may since belong to another process. A marker it cannot parse is kept
    while it is younger than ``max_age_seconds`` (it may be a drain's own,
    seen mid-write), and removed once older.
    """
    prefix = f"{pid_path.name}.draining."
    for marker in pid_path.parent.glob(f"{prefix}*"):
        suffix = marker.name[len(prefix) :]
        if suffix.isdigit() and _marker_is_unparsable(marker):
            if _marker_age(marker) <= max_age_seconds:
                continue
        elif suffix.isdigit() and _marker_names_live_process(marker, int(suffix)):
            continue
        try:
            marker.unlink(missing_ok=True)
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=f"a stale draining marker {marker} left behind expires on its own after the drain bound, and start must finish",
            )


def is_pid_alive(pid: int) -> bool:
    """
    Check if process with given PID is running.

    Args:
        pid: Process ID to check

    Returns:
        True if process exists and is running
    """
    try:
        # Send signal 0 - no actual signal sent, just checks if process exists
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but we can't access it
        return True
    except (OSError, TypeError, ValueError) as e:
        log_and_continue(
            logger,
            e,
            reason="a PID liveness probe that cannot complete answers 'not alive', and the caller falls back to its stale-PID handling; nothing is lost beyond this one liveness answer",
            level=logging.DEBUG,
        )
        return False
    except Exception as e:
        log_and_continue(
            logger,
            e,
            reason="an unexpected error probing a PID answers 'not alive' so the caller takes its stale-PID path; it is logged at ERROR so a persistent cause is visible",
            level=logging.ERROR,
        )
        return False


def is_daemon_pid(pid: int) -> bool:
    """Return True iff ``pid`` names a live daemon SERVER process.

    ``os.kill(pid, 0)`` (used by :func:`is_pid_alive`) returns True for ANY
    live process with that PID. After a reboot or PID reuse a stale PID file
    can point at an unrelated live process — without this cross-check
    ``cmd_status`` would report RUNNING and ``cmd_stop`` would SIGTERM a
    process that is not our daemon. We confirm the PID's command line is a
    daemon-server invocation (``python -m {cli module} {start|restart}``) via
    the same matcher used by single-daemon enforcement.

    Args:
        pid: Process ID to verify.

    Returns:
        True only if the process exists AND its cmdline identifies a daemon
        server. False if the process is gone, inaccessible, or not a daemon.
    """
    # Deferred imports: ``paths.py`` MUST import with stdlib only because it is
    # loaded by the venv-bootstrap path under the SYSTEM interpreter (which has
    # no third-party deps). ``psutil`` and ``process_verification`` are only
    # needed at runtime once the venv is active.
    import psutil

    from claude_code_hooks_daemon.daemon.process_verification import _is_daemon_server_process

    try:
        cmdline = psutil.Process(pid).cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess) as e:
        log_and_continue(
            logger,
            e,
            reason="a process whose cmdline cannot be inspected (gone or access denied) cannot be shown to be the daemon, so it is reported as not a match, the conservative answer for an identity check",
            level=logging.DEBUG,
        )
        return False
    return _is_daemon_server_process(cmdline)


#: Linux's PID_MAX_LIMIT: ``/proc/sys/kernel/pid_max`` can never exceed it,
#: so a larger number names no process. Twin of init.sh's
#: ``_HOOKS_DAEMON_PID_MAX``.
PID_MAX_LIMIT = 4_194_304

_PID_TEXT = re.compile(r"[1-9][0-9]{0,6}")


def parse_pid_text(text: str) -> int | None:
    """The pid a PID file's text names, or None when the file is CORRUPT.

    Only the digits of one pid a daemon could hold qualify, optionally
    followed by newlines (Plan 00466 round 4, Sh-B). ``0`` and negative
    numbers are process GROUPS to ``kill(2)``, so ``kill -0`` on them
    succeeds against the caller's own group; ``1`` is init; anything else is
    not a pid. None of these can ever count as a running daemon. Twin of
    init.sh's ``_hooks_daemon_is_pid_text``.
    """
    stripped = text.rstrip("\n")
    if not _PID_TEXT.fullmatch(stripped):
        return None
    pid = int(stripped)
    if pid <= 1 or pid > PID_MAX_LIMIT:
        return None
    return pid


@dataclass(frozen=True)
class PidRecord:
    """The live pid a PID file names, and when the file was last written.

    A daemon writes its PID file after it has started, so a process that
    started later holds the pid reused since (review 10, R10-3).
    """

    pid: int
    written_at: float


@dataclass(frozen=True)
class PidFileText:
    """A PID file's text, or why there is none.

    ``text`` is None both for a file that is absent and for one that cannot
    be read; ``unreadable`` holds the error only for the second, which is
    never proof the file names no process.
    """

    text: str | None
    unreadable: str | None = None


def read_pid_file_text(pid_path: Path) -> PidFileText:
    """The text of ``pid_path``, as :class:`PidFileText`."""
    try:
        return PidFileText(text=pid_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return PidFileText(text=None)
    except (OSError, UnicodeDecodeError) as exc:
        return PidFileText(text=None, unreadable=str(exc))


def read_pid_file(pid_path: Path | str, verify_daemon: bool = False) -> int | None:
    """
    Read PID from file and verify process is alive.

    Args:
        pid_path: Path to PID file (Path object or string)
        verify_daemon: When True, additionally require that the live PID's
            command line identifies a daemon SERVER process (guards against a
            stale PID file pointing at an unrelated process after reboot /
            PID reuse).

    A stale or corrupt file is never removed here: removal happens only
    under the start lock (``server.remove_stale_pid_file``, and ``cmd_stop``),
    and a starting daemon overwrites it.

    Returns:
        PID if file exists and process is alive (and, when ``verify_daemon`` is
        set, is a daemon server), None otherwise. A corrupt file
        (:func:`parse_pid_text`) is never running.
    """
    record = read_pid_record(pid_path, verify_daemon)
    return None if record is None else record.pid


def read_pid_record(pid_path: Path | str, verify_daemon: bool = False) -> PidRecord | None:
    """As :func:`read_pid_file`, with when the file was last written.

    The time is read from the open file before its text, so a file rewritten
    in between gives an older time than its pid, which only refuses more.
    """
    pid_path = Path(pid_path)
    try:
        with pid_path.open() as f:
            written_at = os.fstat(f.fileno()).st_mtime
            text = f.read()

        pid = parse_pid_text(text)
        if pid is None:
            logger.debug("Corrupt PID file %s: %r", pid_path, text)
            return None

        if not is_pid_alive(pid):
            # Stale, and left in place (round 4, N160): only a holder of the
            # start lock may remove it, since a start writes its pid under
            # that lock. A starting daemon overwrites it.
            return None

        if verify_daemon and not is_daemon_pid(pid):
            # Alive but NOT our daemon (PID reuse / stale file): not running.
            # The file stays (round 4, N139-A): its pid is alive.
            logger.debug("PID %d in %s is alive but is not a daemon server", pid, pid_path)
            return None

        return PidRecord(pid=pid, written_at=written_at)
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as e:
        log_and_continue(
            logger,
            e,
            reason="a corrupt PID file is treated as no PID (None), the same answer as an absent file",
            level=logging.DEBUG,
        )
        return None
    except (OSError, PermissionError) as e:
        log_and_continue(
            logger,
            e,
            reason="an unreadable PID file is treated as no PID (None), the same answer as an absent file",
            level=logging.DEBUG,
        )
        return None


def write_pid_file(pid_path: Path | str, pid: int) -> None:
    """
    Write PID to file.

    Args:
        pid_path: Path to PID file (Path object or string)
        pid: Process ID to write
    """
    pid_path = Path(pid_path)
    with pid_path.open("w") as f:
        f.write(str(pid))


def cleanup_socket(socket_path: Path | str) -> None:
    """
    Remove Unix socket file if it exists.

    Args:
        socket_path: Path to socket file (Path object or string)
    """
    try:
        socket_path = Path(socket_path)
        if socket_path.exists():
            socket_path.unlink()
    except (OSError, PermissionError) as e:
        log_and_continue(
            logger,
            e,
            reason=f"a socket {socket_path} that cannot be removed is rebound or replaced by the next daemon start, and shutdown must finish",
        )
    except Exception as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unexpected error removing socket {socket_path} must not abort shutdown; the next start replaces a stale socket",
            level=logging.ERROR,
        )


def cleanup_pid_file(pid_path: Path | str, pid: int) -> None:
    """
    Remove the PID file only while it still holds ``pid``.

    A daemon started after ``pid`` was found gone writes its own pid here,
    and removing that file would orphan the live successor (Plan 00466
    round 2, S2). A file that names another pid, or no readable pid, is left.

    Args:
        pid_path: Path to PID file (Path object or string)
        pid: The pid the caller found stopped or stale
    """
    try:
        pid_path = Path(pid_path)
        if not pid_path.exists():
            return
        held = pid_path.read_text().strip()
        if held != str(pid):
            logger.debug("PID file %s now holds %r, not %d; leaving it", pid_path, held, pid)
            return
        pid_path.unlink()
    except (OSError, PermissionError) as e:
        log_and_continue(
            logger,
            e,
            reason=f"a PID file {pid_path} that cannot be removed is detected as stale by the next start (dead PID), and shutdown must finish",
        )
    except Exception as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unexpected error removing PID file {pid_path} must not abort shutdown; the next start treats a dead PID as stale",
            level=logging.ERROR,
        )


# Prefix for all daemon runtime files
_DAEMON_FILE_PREFIX = "daemon-"

# Filename for the cleanup status file read by the startup_cleanup statusline handler
_CLEANUP_STATUS_FILENAME = "cleanup_status.json"


def cleanup_stale_daemon_files(project_dir: Path | str, max_age_days: int = 7) -> int:
    """Remove daemon runtime files that haven't been touched within max_age_days.

    Active daemons call touch_daemon_files() periodically to keep their files
    fresh. Files whose mtime has aged past the cutoff belong to dead containers
    and are safe to remove.

    This is deliberately NOT hostname-based: multiple containers can legitimately
    share a single codebase, so removing by hostname would break live daemons.

    Args:
        project_dir: Path to project directory
        max_age_days: Files older than this many days are removed (default 7)

    Returns:
        Number of stale files removed
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)

    if not untracked_dir.is_dir():
        return 0

    cutoff = time.time() - (max_age_days * 86400)
    removed = 0

    for filepath in untracked_dir.iterdir():
        if not filepath.name.startswith(_DAEMON_FILE_PREFIX):
            continue
        try:
            if filepath.stat().st_mtime < cutoff:
                filepath.unlink()
                removed += 1
                logger.info("Removed stale daemon file: %s", filepath)
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=f"a stale daemon file {filepath} that cannot be removed is retried by the next sweep, and the sweep carries on with the remaining files",
            )
        except Exception as e:
            log_and_continue(
                logger,
                e,
                reason=f"an unexpected error on {filepath} must not stop the sweep of the remaining files; the next sweep retries it",
                level=logging.ERROR,
            )

    if removed:
        logger.info(
            "Cleaned up %d stale daemon file(s) (older than %d days)", removed, max_age_days
        )

    return removed


# Plan 00517 Task 4.3: a per-host runtime set is ``daemon-<id>.{sock,pid,
# sock.start.lock,socket-path}`` plus ``events-<id>/``, ``<id>`` being the
# sanitised hostname (a container id, in a container). The non-greedy id
# anchors on the longest known suffix, so a dotted hostname stays one id.
_RUNTIME_SET_FILE = re.compile(r"^daemon-(?P<id>.+?)\.(?:sock\.start\.lock|socket-path|sock|pid)$")
_EVENTS_DIR_PREFIX = "events-"
_SOCKET_PROBE_TIMEOUT_SECONDS = 1.0
# A peer's start writes its start lock, then its pid and sockets; a set with any
# member written inside this window may be mid-start, and is left for later.
_RUNTIME_SET_GRACE_SECONDS = 60.0


def _socket_is_dead(path: Path) -> bool:
    """True only when a connection to ``path`` is refused or the file is gone.

    Anything else (a connect that succeeds, times out, is denied, or whose path
    is unusable) is NOT proof the socket is dead, so the caller keeps its set.
    """
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(_SOCKET_PROBE_TIMEOUT_SECONDS)
    try:
        probe.connect(str(path))
    except (ConnectionRefusedError, FileNotFoundError):
        return True
    except OSError:
        return False
    finally:
        probe.close()
    return False


def _runtime_set_members(untracked_dir: Path) -> dict[str, list[Path]]:
    """Group the per-host runtime files and ``events-<id>/`` dirs by host id."""
    sets: dict[str, list[Path]] = {}
    for entry in sorted(untracked_dir.iterdir()):
        if entry.is_dir():
            if entry.name.startswith(_EVENTS_DIR_PREFIX) and entry.name != _EVENTS_DIR_PREFIX:
                sets.setdefault(entry.name[len(_EVENTS_DIR_PREFIX) :], []).append(entry)
            continue
        match = _RUNTIME_SET_FILE.match(entry.name)
        if match:
            sets.setdefault(match.group("id"), []).append(entry)
    return sets


def _newest_mtime(members: list[Path]) -> float:
    """The latest modification time among the members and any events-dir contents."""
    newest = 0.0
    for member in members:
        newest = max(newest, member.lstat().st_mtime)
        if member.is_dir():
            for inner in member.iterdir():
                newest = max(newest, inner.lstat().st_mtime)
    return newest


def _set_sockets(untracked_dir: Path, ident: str, members: list[Path]) -> list[Path]:
    """Every socket a set could be serving: its own, its events dir's, its discovery file's."""
    sockets = [m for m in members if not m.is_dir() and m.name.endswith(".sock")]
    for member in members:
        if member.is_dir():
            sockets.extend(sorted(member.glob("*.sock")))
    discovery = untracked_dir / f"daemon-{ident}.socket-path"
    if discovery in members:
        try:
            named = discovery.read_text().strip()
        except OSError:
            # An unreadable discovery file may name a live socket this probe
            # cannot see, so the set is not provably dead.
            return [discovery]
        if named and Path(named) not in sockets:
            sockets.append(Path(named))
    return sockets


def _is_under(path: Path, directory: Path) -> bool:
    """True when ``path`` lies inside ``directory`` (lexically, after resolving both)."""
    resolved, root = str(path.resolve()), str(directory.resolve())
    return resolved == root or resolved.startswith(root + os.sep)


def _runtime_set_is_dead(
    untracked_dir: Path,
    ident: str,
    members: list[Path],
    min_age_seconds: float,
    now: float,
) -> bool:
    """True only when the set is PROVEN dead from here; every doubt keeps it.

    Proven dead means: nothing in it was written inside the grace window, EVERY
    socket it holds lies under ``untracked_dir`` and is refused or absent there,
    and its pid file does not name a verified daemon. A socket or discovery path
    OUTSIDE ``untracked_dir`` (a fallback runtime dir, ``/run/user/N``, ``/tmp``)
    lives in a namespace this container may not share, so a refused connect to it
    proves nothing and the set is kept (fail closed).
    """
    if now - _newest_mtime(members) < min_age_seconds:
        return False
    for sock in _set_sockets(untracked_dir, ident, members):
        if not _is_under(sock, untracked_dir) or not _socket_is_dead(sock):
            return False
    pid_file = untracked_dir / f"daemon-{ident}.pid"
    return not (pid_file in members and read_pid_file(pid_file, verify_daemon=True) is not None)


def peer_runtime_sets_not_proven_dead(
    project_dir: Path | str,
    min_age_seconds: float = _RUNTIME_SET_GRACE_SECONDS,
) -> list[str]:
    """Host ids of OTHER hosts' runtime sets that are not proven dead.

    A non-empty answer means a peer may share this checkout (a container on the
    same bind mount), whose processes ``/proc`` here cannot see.
    """
    untracked_dir = _get_untracked_dir(Path(project_dir).resolve())
    if not untracked_dir.is_dir():
        return []
    own_id = _get_hostname_suffix().removeprefix("-")
    now = time.time()
    return [
        ident
        for ident, members in _runtime_set_members(untracked_dir).items()
        if ident != own_id
        and not _runtime_set_is_dead(untracked_dir, ident, members, min_age_seconds, now)
    ]


def sweep_dead_runtime_sets(
    project_dir: Path | str,
    min_age_seconds: float = _RUNTIME_SET_GRACE_SECONDS,
) -> list[Path]:
    """Remove other hosts' dead runtime sets from the daemon's untracked dir.

    Plan 00517 Task 4.3. Socket and pid paths are keyed by hostname, so every
    container restart leaves the previous host's set behind. A set (anything but
    this host's own) is removed only when it is PROVEN dead
    (:func:`_runtime_set_is_dead`): every socket in it is under the untracked dir
    and refuses a connection, and its pid file does not name a live daemon. A
    listening socket, which a host view sharing the checkout keeps, spares the
    whole set, as does any socket outside the tree and any member written within
    ``min_age_seconds`` (a start in progress). Each removal is logged; one that
    fails is skipped and retried next start.

    Returns:
        The paths removed.
    """
    untracked_dir = _get_untracked_dir(Path(project_dir).resolve())
    if not untracked_dir.is_dir():
        return []
    own_id = _get_hostname_suffix().removeprefix("-")
    now = time.time()
    removed: list[Path] = []
    for ident, members in _runtime_set_members(untracked_dir).items():
        if ident == own_id:
            continue
        if not _runtime_set_is_dead(untracked_dir, ident, members, min_age_seconds, now):
            continue
        for member in members:
            try:
                if member.is_dir():
                    shutil.rmtree(member)
                else:
                    member.unlink()
            except OSError as e:
                log_and_continue(
                    logger,
                    e,
                    reason=f"a dead runtime file {member} that cannot be removed is retried by the next start's sweep, and the sweep carries on with the rest of the set",
                )
                continue
            logger.info("Removed dead runtime file of host %s: %s", ident, member)
            removed.append(member)
    return removed


# Per-session runtime subdirectories under the daemon untracked dir. Each
# accumulates one file per session id (thread-registry, context-sidecar,
# downgrade-indicator) or per hook event (payload-capture); the writers never
# delete their own files (thread_registry/context_sidecar only SKIP stale
# entries at read time, they do not unlink them), so a dead session's file
# leaks forever without this sweep. The names mirror the writer modules' own
# subdir constants (thread_registry._REGISTRY_SUBDIR,
# context_sidecar._SIDECAR_SUBDIR, payload_capture._DEFAULT_SUBDIR,
# downgrade_state._STATE_SUBDIR) and are duplicated here as a plain tuple so
# this low-level module never imports handler code (avoiding an import cycle).
#
# Plan 00319 F7: downgrade-indicator/ is read through the shared
# `MtimeCachedFile` gate (mtime_cache.py), which caches one entry per DISTINCT
# path it has ever been asked to read and never evicts one on its own — so a
# session's file leaking here doubled as an unbounded in-memory cache entry,
# not just an on-disk one. Reaping the file here is necessary; `MtimeCachedFile`
# also self-evicts a cache entry once its file goes missing (mtime_cache.py),
# so the two together keep BOTH the disk and the cache bounded by live sessions.
#
# spend-offsets/ (Plan 00471) holds one offset-cache sidecar per transcript
# (spend_ledger.OFFSETS_SUBDIR).
_SESSION_RUNTIME_SUBDIRS = (
    "thread-registry",
    "context-sidecar",
    "payload-capture",
    "downgrade-indicator",
    "spend-offsets",
)

# Writers that keep one DIRECTORY per session rather than one file. They need
# the directory-aware primitive: prune_directory filters on is_file(), so
# listing a nested writer above would look like retention and prune nothing
# (Plan 00452, and the defect class behind issue #52). Both are the spend
# ledger (Plan 00471): spend-ledger/ is spend_ledger.LEDGER_SUBDIR and
# cache-sidecar/ holds its per-agent rows. They are the evidence the deferred
# spend-lever decisions are read from, so they age out after their own, longer
# ``ledger_max_age_days``.
_SPEND_LEDGER_DIR_SUBDIRS = ("cache-sidecar", "spend-ledger")


def cleanup_stale_session_dirs(
    project_dir: Path | str,
    max_age_days: int = 7,
    now: float | None = None,
    ledger_max_age_days: int = 90,
) -> int:
    """Age out per-session runtime files under the untracked dir.

    ``thread-registry/`` and ``context-sidecar/`` accumulate one JSON file per
    session that their writers never delete (they only skip stale entries at
    read time); ``payload-capture/`` holds per-event capture files. A file
    untouched for ``max_age_days`` belongs to a dead session and is removed.
    The spend ledger's session directories go after ``ledger_max_age_days``.
    Reuses the shared ``prune_directory`` retention primitive (Plan 00181) so
    all age-based pruning logic lives in one place. Missing subdirs are a no-op.

    Args:
        project_dir: Path to project directory.
        max_age_days: Files older than this many days are removed (default 7).
        now: Epoch time to compare mtimes against (defaults to the wall clock;
            injectable for tests).
        ledger_max_age_days: Spend-ledger session directories older than this
            many days are removed (default 90, ``daemon.spend_ledger_retention_days``).

    Returns:
        Total number of stale session runtime files removed.
    """
    # Deferred import (mirrors the Plan 00103 tomllib deferral enforced by
    # test_paths_import_under_310): paths.py is bootstrap-critical and is
    # imported at module top by the standalone `python3 paths.py resolve-venv`
    # wrapper path. A TOP-LEVEL `from ...utils.retention import ...` would drag
    # the whole `utils/__init__` eager chain into paths.py's module load,
    # creating an import-order-sensitive partial-initialisation failure under
    # coverage's eager full-import. Importing here (call time) keeps module
    # load light and the full package graph is always initialised by then.
    from claude_code_hooks_daemon.utils.retention import (
        prune_directory,
        prune_subdirectories,
    )

    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)

    if not untracked_dir.is_dir():
        return 0

    current = time.time() if now is None else now
    max_age_seconds = max_age_days * 86400
    removed = 0
    for subdir_name in _SESSION_RUNTIME_SUBDIRS:
        subdir = untracked_dir / subdir_name
        removed += len(prune_directory(subdir, max_age_seconds=max_age_seconds, now=current))

    ledger_max_age_seconds = ledger_max_age_days * 86400
    for subdir_name in _SPEND_LEDGER_DIR_SUBDIRS:
        subdir = untracked_dir / subdir_name
        removed += len(
            prune_subdirectories(subdir, max_age_seconds=ledger_max_age_seconds, now=current)
        )

    if removed:
        logger.info(
            "Cleaned up %d stale session runtime file(s) (older than %d days)",
            removed,
            max_age_days,
        )

    return removed


def touch_daemon_files_in_dir(untracked_dir: Path) -> None:
    """Touch the current daemon's runtime files in a known untracked directory.

    Inner implementation used by both touch_daemon_files() (project-path API)
    and the server's periodic task (socket-path API).

    Args:
        untracked_dir: The untracked directory containing daemon runtime files
    """
    if not untracked_dir.is_dir():
        return

    suffix = _get_hostname_suffix()
    current_prefix = f"daemon{suffix}."

    for filepath in untracked_dir.iterdir():
        if not filepath.name.startswith(current_prefix):
            continue
        try:
            filepath.touch()
            logger.debug("Touched daemon file: %s", filepath)
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=f"an untouched {filepath} only ages toward the stale-file sweep sooner; the other files are still touched and a live daemon recreates what it needs",
                level=logging.DEBUG,
            )


def touch_daemon_files(project_dir: Path | str) -> None:
    """Touch the current daemon's runtime files to mark them as active.

    Called periodically by the running daemon so that cleanup_stale_daemon_files()
    can distinguish live containers (recently touched) from dead ones (aged out).

    Only touches files belonging to the current hostname instance.

    Args:
        project_dir: Path to project directory
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)
    touch_daemon_files_in_dir(untracked_dir)


def write_cleanup_status(project_dir: Path | str, total_removed: int) -> None:
    """Write cleanup result to a JSON file for the statusline handler.

    The startup_cleanup statusline handler reads this file to briefly display
    a cleanup summary after daemon startup.

    Args:
        project_dir: Path to project directory
        total_removed: Total number of stale files removed during startup cleanup
    """
    project_path = Path(project_dir).resolve()
    untracked_dir = _get_untracked_dir(project_path)

    try:
        untracked_dir.mkdir(parents=True, exist_ok=True)
        status_file = untracked_dir / _CLEANUP_STATUS_FILENAME
        status_file.write_text(json.dumps({"count": total_removed, "timestamp": time.time()}))
        logger.debug("Wrote cleanup status: %d files removed", total_removed)
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason="the cleanup status file only feeds the status line's removed-files count; the cleanup itself has already happened",
        )


def _collect_hostname_suffixed_venvs(untracked_dir: Path) -> list[tuple[Path, str]]:
    """Return ``[(venv_dir, hostname_suffix), ...]`` for hostname-suffixed venvs.

    Plan 00104 Phase 7 Task 7.1 — used by ``_cli_resolve_venv`` to fail
    fast on multi-host NFS deployments. Pattern matched:
    ``venv-[<slug>-]py{MM}-{hex}-<hostname>``. Fingerprint-only venvs
    (``venv-py311-deadbeef``) do NOT match and are skipped, so a healthy
    single-host install never trips the check.
    """
    if not untracked_dir.is_dir():
        return []
    matches: list[tuple[Path, str]] = []
    for entry in sorted(untracked_dir.iterdir()):
        if not entry.is_dir():
            continue
        match = _HOSTNAME_SUFFIX_VENV_PATTERN.match(entry.name)
        if match is not None:
            matches.append((entry, match.group(1)))
    return matches


def _cli_resolve_venv(args: argparse.Namespace) -> int:
    """CLI handler for the ``resolve-venv`` subcommand.

    Plan 00100 Task 2.3: Python SSOT entry point that bash wrappers shell out
    to. Prints the resolved ``bin/python`` path to stdout on success (exit 0),
    or a per-step diagnostic trace to stderr on failure (exit 1).

    Plan 00100 Task 2.4: when ``--fallback-target`` is set, a miss returns
    the fingerprint-keyed creation target (exit 0) instead of exit 1 — this
    is what ``scripts/venv-include.bash::ensure_venv`` needs when no venv
    has been created yet on a fresh project.

    Plan 00104 Phase 7 Task 7.1: multi-host NFS fail-fast. When ``HOSTNAME``
    is unset and ``$daemon_dir/untracked/`` contains two or more
    hostname-suffixed sibling venvs, the resolver cannot disambiguate
    without corrupting one host's state. Exit non-zero with both hostnames
    listed in stderr so the operator picks one explicitly via
    ``HOSTNAME=...``.
    """
    daemon_dir = Path(args.daemon_dir) if args.daemon_dir else Path.cwd()
    fallback_target: bool = getattr(args, "fallback_target", False)

    if not os.environ.get("HOSTNAME", "").strip():
        suffixed = _collect_hostname_suffixed_venvs(daemon_dir / "untracked")
        distinct_hostnames = sorted({hostname for _, hostname in suffixed})
        if len(distinct_hostnames) >= 2:
            print(
                "resolve-venv: HOSTNAME unset and multiple hostname-suffixed "
                f"venvs found under {daemon_dir / 'untracked'}: "
                f"{', '.join(distinct_hostnames)}. "
                "Set HOSTNAME=<one-of-these> explicitly to disambiguate "
                "before re-invoking the resolver "
                "(multi-host NFS deployments require an explicit hostname).",
                file=sys.stderr,
            )
            return 2

    resolved, steps = resolve_existing_venv_python_with_diagnostics(daemon_dir)
    if resolved is not None:
        print(str(resolved))
        return 0

    if fallback_target:
        fingerprint = python_venv_fingerprint(daemon_dir)
        print(str(daemon_dir / "untracked" / f"venv-{fingerprint}" / "bin" / "python"))
        return 0

    print(
        "resolve-venv: no usable venv found. Precedence trace:",
        file=sys.stderr,
    )
    for step in steps:
        print(f"  {step}", file=sys.stderr)
    return 1


#: ``check-venv-fresh`` exit for a venv PROVEN built for another source: its
#: metadata is readable and its ``lock_hash`` differs. Spelled again in
#: ``scripts/install/venv.sh`` (``VENV_LOCK_HASH_STALE_RC``), which must rebuild
#: such a venv without consulting the legacy stamp (Plan 00474 N469).
CHECK_VENV_FRESH_EXIT_STALE = 3


def _cli_check_venv_fresh(args: argparse.Namespace) -> int:
    """CLI handler for the ``check-venv-fresh`` subcommand.

    Plan 00100 Task 3.7 — downgrade safety. Exit 0 when the venv's
    ``.daemon-metadata.json`` records a ``lock_hash`` that matches the
    current project state; :data:`CHECK_VENV_FRESH_EXIT_STALE` when it records
    a different one; exit 1 when nothing is proven (no venv, no usable
    metadata, no pyproject.toml — callers fall back to stamp comparison).

    A venv whose interpreter fails :func:`venv_interpreter_usable` (Plan 00555:
    drifted ``major.minor``, or cannot run) is stale whatever its ``lock_hash``
    says: an unchanged lock does not make a venv usable.

    ``lock_hash`` is the authoritative freshness signal; the legacy
    ``.daemon-version`` stamp only tracks daemon SemVer and must not
    trigger a rebuild when dependencies are unchanged.
    """
    venv_path = Path(args.venv_path)
    daemon_dir = Path(args.daemon_dir) if args.daemon_dir else Path.cwd()

    if not venv_path.is_dir():
        print(
            f"check-venv-fresh: venv dir does not exist: {venv_path}",
            file=sys.stderr,
        )
        return 1

    metadata = _read_venv_metadata_stdlib(venv_path)
    if metadata is None:
        print(
            f"check-venv-fresh: no usable {_DAEMON_METADATA_FILENAME} in {venv_path}",
            file=sys.stderr,
        )
        return 1

    current_lock_hash = _compute_project_lock_hash_stdlib(daemon_dir)
    if current_lock_hash is None:
        print(
            f"check-venv-fresh: cannot compute current lock_hash "
            f"(no {_PYPROJECT_FILENAME} at {daemon_dir})",
            file=sys.stderr,
        )
        return 1

    interpreters = [
        venv_path / "bin" / name
        for name in ("python", "python3")
        if os.path.lexists(venv_path / "bin" / name)
    ]
    if interpreters and not any(venv_interpreter_usable(path) for path in interpreters):
        print(
            f"check-venv-fresh: no interpreter in {venv_path / 'bin'} is usable "
            "(cannot run, or runs another Python major.minor than pyvenv.cfg records)",
            file=sys.stderr,
        )
        return CHECK_VENV_FRESH_EXIT_STALE

    if metadata["lock_hash"] == current_lock_hash:
        return 0

    print(
        f"check-venv-fresh: lock_hash mismatch "
        f"(venv={metadata['lock_hash'][:15]}..., "
        f"current={current_lock_hash[:15]}...)",
        file=sys.stderr,
    )
    return CHECK_VENV_FRESH_EXIT_STALE


# Plan 00517 Task 3.1: the ONE definition of a stale venv. Every caller (the
# upgrade cleanup, restart and provision cleanup, ``prune-venvs``, ``disk-usage``,
# the daemon-start advisory, the SessionStart advisory) asks ``classify_venv``.
VENV_STALE = "stale"  # positively proven stale: safe to remove
VENV_UNPROVEN = "unproven"  # cannot be proven stale: surfaced, removed once confirmed safe
VENV_KEEP = "keep"  # live, current, or not decidable: left alone

_LEGACY_BARE_VENV_DIR_NAME = "venv"


def current_venv_dir(daemon_dir: Path | str) -> Path:
    """Return the venv directory the resolver selects for ``daemon_dir``.

    The one answer to "which venv does this daemon run from": the directory of
    :func:`resolve_existing_venv_python` (``bin/python`` -> ``bin`` -> venv dir),
    the same resolver bash ``ensure_venv`` and ``init.sh`` agree with. The path
    is not resolved and may not exist when nothing is provisioned yet. Callers
    that name or mark the current venv (``list-venvs``, ``prune-venvs``) ask
    this and never hash a fingerprint from another root: venvs are keyed on the
    DAEMON dir, which differs from the project root in a client install.
    """
    return resolve_existing_venv_python(daemon_dir).parent.parent


def live_venv_realpaths(daemon_dir: Path | str) -> frozenset[Path]:
    """Return the real directories of the venvs that are live right now.

    Two sources, both identified by the venv DIRECTORY: the venv the resolver
    (:func:`resolve_existing_venv_python`, Plan 00184) selects, and the venv of
    the running interpreter (``sys.prefix``). A venv's ``bin/python`` is a
    symlink to the system interpreter, so resolving THAT yields the
    interpreter's prefix (``/usr``) and never matches the venv (Plan 00517
    Task 3.0): the directory is taken from the unresolved path
    (``bin/python`` -> ``bin`` -> venv dir) and only the directory itself is
    resolved.

    ``resolve_existing_venv_python`` never raises and returns a best-effort
    path without an existence check on its override and legacy branches, so a
    result that is not a usable interpreter (:func:`venv_interpreter_usable`:
    missing, unable to run, or running another ``major.minor`` than its venv
    records) IS the "nothing live is provisioned" signal.
    """
    live: set[Path] = {Path(sys.prefix).resolve()}
    python_path = resolve_existing_venv_python(daemon_dir)
    if venv_interpreter_usable(python_path):
        live.add(python_path.parent.parent.resolve())
    return frozenset(live)


def classify_venv(
    venv_dir: Path,
    current_slug: str,
    current_hash: str | None,
    live: frozenset[Path],
) -> tuple[str, str]:
    """Classify one ``venv`` / ``venv-*`` directory: ``(verdict, reason)``.

    - ``keep``: the venv is live (``live`` holds real directories), or its
      ``lock_hash`` matches the current source, or the current ``lock_hash``
      cannot be computed so nothing can be judged.
    - ``stale``: a venv whose interpreter now runs a ``major.minor`` other than
      the one its ``pyvenv.cfg`` records (Plan 00555), checked once the slug is
      this view's (or absent); the legacy bare ``venv/`` directory, or a venv whose slug is
      this view's (or absent), whose metadata is readable and whose
      ``lock_hash`` differs from ``current_hash``.
    - ``unproven``: the code cannot prove it stale, because its slug belongs to
      another view or its metadata is missing or unreadable. It is surfaced
      with evidence for the running agent to judge, never removed silently.
    """
    if venv_dir.resolve() in live:
        return VENV_KEEP, "live: the running daemon or the resolver uses it"
    if venv_dir.name == _LEGACY_BARE_VENV_DIR_NAME:
        return VENV_STALE, "legacy-name: the pre-v3.7.0 untracked/venv layout"
    if current_hash is None:
        return VENV_KEEP, "cannot compute the current lock_hash"
    eligible, skip_reason = _venv_slug_eligible(venv_dir, current_slug)
    if not eligible:
        return VENV_UNPROVEN, skip_reason or "slug belongs to another view"
    drift = venv_interpreter_drift(venv_dir)
    if drift is not None:
        return VENV_STALE, drift
    metadata = _read_venv_metadata_stdlib(venv_dir)
    if metadata is None:
        return VENV_UNPROVEN, f"no usable {_DAEMON_METADATA_FILENAME}"
    if metadata["lock_hash"] == current_hash:
        return VENV_KEEP, "lock_hash matches the current source"
    return VENV_STALE, "lock_hash differs from the current source"


def venv_lock_drift(daemon_dir: Path | str, venv_dir: Path | str) -> str | None:
    """Why ``venv_dir`` is not proven built for ``daemon_dir``'s source, or ``None``.

    Plan 00474 N469: the resolver still returns a venv built for an older
    ``pyproject.toml`` + ``uv.lock`` when none matches the current one, and
    ``restart`` and a cold start build nothing, so the daemon runs without a
    dependency the source now needs. Only one of the daemon's own
    ``untracked/venv*`` directories is judged, and nothing is said when the
    current lock hash cannot be computed: there is nothing to compare against.
    """
    daemon_path = Path(daemon_dir)
    venv_path = Path(venv_dir)
    own_untracked = (daemon_path / _UNTRACKED_SUBDIR_NAME).resolve()
    if venv_path.resolve().parent != own_untracked or not venv_path.name.startswith("venv"):
        return None
    current_hash = _compute_project_lock_hash_stdlib(daemon_path)
    if current_hash is None:
        return None
    metadata = _read_venv_metadata_stdlib(venv_path)
    if metadata is None:
        return (
            f"{venv_path} has no usable {_DAEMON_METADATA_FILENAME}, so nothing proves it "
            "was built for the current pyproject.toml and uv.lock"
        )
    if metadata["lock_hash"] == current_hash:
        return None
    return (
        f"{venv_path} was built for lock_hash {metadata['lock_hash'][:19]}, but "
        f"pyproject.toml and uv.lock now hash to {current_hash[:19]}"
    )


def venv_lock_drift_lines(reason: str, repair_command: str) -> list[str]:
    """The advisory for a :func:`venv_lock_drift` finding, naming ``repair_command``."""
    return [
        f"🚨 DAEMON VENV NOT BUILT FOR THIS SOURCE: {reason}.",
        "A dependency added or changed since may be missing from the running daemon. "
        "restart does not build a venv; it reuses this one.",
        f"Fix: {repair_command} (stops the daemon and syncs the venv for the current "
        "source; the next hook, or a restart, starts the daemon from it).",
    ]


@dataclass(frozen=True)
class VenvVerdict:
    """One scanned venv directory and its :func:`classify_venv` result."""

    path: Path
    real_path: Path
    verdict: str
    reason: str


def classify_untracked_venvs(
    daemon_dir: Path,
    extra_live: list[Path] | None = None,
) -> list[VenvVerdict]:
    """Classify every ``untracked/venv`` and ``untracked/venv-*`` directory.

    ``extra_live`` names venvs the caller knows are in use (the upgrade passes
    the one it just verified) on top of :func:`live_venv_realpaths`. A symlink
    name is kept and never judged by its target: the target is judged under
    its own name, and removing through a link could leave the untracked tree.
    """
    untracked = daemon_dir / "untracked"
    if not untracked.is_dir():
        return []
    live = live_venv_realpaths(daemon_dir) | {p.resolve() for p in extra_live or []}
    current_slug = project_path_slug(daemon_dir)
    current_hash = _compute_project_lock_hash_stdlib(daemon_dir)
    current_name = f"venv-{python_venv_fingerprint(daemon_dir)}"
    verdicts: list[VenvVerdict] = []
    names = [untracked / _LEGACY_BARE_VENV_DIR_NAME, *sorted(untracked.glob("venv-*"))]
    for candidate in names:
        if not candidate.is_dir():
            continue
        real_path = candidate.resolve()
        if candidate.is_symlink():
            verdicts.append(
                VenvVerdict(candidate, real_path, VENV_KEEP, "symlink: judged under its target")
            )
            continue
        if candidate.name == current_name:
            # The venv this interpreter builds and serves: it may be mid-build
            # (metadata is written after the sync), so it is never judged here.
            verdicts.append(
                VenvVerdict(candidate, real_path, VENV_KEEP, "current fingerprint's venv")
            )
            continue
        verdict, reason = classify_venv(candidate, current_slug, current_hash, live)
        verdicts.append(VenvVerdict(candidate, real_path, verdict, reason))
    return verdicts


@dataclass(frozen=True)
class VenvProcess:
    """A process found using a venv, and how it was found."""

    pid: int
    via: str  # "exe", "cwd" or "argv0"
    detail: str


@dataclass(frozen=True)
class ProcessScan:
    """Result of one ``/proc`` scan: users per venv, and pids it could not read."""

    users: dict[Path, list[VenvProcess]]
    unreadable: int


def _is_inside(candidate: str, venv_prefixes: tuple[str, ...]) -> bool:
    """True when ``candidate`` is a path inside one of the venv directories."""
    return any(candidate.startswith(prefix + os.sep) for prefix in venv_prefixes)


def _read_link(path: Path) -> str:
    """The target of a ``/proc`` link, or ``""`` when it is unreadable."""
    try:
        target = str(path.readlink())
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unreadable {path} (another user's process) is counted by the scan as unreadable, never guessed at",
            level=logging.DEBUG,
        )
        return ""
    return target.removesuffix(" (deleted)")


def _read_argv0(path: Path) -> str:
    """The first argument of a ``/proc/<pid>/cmdline``, or ``""`` when unreadable."""
    try:
        raw = path.read_bytes()
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unreadable {path} (another user's process) is counted by the scan as unreadable, never guessed at",
            level=logging.DEBUG,
        )
        return ""
    return raw.split(b"\0", 1)[0].decode(errors="replace")


_PF_KTHREAD = 0x00200000  # kernel thread flag in /proc/<pid>/stat (include/linux/sched.h)


def _holds_no_user_memory(stat_path: Path) -> bool:
    """True when ``/proc/<pid>/stat`` says the process is a zombie or a kernel thread.

    ``stat`` is world-readable, so unlike ``exe``/``cwd``/``cmdline`` it answers
    for another user's process too. ``False`` when it cannot be read or parsed,
    so the caller keeps the process counted as unreadable.
    """
    try:
        raw = stat_path.read_text()
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unreadable {stat_path} leaves the process counted as unreadable, never guessed at",
            level=logging.DEBUG,
        )
        return False
    # The comm field is parenthesised and may contain spaces or ')', so split after the last ')'.
    fields = raw.rpartition(")")[2].split()
    if len(fields) < 7 or not fields[6].isdigit():
        return False
    return fields[0] == "Z" or bool(int(fields[6]) & _PF_KTHREAD)


def processes_using_venvs(venv_dirs: list[Path], proc_root: Path = Path("/proc")) -> ProcessScan:
    """Find processes using each venv, read-only, from ``proc_root`` (``/proc``).

    A process uses a venv when its executable (``exe``) or working directory
    (``cwd``) is inside it, or its ``argv[0]`` names a path inside it: a venv's
    ``bin/python`` is a symlink, so ``exe`` shows the system interpreter and only
    ``argv[0]`` shows which venv started it. Later arguments are deliberately not
    read, because the command that asks the question (``prune-venvs --unproven
    <path>``) names the venv too. A process whose links and command line are all
    unreadable (another user's) is counted in ``unreadable``, not guessed at. A
    zombie or a kernel thread (read from ``stat``) shows nothing for a different
    reason, holds no venv, and is skipped rather than counted.
    """
    prefixes = {venv: tuple(dict.fromkeys((str(venv), str(venv.resolve())))) for venv in venv_dirs}
    users: dict[Path, list[VenvProcess]] = {venv: [] for venv in venv_dirs}
    unreadable = 0
    if not proc_root.is_dir():
        return ProcessScan(users, unreadable)
    for entry in sorted(proc_root.iterdir(), key=lambda p: p.name):
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        found = {
            "exe": _read_link(entry / "exe"),
            "cwd": _read_link(entry / "cwd"),
            "argv0": _read_argv0(entry / "cmdline"),
        }
        if not any(found.values()):
            # A process that exited mid-scan is gone, not unreadable; a zombie
            # and a kernel thread have no user memory, so they show nothing to
            # read and cannot hold a venv open. Anything else that shows
            # nothing stays counted, so a doubtful scan fails closed.
            if entry.exists() and not _holds_no_user_memory(entry / "stat"):
                unreadable += 1
            continue
        for venv, venv_prefixes in prefixes.items():
            for via, value in found.items():
                if value and _is_inside(value, venv_prefixes):
                    users[venv].append(VenvProcess(pid=pid, via=via, detail=value))
                    break
    return ProcessScan(users, unreadable)


@dataclass(frozen=True)
class VenvEvidence:
    """What the running agent needs to decide whether an UNPROVEN venv is safe to remove."""

    path: Path
    slug: str | None
    view: str
    interpreter: str
    python_version: str
    modified: str
    processes: tuple[VenvProcess, ...]
    unreadable_processes: int

    def describe(self) -> list[str]:
        """Human-readable evidence lines for this venv."""
        lines = [
            f"{self.path}",
            f"    belongs to: {self.view}",
            f"    interpreter: {self.interpreter} (python {self.python_version})",
            f"    last modified: {self.modified}",
        ]
        if self.processes:
            for proc in self.processes:
                lines.append(f"    IN USE: pid {proc.pid} ({proc.via}: {proc.detail})")
        else:
            lines.append("    no process found using it")
        if self.unreadable_processes:
            lines.append(
                f"    {self.unreadable_processes} process(es) could not be read "
                "(another user's), so 'no process' is not certain"
            )
        return lines

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form of the evidence."""
        return {
            "path": str(self.path),
            "slug": self.slug,
            "view": self.view,
            "interpreter": self.interpreter,
            "python_version": self.python_version,
            "modified": self.modified,
            "processes": [{"pid": p.pid, "via": p.via, "detail": p.detail} for p in self.processes],
            "unreadable_processes": self.unreadable_processes,
        }


def _read_pyvenv_cfg(venv_dir: Path) -> dict[str, str]:
    """The ``key = value`` pairs of a venv's ``pyvenv.cfg``; empty when unreadable."""
    try:
        text = (venv_dir / "pyvenv.cfg").read_text()
    except OSError:
        return {}
    pairs: dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            pairs[key.strip()] = value.strip()
    return pairs


def _view_of(slug: str | None, current_slug: str) -> str:
    """Which checkout view a venv belongs to, in words."""
    if slug is None:
        return "this view (name carries no slug)"
    if slug == current_slug:
        return "this view"
    return f"another view (slug '{slug}'; this view is '{current_slug}')"


def gather_venv_evidence(
    venv_dirs: list[Path],
    current_slug: str,
    proc_root: Path = Path("/proc"),
) -> list[VenvEvidence]:
    """Collect the :class:`VenvEvidence` for each venv with ONE ``/proc`` scan."""
    scan = processes_using_venvs(venv_dirs, proc_root)
    evidence: list[VenvEvidence] = []
    for venv in venv_dirs:
        cfg = _read_pyvenv_cfg(venv)
        slug = _parse_venv_dir_slug(venv.name)
        modified = datetime.datetime.fromtimestamp(venv.stat().st_mtime, tz=datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        evidence.append(
            VenvEvidence(
                path=venv,
                slug=slug,
                view=_view_of(slug, current_slug),
                interpreter=cfg.get("home") or "unknown (no readable pyvenv.cfg)",
                python_version=cfg.get("version") or cfg.get("version_info") or "unknown",
                modified=modified,
                processes=tuple(scan.users[venv]),
                unreadable_processes=scan.unreadable,
            )
        )
    return evidence


def unproven_report_lines(
    evidence: list[VenvEvidence],
    removal_command: Callable[[Path], str],
) -> list[str]:
    """The report shown for UNPROVEN venvs, by ``list-venvs`` and the SessionStart advisory.

    One text, so the two surfaces cannot drift: what the code could not prove,
    the evidence per venv, and the exact command that removes each once the
    reader has confirmed it is safe. Empty when there are none.
    """
    if not evidence:
        return []
    lines = [
        f"{len(evidence)} UNPROVEN venv(s): the code cannot prove them stale (missing or "
        "unreadable metadata, or another checkout view's slug), so nothing removes them "
        "automatically. Investigate each; once you have confirmed it is unused and safe, "
        "remove it with the command shown."
    ]
    for item in evidence:
        lines.append("")
        lines.extend(item.describe())
        lines.append(f"    remove: {removal_command(item.path)}")
    return lines


def _cli_list_stale_venvs(args: argparse.Namespace) -> int:
    """CLI handler for ``list-stale-venvs``.

    Prints one tab-separated line per ``untracked/venv-*`` directory other
    than ``--current-venv``: ``remove|keep|unproven``, the absolute path, the
    reason. The caller deletes only the ``remove`` lines (a ``stale``
    verdict); ``unproven`` lines are for the running agent to investigate.
    """
    daemon_dir = Path(args.daemon_dir)
    current_venv = Path(args.current_venv).resolve()
    for entry in classify_untracked_venvs(daemon_dir, extra_live=[current_venv]):
        if entry.real_path == current_venv:
            continue
        label = "remove" if entry.verdict == VENV_STALE else entry.verdict
        print(f"{label}\t{entry.real_path}\t{entry.reason}")
    return 0


# Runs INSIDE the venv's own interpreter, so it sees exactly the ``sys.path`` the
# daemon would start with. Stdlib only: the package may be the thing that is
# missing. ``find_spec`` locates the package without executing it, and the empty
# entry is dropped so the working directory cannot shadow the answer.
_VENV_START_PROBE_CODE = (
    "import importlib.util, json, sys\n"
    "sys.path[:] = [p for p in sys.path if p]\n"
    "spec = importlib.util.find_spec('claude_code_hooks_daemon')\n"
    "print(json.dumps({'version': '%d.%d.%d' % sys.version_info[:3],"
    " 'no_site': sys.flags.no_site, 'path': sys.path,"
    " 'importable': spec is not None}))\n"
)


@dataclass(frozen=True)
class VenvStartDiagnosis:
    """What is wrong (or not) with one venv, for a daemon start failure (Plan 00555 Task 2.4)."""

    healthy: bool
    lines: list[str]


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _run_start_probe(python: Path) -> tuple[dict[str, Any] | None, str]:
    """Run the start probe in ``python``; return (its report, a failure reason)."""
    import subprocess  # nosec B404 — trusted: probing a resolved venv path, no user input

    try:
        result = subprocess.run(  # nosec B603 — fixed argv, no shell, no user input
            [str(python), "-c", _VENV_START_PROBE_CODE],
            capture_output=True,
            text=True,
            timeout=_VENV_RUN_PROBE_TIMEOUT_SECS,
            check=False,
            cwd=python.parent,
            # The probe judges the venv itself: an ambient PYTHONPATH would make
            # the package importable from outside it.
            env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"},
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    if result.returncode != 0:
        return None, f"exit {result.returncode}: {result.stderr.strip()[-200:]}"
    try:
        report: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        return None, f"unreadable probe output ({exc})"
    return report, ""


def diagnose_venv_start(venv_dir: Path, daemon_dir: Path) -> VenvStartDiagnosis:
    """Diagnose why the daemon cannot start from ``venv_dir``; stdlib only, never raises.

    Runs the venv's own interpreter and reports its version, the ``pyvenv.cfg``
    ``version_info``, whether the venv's ``lib/pythonX.Y/site-packages`` is on
    that interpreter's ``sys.path``, and whether the package can be found. The
    reference diagnostic is the ``sys.path`` probe in ``CLAUDE/SELF_INSTALL.md``
    ("Interpreter changed under the venv"). An unhealthy venv ends with the one
    fix, ``<daemon_dir>/bin/hooks-daemon repair``. Reusable by a later
    ``hooks-daemon diagnose`` verb: it needs no importable daemon package.
    """
    python = venv_dir / "bin" / "python"
    recorded = venv_cfg_major_minor(venv_dir)
    recorded_text = f"{recorded[0]}.{recorded[1]}" if recorded else "not recorded"
    lines = [f"venv: {venv_dir}"]
    report, failure = _run_start_probe(python) if python.exists() else (None, "no such file")
    healthy = False
    if report is None:
        lines.append(f"interpreter: cannot run {python} ({failure})")
        lines.append(f"pyvenv.cfg version_info: {recorded_text}")
    else:
        running = str(report["version"])
        running_minor = tuple(int(part) for part in running.split(".")[:2])
        # site.py adds lib/python<the interpreter's OWN minor>/site-packages, whatever
        # pyvenv.cfg records, so that is the directory to look for.
        site_packages = (
            venv_dir / "lib" / f"python{running_minor[0]}.{running_minor[1]}" / "site-packages"
        )
        drifted = recorded is not None and recorded != (running_minor[0], running_minor[1])
        on_path = os.path.realpath(site_packages) in {
            os.path.realpath(entry) for entry in report["path"]
        }
        importable = bool(report["importable"])
        lines.append(f"interpreter version: {running} ({python})")
        lines.append(f"pyvenv.cfg version_info: {recorded_text}")
        lines.append(f"site-packages on sys.path: {_yes_no(on_path)} ({site_packages})")
        lines.append(f"claude_code_hooks_daemon importable: {_yes_no(importable)}")
        if report["no_site"]:
            lines.append("sys.flags.no_site is set: the interpreter never adds site-packages")
        if drifted:
            lines.append(
                f"drift: pyvenv.cfg records {recorded_text} but the interpreter runs "
                f"{running_minor[0]}.{running_minor[1]}: the venv was built for another "
                "interpreter and is refused even when its packages import"
            )
        healthy = on_path and importable and not drifted
    if not healthy:
        lines.append(f"fix: {daemon_dir}/bin/hooks-daemon repair")
    return VenvStartDiagnosis(healthy=healthy, lines=lines)


def _cli_diagnose_venv(args: argparse.Namespace) -> int:
    """CLI handler for ``diagnose-venv``: print the diagnosis; exit 0 only if all are healthy."""
    daemon_dir = Path(args.daemon_dir)
    venv_dirs = [Path(entry) for entry in args.venv_dir] or sorted(
        entry for entry in (daemon_dir / "untracked").glob("venv-*") if entry.is_dir()
    )
    if not venv_dirs:
        print(f"no venv found under {daemon_dir / 'untracked'}")
        print(f"fix: {daemon_dir}/bin/hooks-daemon repair")
        return 1
    diagnoses = [diagnose_venv_start(venv, daemon_dir) for venv in venv_dirs]
    for diagnosis in diagnoses:
        print("\n".join(diagnosis.lines))
    return 0 if all(diagnosis.healthy for diagnosis in diagnoses) else 1


def main(argv: list[str] | None = None) -> int:
    """Dispatcher for ``python -m claude_code_hooks_daemon.daemon.paths``.

    Exposes:

    - ``resolve-venv`` (Plan 00100 Phase 2) — SSOT venv resolver
    - ``check-venv-fresh`` (Plan 00100 Task 3.7) — lock_hash freshness gate
    - ``bootstrap-decision`` (Plan 00456) — the venv-less auto-build gate
    - ``list-stale-venvs`` — which non-current venvs are positively stale
    - ``diagnose-venv`` (Plan 00555 Task 2.4) — why a venv cannot start the daemon
    """
    parser = argparse.ArgumentParser(
        description="Hooks-daemon path utilities (SSOT for bash wrappers).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    resolve_venv_parser = subparsers.add_parser(
        "resolve-venv",
        help="Resolve the active venv's bin/python path for this daemon install.",
    )
    resolve_venv_parser.add_argument(
        "--daemon-dir",
        default=None,
        help=(
            "Daemon installation directory (defaults to the current working "
            "directory). Self-install mode: the project root. Client install: "
            "{project}/.claude/hooks-daemon."
        ),
    )
    resolve_venv_parser.add_argument(
        "--fallback-target",
        action="store_true",
        help=(
            "On miss, print the fingerprint-keyed creation target path "
            "($DAEMON_DIR/untracked/venv-{fingerprint}/bin/python) and exit "
            "0 instead of exit 1. Used by scripts/venv-include.bash so "
            "ensure_venv has a creation target before any venv exists."
        ),
    )
    resolve_venv_parser.set_defaults(func=_cli_resolve_venv)

    check_fresh_parser = subparsers.add_parser(
        "check-venv-fresh",
        help=(
            "Exit 0 if the venv's .daemon-metadata.json lock_hash matches "
            "the current project's pyproject.toml/uv.lock state. Exit 1 "
            "otherwise (including no-metadata and cannot-compute states)."
        ),
    )
    check_fresh_parser.add_argument(
        "--venv-path",
        required=True,
        help="Absolute path to the venv directory to check.",
    )
    check_fresh_parser.add_argument(
        "--daemon-dir",
        default=None,
        help="Daemon installation directory (defaults to CWD).",
    )
    check_fresh_parser.set_defaults(func=_cli_check_venv_fresh)

    bootstrap_parser = subparsers.add_parser(
        "bootstrap-decision",
        help=(
            "Report whether a missing venv may be built automatically (the five "
            "can_inline_bootstrap preconditions), as key=value lines."
        ),
    )
    bootstrap_parser.add_argument(
        "--daemon-dir",
        required=True,
        help="Daemon installation directory whose untracked/ would hold the venv.",
    )
    bootstrap_parser.set_defaults(func=_cli_bootstrap_decision)

    list_stale_parser = subparsers.add_parser(
        "list-stale-venvs",
        help=(
            "List each untracked/venv-* other than the current one as "
            "remove|keep <path> <reason>; remove marks a positively stale venv."
        ),
    )
    list_stale_parser.add_argument("--daemon-dir", required=True, help="Daemon installation dir.")
    list_stale_parser.add_argument("--current-venv", required=True, help="The live venv path.")
    list_stale_parser.set_defaults(func=_cli_list_stale_venvs)

    diagnose_parser = subparsers.add_parser(
        "diagnose-venv",
        help=(
            "Diagnose a daemon start failure: interpreter version, pyvenv.cfg version, "
            "site-packages on sys.path, importability, and the repair command. Exit 0 if healthy."
        ),
    )
    diagnose_parser.add_argument("--daemon-dir", required=True, help="Daemon installation dir.")
    diagnose_parser.add_argument(
        "--venv-dir",
        action="append",
        default=[],
        help="A venv to diagnose (repeatable); default: every untracked/venv-* of the daemon dir.",
    )
    diagnose_parser.set_defaults(func=_cli_diagnose_venv)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
