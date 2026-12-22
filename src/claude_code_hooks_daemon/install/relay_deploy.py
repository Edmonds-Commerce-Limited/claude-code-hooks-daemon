"""Relay binary provisioning: build-from-source and download routes.

Plan 00290 Phase 5's owner ruling (recorded verbatim in the plan) is binding:
build-from-source is the FIRST-CLASS route — preferred whenever a musl-capable
``rustc`` is present, needs nothing but the plain compiler invocation
documented in ``relay/build.sh`` (no cargo, no crates) — and the precompiled
GitHub-release download is the convenience option. Source ships in the
package either way. The route is chosen by
``daemon.transport.relay_source: build|download|auto`` (default ``auto``, which
builds when a musl toolchain is present and otherwise downloads); an explicit
``null`` runs neither route, leaving the binary to be supplied by hand.

See ``CLAUDE/Plan/00290-rust-socket-relay-forwarder/DESIGN-socket-relay.md``
§3.2/§6 for the distribution design this module implements.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import platform
import shutil
import subprocess  # nosec B404 - subprocess used only for the trusted, hardcoded rustc build invocation (no shell, no user input)
import sys
import tempfile
import traceback
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from claude_code_hooks_daemon.config.models import TransportConfig
from claude_code_hooks_daemon.daemon.paths import get_untracked_dir
from claude_code_hooks_daemon.install.forwarder_generator import load_transport_config
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.relay_host import (
    host_elf_machine,
    host_relay_target,
    relay_fix_subcommand,
    relay_supported_by_host,
    relay_target_for_machine,
)

_LOG = logging.getLogger(__name__)

#: The default relay target: ``relay/build.sh``'s default and the toolchain probe's.
RELAY_TARGET: str = "x86_64-unknown-linux-musl"
RELAY_ASSET_NAME: str = f"hooks-relay-{RELAY_TARGET}"
SHA256SUMS_ASSET_NAME: str = "SHA256SUMS"

#: Every target a release publishes a prebuilt relay for. Built natively per
#: architecture by ``.github/workflows/release-assets.yml`` (Plan 00572 Task 3.2).
PUBLISHED_RELAY_TARGETS: tuple[str, ...] = (
    "x86_64-unknown-linux-musl",
    "aarch64-unknown-linux-musl",
)


def relay_asset_name_for_target(target: str) -> str:
    """The release asset name of the relay built for ``target``."""
    return f"hooks-relay-{target}"


def relay_asset_name(machine: str | None = None) -> str | None:
    """The release asset this host (or ``machine``) downloads, or None when none is published.

    ``machine`` is a ``platform.machine()`` spelling; it defaults to the host,
    where a non-Linux OS also has no asset.
    """
    target = host_relay_target() if machine is None else relay_target_for_machine(machine)
    if target is None or target not in PUBLISHED_RELAY_TARGETS:
        return None
    return relay_asset_name_for_target(target)


#: GitHub release asset base — a version tag (``v3.57.0``) and an asset name
#: joined onto this produce the download URL for that asset.
_GITHUB_RELEASE_BASE: str = (
    "https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/releases/download"
)

#: Sidecar file recording which route deployed the binary currently on disk —
#: read back by the transport probe (design §6.3) so an operator/CI can see
#: whether "build" or "download" produced what is deployed, without having to
#: re-derive it from config (which may have changed since the deploy ran).
_ROUTE_MARKER_SUFFIX: str = ".route"

#: Sidecar file recording the sha256 digest deploy_relay_from_download
#: verified before writing the binary (Plan 00295 Task 2.4) — read back by
#: the transport probe so a downloaded relay reports "verified" without
#: depending on a shipped ``relay/SHA256SUMS.released`` release manifest,
#: which nothing in the release pipeline populates today.
_DIGEST_MARKER_SUFFIX: str = ".sha256"

#: Sidecar file recording the release tag the binary on disk was deployed for
#: (issue 968). ``--check --version-tag`` compares it with the tag the caller
#: expects, so a binary left behind by a failed step at a newer tag reads as stale.
_VERSION_MARKER_SUFFIX: str = ".version"

_TOOLCHAIN_PROBE_TIMEOUT_SECONDS = 10
_BUILD_TIMEOUT_SECONDS = 300
_FETCH_TIMEOUT_SECONDS = 30

#: Injectable fetch signature: given a URL, return the response body bytes.
#: Raises on any failure (network, HTTP status, timeout) — the caller decides
#: how to report that, never a silent empty result.
FetchFn = Callable[[str], bytes]

#: Injectable subprocess-run signature, matching ``subprocess.run``'s shape
#: closely enough for this module's two call sites (toolchain probe, build).
RunFn = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class RelayDeployResult:
    """Outcome of a single relay-provisioning attempt.

    Attributes:
        deployed: True only when a binary was actually written to disk.
        route: ``"build"``/``"download"`` when ``deployed`` is True; the
            attempted route (for a failed attempt) or ``None`` (nothing was
            configured/attempted) otherwise.
        messages: Human-readable advisories — always non-fatal. This module
            never raises for an expected failure mode (missing toolchain,
            fetch error, digest mismatch); every one of those is reported
            here and returned with ``deployed=False``.
    """

    deployed: bool
    route: str | None
    messages: tuple[str, ...]


def resolve_relay_binary_path(project_root: Path, transport: TransportConfig) -> Path:
    """Where the relay binary lives for ``project_root`` (design §4).

    ``transport.relay_binary`` overrides; otherwise ``{untracked}/bin/hooks-relay``.
    """
    if transport.relay_binary:
        return Path(transport.relay_binary)
    # Plan 00290 F3 fix: NOT get_event_socket_dir(...).parent — that dir can
    # now resolve to an AF_UNIX-overflow fallback root (e.g. under
    # /run/user/{uid}), unrelated to where the relay binary actually lives.
    untracked_dir = get_untracked_dir(project_root)
    return untracked_dir / "bin" / "hooks-relay"


#: The leading bytes of a file the generated relay guard will exec: an ELF
#: executable (the musl relay) or a ``#!`` script, which the kernel runs. The
#: guard's bash test (``forwarder_generator.build_relay_guard_block``) checks
#: the same two, pinned by a test.
RELAY_RUNNABLE_MAGIC: tuple[bytes, bytes] = (b"\x7fELF", b"#!")
_MAGIC_READ_BYTES = 4

#: Why the guard will not run the relay binary (:func:`relay_binary_defect`).
RELAY_DEFECT_MISSING = "missing"
RELAY_DEFECT_NOT_A_FILE = "not a regular file"
RELAY_DEFECT_NOT_EXECUTABLE = "not executable"
RELAY_DEFECT_UNREADABLE = "unreadable"
RELAY_DEFECT_NOT_RUNNABLE = "neither an ELF executable nor a #! script"
RELAY_DEFECT_WRONG_PLATFORM = "an executable built for another OS or architecture"

#: ELF identification and header offsets (e_ident[EI_CLASS], e_ident[EI_DATA], e_machine).
_ELF_HEADER_BYTES = 20
_ELF_EI_CLASS = 4
_ELF_EI_DATA = 5
_ELF_E_MACHINE = 18
_ELF_LITTLE_ENDIAN = 1
_ELF_BIG_ENDIAN = 2
_ELF_CLASSES = (1, 2)


def _elf_is_for_another_platform(header: bytes) -> bool:
    """True when an ELF ``header`` cannot run on this host.

    A header whose class/data bytes are not valid (a stub or truncated file) is
    not judged: only a well-formed header naming another machine is a mismatch.
    Every ELF is foreign to a host the relay does not support.
    """
    if not relay_supported_by_host():
        return True
    if len(header) < _ELF_HEADER_BYTES:
        return False
    data = header[_ELF_EI_DATA]
    if header[_ELF_EI_CLASS] not in _ELF_CLASSES or data not in (
        _ELF_LITTLE_ENDIAN,
        _ELF_BIG_ENDIAN,
    ):
        return False
    raw_machine = header[_ELF_E_MACHINE : _ELF_E_MACHINE + 2]
    if data == _ELF_LITTLE_ENDIAN:
        machine = int.from_bytes(raw_machine, "little")
    else:
        machine = int.from_bytes(raw_machine, "big")
    return machine != host_elf_machine()


def relay_binary_defect(binary: Path) -> str | None:
    """Why the generated relay guard would NOT run ``binary``, or None when it would.

    The one check shared by every caller that judges a relay binary: the
    SessionStart checker, ``status`` and ``transport on``'s provisioning, so
    ``transport on`` replaces a defective file instead of keeping it. An ELF
    for another OS or architecture is a defect: the kernel would refuse it
    with "Exec format error" on every hook.
    """
    if not binary.exists():
        return RELAY_DEFECT_MISSING
    if not binary.is_file():
        return RELAY_DEFECT_NOT_A_FILE
    if not os.access(binary, os.X_OK):
        return RELAY_DEFECT_NOT_EXECUTABLE
    try:
        with binary.open("rb") as handle:
            head = handle.read(_ELF_HEADER_BYTES)
    except OSError:
        return RELAY_DEFECT_UNREADABLE
    # Four bytes, as the guard's `read -n 4` reads them.
    magic = head[:_MAGIC_READ_BYTES]
    if len(magic) == _MAGIC_READ_BYTES and magic == RELAY_RUNNABLE_MAGIC[0]:
        return RELAY_DEFECT_WRONG_PLATFORM if _elf_is_for_another_platform(head) else None
    if len(magic) == _MAGIC_READ_BYTES and magic.startswith(RELAY_RUNNABLE_MAGIC[1]):
        return None
    return RELAY_DEFECT_NOT_RUNNABLE


def missing_configured_relay_binary(project_root: Path, transport: TransportConfig) -> Path | None:
    """The relay binary path when the relay is configured on but unusable.

    Returns None when the relay is disabled or :func:`relay_binary_defect`
    finds nothing wrong with the binary.
    """
    if not transport.relay_enabled:
        return None
    binary = resolve_relay_binary_path(project_root, transport)
    if relay_binary_defect(binary) is None:
        return None
    return binary


def relay_binary_missing_warning(binary: Path, fix_command: str) -> str:
    """One-line warning for a configured relay whose binary is missing or cannot run."""
    return (
        f"relay is enabled but its binary is missing or cannot run: {binary} "
        f"- relay-eligible hooks run on the fallback transport. Fix: {fix_command}"
    )


def _route_marker_path(binary_path: Path) -> Path:
    return binary_path.with_name(binary_path.name + _ROUTE_MARKER_SUFFIX)


def _write_route_marker(binary_path: Path, route: str) -> None:
    _route_marker_path(binary_path).write_text(route + "\n")


def read_deployed_route(binary_path: Path) -> str | None:
    """Return the route ("build"/"download") that deployed ``binary_path``.

    ``None`` when no marker exists — the binary is absent, or predates this
    module (Phase 3/4 dogfood build has no marker; that is reported as
    "unknown", not a failure).
    """
    marker = _route_marker_path(binary_path)
    if not marker.is_file():
        return None
    text = marker.read_text().strip()
    return text or None


def _version_marker_path(binary_path: Path) -> Path:
    return binary_path.with_name(binary_path.name + _VERSION_MARKER_SUFFIX)


def _write_version_marker(binary_path: Path, version_tag: str) -> None:
    """Record ``version_tag`` beside the binary; best-effort.

    The binary is already deployed and usable, so a marker that cannot be written must
    not fail the deploy (provision would then exit non-zero). With no marker the next
    ``--check --version-tag`` reads the binary as stale and redeploys it, which tries the
    marker again. If the marker can never be written, every rerun redeploys the binary.
    """
    marker = _version_marker_path(binary_path)
    try:
        marker.write_text(version_tag + "\n")
    except OSError as exc:
        log_and_continue(
            _LOG,
            exc,
            reason=f"{marker}: version marker not written; a rerun redeploys the binary as stale",
        )


def read_deployed_version(binary_path: Path) -> str | None:
    """Return the release tag ``binary_path`` was last deployed for.

    ``None`` when no marker exists: the binary is absent, or was put there by
    something that predates the marker (issue 968).
    """
    marker = _version_marker_path(binary_path)
    if not marker.is_file():
        return None
    text = marker.read_text().strip()
    return text or None


def _digest_marker_path(binary_path: Path) -> Path:
    return binary_path.with_name(binary_path.name + _DIGEST_MARKER_SUFFIX)


def _write_digest_marker(binary_path: Path, digest: str) -> None:
    _digest_marker_path(binary_path).write_text(digest + "\n")


def read_deployed_digest(binary_path: Path) -> str | None:
    """Return the sha256 digest verified for ``binary_path`` at deploy time.

    ``None`` when no marker exists — the binary is absent, was deployed by
    the build route (which has no external manifest to verify against), or
    predates this module (Plan 00295 Task 2.4).
    """
    marker = _digest_marker_path(binary_path)
    if not marker.is_file():
        return None
    text = marker.read_text().strip()
    return text or None


def _resolve_rustc() -> str:
    """The ``rustc`` path every relay toolchain touchpoint agrees on.

    ``shutil.which("rustc")`` (PATH) wins when present; the rustup default
    install location (``~/.cargo/bin/rustc``) is the fallback. Single source
    of truth for :func:`check_musl_toolchain`'s pre-flight probe AND
    :func:`deploy_relay_from_build`'s actual build invocation (Plan 00295
    Task 2.3) — before this helper existed the two resolved independently,
    so a ``rustc`` found via PATH could pass the probe while
    ``relay/build.sh``'s own unset-``RUSTC`` default silently built with a
    DIFFERENT (or missing) compiler at ``~/.cargo/bin/rustc``.
    """
    return shutil.which("rustc") or str(Path.home() / ".cargo" / "bin" / "rustc")


def check_musl_toolchain(*, run_fn: RunFn = subprocess.run, target: str | None = None) -> bool:
    """True when a musl-capable ``rustc`` is available (Task 5.2).

    Checked via ``rustc --print target-list`` naming ``target``: by default the
    host's own relay target (:func:`host_relay_target`), else :data:`RELAY_TARGET` —
    the same signal ``rustup target list`` itself derives from, and cheap
    enough to run on every install/upgrade. Does not attempt an actual
    compile (that is the build route's own job, and its own failure mode).
    """
    rustc = _resolve_rustc()
    if not (shutil.which("rustc") or Path(rustc).is_file()):
        return False
    try:
        result = run_fn(
            [rustc, "--print", "target-list"],
            capture_output=True,
            text=True,
            timeout=_TOOLCHAIN_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    wanted = target or host_relay_target() or RELAY_TARGET
    return result.returncode == 0 and wanted in result.stdout


def _unsupported_host_result(route: str | None) -> RelayDeployResult:
    """The non-fatal result for a host no relay binary exists for."""
    return RelayDeployResult(
        False,
        route,
        (
            "this host's OS/architecture has no relay binary (Linux x86_64 and aarch64 only), "
            "so the relay is not provisioned and hooks stay on the legacy transport; "
            "run `transport off` to stop this warning",
        ),
    )


def _reject_if_defective(target: Path, result: RelayDeployResult) -> RelayDeployResult:
    """Never leave a wrong-OS/arch binary in the guard's exec path.

    A deploy that wrote one is turned into a failure and the file and its
    markers are removed.
    """
    if not result.deployed:
        return result
    defect = relay_binary_defect(target)
    if defect != RELAY_DEFECT_WRONG_PLATFORM:
        return result
    for stale in (target, _route_marker_path(target), _digest_marker_path(target)):
        stale.unlink(missing_ok=True)
    return RelayDeployResult(
        False,
        result.route,
        (f"the {result.route} route produced a relay that is {defect}; it was removed",),
    )


def _install_executable(target: Path, data: bytes) -> str | None:
    """Put ``data`` at ``target`` as an executable, atomically; None, or why it failed.

    The bytes go to a temporary file beside ``target``, are flushed to disk, made
    executable and renamed over it. Opening a running relay for writing fails with ETXTBSY
    on Linux, whereas a rename leaves a process executing the old file on its old inode
    (#528). On a failure the temporary file is removed and ``target`` is untouched.
    """
    try:
        handle, temp_name = tempfile.mkstemp(
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
        )
    except OSError as exc:
        return f"could not create a temporary file beside {target}: {exc}"
    temp = Path(temp_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp.chmod(0o755)
        temp.replace(target)
    except OSError as exc:
        _discard(temp)
        return f"could not put the new relay in place at {target}: {exc}"
    return None


def _discard(temp: Path) -> None:
    try:
        temp.unlink(missing_ok=True)
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"relay_deploy: {temp} could not be removed")


def deploy_relay_from_build(
    daemon_dir: Path,
    project_root: Path,
    transport: TransportConfig,
    *,
    run_fn: RunFn = subprocess.run,
) -> RelayDeployResult:
    """Build the relay from source via ``relay/build.sh`` and deploy it.

    Args:
        daemon_dir: The daemon clone containing ``relay/build.sh`` and
            ``relay/hooks_relay.rs`` (present in every install — source ships
            in the package regardless of the chosen distribution route).
        project_root: The target project, used to resolve the deploy
            destination (:func:`resolve_relay_binary_path`).
        transport: The resolved ``daemon.transport`` config.
        run_fn: Injectable ``subprocess.run``-shaped callable — a real build
            is never exercised in unit tests.
    """
    host_target = host_relay_target()
    if host_target is None:
        return _unsupported_host_result("build")
    build_script = daemon_dir / "relay" / "build.sh"
    if not build_script.is_file():
        return RelayDeployResult(
            False, "build", (f"relay build script not found at {build_script}",)
        )

    try:
        result = run_fn(
            ["bash", str(build_script)],
            env={**os.environ, "RELAY_TARGET": host_target, "RUSTC": _resolve_rustc()},
            capture_output=True,
            text=True,
            timeout=_BUILD_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return RelayDeployResult(False, "build", (f"relay build failed to run: {exc}",))

    if result.returncode != 0:
        stderr_tail = (result.stderr or "").strip()[-500:]
        return RelayDeployResult(
            False,
            "build",
            (f"relay build exited {result.returncode}: {stderr_tail}",),
        )

    built = daemon_dir / "untracked" / "relay-build" / f"hooks-relay-{host_target}"
    if not built.is_file():
        return RelayDeployResult(
            False,
            "build",
            (f"relay build reported success but output is missing: {built}",),
        )

    target = resolve_relay_binary_path(project_root, transport)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        built_bytes = built.read_bytes()
    except OSError as exc:
        return RelayDeployResult(False, "build", (f"the built relay {built} is unreadable: {exc}",))
    failure = _install_executable(target, built_bytes)
    if failure is not None:
        return RelayDeployResult(False, "build", (failure,))
    _write_route_marker(target, "build")
    return _reject_if_defective(
        target,
        RelayDeployResult(True, "build", (f"Built relay from source, deployed to {target}",)),
    )


def _release_asset_url(version_tag: str, asset_name: str) -> str:
    return f"{_GITHUB_RELEASE_BASE}/{version_tag}/{asset_name}"


def _parse_sha256sums(text: str, asset_name: str) -> str | None:
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts
        if name.strip().lstrip("*") == asset_name:
            return digest.strip().lower()
    return None


def _default_fetch(url: str) -> bytes:
    """The real network fetch — never exercised in unit tests (always mocked).

    Only ``https://`` URLs are ever opened: every caller builds ``url`` from
    :data:`_GITHUB_RELEASE_BASE`, which is a hardcoded ``https://`` literal,
    so this is a defence-in-depth scheme check rather than a live code path
    -- it removes the bandit B310 finding (urlopen permitting ``file:``/
    custom schemes) by construction instead of asserting the risk away.
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"refusing to fetch non-https URL: {url!r}")
    with urllib.request.urlopen(
        url, timeout=_FETCH_TIMEOUT_SECONDS
    ) as response:  # nosec B310 - scheme validated to https above
        return bytes(response.read())


def deploy_relay_from_download(
    project_root: Path,
    transport: TransportConfig,
    *,
    version_tag: str,
    fetch_fn: FetchFn,
) -> RelayDeployResult:
    """Fetch the digest-verified precompiled relay from the matching release.

    The digest is ALWAYS verified before anything is written to disk. A
    fetch failure or a digest mismatch is reported and returns
    ``deployed=False`` — never a hard failure (Task 5.1: "falling back with a
    clear advisory, never a hard fail").

    Args:
        project_root: The target project, used to resolve the deploy
            destination.
        transport: The resolved ``daemon.transport`` config.
        version_tag: The installed daemon's release tag (e.g. ``"v3.57.0"``)
            — the download always matches the version actually installed,
            never "latest".
        fetch_fn: Given a URL, returns the response body bytes or raises.
            Real network access is injected only outside unit tests.
    """
    asset_name = relay_asset_name()
    if asset_name is None:
        return RelayDeployResult(
            False,
            "download",
            (
                f"no prebuilt relay is published for this host ({sys.platform}/"
                f"{platform.machine()}; published: {', '.join(PUBLISHED_RELAY_TARGETS)}); "
                "build it from source instead",
            ),
        )
    sums_url = _release_asset_url(version_tag, SHA256SUMS_ASSET_NAME)
    try:
        sums_bytes = fetch_fn(sums_url)
    except Exception as exc:  # fetch_fn's real implementation may raise any
        # transport-layer exception (URLError, HTTPError, OSError, timeout,
        # ...); every one of them is the same "fetch failed" advisory here.
        return RelayDeployResult(False, "download", (f"failed to fetch {sums_url}: {exc}",))

    expected_digest = _parse_sha256sums(sums_bytes.decode("utf-8", errors="replace"), asset_name)
    if expected_digest is None:
        return RelayDeployResult(
            False,
            "download",
            (f"{SHA256SUMS_ASSET_NAME} for {version_tag} has no entry for {asset_name}",),
        )

    binary_url = _release_asset_url(version_tag, asset_name)
    try:
        binary_bytes = fetch_fn(binary_url)
    except Exception as exc:  # see comment above — any transport failure
        return RelayDeployResult(False, "download", (f"failed to fetch {binary_url}: {exc}",))

    actual_digest = hashlib.sha256(binary_bytes).hexdigest()
    if actual_digest != expected_digest:
        return RelayDeployResult(
            False,
            "download",
            (
                f"sha256 mismatch for {asset_name} ({version_tag}): "
                f"expected {expected_digest}, got {actual_digest} — refusing to deploy",
            ),
        )

    target = resolve_relay_binary_path(project_root, transport)
    target.parent.mkdir(parents=True, exist_ok=True)
    failure = _install_executable(target, binary_bytes)
    if failure is not None:
        return RelayDeployResult(False, "download", (failure,))
    _write_route_marker(target, "download")
    _write_digest_marker(target, actual_digest)
    return _reject_if_defective(
        target,
        RelayDeployResult(
            True, "download", (f"Downloaded and digest-verified relay, deployed to {target}",)
        ),
    )


def deploy_relay_if_configured(
    daemon_dir: Path,
    project_root: Path,
    transport: TransportConfig,
    *,
    version_tag: str,
    fetch_fn: FetchFn | None = None,
    run_fn: RunFn = subprocess.run,
) -> RelayDeployResult:
    """Dispatch to the configured relay-provisioning route, or do nothing.

    ``transport.relay_source`` selects the route: ``None`` is a genuine no-op
    regardless of ``relay_enabled``. A host with no relay binary (not Linux
    x86_64/aarch64) never builds or downloads and reports why instead. A
    successful deploy records ``version_tag`` beside the binary.
    """
    result = _dispatch_relay_route(
        daemon_dir,
        project_root,
        transport,
        version_tag=version_tag,
        fetch_fn=fetch_fn,
        run_fn=run_fn,
    )
    if result.deployed:
        _write_version_marker(resolve_relay_binary_path(project_root, transport), version_tag)
    return result


def _dispatch_relay_route(
    daemon_dir: Path,
    project_root: Path,
    transport: TransportConfig,
    *,
    version_tag: str,
    fetch_fn: FetchFn | None,
    run_fn: RunFn,
) -> RelayDeployResult:
    """Run the route ``transport.relay_source`` selects, without recording anything."""
    if transport.relay_source is None:
        return RelayDeployResult(False, None, ())

    host_target = host_relay_target()
    if host_target is None:
        return _unsupported_host_result(
            None if transport.relay_source == "auto" else transport.relay_source
        )

    if transport.relay_source == "auto":
        return _deploy_auto(
            daemon_dir,
            project_root,
            transport,
            version_tag=version_tag,
            fetch_fn=fetch_fn,
            run_fn=run_fn,
        )

    if transport.relay_source == "build":
        if not check_musl_toolchain(run_fn=run_fn, target=host_target):
            return RelayDeployResult(
                False,
                "build",
                (
                    "relay_source: build requested but no musl-capable rustc "
                    "toolchain was found — install one "
                    f"(`rustup target add {host_target}`), or switch "
                    "to relay_source: download",
                ),
            )
        return deploy_relay_from_build(daemon_dir, project_root, transport, run_fn=run_fn)

    resolved_fetch: FetchFn = fetch_fn if fetch_fn is not None else _default_fetch
    return deploy_relay_from_download(
        project_root, transport, version_tag=version_tag, fetch_fn=resolved_fetch
    )


def _deploy_auto(
    daemon_dir: Path,
    project_root: Path,
    transport: TransportConfig,
    *,
    version_tag: str,
    fetch_fn: FetchFn | None,
    run_fn: RunFn,
) -> RelayDeployResult:
    """``relay_source: auto`` - build when a musl toolchain exists, else download.

    The build is tried first (the first-class route). When it is not possible
    or does not deploy, the digest-verified download of the host architecture's
    asset is attempted - but only when a release publishes one for this host.
    Messages from every attempt are kept, so a failed build followed by a
    successful download is still reported.
    """
    host_target = host_relay_target()
    if host_target is None:
        return _unsupported_host_result(None)
    messages: list[str] = []
    if check_musl_toolchain(run_fn=run_fn, target=host_target):
        built = deploy_relay_from_build(daemon_dir, project_root, transport, run_fn=run_fn)
        if built.deployed:
            return built
        messages.extend(built.messages)
    else:
        messages.append(
            "no musl-capable rustc toolchain was found, so the relay was not built "
            f"from source (`rustup target add {host_target}` enables it)"
        )

    if host_target not in PUBLISHED_RELAY_TARGETS:
        messages.append(
            f"no prebuilt relay is published for {host_target}, so there is no download fallback"
        )
        return RelayDeployResult(False, "build", tuple(messages))

    resolved_fetch: FetchFn = fetch_fn if fetch_fn is not None else _default_fetch
    downloaded = deploy_relay_from_download(
        project_root, transport, version_tag=version_tag, fetch_fn=resolved_fetch
    )
    return RelayDeployResult(
        downloaded.deployed, downloaded.route, (*messages, *downloaded.messages)
    )


#: Exit code of the install/upgrade CLI when the relay is enabled but could not
#: be provisioned. Distinct from 0 (disabled / provisioned) and argparse's 2.
RELAY_PROVISION_FAILED_EXIT_CODE: int = 3

#: Exit code of the CLI when it fails on an unexpected error (issue 968). The
#: error and its traceback are printed to stderr first, so this code never
#: arrives without a reason.
RELAY_CLI_ERROR_EXIT_CODE: int = 1

#: ``--check --version-tag`` exit code for a binary that is present and usable
#: but was deployed for another tag (or has no marker). Distinct from the failed
#: code (3, missing or defective): the binary still serves, so a caller that must
#: not provision (a background sync) can say so instead of calling it unusable.
RELAY_STALE_EXIT_CODE: int = 4

ProvisionStatus = Literal["disabled", "provisioned", "failed"]


@dataclass(frozen=True)
class RelayProvisionResult:
    """Outcome of :func:`provision_relay_for_install`.

    Attributes:
        status: ``disabled`` (relay off, nothing done), ``provisioned`` (the
            binary is in place) or ``failed`` (relay on, binary not usable).
        lines: Human-readable output, ready to print. For ``failed`` it is a
            multi-line banner naming the path, every reason and the fix.
    """

    status: ProvisionStatus
    lines: tuple[str, ...]


def _failure_banner(
    binary: Path, reasons: tuple[str, ...], wrapper: Path, source_hint: bool
) -> tuple[str, ...]:
    """The loud, multi-line failure text for a relay that could not be provisioned."""
    rule = "=" * 72
    defect = relay_binary_defect(binary)
    # No defect means the binary already in place still works: the step failed
    # to UPDATE it, and hooks keep using it.
    old_serves = defect is None
    if old_serves:
        title = "WARNING: RELAY BINARY NOT UPDATED"
        headline = (
            "The relay is enabled and the older binary in place still works, "
            f"but it could not be updated: {binary}"
        )
        effect = "Effect: hooks keep using the older relay binary; every rule is still enforced."
    else:
        title = "WARNING: RELAY BINARY NOT PROVISIONED"
        headline = f"The relay is enabled but its binary is {defect}: {binary}"
        effect = (
            "Effect: relay-eligible hooks run on the slower bash transport; "
            "every rule is still enforced."
        )
    lines = [rule, title, rule, headline]
    lines.extend(f"  - {reason}" for reason in reasons)
    lines.append(effect)
    if not relay_supported_by_host():
        lines.extend(
            [
                "Fix: this host has no relay binary (Linux x86_64 and aarch64 only); "
                "use the legacy transport:",
                f"  run: {wrapper} transport {relay_fix_subcommand()}",
                rule,
            ]
        )
        return tuple(lines)
    host_target = host_relay_target() or RELAY_TARGET
    lines.append("Fix, any one of:")
    if source_hint:
        lines.append("  - set daemon.transport.relay_source: auto in .claude/hooks-daemon.yaml")
    lines.append(f"  - install a musl-capable rustc: rustup target add {host_target}")
    if host_target in PUBLISHED_RELAY_TARGETS:
        lines.append("  - or allow network access to the GitHub release (digest-verified asset)")
    then = (
        "Then update it with: bash .claude/provision.sh"
        if old_serves
        else (f"Then run: {wrapper} transport on")
    )
    lines.extend([then, rule])
    return tuple(lines)


def provision_relay_for_install(
    daemon_dir: Path,
    project_root: Path,
    transport: TransportConfig,
    *,
    version_tag: str,
    fetch_fn: FetchFn | None = None,
    run_fn: RunFn = subprocess.run,
) -> RelayProvisionResult:
    """Put the relay binary in place for an install or upgrade, loudly.

    ``relay_enabled`` false does nothing (no build, no download). With it on,
    ``relay_source`` selects the route (see :func:`deploy_relay_if_configured`);
    with no source the binary must already be executable. Any failure returns
    ``failed`` with a banner naming the path, the reasons and the fix - the
    caller decides the exit policy.
    """
    if not transport.relay_enabled:
        return RelayProvisionResult(
            "disabled", ("Relay disabled (daemon.transport.relay_enabled is false); nothing to do",)
        )

    binary = resolve_relay_binary_path(project_root, transport)
    wrapper = daemon_dir / "bin" / "hooks-daemon"

    if transport.relay_source is None:
        if missing_configured_relay_binary(project_root, transport) is None:
            return RelayProvisionResult(
                "provisioned", (f"Relay binary already in place: {binary}",)
            )
        return RelayProvisionResult(
            "failed",
            _failure_banner(
                binary,
                ("daemon.transport.relay_source is not set, so nothing builds or downloads it",),
                wrapper,
                source_hint=True,
            ),
        )

    result = deploy_relay_if_configured(
        daemon_dir,
        project_root,
        transport,
        version_tag=version_tag,
        fetch_fn=fetch_fn,
        run_fn=run_fn,
    )
    if result.deployed:
        return RelayProvisionResult("provisioned", tuple(result.messages))
    return RelayProvisionResult(
        "failed", _failure_banner(binary, result.messages, wrapper, source_hint=False)
    )


def _check_relay(project_root: Path, transport: TransportConfig, version_tag: str | None) -> int:
    """Read-only ``--check``: print the relay's state and return the exit code.

    0 when the relay is disabled or its binary is usable; the provision-failed
    code when it is enabled and the binary is missing or defective. With a
    ``version_tag`` and a ``relay_source`` (so a deploy could replace it), a
    usable binary not recorded as deployed for that tag is stale and also
    returns :data:`RELAY_STALE_EXIT_CODE`. Nothing is built, downloaded or written.
    """
    if not transport.relay_enabled:
        print("Relay disabled (daemon.transport.relay_enabled is false); nothing to do")
        return 0
    missing = missing_configured_relay_binary(project_root, transport)
    if missing is not None:
        print(f"Relay binary is {relay_binary_defect(missing) or 'unusable'}: {missing}")
        return RELAY_PROVISION_FAILED_EXIT_CODE
    binary = resolve_relay_binary_path(project_root, transport)
    if version_tag and transport.relay_source is not None:
        deployed = read_deployed_version(binary)
        if deployed != version_tag:
            print(
                f"Relay binary is stale: deployed for {deployed or 'an unrecorded version'}, "
                f"expected {version_tag}: {binary}"
            )
            return RELAY_STALE_EXIT_CODE
    print(f"Relay binary in place: {binary}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI used by the install and upgrade scripts.

    Exit codes: 0 = disabled or provisioned, 2 = bad arguments (argparse),
    :data:`RELAY_PROVISION_FAILED_EXIT_CODE` (3) = relay enabled but not
    provisioned, :data:`RELAY_CLI_ERROR_EXIT_CODE` (1) = an unexpected error,
    whose traceback is printed to stderr. With ``--check`` nothing is
    provisioned: 0 means no provisioning is needed, 3 means the binary is
    missing or defective, and :data:`RELAY_STALE_EXIT_CODE` (4) means it works
    but (given ``--version-tag``) was deployed for another tag.
    """
    try:
        return _run_cli(argv)
    except Exception as exc:  # the CLI's last line: every failure must say why
        log_and_continue(_LOG, exc, reason="relay_deploy CLI failed; exiting with the error code")
        print(f"relay_deploy failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return RELAY_CLI_ERROR_EXIT_CODE


def _run_cli(argv: list[str] | None) -> int:
    """Parse ``argv`` and run the provision or ``--check`` mode."""
    parser = argparse.ArgumentParser(
        prog="python -m claude_code_hooks_daemon.install.relay_deploy",
        description="Provision the relay binary for an install or upgrade.",
    )
    parser.add_argument("--daemon-dir", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--version-tag")
    parser.add_argument(
        "--check",
        action="store_true",
        help="only report whether the relay binary is usable; build and download nothing",
    )
    args = parser.parse_args(argv)
    if not args.check and not args.version_tag:
        parser.error("--version-tag is required unless --check is given")

    transport = load_transport_config(args.project_root)
    if args.check:
        return _check_relay(args.project_root, transport, args.version_tag)
    result = provision_relay_for_install(
        args.daemon_dir, args.project_root, transport, version_tag=args.version_tag
    )
    for line in result.lines:
        print(line)
    return RELAY_PROVISION_FAILED_EXIT_CODE if result.status == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
