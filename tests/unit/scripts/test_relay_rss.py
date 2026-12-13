"""Plan 00658 Task 1.7: the relay RSS probe (``scripts/perf/relay_rss.py``) and relay lookup.

The probe reads a running relay's ``/proc`` while a stub socket holds its reply back. These
tests pin the summary and the relay-binary resolution; none starts a relay.
"""

from __future__ import annotations

import importlib.util
import socket
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "relay_rss.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("relay_rss", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


class TestSummariseReadings:
    def test_median_per_field(self, mod: ModuleType) -> None:
        readings = [
            {
                "VmRSS": 570,
                "VmHWM": 570,
                "VmPeak": 2872,
                "VmSize": 2872,
                "RssAnon": 48,
                "RssFile": 522,
            },
            {
                "VmRSS": 576,
                "VmHWM": 576,
                "VmPeak": 2872,
                "VmSize": 2872,
                "RssAnon": 48,
                "RssFile": 528,
            },
            {
                "VmRSS": 600,
                "VmHWM": 600,
                "VmPeak": 2880,
                "VmSize": 2880,
                "RssAnon": 52,
                "RssFile": 548,
            },
        ]
        got = mod.summarise_readings(readings)
        assert got["VmRSS"] == 576
        assert got["RssAnon"] == 48
        assert set(got) == set(mod.RELAY_FIELDS)

    def test_no_readings_raises(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="no readings"):
            mod.summarise_readings([])

    def test_a_reading_missing_a_field_raises(self, mod: ModuleType) -> None:
        complete = dict.fromkeys(mod.RELAY_FIELDS, 1)
        del complete["VmPeak"]
        with pytest.raises(ValueError, match="VmPeak"):
            mod.summarise_readings([complete])


class TestAcceptWithTimeout:
    def test_a_relay_that_never_connects_fails_instead_of_hanging(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(tmp_path / "stub.sock"))
            server.listen(1)
            with pytest.raises(RuntimeError, match="never connected"):
                mod.accept_with_timeout(server, 0.05)

    def test_a_connection_is_returned(self, mod: ModuleType, tmp_path: Path) -> None:
        path = str(tmp_path / "stub.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(path)
            server.listen(1)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.connect(path)
                conn = mod.accept_with_timeout(server, 1.0)
                conn.close()


class TestParseBashStatus:
    def test_reads_rss_and_hwm(self, mod: ModuleType) -> None:
        got = mod.parse_bash_status("VmHWM:\t    2876 kB\nVmRSS:\t    2876 kB\n")
        assert got == {"VmHWM": 2876, "VmRSS": 2876}


class TestResolveRelay:
    def _binary(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x7fELF")
        path.chmod(0o755)
        return path

    def test_an_explicit_path_wins(self, mod: ModuleType, tmp_path: Path) -> None:
        explicit = self._binary(tmp_path / "mine" / "hooks-relay")
        env = {"HOOKS_DAEMON_RELAY_BINARY": str(self._binary(tmp_path / "env" / "hooks-relay"))}
        assert mod.resolve_relay(explicit, env, tmp_path) == explicit

    def test_the_environment_override_is_next(self, mod: ModuleType, tmp_path: Path) -> None:
        from_env = self._binary(tmp_path / "env" / "hooks-relay")
        self._binary(tmp_path / "untracked" / "bin" / "hooks-relay")
        got = mod.resolve_relay(None, {"HOOKS_DAEMON_RELAY_BINARY": str(from_env)}, tmp_path)
        assert got == from_env

    def test_the_main_checkout_default_is_last(self, mod: ModuleType, tmp_path: Path) -> None:
        default = self._binary(tmp_path / "untracked" / "bin" / "hooks-relay")
        assert mod.resolve_relay(None, {}, tmp_path) == default

    def test_a_missing_binary_fails_loudly(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="hooks-relay"):
            mod.resolve_relay(None, {}, tmp_path)

    def test_a_non_executable_binary_fails_loudly(self, mod: ModuleType, tmp_path: Path) -> None:
        path = tmp_path / "untracked" / "bin" / "hooks-relay"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x")
        path.chmod(0o644)
        with pytest.raises(PermissionError, match="executable"):
            mod.resolve_relay(None, {}, tmp_path)
