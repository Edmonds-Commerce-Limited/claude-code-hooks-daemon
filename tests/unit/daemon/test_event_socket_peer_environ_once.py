"""Plan 00652 H4: one read of the peer's environment serves every event-socket stamp.

The hostname stamp and the teamchat stamp both need ``/proc/<pid>/environ``; the
event socket reads it once and hands that read to both, with the same result
each stamp would get from its own read.
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.daemon import server
from claude_code_hooks_daemon.utils.cron_hosts import (
    HOSTNAME_OVERRIDE_ENV_VARS,
    PeerHostname,
    peer_hostname_from_environ,
)

_RUNTIME = "/run/teamchat/a"


@pytest.fixture
def environ_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the peer environment read with one that records each pid read."""
    calls: list[int] = []

    def _read(pid: int) -> tuple[dict[str, str] | None, str | None]:
        calls.append(pid)
        return {}, None

    monkeypatch.setattr(server, "process_environ", _read)
    return calls


class TestReadPeerEnviron:
    """An unknown or non-positive pid is not read at all."""

    @pytest.mark.parametrize("peer", [(None, "no SO_PEERCRED"), (0, None), (-1, None)])
    def test_unusable_pid_reads_nothing(
        self, environ_reads: list[int], peer: tuple[int | None, str | None]
    ) -> None:
        assert server._read_peer_environ(peer) is None
        assert environ_reads == []

    def test_usable_pid_is_read_once(self, environ_reads: list[int]) -> None:
        assert server._read_peer_environ((4242, None)) == ({}, None)
        assert environ_reads == [4242]


class TestPeerHostnameFromAnEnvironAlreadyRead:
    """A supplied environment read gives the answer a fresh read would."""

    def test_override_is_found(self) -> None:
        result = peer_hostname_from_environ({HOSTNAME_OVERRIDE_ENV_VARS[0]: " h1 "}, None)
        assert result == PeerHostname(override="h1")

    def test_no_override_is_none(self) -> None:
        assert peer_hostname_from_environ({}, None) == PeerHostname()

    def test_unreadable_keeps_its_reason(self) -> None:
        assert peer_hostname_from_environ(None, "gone") == PeerHostname(unreadable_because="gone")

    def test_peer_hostname_uses_the_supplied_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _never(pid: int) -> PeerHostname:
            raise AssertionError("environment read twice")

        monkeypatch.setattr(server, "hostname_override_of_process", _never)
        writer: Any = object()

        result = server._peer_hostname(
            writer, (4242, None), ({HOSTNAME_OVERRIDE_ENV_VARS[0]: "h2"}, None)
        )

        assert result == PeerHostname(override="h2")

    def test_unreadable_supplied_read_is_reported(self) -> None:
        writer: Any = object()

        result = server._peer_hostname(writer, (4242, None), (None, "gone"))

        assert result == PeerHostname(unreadable_because="gone")

    def test_teamchat_uses_the_supplied_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _never(pid: int) -> tuple[dict[str, str] | None, str | None]:
            raise AssertionError("environment read twice")

        monkeypatch.setattr(server, "process_environ", _never)
        payload: dict[str, Any] = {HookInputField.TEAMCHAT_KIT: "/stale"}

        server._stamp_teamchat_signals(
            payload, (4242, None), ({server.TEAMCHAT_RUNTIME_ENV_VAR: _RUNTIME}, None)
        )

        assert payload == {HookInputField.TEAMCHAT_RUNTIME: _RUNTIME}
