"""GitHub #528: the relay is replaced atomically, so a running relay never blocks a deploy.

Both deploy routes opened the live binary for writing (``shutil.copyfile`` on the build
route, ``write_bytes`` on the download route). Opening an executing file for writing is
ETXTBSY on Linux, so an upgrade while any hook ran through the relay failed and left the
old relay in place. The new bytes now go to a temporary file beside the target, which is
made executable and renamed over it: a running process keeps the old inode. A deploy that
cannot be put in place is reported as not deployed, and leaves no temporary file behind.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest

from claude_code_hooks_daemon.config.models import TransportConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.install import relay_deploy
from claude_code_hooks_daemon.install.relay_deploy import (
    SHA256SUMS_ASSET_NAME,
    deploy_relay_from_build,
    deploy_relay_from_download,
    relay_asset_name,
)
from claude_code_hooks_daemon.utils.relay_host import host_relay_target

_SLEEP = shutil.which("sleep")

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or _SLEEP is None or host_relay_target() is None,
    reason="ETXTBSY is a Linux behaviour of an executing file on a relay host",
)


def _fetch(content: bytes) -> relay_deploy.FetchFn:
    digest = hashlib.sha256(content).hexdigest()

    def fetch_fn(url: str) -> bytes:
        if url.endswith(SHA256SUMS_ASSET_NAME):
            return f"{digest}  {relay_asset_name()}\n".encode()
        return content

    return fetch_fn


@pytest.fixture
def running_relay(tmp_path: Path) -> Iterator[Path]:
    """A relay path whose file is executing right now (a copy of ``sleep``)."""
    assert _SLEEP is not None
    target = tmp_path / "bin" / "hooks-relay"
    target.parent.mkdir()
    shutil.copyfile(_SLEEP, target)
    target.chmod(0o755)
    process = subprocess.Popen([str(target), "60"])
    try:
        yield target
    finally:
        process.kill()
        process.wait(timeout=Timeout.PROCESS_DEATH_WAIT)


def _new_bytes() -> bytes:
    """Bytes the defect check accepts: the host's own ``sleep``, plus a marker."""
    assert _SLEEP is not None
    return Path(_SLEEP).read_bytes() + b"\nrelay-528"


def _leftovers(target: Path) -> list[str]:
    return sorted(p.name for p in target.parent.iterdir() if p.name != target.name)


def _transport(target: Path, source: Literal["build", "download"]) -> TransportConfig:
    return TransportConfig(relay_source=source, relay_binary=str(target))


class TestTheDownloadRoute:
    def test_it_replaces_a_running_relay(self, tmp_path: Path, running_relay: Path) -> None:
        new = _new_bytes()
        result = deploy_relay_from_download(
            tmp_path,
            _transport(running_relay, "download"),
            version_tag="v1.0.0",
            fetch_fn=_fetch(new),
        )
        assert result.deployed, result.messages
        assert running_relay.read_bytes() == new
        assert running_relay.stat().st_mode & 0o777 == 0o755

    def test_a_failed_replace_is_not_deployed_and_leaves_the_old_relay(
        self, tmp_path: Path, running_relay: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old = running_relay.read_bytes()

        def refuse(_source: object, _target: object) -> None:
            raise OSError(30, "Read-only file system")

        monkeypatch.setattr(relay_deploy.os, "replace", refuse)
        result = deploy_relay_from_download(
            tmp_path,
            _transport(running_relay, "download"),
            version_tag="v1.0.0",
            fetch_fn=_fetch(_new_bytes()),
        )
        assert not result.deployed
        assert any("Read-only file system" in message for message in result.messages)
        assert running_relay.read_bytes() == old
        assert not any(name.endswith(".tmp") for name in _leftovers(running_relay))


class TestTheBuildRoute:
    def _daemon_dir(self, tmp_path: Path, built: bytes) -> Path:
        daemon_dir = tmp_path / "daemon"
        (daemon_dir / "relay").mkdir(parents=True)
        (daemon_dir / "relay" / "build.sh").write_text("#!/bin/bash\n")
        out = daemon_dir / "untracked" / "relay-build"
        out.mkdir(parents=True)
        (out / f"hooks-relay-{host_relay_target()}").write_bytes(built)
        return daemon_dir

    @staticmethod
    def _built(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

    def test_it_replaces_a_running_relay(self, tmp_path: Path, running_relay: Path) -> None:
        new = _new_bytes()
        result = deploy_relay_from_build(
            self._daemon_dir(tmp_path, new),
            tmp_path,
            _transport(running_relay, "build"),
            run_fn=self._built,
        )
        assert result.deployed, result.messages
        assert running_relay.read_bytes() == new
        assert running_relay.stat().st_mode & 0o777 == 0o755
        assert not any(name.endswith(".tmp") for name in _leftovers(running_relay))
